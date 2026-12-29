"""Comprehensive tests for unrestricted purchase-invoice claims, atomic batch repricing,
multi-line/manual allocation, duplicate SKU lines, 6-decimal precision boundaries,
archive-period (<2026-10) supply-chain repricing with GL red line, no-JE dispatches,
and role permissions.
"""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event, insert, select
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.business_bridge.models import alloc as biz_alloc, classify as biz_classify, revisions as biz_revisions, scope as biz_scope
from app.modules.business_bridge.router import (
    CoffeePurchaseClaim,
    CoffeePurchaseClaimBatchItem,
    CoffeePurchaseClaimBatchRequest,
    CoffeePurchaseRepriceBatchItem,
    CoffeePurchaseRepriceLineOverride,
    claim_coffee_purchase,
    claim_coffee_purchase_batch,
)
from app.modules.coffee.cost_correction import allocate_line_costs, correct_purchase_cost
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
from app.modules.coffee.receipt_service import confirm_direct_goods_receipt, create_direct_goods_receipt
from app.modules.coffee.schemas import (
    DirectGoodsReceiptCreateRequest,
    DirectGoodsReceiptLineIn,
    PurchaseCostCorrectionRequest,
    PurchaseCostLineOverride,
    PurchaseSourceIn,
    SalesDispatchBatchRequest,
)
from app.modules.coffee.service import dispatch_sales_orders
from app.modules.foundation.deps import CurrentUser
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
    PersonalAdvanceItem,
    TaxReconciliationPeriod,
)


