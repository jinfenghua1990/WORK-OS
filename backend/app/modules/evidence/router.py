from __future__ import annotations

import logging
from urllib.parse import quote
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.storage import StorageBackend, compute_sha256, get_storage_backend
from app.modules.evidence import service
from app.core.archive_layout import CATEGORY_DIR_LABELS, GROUPS, archive_group
from app.modules.evidence.raw_payloads import RawPayloadReader
from app.modules.evidence.original_view import original_grid, summarize_raw
from app.modules.evidence.models import (
    EvidenceFile,
    EvidenceLink,
    ImportBatch,
    ImportMappingTemplate,
    ImportRawRow,
    ImportStagedRow,
)
from app.modules.evidence.schemas import (
    EvidenceFileOut,
    EvidenceLinkCreateRequest,
    EvidenceLinkOut,
    EvidenceProcessingInfo,
    EvidenceProcessRequest,
    EvidenceUploadResponse,
    ImportAcknowledgeRequest,
    ImportBatchDetailOut,
    ImportBatchOut,
    ImportConfirmAndPostRequest,
    ImportConfirmRequest,
    ImportMapRequest,
    ImportRawRowOut,
    ImportRejectRequest,
    ImportStagedRowOut,
    ImportTemplateOut,
)
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.foundation.service import write_audit_log

router = APIRouter(prefix="/api/v1/evidence", tags=["evidence"])

WRITE_ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")
CONFIRM_ROLES = ("owner", "finance_approver", "finance_clerk")
CONTRACT_CATEGORY = "conference_contract"
CONTRACT_TARGET = "conference_contract_attachment"


def get_storage() -> StorageBackend:
    return get_storage_backend(get_settings())


@router.get("/status")
def evidence_status() -> dict[str, object]:
    return {"module": "evidence", "layer": "L1", "stage": 1, "status": "ready"}


def _to_processing_info(batch: ImportBatch) -> EvidenceProcessingInfo:
    s = batch.summary_json or {}
    dedup = int(s.get("dedup_skipped_rows", 0) or 0)
    eff = s.get("effective_new_rows")
    if eff is None:
        eff = max(0, batch.total_rows - dedup - batch.error_rows)
    non_dedup_warn = s.get("non_dedup_warning_rows")
    if non_dedup_warn is None:
        non_dedup_warn = max(0, int(s.get("warning_rows", 0) or 0) - dedup)
    return EvidenceProcessingInfo(
        batch_id=batch.id,
        batch_code=batch.batch_code,
        batch_type=batch.batch_type,
        status=batch.status,
        total_rows=batch.total_rows,
        effective_new_rows=int(eff),
        dedup_skipped_rows=dedup,
        non_dedup_warning_rows=int(non_dedup_warn),
        error_rows=batch.error_rows,
        cross_year_warning=s.get("cross_year_warning"),
        outcome_note=s.get("outcome_note"),
    )


@router.get("/files", response_model=list[EvidenceFileOut])
def list_evidence_files(
    category: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    verify_storage: bool = Query(default=True),
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> list[EvidenceFileOut]:
    stmt = select(EvidenceFile).order_by(EvidenceFile.id.desc()).limit(limit)
    if category:
        stmt = stmt.where(EvidenceFile.file_category == category)
    if not _.roles.intersection(CONFIRM_ROLES):
        stmt = stmt.where(EvidenceFile.file_category != CONTRACT_CATEGORY)
    rows = db.execute(stmt).scalars().all()
    if not rows:
        return []

    file_ids = [r.id for r in rows]
    batches = db.execute(
        select(ImportBatch)
        .where(ImportBatch.evidence_file_id.in_(file_ids))
        .order_by(ImportBatch.id.desc())
    ).scalars().all()
    latest_batch_by_file: dict[int, ImportBatch] = {}
    for b in batches:
        if b.evidence_file_id not in latest_batch_by_file:
            latest_batch_by_file[b.evidence_file_id] = b

    exists_map: dict[str, bool | None] = {}
    if verify_storage:
        from app.core.storage import check_exists_many
        keys = [r.object_key for r in rows if r.storage_backend == storage.backend_name]
        exists_map = check_exists_many(storage, keys)

    out: list[EvidenceFileOut] = []
    for r in rows:
        item = EvidenceFileOut.model_validate(r)
        if verify_storage and r.storage_backend == storage.backend_name:
            item.storage_exists = exists_map.get(r.object_key)
        b = latest_batch_by_file.get(r.id)
        if b is not None:
            item.processing = _to_processing_info(b)
        out.append(item)
    return out


def _audit_evidence_read(db: Session, actor: CurrentUser, action: str, resource_id: str | int, details: dict | None = None) -> None:
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username, action=action,
                    resource_type="evidence_file", resource_id=resource_id, after_snapshot=details,
                    ip_address=actor.ip_address)
    db.commit()


class EvidenceRemovalScope(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=20)


class EvidenceRemovalExecute(EvidenceRemovalScope):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(max_length=32)
    reason: str = Field(min_length=1, max_length=500)


@router.post("/removal/preview")
def preview_evidence_removal(payload: EvidenceRemovalScope, db: Session = Depends(get_db),
                             _: CurrentUser = Depends(require_roles("owner"))) -> dict:
    from app.modules.evidence import removal
    return removal.preview(db, payload.file_ids)


@router.post("/removal/execute")
def execute_evidence_removal(payload: EvidenceRemovalExecute, db: Session = Depends(get_db),
                             storage: StorageBackend = Depends(get_storage),
                             actor: CurrentUser = Depends(require_roles("owner"))) -> dict:
    from app.modules.evidence import removal
    return removal.execute(db, storage, payload.file_ids, payload.fingerprint, payload.confirmation, payload.reason, actor)


