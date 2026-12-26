"""Isolated SQLite tests verifying O(1) batched query optimizations match single-row results."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import BigInteger, create_engine, event, insert
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.modules.business_bridge.models import alloc
from app.modules.coffee.finance_recon_service import (
    build_reconciliation_detail,
    build_reconciliation_summaries_batch,
    create_manual_finance_link,
)
from app.modules.coffee.invoice_pool import coffee_invoice_cap, coffee_invoice_caps_batch
from app.modules.coffee.models import (
    CoffeePurchaseFinanceLink,
    GoodsReceipt,
    GoodsReceiptLine,
    Item,
    PurchaseSource,
    Warehouse,
)
from app.modules.coffee.schemas import FinanceLinkCreateRequest
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, BusinessLine, Currency, Entity, Party, Uom, User
from app.modules.ledger.models import JournalEntry
from app.modules.treasury.models import BankAccount, BankTransaction, Invoice, OperatingExpense, PersonalAdvance


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, _compiler, **_kw):
    return "INTEGER"


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    tables = [
        Currency.__table__,
        Uom.__table__,
        Entity.__table__,
        User.__table__,
        BusinessLine.__table__,
        Party.__table__,
        AuditLog.__table__,
        JournalEntry.__table__,
        BankAccount.__table__,
        BankTransaction.__table__,
        Invoice.__table__,
        alloc,
        OperatingExpense.__table__,
        PersonalAdvance.__table__,
        Warehouse.__table__,
        Item.__table__,
        PurchaseSource.__table__,
        GoodsReceipt.__table__,
        GoodsReceiptLine.__table__,
        CoffeePurchaseFinanceLink.__table__,
    ]
    for tbl in tables:
        tbl.create(engine, checkfirst=True)
    return engine, sessionmaker(bind=engine)()


def _inv(*, id: int, invoice_no: str, direction: str = "input", net: str, tax: str, total: str, tax_status: str = "pending", is_red: bool = False, original_invoice_id: int | None = None) -> Invoice:
    return Invoice(
        id=id, entity_id=1, invoice_no=invoice_no, invoice_type="electronic_normal",
        direction=direction, issue_date=date(2026, 8, 1), period_ym="2026-08",
        counterparty_name="供应商A", currency_code="CNY",
        amount_excl_tax=Decimal(net), tax_amount=Decimal(tax), total_amount=Decimal(total),
        base_amount_excl_tax=Decimal(net), base_tax_amount=Decimal(tax), base_total_amount=Decimal(total),
        tax_status=tax_status, is_red=is_red, original_invoice_id=original_invoice_id,
        source_key=f"test:{id}", created_by=1,
    )


def test_coffee_invoice_caps_batch_matches_single_and_runs_one_query():
    engine, db = _make_session()
    db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
    db.add(Entity(id=1, code="E1", name="主体一", base_currency="CNY"))
    db.add(User(id=1, username="u1", password_hash="x", display_name="U1"))
    db.add(BusinessLine(id=10, code="coffee", name="咖啡项目", is_active=True))
    db.add(BusinessLine(id=20, code="shared", name="公共分摊", is_active=True))

    inv_blue = _inv(id=101, invoice_no="INV-101", net="1000.00", tax="60.00", total="1060.00")
    inv_red = _inv(id=102, invoice_no="INV-102R", net="-200.00", tax="-12.00", total="-212.00", is_red=True, original_invoice_id=101)
    inv_void = _inv(id=103, invoice_no="INV-103V", net="500.00", tax="30.00", total="530.00", tax_status="void")
    inv_output = _inv(id=104, invoice_no="INV-104O", direction="output", net="300.00", tax="18.00", total="318.00")
    db.add_all([inv_blue, inv_red, inv_void, inv_output])
    db.flush()

    db.execute(insert(alloc).values(
        invoice_id=101, business_line_id=10, net=Decimal("800.00"), tax=Decimal("48.00"),
        active=True, reason="test", created_by=1,
    ))
    db.execute(insert(alloc).values(
        invoice_id=101, business_line_id=20, net=Decimal("200.00"), tax=Decimal("12.00"),
        active=True, reason="test", created_by=1,
    ))
    db.execute(insert(alloc).values(
        invoice_id=102, business_line_id=10, net=Decimal("-200.00"), tax=Decimal("-12.00"),
        active=True, reason="red", created_by=1,
    ))
    db.commit()

    from sqlalchemy import select
    invoices = list(db.scalars(select(Invoice).order_by(Invoice.id)).all())
    queries = []

    def _count_sql(_conn, _cursor, stmt, *_args):
        queries.append(stmt)

    event.listen(engine, "before_cursor_execute", _count_sql)
    try:
        batch = coffee_invoice_caps_batch(db, invoices)
    finally:
        event.remove(engine, "before_cursor_execute", _count_sql)

    assert len(queries) == 1
    assert batch[101] == Decimal("636.00")  # 848.00 coffee assigned - 212.00 coffee red
    assert batch[102] == Decimal("0")
    assert batch[103] == Decimal("0")
    assert batch[104] == Decimal("0")
    for inv in invoices:
        assert batch[inv.id] == coffee_invoice_cap(db, inv)


def test_reconciliation_summaries_batch_matches_single_and_direct_link_return():
    _engine, db = _make_session()
    db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
    db.add(Entity(id=1, code="E1", name="主体一", base_currency="CNY"))
    db.add(User(id=1, username="owner", password_hash="x", display_name="Owner"))
    db.add(BusinessLine(id=10, code="coffee", name="咖啡项目", is_active=True))
    db.add(Party(id=5, entity_id=1, code="EMP1", name="员工甲", party_roles=["employee"], employee_user_id=1))
    db.flush()

    inv1 = _inv(id=201, invoice_no="253320001", net="1400.00", tax="0.00", total="1400.00")
    pa1 = PersonalAdvance(
        id=301, entity_id=1, advance_no="PA-001", employee_party_id=5,
        claim_date=date(2026, 8, 19), period_ym="2026-08", currency_code="CNY", total_amount=Decimal("900.00"),
        status="settled", memo="采购垫付", created_by=1,
    )
    s1 = PurchaseSource(
        id=401, entity_id=1, platform_code="1688", platform_order_no="ORD-001",
        payer_party_id=5, supplier_name="包装盒厂", paid_amount=Decimal("900.00"),
        currency_code="CNY", created_by=1,
    )
    s2 = PurchaseSource(
        id=402, entity_id=1, platform_code="1688", platform_order_no="ORD-002",
        payer_party_id=None, supplier_name="包装盒厂", paid_amount=Decimal("500.00"),
        currency_code="CNY", created_by=1,
    )
    db.add_all([
        Uom(code="PCS", name="个", decimal_places=0),
        Warehouse(id=1, entity_id=1, code="WH1", name="主仓", is_active=True),
        Item(id=1, entity_id=1, sku_code="HC-1", name="纸盒", item_type="consumable", uom_code="PCS", is_active=True),
    ])
    db.flush()
    db.add_all([inv1, pa1, s1, s2])
    db.flush()
    db.add_all([
        GoodsReceipt(id=601, receipt_no="GR-1", entity_id=1, purchase_source_id=401, warehouse_id=1, receipt_date=date(2026, 8, 19), period_ym="2026-08", status="posted", created_by=1),
        GoodsReceipt(id=602, receipt_no="GR-2", entity_id=1, purchase_source_id=402, warehouse_id=1, receipt_date=date(2026, 8, 19), period_ym="2026-08", status="draft", created_by=1),
    ])
    db.flush()
    db.add_all([
        GoodsReceiptLine(id=701, receipt_id=601, line_no=1, item_id=1, sku_snapshot="HC-1", product_name_snapshot="纸盒", inventory_type_snapshot="consumable", uom_code="PCS", qty_received=Decimal("900"), unit_cost=Decimal("1.0000"), line_cost_total=Decimal("900.00")),
        GoodsReceiptLine(id=702, receipt_id=602, line_no=1, item_id=1, sku_snapshot="HC-1", product_name_snapshot="纸盒", inventory_type_snapshot="consumable", uom_code="PCS", qty_received=Decimal("500"), unit_cost=Decimal("1.0000"), line_cost_total=Decimal("500.00")),
    ])
    db.flush()
    db.execute(insert(alloc).values(
        invoice_id=201, business_line_id=10, net=Decimal("1400.00"), tax=Decimal("0.00"),
        active=True, reason="coffee", created_by=1,
    ))
    db.add(CoffeePurchaseFinanceLink(
        id=501, entity_id=1, purchase_source_id=401, link_kind="personal_advance",
        target_id=301, linked_amount=Decimal("900.00"), match_mode="exact",
        match_basis="auto", status="active", created_by=1, created_at=datetime.now(timezone.utc),
    ))
    db.commit()

    actor = CurrentUser(
        id=1, username="owner", display_name="Owner", email="owner@test.local",
        roles=frozenset({"owner"}), ip_address="127.0.0.1",
    )
    # Exercise direct link creation path ( skipping lock_invoice_families on SQLite via locked_invoice )
    rec = create_manual_finance_link(
        db,
        s1,
        FinanceLinkCreateRequest(link_kind="invoice", target_id=201, linked_amount="900.00", match_basis="认领测试"),
        actor,
        project_claim=True,
        scope_verified=True,
        locked_invoice=inv1,
    )
    assert rec.doc_no == "253320001"
    assert rec.linked_amount == "900.00"
    assert rec.status == "active"

    rec2 = create_manual_finance_link(
        db,
        s2,
        FinanceLinkCreateRequest(link_kind="invoice", target_id=201, linked_amount="500.00", match_basis="认领测试2"),
        actor,
        project_claim=True,
        scope_verified=True,
        locked_invoice=inv1,
    )
    assert rec2.linked_amount == "500.00"

    s1 = db.get(PurchaseSource, 401)
    s2 = db.get(PurchaseSource, 402)
    links = db.query(CoffeePurchaseFinanceLink).all()
    links_by_src = {}
    for lk in links:
        links_by_src.setdefault(lk.purchase_source_id, []).append(lk)
    costs = {401: Decimal("900.00"), 402: Decimal("500.00")}

    batch_summaries = build_reconciliation_summaries_batch(db, [s1, s2], links_by_src, costs)
    single_s1 = build_reconciliation_detail(
        db, s1, actor=actor, auto_refresh=False, preloaded_links=links_by_src[401], preloaded_purchase_cost=costs[401]
    ).summary
    single_s2 = build_reconciliation_detail(
        db, s2, actor=actor, auto_refresh=False, preloaded_links=links_by_src[402], preloaded_purchase_cost=costs[402]
    ).summary

    assert batch_summaries[401] == single_s1
    assert batch_summaries[402] == single_s2
    assert batch_summaries[401].overall_status == "completed"
    assert batch_summaries[402].invoice_status == "linked"


def test_dispatch_sales_orders_batch_uses_constant_select_queries_and_posts_balanced_jes():
    import pytest
    from app.core.errors import AppError
    from app.modules.coffee.models import (
        FifoConsumption,
        InventoryLot,
        InventoryMovement,
        SalesDispatch,
        SalesOrderLedger,
        SalesOrderLedgerLine,
    )
    from app.modules.coffee.schemas import SalesDispatchBatchRequest
    from app.modules.coffee.service import dispatch_sales_orders
    from app.modules.ledger.models import Account, AccountingPeriod, JournalLine
    from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
    from app.modules.ledger.service import create_auto_journal_entries_batch

    engine = create_engine("sqlite:///:memory:")
    tables = [
        Currency.__table__,
        Uom.__table__,
        Entity.__table__,
        User.__table__,
        Party.__table__,
        AuditLog.__table__,
        Account.__table__,
        AccountingPeriod.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        Warehouse.__table__,
        Item.__table__,
        GoodsReceipt.__table__,
        InventoryLot.__table__,
        InventoryMovement.__table__,
        FifoConsumption.__table__,
        SalesOrderLedger.__table__,
        SalesOrderLedgerLine.__table__,
        SalesDispatch.__table__,
    ]
    for tbl in tables:
        tbl.create(engine, checkfirst=True)
    db = sessionmaker(bind=engine)()

    db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
    db.add(Uom(code="BOX", name="盒", decimal_places=0))
    ent = Entity(id=1, code="E1", name="主体一", base_currency="CNY")
    db.add(ent)
    db.add(User(id=1, username="tester", password_hash="x", display_name="Tester"))
    db.add(AccountingPeriod(entity_id=1, period_ym="2026-08", status="open"))
    acc_cogs = Account(id=10, code="5401", name="主营业务成本", category="expense", normal_side="debit", is_active=True)
    acc_inv = Account(id=11, code="1405", name="库存商品", category="asset", normal_side="debit", is_active=True)
    db.add_all([acc_cogs, acc_inv])
    db.add(Warehouse(id=1, entity_id=1, code="WH1", name="常州仓", is_sellable=True, is_active=True))
    db.add(
        Item(
            id=100,
            entity_id=1,
            sku_code="SKU-1",
            name="咖啡豆1号",
            item_type="finished",
            uom_code="BOX",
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
            receipt_date=date(2026, 8, 1),
            original_qty=Decimal("100.0000"),
            remaining_qty=Decimal("100.0000"),
            unit_cost=Decimal("12.500000"),
            source_type="manual",
            source_id="seed",
            created_by=1,
        )
    )

    n_orders = 20
    for i in range(1, n_orders + 1):
        so = SalesOrderLedger(
            id=i,
            entity_id=1,
            order_no=f"SO-{i:04d}",
            order_date=date(2026, 8, 5),
            ship_date=date(2026, 8, 5),
            platform="PDD",
            shop_name="旗舰店",
            order_status="已发货",
            dispatch_status="pending",
            total_sales_amount=Decimal("60.0000"),
            source_key=f"test-so-{i}",
            created_by=1,
        )
        db.add(so)
        db.add(
            SalesOrderLedgerLine(
                id=i,
                sales_order_id=i,
                line_no=1,
                sku_code="SKU-1",
                item_id=100,
                goods_name="咖啡豆1号",
                qty=Decimal("2.0000"),
                actual_outbound_qty=Decimal("2.0000"),
                unit_price=Decimal("30.000000"),
                line_amount=Decimal("60.0000"),
            )
        )
    db.commit()

    actor = CurrentUser(id=1, username="tester", display_name="Tester", email="tester@example.com", roles={"owner"}, ip_address="127.0.0.1")
    selects: list[str] = []

    def _on_sql(_conn, _cursor, stmt, _params, _ctx, _execmany):
        if stmt.lstrip().upper().startswith("SELECT"):
            selects.append(stmt)

    event.listen(engine, "before_cursor_execute", _on_sql)
    try:
        res = dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(entity_id=1, warehouse_id=1, allow_negative=False, use_order_quantity=True),
            actor,
        )
    finally:
        event.remove(engine, "before_cursor_execute", _on_sql)

    assert res.dispatched_count == n_orders
    assert res.skipped_count == 0
    assert Decimal(res.total_cogs_cost) == Decimal("500.00")
    # Constant number of SELECT queries regardless of n_orders=20 (well below 20!)
    assert len(selects) <= 18, f"Expected O(1) SELECTs, got {len(selects)}"

    lot = db.get(InventoryLot, 1)
    assert lot.remaining_qty == Decimal("60.0000")
    jes = db.query(JournalEntry).all()
    assert len(jes) == n_orders
    assert all(j.status == "posted" and j.total_base_debit == Decimal("25.00") and j.total_base_credit == Decimal("25.00") for j in jes)
    assert db.query(JournalLine).count() == n_orders * 2
    assert db.query(FifoConsumption).count() == n_orders

    # Guard tests on create_auto_journal_entries_batch
    with pytest.raises(AppError) as exc_manual:
        create_auto_journal_entries_batch(
            db,
            entity=ent,
            base_minor=2,
            payloads=[
                JournalEntryCreateRequest(
                    entity_id=1,
                    entry_date=date(2026, 8, 5),
                    entry_type="manual",
                    description="bad manual",
                    lines=[
                        JournalLineIn(account_id=10, memo="d", currency_code="CNY", orig_debit=Decimal("10"), orig_credit=Decimal("0"), exchange_rate=Decimal("1")),
                        JournalLineIn(account_id=11, memo="c", currency_code="CNY", orig_debit=Decimal("0"), orig_credit=Decimal("10"), exchange_rate=Decimal("1")),
                    ],
                )
            ],
            actor=actor,
        )
    assert exc_manual.value.code == "DUAL_APPROVAL_REQUIRED"

    with pytest.raises(AppError) as exc_dup:
        create_auto_journal_entries_batch(
            db,
            entity=ent,
            base_minor=2,
            payloads=[
                JournalEntryCreateRequest(
                    entity_id=1,
                    entry_date=date(2026, 8, 5),
                    entry_type="auto",
                    description="dup",
                    idempotency_key="sd_cogs:1",
                    lines=[
                        JournalLineIn(account_id=10, memo="d", currency_code="CNY", orig_debit=Decimal("10"), orig_credit=Decimal("0"), exchange_rate=Decimal("1")),
                        JournalLineIn(account_id=11, memo="c", currency_code="CNY", orig_debit=Decimal("0"), orig_credit=Decimal("10"), exchange_rate=Decimal("1")),
                    ],
                )
            ],
            actor=actor,
        )
    assert exc_dup.value.code == "JOURNAL_DUPLICATE"