def _make_db(*, enable_archive_cutover: bool = False):
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _register_pg_compat(dbapi_conn, _conn_record):
        dbapi_conn.create_function("hashtextextended", 2, lambda s, seed: hash((s, seed)) & 0x7FFFFFFF)
        dbapi_conn.create_function("pg_advisory_xact_lock", 1, lambda _k: None)
        dbapi_conn.create_function("REGEXP", 2, lambda pattern, value: 1 if (value is not None and re.search(pattern, str(value))) else 0)

    @event.listens_for(engine, "before_cursor_execute", retval=True)
    def _sqlite_identity(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().startswith("CREATE TABLE"):
            statement = (
                statement.replace("\tid BIGINT NOT NULL", "\tid INTEGER NOT NULL")
                .replace("DEFAULT 'true'", "DEFAULT 1")
                .replace("DEFAULT 'false'", "DEFAULT 0")
            )
        elif " ~ " in statement:
            statement = statement.replace(" ~ ", " REGEXP ")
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
        biz_alloc,
        biz_classify,
        biz_revisions,
        biz_scope,
        InvoiceTaxEvent.__table__,
        OperatingExpense.__table__,
        ExpenseAllocation.__table__,
        PersonalAdvance.__table__,
        PersonalAdvanceItem.__table__,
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
    db.add(Entity(id=1, code="E1", name="浙江柴本", base_currency="CNY", is_active=True))
    db.add(BusinessLine(id=1, code="coffee", name="B2C咖啡", is_active=True))
    db.add_all([
        User(id=1, username="owner", password_hash="x", display_name="Owner"),
        User(id=2, username="fin_clerk", password_hash="x", display_name="FinClerk"),
        User(id=3, username="ops_scoped", password_hash="x", display_name="OpsScoped"),
        User(id=4, username="ops_unscoped", password_hash="x", display_name="OpsUnscoped"),
        User(id=5, username="viewer", password_hash="x", display_name="Viewer"),
    ])
    db.execute(insert(biz_scope).values(user_id=3, entity_id=1, business_line_id=1, can_classify=True))
    db.add_all([
        Account(id=10, code="5401", name="主营业务成本", category="expense", normal_side="debit", is_active=True),
        Account(id=11, code="1405", name="库存商品", category="asset", normal_side="debit", is_active=True),
        Account(id=12, code="1403", name="原材料", category="asset", normal_side="debit", is_active=True),
    ])
    db.add_all([
        AccountingPeriod(entity_id=1, period_ym="2026-08", status="open", is_opening=False),
        AccountingPeriod(entity_id=1, period_ym="2026-09", status="open", is_opening=False),
        AccountingPeriod(entity_id=1, period_ym="2026-10", status="open", is_opening=enable_archive_cutover),
        AccountingPeriod(entity_id=1, period_ym="2026-11", status="closed", is_opening=False),
        AccountingPeriod(entity_id=1, period_ym="2026-12", status="open", is_opening=False),
    ])
    db.add(Warehouse(id=1, entity_id=1, code="WH-1", name="常州仓", warehouse_type="b2c", is_sellable=True, is_active=True))
    db.add_all([
        Item(id=101, entity_id=1, sku_code="SKU-A", name="咖啡A", item_type="finished", uom_code="PCS", packaging_mode="none", logical_warehouse_id=1, is_active=True),
        Item(id=102, entity_id=1, sku_code="SKU-B", name="咖啡B", item_type="finished", uom_code="PCS", packaging_mode="none", logical_warehouse_id=1, is_active=True),
        Item(id=103, entity_id=1, sku_code="SKU-C", name="赠品C", item_type="finished", uom_code="PCS", packaging_mode="none", logical_warehouse_id=1, is_active=True),
    ])
    db.commit()
    return db


def _actor(uid: int, username: str, roles: set[str]) -> CurrentUser:
    return CurrentUser(id=uid, username=username, display_name=username, email=f"{username}@test.local", roles=frozenset(roles), ip_address="127.0.0.1")


def _add_invoice(db, *, inv_id: int, no: str, net: str, tax: str, invoice_type: str = "数电专用发票", issue_date: date = date(2026, 12, 10), allocate_coffee: bool = True):
    net_d, tax_d = Decimal(net), Decimal(tax)
    tot_d = net_d + tax_d
    inv = Invoice(
        id=inv_id, entity_id=1, direction="input", invoice_no=no, invoice_type=invoice_type,
        is_red=False, issue_date=issue_date, period_ym=issue_date.strftime("%Y-%m"),
        counterparty_name="测试供应商", currency_code="CNY", exchange_rate=Decimal("1"),
        amount_excl_tax=net_d, tax_amount=tax_d, total_amount=tot_d,
        base_amount_excl_tax=net_d, base_tax_amount=tax_d, base_total_amount=tot_d,
        tax_status="pending", source_key=f"inv:{inv_id}", created_by=1,
    )
    db.add(inv)
    db.flush()
    alloc_id = None
    if allocate_coffee:
        alloc_id = db.execute(
            insert(biz_alloc).values(invoice_id=inv.id, business_line_id=1, net=net_d, tax=tax_d, active=True, reason="分配咖啡", created_by=1).returning(biz_alloc.c.id)
        ).scalar_one()
    db.commit()
    return inv, alloc_id


def _create_posted_receipt(db, actor, *, order_no: str, receipt_date: date, lines: list[tuple[int, str, str]], paid_amount: str | None = None):
    gr = create_direct_goods_receipt(
        db,
        DirectGoodsReceiptCreateRequest(
            entity_id=1,
            warehouse_id=1,
            receipt_date=receipt_date,
            source=PurchaseSourceIn(platform_code="1688", platform_order_no=order_no, supplier_name="测试供应商", paid_amount=paid_amount),
            lines=[DirectGoodsReceiptLineIn(item_id=iid, inventory_type="finished", qty_received=qty, unit_cost=unit) for iid, qty, unit in lines],
        ),
        actor,
        auto_match=False,
    )
    return confirm_direct_goods_receipt(db, gr.id, actor)


def _add_sales_and_dispatch(db, actor, *, order_no: str, item_id: int, sku: str, qty: str, dispatch_date: date, inventory_only: bool = False):
    so = SalesOrderLedger(
        entity_id=1, order_no=order_no, platform="taobao", shop_name="shop", order_status="已完成",
        order_date=dispatch_date, ship_date=dispatch_date, currency_code="CNY",
        total_sales_amount=Decimal("200.00"), total_paid_amount=Decimal("200.00"),
        dispatch_status="pending", source_key=f"so:{order_no}", created_by=actor.id,
    )
    db.add(so)
    db.flush()
    db.add(SalesOrderLedgerLine(
        sales_order_id=so.id, line_no=1, sku_code=sku, goods_name=sku, item_id=item_id,
        qty=Decimal(qty), actual_outbound_qty=Decimal(qty), unit_price=Decimal("20.00"), line_amount=Decimal("200.00"),
    ))
    db.commit()
    dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, sales_order_ids=[so.id], allow_negative=False),
        actor,
        inventory_only=inventory_only,
    )
    return so.id


