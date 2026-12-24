from __future__ import annotations

import csv
import io
from hashlib import sha256
import json
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from zipfile import BadZipFile
from openpyxl.utils.exceptions import InvalidFileException

from openpyxl import load_workbook
from sqlalchemy import delete, insert, or_, select, func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.precision import parse_decimal, quantize_money
from app.core.storage import LocalStorageBackend, R2StorageBackend, StorageBackend
from app.core.archive_layout import archive_key
from app.core.storage import ArchiveKeyConflict
from app.modules.evidence.sales_template import SALES_HEADERS, read_sales_workbook
from app.modules.evidence.raw_payloads import RawPayloadReader, prepare_payloads
from app.modules.evidence.original_view import summarize_raw
from app.modules.evidence.bank_identity import bank_identity, projected_identity
from app.modules.evidence.bank_projection import BANK_DISPLAY_KEY, BANK_HEADERS_KEY, bank_display_grid, bank_display_cells
from app.modules.evidence.models import (
    EvidenceFile,
    EvidenceLink,
    ImportBatch,
    ImportMappingTemplate,
    ImportRawRow,
    ImportStagedRow,
)
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Currency, Entity
from app.modules.foundation.service import write_audit_log

AUTO_FIELD_CANDIDATES: dict[str, list[str]] = {
    "biz_date": ["交易日期", "交易时间", "交易日期时间", "开票日期", "业务日期", "单据日期", "下单时间", "日期", "tx_date", "biz_date", "date"],
    "counterparty": ["对方户名", "往来单位", "对手方", "销方名称", "购方名称", "客户名称", "供应商", "counterparty", "party"],
    "summary": ["摘要", "商品名称", "货品名称", "备注", "summary", "memo"],
    "direction": ["收支方向", "方向", "借贷方向", "direction", "type"],
    "amount": ["金额", "价税合计", "实付金额", "含税金额", "应收金额", "小计", "amount", "total_amount"],
    "tax_amount": ["税额", "tax_amount"],
    "currency": ["币种", "currency"],
    "account": ["本方账户", "本方账号", "本方银行账号", "交易账号", "账户", "银行账户", "account"],
    "tx_time": ["交易时间", "交易日期时间", "记账时间", "tx_time"],
    "source_key": ["流水号", "银行流水号", "交易流水号", "发票号码", "订单号", "订单编号", "网店订单号", "单据编号", "source_key", "id"],
}

TABULAR_EXTENSIONS = (".csv", ".xlsx", ".json")


def is_tabular_filename(filename: str) -> bool:
    return filename.lower().endswith(TABULAR_EXTENSIONS)


def infer_batch_type(file_category: str | None, filename: str) -> str | None:
    cat = (file_category or "").strip().lower()
    if cat in {"bank_statement", "import_bank_statement"}:
        return "bank_statement"
    if cat in {"invoice_input", "import_invoice_input"}:
        return "invoice_input"
    if cat in {"invoice_output", "import_invoice_output"}:
        return "invoice_output"
    if cat in {"sales_ledger", "import_sales_ledger"}:
        return "sales_ledger"
    if cat == "bank_receipt" and is_tabular_filename(filename):
        return "bank_statement"

    name = filename or ""
    if "进项" in name:
        return "invoice_input"
    if "销项" in name:
        return "invoice_output"
    if any(k in name for k in ("银行", "流水", "交易明细")):
        return "bank_statement"
    if "销售" in name:
        return "sales_ledger"
    return None


def archive_evidence_file(
    db: Session,
    storage: StorageBackend,
    *,
    data: bytes,
    filename: str,
    content_type: str,
    file_category: str,
    entity_id: int | None,
    actor: CurrentUser,
    period_metadata: dict | None = None,
    commit: bool = True,
) -> tuple[EvidenceFile, bool]:
    if not data:
        raise AppError("EMPTY_FILE", "禁止归档空文件", status_code=400)

    digest = sha256(data).hexdigest()
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("evidence:" + digest, 0))))
    existing = db.execute(select(EvidenceFile).where(EvidenceFile.sha256 == digest)).scalar_one_or_none()
    if existing:
        if period_metadata and (
            existing.period_code != period_metadata["period_code"]
            or existing.file_category.removeprefix("import_") != file_category.removeprefix("import_")
        ):
            raise AppError("PERIOD_DUPLICATE_CONFLICT", "相同文件已归档到其他或待核验期间/分类，请核对旧原件，不重复导入", status_code=409)
        if isinstance(storage, (R2StorageBackend, LocalStorageBackend)) and existing.storage_backend == storage.backend_name:
            # Keep the registered key and filename. Re-upload can restore a
            # missing object at that exact key, never replace a different file.
            storage.put_archive_bytes(data, object_key=existing.object_key, content_type=existing.content_type)
            if existing.verified_at is None:
                existing.verified_at = datetime.now(timezone.utc)
        elif existing.storage_backend == storage.backend_name:
            storage.put_bytes(data, content_type=content_type or "application/octet-stream")
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="evidence.upload_dedup",
            resource_type="evidence_file",
            resource_id=existing.id,
            after_snapshot={"sha256": existing.sha256, "attempted_filename": filename},
            ip_address=actor.ip_address,
        )
        if commit:
            db.commit()
        return existing, True

    mime = content_type or "application/octet-stream"
    if isinstance(storage, (R2StorageBackend, LocalStorageBackend)):
        period_code = (period_metadata or {}).get("period_code")
        key = archive_key(file_category, period_code, filename, digest)
        try:
            if db.scalar(select(EvidenceFile.id).where(EvidenceFile.object_key == key).limit(1)) is not None:
                raise ArchiveKeyConflict(key)
            stored = storage.put_archive_bytes(data, object_key=key, content_type=mime)
        except ArchiveKeyConflict:
            key = archive_key(file_category, period_code, filename, digest, disambiguate=True)
            stored = storage.put_archive_bytes(data, object_key=key, content_type=mime)
    else:
        stored = storage.put_bytes(data, content_type=mime)

    try:
        row = EvidenceFile(
            entity_id=entity_id,
            sha256=stored.sha256,
            storage_backend=stored.backend,
            object_key=stored.object_key,
            original_filename=filename[:255],
            content_type=(content_type or "application/octet-stream")[:128],
            byte_size=stored.byte_size,
            file_category=file_category[:40],
            uploaded_by=actor.id,
            verified_at=datetime.now(timezone.utc),
            **(period_metadata or {}),
        )
        db.add(row)
        db.flush()
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="evidence.upload",
            resource_type="evidence_file",
            resource_id=row.id,
            after_snapshot={
                "sha256": row.sha256,
                "filename": row.original_filename,
                "byte_size": row.byte_size,
                "category": row.file_category,
                "storage_backend": row.storage_backend,
                "period_code": row.period_code,
                "period_source": row.period_source,
            },
            ip_address=actor.ip_address,
        )
        if commit:
            db.commit()
            db.refresh(row)
    except Exception:
        if not stored.deduplicated:
            try:
                storage.delete_object(stored.object_key)
            except Exception:
                pass
        raise
    return row, False


