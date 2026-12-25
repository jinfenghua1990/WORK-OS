"""Owner-only deletion of selected original evidence imports and safe business rollback.

The DB deletion executes in one locked PostgreSQL transaction, removing active metadata,
raw/staged references, and unlinked business records owned by the selected files.
Posted records with strong downstream links (dispatched sales, consumed FIFO lots,
claimed bank transactions, journal entries, closed periods, etc.) are blocked.
After DB commit succeeds, unreferenced R2 / local original objects are physically deleted.
"""
from __future__ import annotations

import hashlib
import logging

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.data_rebuild.service import _fk_references, _json, _qualified
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.foundation.service import write_audit_log

logger = logging.getLogger(__name__)

CONFIRMATION = "确认删除"
ACCEPTED_CONFIRMATIONS = {CONFIRMATION, "确认撤销导入"}
MAX_FILES = 20


def fail(message: str, code: str = "EVIDENCE_REMOVE_BLOCKED") -> None:
    raise AppError(code, message, status_code=409)


def _lock(db: Session, file_ids: list[int] | None = None) -> bool:
    # Purchase-only removal does not mutate unrelated historical invoice tables.
    # Lock the relevant writers and the selected evidence rows; FK checks protect
    # references from other tables during deletion.
    if file_ids:
        files = db.scalars(select(EvidenceFile).where(EvidenceFile.id.in_(file_ids))).all()
        if len(files) == len(set(file_ids)) and all(f.file_category in (
                "purchase_inbound_finished", "purchase_inbound_consumable") for f in files):
            names = ("evidence_files", "evidence_links", "import_batches", "import_raw_rows",
                     "import_staged_rows", "goods_receipts", "goods_receipt_lines",
                     "purchase_sources", "coffee_purchase_finance_links", "inventory_lots",
                     "inventory_movements", "fifo_consumptions", "inventory_issues",
                     "accounting_periods", "approval_requests", "journal_entries", "subledger_items")
            db.execute(text("SET LOCAL lock_timeout = '3s'"))
            db.execute(text("LOCK TABLE " + ", ".join(_qualified(db, "public", n) for n in sorted(names))
                            + " IN SHARE ROW EXCLUSIVE MODE"))
            db.execute(select(EvidenceFile.id).where(EvidenceFile.id.in_(file_ids)).with_for_update()).all()
            return True
    # Existing writers do not share an advisory lock. A short table lock protects
    # the dependency scan and atomic removal against concurrent imports/posting.
    tables = db.execute(text("""
        SELECT schemaname, tablename FROM pg_tables WHERE schemaname = 'public'
        ORDER BY schemaname, tablename
    """)).all()
    if not tables:
        fail("无法确定业务表范围")
    db.execute(text("SET LOCAL lock_timeout = '3s'"))
    names = ", ".join(_qualified(db, schema, table) for schema, table in tables)
    db.execute(text(f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE"))
    return False


def _external_fk(db: Session, parent, ids: list[int], allowed: set[tuple[str, str, str]]) -> list[str]:
    if not ids:
        return []
    q = db.get_bind().dialect.identifier_preparer.quote
    blockers = []
    for schema, table, col in _fk_references(db, parent):
        if (schema, table, col) in allowed:
            continue
        sql = f"SELECT count(*) FROM {_qualified(db, schema, table)} WHERE {q(col)} = ANY(CAST(:ids AS bigint[]))"
        n = db.scalar(text(sql), {"ids": ids}) or 0
        if n:
            blockers.append(f"存在下游引用：{table}.{col}（{n} 条）")
    return blockers


def _snapshot(rows) -> list[dict]:
    return [{col.name: getattr(row, col.name) for col in row.__table__.columns} for row in rows]


def _jsonb_array_ids(db: Session, table_name: str, ids: list[int]) -> list[int]:
    if not ids:
        return []
    return list(db.execute(text(f"""
        SELECT id FROM public.{table_name}
        WHERE evidence_file_id = ANY(CAST(:ids AS bigint[]))
           OR EXISTS (
               SELECT 1 FROM unnest(CAST(:ids AS bigint[])) AS t(fid)
               WHERE evidence_file_ids @> jsonb_build_array(t.fid)
                  OR evidence_file_ids @> jsonb_build_array(t.fid::text)
           )
        ORDER BY id
    """), {"ids": ids}).scalars().all())


def _plan(db: Session, file_ids: list[int], *, allow_source_outbound: bool = False):
    from app.modules.coffee.models import (
        CoffeePurchaseFinanceLink,
        FifoConsumption,
        GoodsReceipt,
        GoodsReceiptLine,
        InventoryIssue,
        InventoryLot,
        InventoryMovement,
        Item,
        PackagingBom,
        PurchaseOrderLine,
        PurchaseSource,
        SalesDispatch,
        SalesOrderLedger,
        SalesOrderLedgerLine,
        StocktakeLine,
    )
    from app.modules.ledger.models import AccountingPeriod, ApprovalRequest, JournalEntry, SubledgerItem
    from app.modules.treasury.models import BankTransaction, Invoice, TaxReconciliationPeriod

    ids = sorted(set(file_ids))
    if not ids or len(ids) > MAX_FILES or any(i <= 0 for i in ids):
        fail("请选择 1 至 20 份原始文件", "EVIDENCE_REMOVE_SCOPE")
    id_set = set(ids)
    files = db.scalars(select(EvidenceFile).where(EvidenceFile.id.in_(ids)).order_by(EvidenceFile.id)).all()
    if [f.id for f in files] != ids:
        fail("部分文件不存在或已删除，请刷新清单", "EVIDENCE_REMOVE_STALE")
    batches = db.scalars(select(ImportBatch).where(ImportBatch.evidence_file_id.in_(ids)).order_by(ImportBatch.id)).all()
    bids = [b.id for b in batches]
    raw = db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(bids)).order_by(ImportRawRow.id)).all() if bids else []
    staged = db.scalars(select(ImportStagedRow).where(ImportStagedRow.batch_id.in_(bids)).order_by(ImportStagedRow.id)).all() if bids else []
    rids, sids = [r.id for r in raw], [r.id for r in staged]
    links = db.scalars(select(EvidenceLink).where(EvidenceLink.evidence_file_id.in_(ids)).order_by(EvidenceLink.id)).all()
    by_batch = {str(b.id): b.evidence_file_id for b in batches}
    blockers: list[str] = []

    for f in files:
        if f.file_category == "conference_contract":
            blockers.append(f"文件 #{f.id} 是会议合同附件，必须从合同页处理")

    # 1. Bank transactions owned by selected files / batches
    bank_conds = [BankTransaction.evidence_file_id.in_(ids)]
    if bids:
        bank_conds.append(BankTransaction.import_batch_id.in_(bids))
    bank_txs = db.scalars(select(BankTransaction).where(or_(*bank_conds)).order_by(BankTransaction.id)).all()
    bank_tx_ids = [t.id for t in bank_txs]
    if any(
        t.claim_status != "unclaimed"
        or t.journal_entry_id is not None
        or t.claimed_subledger_item_id is not None
        or t.subledger_settlement_id is not None
        for t in bank_txs
    ):
        blockers.append("存在已认领或已生成财务凭证的银行流水，禁止删除")
    if bank_tx_ids and db.scalar(select(func.count()).select_from(CoffeePurchaseFinanceLink).where(
        CoffeePurchaseFinanceLink.link_kind == "bank_tx",
        CoffeePurchaseFinanceLink.target_id.in_(bank_tx_ids),
        CoffeePurchaseFinanceLink.status != "released",
    )):
        blockers.append("存在关联采购付款核销的银行流水，请先解除关联")
    blockers += _external_fk(db, BankTransaction, bank_tx_ids, set())

    # 2. Invoices owned by selected files / batches
    inv_conds = [Invoice.evidence_file_id.in_(ids)]
    if bids:
        inv_conds.append(Invoice.import_batch_id.in_(bids))
    invoices = db.scalars(select(Invoice).where(or_(*inv_conds)).order_by(Invoice.id)).all()
    invoice_ids = [inv.id for inv in invoices]
    if any(inv.journal_entry_id is not None or inv.tax_status != "pending" for inv in invoices):
        blockers.append("存在已认证/已核验或已入账的发票，禁止删除")
    if invoice_ids and db.scalar(select(func.count()).select_from(Invoice).where(
        Invoice.original_invoice_id.in_(invoice_ids), Invoice.id.not_in(invoice_ids),
    )):
        blockers.append("其他批次红字发票引用了本文件发票，禁止删除")
    if invoice_ids and db.scalar(select(func.count()).select_from(CoffeePurchaseFinanceLink).where(
        CoffeePurchaseFinanceLink.link_kind == "invoice",
        CoffeePurchaseFinanceLink.target_id.in_(invoice_ids),
        CoffeePurchaseFinanceLink.status != "released",
    )):
        blockers.append("存在关联采购发票匹配记录，请先解除关联")
    blockers += _external_fk(db, Invoice, invoice_ids, {
        ("public", "invoice_lines", "invoice_id"),
        ("public", "invoices", "original_invoice_id"),
    })

    # 3. Sales orders owned by selected batches
    sales_orders = db.scalars(
        select(SalesOrderLedger).where(SalesOrderLedger.import_batch_id.in_(bids)).order_by(SalesOrderLedger.id)
    ).all() if bids else []
    sales_order_ids = [o.id for o in sales_orders]
    if any(o.dispatch_status == "dispatched" for o in sales_orders):
        blockers.append("存在已出库的销售订单，须先反冲出库后再删除")
    if sales_order_ids and (
        db.scalar(select(func.count()).select_from(SalesDispatch).where(SalesDispatch.sales_order_id.in_(sales_order_ids)))
        or (not allow_source_outbound and db.scalar(select(func.count()).select_from(SalesOrderLedgerLine).where(
            SalesOrderLedgerLine.sales_order_id.in_(sales_order_ids),
            SalesOrderLedgerLine.actual_outbound_qty > 0,
        )))
        or db.scalar(select(func.count()).select_from(InventoryMovement).where(
            InventoryMovement.source_type == "sales_order",
            InventoryMovement.source_id.in_([str(i) for i in sales_order_ids]),
        ))
    ):
        blockers.append("销售订单已产生出库或库存流水，禁止删除")
    blockers += _external_fk(db, SalesOrderLedger, sales_order_ids, {
        ("public", "sales_order_ledger_lines", "sales_order_id"),
    })

    # 4. Goods receipts, lots, movements & purchase sources
    receipt_ids = _jsonb_array_ids(db, "goods_receipts", ids)
    receipt_id_set = set(receipt_ids)
    receipts = db.scalars(select(GoodsReceipt).where(GoodsReceipt.id.in_(receipt_ids)).order_by(GoodsReceipt.id)).all() if receipt_ids else []
    for gr in receipts:
        extra_files = [int(x) for x in (gr.evidence_file_ids or []) if str(x).isdigit() and int(x) not in id_set]
        if extra_files:
            blockers.append(f"采购入库单 {gr.receipt_no} 同时关联其他原始文件，请一并选择后删除")
        if gr.po_id is not None or gr.journal_entry_id is not None or gr.packaging_journal_entry_id is not None or gr.subledger_item_id is not None:
            blockers.append(f"采购入库单 {gr.receipt_no} 已关联采购订单或财务凭证，禁止删除")
    receipt_str_ids = [str(i) for i in receipt_ids]
    lots = db.scalars(select(InventoryLot).where(
        InventoryLot.source_type == "goods_receipt", InventoryLot.source_id.in_(receipt_str_ids),
    ).order_by(InventoryLot.id)).all() if receipt_str_ids else []
    lot_ids = [lot.id for lot in lots]
    movements = db.scalars(select(InventoryMovement).where(
        InventoryMovement.source_type.in_(("goods_receipt", "goods_receipt_reversal")),
        InventoryMovement.source_id.in_(receipt_str_ids),
    ).order_by(InventoryMovement.id)).all() if receipt_str_ids else []
    movement_ids = [m.id for m in movements]
    # A fully reversed receipt can be removed together with its exact opposite
    # movements. Never remove consumed lots or an incomplete reversal chain.
    reversed_ids = {str(r.id) for r in receipts if r.status == "reversed"}
    originals, reversals = {}, {}
    reversible_chain = True
    for m in movements:
        if m.source_id not in reversed_ids:
            if m.source_type != "goods_receipt":
                reversible_chain = False
            continue
        key = (m.source_id, m.source_line_id, m.item_id, m.warehouse_id)
        group = originals if m.source_type == "goods_receipt" else reversals
        if key in group or (m.source_type == "goods_receipt" and m.movement_type != "purchase_in") or (
                m.source_type == "goods_receipt_reversal" and m.movement_type != "reversal"):
            reversible_chain = False
        group[key] = m
    if originals.keys() != reversals.keys():
        reversible_chain = False
    for key in originals.keys() & reversals.keys():
        a, b = originals[key], reversals[key]
        if a.qty_delta != -b.qty_delta or a.total_cost != -b.total_cost or a.unit_cost != b.unit_cost:
            reversible_chain = False
    if any((lot.remaining_qty != 0 if lot.source_id in reversed_ids else
            lot.remaining_qty != lot.original_qty) for lot in lots):
        reversible_chain = False
    if not reversible_chain or (
        lot_ids and db.scalar(select(func.count()).select_from(FifoConsumption).where(FifoConsumption.lot_id.in_(lot_ids)))
    ):
        blockers.append("采购入库批次存在消耗、未完整冲销或异常流水，禁止删除")
    if any(m.journal_entry_id is not None for m in movements):
        blockers.append("采购入库库存流水已关联财务凭证，禁止删除")
    if receipt_ids and db.scalar(select(func.count()).select_from(CoffeePurchaseFinanceLink).where(
        CoffeePurchaseFinanceLink.goods_receipt_id.in_(receipt_ids),
        CoffeePurchaseFinanceLink.status != "released",
    )):
        blockers.append("采购入库单已关联付款/发票核对，请先解除关联")
    blockers += _external_fk(db, GoodsReceipt, receipt_ids, {
        ("public", "goods_receipt_lines", "receipt_id"),
        ("public", "coffee_purchase_finance_links", "goods_receipt_id"),
    })
    blockers += _external_fk(db, InventoryLot, lot_ids, set())
    blockers += _external_fk(db, InventoryMovement, movement_ids, set())

    ps_ids = list(db.execute(text("""
        SELECT id FROM public.purchase_sources
        WHERE EXISTS (
            SELECT 1 FROM unnest(CAST(:ids AS bigint[])) AS t(fid)
            WHERE evidence_file_ids @> jsonb_build_array(t.fid)
               OR evidence_file_ids @> jsonb_build_array(t.fid::text)
        )
        ORDER BY id
    """), {"ids": ids}).scalars().all())
    purchase_sources = db.scalars(
        select(PurchaseSource).where(PurchaseSource.id.in_(ps_ids)).order_by(PurchaseSource.id)
    ).all() if ps_ids else []
    deletable_ps_ids: list[int] = []
    strip_ps_ids: list[int] = []
    for ps in purchase_sources:
        ps_file_ids = {int(x) for x in (ps.evidence_file_ids or []) if str(x).isdigit()}
        remaining_gr = db.scalar(select(func.count()).select_from(GoodsReceipt).where(
            GoodsReceipt.purchase_source_id == ps.id,
            *( [GoodsReceipt.id.not_in(receipt_ids)] if receipt_ids else [] ),
        )) or 0
        has_fin_link = db.scalar(select(func.count()).select_from(CoffeePurchaseFinanceLink).where(
            CoffeePurchaseFinanceLink.purchase_source_id == ps.id,
        )) or 0
        if not remaining_gr and not has_fin_link and ps_file_ids.issubset(id_set):
            deletable_ps_ids.append(ps.id)
        else:
            strip_ps_ids.append(ps.id)

    # 5. Items owned by selected item/consumable archives
    raw_item_ids = sorted({
        int(link.target_id)
        for link in links
        if link.target_type == "coffee_item" and link.relation_role == "item_archive_source" and link.target_id.isdigit()
    })
    deletable_item_ids: list[int] = []
    if raw_item_ids:
        shared_item_ids = set(db.scalars(select(EvidenceLink.target_id).where(
            EvidenceLink.target_type == "coffee_item",
            EvidenceLink.relation_role == "item_archive_source",
            EvidenceLink.evidence_file_id.not_in(ids),
            EvidenceLink.target_id.in_([str(i) for i in raw_item_ids]),
        )).all())
        deletable_item_ids = [i for i in raw_item_ids if str(i) not in shared_item_ids]
    if deletable_item_ids:
        used_in_business = (
            db.scalar(select(func.count()).select_from(GoodsReceiptLine).where(
                GoodsReceiptLine.item_id.in_(deletable_item_ids),
                *([GoodsReceiptLine.receipt_id.not_in(receipt_ids)] if receipt_ids else []),
            ))
            or db.scalar(select(func.count()).select_from(InventoryLot).where(
                InventoryLot.item_id.in_(deletable_item_ids),
                *([InventoryLot.id.not_in(lot_ids)] if lot_ids else []),
            ))
            or db.scalar(select(func.count()).select_from(InventoryMovement).where(
                InventoryMovement.item_id.in_(deletable_item_ids),
                *([InventoryMovement.id.not_in(movement_ids)] if movement_ids else []),
            ))
            or db.scalar(select(func.count()).select_from(SalesOrderLedgerLine).where(
                SalesOrderLedgerLine.item_id.in_(deletable_item_ids),
                *([SalesOrderLedgerLine.sales_order_id.not_in(sales_order_ids)] if sales_order_ids else []),
            ))
            or db.scalar(select(func.count()).select_from(PurchaseOrderLine).where(PurchaseOrderLine.item_id.in_(deletable_item_ids)))
            or db.scalar(select(func.count()).select_from(PackagingBom).where(or_(
                PackagingBom.finished_item_id.in_(deletable_item_ids),
                PackagingBom.consumable_item_id.in_(deletable_item_ids),
            )))
            or db.scalar(select(func.count()).select_from(InventoryIssue).where(InventoryIssue.item_id.in_(deletable_item_ids)))
            or db.scalar(select(func.count()).select_from(StocktakeLine).where(StocktakeLine.item_id.in_(deletable_item_ids)))
        )
        if used_in_business:
            blockers.append("货品档案中的 SKU 已被采购入库、库存、配方或销售单引用，请先删除对应业务单据")
        blockers += _external_fk(db, Item, deletable_item_ids, {("public", "item_external_mappings", "item_id")})

    # 6. Period & tax lock checks
    affected_periods = sorted({
        *(t.period_ym for t in bank_txs if t.period_ym),
        *(inv.period_ym for inv in invoices if inv.period_ym),
        *(gr.period_ym for gr in receipts if gr.period_ym),
        *(o.order_date.strftime("%Y-%m") for o in sales_orders if o.order_date),
    })
    if affected_periods and db.scalar(select(func.count()).select_from(AccountingPeriod).where(
        AccountingPeriod.period_ym.in_(affected_periods),
        AccountingPeriod.status == "closed",
    )):
        blockers.append("涉及已结账会计期间，禁止删除")
    invoice_periods = sorted({inv.period_ym for inv in invoices if inv.period_ym})
    if invoice_periods and db.scalar(select(func.count()).select_from(TaxReconciliationPeriod).where(
        TaxReconciliationPeriod.period_ym.in_(invoice_periods),
        TaxReconciliationPeriod.status == "confirmed",
    )):
        blockers.append("涉及已确认的税务核对期间，禁止删除发票原件")

    # 7. Evidence link, cross-file raw row, generic FK, JSONB & polymorphic guards
    item_id_set = set(raw_item_ids)
    for link in links:
        valid_batch_link = (
            link.target_type == "import_batch"
            and link.relation_role == "source_file"
            and by_batch.get(link.target_id) == link.evidence_file_id
        )
        valid_receipt_link = link.target_type == "goods_receipt" and link.target_id.isdigit() and int(link.target_id) in receipt_id_set
        valid_item_link = (
            link.target_type == "coffee_item"
            and link.relation_role == "item_archive_source"
            and link.target_id.isdigit()
            and int(link.target_id) in item_id_set
        )
        if not (valid_batch_link or valid_receipt_link or valid_item_link):
            blockers.append(f"文件 #{link.evidence_file_id} 存在未覆盖的业务引用：{link.target_type}")
    if any(s.raw_row_id not in set(rids) for s in staged):
        blockers.append("加工行存在跨批次原始行关联")

    blockers += _external_fk(db, EvidenceFile, ids, {
        ("public", "import_batches", "evidence_file_id"),
        ("public", "evidence_links", "evidence_file_id"),
        ("public", "bank_transactions", "evidence_file_id"),
        ("public", "invoices", "evidence_file_id"),
        ("public", "goods_receipts", "evidence_file_id"),
    })
    blockers += _external_fk(db, ImportBatch, bids, {
        ("public", "import_raw_rows", "batch_id"),
        ("public", "import_staged_rows", "batch_id"),
        ("public", "bank_transactions", "import_batch_id"),
        ("public", "invoices", "import_batch_id"),
        ("public", "sales_order_ledger", "import_batch_id"),
    })
    blockers += _external_fk(db, ImportRawRow, rids, {("public", "import_staged_rows", "raw_row_id")})
    blockers += _external_fk(db, ImportStagedRow, sids, set())
    if rids and db.scalar(select(func.count()).select_from(ImportStagedRow).where(
        ImportStagedRow.raw_row_id.in_(rids), ImportStagedRow.batch_id.not_in(bids),
    )):
        blockers.append("其他批次引用了所选原始行")

    arrays = db.execute(text("""
        SELECT table_schema, table_name, column_name FROM information_schema.columns
        WHERE table_schema='public' AND data_type='jsonb'
        AND column_name IN ('evidence_file_ids','import_batch_ids','raw_row_ids','staged_row_ids')
    """)).all()
    targets = {"evidence_file_ids": ids, "import_batch_ids": bids, "raw_row_ids": rids, "staged_row_ids": sids}
    quote = db.get_bind().dialect.identifier_preparer.quote
    for schema, table, col in arrays:
        if (schema, table, col) in {("public", "goods_receipts", "evidence_file_ids"), ("public", "purchase_sources", "evidence_file_ids")}:
            continue
        selected = targets[col]
        if not selected:
            continue
        column = quote(col)
        n = db.scalar(text(f"""SELECT count(*) FROM {_qualified(db, schema, table)}
            WHERE EXISTS (SELECT 1 FROM unnest(CAST(:ids AS bigint[])) AS t(id)
            WHERE {column} @> jsonb_build_array(t.id) OR {column} @> jsonb_build_array(t.id::text))"""),
            {"ids": selected}) or 0
        if n:
            blockers.append(f"存在业务附件/批次数组引用：{table}.{col}（{n} 条）")

    owned_keys = sorted({
        *(t.source_key for t in bank_txs if t.source_key),
        *(inv.source_key for inv in invoices if inv.source_key),
        *(o.source_key for o in sales_orders if o.source_key),
    })
    if owned_keys and db.scalar(
        select(func.count())
        .select_from(ImportStagedRow)
        .join(ImportBatch, ImportBatch.id == ImportStagedRow.batch_id)
        .where(
            ImportStagedRow.source_key.in_(owned_keys),
            ImportBatch.id.not_in(bids or [-1]),
            ImportBatch.status != "rejected",
        )
    ):
        blockers.append("其他已导入批次存在相同来源记录并依赖本文件去重，请先删除较晚导入的重叠文件或一同勾选删除")

    poly_pairs = (
        ("evidence_file", ids),
        ("import_batch", bids),
        ("import_raw_row", rids),
        ("import_staged_row", sids),
        ("bank_transaction", bank_tx_ids),
        ("invoice", invoice_ids),
        ("sales_order", sales_order_ids),
        ("goods_receipt", receipt_ids),
    )
    for model in (ApprovalRequest, JournalEntry, SubledgerItem):
        for typ, selected in poly_pairs:
            if selected and db.scalar(select(func.count()).select_from(model).where(
                model.target_type == typ if model is ApprovalRequest else model.source_type == typ,
                (model.target_id if model is ApprovalRequest else model.source_id).in_([str(i) for i in selected]),
            )):
                blockers.append(f"存在财务或审批关联：{model.__tablename__} / {typ}")

    blockers = sorted(set(blockers))
    file_items = [{"id": f.id, "filename": f.original_filename, "storage_backend": f.storage_backend,
                   "batch_count": sum(b.evidence_file_id == f.id for b in batches)}
                  for f in files]
    business_impact = {
        "bank_transactions": len(bank_tx_ids),
        "invoices": len(invoice_ids),
        "sales_orders": len(sales_order_ids),
        "goods_receipts": len(receipt_ids),
        "inventory_lots": len(lot_ids),
        "inventory_movements": len(movement_ids),
        "items": len(deletable_item_ids),
    }
    cascade_targets = {
        "bank_tx_ids": bank_tx_ids,
        "invoice_ids": invoice_ids,
        "sales_order_ids": sales_order_ids,
        "receipt_ids": receipt_ids,
        "lot_ids": lot_ids,
        "movement_ids": movement_ids,
        "deletable_ps_ids": deletable_ps_ids,
        "strip_ps_ids": strip_ps_ids,
        "deletable_item_ids": deletable_item_ids,
    }
    snapshot = {
        "files": _snapshot(files),
        "batches": _snapshot(batches),
        "raw": _snapshot(raw),
        "staged": _snapshot(staged),
        "links": _snapshot(links),
        "business_impact": business_impact,
        "cascade_targets": cascade_targets,
        "blockers": blockers,
    }
    result = {
        "file_ids": ids,
        "files": file_items,
        "batch_count": len(bids),
        "raw_rows": len(raw),
        "staged_rows": len(staged),
        "link_count": len(links),
        "business_impact": business_impact,
        "can_remove": not blockers,
        "blockers": blockers,
        "original_object_retained": False,
        "fingerprint": hashlib.sha256(_json(snapshot).encode()).hexdigest(),
    }
    return result, files, bids, snapshot, cascade_targets