def test_over_purchase_claim_150_to_155_special_vat_inclusive_and_topup_add():
    """Purchase 150 vs Special VAT Invoice 155: no PURCHASE_INVOICE_LIMIT, tax-inclusive target 155,
    and reopening matched 150 order with +5 top-up adds to 155 without shrinking.
    """
    db = _make_db()
    owner = _actor(1, "owner", {"owner"})
    gr = _create_posted_receipt(db, owner, order_no="ORD-150", receipt_date=date(2026, 12, 1), lines=[(101, "10", "15.00")], paid_amount="150.00")
    sid = gr.purchase_source_id
    so_id = _add_sales_and_dispatch(db, owner, order_no="SO-1", item_id=101, sku="SKU-A", qty="4", dispatch_date=date(2026, 12, 5))
    # Special VAT invoice: net 137.17 + tax 17.83 = gross 155.00
    inv, alloc_id = _add_invoice(db, inv_id=501, no="SPEC-155", net="137.17", tax="17.83", invoice_type="数电专用发票")

    # 1. Initial claim capped at 150 (simulate user previously linked 150)
    r1 = claim_coffee_purchase(
        CoffeePurchaseClaim(entity_id=1, business_line_id=1, allocation_id=alloc_id, purchase_source_id=sid, amount="150.00", reason="首次关联"),
        db=db, u=owner,
    )
    assert Decimal(r1["amount"]) == Decimal("150.00")

    # 2. Exceeding invoice available (5.01 > 5.00 remaining) must fail with INVOICE_AMOUNT_EXCEEDED
    with pytest.raises(AppError) as exc_over:
        claim_coffee_purchase_batch(
            CoffeePurchaseClaimBatchRequest(
                entity_id=1, business_line_id=1,
                claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc_id, purchase_source_id=sid, amount="5.01", reason="超发票额", amount_mode="add")],
            ),
            db=db, u=owner,
        )
    assert exc_over.value.code == "INVOICE_AMOUNT_EXCEEDED"

    # 3. Reopen already-matched order and add 5.00 + reprice 150 -> 155 atomically
    res = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc_id, purchase_source_id=sid, amount="5.00", reason="补差额", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=sid, expected_purchase_amount="150.00", expected_invoice_amount="155.00")],
        ),
        db=db, u=owner,
    )
    assert res["ok"] is True
    assert Decimal(res["claims"][0]["amount"]) == Decimal("155.00")
    assert res["repriced"][0]["old_purchase_amount"] == "150.00"
    assert res["repriced"][0]["new_purchase_amount"] == "155.00"
    assert len(res["repriced"][0]["adjustment_journal_ids"]) == 1

    # Verify tax-inclusive 155.00 applied to receipt line, lot, dispatch, and balanced 5401/1405 JE
    line = db.scalar(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id))
    assert line.line_cost_total == Decimal("155.00")
    assert line.unit_cost == Decimal("15.500000")
    lot = db.scalar(select(InventoryLot).where(InventoryLot.source_id == str(gr.id)))
    assert lot.unit_cost == Decimal("15.500000")
    dispatch = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == so_id))
    assert dispatch.total_cogs_cost == Decimal("62.00")
    # Original payment preserved
    assert db.get(PurchaseSource, sid).paid_amount == Decimal("150.00")
    # Original sales_dispatch JE preserved (60.00) + new sales_cost_correction JE (2.00 Dr 5401 / Cr 1405)
    jes = db.scalars(select(JournalEntry).where(JournalEntry.source_id == str(so_id)).order_by(JournalEntry.id)).all()
    assert [j.source_type for j in jes] == ["sales_dispatch", "sales_cost_correction"]
    assert jes[0].total_base_debit == Decimal("60.00")
    assert jes[1].total_base_debit == Decimal("2.00")