def download_evidence_bytes(db: Session, storage: StorageBackend, file_id: int) -> tuple[EvidenceFile, bytes]:
    row = db.execute(select(EvidenceFile).where(EvidenceFile.id == file_id)).scalar_one_or_none()
    if not row:
        raise AppError("EVIDENCE_NOT_FOUND", f"原件 ID {file_id} 不存在", status_code=404)
    try:
        data = storage.get_bytes(row.object_key, expected_sha256=row.sha256)
    except FileNotFoundError as exc:
        raise AppError("STORAGE_OBJECT_MISSING", "存储对象文件缺失", status_code=404) from exc
    return row, data


def create_evidence_link(
    db: Session,
    *,
    evidence_file_id: int,
    target_type: str,
    target_id: str,
    relation_role: str,
    actor: CurrentUser,
) -> EvidenceLink:
    if not db.execute(select(EvidenceFile).where(EvidenceFile.id == evidence_file_id)).scalar_one_or_none():
        raise AppError("EVIDENCE_NOT_FOUND", f"原件 ID {evidence_file_id} 不存在", status_code=404)
    existing = db.execute(
        select(EvidenceLink).where(
            EvidenceLink.evidence_file_id == evidence_file_id,
            EvidenceLink.target_type == target_type,
            EvidenceLink.target_id == target_id,
            EvidenceLink.relation_role == relation_role,
        )
    ).scalar_one_or_none()
    if existing:
        return existing

    link = EvidenceLink(
        evidence_file_id=evidence_file_id,
        target_type=target_type,
        target_id=target_id,
        relation_role=relation_role,
        created_by=actor.id,
    )
    db.add(link)
    db.flush()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="evidence.link",
        resource_type="evidence_link",
        resource_id=link.id,
        after_snapshot={
            "evidence_file_id": evidence_file_id,
            "target_type": target_type,
            "target_id": target_id,
            "relation_role": relation_role,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(link)
    return link


def _parse_import_rows(data: bytes, filename: str, batch_type: str) -> list[dict[str, Any]]:
    if batch_type == "sales_ledger" and get_settings().app_env == "production":
        return read_sales_workbook(data, filename)
    return _parse_tabular_rows(data, filename)


def _parse_tabular_rows(data: bytes, filename: str) -> list[dict[str, Any]]:
    lower = filename.lower()
    if lower.endswith(".json"):
        parsed = json.loads(data.decode("utf-8-sig"))
        if not isinstance(parsed, list) or not all(isinstance(r, dict) for r in parsed):
            raise AppError("INVALID_JSON_IMPORT", "JSON 导入文件必须为对象数组", status_code=400)
        return [{str(k): ("" if v is None else str(v)) for k, v in r.items()} for r in parsed]

    if lower.endswith(".xlsx"):
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.active
        if ws is None:
            raise AppError("EMPTY_WORKBOOK", "Excel 文件无有效工作表", status_code=400)
        ws.reset_dimensions()
        rows_iter = ws.iter_rows(values_only=True)
        headers: list[str] | None = None
        result: list[dict[str, Any]] = []
        for raw in rows_iter:
            cells = ["" if c is None else str(c).strip() for c in raw]
            if not any(cells):
                continue
            if headers is None:
                headers = [c or f"col_{idx + 1}" for idx, c in enumerate(cells)]
                continue
            row_dict = {headers[idx]: (cells[idx] if idx < len(cells) else "") for idx in range(len(headers))}
            if any(row_dict.values()):
                result.append(row_dict)
        wb.close()
        return result

    # Default: CSV with UTF-8-SIG / UTF-8 / GB18030 fallback
    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise AppError("UNSUPPORTED_ENCODING", "无法识别 CSV 文件编码（支持 UTF-8 / GB18030）", status_code=400)

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise AppError("EMPTY_CSV", "CSV 文件缺少表头行", status_code=400)
    rows: list[dict[str, Any]] = []
    for r in reader:
        cleaned = {str(k).strip(): ("" if v is None else str(v).strip()) for k, v in r.items() if k is not None}
        if any(cleaned.values()):
            rows.append(cleaned)
    return rows


def process_archived_evidence_file(
    db: Session,
    storage: StorageBackend,
    *,
    evidence_file: EvidenceFile,
    batch_type: str,
    actor: CurrentUser,
    raw_bytes: bytes | None = None,
    deduplicated_evidence: bool = False,
    uploaded_filename: str | None = None,
    source_system: str | None = None,
    auto_process: bool = True,
) -> ImportBatch:
    """Create a processing batch directly on top of an immutable archived evidence file."""
    if batch_type == "erp_goods_receipt" or evidence_file.file_category == "erp_goods_receipt":
        raise AppError("RECEIPT_DEDICATED_WORKFLOW", "采购入库原件必须在采购入库专用页面处理", status_code=409)
    archived_type = infer_batch_type(evidence_file.file_category, "")
    if archived_type in {"invoice_input", "invoice_output"} and batch_type not in {archived_type, "archive_raw"}:
        raise AppError("EVIDENCE_DIRECTION_CONFLICT", "取得和开具发票原件不得跨方向加工", status_code=409)
    if auto_process and batch_type in {"sales_ledger", "invoice_input", "invoice_output", "bank_statement"}:
        lock_key = f"evidence-process:{batch_type}:{evidence_file.id}"
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0))))
        existing = db.scalar(select(ImportBatch).where(
            ImportBatch.evidence_file_id == evidence_file.id,
            ImportBatch.batch_type == batch_type,
            ImportBatch.status != "rejected",
        ).order_by(ImportBatch.id.desc()).limit(1))
        if existing is not None:
            return _resume_batch(db, existing, actor, storage, source_system or batch_type)
    if batch_type == "archive_raw":
        if auto_process:
            raise AppError("RAW_ARCHIVE_ONLY", "原始解析批次不能直接进入业务加工", status_code=409)
        if not is_tabular_filename(evidence_file.original_filename):
            raise AppError("NON_TABULAR_EVIDENCE", "该原件无需表格解析", status_code=422)
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("archive-parse:" + evidence_file.sha256, 0))))
        existing = db.scalar(select(ImportBatch).where(
            ImportBatch.evidence_file_id == evidence_file.id, ImportBatch.batch_type == "archive_raw",
        ).order_by(ImportBatch.id).limit(1))
        if existing is not None:
            db.commit()
            return existing
    data = raw_bytes
    if data is None:
        _, data = download_evidence_bytes(db, storage, evidence_file.id)

    effective_filename = uploaded_filename or evidence_file.original_filename
    if batch_type == "archive_raw":
        from app.modules.evidence.archive_parse import parse_original
        try:
            rows = parse_original(data, effective_filename, evidence_file.file_category)
        except (OSError, ValueError, BadZipFile, InvalidFileException) as exc:
            raise AppError("ARCHIVE_PARSE_FAILED", "原件已保存，但无法读取表格内容", status_code=422) from exc
    else:
        rows = _parse_import_rows(data, effective_filename, batch_type)
    if not rows:
        raise AppError("EMPTY_IMPORT_ROWS", "文件中未解析到任何有效数据行", status_code=400)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    batch_code = f"IMP-{stamp}-{secrets.token_hex(2).upper()}"
    batch = ImportBatch(
        batch_code=batch_code,
        entity_id=evidence_file.entity_id,
        batch_type=batch_type,
        evidence_file_id=evidence_file.id,
        status="uploaded",
        total_rows=len(rows),
        valid_rows=0,
        error_rows=0,
        summary_json={
            "headers": list(rows[0].keys()),
            "deduplicated_evidence": deduplicated_evidence,
            "uploaded_filename": effective_filename,
            "auto_processed": auto_process,
            "original_summary": (
                {"record_count": len(rows), "date_start": evidence_file.period_start.isoformat() if evidence_file.period_start else None,
                 "date_end": evidence_file.period_end.isoformat() if evidence_file.period_end else None,
                 "amounts": {}}
                if batch_type == "archive_raw" else summarize_raw(rows, batch_type)
            ),
        },
        created_by=actor.id,
    )
    db.add(batch)
    db.flush()

    db.add(
        EvidenceLink(
            evidence_file_id=evidence_file.id,
            target_type="import_batch",
            target_id=str(batch.id),
            relation_role="source_file",
            created_by=actor.id,
        )
    )

    payloads = prepare_payloads(batch.id, rows, storage, batch_code=batch.batch_code, file_sha256=evidence_file.sha256)
    for start in range(0, len(payloads), 1000):
        db.execute(insert(ImportRawRow), [
            {"batch_id": batch.id, "row_number": idx, "raw_data": raw_dict, "raw_archive_ref": ref}
            for idx, (raw_dict, ref) in enumerate(payloads[start:start + 1000], start=start + 1)
        ])

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.upload",
        resource_type="import_batch",
        resource_id=batch.id,
        after_snapshot={
            "batch_code": batch.batch_code,
            "batch_type": batch.batch_type,
            "evidence_file_id": evidence_file.id,
            "total_rows": len(rows),
            "auto_process": auto_process,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)

    if auto_process:
        return _resume_batch(db, batch, actor, storage, source_system or batch_type)
    return batch


