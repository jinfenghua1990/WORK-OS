"""Regression tests for coffee business & accounting logic fixes:
1. Packaging/consumable FIFO cost retained in receipt audit snapshot & packaging summary.
2. Sales dispatch reversal (lot restoration, reversal movement, JE reversal, period/cost-correction guards, clean re-dispatch).
3. Closed-period sales dispatch reports `gl_skipped_closed_orders` in result & audit snapshot.
4. Consumable receipt correction excludes already-reversed `pkg_rev:` packaging_use movements.
5. Pre-dispatch sales orders with `actual_outbound_qty > 0` remain `pending` (dispatchable).
6. Post-link red invoice offset reducing net cap below active link triggers `red_offset_exceeded` alert.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.coffee.finance_recon_service import build_reconciliation_detail
from app.modules.coffee.inventory_summary import inventory_activity, get_inventory_summary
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
    PurchaseSource,
    SalesDispatch,
    SalesOrderLedger,
    SalesOrderLedgerLine,
    Stocktake,
    Warehouse,
)
from app.modules.coffee.receipt_service import (
    confirm_direct_goods_receipt,
    correct_posted_consumable_receipt,
    create_direct_goods_receipt,
    get_direct_receipt_packaging,
    return_direct_goods_receipt_to_draft,
)
from app.modules.coffee.schemas import (
    DirectGoodsReceiptCreateRequest,
    DirectGoodsReceiptLineIn,
    DirectGoodsReceiptUpdateRequest,
    PurchaseSourceIn,
    SalesDispatchBatchRequest,
)
from app.modules.coffee.service import (
    dispatch_sales_orders,
    reverse_sales_dispatch,
    serialize_sales_orders,
)
from app.modules.foundation.deps import CurrentUser
from app.modules.business_bridge.models import alloc as biz_invoice_allocations
from app.modules.foundation.models import AuditLog, BusinessLine, Currency, Entity, Party, Uom, User
from app.modules.ledger.models import (
    Account,
    AccountingPeriod,
    JournalEntry,
    JournalLine,
    SubledgerItem,
    SubledgerSettlement,
)
from app.modules.treasury.models import (
    BankTransaction,
    BankTxAllocation,
    ExpenseAllocation,
    Invoice,
    InvoiceTaxEvent,
    OperatingExpense,
    PersonalAdvance,
    TaxReconciliationPeriod,
)


def _make_db():
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _register_pg_compat(dbapi_conn, _conn_record):
        dbapi_conn.create_function("hashtextextended", 2, lambda s, seed: hash((s, seed)) & 0x7FFFFFFF)
        dbapi_conn.create_function("pg_advisory_xact_lock", 1, lambda _k: None)

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _sqlite_identity(conn, cursor, statement, parameters, context, executemany):
        # Only INTEGER PRIMARY KEY aliases rowid in SQLite.
        if statement.lstrip().startswith("CREATE TABLE"):
            statement = statement.replace("\tid BIGINT NOT NULL", "\tid INTEGER NOT NULL")
        return statement, parameters

    tables = [
        Currency.__table__,
        Uom.__table__,
        Entity.__table__,
        BusinessLine.__table__,
        User.__table__,
        Party.__table__,
        AuditLog.__table__,
        Account.__table__,
        AccountingPeriod.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        SubledgerItem.__table__,
        SubledgerSettlement.__table__,
        BankTransaction.__table__,
        BankTxAllocation.__table__,
        Invoice.__table__,
        biz_invoice_allocations,
        InvoiceTaxEvent.__table__,
        OperatingExpense.__table__,
        ExpenseAllocation.__table__,
        PersonalAdvance.__table__,
        TaxReconciliationPeriod.__table__,
        Warehouse.__table__,
        Item.__table__,
        PackagingBom.__table__,
        PurchaseSource.__table__,
        GoodsReceipt.__table__,
        GoodsReceiptLine.__table__,
        InventoryLot.__table__,
        InventoryMovement.__table__,
        InventoryIssue.__table__,
        FifoConsumption.__table__,
        Stocktake.__table__,
        CoffeePurchaseFinanceLink.__table__,
        SalesOrderLedger.__table__,
        SalesOrderLedgerLine.__table__,
        SalesDispatch.__table__,
    ]
    for tbl in tables:
        tbl.create(engine, checkfirst=True)
    db = sessionmaker(bind=engine)()

    db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
    db.add(Uom(code="PCS", name="个", decimal_places=0))
    db.add(Entity(id=1, code="E1", name="咖啡主体", base_currency="CNY"))
    db.add(BusinessLine(id=1, code="coffee", name="B2C咖啡", is_active=True))
    db.add(User(id=1, username="owner", password_hash="x", display_name="Owner"))
    db.add_all([
        Account(id=10, code="5401", name="主营业务成本", category="expense", normal_side="debit", is_active=True),
        Account(id=11, code="1405", name="库存商品", category="asset", normal_side="debit", is_active=True),
        Account(id=12, code="1403", name="原材料", category="asset", normal_side="debit", is_active=True),
    ])
    db.add(AccountingPeriod(entity_id=1, period_ym="2026-08", status="open"))
    db.add(AccountingPeriod(entity_id=1, period_ym="2026-07", status="closed"))
    db.add_all([
        Warehouse(id=1, entity_id=1, code="WH-SELL", name="常州发货仓", warehouse_type="b2c", is_sellable=True, is_active=True),
        Warehouse(id=2, entity_id=1, code="WH-FAC", name="河北工厂仓", warehouse_type="factory", is_sellable=False, is_active=True),
    ])
    db.commit()
    actor = CurrentUser(
        id=1,
        username="owner",
        display_name="Owner",
        email="owner@example.com",
        roles={"owner", "finance_approver"},
        ip_address="127.0.0.1",
    )
    return db, actor


def test_sales_dispatch_reverse_and_redispatch_and_closed_period_notice():
    db, actor = _make_db()
    db.add(
        Item(
            id=100,
            entity_id=1,
            sku_code="FG-01",
            name="意式特浓",
            item_type="finished",
            uom_code="PCS",
            logical_warehouse_id=1,
            latest_purchase_unit_cost=Decimal("10.000000"),
            is_active=True,
        )
    )
    db.add(
        InventoryLot(
            id=1,
            entity_id=1,
            warehouse_id=1,
            item_id=100,
            lot_no="LOT-1",
            receipt_date=date(2026, 7, 1),
            original_qty=Decimal("10.0000"),
            remaining_qty=Decimal("10.0000"),
            unit_cost=Decimal("15.000000"),
            source_type="manual",
            source_id="seed",
            created_by=1,
        )
    )
    # Order 1: open period 2026-08, with pre-filled actual_outbound_qty > 0 (Fix #5 check too!)
    so_open = SalesOrderLedger(
        id=1,
        entity_id=1,
        order_no="SO-OPEN-1",
        order_date=date(2026, 8, 5),
        ship_date=date(2026, 8, 5),
        dispatch_status="pending",
        total_sales_amount=Decimal("100.0000"),
        source_key="k:open:1",
        created_by=1,
    )
    so_closed = SalesOrderLedger(
        id=2,
        entity_id=1,
        order_no="SO-CLOSED-1",
        order_date=date(2026, 7, 10),
        ship_date=date(2026, 7, 10),
        dispatch_status="pending",
        total_sales_amount=Decimal("60.0000"),
        source_key="k:closed:1",
        created_by=1,
    )
    db.add_all([so_open, so_closed])
    db.add_all([
        SalesOrderLedgerLine(
            id=1, sales_order_id=1, line_no=1, sku_code="FG-01", item_id=100,
            goods_name="意式特浓", qty=Decimal("4"), actual_outbound_qty=Decimal("4"),
            unit_price=Decimal("25"), line_amount=Decimal("100"),
        ),
        SalesOrderLedgerLine(
            id=2, sales_order_id=2, line_no=1, sku_code="FG-01", item_id=100,
            goods_name="意式特浓", qty=Decimal("2"), actual_outbound_qty=Decimal("2"),
            unit_price=Decimal("30"), line_amount=Decimal("60"),
        ),
    ])
    db.commit()

    # Fix #5: pre-dispatch order with actual_outbound_qty > 0 stays 'pending', not 'error'.
    serialized_before = serialize_sales_orders(db, [so_open])
    assert serialized_before[0].dispatch_status == "pending"

    # Dispatch open-period order
    res_open = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[1], use_order_quantity=True),
        actor,
    )
    assert res_open.dispatched_count == 1
    assert res_open.gl_skipped_closed_orders == 0
    assert Decimal(res_open.total_cogs_cost) == Decimal("60.00")
    orig_je_id = res_open.dispatches[0].journal_entry_id
    assert orig_je_id is not None
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("6.0000")

    # Fix #3: closed-period dispatch tracks gl_skipped_closed_orders == 1
    res_closed = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[2], use_order_quantity=True),
        actor,
    )
    assert res_closed.dispatched_count == 1
    assert res_closed.gl_skipped_closed_orders == 1
    assert res_closed.dispatches[0].journal_entry_id is None
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("4.0000")

    # Fix #2: reverse open-period sales dispatch atomically restores lot + reverses JE + resets status to pending
    rev = reverse_sales_dispatch(db, 1, "测试冲销出库", actor)
    assert rev.sales_order_id == 1
    assert rev.dispatch_status == "pending"
    assert Decimal(rev.restored_qty) == Decimal("4")
    assert Decimal(rev.reversed_cogs_cost) == Decimal("60.00")
    assert rev.reversed_journal_entry_id is not None

    assert db.get(InventoryLot, 1).remaining_qty == Decimal("8.0000")
    assert db.get(JournalEntry, orig_je_id).status == "reversed"
    assert db.get(JournalEntry, rev.reversed_journal_entry_id).status == "posted"
    assert db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == 1)) is None

    from app.modules.tax_integration.parallel_test import _active_outbound
    august = (date(2026, 8, 1), date(2026, 8, 31))
    assert _active_outbound(db, 1, *august) == (0, Decimal("0.00"))
    # Only the other sale (two pieces) remains. A reversal is not an inbound purchase.
    assert sum(Decimal(r["out_qty"]) for r in inventory_activity(db, 1)) == 2
    assert get_inventory_summary(db, 1)["kpi"]["outbound_cost_amt"] == "30.00"

    # Serialized order after reversal is cleanly 'pending', not 'error'
    so_open_refreshed = db.get(SalesOrderLedger, 1)
    assert serialize_sales_orders(db, [so_open_refreshed])[0].dispatch_status == "pending"

    # Re-dispatching the reversed order succeeds cleanly with new cycle suffix!
    res_again = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[1], use_order_quantity=True),
        actor,
    )
    assert res_again.dispatched_count == 1
    assert _active_outbound(db, 1, *august) == (1, Decimal("60.00"))
    assert res_again.dispatches[0].journal_entry_id is not None
    assert res_again.dispatches[0].journal_entry_id != orig_je_id
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("4.0000")
    assert serialize_sales_orders(db, [db.get(SalesOrderLedger, 1)])[0].dispatch_status == "dispatched"

    # Guard: reversing a sales dispatch whose period is closed with a posted JE must fail
    period_aug = db.scalar(select(AccountingPeriod).where(AccountingPeriod.entity_id == 1, AccountingPeriod.period_ym == "2026-08"))
    period_aug.status = "closed"
    db.commit()
    with pytest.raises(AppError):
        reverse_sales_dispatch(db, 1, "已关账尝试冲销", actor)


def _packaged_receipts(monkeypatch):
    from app.modules.coffee import receipt_service as rs

    seq = {"n": 0}

    def _fake_next_doc_no(_db, prefix, ref_date, _model, _field):
        seq["n"] += 1
        return f"{prefix}-{ref_date.strftime('%Y%m%d')}-{seq['n']:04d}"

    monkeypatch.setattr(rs, "_next_doc_no", _fake_next_doc_no)

    db, actor = _make_db()
    con = Item(
        id=201, entity_id=1, sku_code="HC-BOX", name="包装盒", item_type="consumable",
        uom_code="PCS", logical_warehouse_id=2, latest_purchase_unit_cost=Decimal("2.50"), is_active=True,
    )
    fin = Item(
        id=202, entity_id=1, sku_code="FG-BEAN", name="咖啡豆", item_type="finished",
        uom_code="PCS", packaging_mode="bom", logical_warehouse_id=1, latest_purchase_unit_cost=Decimal("20.00"), is_active=True,
    )
    db.add_all([con, fin])
    db.flush()
    db.add(PackagingBom(entity_id=1, finished_item_id=202, consumable_item_id=201, qty_per_unit=Decimal("1"), is_active=True))
    db.commit()

    # 1. Create and confirm consumable receipt (50 pcs @ 2.50)
    gr_con = create_direct_goods_receipt(
        db,
        DirectGoodsReceiptCreateRequest(
            entity_id=1,
            warehouse_id=2,
            receipt_date=date(2026, 8, 1),
            source=PurchaseSourceIn(platform_code="1688", platform_order_no="PO-CON-1", supplier_name="包装厂", paid_amount="125.00"),
            lines=[DirectGoodsReceiptLineIn(item_id=201, qty_received="50", unit_cost="2.50")],
        ),
        actor,
    )
    confirm_direct_goods_receipt(db, gr_con.id, actor)

    # 2. Create and confirm finished receipt (10 pcs @ 20.00 -> consumes 10 consumables = 25.00)
    gr_fin = create_direct_goods_receipt(
        db,
        DirectGoodsReceiptCreateRequest(
            entity_id=1,
            warehouse_id=1,
            receipt_date=date(2026, 8, 2),
            source=PurchaseSourceIn(platform_code="1688", platform_order_no="PO-FIN-1", supplier_name="咖啡厂", paid_amount="200.00"),
            lines=[DirectGoodsReceiptLineIn(item_id=202, qty_received="10", unit_cost="20.00")],
        ),
        actor,
    )
    confirm_direct_goods_receipt(db, gr_fin.id, actor)

    return db, actor, gr_con, gr_fin


def test_inventory_activity_includes_older_packaging_beyond_movement_page(monkeypatch):
    db, actor, _, _ = _packaged_receipts(monkeypatch)
    db.add_all([
        InventoryMovement(
            movement_no=f"EXTRA-{i}", entity_id=1, warehouse_id=1, item_id=202,
            inventory_type="finished", movement_type="purchase_in", movement_date=date(2026, 9, 1),
            qty_delta=Decimal("1"), total_cost=Decimal("20"), created_by=actor.id,
        )
        for i in range(501)
    ])
    db.flush()
    activity = inventory_activity(db, 1)
    assert sum(Decimal(row["packaging_cost"]) for row in activity) == 25
    assert sum(Decimal(row["in_qty"]) for row in activity if row["item_id"] == 202) == 511
    assert sum(Decimal(row["out_qty"]) for row in activity if row["item_id"] == 201) == 10
    assert inventory_activity(db, 2) == []


def test_correct_finished_quantity_and_packaging(monkeypatch):
    from app.modules.coffee.cost_correction import correct_purchase_cost
    from app.modules.coffee.schemas import ReceiptQuantityCorrection
    db, actor, _, gr = _packaged_receipts(monkeypatch)
    def correct(qty):
        payload = ReceiptQuantityCorrection(receipt_id=gr.id, line_id=gr.lines[0].id,
            expected_qty="10", expected_amount="200", qty=qty)
        return correct_purchase_cost(db, gr.purchase_source_id, payload, actor)

    with pytest.raises(AppError, match="耗材"):
        correct("100")
    db.rollback()
    updated = correct("20")
    assert Decimal(updated.lines[0].unit_cost) == 10
    assert get_direct_receipt_packaging(db, gr.id).total_packaging_cost == "50.00"
    assert db.scalar(select(InventoryLot.remaining_qty).where(InventoryLot.item_id == 201)) == 30
    assert db.scalar(select(InventoryIssue.qty)) == 20
    with pytest.raises(AppError):
        correct("20")


def test_packaging_cost_tracking_and_consumable_correction_ignores_reversed_packaging_use(monkeypatch):
    db, actor, gr_con, gr_fin = _packaged_receipts(monkeypatch)
    # Fix #1: get_direct_receipt_packaging reports active packaging cost 25.00, and audit log captures it
    pkg_info = get_direct_receipt_packaging(db, gr_fin.id)
    assert pkg_info.total_packaging_cost == "25.00"
    confirm_log = db.scalar(
        select(AuditLog)
        .where(AuditLog.action == "coffee.goods_receipt.confirm", AuditLog.resource_id == str(gr_fin.id))
        .order_by(AuditLog.id.desc())
    )
    assert confirm_log is not None
    assert confirm_log.after_snapshot.get("packaging_cost_total") == "25.00"

    con_source = PurchaseSourceIn(platform_code="1688", platform_order_no="PO-CON-1", supplier_name="包装厂", paid_amount="125.00")

    # While finished receipt is posted, correcting consumable receipt MUST be blocked by active packaging_use
    with pytest.raises(AppError) as exc_info:
        correct_posted_consumable_receipt(
            db,
            gr_con.id,
            DirectGoodsReceiptUpdateRequest(
                warehouse_id=2,
                receipt_date=date(2026, 8, 1),
                source=con_source,
                lines=[DirectGoodsReceiptLineIn(item_id=201, inventory_type="consumable", qty_received="50", unit_cost="3.00")],
            ),
            actor,
        )
    assert exc_info.value.code == "LATER_CONSUMPTION_EXISTS"

    # 3. Return finished receipt to draft (creates pkg_rev:<id> reversal movement)
    return_direct_goods_receipt_to_draft(db, gr_fin.id, "先退回草稿以便修正耗材入库单", actor)
    assert get_direct_receipt_packaging(db, gr_fin.id).total_packaging_cost == "0.00"

    activity = inventory_activity(db, 1)
    assert sum(Decimal(r["packaging_cost"]) for r in activity) == 0
    assert all(Decimal(r["out_qty"]) == 0 for r in activity if r["item_id"] == 201)
    assert get_inventory_summary(db, 1)["kpi"]["outbound_cost_amt"] == "0.00"

    # Fix #4: Now consumable correction MUST succeed because the only later packaging_use was reversed!
    corrected = correct_posted_consumable_receipt(
        db,
        gr_con.id,
        DirectGoodsReceiptUpdateRequest(
            warehouse_id=2,
            receipt_date=date(2026, 8, 1),
            source=con_source,
            lines=[DirectGoodsReceiptLineIn(item_id=201, inventory_type="consumable", qty_received="50", unit_cost="3.00")],
        ),
        actor,
    )
    assert corrected.status == "posted"
    assert Decimal(corrected.lines[0].unit_cost) == Decimal("3.000000")


def test_post_link_red_offset_exceeded_flag():
    db, actor = _make_db()
    src = PurchaseSource(
        id=1, entity_id=1, platform_code="1688", platform_order_no="PO-RED-1",
        supplier_name="供应商A", paid_amount=Decimal("100.00"), currency_code="CNY", created_by=1,
    )
    fin = Item(
        id=301, entity_id=1, sku_code="FG-RED", name="咖啡A", item_type="finished",
        uom_code="PCS", logical_warehouse_id=1, is_active=True,
    )
    gr = GoodsReceipt(
        id=1, receipt_no="GR-RED-1", entity_id=1, purchase_source_id=1, warehouse_id=1,
        receipt_date=date(2026, 8, 1), period_ym="2026-08", status="posted", created_by=1,
    )
    gr_ln = GoodsReceiptLine(
        id=1, receipt_id=1, line_no=1, item_id=301, sku_snapshot="FG-RED",
        product_name_snapshot="咖啡A", inventory_type_snapshot="finished", uom_code="PCS",
        qty_received=Decimal("10"), unit_cost=Decimal("10"), line_cost_total=Decimal("100.00"),
    )
    blue_inv = Invoice(
        id=10, entity_id=1, direction="input", invoice_no="BLUE-001", invoice_type="数电普通发票",
        issue_date=date(2026, 8, 2), period_ym="2026-08", counterparty_name="供应商A",
        currency_code="CNY", amount_excl_tax=Decimal("90.00"), tax_amount=Decimal("10.00"),
        total_amount=Decimal("100.00"), base_amount_excl_tax=Decimal("90.00"),
        base_tax_amount=Decimal("10.00"), base_total_amount=Decimal("100.00"),
        tax_status="pending", is_red=False, source_key="inv:blue:10", created_by=1,
    )
    db.add_all([src, fin, gr, gr_ln, blue_inv])
    db.flush()
    db.execute(
        biz_invoice_allocations.insert().values(
            invoice_id=10,
            business_line_id=1,
            net=Decimal("90.00"),
            tax=Decimal("10.00"),
            active=True,
            reason="test coffee allocation",
            created_by=1,
        )
    )
    db.commit()

    # Link full 100.00 of the blue invoice
    db.add(
        CoffeePurchaseFinanceLink(
            entity_id=1,
            purchase_source_id=1,
            goods_receipt_id=1,
            link_kind="invoice",
            target_id=10,
            linked_amount=Decimal("100.00"),
            match_mode="manual",
            match_basis="test link",
            status="active",
            created_by=1,
        )
    )
    db.commit()
    detail_ok = build_reconciliation_detail(db, src, actor)
    assert detail_ok.summary.invoice_status == "linked"
    assert detail_ok.summary.red_offset_exceeded is False
    assert detail_ok.summary.red_offset_over_amount is None

    # Later, a partial red invoice (-40.00) offsets the blue invoice -> net cap drops to 60.00!
    red_inv = Invoice(
        id=11, entity_id=1, direction="input", invoice_no="RED-001", invoice_type="数电普通发票",
        issue_date=date(2026, 8, 10), period_ym="2026-08", counterparty_name="供应商A",
        currency_code="CNY", amount_excl_tax=Decimal("-36.00"), tax_amount=Decimal("-4.00"),
        total_amount=Decimal("-40.00"), base_amount_excl_tax=Decimal("-36.00"),
        base_tax_amount=Decimal("-4.00"), base_total_amount=Decimal("-40.00"),
        tax_status="pending", is_red=True, original_invoice_id=10, original_invoice_no="BLUE-001",
        source_key="inv:red:11", created_by=1,
    )
    db.add(red_inv)
    db.commit()

    from app.modules.treasury.invoice_anomalies import link_red_invoice
    red_inv.original_invoice_id = None
    red_inv.original_invoice_no = None
    db.commit()
    assert link_red_invoice(db, 11, None, actor, original_no="BLUE-001", reason="补关联")["original_invoice_id"] == 10
    assert link_red_invoice(db, 11, 10, actor)["original_invoice_id"] == 10
    # Fix #6: reconciliation detail flags red_offset_exceeded=True and over amount = 40.00!
    detail_red = build_reconciliation_detail(db, src, actor)
    assert detail_red.summary.invoice_status == "partial"
    assert detail_red.summary.invoice_amount == "60.00"
    assert detail_red.summary.red_offset_exceeded is True
    assert detail_red.summary.red_offset_over_amount == "40.00"


def test_sales_order_gross_profit_includes_batch_matched_packaging_cost(monkeypatch):
    from app.modules.coffee import receipt_service as rs

    seq = {"n": 0}

    def _fake_next_doc_no(_db, prefix, ref_date, _model, _field):
        seq["n"] += 10
        return f"{prefix}-{ref_date.strftime('%Y%m%d')}-{seq['n']:04d}"

    monkeypatch.setattr(rs, "_next_doc_no", _fake_next_doc_no)

    db, actor = _make_db()
    box = Item(
        id=301, entity_id=1, sku_code="HC-BOX-301", name="彩盒", item_type="consumable",
        uom_code="PCS", logical_warehouse_id=2, latest_purchase_unit_cost=Decimal("1.50"), is_active=True,
    )
    bag = Item(
        id=302, entity_id=1, sku_code="HC-BAG-302", name="内袋", item_type="consumable",
        uom_code="PCS", logical_warehouse_id=2, latest_purchase_unit_cost=Decimal("0.50"), is_active=True,
    )
    fin_bom = Item(
        id=303, entity_id=1, sku_code="FG-BOM-303", name="带包材咖啡", item_type="finished",
        uom_code="PCS", packaging_mode="bom", logical_warehouse_id=1, latest_purchase_unit_cost=Decimal("10.00"), is_active=True,
    )
    fin_none = Item(
        id=304, entity_id=1, sku_code="FG-NONE-304", name="无包材咖啡", item_type="finished",
        uom_code="PCS", packaging_mode="none", logical_warehouse_id=1, latest_purchase_unit_cost=Decimal("8.00"), is_active=True,
    )
    db.add_all([box, bag, fin_bom, fin_none])
    db.flush()
    db.add_all([
        PackagingBom(entity_id=1, finished_item_id=303, consumable_item_id=301, qty_per_unit=Decimal("1"), is_active=True),
        PackagingBom(entity_id=1, finished_item_id=303, consumable_item_id=302, qty_per_unit=Decimal("1"), is_active=True),
    ])
    db.commit()

    # Receive consumables: 100 boxes @ 1.50, 100 bags @ 0.50
    gr_con = create_direct_goods_receipt(
        db,
        DirectGoodsReceiptCreateRequest(
            entity_id=1,
            warehouse_id=2,
            receipt_date=date(2026, 8, 1),
            source=PurchaseSourceIn(platform_code="1688", platform_order_no="PO-PKG-1", supplier_name="包装厂", paid_amount="200.00"),
            lines=[
                DirectGoodsReceiptLineIn(item_id=301, qty_received="100", unit_cost="1.50"),
                DirectGoodsReceiptLineIn(item_id=302, qty_received="100", unit_cost="0.50"),
            ],
        ),
        actor,
    )
    confirm_direct_goods_receipt(db, gr_con.id, actor)

    # Receive 100 BOM finished units @ 10.00 (triggers 100*1.50 + 100*0.50 = 200.00 packaging -> 2.00/unit)
    # and 50 non-BOM finished units @ 8.00 (0.00 packaging)
    gr_fin = create_direct_goods_receipt(
        db,
        DirectGoodsReceiptCreateRequest(
            entity_id=1,
            warehouse_id=1,
            receipt_date=date(2026, 8, 2),
            source=PurchaseSourceIn(platform_code="1688", platform_order_no="PO-FIN-303", supplier_name="咖啡厂", paid_amount="1400.00"),
            lines=[
                DirectGoodsReceiptLineIn(item_id=303, qty_received="100", unit_cost="10.00"),
                DirectGoodsReceiptLineIn(item_id=304, qty_received="50", unit_cost="8.00"),
            ],
        ),
        actor,
    )
    confirm_direct_goods_receipt(db, gr_fin.id, actor)

    # Reverse to draft and re-confirm to verify pkg_rev:<id> reversed rows are NOT double-counted
    return_direct_goods_receipt_to_draft(db, gr_fin.id, "模拟重确认", actor)
    confirm_direct_goods_receipt(db, gr_fin.id, actor)

    # Sell 10 BOM units @ 20.00 (= 200.00) and 5 non-BOM units @ 12.00 (= 60.00) -> order total 260.00
    so = SalesOrderLedger(
        entity_id=1,
        order_no="SO-PKG-001",
        platform="PDD",
        shop_name="测试店",
        order_status="已完成",
        order_date=date(2026, 8, 5),
        ship_date=date(2026, 8, 5),
        currency_code="CNY",
        total_sales_amount=Decimal("260.00"),
        total_paid_amount=Decimal("260.00"),
        dispatch_status="pending",
        source_system="sales_ledger_31",
        source_key="so:pkg:1",
        raw_31_json={},
        created_by=1,
    )
    db.add(so)
    db.flush()
    db.add_all([
        SalesOrderLedgerLine(
            sales_order_id=so.id, line_no=1, sku_code="FG-BOM-303", goods_name="带包材咖啡",
            item_id=303, qty=Decimal("10"), actual_outbound_qty=Decimal("0"),
            unit_price=Decimal("20.00"), line_amount=Decimal("200.00"),
        ),
        SalesOrderLedgerLine(
            sales_order_id=so.id, line_no=2, sku_code="FG-NONE-304", goods_name="无包材咖啡",
            item_id=304, qty=Decimal("5"), actual_outbound_qty=Decimal("0"),
            unit_price=Decimal("12.00"), line_amount=Decimal("60.00"),
        ),
    ])
    db.commit()

    res = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[so.id], allow_negative=False),
        actor,
    )
    assert res.dispatched_count == 1
    # Finished COGS stays 10*10 + 5*8 = 140.00 (5401 accounting invariant preserved)
    assert res.total_cogs_cost == "140.00"

    serialized = serialize_sales_orders(db, [so])[0]
    assert serialized.fifo_cost_total == "140.00"
    # Packaging cost is ONLY for the 10 sold BOM units * 2.00 = 20.00 (NOT the full 200.00 receipt cost)
    assert serialized.packaging_cost_total == "20.00"
    # Gross profit = 260.00 - 140.00 - 20.00 = 100.00
    assert serialized.gross_profit == "100.00"
    assert serialized.gross_margin == "0.384615"

    line_bom = serialized.lines[0]
    assert line_bom.fifo_cost_total == "100.00"
    assert line_bom.packaging_cost_total == "20.00"
    assert line_bom.gross_profit == "80.00"
    assert line_bom.gross_margin == "0.400000"
    assert line_bom.outbound_details[0]["batches"][0]["packaging_unit_cost"] == "2.000000"
    assert line_bom.outbound_details[0]["batches"][0]["packaging_cost"] == "20.00"

    line_none = serialized.lines[1]
    assert line_none.fifo_cost_total == "40.00"
    assert line_none.packaging_cost_total == "0.00"
    assert line_none.gross_profit == "20.00"


def test_erp_cross_month_sale_retains_shipping_date():
    from types import SimpleNamespace
    from app.modules.coffee.service import sales_dispatch_date
    order = SimpleNamespace(source_system="sales_ledger_31", order_date=date(2026, 11, 30),
                            ship_date=date(2026, 12, 1), raw_31_json={}, pay_date=None)
    assert sales_dispatch_date(order) == date(2026, 12, 1)
    order.ship_date = None
    assert sales_dispatch_date(order) == date(2026, 11, 30)


def test_profit_uses_displayed_packaging_cents():
    from app.modules.coffee.service import _sales_profit
    assert _sales_profit(Decimal("10"), Decimal("4"), Decimal("0.235")) == Decimal("5.76")
    assert _sales_profit(Decimal("0"), Decimal("4"), Decimal("0.235")) == Decimal("-4.24")


def test_payment_diagnosis_and_decoupled_finance_evidence_hooks():
    from app.core.finance_hooks import emit_finance_evidence
    from app.modules.coffee.finance_recon_service import build_reconciliation_summaries_batch

    db, actor = _make_db()
    fin = Item(
        id=401, entity_id=1, sku_code="FG-DIAG", name="诊断咖啡", item_type="finished",
        uom_code="PCS", packaging_mode="none", logical_warehouse_id=1, is_active=True,
    )
    src1 = PurchaseSource(
        id=41, entity_id=1, platform_code="1688", platform_order_no="ORD-DIAG-001",
        order_date=date(2026, 8, 5), supplier_name="咖啡供应商A", currency_code="CNY", created_by=1,
    )
    src2 = PurchaseSource(
        id=42, entity_id=1, platform_code="1688", platform_order_no="ORD-DIAG-002",
        order_date=date(2026, 8, 6), supplier_name="咖啡供应商A", currency_code="CNY", created_by=1,
    )
    gr1 = GoodsReceipt(
        id=41, receipt_no="GR-DIAG-001", entity_id=1, purchase_source_id=41, warehouse_id=1,
        receipt_date=date(2026, 8, 5), period_ym="2026-08", status="posted", created_by=1,
    )
    gr2 = GoodsReceipt(
        id=42, receipt_no="GR-DIAG-002", entity_id=1, purchase_source_id=42, warehouse_id=1,
        receipt_date=date(2026, 8, 6), period_ym="2026-08", status="posted", created_by=1,
    )
    ln1 = GoodsReceiptLine(
        receipt_id=41, line_no=1, item_id=401, sku_snapshot="FG-DIAG", product_name_snapshot="诊断咖啡",
        inventory_type_snapshot="finished", uom_code="PCS", qty_received=Decimal("60"),
        unit_cost=Decimal("10.00"), line_cost_total=Decimal("600.00"),
    )
    ln2 = GoodsReceiptLine(
        receipt_id=42, line_no=1, item_id=401, sku_snapshot="FG-DIAG", product_name_snapshot="诊断咖啡",
        inventory_type_snapshot="finished", uom_code="PCS", qty_received=Decimal("40"),
        unit_cost=Decimal("10.00"), line_cost_total=Decimal("400.00"),
    )
    db.add_all([fin, src1, src2, gr1, gr2, ln1, ln2])
    db.commit()

    # 1. No outgoing bank statement in 2026-08 -> missing_bank_statement
    d1 = build_reconciliation_detail(db, src1, actor)
    assert d1.summary.payment_diagnosis == "missing_bank_statement"

    # 2. Add an unrelated bank tx in 2026-08 -> suspected_personal_advance
    bt_other = BankTransaction(
        entity_id=1, bank_account_id=1, tx_date=date(2026, 8, 2), period_ym="2026-08",
        direction="out", amount=Decimal("99.00"), currency_code="CNY",
        counterparty_raw="其他供应商", raw_summary="其他支出", claim_status="unclaimed",
        source_key="bt:diag:other", created_by=1,
    )
    db.add(bt_other)
    db.commit()
    d2 = build_reconciliation_detail(db, src1, actor)
    assert d2.summary.payment_diagnosis == "suspected_personal_advance"

    # 3. Add an unlinked bank tx of 1000.00 (= 600 + 400) -> possible_combined_payment for both sources
    bt_comb = BankTransaction(
        entity_id=1, bank_account_id=1, tx_date=date(2026, 8, 7), period_ym="2026-08",
        direction="out", amount=Decimal("1000.00"), currency_code="CNY",
        counterparty_raw="咖啡供应商A", raw_summary="货款合并转账", claim_status="unclaimed",
        source_key="bt:diag:comb", created_by=1,
    )
    db.add(bt_comb)
    db.commit()
    batch_sums = build_reconciliation_summaries_batch(
        db, [src1, src2], {41: [], 42: []}, {41: Decimal("600.00"), 42: Decimal("400.00")}
    )
    assert batch_sums[41].payment_diagnosis == "possible_combined_payment"
    assert batch_sums[42].payment_diagnosis == "possible_combined_payment"
    assert "1000.00" in (batch_sums[41].payment_diagnosis_note or "")

    # 4. New bank tx matching amount+date WITHOUT order_no triggers secondary candidate via decoupled hook
    bt_amt = BankTransaction(
        entity_id=1, bank_account_id=1, tx_date=date(2026, 8, 6), period_ym="2026-08",
        direction="out", amount=Decimal("600.00"), currency_code="CNY",
        counterparty_raw="咖啡供应商A", raw_summary="微信转账货款", claim_status="unclaimed",
        source_key="bt:diag:600", created_by=1,
    )
    db.add(bt_amt)
    db.flush()
    emit_finance_evidence(
        db,
        entity_id=1,
        kind="bank_tx",
        records=[{"text": bt_amt.raw_summary, "amount": bt_amt.amount, "date": bt_amt.tx_date}],
        actor_id=1,
    )
    db.commit()
    d3 = build_reconciliation_detail(db, src1, actor)
    assert d3.summary.payment_diagnosis == "pending_confirm"
    assert d3.summary.pending_confirm_count == 1

    # 5. Invoice allocated to coffee triggers invoice_allocation hook and links active invoice
    inv = Invoice(
        id=410, entity_id=1, direction="input", invoice_no="INV-DIAG-410", invoice_type="数电普通发票",
        issue_date=date(2026, 8, 8), period_ym="2026-08", counterparty_name="咖啡供应商A",
        currency_code="CNY", amount_excl_tax=Decimal("530.97"), tax_amount=Decimal("69.03"),
        total_amount=Decimal("600.00"), base_amount_excl_tax=Decimal("530.97"),
        base_tax_amount=Decimal("69.03"), base_total_amount=Decimal("600.00"),
        tax_status="pending", is_red=False, remark="采购单 ORD-DIAG-001", source_key="inv:diag:410", created_by=1,
    )
    db.add(inv)
    db.flush()
    db.execute(
        biz_invoice_allocations.insert().values(
            invoice_id=410, business_line_id=1, net=Decimal("530.97"), tax=Decimal("69.03"),
            active=True, reason="分配咖啡业务", created_by=1,
        )
    )
    emit_finance_evidence(
        db,
        entity_id=1,
        kind="invoice_allocation",
        records=[{"text": inv.remark, "amount": inv.total_amount, "date": inv.issue_date, "invoice_id": inv.id}],
        actor_id=1,
    )
    db.commit()
    d4 = build_reconciliation_detail(db, src1, actor)
    assert d4.summary.invoice_status == "linked"
    assert d4.summary.invoice_amount == "600.00"