def test_atomic_batch_rolls_back_assignment_and_link_when_reprice_fails():
    """If reprice fails inside batch (e.g. closed period), invoice assignment and claim MUST roll back atomically."""
    db = _make_db()
    owner = _actor(1, "owner", {"owner"})
    gr = _create_posted_receipt(db, owner, order_no="ORD-ROLLBACK", receipt_date=date(2026, 10, 10), lines=[(101, "10", "15.00")])
    sid = gr.purchase_source_id
    # Dispatch in open Oct first, then close Oct so reprice fails with PERIOD_CLOSED
    _add_sales_and_dispatch(db, owner, order_no="SO-CLOSE", item_id=101, sku="SKU-A", qty="5", dispatch_date=date(2026, 10, 15))
    p = db.scalar(select(AccountingPeriod).where(AccountingPeriod.period_ym == "2026-10"))
    p.status = "closed"
    db.commit()

    # Unassigned invoice to test auto-assignment rollback too
    inv, _ = _add_invoice(db, inv_id=502, no="UNASSIGN-155", net="155.00", tax="0.00", invoice_type="数电普通发票", allocate_coffee=False)

    with pytest.raises(AppError) as exc:
        claim_coffee_purchase_batch(
            CoffeePurchaseClaimBatchRequest(
                entity_id=1, business_line_id=1,
                claims=[CoffeePurchaseClaimBatchItem(
                    assign_invoice_id=inv.id, assignment_version=0, allocation_id=0,
                    purchase_source_id=sid, amount="155.00", reason="原子回滚测试", amount_mode="add",
                )],
                reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=sid, expected_purchase_amount="150.00", expected_invoice_amount="155.00")],
            ),
            db=db, u=owner,
        )
    assert exc.value.code == "PERIOD_CLOSED"
    # Verify complete rollback: no active allocation, no link, receipt cost unchanged
    assert db.execute(select(biz_alloc).where(biz_alloc.c.invoice_id == inv.id, biz_alloc.c.active.is_(True))).all() == []
    assert db.scalars(select(CoffeePurchaseFinanceLink).where(CoffeePurchaseFinanceLink.purchase_source_id == sid)).all() == []
    assert db.scalar(select(GoodsReceiptLine.line_cost_total).where(GoodsReceiptLine.receipt_id == gr.id)) == Decimal("150.00")


def test_multiline_manual_overrides_and_duplicate_sku_same_price_lines():
    """Supports duplicate (item_id, qty, unit_cost) lines in one receipt AND manual per-line override allocation."""
    db = _make_db()
    owner = _actor(1, "owner", {"owner"})
    # Two identical lines (101, 10, 7.50) + one zero-cost line (103, 1, 0.00) -> total 150.00
    gr = _create_posted_receipt(
        db, owner, order_no="ORD-DUP", receipt_date=date(2026, 12, 2),
        lines=[(101, "10", "7.50"), (101, "10", "7.50"), (103, "1", "0.00")],
    )
    sid = gr.purchase_source_id
    lines = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).order_by(GoodsReceiptLine.line_no)).all()
    inv, alloc_id = _add_invoice(db, inv_id=503, no="DUP-155", net="155.00", tax="0.00", invoice_type="数电普通发票")

    # Wrong sum in manual overrides must be rejected
    with pytest.raises(AppError, match="精确等于"):
        allocate_line_costs(lines, Decimal("155.00"), line_overrides=[
            PurchaseCostLineOverride(line_id=lines[0].id, amount=Decimal("75.00")),
            PurchaseCostLineOverride(line_id=lines[1].id, amount=Decimal("79.00")),
            PurchaseCostLineOverride(line_id=lines[2].id, amount=Decimal("0.00")),
        ])

    # Manual override: put all +5.00 onto line 2 (75.00, 80.00, 0.00)
    res = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc_id, purchase_source_id=sid, amount="155.00", reason="手工微调", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(
                purchase_source_id=sid,
                expected_purchase_amount="150.00",
                expected_invoice_amount="155.00",
                line_overrides=[
                    CoffeePurchaseRepriceLineOverride(line_id=lines[0].id, amount="75.00"),
                    CoffeePurchaseRepriceLineOverride(line_id=lines[1].id, amount="80.00"),
                    CoffeePurchaseRepriceLineOverride(line_id=lines[2].id, amount="0.00"),
                ],
            )],
        ),
        db=db, u=owner,
    )
    assert res["ok"] is True
    db.expire_all()
    updated = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).order_by(GoodsReceiptLine.line_no)).all()
    assert [ln.line_cost_total for ln in updated] == [Decimal("75.00"), Decimal("80.00"), Decimal("0.00")]
    lots = db.scalars(select(InventoryLot).where(InventoryLot.source_id == str(gr.id)).order_by(InventoryLot.id)).all()
    assert [lt.unit_cost for lt in lots] == [Decimal("7.500000"), Decimal("8.000000"), Decimal("0.000000")]
    log = db.scalar(select(AuditLog).where(AuditLog.action == "coffee.purchase_cost.correct_from_invoice").order_by(AuditLog.id.desc()))
    assert log.after_snapshot["allocation_mode"] == "manual"