def _resume_batch(db, batch, actor, storage, source_system):
    """New uploads and interrupted uploads must pass the same review gates."""
    if batch.status == "uploaded":
        batch = map_import_batch(db, batch_id=batch.id, template_id=None, column_mapping=None,
                                 source_system=source_system, actor=actor, storage=storage)
    if batch.status == "mapped":
        batch = validate_import_batch(db, batch_id=batch.id, actor=actor)
    if batch.status == "validated" and not batch.error_rows:
        pending = db.scalar(select(ImportStagedRow.id).where(
            ImportStagedRow.batch_id == batch.id,
            ImportStagedRow.validation_status == "warning",
            ImportStagedRow.user_acknowledged.is_(False),
        ).limit(1))
        if pending is None:
            batch = confirm_import_batch(db, batch_id=batch.id, note="上传自动校验通过并确认入库", actor=actor)
    if batch.status in ("confirmed", "posted"):
        return post_import_batch(db, batch_id=batch.id, actor=actor, storage=storage)
    return batch


def _sync_business(db, batch, actor, storage):
    """Flush business rows in the same transaction as the posted state."""
    entity_id = batch.entity_id
    if entity_id is None:
        ids = db.scalars(select(Entity.id).where(Entity.is_active.is_(True)).limit(2)).all()
        if len(ids) != 1:
            raise AppError("ENTITY_REQUIRED", "无法唯一确定经营主体，请先核对原件所属主体", status_code=409)
        entity_id = ids[0]
    db.flush()
    if batch.batch_type == "sales_ledger":
        from app.modules.coffee.service import sync_sales_ledger_from_imports
        result = sync_sales_ledger_from_imports(
            db, entity_id=entity_id, batch_ids=[batch.id], actor=actor, storage=storage, commit=False,
        )
        processed = result.orders_created + result.orders_skipped_duplicate
    else:
        from app.modules.treasury.service import sync_from_posted_imports
        result = sync_from_posted_imports(
            db, entity_id=entity_id, batch_ids=[batch.id], actor=actor, storage=storage, commit=False,
        )
        processed = result.bank_transactions_created + result.bank_transactions_skipped
    if not processed:
        raise AppError("EMPTY_BUSINESS_SYNC", "没有可入库的业务记录，请核对明细及字段映射", status_code=409)
    batch.summary_json = {**(batch.summary_json or {}), "business_sync": result.model_dump(),
                          "processing_outcome": "posted", "outcome_note": "业务数据已入库"}