def preview(db: Session, file_ids: list[int]) -> dict:
    return _plan(db, file_ids)[0]


def execute(db: Session, storage, file_ids: list[int], fingerprint: str, confirmation: str, reason: str, actor) -> dict:
    from app.modules.coffee.models import (
        CoffeePurchaseFinanceLink,
        GoodsReceipt,
        GoodsReceiptLine,
        InventoryLot,
        InventoryMovement,
        Item,
        PurchaseSource,
        SalesOrderLedger,
        SalesOrderLedgerLine,
    )
    from app.modules.treasury.models import BankTransaction, Invoice, InvoiceLine

    if "owner" not in actor.roles:
        raise AppError("FORBIDDEN", "仅系统所有者可删除原始凭证", status_code=403)
    if confirmation not in ACCEPTED_CONFIRMATIONS or not reason.strip():
        fail("请输入删除原因及确认文字", "EVIDENCE_REMOVE_CONFIRMATION")
    try:
        purchase_only_lock = _lock(db, file_ids)
        db.expire_all()
        plan, files, bids, snapshot, targets = _plan(db, file_ids)
        if purchase_only_lock is True and any(plan["business_impact"][k] for k in
                                      ("bank_transactions", "invoices", "sales_orders", "items")):
            fail("采购原件关联其他业务，无法使用采购范围删除")
        if not plan["can_remove"]:
            fail("存在下游引用、已认领/出库或已结账记录，未删除任何文件")
        if fingerprint != plan["fingerprint"]:
            fail("影响范围已变化，请重新预览", "EVIDENCE_REMOVE_STALE")
        ids = plan["file_ids"]
        id_set = set(ids)

        bank_tx_ids = targets["bank_tx_ids"]
        invoice_ids = targets["invoice_ids"]
        sales_order_ids = targets["sales_order_ids"]
        receipt_ids = targets["receipt_ids"]
        lot_ids = targets["lot_ids"]
        movement_ids = targets["movement_ids"]
        deletable_ps_ids = targets["deletable_ps_ids"]
        strip_ps_ids = targets["strip_ps_ids"]
        deletable_item_ids = targets["deletable_item_ids"]

        if bank_tx_ids:
            db.execute(delete(BankTransaction).where(BankTransaction.id.in_(bank_tx_ids)))
        if invoice_ids:
            db.execute(update(Invoice).where(Invoice.id.in_(invoice_ids)).values(original_invoice_id=None))
            db.execute(delete(InvoiceLine).where(InvoiceLine.invoice_id.in_(invoice_ids)))
            db.execute(delete(Invoice).where(Invoice.id.in_(invoice_ids)))
        if sales_order_ids:
            db.execute(delete(SalesOrderLedgerLine).where(SalesOrderLedgerLine.sales_order_id.in_(sales_order_ids)))
            db.execute(delete(SalesOrderLedger).where(SalesOrderLedger.id.in_(sales_order_ids)))
        if receipt_ids:
            db.execute(
                update(CoffeePurchaseFinanceLink)
                .where(CoffeePurchaseFinanceLink.goods_receipt_id.in_(receipt_ids))
                .values(goods_receipt_id=None)
            )
        if movement_ids:
            db.execute(delete(InventoryMovement).where(InventoryMovement.id.in_(movement_ids)))
        if lot_ids:
            db.execute(delete(InventoryLot).where(InventoryLot.id.in_(lot_ids)))
        if receipt_ids:
            db.execute(delete(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id.in_(receipt_ids)))
            db.execute(delete(GoodsReceipt).where(GoodsReceipt.id.in_(receipt_ids)))
        if deletable_ps_ids:
            db.execute(delete(PurchaseSource).where(PurchaseSource.id.in_(deletable_ps_ids)))
        if strip_ps_ids:
            for ps in db.scalars(select(PurchaseSource).where(PurchaseSource.id.in_(strip_ps_ids))).all():
                ps.evidence_file_ids = [
                    x for x in (ps.evidence_file_ids or []) if not (str(x).isdigit() and int(x) in id_set)
                ]
        if deletable_item_ids:
            db.execute(delete(Item).where(Item.id.in_(deletable_item_ids)))

        db.execute(delete(EvidenceLink).where(EvidenceLink.evidence_file_id.in_(ids)))
        if bids:
            db.execute(delete(ImportStagedRow).where(ImportStagedRow.batch_id.in_(bids)))
            db.execute(delete(ImportRawRow).where(ImportRawRow.batch_id.in_(bids)))
            db.execute(delete(ImportBatch).where(ImportBatch.id.in_(bids)))
        db.execute(delete(EvidenceFile).where(EvidenceFile.id.in_(ids)))
        db.flush()

        candidate_keys = sorted({f.object_key for f in files if f.object_key})
        still_referenced = (
            set(db.scalars(select(EvidenceFile.object_key).where(EvidenceFile.object_key.in_(candidate_keys))).all())
            if candidate_keys
            else set()
        )
        seen_purge: set[tuple[str, str]] = set()
        keys_to_purge: list[tuple[str, str]] = []
        for f in files:
            pair = (f.storage_backend, f.object_key)
            if f.object_key and f.object_key not in still_referenced and pair not in seen_purge:
                seen_purge.add(pair)
                keys_to_purge.append(pair)

        result = {
            "removed_files": len(ids),
            "removed_batches": len(bids),
            "removed_raw_rows": plan["raw_rows"],
            "removed_staged_rows": plan["staged_rows"],
            "business_impact": plan["business_impact"],
            "deleted_storage_objects": 0,
            "storage_delete_warnings": [],
            "original_object_retained": False,
        }
        for f in snapshot["files"]:
            write_audit_log(
                db,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="evidence.delete_with_business",
                resource_type="evidence_file",
                resource_id=f["id"],
                before_snapshot=f,
                after_snapshot={
                    "removed_files": result["removed_files"],
                    "removed_batches": result["removed_batches"],
                    "business_impact": plan["business_impact"],
                    "reason": reason.strip(),
                    "file_ids": ids,
                    "batch_ids": bids,
                },
                ip_address=actor.ip_address,
            )
        db.commit()

        deleted_objects = 0
        warnings: list[str] = []
        for backend_name, key in keys_to_purge:
            if storage is None or getattr(storage, "backend_name", None) != backend_name:
                warnings.append(f"{key} 所在存储后端（{backend_name}）与当前运行时不一致，未物理删除")
                continue
            try:
                if storage.delete_object(key):
                    deleted_objects += 1
            except Exception as exc:
                logger.warning("Failed to delete storage object %s: %s", key, exc)
                warnings.append(f"{key} 物理删除失败：{exc}")
        result["deleted_storage_objects"] = deleted_objects
        result["storage_delete_warnings"] = warnings
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise AppError("EVIDENCE_REMOVE_TRANSACTION_BLOCKED", "数据库忙或存在关联，删除已回滚", status_code=409) from exc
    except Exception:
        db.rollback()
        raise