def test_six_decimal_unit_price_precision_boundary_and_second_reprice():
    """High-qty lot (30000 pcs -> 155.00, unit=0.005167 where 0.005167*30000=155.01) must conserve exact cents across FIFO consumptions."""
    db = _make_db()
    owner = _actor(1, "owner", {"owner"})
    gr = _create_posted_receipt(db, owner, order_no="ORD-PREC", receipt_date=date(2026, 12, 1), lines=[(101, "30000", "0.005000")])
    sid = gr.purchase_source_id
    so1 = _add_sales_and_dispatch(db, owner, order_no="SO-P1", item_id=101, sku="SKU-A", qty="10000", dispatch_date=date(2026, 12, 2))
    so2 = _add_sales_and_dispatch(db, owner, order_no="SO-P2", item_id=101, sku="SKU-A", qty="20000", dispatch_date=date(2026, 12, 3))

    inv1, alloc1 = _add_invoice(db, inv_id=504, no="PREC-155", net="155.00", tax="0.00", invoice_type="数电普通发票")
    res1 = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc1, purchase_source_id=sid, amount="155.00", reason="精度边界", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=sid, expected_purchase_amount="150.00", expected_invoice_amount="155.00")],
        ),
        db=db, u=owner,
    )
    assert res1["ok"] is True
    d1 = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == so1))
    d2 = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == so2))
    assert d1.total_cogs_cost + d2.total_cogs_cost == Decimal("155.00")
    assert d1.total_cogs_cost == Decimal("51.67")
    assert d2.total_cogs_cost == Decimal("103.33")

    # Second reprice on the same precision-boundary lot (155.00 -> 158.00) must also succeed!
    inv2, alloc2 = _add_invoice(db, inv_id=505, no="PREC-3", net="3.00", tax="0.00", invoice_type="数电普通发票")
    res2 = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc2, purchase_source_id=sid, amount="3.00", reason="二次调价", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=sid, expected_purchase_amount="155.00", expected_invoice_amount="158.00")],
        ),
        db=db, u=owner,
    )
    assert res2["ok"] is True
    db.expire_all()
    d1 = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == so1))
    d2 = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == so2))
    assert d1.total_cogs_cost + d2.total_cogs_cost == Decimal("158.00")