def create_import_batch_from_upload(
    db: Session,
    storage: StorageBackend,
    *,
    data: bytes,
    filename: str,
    content_type: str,
    batch_type: str,
    entity_id: int | None,
    actor: CurrentUser,
    auto_process: bool = True,
) -> tuple[ImportBatch, EvidenceFile, bool]:
    """Archive original file (SHA-256), store immutable raw rows, and optionally auto-map/validate/dedup."""
    rows = _parse_import_rows(data, filename, batch_type)
    if not rows:
        raise AppError("EMPTY_IMPORT_ROWS", "文件中未解析到任何有效数据行", status_code=400)

    # A re-upload must never silently inherit a different entity or invoice direction
    # from the SHA-deduplicated evidence record.
    if batch_type in {"invoice_input", "invoice_output"} and entity_id is not None:
        entity = db.get(Entity, entity_id)
        if not entity or not entity.is_active:
            raise AppError("INVALID_ENTITY", "请选择有效经营主体", status_code=400)
        existing = db.execute(select(EvidenceFile).where(EvidenceFile.sha256 == sha256(data).hexdigest())).scalar_one_or_none()
        if existing and existing.entity_id != entity_id:
            raise AppError("EVIDENCE_ENTITY_CONFLICT", "此原件已归档至不同或未确认主体，请先人工核对原归档", status_code=409)
        if existing and infer_batch_type(existing.file_category, "") not in (None, batch_type):
            raise AppError("EVIDENCE_DIRECTION_CONFLICT", "此原件已按其他业务方向归档，请先人工核对", status_code=409)

    ef, deduplicated = archive_evidence_file(
        db,
        storage,
        data=data,
        filename=filename,
        content_type=content_type,
        file_category=f"import_{batch_type}",
        entity_id=entity_id,
        actor=actor,
    )
    if batch_type in {"invoice_input", "invoice_output"} and entity_id is not None and ef.entity_id != entity_id:
        raise AppError("EVIDENCE_ENTITY_CONFLICT", "同一原件不得自动变更经营主体", status_code=409)
    batch = process_archived_evidence_file(
        db,
        storage,
        evidence_file=ef,
        batch_type=batch_type,
        actor=actor,
        raw_bytes=data,
        deduplicated_evidence=deduplicated,
        uploaded_filename=filename,
        source_system=batch_type,
        auto_process=auto_process,
    )
    return batch, ef, deduplicated


def _infer_mapping(headers: list[str]) -> dict[str, str]:
    header_set = set(headers)
    mapping: dict[str, str] = {}
    for target_field, candidates in AUTO_FIELD_CANDIDATES.items():
        for col in candidates:
            if col in header_set:
                mapping[target_field] = col
                break
    return mapping