def _monthly_progress_data(db: Session, actor: CurrentUser, year: int) -> tuple[dict, dict]:
    from app.core.archive_layout import archive_group
    stmt = select(EvidenceFile.id, EvidenceFile.file_category, EvidenceFile.period_code,
                  EvidenceFile.period_source, EvidenceFile.storage_backend, EvidenceFile.verified_at,
                  ImportBatch.batch_type, ImportBatch.status, ImportBatch.error_rows,
                  ImportBatch.summary_json["processing_outcome"].astext).outerjoin(
        ImportBatch, ImportBatch.evidence_file_id == EvidenceFile.id)
    if not actor.roles.intersection(CONFIRM_ROLES):
        stmt = stmt.where(EvidenceFile.file_category != CONTRACT_CATEGORY)
    periods = {}
    seen = {}
    for file_id, category, code, source, storage, verified_at, batch_type, status, errors, outcome in db.execute(stmt):
        group = archive_group(category)
        if group.startswith("items_"):
            continue
        if code == "INIT" and year == 2026:
            key = code
        elif code and code.startswith(f"{year}-"):
            key = code
        elif code in (None, "MIXED"):
            key = code or "UNVERIFIED"
        else:
            continue
        v = seen.setdefault((key, group, file_id), {"verified": source in ("validated_upload", "legacy_raw") and storage == "r2" and verified_at is not None,
                                "processed": False, "error": False})
        if batch_type != "archive_raw" and status:
            v["processed"] |= status in ("posted", "dedup_archived")
            v["error"] |= bool(errors) or (status == "rejected" and outcome != "manual_cleanup")
    for (key, group, _), v in seen.items():
        cell = periods.setdefault(key, {}).setdefault(group, {"files": 0, "verified": 0, "processed": 0, "errors": 0})
        cell["files"] += 1
        cell["verified"] += int(v["verified"])
        cell["processed"] += int(v["processed"])
        cell["errors"] += int(v["error"] and not v["processed"])
    from hashlib import sha256
    import json
    from app.modules.foundation.models import AuditLog
    required = ("bank", "input", "output")
    # Compare the precise set of source files, not just the number of files.
    fingerprints = {}
    for code in (["INIT"] if year == 2026 else []) + [f"{year}-{m:02}" for m in range(1, 13)]:
        facts = sorted((group, fid, v["verified"]) for (key, group, fid), v in seen.items()
                       if key == code and group in required)
        fingerprints[code] = sha256(json.dumps(facts, separators=(",", ":")).encode()).hexdigest()
    audits = db.scalars(select(AuditLog).where(
        AuditLog.action == "evidence.monthly_confirm",
        AuditLog.resource_type == "evidence_period",
        AuditLog.resource_id.in_(list(fingerprints)),
    ).order_by(AuditLog.id.desc())).all()
    reviews = {}
    for audit in audits:
        if audit.resource_id in reviews:
            continue
        snapshot = audit.after_snapshot or {}
        reviews[audit.resource_id] = {
            "valid": snapshot.get("fingerprint") == fingerprints[audit.resource_id],
            "no_activity": snapshot.get("no_activity", []),
            "confirmed_at": audit.created_at.isoformat(),
            "confirmed_by": audit.actor_username,
        }
    return {"year": year, "periods": periods, "reviews": reviews,
            "can_confirm": bool(actor.roles.intersection({"owner", "finance_approver"}))}, fingerprints


@router.get("/monthly-progress")
def monthly_progress(
    year: int = Query(ge=2026, le=2100),
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return _monthly_progress_data(db, actor, year)[0]


class MonthlyEvidenceConfirmation(BaseModel):
    no_activity: list[str] = Field(default_factory=list, max_length=3)


@router.post("/monthly-progress/{period}/confirm")
def confirm_monthly_evidence(
    period: str, payload: MonthlyEvidenceConfirmation,
    actor: CurrentUser = Depends(require_roles("owner", "finance_approver")),
    db: Session = Depends(get_db),
) -> dict:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from app.modules.evidence.periods import bounds
    _, end = bounds(period)
    if end >= datetime.now(ZoneInfo("Asia/Shanghai")).date():
        raise AppError("PERIOD_NOT_ENDED", "期间尚未结束，不能确认整月凭证完整", status_code=422)
    year = 2026 if period == "INIT" else int(period[:4])
    required = {"bank", "input", "output"}
    no_activity = set(payload.no_activity)
    if not no_activity.issubset(required):
        raise AppError("INVALID_CATEGORY", "无发生类别不正确", status_code=422)
    data, fingerprints = _monthly_progress_data(db, actor, year)
    cells = data["periods"].get(period, {})
    for group in required:
        cell = cells.get(group, {})
        count = cell.get("files", 0)
        if group in no_activity:
            if count:
                raise AppError("MONTHLY_NO_ACTIVITY_CONFLICT", "已有归档文件，不能标记为无发生", status_code=422)
        elif not count or cell.get("verified") != count:
            raise AppError("MONTHLY_EVIDENCE_INCOMPLETE", "财务凭证缺失或尚未核验，请补齐或明确选择无发生", status_code=422)
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                    action="evidence.monthly_confirm", resource_type="evidence_period", resource_id=period,
                    after_snapshot={"fingerprint": fingerprints[period], "no_activity": sorted(no_activity)},
                    ip_address=actor.ip_address)
    db.commit()
    return {"confirmed": True}