def test_archive_period_supply_chain_reprice_preserves_gl_red_line_and_posts_open_period():
    """<2026-10 archived receipt consumed by:
    1) 2026-08 pure supply-chain dispatch (journal_entry_id IS NULL)
    2) 2026-09 posted archive dispatch (journal_entry_id NOT NULL)
    3) 2026-10 open-period posted dispatch (journal_entry_id NOT NULL)
    Must update all 3 supply-chain COGS, NEVER write/modify/delete <2026-10 GL,
    record archive_gl_skipped_delta in audit_logs, and post balanced 5401/1405 JE in 2026-10.
    """
    db = _make_db(enable_archive_cutover=False)
    owner = _actor(1, "owner", {"owner"})
    gr = _create_posted_receipt(db, owner, order_no="ORD-ARCH", receipt_date=date(2026, 8, 1), lines=[(101, "10", "15.00")])
    sid = gr.purchase_source_id
    # Dispatch 1: 2026-08 inventory-only (journal_entry_id IS NULL, qty=2, orig=30.00)
    so_no_je = _add_sales_and_dispatch(db, owner, order_no="SO-ARCH-NOJE", item_id=101, sku="SKU-A", qty="2", dispatch_date=date(2026, 8, 15), inventory_only=True)
    # Dispatch 2: 2026-09 posted in archive period (qty=3, orig=45.00)
    so_arch_je = _add_sales_and_dispatch(db, owner, order_no="SO-ARCH-JE", item_id=101, sku="SKU-A", qty="3", dispatch_date=date(2026, 9, 10), inventory_only=False)
    # Dispatch 3: 2026-10 posted in open period (qty=5, orig=75.00)
    so_open_je = _add_sales_and_dispatch(db, owner, order_no="SO-OPEN-JE", item_id=101, sku="SKU-A", qty="5", dispatch_date=date(2026, 10, 12), inventory_only=False)

    # Now turn on archive cutover (2026-10 is_opening=True -> <2026-10 strictly read-only in GL)
    p_oct = db.scalar(select(AccountingPeriod).where(AccountingPeriod.period_ym == "2026-10"))
    p_oct.is_opening = True
    db.commit()

    archive_jes_before = db.scalars(select(JournalEntry).where(JournalEntry.period_ym < "2026-10").order_by(JournalEntry.id)).all()
    assert len(archive_jes_before) == 1
    orig_arch_je_debit = archive_jes_before[0].total_base_debit

    inv, alloc_id = _add_invoice(db, inv_id=506, no="ARCH-160", net="160.00", tax="0.00", invoice_type="数电普通发票", issue_date=date(2026, 9, 20))
    res = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc_id, purchase_source_id=sid, amount="160.00", reason="归档期重算", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=sid, expected_purchase_amount="150.00", expected_invoice_amount="160.00")],
        ),
        db=db, u=owner,
    )
    assert res["ok"] is True
    # Archive skipped delta = +2.00 (2026-08 no-JE) + +3.00 (2026-09 arch-JE) = +5.00
    assert res["repriced"][0]["archive_gl_skipped_delta"] == "5.00"
    assert len(res["repriced"][0]["adjustment_journal_ids"]) == 1

    # All 3 dispatches updated in supply chain (unit 15 -> 16)
    assert db.scalar(select(SalesDispatch.total_cogs_cost).where(SalesDispatch.sales_order_id == so_no_je)) == Decimal("32.00")
    assert db.scalar(select(SalesDispatch.total_cogs_cost).where(SalesDispatch.sales_order_id == so_arch_je)) == Decimal("48.00")
    assert db.scalar(select(SalesDispatch.total_cogs_cost).where(SalesDispatch.sales_order_id == so_open_je)) == Decimal("80.00")

    # Archive GL red line: zero new/changed/deleted journals in <2026-10
    archive_jes_after = db.scalars(select(JournalEntry).where(JournalEntry.period_ym < "2026-10").order_by(JournalEntry.id)).all()
    assert len(archive_jes_after) == 1
    assert archive_jes_after[0].id == archive_jes_before[0].id
    assert archive_jes_after[0].total_base_debit == orig_arch_je_debit

    # Open period 2026-10 received balanced 5401/1405 adjustment JE of +5.00; original open JE untouched (75.00)
    open_jes = db.scalars(select(JournalEntry).where(JournalEntry.source_id == str(so_open_je)).order_by(JournalEntry.id)).all()
    assert [j.source_type for j in open_jes] == ["sales_dispatch", "sales_cost_correction"]
    assert open_jes[0].total_base_debit == Decimal("75.00")
    assert open_jes[1].total_base_debit == Decimal("5.00")

    # Audit log snapshot records archive_gl_skipped_delta & orders
    log = db.scalar(select(AuditLog).where(AuditLog.action == "coffee.purchase_cost.correct_from_invoice").order_by(AuditLog.id.desc()))
    assert log.after_snapshot["archive_gl_skipped_delta"] == "5.00"
    assert len(log.after_snapshot["archive_gl_skipped_orders"]) == 2

    # Second reprice on the SAME archived receipt (160 -> 170) must ALSO succeed (frozen archive GL does not block)
    inv2, alloc2 = _add_invoice(db, inv_id=507, no="ARCH-10", net="10.00", tax="0.00", invoice_type="数电普通发票", issue_date=date(2026, 9, 21))
    res2 = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc2, purchase_source_id=sid, amount="10.00", reason="归档期二次重算", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=sid, expected_purchase_amount="160.00", expected_invoice_amount="170.00")],
        ),
        db=db, u=owner,
    )
    assert res2["ok"] is True
    assert res2["repriced"][0]["archive_gl_skipped_delta"] == "5.00"
    assert db.scalar(select(SalesDispatch.total_cogs_cost).where(SalesDispatch.sales_order_id == so_open_je)) == Decimal("85.00")