def map_import_batch(
    db: Session,
    *,
    batch_id: int,
    template_id: int | None,
    column_mapping: dict[str, str] | None,
    source_system: str,
    actor: CurrentUser,
    storage: StorageBackend | None = None,
) -> ImportBatch:
    """Stage 3: Map immutable raw rows into staged rows according to template or auto-detected headers."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    if batch.batch_type == "archive_raw":
        raise AppError("RAW_ARCHIVE_ONLY", "原始解析批次不能直接进入业务加工", status_code=409)
    if batch.batch_type.startswith("invoice_register_"):
        raise AppError("INVOICE_DEDICATED_WORKFLOW", "发票专用批次必须在发票税务页面确认，不能使用通用加工", status_code=409)
    if batch.status not in {"uploaded", "mapped", "validated"}:
        raise AppError("INVALID_BATCH_STATE", f"当前批次状态为 {batch.status}，不允许重新映射", status_code=409)

    raw_rows = db.execute(
        select(ImportRawRow).where(ImportRawRow.batch_id == batch.id).order_by(ImportRawRow.row_number)
    ).scalars().all()
    if not raw_rows:
        raise AppError("NO_RAW_ROWS", "该批次无原始行数据", status_code=400)

    resolved_mapping: dict[str, str] = {}
    if template_id is not None:
        tpl = db.execute(select(ImportMappingTemplate).where(ImportMappingTemplate.id == template_id)).scalar_one_or_none()
        if not tpl:
            raise AppError("TEMPLATE_NOT_FOUND", f"映射模板 {template_id} 不存在", status_code=404)
        resolved_mapping.update({str(k): str(v) for k, v in (tpl.column_mapping or {}).items()})
        batch.template_id = tpl.id

    if column_mapping:
        resolved_mapping.update(column_mapping)

    reader = RawPayloadReader(storage)
    headers = tuple(reader.read(raw_rows[0]).keys())
    if not resolved_mapping:
        resolved_mapping = _infer_mapping(list(headers))
    if batch.batch_type == "sales_ledger" and (
        set(headers) == set(SALES_HEADERS) or get_settings().app_env == "production"
    ):
        if set(headers) != set(SALES_HEADERS):
            raise AppError("INVALID_SALES_TEMPLATE", "请从原版《销售单明细账》重新上传", status_code=422)
        resolved_mapping = {"biz_date": "下单时间", "summary": "货品名称", "amount": "分摊后金额", "source_key": "订单编号"}

    db.execute(delete(ImportStagedRow).where(ImportStagedRow.batch_id == batch.id))
    bank_grid=None
    bank_sheet_account: str | None = None
    if batch.batch_type == "bank_statement":
        from app.core.storage import get_storage_backend
        ef, data=download_evidence_bytes(db, storage or get_storage_backend(get_settings()), batch.evidence_file_id)
        bank_grid=bank_display_grid(data, ef.original_filename)
        batch.summary_json={**(batch.summary_json or {}), BANK_HEADERS_KEY:bank_grid[0]}
        if ef.original_filename.lower().endswith(".xlsx"):
            try:
                _wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
                try:
                    if _wb.active and _wb.active.title:
                        m_acct = re.search(r"(\d{4,})", _wb.active.title)
                        bank_sheet_account = m_acct.group(1) if m_acct else _wb.active.title.strip()
                finally:
                    _wb.close()
            except Exception:
                bank_sheet_account = None

    for rr, payload in zip(raw_rows, reader.iter_rows(raw_rows), strict=True):
        norm: dict[str, Any] = {}
        for target_field, src_col in resolved_mapping.items():
            norm[target_field] = payload.get(src_col, "")
        if bank_grid is not None:
            norm[BANK_DISPLAY_KEY] = bank_display_cells(bank_grid, rr.row_number, payload)
        if batch.batch_type == "bank_statement":
            raw_biz = str(norm.get("biz_date") or "").strip()
            if re.fullmatch(r"\d{8}", raw_biz):
                norm["biz_date"] = f"{raw_biz[:4]}-{raw_biz[4:6]}-{raw_biz[6:8]}"
            if not str(norm.get("amount") or "").strip():
                in_val = next((str(payload.get(k) or "").strip() for k in ("汇入金额", "收入金额", "贷方发生额", "贷方金额", "收入") if str(payload.get(k) or "").strip()), "")
                out_val = next((str(payload.get(k) or "").strip() for k in ("汇出金额", "支出金额", "借方发生额", "借方金额", "支出") if str(payload.get(k) or "").strip()), "")
                if in_val and not out_val:
                    norm["amount"] = in_val
                    if not str(norm.get("direction") or "").strip():
                        norm["direction"] = "in"
                elif out_val and not in_val:
                    norm["amount"] = out_val
                    if not str(norm.get("direction") or "").strip():
                        norm["direction"] = "out"
            if not str(norm.get("account") or "").strip() and bank_sheet_account:
                norm["account"] = bank_sheet_account
        src_key = str(norm.get("source_key", "")).strip() or None
        if batch.batch_type == "bank_statement":
            key = bank_identity(norm, payload)
            if key:
                src_key = key
                norm["bank_identity_v2"] = key
        db.add(
            ImportStagedRow(
                batch_id=batch.id,
                raw_row_id=rr.id,
                row_number=rr.row_number,
                source_system=source_system,
                source_key=src_key,
                normalized_data=norm,
                validation_status="pending",
                validation_messages=[],
                user_acknowledged=False,
            )
        )

    before = {"status": batch.status}
    batch.status = "mapped"
    batch.summary_json = {**(batch.summary_json or {}), "column_mapping": resolved_mapping}
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.map",
        resource_type="import_batch",
        resource_id=batch.id,
        before_snapshot=before,
        after_snapshot={"status": batch.status, "column_mapping": resolved_mapping},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)
    return batch


def validate_import_batch(db: Session, *, batch_id: int, actor: CurrentUser) -> ImportBatch:
    """Stage 4: Run Decimal precision, currency minor_unit, direction isolation, warnings & auto-dedup."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    if batch.batch_type.startswith("invoice_register_"):
        raise AppError("INVOICE_DEDICATED_WORKFLOW", "发票专用批次必须在发票税务页面确认，不能使用通用加工", status_code=409)
    if batch.status not in {"mapped", "validated", "dedup_archived"}:
        raise AppError("INVALID_BATCH_STATE", f"请先完成第 3 步字段映射（当前状态：{batch.status}）", status_code=409)

    ef = db.execute(select(EvidenceFile).where(EvidenceFile.id == batch.evidence_file_id)).scalar_one_or_none()
    filename_for_year = str((batch.summary_json or {}).get("uploaded_filename") or (ef.original_filename if ef else ""))
    file_year: str | None = None
    file_year_min: int | None = None
    file_year_max: int | None = None
    if filename_for_year:
        years_found = [int(y) for y in re.findall(r"(20\d{2})", filename_for_year)]
        if years_found:
            file_year_min, file_year_max = min(years_found), max(years_found)
            file_year = str(file_year_min) if file_year_min == file_year_max else f"{file_year_min}-{file_year_max}"

    currencies = {c.code: c.minor_unit for c in db.execute(select(Currency)).scalars().all()}
    staged_rows = db.execute(
        select(ImportStagedRow).where(ImportStagedRow.batch_id == batch.id).order_by(ImportStagedRow.row_number)
    ).scalars().all()

    # Existing posted source keys of the same batch_type for cross-batch automatic deduplication
    entity_filter = []
    if batch.batch_type in {"invoice_input", "invoice_output", "bank_statement"}:
        if batch.entity_id is not None:
            entity_filter.append(or_(ImportBatch.entity_id == batch.entity_id, ImportBatch.entity_id.is_(None)))
    posted_rows = db.execute(
        select(ImportStagedRow.source_key, ImportStagedRow.normalized_data, ImportBatch.summary_json)
        .join(ImportBatch, ImportBatch.id == ImportStagedRow.batch_id)
        .where(
            ImportBatch.status == "posted",
            ImportBatch.batch_type == batch.batch_type,
            ImportBatch.id != batch.id,
            ImportStagedRow.source_key.is_not(None),
            *entity_filter,
        )
    ).all()
    posted_keys = {
        sk for sk, nd, _ in posted_rows if sk and not bool((nd or {}).get("dedup_skipped"))
    }

    incomplete_bank_serials = set()
    if batch.batch_type == "bank_statement":
        incomplete_bank_serials = {str((nd or {}).get("source_key") or sk).strip()
                                   for sk, nd, summary in posted_rows
                                   if not (nd or {}).get("dedup_skipped") and not projected_identity(nd, summary)}
        posted_keys.update(k for sk, nd, summary in posted_rows
                           if not (nd or {}).get("dedup_skipped")
                           and (k := projected_identity(nd, summary)))

    seen_in_batch: set[str] = set()
    valid_count = 0
    warning_count = 0
    non_dedup_warning_count = 0
    unacked_warning_count = 0
    error_count = 0
    dedup_skipped_count = 0
    effective_new_rows = 0
    effective_total_amount = Decimal("0")
    raw_total_amount = Decimal("0")
    cross_year_dates: list[str] = []

    for row in staged_rows:
        msgs: list[str] = []
        status = "valid"
        has_non_dedup_warning = False
        norm = dict(row.normalized_data or {})
        norm.pop("dedup_skipped", None)
        norm.pop("auto_dedup_acknowledged", None)

        # Currency validation
        curr = str(norm.get("currency") or "CNY").strip().upper() or "CNY"
        norm["currency"] = curr
        if curr != "CNY" or curr not in currencies:
            status = "error"
            msgs.append(f"仅支持人民币 CNY，当前币种: {curr}")
            minor_unit = 2
        else:
            minor_unit = currencies[curr]

        # Strict Decimal money validation & negative/red-offset warning
        quantized_amt: Decimal | None = None
        raw_amt = str(norm.get("amount", "")).replace(",", "").strip()
        if not raw_amt:
            status = "error"
            msgs.append("金额字段为空")
        else:
            try:
                parsed_amt = parse_decimal(raw_amt, field_name="amount")
                quantized_amt = quantize_money(parsed_amt, minor_unit=minor_unit, field_name="amount")
                norm["amount_normalized"] = str(quantized_amt)
                raw_total_amount += quantized_amt
                if parsed_amt != quantized_amt and status != "error":
                    status = "warning"
                    has_non_dedup_warning = True
                    msgs.append(f"金额尾差自动按 {curr}({minor_unit}位) 舍入：{raw_amt} → {quantized_amt}，需人工确认")
                if quantized_amt < Decimal("0") and status != "error":
                    status = "warning"
                    has_non_dedup_warning = True
                    msgs.append(f"红冲/负数金额 ({quantized_amt})，请确认已关联蓝字原单")
            except ValueError as exc:
                status = "error"
                msgs.append(f"非法数值格式: {exc}")

        # Filename year vs document date cross-year warning
        biz_date = str(norm.get("biz_date", "")).strip()
        if file_year and file_year_min is not None and file_year_max is not None and biz_date:
            dm = re.match(r"^(20\d{2})", biz_date)
            if dm and not (file_year_min <= int(dm.group(1)) <= file_year_max):
                cross_year_dates.append(biz_date)
                if status != "error":
                    status = "warning"
                    has_non_dedup_warning = True
                msgs.append(f"文件名年份({file_year})与单据日期({biz_date})跨年不一致，请核实归属期间")

        # Direction isolation check
        direction = str(norm.get("direction", "")).strip().lower()
        if batch.batch_type == "invoice_input" and direction in {"sales", "output", "销项"}:
            status = "error"
            msgs.append("方向隔离拦截：进项发票批次禁止混入销项方向记录")
        elif batch.batch_type == "invoice_output" and direction in {"purchase", "input", "进项"}:
            status = "error"
            msgs.append("方向隔离拦截：销项发票批次禁止混入进项方向记录")

        if batch.batch_type == "bank_statement" and not norm.get("bank_identity_v2") and status != "error":
            status = "warning"
            has_non_dedup_warning = True
            msgs.append("缺少完整交易秒级时间、本方账户、流水号或收支方向；旧式流水号需人工核对")
        elif batch.batch_type == "bank_statement" and str(norm.get("source_key") or "").strip() in incomplete_bank_serials and status != "error":
            status = "warning"
            has_non_dedup_warning = True
            msgs.append("历史同流水号记录缺少完整判重字段，请核对是否重复")

        # Automatic deduplication on source_key (within batch or against posted batches)
        is_dedup = False
        if row.source_key:
            collision = row.source_key in posted_keys or (
                batch.batch_type != "sales_ledger" and row.source_key in seen_in_batch
            )
            if collision and batch.batch_type == "bank_statement" and not norm.get("bank_identity_v2"):
                status = "error"
                msgs.append("同流水号存在记录，但缺少完整判重字段，禁止自动跳过；请补齐并重新映射")
            elif collision:
                is_dedup = True
                norm["dedup_skipped"] = True
                dedup_skipped_count += 1
                if status != "error":
                    status = "warning"
                msgs.append(f"自动去重跳过：来源键 {row.source_key} 已存在，正式入库时不会重复记账")
            seen_in_batch.add(row.source_key)
        elif status != "error":
            status = "warning"
            has_non_dedup_warning = True
            msgs.append("缺少唯一来源键(source_key)，建议人工核对防重后勾选确认")

        if status != "error" and not is_dedup:
            effective_new_rows += 1
            if quantized_amt is not None:
                effective_total_amount += quantized_amt

        auto_ack = is_dedup and not has_non_dedup_warning and status == "warning"
        if auto_ack:
            norm["auto_dedup_acknowledged"] = True

        row.normalized_data = norm
        row.validation_status = status
        row.validation_messages = msgs
        row.user_acknowledged = auto_ack
        if status == "valid":
            valid_count += 1
        elif status == "warning":
            warning_count += 1
            if has_non_dedup_warning:
                non_dedup_warning_count += 1
            if not auto_ack:
                unacked_warning_count += 1
        else:
            error_count += 1

    cross_year_warning: str | None = None
    if file_year and cross_year_dates:
        d_min = min(cross_year_dates)
        d_max = max(cross_year_dates)
        date_span = d_min if d_min == d_max else f"{d_min} ~ {d_max}"
        cross_year_warning = f"文件名年份({file_year})与单据日期({date_span})跨年不一致，共 {len(cross_year_dates)} 条"

    before = {"status": batch.status}
    is_all_duplicates = (
        error_count == 0
        and len(staged_rows) > 0
        and effective_new_rows == 0
        and dedup_skipped_count == len(staged_rows)
    )

    if is_all_duplicates:
        batch.status = "dedup_archived"
        processing_outcome = "all_duplicates_archived"
        outcome_note = (
            f"原件已不可变归档；自动加工检测到全部 {dedup_skipped_count} 条记录已在历史入账批次中存在，"
            "已自动去重跳过（有效新增 0 条，不影响下游账务）"
        )
    else:
        batch.status = "validated"
        if error_count > 0:
            processing_outcome = "blocked_by_errors"
            outcome_note = f"检测到 {error_count} 条阻断错误，请修正原件后重新上传"
        elif unacked_warning_count > 0:
            processing_outcome = "needs_warning_review"
            outcome_note = (
                f"有效新增 {effective_new_rows} 条（自动去重跳过 {dedup_skipped_count} 条），"
                f"另有 {unacked_warning_count} 条财务预警待复核确认"
            )
        else:
            processing_outcome = "ready_to_confirm"
            outcome_note = (
                f"自动加工通过：有效新增 {effective_new_rows} 条（自动去重跳过 {dedup_skipped_count} 条），"
                "可直接一键确认入库"
            )

    batch.valid_rows = valid_count
    batch.error_rows = error_count
    batch.summary_json = {
        **(batch.summary_json or {}),
        "effective_new_rows": effective_new_rows,
        "warning_rows": warning_count,
        "non_dedup_warning_rows": non_dedup_warning_count,
        "unacked_warning_rows": unacked_warning_count,
        "dedup_skipped_rows": dedup_skipped_count,
        "cross_year_warning": cross_year_warning,
        "processing_outcome": processing_outcome,
        "outcome_note": outcome_note,
        "total_amount": str(effective_total_amount),
        "raw_total_amount": str(raw_total_amount),
    }
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.auto_dedup_archive" if is_all_duplicates else "import_batch.validate",
        resource_type="import_batch",
        resource_id=batch.id,
        before_snapshot=before,
        after_snapshot={
            "status": batch.status,
            "valid_rows": valid_count,
            "effective_new_rows": effective_new_rows,
            "warning_rows": warning_count,
            "non_dedup_warning_rows": non_dedup_warning_count,
            "dedup_skipped_rows": dedup_skipped_count,
            "error_rows": error_count,
            "cross_year_warning": cross_year_warning,
            "processing_outcome": processing_outcome,
            "total_amount": str(effective_total_amount),
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)
    return batch


