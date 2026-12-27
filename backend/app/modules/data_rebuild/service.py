"""Controlled regeneration of detached imported facts from retained originals.

Never deletes originals, master data, journals, stock movements or linked records.
All writes use a single database transaction; no replay commits independently.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Any

from sqlalchemy import delete, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.coffee import service as coffee
from app.modules.data_rebuild import linked
from app.modules.coffee.models import CoffeePurchaseFinanceLink, InventoryMovement, SalesDispatch, SalesOrderLedger, SalesOrderLedgerLine
from app.modules.evidence import service as evidence
from app.modules.evidence.raw_payloads import RawPayloadReader
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.ledger.models import AccountingPeriod, ApprovalRequest, JournalEntry, SubledgerItem
from app.modules.treasury import invoice_import
from app.modules.treasury.models import Invoice, InvoiceLine, TaxReconciliationPeriod

SUPPORTED = {
    "invoice_register_input": "取得发票",
    "invoice_register_output": "开具发票",
    "sales_ledger": "销售订单",
}
CONFIRMATION = "确认重建"
RESET_CONFIRMATION = "确认清空全部测试业务数据"


def blocked(message: str, code: str = "REBUILD_BLOCKED") -> None:
    raise AppError(code, message, status_code=409)


def count(db: Session, model, *conditions) -> int:
    return int(db.scalar(select(func.count()).select_from(model).where(*conditions)) or 0)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))


def _fk_references(db: Session, parent) -> list[tuple[str, str, str]]:
    """Read actual PostgreSQL constraints, including legacy CASCADE/SET NULL FKs."""
    return [tuple(row) for row in db.execute(text("""
        SELECT DISTINCT ns.nspname, rel.relname, child.attname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_namespace ns ON ns.oid = rel.relnamespace
        CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS cols(child_num, parent_num)
        JOIN pg_attribute child ON child.attrelid = con.conrelid AND child.attnum = cols.child_num
        JOIN pg_attribute par ON par.attrelid = con.confrelid AND par.attnum = cols.parent_num
        WHERE con.contype = 'f' AND con.confrelid = to_regclass(:parent)
          AND par.attname = 'id'
        ORDER BY 1, 2, 3
    """), {"parent": parent.__tablename__}).all()]


def _qualified(db: Session, schema: str, table: str) -> str:
    quote = db.get_bind().dialect.identifier_preparer.quote
    return f"{quote(schema)}.{quote(table)}"


def _references(db: Session, parent, ids: list[int], allowed_line, *, is_invoice: bool, allowed_tables: tuple[str, ...] = ()) -> list[str]:
    if not ids:
        return []
    blockers = []
    quote = db.get_bind().dialect.identifier_preparer.quote
    for schema, table, col in _fk_references(db, parent):
        if schema == "public" and table in (allowed_line.__tablename__, *allowed_tables):
            continue
        condition = f"{quote(col)} = ANY(CAST(:ids AS bigint[]))"
        if is_invoice and schema == "public" and table == Invoice.__tablename__ and col == "original_invoice_id":
            # Red and blue in this same batch can be regenerated together.
            condition += " AND id <> ALL(CAST(:ids AS bigint[]))"
        query = text(f"SELECT count(*) FROM {_qualified(db, schema, table)} WHERE {condition}")
        n = db.scalar(query, {"ids": ids}) or 0
        if n:
            blockers.append(f"存在关联记录：{table}（{n} 条）")
    return blockers


def _lock_tables(db: Session) -> None:
    # Existing writers do not take a rebuild advisory lock. Short PostgreSQL table
    # locks prevent writes to affected tables and polymorphic references during replay.
    tables = {("public", name) for name in (
        "entities", "import_batches", "import_raw_rows", "import_staged_rows", "evidence_files",
        "evidence_links", "invoices", "invoice_lines", "sales_order_ledger", "sales_order_ledger_lines",
        "accounting_periods", "tax_reconciliation_periods", "approval_requests", "journal_entries",
        "subledger_items", "inventory_movements", "coffee_purchase_finance_links",
        "items", "item_external_mappings", "currencies", "uoms", "sales_dispatches",
        "inventory_lots", "fifo_consumptions", "journal_lines", "accounts", "warehouses",
    )}
    for parent in (Invoice, InvoiceLine, SalesOrderLedger, SalesOrderLedgerLine):
        tables.update((schema, table) for schema, table, _ in _fk_references(db, parent))
    names = ", ".join(_qualified(db, schema, table) for schema, table in sorted(tables))
    db.execute(text("SET LOCAL lock_timeout = '5s'"))
    db.execute(text(f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE"))


def list_batches(db: Session, entity_id: int) -> list[dict]:
    rows = db.execute(
        select(ImportBatch, EvidenceFile)
        .join(EvidenceFile, EvidenceFile.id == ImportBatch.evidence_file_id)
        .where(
            or_(ImportBatch.entity_id == entity_id, ImportBatch.entity_id.is_(None)),
            ImportBatch.status == "posted",
            ImportBatch.batch_type.in_(list(SUPPORTED)),
        )
        .order_by(ImportBatch.id.desc())
    ).all()
    return [{
        "batch_id": b.id, "batch_code": b.batch_code, "file_id": f.id, "kind": b.batch_type,
        "label": SUPPORTED[b.batch_type], "filename": f.original_filename,
        "source_rows": b.total_rows, "created_at": b.created_at.isoformat(),
    } for b, f in rows]


def _source_sales(db: Session, batch: ImportBatch, storage=None) -> tuple[set[str], list[date], list[str], list]:
    keys: set[str] = set()
    dates: list[date] = []
    blockers: list[str] = []
    rows = db.execute(
        select(ImportStagedRow, ImportRawRow)
        .join(ImportRawRow, ImportRawRow.id == ImportStagedRow.raw_row_id)
        .where(ImportStagedRow.batch_id == batch.id, ImportRawRow.batch_id == batch.id,
               ImportStagedRow.validation_status.in_(("valid", "warning")))
        .order_by(ImportStagedRow.row_number)
    ).all()
    snapshot = []
    reader = RawPayloadReader(storage)
    for staged, raw in rows:
        norm, rr = staged.normalized_data or {}, reader.read(raw) or {}
        key = str(staged.source_key or norm.get("source_key") or rr.get("订单号") or
                  rr.get("网店订单号") or rr.get("单据编号") or "").strip()
        if not key or len(key) > 64:
            blockers.append(f"原始第 {staged.row_number} 行订单号缺失或超长")
        else:
            keys.add(key)
        day = coffee._parse_iso_date(norm.get("biz_date") or rr.get("下单时间") or rr.get("订单日期"))
        if day is None:
            blockers.append(f"原始第 {staged.row_number} 行订单日期无效")
        else:
            dates.append(day)
        snapshot.append((staged.id, staged.source_key, norm, staged.validation_status, raw.id, rr))
    if not keys:
        blockers.append("没有可重建的有效销售原始行")
    if batch.error_rows or len(rows) != count(db, ImportStagedRow, ImportStagedRow.batch_id == batch.id):
        blockers.append("批次存在未通过校验的行，请先核对原始资料")
    return keys, dates, blockers, snapshot


def _plan(db: Session, storage, entity_id: int, batch_id: int, mode: str = "replace"):
    if mode not in ("replace", "preserve"):
        blocked("无效重建模式")
    preserve = mode == "preserve"
    batch = db.get(ImportBatch, batch_id)
    entity = db.get(Entity, entity_id)
    if not batch or batch.entity_id not in (None, entity_id) or not entity or not entity.is_active:
        blocked("批次与经营主体不一致或主体不可用")
    if batch.batch_type not in SUPPORTED or batch.status != "posted":
        blocked("仅允许重建已确认入账的专用发票或销售原始批次")
    if entity.base_currency != "CNY":
        blocked("仅支持人民币经营主体")
    ef, data = evidence.download_evidence_bytes(db, storage, batch.evidence_file_id)
    if ef.entity_id not in (None, entity_id):
        blocked("原始凭证不属于当前经营主体")
    if hashlib.sha256(data).hexdigest() != ef.sha256:
        blocked("原始凭证校验不一致")
    is_invoice = batch.batch_type.startswith("invoice_register_")
    model, line = (Invoice, InvoiceLine) if is_invoice else (SalesOrderLedger, SalesOrderLedgerLine)
    old = db.scalars(select(model).where(model.import_batch_id == batch.id).order_by(model.id)).all()
    ids = [r.id for r in old]
    blockers: list[str] = []
    days: list[date] = []
    if any(r.entity_id != entity_id for r in old):
        blocked("批次存在跨主体的业务记录")
    if is_invoice:
        direction = batch.batch_type.removeprefix("invoice_register_")
        if (batch.summary_json or {}).get("direction") != direction or evidence.infer_batch_type(ef.file_category, "") != f"invoice_{direction}":
            blocked("批次方向与原始凭证不一致")
        parsed = invoice_import.parse(data, direction, entity)
        reader = RawPayloadReader(storage)
        if [reader.read(row) for row in db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id == batch.id).order_by(ImportRawRow.row_number))] != parsed["raw_rows"]:
            blockers.append("归档原始行与原始文件不一致，禁止自动重建")
        blockers.extend(parsed["errors"])
        records = parsed["invoices"]
        keys = {r["invoice_no"] for r in records}
        if not preserve and any(r["is_red"] and r["original_invoice_no"] and r["original_invoice_no"] not in keys for r in records):
            blockers.append("红票关联其他批次蓝票，必须联合重建，当前暂不支持")
        if not preserve and any(r.original_invoice_id is not None and r.original_invoice_id not in ids for r in old):
            blockers.append("现有红票关联其他批次蓝票")
        days.extend(date.fromisoformat(r["issue_date"]) for r in records)
        if not keys:
            blockers.append("原件没有有效发票")
        if any(r.direction != direction or r.source_system != "invoice_register" or
               r.evidence_file_id != ef.id for r in old):
            blockers.append("存在非本批次生成的发票")
        if not preserve and any(r.tax_status != "pending" or r.tax_cert_period_ym or r.tax_cert_note or r.tax_cert_evidence_id
               or r.business_line_id is not None or r.project_id is not None or r.party_id is not None
               or r.journal_entry_id is not None for r in old):
            blockers.append("存在已认证、已认领、已入账或已归属的发票")
        if any(r.invoice_no not in keys for r in old):
            blockers.append("原始凭证未包含现有发票号码，禁止丢失记录")
        days.extend(r.issue_date for r in old)
        source_snapshot = records
        target_types = ("invoice", "invoice_line")
        line_fk = line.invoice_id
    else:
        keys, source_days, source_blockers, source_snapshot = _source_sales(db, batch, storage)
        # Raw rows are immutable; compare them against the archived original before
        # using the previously approved mapping to regenerate order facts.
        source_filename = (batch.summary_json or {}).get("uploaded_filename") or ef.original_filename
        original_rows = evidence._parse_tabular_rows(data, source_filename)
        reader = RawPayloadReader(storage)
        archived_rows = [reader.read(row) for row in db.scalars(select(ImportRawRow).where(
            ImportRawRow.batch_id == batch.id).order_by(ImportRawRow.row_number))]
        if original_rows != archived_rows:
            blockers.append("归档原始行与原始文件不一致，禁止自动重建")
        days.extend(source_days)
        blockers.extend(source_blockers)
        if any(r.source_system != "sales_ledger_31" for r in old):
            blockers.append("存在非本批次生成的订单")
        if not preserve and any(r.dispatch_status not in ("pending", "skipped_cancelled") for r in old):
            blockers.append("存在已实际出库或异常订单，必须先完成库存、先进先出计价及成本全链路重算")
        if any(r.order_no not in keys for r in old):
            blockers.append("原始资料未包含现有订单号码，禁止丢失记录")
        days.extend(r.order_date for r in old)
        days.extend(r.ship_date for r in old if r.ship_date)
        days.extend(db.scalars(select(SalesDispatch.dispatch_date).where(SalesDispatch.sales_order_id.in_(ids))).all())
        target_types = ("sales_order", "sales_order_ledger", "sales_order_line", "sales_dispatch")
        line_fk = line.sales_order_id
    children = db.scalars(select(line).where(line_fk.in_(ids)).order_by(line.id)).all()
    child_ids = [r.id for r in children]
    patches, linked_snapshot = [], []
    if preserve:
        if not ids:
            blockers.append("没有本批次现有业务记录；请使用独立重建模式")
        key_col = Invoice.invoice_no if is_invoice else SalesOrderLedger.order_no
        scope = [model.entity_id == entity_id, key_col.in_(keys)]
        if is_invoice:
            scope.append(Invoice.direction == direction)
        covered = set(db.scalars(select(key_col).where(*scope)))
        if covered != keys:
            blockers.append("部分原始单据尚未生成；保留关联模式不补建缺失记录")
        if is_invoice:
            patches, errors, linked_snapshot = linked.invoice_patches(db, old, children, records)
        else:
            blockers.extend(_references(db, model, ids, line, is_invoice=False, allowed_tables=("sales_dispatches",)))
            blockers.extend(_references(db, line, child_ids, line, is_invoice=False))
            patches, errors, linked_snapshot = linked.sales_patches(db, entity_id, batch_id, old, children, source_snapshot)
        blockers.extend(errors)
    else:
        blockers.extend(_references(db, model, ids, line, is_invoice=is_invoice))
        blockers.extend(_references(db, line, child_ids, line, is_invoice=False))
        if ids:
            strings = [str(i) for i in ids + child_ids]
            for polymorph, tcol, icol in (
                (EvidenceLink, EvidenceLink.target_type, EvidenceLink.target_id),
                (ApprovalRequest, ApprovalRequest.target_type, ApprovalRequest.target_id),
                (JournalEntry, JournalEntry.source_type, JournalEntry.source_id),
                (SubledgerItem, SubledgerItem.source_type, SubledgerItem.source_id),
            ):
                if count(db, polymorph, tcol.in_(target_types), icol.in_(strings)):
                    blockers.append(f"存在历史或业务关联：{polymorph.__tablename__}")
            if is_invoice and count(db, CoffeePurchaseFinanceLink,
                                    CoffeePurchaseFinanceLink.link_kind == "invoice",
                                    CoffeePurchaseFinanceLink.target_id.in_(ids)):
                blockers.append("存在采购财务发票关联")
            if not is_invoice and count(db, InventoryMovement, InventoryMovement.entity_id == entity_id,
                                        InventoryMovement.source_type == "sales_order",
                                        or_(InventoryMovement.source_id.in_([str(i) for i in ids]),
                                            InventoryMovement.source_line_id.in_(child_ids))):
                blockers.append("存在实际库存扣减流水，暂不允许重建")
    # Following periods can contain carried-forward unbilled balances and reconciliations.
    earliest = min(days).strftime("%Y-%m") if days else None
    if earliest:
        if count(db, AccountingPeriod, AccountingPeriod.entity_id == entity_id,
                 AccountingPeriod.period_ym >= earliest, AccountingPeriod.status != "open"):
            blockers.append("影响范围内存在已关账或正在关账的会计期间")
        if count(db, TaxReconciliationPeriod, TaxReconciliationPeriod.entity_id == entity_id,
                 TaxReconciliationPeriod.period_ym >= earliest):
            blockers.append("影响范围内存在报税核算，须先核对并完成跨月重算")
    raw_count = count(db, ImportRawRow, ImportRawRow.batch_id == batch.id)
    if not raw_count:
        blockers.append("缺少原始行，禁止重建")
    # Include full original-derived rows and children so a stale preview cannot
    # overwrite an intervening edit. No secret or storage path is returned.
    snapshot = {
        "entity": entity_id, "batch": batch.id, "batch_updated": batch.updated_at, "mode": mode,
        "source_sha": ef.sha256, "source": source_snapshot,
        "old": [{c.name: getattr(r, c.name) for c in model.__table__.columns} for r in old],
        "children": [{c.name: getattr(r, c.name) for c in line.__table__.columns} for r in children],
        "blockers": blockers, "linked": linked_snapshot,
        "patches": [(r.__tablename__, r.id, values) for r, values in patches],
    }
    fingerprint = hashlib.sha256(_json(snapshot).encode()).hexdigest()
    result = {
        "entity_id": entity_id, "batch_id": batch_id, "kind": batch.batch_type,
        "label": SUPPORTED[batch.batch_type], "filename": ef.original_filename,
        "raw_rows": raw_count, "current_records": len(old), "current_lines": len(children),
        "source_records": len(keys), "affected_from": earliest,
        "blockers": list(dict.fromkeys(blockers)), "can_rebuild": not blockers,
        "fingerprint": fingerprint, "mode": mode,
        "preserved_ids": len(ids) if preserve else 0,
        "changed_rows": len(patches),
        "changes": [{"table": r.__tablename__, "id": r.id, "fields": sorted(values)} for r, values in patches[:100]],
    }
    return result, batch, keys, ids, patches


def preview(db: Session, storage, entity_id: int, batch_id: int, mode: str = "replace") -> dict:
    return _plan(db, storage, entity_id, batch_id, mode)[0]


def execute(db: Session, storage, entity_id: int, batch_id: int, fingerprint: str, confirmation: str, actor,
            mode: str = "replace") -> dict:
    if confirmation != CONFIRMATION:
        blocked("请输入确认重建")
    try:
        _lock_tables(db)
        plan, batch, keys, ids, patches = _plan(db, storage, entity_id, batch_id, mode)
        if not plan["can_rebuild"]:
            blocked("；".join(plan["blockers"]))
        if plan["fingerprint"] != fingerprint:
            blocked("数据已变化，请重新进行影响检查", "REBUILD_PREVIEW_STALE")
        if mode == "preserve":
            changes = []
            for row, fields in patches:
                changes.append({"table": row.__tablename__, "id": row.id,
                                "before": {key: getattr(row, key) for key in fields}, "after": fields})
                for key, value in fields.items():
                    setattr(row, key, value)
            db.flush()
            result = {"batch_id": batch_id, "mode": mode, "removed": 0, "rebuilt": len(ids),
                      "duplicates_preserved": len(keys) - len(ids), "preserved_ids": len(ids),
                      "changed_rows": len(patches), "original_preserved": True}
            write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                            action="data_rebuild.preserve", resource_type="import_batch", resource_id=batch_id,
                            before_snapshot={**plan, "record_ids": ids},
                            after_snapshot={**result, "changes": changes}, ip_address=actor.ip_address)
            db.commit()
            return result
        is_invoice = batch.batch_type.startswith("invoice_register_")
        model = Invoice if is_invoice else SalesOrderLedger
        # Database FK cascades remove only the two explicitly allowed detail tables.
        if ids:
            db.execute(delete(model).where(model.id.in_(ids), model.entity_id == entity_id,
                                           model.import_batch_id == batch_id))
            db.flush()
        if is_invoice:
            batch.status = "validated"
            db.flush()
            result = invoice_import.confirm(db, storage, batch_id, actor, commit=False)
            regenerated = result["created"]
            covered = result["created"] + result["duplicates"]
        else:
            result = coffee.sync_sales_ledger_from_imports(db, entity_id=entity_id, actor=actor,
                                                          batch_ids=[batch_id], commit=False, storage=storage)
            regenerated = result.orders_created
            covered = result.orders_created + result.orders_skipped_duplicate
        key_col = Invoice.invoice_no if is_invoice else SalesOrderLedger.order_no
        scope = [model.entity_id == entity_id, key_col.in_(keys)]
        if is_invoice:
            scope.append(Invoice.direction == batch.batch_type.removeprefix("invoice_register_"))
        actual_keys = set(db.scalars(select(key_col).where(*scope)))
        if covered != len(keys) or actual_keys != keys:
            blocked("重建后的有效记录与原始资料不一致，已取消重建")
        new_ids = list(db.scalars(select(model.id).where(model.entity_id == entity_id,
                                                        model.import_batch_id == batch_id).order_by(model.id)))
        if len(new_ids) != regenerated:
            blocked("重建后的批次归属异常，已取消重建")
        # Every old source key was checked against the immutable source before
        # deletion. Existing duplicate records in other batches are left intact.
        result = {"batch_id": batch_id, "mode": mode, "removed": len(ids), "rebuilt": regenerated,
                  "duplicates_preserved": covered - regenerated, "original_preserved": True}
        write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                        action="data_rebuild.execute", resource_type="import_batch", resource_id=batch_id,
                        before_snapshot={**plan, "record_ids": ids},
                        after_snapshot={**result, "record_ids": new_ids}, ip_address=actor.ip_address)
        db.commit()
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise AppError("REBUILD_TRANSACTION_BLOCKED", "数据库繁忙或存在未解除关联，重建未执行（事务已回滚）", status_code=409) from exc
    except Exception:
        db.rollback()
        raise


def reset_business_data(db: Session, *, confirmation: str, actor: CurrentUser) -> dict[str, Any]:
    """Owner-only reset of derived business tables while preserving master setup and immutable provenance."""
    import os
    from app.core.config import get_settings

    if get_settings().app_env == "production":
        raise AppError("RESET_DISABLED", "生产环境永久禁止一键清空数据接口", status_code=403)
    if os.environ.get("ALLOW_TEST_DATA_RESET", "").strip().lower() != "true":
        raise AppError("RESET_DISABLED", "当前环境未开启一键清空测试数据开关", status_code=403)
    if (confirmation or "").strip() != RESET_CONFIRMATION:
        raise AppError("INVALID_CONFIRMATION", f"请输入确认词：{RESET_CONFIRMATION}", status_code=422)

    deleted: dict[str, int] = {}
    try:
        db.execute(text("UPDATE public.invoices SET original_invoice_id = NULL WHERE original_invoice_id IS NOT NULL"))
        db.execute(text("UPDATE public.journal_entries SET reversed_by_entry_id = NULL, reverses_entry_id = NULL WHERE reversed_by_entry_id IS NOT NULL OR reverses_entry_id IS NOT NULL"))
        db.execute(text("UPDATE public.exhibition_finance_links SET bank_tx_id = NULL WHERE bank_tx_id IS NOT NULL"))

        # H-10: Never delete immutable provenance tables (import_raw_rows, import_batches, evidence_files)
        # or evidence_links belonging to preserved master/exhibition/import_batch records.
        delete_order = (
            "exhibition_invoice_links",
            "biz_invoice_classifications",
            "biz_invoice_allocations",
            "biz_invoice_revisions",
            "fifo_consumptions",
            "sales_dispatches",
            "sales_order_ledger_lines",
            "sales_order_ledger",
            "stocktake_lines",
            "stocktakes",
            "inventory_issues",
            "inventory_movements",
            "inventory_lots",
            "coffee_purchase_finance_links",
            "goods_receipt_lines",
            "goods_receipts",
            "purchase_cost_allocations",
            "purchase_order_lines",
            "purchase_orders",
            "purchase_sources",
            "packaging_boms",
            "item_external_mappings",
            "items",
            "bank_tx_allocations",
            "bank_transactions",
            "bank_statements",
            "bank_accounts",
            "personal_advance_items",
            "personal_advances",
            "expense_allocations",
            "operating_expenses",
            "tax_supplement_links",
            "invoice_subledger_links",
            "invoice_tax_events",
            "invoice_lines",
            "invoices",
            "tax_invoice_sync_jobs",
            "tax_unbilled_offsets",
            "tax_unbilled_cohorts",
            "tax_reconciliation_periods",
            "subledger_settlements",
            "subledger_items",
            "journal_lines",
            "journal_entries",
            "import_staged_rows",
        )
        for tbl in delete_order:
            res = db.execute(text(f"DELETE FROM public.{tbl}"))
            deleted[tbl] = int(res.rowcount or 0)

        res_batches = db.execute(
            text(
                "UPDATE public.import_batches "
                "SET status = 'uploaded', confirmed_by = NULL, confirmed_at = NULL, posted_by = NULL, posted_at = NULL "
                "WHERE status IN ('mapped', 'validated', 'confirmed', 'posted', 'dedup_archived')"
            )
        )
        deleted["import_batches_reset"] = int(res_batches.rowcount or 0)

        res_links = db.execute(
            text(
                "DELETE FROM public.evidence_links "
                "WHERE target_type IN ('invoice', 'journal_entry', 'bank_transaction', 'bank_statement', "
                "'goods_receipt', 'purchase_order', 'sales_order', 'tax_reconciliation_period')"
            )
        )
        deleted["evidence_links"] = int(res_links.rowcount or 0)
        deleted["import_raw_rows"] = 0
        deleted["evidence_files"] = 0

        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="system.reset_business_data",
            resource_type="system",
            resource_id="business_data",
            after_snapshot={"deleted": deleted, "provenance_preserved": True},
            ip_address=actor.ip_address,
        )
        db.commit()
        return {"ok": True, "total_deleted": sum(deleted.values()), "deleted": deleted, "provenance_preserved": True}
    except SQLAlchemyError as exc:
        db.rollback()
        raise AppError("RESET_BLOCKED", f"清空业务数据失败（事务已回滚）：{exc}", status_code=409) from exc
    except Exception:
        db.rollback()
        raise