def test_role_permissions_for_claim_and_cost_correction():
    """finance_clerk and scoped ops_clerk can claim and reprice; unscoped ops_clerk and viewer are rejected (403)."""
    db = _make_db()
    owner = _actor(1, "owner", {"owner"})
    fin_clerk = _actor(2, "fin_clerk", {"finance_clerk"})
    ops_scoped = _actor(3, "ops_scoped", {"ops_clerk"})
    ops_unscoped = _actor(4, "ops_unscoped", {"ops_clerk"})
    viewer = _actor(5, "viewer", {"viewer"})

    gr1 = _create_posted_receipt(db, owner, order_no="ORD-ROLE-1", receipt_date=date(2026, 12, 1), lines=[(101, "10", "15.00")])
    gr2 = _create_posted_receipt(db, owner, order_no="ORD-ROLE-2", receipt_date=date(2026, 12, 1), lines=[(101, "10", "15.00")])
    _, alloc1 = _add_invoice(db, inv_id=510, no="ROLE-1", net="155.00", tax="0.00", invoice_type="数电普通发票")
    _, alloc2 = _add_invoice(db, inv_id=511, no="ROLE-2", net="155.00", tax="0.00", invoice_type="数电普通发票")

    # Viewer and unscoped ops_clerk blocked on batch endpoint and standalone correct_purchase_cost
    for bad_actor in (viewer, ops_unscoped):
        with pytest.raises(AppError) as exc1:
            claim_coffee_purchase_batch(
                CoffeePurchaseClaimBatchRequest(
                    entity_id=1, business_line_id=1,
                    claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc1, purchase_source_id=gr1.purchase_source_id, amount="155.00", reason="越权", amount_mode="add")],
                ),
                db=db, u=bad_actor,
            )
        assert exc1.value.status_code == 403
        with pytest.raises(AppError) as exc2:
            correct_purchase_cost(
                db, gr1.purchase_source_id,
                PurchaseCostCorrectionRequest(expected_purchase_amount="150.00", expected_invoice_amount="155.00"),
                bad_actor,
            )
        assert exc2.value.status_code == 403

    # finance_clerk succeeds on batch claim + reprice
    res_fin = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc1, purchase_source_id=gr1.purchase_source_id, amount="155.00", reason="财务操作", amount_mode="add")],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=gr1.purchase_source_id, expected_purchase_amount="150.00", expected_invoice_amount="155.00")],
        ),
        db=db, u=fin_clerk,
    )
    assert res_fin["ok"] is True and res_fin["repriced"][0]["new_purchase_amount"] == "155.00"

    # scoped ops_clerk succeeds on batch claim and standalone correct_purchase_cost
    claim_coffee_purchase(
        CoffeePurchaseClaim(entity_id=1, business_line_id=1, allocation_id=alloc2, purchase_source_id=gr2.purchase_source_id, amount="155.00", reason="运营关联"),
        db=db, u=ops_scoped,
    )
    detail = correct_purchase_cost(
        db, gr2.purchase_source_id,
        PurchaseCostCorrectionRequest(expected_purchase_amount="150.00", expected_invoice_amount="155.00"),
        ops_scoped,
    )
    assert detail.summary.purchase_cost_amount == "155.00"