def _refresh_unacked_summary(db: Session, batch: ImportBatch) -> None:
    remaining = db.execute(
        select(ImportStagedRow.id).where(
            ImportStagedRow.batch_id == batch.id,
            ImportStagedRow.validation_status == "warning",
            ImportStagedRow.user_acknowledged.is_(False),
        )
    ).all()
    unacked_cnt = len(remaining)
    summary = dict(batch.summary_json or {})
    summary["unacked_warning_rows"] = unacked_cnt
    if batch.status == "validated" and batch.error_rows == 0:
        summary["processing_outcome"] = "ready_to_confirm" if unacked_cnt == 0 else "needs_warning_review"
    batch.summary_json = summary


def acknowledge_staged_row(
    db: Session,
    *,
    batch_id: int,
    row_id: int,
    acknowledged: bool,
    actor: CurrentUser,
) -> ImportStagedRow:
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch or batch.status != "validated":
        raise AppError("INVALID_BATCH_STATE", "仅已校验(validated)批次允许逐行人工确认", status_code=409)
    row = db.execute(
        select(ImportStagedRow).where(ImportStagedRow.id == row_id, ImportStagedRow.batch_id == batch_id)
    ).scalar_one_or_none()
    if not row:
        raise AppError("STAGED_ROW_NOT_FOUND", "待确认行不存在", status_code=404)
    row.user_acknowledged = acknowledged
    db.flush()
    _refresh_unacked_summary(db, batch)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_row.acknowledge",
        resource_type="import_staged_row",
        resource_id=row.id,
        after_snapshot={"batch_id": batch_id, "row_number": row.row_number, "acknowledged": acknowledged},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(row)
    return row