@router.get("/archive-batches")
def archive_batches(
    category: str = "all",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=100),
    year: int | None = Query(default=None, ge=1900, le=2100),
    period: str = Query(default="all", max_length=16),
    search: str = Query(default="", max_length=160),
    status: str = Query(default="all", max_length=24),
    processing: bool = False,
    verify_storage: bool = Query(default=True),
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> dict:
    """One entry per import batch, plus files which have no batch."""
    from sqlalchemy import func, or_, and_, false
    from app.modules.evidence.periods import bounds
    groups = GROUPS
    stmt = select(EvidenceFile, ImportBatch).outerjoin(ImportBatch, ImportBatch.evidence_file_id == EvidenceFile.id)
    if not actor.roles.intersection(CONFIRM_ROLES):
        stmt = stmt.where(EvidenceFile.file_category != CONTRACT_CATEGORY)
    if period == "UNVERIFIED":
        stmt = stmt.where(EvidenceFile.period_code.is_(None))
    elif period in ("INIT", "MIXED"):
        stmt = stmt.where(EvidenceFile.period_code == period)
    elif period != "all":
        bounds(period)  # validate input
        stmt = stmt.where(EvidenceFile.period_code == period)
    elif year is not None:
        year_start, year_end = date(year, 1, 1), date(year, 12, 31)
        clauses = [and_(EvidenceFile.period_start <= year_end, EvidenceFile.period_end >= year_start),
                   EvidenceFile.period_code.like(f"{year}-%"), EvidenceFile.period_code.is_(None)]
        if year == 2026:
            clauses.append(EvidenceFile.period_code == "INIT")
        stmt = stmt.where(or_(*clauses))
    if search.strip():
        stmt = stmt.where(func.lower(EvidenceFile.original_filename).contains(search.strip().lower(), autoescape=True))
    if status != "all":
        if status == "unprocessed":
            stmt = stmt.where(ImportBatch.id.is_(None))
        elif status in {"uploaded", "mapped", "validated", "confirmed", "posted", "dedup_archived", "rejected"}:
            stmt = stmt.where(ImportBatch.status == status)
        else:
            raise AppError("INVALID_FILTER", "无效的加工状态", status_code=422)
    if category == "all" and not processing:
        # A raw parse and a business batch still refer to one original.
        file_count = func.count(EvidenceFile.id.distinct())
        clauses = [file_count.filter(EvidenceFile.file_category.in_(values)).label(name)
                   for name, values in groups.items()]
        clauses.append(file_count.filter(EvidenceFile.file_category.not_in(
            tuple(c for group in groups.values() for c in group))).label("other"))
        counts = dict(db.execute(stmt.with_only_columns(*clauses, maintain_column_froms=True)).mappings().one())
        _audit_evidence_read(db, actor, "evidence.archive_list", category)
        return {"total": sum(counts.values()), "items": [], "category_counts": counts, "counts_by_file": True}
    if processing:
        stmt = stmt.where(EvidenceFile.file_category.not_in((
            "item_archive", "consumable_archive", CONTRACT_CATEGORY,
            "erp_goods_receipt", "purchase_inbound_finished", "purchase_inbound_consumable",
        )))
    if category == "purchase":
        stmt = stmt.where(EvidenceFile.file_category.in_(GROUPS["purchase_finished"] + GROUPS["purchase_consumable"]))
    elif category == "purchase_finished":
        stmt = stmt.where(EvidenceFile.file_category.in_(GROUPS["purchase_finished"]))
    elif category == "purchase_consumable":
        stmt = stmt.where(EvidenceFile.file_category.in_(GROUPS["purchase_consumable"]))
    elif category == "items_finished":
        stmt = stmt.where(EvidenceFile.file_category == "item_archive")
    elif category == "items_consumable":
        stmt = stmt.where(EvidenceFile.file_category == "consumable_archive")
    elif category in groups:
        stmt = stmt.where(EvidenceFile.file_category.in_(groups[category]))
    elif category == "other":
        stmt = stmt.where(EvidenceFile.file_category.not_in(tuple(c for group in groups.values() for c in group) + ("item_archive", "consumable_archive")))
    elif category == "sale":
        # Legacy alias kept empty so unrefreshed clients requesting category=sale
        # neither error nor leak unfiltered files; sales_outbound now belongs to sales_ledger.
        stmt = stmt.where(false())
    elif category != "all":
        raise AppError("INVALID_FILTER", "无效的凭证分类", status_code=422)
    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    pairs = db.execute(stmt.order_by(func.coalesce(ImportBatch.created_at, EvidenceFile.created_at).desc(),
                                      EvidenceFile.id.desc(), ImportBatch.id.desc()).offset(offset).limit(limit)).all()
    ids = [b.id for _, b in pairs if b and b.batch_type != "archive_raw" and "original_summary" not in (b.summary_json or {})]
    raw_by_batch: dict[int, list[dict]] = {}
    if ids and not processing:
        reader = RawPayloadReader(storage)
        rows = list(db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(ids))
                                .order_by(ImportRawRow.batch_id, ImportRawRow.row_number)))
        for row, payload in zip(rows, reader.iter_rows(rows), strict=True):
            raw_by_batch.setdefault(row.batch_id, []).append(payload)
    exists_map: dict[str, bool | None] = {}
    if verify_storage and pairs:
        from app.core.storage import check_exists_many
        keys = [file.object_key for file, _ in pairs if file.storage_backend == storage.backend_name]
        exists_map = check_exists_many(storage, keys)
    items = []
    for file, batch in pairs:
        item = EvidenceFileOut.model_validate(file)
        if verify_storage and file.storage_backend == storage.backend_name:
            item.storage_exists = exists_map.get(file.object_key)
        summary = None
        if batch:
            item.processing = _to_processing_info(batch)
            summary = (batch.summary_json or {}).get("original_summary")
            if summary is None and batch.id in raw_by_batch:
                summary = summarize_raw(raw_by_batch[batch.id], batch.batch_type)
        items.append({"file": item, "batch": ImportBatchOut.model_validate(batch) if batch else None, "original_summary": summary})
    _audit_evidence_read(db, actor, "evidence.archive_list", category, {"offset": offset, "limit": limit})
    return {"total": total, "items": items, "processing": processing}