def test_under_purchase_invoice_155_to_150_and_multi_invoice_batch():
    """1) Purchase 155 vs invoice 150: without reprice stays 155; with explicit reprice drops to 150
    and posts balanced 1405 debit / 5401 credit adjustment JE for dispatched sales.
    2) Two invoices (100 + 55 = 155) linked to one purchase 150 in a single atomic batch.
    """
    db = _make_db()
    owner = _actor(1, "owner", {"owner"})

    # Scenario A: 155 -> 150
    gr_under = _create_posted_receipt(db, owner, order_no="ORD-155", receipt_date=date(2026, 12, 1), lines=[(101, "10", "15.50")], paid_amount="155.00")
    so_under = _add_sales_and_dispatch(db, owner, order_no="SO-UNDER", item_id=101, sku="SKU-A", qty="6", dispatch_date=date(2026, 12, 5))
    _, alloc_150 = _add_invoice(db, inv_id=520, no="UNDER-150", net="150.00", tax="0.00", invoice_type="数电普通发票")

    # Claim without reprice (default unchecked for invoice < purchase) -> cost stays 155.00
    res_no_reprice = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[CoffeePurchaseClaimBatchItem(allocation_id=alloc_150, purchase_source_id=gr_under.purchase_source_id, amount="150.00", reason="部分到票先不降价", amount_mode="add")],
            reprices=[],
        ),
        db=db, u=owner,
    )
    assert res_no_reprice["ok"] is True and res_no_reprice["repriced"] == []
    assert db.scalar(select(GoodsReceiptLine.line_cost_total).where(GoodsReceiptLine.receipt_id == gr_under.id)) == Decimal("155.00")

    # Now explicitly reprice 155 -> 150
    detail = correct_purchase_cost(
        db, gr_under.purchase_source_id,
        PurchaseCostCorrectionRequest(expected_purchase_amount="155.00", expected_invoice_amount="150.00"),
        owner,
    )
    assert detail.summary.purchase_cost_amount == "150.00"
    assert db.scalar(select(SalesDispatch.total_cogs_cost).where(SalesDispatch.sales_order_id == so_under)) == Decimal("90.00")
    corr_je = db.scalar(select(JournalEntry).where(JournalEntry.source_type == "sales_cost_correction", JournalEntry.source_id == str(so_under)))
    assert corr_je is not None and corr_je.total_base_debit == Decimal("3.00")
    j_lines = db.execute(select(Account.code, JournalLine.base_debit, JournalLine.base_credit).join(Account, Account.id == JournalLine.account_id).where(JournalLine.entry_id == corr_je.id)).all()
    net_by_code = {code: Decimal(dr) - Decimal(cr) for code, dr, cr in j_lines}
    assert net_by_code == {"1405": Decimal("3.00"), "5401": Decimal("-3.00")}

    # Scenario B: Two invoices (100 + 55 = 155) -> one purchase 150 in one atomic batch
    gr_multi = _create_posted_receipt(db, owner, order_no="ORD-MULTI", receipt_date=date(2026, 12, 2), lines=[(102, "10", "15.00")], paid_amount="150.00")
    _, alloc_a = _add_invoice(db, inv_id=521, no="MULTI-100", net="100.00", tax="0.00", invoice_type="数电普通发票")
    _, alloc_b = _add_invoice(db, inv_id=522, no="MULTI-55", net="55.00", tax="0.00", invoice_type="数电普通发票")
    res_multi = claim_coffee_purchase_batch(
        CoffeePurchaseClaimBatchRequest(
            entity_id=1, business_line_id=1,
            claims=[
                CoffeePurchaseClaimBatchItem(allocation_id=alloc_a, purchase_source_id=gr_multi.purchase_source_id, amount="100.00", reason="多票合并1", amount_mode="add"),
                CoffeePurchaseClaimBatchItem(allocation_id=alloc_b, purchase_source_id=gr_multi.purchase_source_id, amount="55.00", reason="多票合并2", amount_mode="add"),
            ],
            reprices=[CoffeePurchaseRepriceBatchItem(purchase_source_id=gr_multi.purchase_source_id, expected_purchase_amount="150.00", expected_invoice_amount="155.00")],
        ),
        db=db, u=owner,
    )
    assert res_multi["ok"] is True
    assert len(res_multi["claims"]) == 2
    assert res_multi["repriced"][0]["new_purchase_amount"] == "155.00"
    assert db.scalar(select(GoodsReceiptLine.line_cost_total).where(GoodsReceiptLine.receipt_id == gr_multi.id)) == Decimal("155.00")