def acknowledge_all_warnings(db: Session, *, batch_id: int, actor: CurrentUser) -> ImportBatch:
    """Batch-acknowledge all warning rows after operator reviews summary & deduplication counts."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch or batch.status != "validated":
        raise AppError("INVALID_BATCH_STATE", "仅已校验(validated)批次允许批量确认预警", status_code=409)
    warn_rows = db.execute(
        select(ImportStagedRow).where(
            ImportStagedRow.batch_id == batch.id,
            ImportStagedRow.validation_status == "warning",
            ImportStagedRow.user_acknowledged.is_(False),
        )
    ).scalars().all()
    for r in warn_rows:
        r.user_acknowledged = True
    db.flush()
    _refresh_unacked_summary(db, batch)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.acknowledge_all",
        resource_type="import_batch",
        resource_id=batch.id,
        after_snapshot={"acknowledged_warnings": len(warn_rows)},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)
    return batch


def confirm_import_batch(db: Session, *, batch_id: int, note: str | None, actor: CurrentUser) -> ImportBatch:
    """Stage 5: Mandatory human confirmation gate before any batch can be posted."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    if batch.batch_type.startswith("invoice_register_"):
        raise AppError("INVOICE_DEDICATED_WORKFLOW", "发票专用批次必须在发票税务页面确认，不能使用通用加工", status_code=409)
    if batch.status != "validated":
        raise AppError("INVALID_BATCH_STATE", f"仅已校验(validated)批次允许人工确认（当前：{batch.status}）", status_code=409)
    if batch.error_rows > 0:
        raise AppError("IMPORT_HAS_ERRORS", f"存在 {batch.error_rows} 条错误行，禁止确认入库", status_code=409)

    unacked = db.execute(
        select(ImportStagedRow).where(
            ImportStagedRow.batch_id == batch.id,
            ImportStagedRow.validation_status == "warning",
            ImportStagedRow.user_acknowledged.is_(False),
        )
    ).scalars().all()
    if unacked:
        raise AppError(
            "UNACKNOWLEDGED_WARNINGS",
            f"尚有 {len(unacked)} 条预警差异行未逐行人工勾选确认，禁止确认批次",
            status_code=409,
        )

    before = {"status": batch.status}
    batch.status = "confirmed"
    batch.confirmed_by = actor.id
    batch.confirmed_at = datetime.now(timezone.utc)
    if note:
        batch.summary_json = {**(batch.summary_json or {}), "confirm_note": note}
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.confirm",
        resource_type="import_batch",
        resource_id=batch.id,
        before_snapshot=before,
        after_snapshot={"status": "confirmed", "confirmed_by": actor.username, "note": note},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)
    return batch


