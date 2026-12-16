"""Owner-controlled cleanup of imported business facts; keep all original archives.

Use the conservative evidence removal dependency planner, but never invoke its
physical delete operation. No database-wide reset or cross-database mutation.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.archive_layout import GROUPS
from app.core.errors import AppError
from app.modules.coffee.models import (
    CoffeePurchaseFinanceLink, GoodsReceipt, GoodsReceiptLine, InventoryLot,
    InventoryMovement, PurchaseSource, SalesOrderLedger, SalesOrderLedgerLine,
)
from app.modules.data_rebuild.service import _json
from app.modules.evidence import removal
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportStagedRow
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import BankTransaction, Invoice, InvoiceLine

CATEGORIES = {
    "sales_ledger": "销售单及明细",
    "purchase_finished": "正品采购入库及关联库存",
    "purchase_consumable": "耗材采购入库及关联库存",
    "bank": "银行流水",
    "input": "取得发票",
    "output": "开具发票",
}
CATEGORY_BATCHES = {
    "sales_ledger": {"sales_ledger"},
    "purchase_finished": {"erp_goods_receipt"},
    "purchase_consumable": {"erp_goods_receipt"},
    "bank": {"bank_statement"},
    "input": {"invoice_input", "invoice_register_input"},
    "output": {"invoice_output", "invoice_register_output"},
}
CONFIRMATION = "确认清理加工数据"
OUTCOME = "manual_cleanup"


def fail(message: str, code: str = "CLEANUP_BLOCKED", status: int = 409):
    raise AppError(code, message, status_code=status)


def list_files(db: Session, entity_id: int, category: str, after_id: int = 0):
    if category not in CATEGORIES:
        fail("不支持的清理分类", "CLEANUP_SCOPE", 422)
    files = db.scalars(select(EvidenceFile).where(
        EvidenceFile.file_category.in_(GROUPS[category]),
        or_(EvidenceFile.entity_id == entity_id, EvidenceFile.entity_id.is_(None)),
        EvidenceFile.id > after_id,
    ).order_by(EvidenceFile.id).limit(101)).all()
    rows = files[:100]
    counts = dict(db.execute(select(ImportBatch.evidence_file_id, func.count())
        .where(ImportBatch.evidence_file_id.in_([f.id for f in rows]),
               ImportBatch.batch_type != "archive_raw", ImportBatch.status != "rejected")
        .group_by(ImportBatch.evidence_file_id)).all())
    return {"items": [{"id": f.id, "filename": f.original_filename, "period": f.period_code,
                       "active_batches": counts.get(f.id, 0)}
                      for f in rows],
            "next_after_id": rows[-1].id if len(files) > 100 else None}


def _rows(db, model, condition):
    return db.scalars(select(model).where(condition).order_by(model.id)).all()


def _plan(db: Session, entity_id: int, category: str, file_ids: list[int], *, allow_empty: bool = False):
    if category not in CATEGORIES:
        fail("不支持的清理分类", "CLEANUP_SCOPE", 422)
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        fail("经营主体不存在或不可用")
    base, files, bids, snapshot, targets = removal._plan(db, file_ids, allow_source_outbound=category == "sales_ledger")
    if any(f.file_category not in GROUPS[category] or f.entity_id not in (None, entity_id) for f in files):
        fail("原件与所选分类或经营主体不一致")
    blockers = list(base["blockers"])
    batches = _rows(db, ImportBatch, ImportBatch.id.in_(bids))
    if any(b.entity_id not in (None, entity_id) or
           b.batch_type not in CATEGORY_BATCHES[category] | {"archive_raw"} for b in batches):
        blockers.append("包含其他经营主体或加工类型的批次")
    active = [b.id for b in batches if b.batch_type != "archive_raw" and b.status != "rejected"]
    if any(b.id in active and b.status not in ("posted", "dedup_archived") for b in batches):
        blockers.append("存在正在加工或待确认批次，请先完成或驳回后清理")
    staged = _rows(db, ImportStagedRow, ImportStagedRow.batch_id.in_(active))
    # A cleanup only touches the selected category, even if an original was linked
    # to another workflow. Explicitly inspect children as well as parent rows.
    sales = _rows(db, SalesOrderLedger, SalesOrderLedger.id.in_(targets["sales_order_ids"]))
    sale_lines = _rows(db, SalesOrderLedgerLine, SalesOrderLedgerLine.sales_order_id.in_(targets["sales_order_ids"]))
    invoices = _rows(db, Invoice, Invoice.id.in_(targets["invoice_ids"]))
    inv_lines = _rows(db, InvoiceLine, InvoiceLine.invoice_id.in_(targets["invoice_ids"]))
    bank = _rows(db, BankTransaction, BankTransaction.id.in_(targets["bank_tx_ids"]))
    receipts = _rows(db, GoodsReceipt, GoodsReceipt.id.in_(targets["receipt_ids"]))
    receipt_lines = _rows(db, GoodsReceiptLine, GoodsReceiptLine.receipt_id.in_(targets["receipt_ids"]))
    lots = _rows(db, InventoryLot, InventoryLot.id.in_(targets["lot_ids"]))
    movements = _rows(db, InventoryMovement, InventoryMovement.id.in_(targets["movement_ids"]))
    sources = _rows(db, PurchaseSource, PurchaseSource.id.in_(targets["deletable_ps_ids"] + targets["strip_ps_ids"]))
    purchase = category.startswith("purchase_")
    if ((sales and category != "sales_ledger") or (bank and category != "bank")
        or (invoices and category not in ("input", "output"))
        or ((receipts or lots or movements or sources) and not purchase)
        or targets["deletable_item_ids"]):
        blockers.append("原件关联其他业务分类或货品档案，请先核对")
    all_parents = sales + invoices + bank + receipts + lots + movements + sources
    if any(r.entity_id != entity_id for r in all_parents):
        blockers.append("关联业务包含其他经营主体")
    # An ERP source-reported outbound quantity is a fact, not a WORK-OS
    # dispatch. The dependency planner still forbids actual dispatches/movements.
    if any(r.source_system != "sales_ledger_31" or r.dispatch_status not in ("pending", "skipped_cancelled") for r in sales):
        blockers.append("存在非 ERP 原件销售单或非待出库状态，请先核对")
    if any(r.import_batch_id not in active for r in invoices + bank + sales):
        blockers.append("存在非有效导入批次生成的业务单据，请先核对")
    if any(r.direction != category or r.business_line_id is not None or r.project_id is not None
           or r.party_id is not None or r.tax_cert_period_ym or r.tax_cert_note or r.tax_cert_evidence_id
           for r in invoices):
        blockers.append("存在方向冲突或已分配、已核验的发票")
    if any(r.business_line_id is not None or r.project_id is not None or r.party_id is not None
           or r.accounting_mode is not None or r.processing_memo or r.claimed_by is not None for r in bank):
        blockers.append("存在已分配、人工备注或已处理的银行流水")
    if any(not r.erp_receipt_no for r in receipts):
        blockers.append("存在人工采购入库单，不属于原件导入加工数据")
    if any(r.status == "reversed" for r in receipts) or any(
        m.movement_type != "purchase_in" or m.qty_delta <= 0 for m in movements
    ):
        blockers.append("入库单包含冲销、耗材扣减或其他非入库库存流水，请先核对")
    if receipts and db.scalar(select(func.count()).select_from(InventoryMovement).where(
        InventoryMovement.source_type == "goods_receipt_reversal",
        InventoryMovement.source_id.in_([str(r.id) for r in receipts]),
    )):
        blockers.append("存在采购冲销流水")
    # Keep shared or manually supplied procurement sources; never strip their
    # original attachments. Only remove unshared ERP-generated sources.
    source_ids = [s.id for s in sources if s.id in targets["deletable_ps_ids"] and
                  s.note.startswith("ERP导入 ") and s.paid_at is None and s.payer_party_id is None]
    blockers += removal._external_fk(db, PurchaseSource, source_ids, {
        ("public", "goods_receipts", "purchase_source_id"),
    })
    if db.scalar(select(func.count()).select_from(CoffeePurchaseFinanceLink).where(or_(
        CoffeePurchaseFinanceLink.goods_receipt_id.in_(targets["receipt_ids"]),
        (CoffeePurchaseFinanceLink.link_kind == "invoice") & CoffeePurchaseFinanceLink.target_id.in_(targets["invoice_ids"]),
        (CoffeePurchaseFinanceLink.link_kind == "bank_tx") & CoffeePurchaseFinanceLink.target_id.in_(targets["bank_tx_ids"]),
    ))):
        blockers.append("存在采购财务关联（含已释放历史），请先核对")
    # Check child FKs: no unexpected CASCADE or SET NULL to retained records.
    for model, rows in ((SalesOrderLedgerLine, sale_lines), (InvoiceLine, inv_lines),
                        (GoodsReceiptLine, receipt_lines)):
        blockers += removal._external_fk(db, model, [r.id for r in rows], set())
    # Refuse to leave any external evidence links to deleted business facts.
    pairs = (
        (("sales_order", "sales_order_ledger"), sales), (("sales_order_line", "sales_order_ledger_line"), sale_lines),
        (("invoice",), invoices), (("invoice_line",), inv_lines),
        (("bank_transaction", "bank_tx"), bank), (("goods_receipt",), receipts),
        (("goods_receipt_line",), receipt_lines), (("inventory_lot",), lots),
        (("inventory_movement",), movements), (("purchase_source",), [s for s in sources if s.id in source_ids]),
        (("import_staged_row",), staged),
    )
    links = []
    for types, rows in pairs:
        if not rows:
            continue
        matched = _rows(db, EvidenceLink, EvidenceLink.target_type.in_(types) &
                        EvidenceLink.target_id.in_([str(r.id) for r in rows]))
        for link in matched:
            if link.evidence_file_id not in file_ids or link.target_type != "goods_receipt" or link.relation_role != "source_file":
                blockers.append("存在其他原件或人工附件关联，请先核对")
            else:
                links.append(link)
    deletion = [
        (BankTransaction, bank), (InvoiceLine, inv_lines), (Invoice, invoices),
        (SalesOrderLedgerLine, sale_lines), (SalesOrderLedger, sales),
        (InventoryMovement, movements), (InventoryLot, lots),
        (GoodsReceiptLine, receipt_lines), (GoodsReceipt, receipts),
        (PurchaseSource, [s for s in sources if s.id in source_ids]),
        (EvidenceLink, links), (ImportStagedRow, staged),
    ]
    counts = {model.__tablename__: len(rows) for model, rows in deletion if rows}
    if not counts and not active and not allow_empty:
        blockers.append("所选原件没有待清理的加工数据")
    blockers = sorted(set(blockers))
    signature = {
        "operation": OUTCOME, "entity_id": entity_id, "category": category,
        "base": snapshot, "active_batches": active, "blockers": blockers,
        "deletion": {model.__tablename__: removal._snapshot(rows) for model, rows in deletion},
    }
    result = {
        "entity_id": entity_id, "category": category, "file_ids": base["file_ids"],
        "files": base["files"], "raw_rows_retained": base["raw_rows"],
        "batches_reset": len(active), "deleted": counts,
        "purchase_sources_retained": len(sources) - len(source_ids),
        "can_cleanup": not blockers, "blockers": blockers,
        "fingerprint": hashlib.sha256(_json(signature).encode()).hexdigest(),
    }
    return result, deletion, active


def preview(db: Session, entity_id: int, category: str, file_ids: list[int]):
    return _plan(db, entity_id, category, file_ids)[0]


def execute(db: Session, *, entity_id: int, category: str, file_ids: list[int],
            fingerprint: str, confirmation: str, reason: str, source_backup_confirmed: bool, actor):
    if "owner" not in actor.roles:
        fail("仅系统所有者可执行清理", "FORBIDDEN", 403)
    if confirmation != CONFIRMATION or not reason.strip() or not source_backup_confirmed:
        fail("请确认原始资料已备份并填写清理原因及确认词", "CLEANUP_CONFIRMATION", 422)
    try:
        removal._lock(db)
        db.expire_all()
        result, deletion, active = _plan(db, entity_id, category, file_ids)
        if fingerprint != result["fingerprint"]:
            fail("数据已发生变化，请重新预览", "CLEANUP_STALE")
        if not result["can_cleanup"]:
            fail("存在关联或业务限制，未清理任何数据")
        # Red/blue rows within the same selection may reference each other.
        inv_ids = [r.id for model, rows in deletion if model is Invoice for r in rows]
        if inv_ids:
            db.execute(update(Invoice).where(Invoice.id.in_(inv_ids)).values(original_invoice_id=None))
        for model, rows in deletion:
            if rows:
                deleted = db.execute(delete(model).where(model.id.in_([r.id for r in rows])))
                if deleted.rowcount != len(rows):
                    fail("清理数量发生变化，已撤销操作")
        for b in _rows(db, ImportBatch, ImportBatch.id.in_(active)):
            b.status = "rejected"  # existing schema / dedup predicates ignore rejected attempts
            b.rejected_reason = "手动清理加工数据：" + reason.strip()
            b.summary_json = {**(b.summary_json or {}), "processing_outcome": OUTCOME,
                              "outcome_note": "加工数据已清理，等待重新导入",
                              "cleaned_at": datetime.now(timezone.utc).isoformat()}
            b.valid_rows = b.error_rows = 0
        write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                        action="system.cleanup_imported_data", resource_type="entity",
                        resource_id=entity_id, after_snapshot={**result, "reason": reason.strip(),
                        "batch_ids": active, "source_backup_confirmed": True,
                        "originals_retained": True}, ip_address=actor.ip_address)
        db.commit()
        return {**result, "ok": True, "originals_retained": True}
    except SQLAlchemyError as exc:
        db.rollback()
        raise AppError("CLEANUP_FAILED", "清理失败，事务已回滚；请重新检查关联或稍后重试", status_code=409) from exc
    except Exception:
        db.rollback()
        raise