@router.get("/storage-status")
def evidence_storage_status(
    file_ids: Annotated[list[int], Query(min_length=1, max_length=50)],
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> dict[int, bool | None]:
    """Probe only the originals currently visible to the user, without changing data."""
    from app.core.storage import check_exists_many

    stmt = select(EvidenceFile).where(EvidenceFile.id.in_(set(file_ids)))
    if not actor.roles.intersection(CONFIRM_ROLES):
        stmt = stmt.where(EvidenceFile.file_category != CONTRACT_CATEGORY)
    files = list(db.scalars(stmt))
    keys = [f.object_key for f in files if f.storage_backend == storage.backend_name]
    exists = check_exists_many(storage, keys)
    _audit_evidence_read(db, actor, "evidence.storage_status", "visible_page", {"file_ids": [f.id for f in files]})
    return {f.id: exists.get(f.object_key) if f.storage_backend == storage.backend_name else None
            for f in files}


@router.get("/consistency/batches")
def check_original_consistency(
    after_id: int = Query(default=0, ge=0),
    limit: int = Query(default=3, ge=1, le=5),
    file_id: int | None = Query(default=None, gt=0),
    _: CurrentUser = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> dict:
    from app.modules.evidence.consistency import audit_batches
    return audit_batches(db, storage, after_id=after_id, limit=limit, file_id=file_id)


@router.get("/consistency/unreferenced-chunks")
def check_unreferenced_chunks(
    after_sha: str = Query(default="", pattern=r"^(|[0-9a-f]{64})$"),
    limit: int = Query(default=100, ge=1, le=200),
    _: CurrentUser = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
) -> dict:
    from app.modules.evidence.consistency import unreferenced_chunks
    return unreferenced_chunks(db, after_sha=after_sha, limit=limit)


@router.get("/files/{file_id}/original-grid")
def get_original_grid(
    file_id: int,
    sheet: int = Query(default=0, ge=0),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    actor: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> dict:
    file = db.get(EvidenceFile, file_id)
    if file and file.file_category == CONTRACT_CATEGORY and not actor.roles.intersection(CONFIRM_ROLES):
        raise AppError("FORBIDDEN", "请在有权限的会议合同中查看附件", status_code=403)
    ef, data = service.download_evidence_bytes(db, storage, file_id)
    try:
        result = original_grid(data, ef.original_filename, sheet, offset, limit)
    except Exception as exc:
        raise AppError("ORIGINAL_PREVIEW_UNAVAILABLE", "无法预览原件，请下载原文件查看", status_code=422) from exc
    _audit_evidence_read(db, actor, "evidence.preview", file_id, {"sheet": sheet, "offset": offset})
    return result


@router.post("/files/period-preview")
async def preview_evidence_period(
    file: UploadFile = File(...),
    file_category: str = Form(...),
    _: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
) -> dict:
    """Read-only period inference; never archive or create an import batch."""
    from app.modules.evidence.periods import inspect_upload, kind_for
    if not kind_for(file_category):
        raise AppError("PERIOD_REQUIRED", "非结构化附件请人工选择业务期间", status_code=422)
    return inspect_upload(await file.read(), file.filename or "unnamed.bin", file_category)


def _check_period_overlap(
    db: Session,
    *,
    file_category: str,
    period_metadata: dict | None,
    file_sha256: str,
) -> None:
    if not period_metadata:
        return
    start = period_metadata.get("period_start")
    end = period_metadata.get("period_end")
    if start is None or end is None:
        return
    group = archive_group(file_category)
    if group not in {"bank", "input", "output", "sales_ledger"}:
        return
    raw_conflicts = db.scalars(
        select(EvidenceFile)
        .where(
            EvidenceFile.file_category.in_(GROUPS[group]),
            EvidenceFile.sha256 != file_sha256,
            EvidenceFile.period_start.is_not(None),
            EvidenceFile.period_end.is_not(None),
            EvidenceFile.period_start <= end,
            EvidenceFile.period_end >= start,
        )
        .order_by(EvidenceFile.period_start, EvidenceFile.id)
        .limit(3)
    ).all()
    conflicts = list(raw_conflicts) if isinstance(raw_conflicts, (list, tuple)) else []
    if not conflicts:
        return
    label = CATEGORY_DIR_LABELS.get(group, file_category)
    conflict_desc = "、".join(
        f"{c.original_filename}（{c.period_start} ～ {c.period_end}）" for c in conflicts
    )
    raise AppError(
        "PERIOD_OVERLAP",
        f"检测到时间范围重叠：已有「{label}」原件 {conflict_desc} 与本次文件日期（{start} ～ {end}）存在重合。"
        "为保证该时间段原件唯一性，请先在原始凭证中心删除重叠的旧文件后再重新导入。",
        status_code=409,
    )


def _resolve_purchase_warehouse(
    db: Session,
    *,
    entity_id: int,
    norm_rows: list[dict[str, str]],
    item_type: str,
    explicit_warehouse_id: int | None = None,
):
    from app.modules.coffee import service as coffee_service
    from app.modules.coffee.models import Item, Warehouse

    wh_names = list(dict.fromkeys([r.get("入库仓库", "").strip() for r in norm_rows if r.get("入库仓库", "").strip()]))
    if len(wh_names) > 1:
        raise AppError("WAREHOUSE_AMBIGUOUS", f"文件包含多个收货仓库（{'、'.join(wh_names)}），请在采购入库页面分仓导入", status_code=400)
    wh_stmt = select(Warehouse).where(Warehouse.entity_id == entity_id, Warehouse.is_active.is_(True))
    if explicit_warehouse_id is not None:
        wh = db.scalar(wh_stmt.where(Warehouse.id == explicit_warehouse_id).limit(1))
        if wh is None:
            raise AppError("WAREHOUSE_INVALID", "所选收货仓库不存在、已停用或不属于当前经营主体", status_code=400)
        if len(wh_names) == 1 and wh.name != wh_names[0]:
            raise AppError("WAREHOUSE_MISMATCH", f"文件中收货仓为「{wh_names[0]}」，与所选收货仓「{wh.name}」不一致", status_code=400)
        return wh
    if len(wh_names) == 1:
        wh = db.scalar(wh_stmt.where(Warehouse.name == wh_names[0]).limit(1))
        if wh is None:
            raise AppError("WAREHOUSE_NOT_FOUND", f"找不到匹配的收货仓库：{wh_names[0]}", status_code=400)
        return wh
    # No explicit warehouse or column in file: infer from matched items' logical_warehouse_id first,
    # then fall back to item_type's default receiving warehouse (e.g. 耗材 -> B2C-河北工厂仓).
    sku_codes = {r.get("货品编号", "").strip() for r in norm_rows if r.get("货品编号", "").strip()}
    if sku_codes:
        item_wh_ids = {
            wid
            for wid in db.scalars(
                select(Item.logical_warehouse_id).where(
                    Item.entity_id == entity_id,
                    Item.sku_code.in_(sku_codes),
                    Item.is_active.is_(True),
                    Item.logical_warehouse_id.is_not(None),
                )
            )
        }
        if len(item_wh_ids) == 1:
            wh = db.scalar(wh_stmt.where(Warehouse.id == next(iter(item_wh_ids))).limit(1))
            if wh is not None:
                return wh
    default_wh_id = coffee_service.default_receiving_warehouse_id(db, entity_id, item_type)
    if default_wh_id is not None:
        wh = db.scalar(wh_stmt.where(Warehouse.id == default_wh_id).limit(1))
        if wh is not None:
            return wh
    wh = db.scalar(wh_stmt.order_by(Warehouse.id).limit(1))
    if wh is None:
        raise AppError("WAREHOUSE_NOT_FOUND", "找不到可用的收货仓库，请先配置仓库档案", status_code=400)
    return wh


@router.post("/files/upload", response_model=EvidenceUploadResponse, status_code=201)
async def upload_evidence_file(
    file: UploadFile = File(...),
    file_category: str = Form(default="general"),
    entity_id: int | None = Form(default=None),
    warehouse_id: int | None = Form(default=None),
    auto_process: bool = Form(default=True),
    require_r2: bool = Form(default=False),
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
    period_code: Annotated[str | None, Form()] = None,
) -> EvidenceUploadResponse:
    if file_category == CONTRACT_CATEGORY:
        raise AppError("CONTRACT_ATTACHMENT_ROUTE", "请从具体会议合同上传附件", status_code=422)
    requested_auto_process = auto_process
    if require_r2:
        if storage.backend_name != "r2":
            raise AppError("R2_REQUIRED", "当前未配置 R2 原件库，不能从原始凭证架构导入", status_code=409)
        # R2 processing is selected explicitly below. Do not use filename guesses.
        auto_process = False
    data = await file.read()
    filename = file.filename or "unnamed.bin"
    period_metadata = None
    expected = file_category.removeprefix("auto:") if file_category.startswith("auto:") else None
    is_auto_route = (file_category == "auto" or expected is not None)
    if is_auto_route:
        if not require_r2:
            raise AppError("R2_REQUIRED", "自动识别入口只允许 R2 归档", status_code=409)
        from app.modules.evidence.periods import detect_category
        from app.modules.foundation.models import Entity
        entities = db.scalars(select(Entity).where(Entity.is_active.is_(True))).all()
        file_category, detected_entity = detect_category(data, filename, entities)
        if expected is not None and expected != file_category:
            raise AppError("CATEGORY_MISMATCH", "文件与所选凭证类型不符，请核对上传行", status_code=422)
        if detected_entity is not None:
            if entity_id is not None and entity_id != detected_entity:
                raise AppError("EVIDENCE_ENTITY_CONFLICT", "文件所属主体与指定主体不一致", status_code=409)
            entity_id = detected_entity
    if require_r2 or period_code is not None:
        from app.modules.evidence.periods import inspect_upload
        period_metadata = inspect_upload(data, filename, file_category, None if is_auto_route else period_code)
        _check_period_overlap(
            db,
            file_category=file_category,
            period_metadata=period_metadata,
            file_sha256=compute_sha256(data),
        )
    if not require_r2 and period_code is None and get_settings().app_env == "production":
        if service.infer_batch_type(file_category, filename) == "sales_ledger":
            service.read_sales_workbook(data, filename)

    # Pre-validate business rules BEFORE saving anything to R2 / DB01 / DB02.
    # Invalid uploads must be rejected cleanly without polluting R2 or DB02.
    prevalidated_wh_id: int | None = None
    prevalidated_entity_id: int | None = None
    if require_r2 and service.is_tabular_filename(filename):
        pre_cat = file_category.removeprefix("import_")
        if pre_cat in ("purchase_inbound_finished", "purchase_inbound_consumable"):
            from app.modules.coffee import receipt_service
            from app.modules.foundation.models import Entity
            target_entity_id = entity_id
            if target_entity_id is None:
                target_entity_id = db.scalar(
                    select(Entity.id).where(Entity.is_active.is_(True)).order_by(Entity.id).limit(1)
                )
            if target_entity_id is None:
                raise AppError("ENTITY_REQUIRED", "未找到可用经营主体，请先配置经营主体", status_code=409)
            item_type = "consumable" if pre_cat == "purchase_inbound_consumable" else "finished"
            norm_rows = receipt_service._normalize_procurement_rows(receipt_service._parse_erp_rows(data, filename))
            wh = _resolve_purchase_warehouse(
                db,
                entity_id=target_entity_id,
                norm_rows=norm_rows,
                item_type=item_type,
                explicit_warehouse_id=warehouse_id,
            )
            receipt_service.import_erp_goods_receipts(
                db,
                entity_id=target_entity_id,
                warehouse_id=wh.id,
                raw_bytes=data,
                filename=filename,
                dry_run=True,
                auto_confirm=False,
                item_type=item_type,
                actor=actor,
                storage=storage,
            )
            prevalidated_wh_id = wh.id
            prevalidated_entity_id = target_entity_id
        elif pre_cat == "sales_ledger":
            from decimal import Decimal
            from app.core.precision import parse_decimal, quantize_qty
            from app.modules.coffee import service as coffee_service
            from app.modules.coffee.models import GoodsReceipt, GoodsReceiptLine, InventoryLot, SalesOrderLedger
            from app.modules.foundation.models import Entity
            target_entity_id = entity_id
            if target_entity_id is None:
                target_entity_id = db.scalar(
                    select(Entity.id).where(Entity.is_active.is_(True)).order_by(Entity.id).limit(1)
                )
            if target_entity_id is None:
                raise AppError("ENTITY_REQUIRED", "未找到可用经营主体，请先配置经营主体", status_code=409)
            parsed_sales = service._parse_import_rows(data, filename, "sales_ledger")
            if not parsed_sales:
                raise AppError("EMPTY_IMPORT_ROWS", "文件中未解析到任何有效数据行", status_code=400)
            uom_map = coffee_service._get_uom_map(db)
            grouped_sales: dict[str, list[dict]] = {}
            for r in parsed_sales:
                ono = str(
                    r.get("订单编号") or r.get("订单号") or r.get("网店订单号") or r.get("单据编号") or ""
                ).strip()
                if ono:
                    grouped_sales.setdefault(ono, []).append(r)
            existing_orders: set[str] = set()
            order_nos = list(grouped_sales.keys())
            for start in range(0, len(order_nos), 1000):
                existing_orders.update(
                    db.scalars(
                        select(SalesOrderLedger.order_no).where(
                            SalesOrderLedger.entity_id == target_entity_id,
                            SalesOrderLedger.order_no.in_(order_nos[start:start + 1000]),
                        )
                    )
                )
            missing_skus: set[str] = set()
            has_new_active_order = False
            required_by_item: dict[int, Decimal] = {}
            sku_by_item: dict[int, str] = {}
            item_cache: dict[str, object] = {}
            for ono, order_rows in grouped_sales.items():
                if ono in existing_orders:
                    continue
                first = order_rows[0]
                raw_status = str(first.get("订单状态") or first.get("状态") or "待核对").strip()
                is_cancelled = coffee_service._classify_order_dispatch_status(raw_status) == "skipped_cancelled"
                order_date = coffee_service._parse_iso_date(
                    first.get("下单时间") or first.get("订单日期") or first.get("销售日期")
                )
                if order_date is None:
                    raise AppError("INVALID_ORDER_DATE", f"{ono} 缺少有效订单日期，请核对原始销售单", status_code=400)
                ship_dates = set()
                for idx, r in enumerate(order_rows, start=1):
                    raw_ship = next(
                        (r[k] for k in ("实际出库日期", "实际出库时间", "出库日期", "出库时间", "发货时间", "发货日期")
                         if r.get(k) not in (None, "")),
                        None,
                    )
                    if raw_ship is not None:
                        parsed_ship = coffee_service._parse_iso_date(str(raw_ship))
                        if parsed_ship is None:
                            raise AppError("INVALID_SHIP_DATE", f"{ono} 出库日期无效", status_code=400)
                        ship_dates.add(parsed_ship)
                    try:
                        qty_raw = parse_decimal(
                            r.get("销售数量") or r.get("订单商品数量") or r.get("商品数量") or r.get("数量") or "1"
                        )
                    except (ValueError, ArithmeticError):
                        raise AppError("INVALID_OUTBOUND_QTY", f"{ono} 第 {idx} 行销售数量无效", status_code=400)
                    if qty_raw <= Decimal("0"):
                        continue
                    if is_cancelled:
                        continue
                    has_new_active_order = True
                    sku = str(
                        r.get("货品编码") or r.get("货品编号") or r.get("SKU") or r.get("商家编码") or r.get("sku_code") or ""
                    ).strip()
                    if not sku:
                        raise AppError("UNMATCHED_SALES_SKU", f"销售单 {ono} 第 {idx} 行缺少货品编码（SKU）", status_code=409)
                    if sku in item_cache:
                        it = item_cache[sku]
                    else:
                        it = coffee_service._resolve_item_by_sku(db, target_entity_id, sku)
                        item_cache[sku] = it
                    if it is None:
                        missing_skus.add(sku)
                        continue
                    dp = uom_map.get(it.uom_code, 0)
                    out_raw = next((r[k] for k in coffee_service.OUTBOUND_COLUMNS if r.get(k) not in (None, "")), None)
                    try:
                        actual = parse_decimal(out_raw) if out_raw is not None else Decimal("0")
                        if qty_raw != quantize_qty(qty_raw, decimal_places=dp) or actual != quantize_qty(actual, decimal_places=dp) or not Decimal("0") <= actual <= qty_raw:
                            raise ValueError
                    except (ValueError, ArithmeticError):
                        raise AppError("INVALID_OUTBOUND_QTY", f"{ono} 第 {idx} 行销售或实发数量无效", status_code=400)
                    if actual > Decimal("0"):
                        required_by_item[it.id] = required_by_item.get(it.id, Decimal("0")) + actual
                        sku_by_item[it.id] = it.sku_code
                if len(ship_dates) > 1:
                    raise AppError("MULTIPLE_SHIP_DATES", f"{ono} 对应多个出库日期，请按出库单分开登记", status_code=409)
            if missing_skus:
                raise AppError(
                    "UNMATCHED_SALES_SKU",
                    f"以下 SKU 尚未在「货品档案」建档，请先导入货品档案后再上传销售单：{', '.join(sorted(missing_skus)[:8])}",
                    status_code=409,
                )
            if has_new_active_order:
                has_receipt = db.scalar(
                    select(GoodsReceipt.id)
                    .join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
                    .where(
                        GoodsReceipt.entity_id == target_entity_id,
                        GoodsReceipt.status == "posted",
                        GoodsReceiptLine.inventory_type_snapshot != "consumable",
                    )
                    .limit(1)
                )
                if not has_receipt:
                    raise AppError("PURCHASE_RECEIPT_REQUIRED", "请先导入并确认正品/赠品采购入库单，再上传销售出库单", status_code=409)
            if required_by_item:
                avail_rows = db.execute(
                    select(InventoryLot.item_id, func.coalesce(func.sum(InventoryLot.remaining_qty), 0))
                    .where(
                        InventoryLot.entity_id == target_entity_id,
                        InventoryLot.item_id.in_(list(required_by_item.keys())),
                        InventoryLot.remaining_qty > 0,
                        ~select(GoodsReceipt.id).where(
                            InventoryLot.source_type == "goods_receipt",
                            GoodsReceipt.id.cast(InventoryLot.source_id.type) == InventoryLot.source_id,
                            GoodsReceipt.entity_id == target_entity_id,
                            GoodsReceipt.status == "reversed",
                        ).exists(),
                    )
                    .group_by(InventoryLot.item_id)
                ).all()
                avail_map = {item_id: Decimal(str(qty or 0)) for item_id, qty in avail_rows}
                shortages = [
                    f"{sku_by_item[item_id]}(需{req_qty}/可用{avail_map.get(item_id, Decimal('0'))})"
                    for item_id, req_qty in required_by_item.items()
                    if req_qty > avail_map.get(item_id, Decimal("0"))
                ]
                if shortages:
                    raise AppError(
                        "INSUFFICIENT_STOCK",
                        f"库存不足（已关闭负库存出库，拒绝存入）：{', '.join(shortages[:6])}。请先导入并确认对应货品的采购入库单。",
                        status_code=409,
                    )
        elif pre_cat == "bank_statement":
            parsed_bank = service._parse_import_rows(data, filename, "bank_statement")
            if not parsed_bank:
                raise AppError("EMPTY_IMPORT_ROWS", "银行流水文件中未解析到任何有效数据行", status_code=400)
            headers = list(parsed_bank[0].keys())
            inferred = service._infer_mapping(headers)
            has_split_amount = any(
                k in headers
                for k in ("汇入金额", "收入金额", "贷方发生额", "贷方金额", "收入", "汇出金额", "支出金额", "借方发生额", "借方金额", "支出")
            )
            if not inferred.get("biz_date") or (not inferred.get("amount") and not has_split_amount):
                raise AppError(
                    "INVALID_BANK_TEMPLATE",
                    "银行流水文件缺少可识别的交易日期或发生金额列，拒绝存入",
                    status_code=422,
                )
        elif pre_cat in ("invoice_input", "invoice_output"):
            from app.modules.foundation.models import Entity
            from app.modules.treasury import invoice_import
            direction = pre_cat.split("_")[-1]
            if not filename.lower().endswith(".xlsx") or not data or len(data) > invoice_import.MAX_BYTES:
                raise AppError("INVOICE_IMPORT_BLOCKED", "仅支持不超过 30MB 的税务双表 Excel", status_code=409)
            target_entity_id = entity_id
            if target_entity_id is None:
                target_entity_id = db.scalar(
                    select(Entity.id).where(Entity.is_active.is_(True)).order_by(Entity.id).limit(1)
                )
            if target_entity_id is None:
                raise AppError("ENTITY_REQUIRED", "未找到可用经营主体，请先配置经营主体", status_code=409)
            ent = invoice_import.entity_for(db, target_entity_id)
            parsed_inv = invoice_import.parse(data, direction, ent)
            records, inv_errors = invoice_import.classify(db, target_entity_id, direction, parsed_inv)
            if inv_errors:
                raise AppError(
                    "INVOICE_IMPORT_BLOCKED",
                    f"发票校验未通过，拒绝存入：{'；'.join(inv_errors[:5])}",
                    status_code=409,
                )
            if not records:
                raise AppError("EMPTY_IMPORT_ROWS", "发票文件中未解析到任何有效发票记录", status_code=400)

    ef, deduplicated = service.archive_evidence_file(
        db,
        storage,
        data=data,
        filename=filename,
        content_type=file.content_type or "application/octet-stream",
        file_category=file_category,
        entity_id=entity_id,
        actor=actor,
        period_metadata=period_metadata,
    )

    auto_batch: ImportBatch | None = None
    inferred_type = service.infer_batch_type(file_category, filename)
    archive_parse_error = None
    if require_r2 and service.is_tabular_filename(filename):
        try:
            raw_batch = service.process_archived_evidence_file(
                db, storage, evidence_file=ef, batch_type="archive_raw", actor=actor, raw_bytes=data, auto_process=False,
            )
            auto_batch = raw_batch
            normalized_cat = file_category.removeprefix("import_")
            if normalized_cat in ("sales_ledger", "bank_statement"):
                auto_batch = service.process_archived_evidence_file(
                    db, storage, evidence_file=ef, batch_type=normalized_cat, actor=actor, raw_bytes=data,
                    uploaded_filename=filename, source_system=normalized_cat, auto_process=True,
                )
            elif normalized_cat in ("invoice_input", "invoice_output"):
                from app.modules.treasury import invoice_import
                preview = invoice_import.preview_archived(db, storage, ef.id, actor)
                if preview["status"] == "validated" and not preview.get("errors"):
                    invoice_import.confirm(db, storage, preview["batch_id"], actor)
                auto_batch = db.get(ImportBatch, preview["batch_id"])
            elif normalized_cat in ("purchase_inbound_finished", "purchase_inbound_consumable") and requested_auto_process:
                from app.modules.coffee import receipt_service
                from app.modules.foundation.models import Entity
                target_entity_id = prevalidated_entity_id or ef.entity_id
                if target_entity_id is None:
                    target_entity_id = db.scalar(
                        select(Entity.id).where(Entity.is_active.is_(True)).order_by(Entity.id).limit(1)
                    )
                if target_entity_id is not None:
                    item_type = "consumable" if normalized_cat == "purchase_inbound_consumable" else "finished"
                    resolved_wh_id = prevalidated_wh_id
                    if resolved_wh_id is None:
                        norm_rows = receipt_service._normalize_procurement_rows(receipt_service._parse_erp_rows(data, filename))
                        resolved_wh_id = _resolve_purchase_warehouse(
                            db,
                            entity_id=target_entity_id,
                            norm_rows=norm_rows,
                            item_type=item_type,
                            explicit_warehouse_id=warehouse_id,
                        ).id
                    receipt_service.import_erp_goods_receipts(
                        db,
                        entity_id=target_entity_id,
                        warehouse_id=resolved_wh_id,
                        raw_bytes=data,
                        filename=filename,
                        dry_run=False,
                        auto_confirm=True,
                        item_type=item_type,
                        actor=actor,
                        storage=storage,
                    )
                    receipt_batch = db.scalar(
                        select(ImportBatch).where(
                            ImportBatch.evidence_file_id == ef.id,
                            ImportBatch.batch_type == "erp_goods_receipt",
                        ).order_by(ImportBatch.id.desc()).limit(1)
                    )
                    if receipt_batch is not None:
                        auto_batch = receipt_batch
        except AppError as exc:
            db.rollback()
            archive_parse_error = exc.message
        except Exception as exc:
            db.rollback()
            logging.getLogger(__name__).error("Evidence processing failed file=%s error=%s", ef.id, type(exc).__name__)
            archive_parse_error = "自动加工未完成，请在原始凭证中心重试或核对批次。"
    elif auto_process and service.is_tabular_filename(filename) and inferred_type is not None:
        auto_batch = service.process_archived_evidence_file(
            db,
            storage,
            evidence_file=ef,
            batch_type=inferred_type,
            actor=actor,
            raw_bytes=data,
            deduplicated_evidence=deduplicated,
            uploaded_filename=filename,
            source_system=inferred_type,
            auto_process=True,
        )

    ef_out = EvidenceFileOut.model_validate(ef)
    if auto_batch is not None:
        ef_out.processing = _to_processing_info(auto_batch)
    return EvidenceUploadResponse(
        file=ef_out,
        deduplicated=deduplicated,
        archive_parse_error=archive_parse_error,
        auto_processed_batch=ImportBatchOut.model_validate(auto_batch) if auto_batch is not None else None,
    )


@router.post("/files/{file_id}/parse-original", response_model=ImportBatchOut)
def parse_archived_original(
    file_id: int, actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db), storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    ef = db.get(EvidenceFile, file_id)
    if not ef or ef.file_category == CONTRACT_CATEGORY:
        raise AppError("EVIDENCE_NOT_FOUND", "找不到可解析的原件", status_code=404)
    if ef.storage_backend != "r2" or storage.backend_name != "r2":
        raise AppError("R2_REQUIRED", "只解析已归档的 R2 原件", status_code=409)
    return ImportBatchOut.model_validate(service.process_archived_evidence_file(
        db, storage, evidence_file=ef, batch_type="archive_raw", actor=actor, auto_process=False,
    ))


@router.post("/files/{file_id}/process", response_model=ImportBatchOut, status_code=201)
def process_evidence_file(
    file_id: int,
    payload: EvidenceProcessRequest,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    ef = db.execute(select(EvidenceFile).where(EvidenceFile.id == file_id)).scalar_one_or_none()
    if not ef:
        raise AppError("EVIDENCE_NOT_FOUND", f"原件 ID {file_id} 不存在", status_code=404)
    if ef.file_category == CONTRACT_CATEGORY:
        raise AppError("CONTRACT_ATTACHMENT_ROUTE", "合同附件仅归档，不进入财务导入加工", status_code=422)
    if not service.is_tabular_filename(ef.original_filename):
        raise AppError("NON_TABULAR_EVIDENCE", "仅 .csv / .xlsx / .json 表格类原始凭证支持自动加工", status_code=400)
    resolved_type = payload.batch_type or service.infer_batch_type(ef.file_category, ef.original_filename)
    if resolved_type == "archive_raw":
        raise AppError("RAW_ARCHIVE_ONLY", "请使用原件解析入口", status_code=409)
    if not resolved_type:
        raise AppError("UNKNOWN_BATCH_TYPE", "无法自动识别业务类型，请指定银行流水/进项/销项/销售明细分类", status_code=400)
    batch = service.process_archived_evidence_file(
        db,
        storage,
        evidence_file=ef,
        batch_type=resolved_type,
        actor=actor,
        source_system=payload.source_system or resolved_type,
        auto_process=True,
    )
    return ImportBatchOut.model_validate(batch)


@router.get("/files/{file_id}/download")
def download_evidence_file(
    file_id: int,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> Response:
    file = db.get(EvidenceFile, file_id)
    if file and file.file_category == CONTRACT_CATEGORY and not _.roles.intersection(CONFIRM_ROLES):
        raise AppError("FORBIDDEN", "请在有权限的会议合同中查看附件", status_code=403)
    ef, data = service.download_evidence_bytes(db, storage, file_id)
    encoded_name = quote(ef.original_filename)
    _audit_evidence_read(db, _, "evidence.download", file_id)
    return Response(
        content=data,
        media_type=ef.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            "X-Evidence-SHA256": ef.sha256,
        },
    )


@router.get("/links", response_model=list[EvidenceLinkOut])
def list_evidence_links(
    target_type: str | None = None,
    target_id: str | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EvidenceLinkOut]:
    stmt = select(EvidenceLink).order_by(EvidenceLink.id.desc()).limit(200)
    if target_type:
        stmt = stmt.where(EvidenceLink.target_type == target_type)
    if not _.roles.intersection(CONFIRM_ROLES):
        stmt = stmt.where(EvidenceLink.target_type != CONTRACT_TARGET)
    if target_id:
        stmt = stmt.where(EvidenceLink.target_id == target_id)
    return [EvidenceLinkOut.model_validate(r) for r in db.execute(stmt).scalars().all()]


@router.post("/links", response_model=EvidenceLinkOut, status_code=201)
def create_evidence_link(
    payload: EvidenceLinkCreateRequest,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> EvidenceLinkOut:
    if payload.target_type == CONTRACT_TARGET:
        raise AppError("CONTRACT_ATTACHMENT_ROUTE", "请从具体会议合同关联附件", status_code=422)
    link = service.create_evidence_link(
        db,
        evidence_file_id=payload.evidence_file_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        relation_role=payload.relation_role,
        actor=actor,
    )
    return EvidenceLinkOut.model_validate(link)


@router.get("/import-templates", response_model=list[ImportTemplateOut])
def list_import_templates(
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ImportTemplateOut]:
    rows = db.execute(select(ImportMappingTemplate).order_by(ImportMappingTemplate.id)).scalars().all()
    return [ImportTemplateOut.model_validate(r) for r in rows]


@router.get("/import-batches", response_model=list[ImportBatchOut])
def list_import_batches(
    status: str | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ImportBatchOut]:
    stmt = select(ImportBatch).order_by(ImportBatch.id.desc()).limit(100)
    if status:
        stmt = stmt.where(ImportBatch.status == status)
    return [ImportBatchOut.model_validate(r) for r in db.execute(stmt).scalars().all()]


@router.post("/import-batches/upload", response_model=ImportBatchOut, status_code=201)
async def upload_import_batch(
    file: UploadFile = File(...),
    batch_type: str = Form(default="bank_statement"),
    entity_id: int | None = Form(default=None),
    auto_process: bool = Form(default=True),
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    data = await file.read()
    batch, _, _ = service.create_import_batch_from_upload(
        db,
        storage,
        data=data,
        filename=file.filename or "import.csv",
        content_type=file.content_type or "text/csv",
        batch_type=batch_type,
        entity_id=entity_id,
        actor=actor,
        auto_process=auto_process,
    )
    return ImportBatchOut.model_validate(batch)


@router.get("/import-batches/{batch_id}", response_model=ImportBatchDetailOut)
def get_import_batch_detail(
    batch_id: int,
    limit: int = Query(default=200, ge=1, le=1000),
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchDetailOut:
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    ef = db.execute(select(EvidenceFile).where(EvidenceFile.id == batch.evidence_file_id)).scalar_one()
    raw_rows = db.execute(
        select(ImportRawRow).where(ImportRawRow.batch_id == batch.id).order_by(ImportRawRow.row_number).limit(limit)
    ).scalars().all()
    staged_rows = db.execute(
        select(ImportStagedRow).where(ImportStagedRow.batch_id == batch.id).order_by(ImportStagedRow.row_number).limit(limit)
    ).scalars().all()
    reader = RawPayloadReader(storage)
    return ImportBatchDetailOut(
        batch=ImportBatchOut.model_validate(batch),
        evidence_file=EvidenceFileOut.model_validate(ef),
        raw_rows=[ImportRawRowOut(id=r.id, row_number=r.row_number, raw_data=payload)
                  for r, payload in zip(raw_rows, reader.iter_rows(raw_rows), strict=True)],
        staged_rows=[ImportStagedRowOut.model_validate(r) for r in staged_rows],
    )


@router.post("/import-batches/{batch_id}/map", response_model=ImportBatchOut)
def map_import_batch(
    batch_id: int,
    payload: ImportMapRequest,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    batch = service.map_import_batch(
        db,
        batch_id=batch_id,
        template_id=payload.template_id,
        column_mapping=payload.column_mapping,
        source_system=payload.source_system,
        actor=actor,
        storage=storage,
    )
    return ImportBatchOut.model_validate(batch)


@router.post("/import-batches/{batch_id}/validate", response_model=ImportBatchOut)
def validate_import_batch(
    batch_id: int,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(service.validate_import_batch(db, batch_id=batch_id, actor=actor))


@router.post("/import-batches/{batch_id}/rows/{row_id}/acknowledge", response_model=ImportStagedRowOut)
def acknowledge_import_row(
    batch_id: int,
    row_id: int,
    payload: ImportAcknowledgeRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportStagedRowOut:
    row = service.acknowledge_staged_row(
        db,
        batch_id=batch_id,
        row_id=row_id,
        acknowledged=payload.acknowledged,
        actor=actor,
    )
    return ImportStagedRowOut.model_validate(row)


@router.post("/import-batches/{batch_id}/acknowledge-all", response_model=ImportBatchOut)
def acknowledge_all_warnings(
    batch_id: int,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.acknowledge_all_warnings(db, batch_id=batch_id, actor=actor)
    )


@router.post("/import-batches/{batch_id}/confirm", response_model=ImportBatchOut)
def confirm_import_batch(
    batch_id: int,
    payload: ImportConfirmRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.confirm_import_batch(db, batch_id=batch_id, note=payload.note, actor=actor)
    )


@router.post("/import-batches/{batch_id}/post", response_model=ImportBatchOut)
def post_import_batch(
    batch_id: int,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(service.post_import_batch(db, batch_id=batch_id, actor=actor, storage=storage))


@router.post("/import-batches/{batch_id}/confirm-and-post", response_model=ImportBatchOut)
def confirm_and_post_import_batch(
    batch_id: int,
    payload: ImportConfirmAndPostRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.confirm_and_post_import_batch(
            db,
            batch_id=batch_id,
            note=payload.note,
            acknowledge_warnings=payload.acknowledge_warnings,
            actor=actor, storage=storage,
        )
    )


@router.post("/import-batches/{batch_id}/reject", response_model=ImportBatchOut)
def reject_import_batch(
    batch_id: int,
    payload: ImportRejectRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.reject_import_batch(db, batch_id=batch_id, reason=payload.reason, actor=actor)
    )