def post_import_batch(db: Session, *, batch_id: int, actor: CurrentUser, storage: StorageBackend | None = None) -> ImportBatch:
    """Stage 6: Final formal commit (hard-blocked unless Stage 5 human confirmation completed)."""
    batch = db.scalar(select(ImportBatch).where(ImportBatch.id == batch_id)
                      .with_for_update().execution_options(populate_existing=True))
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    if batch.batch_type.startswith("invoice_register_"):
        raise AppError("INVOICE_DEDICATED_WORKFLOW", "发票专用批次必须在发票税务页面确认，不能使用通用加工", status_code=409)
    sync = storage is not None and storage.backend_name == "r2" and batch.batch_type in ("sales_ledger", "bank_statement")
    if batch.status == "posted":
        if sync and not (batch.summary_json or {}).get("business_sync"):
            _sync_business(db, batch, actor, storage)
            db.commit()
        return batch
    if batch.status != "confirmed" or batch.confirmed_by is None or batch.confirmed_at is None:
        raise AppError(
            "CONFIRMATION_REQUIRED",
            f"禁止跳过第 5 步人工确认直接入库（当前状态：{batch.status}）",
            status_code=409,
        )

    before = {"status": batch.status}
    batch.status = "posted"
    batch.posted_by = actor.id
    batch.posted_at = datetime.now(timezone.utc)
    if sync:
        _sync_business(db, batch, actor, storage)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.post",
        resource_type="import_batch",
        resource_id=batch.id,
        before_snapshot=before,
        after_snapshot={"status": "posted", "posted_by": actor.username},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)
    return batch


def confirm_and_post_import_batch(
    db: Session,
    *,
    batch_id: int,
    note: str | None,
    acknowledge_warnings: bool,
    actor: CurrentUser,
    storage: StorageBackend | None = None,
) -> ImportBatch:
    """One-click Stage 5 human confirmation + Stage 6 formal posting (never bypasses Stage 5 gates)."""
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    if batch.status == "posted":
        return post_import_batch(db, batch_id=batch_id, actor=actor, storage=storage)
    if batch.status == "dedup_archived":
        raise AppError(
            "DEDUP_ARCHIVED_NO_NEW_ROWS",
            "该批次已全量自动去重归档（有效新增 0 条），原件已留档备查，无需重复入库",
            status_code=409,
        )
    if batch.status == "validated" and acknowledge_warnings and batch.error_rows == 0:
        acknowledge_all_warnings(db, batch_id=batch_id, actor=actor)
    if batch.status == "validated":
        confirm_import_batch(db, batch_id=batch_id, note=note or "复核自动加工汇总后确认并入库", actor=actor)
    return post_import_batch(db, batch_id=batch_id, actor=actor, storage=storage)


def reject_import_batch(db: Session, *, batch_id: int, reason: str, actor: CurrentUser) -> ImportBatch:
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    if batch.status == "posted":
        raise AppError("ALREADY_POSTED", "已正式入库的批次不可驳回，请通过后续红冲流程处理", status_code=409)

    before = {"status": batch.status}
    batch.status = "rejected"
    batch.rejected_reason = reason.strip()
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="import_batch.reject",
        resource_type="import_batch",
        resource_id=batch.id,
        before_snapshot=before,
        after_snapshot={"status": "rejected", "reason": batch.rejected_reason},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(batch)
    return batch
