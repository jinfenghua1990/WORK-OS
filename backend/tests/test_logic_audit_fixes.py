"""Isolated SQLite regression tests for the 2026-12-25 logic audit fixes."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.coffee.models import (
    CoffeePurchaseFinanceLink,
    FifoConsumption,
    GoodsReceipt,
    GoodsReceiptLine,
    InventoryLot,
    InventoryMovement,
    Item,
    PurchaseSource,
    SalesDispatch,
    SalesOrderLedger,
    SalesOrderLedgerLine,
    Warehouse,
)
from app.modules.coffee.receipt_service import update_direct_goods_receipt
from app.modules.coffee.schemas import (
    DirectGoodsReceiptLineIn,
    DirectGoodsReceiptUpdateRequest,
    SalesDispatchBatchRequest,
)
from app.modules.coffee.service import dispatch_sales_orders
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, BusinessLine, Currency, Entity, Party, Uom, User
from app.modules.ledger.models import Account, AccountingPeriod, ApprovalRequest, JournalEntry, JournalLine
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
from app.modules.ledger.service import create_journal_entry
from app.modules.projects.models import ExhibitionContract, ExhibitionProject
from app.modules.tax_integration.router import ContractMarkInvoicedIn, cloud_invoice_mark_contract_invoiced
from app.modules.treasury.models import BankAccount, BankTransaction, Invoice, InvoiceTaxEvent
from app.modules.treasury.schemas import BankTxAllocationIn, BankTxReclassifyRequest, InvoiceTaxCertChangeRequest
from app.modules.treasury.service import (
    _on_approve_tax_cert_change,
    reclassify_bank_transaction,
    submit_invoice_tax_cert_change,
)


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
        Account.__table__,
        AccountingPeriod.__table__,
        ApprovalRequest.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        BankAccount.__table__,
        BankTransaction.__table__,
        Invoice.__table__,
        InvoiceTaxEvent.__table__,
        Warehouse.__table__,
        Item.__table__,
        InventoryLot.__table__,
        InventoryMovement.__table__,
        FifoConsumption.__table__,
        SalesOrderLedger.__table__,
        SalesOrderLedgerLine.__table__,
        SalesDispatch.__table__,
        PurchaseSource.__table__,
        GoodsReceipt.__table__,
        GoodsReceiptLine.__table__,
        CoffeePurchaseFinanceLink.__table__,
        ExhibitionProject.__table__,
        ExhibitionContract.__table__,
    ]
    for tbl in tables:
        tbl.create(engine, checkfirst=True)
    db = sessionmaker(bind=engine)()
    db.add(Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2))
    db.add(Uom(code="PCS", name="个", decimal_places=0))
    db.add(Entity(id=1, code="E1", name="主体一", base_currency="CNY"))
    db.add(User(id=1, username="owner", password_hash="x", display_name="Owner"))
    db.add(AccountingPeriod(id=1, entity_id=1, period_ym="2026-08", status="open"))
    db.commit()
    actor = CurrentUser(
        id=1,
        username="owner",
        display_name="Owner",
        email="owner@test.local",
        roles=frozenset({"owner", "finance_approver", "finance_clerk"}),
        ip_address="127.0.0.1",
    )
    return db, actor


def test_manual_journal_rejects_parent_account_and_missing_required_party():
    db, actor = _make_session()
    db.add_all([
        Account(id=10, code="5602", name="管理费用", category="expense", normal_side="debit", is_active=True),
        Account(id=11, code="5602001", name="管理费用-办公费", category="expense", normal_side="debit", parent_code="5602", is_active=True),
        Account(id=12, code="2202", name="应付账款", category="liability", normal_side="credit", requires_party=True, is_active=True),
        Account(id=13, code="1001", name="库存现金", category="asset", normal_side="debit", is_active=True),
    ])
    db.commit()

    # Non-leaf parent account 5602 rejected on manual entry
    with pytest.raises(AppError) as exc1:
        create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=1,
                entry_date=date(2026, 8, 10),
                entry_type="manual",
                description="test parent",
                lines=[
                    JournalLineIn(account_id=10, currency_code="CNY", orig_debit=Decimal("100.00")),
                    JournalLineIn(account_id=13, currency_code="CNY", orig_credit=Decimal("100.00")),
                ],
            ),
            actor,
        )
    assert exc1.value.code == "ACCOUNT_NOT_LEAF"

    # Missing required party on 2202 rejected on manual entry
    with pytest.raises(AppError) as exc2:
        create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=1,
                entry_date=date(2026, 8, 10),
                entry_type="manual",
                description="test party",
                lines=[
                    JournalLineIn(account_id=11, currency_code="CNY", orig_debit=Decimal("100.00")),
                    JournalLineIn(account_id=12, currency_code="CNY", orig_credit=Decimal("100.00")),
                ],
            ),
            actor,
        )
    assert exc2.value.code == "PARTY_REQUIRED"


def test_draft_receipt_edit_blocks_lowering_below_active_linked_invoices():
    db, actor = _make_session()
    db.add_all([
        Warehouse(id=1, entity_id=1, code="WH1", name="主仓", is_active=True),
        Item(id=1, entity_id=1, sku_code="HC-1", name="纸盒", item_type="consumable", uom_code="PCS", logical_warehouse_id=1, is_active=True),
        PurchaseSource(id=10, entity_id=1, platform_code="1688", platform_order_no="ORD-1", currency_code="CNY", created_by=1),
        GoodsReceipt(id=20, receipt_no="GR-1", entity_id=1, purchase_source_id=10, warehouse_id=1, receipt_date=date(2026, 8, 10), period_ym="2026-08", status="draft", created_by=1),
        GoodsReceiptLine(id=30, receipt_id=20, line_no=1, item_id=1, sku_snapshot="HC-1", product_name_snapshot="纸盒", inventory_type_snapshot="consumable", uom_code="PCS", qty_received=Decimal("1000"), unit_cost=Decimal("1.4000"), line_cost_total=Decimal("1400.00")),
        CoffeePurchaseFinanceLink(id=40, entity_id=1, purchase_source_id=10, link_kind="invoice", target_id=999, linked_amount=Decimal("1400.00"), match_mode="manual", match_basis="test", status="active", created_by=1, created_at=datetime.now(timezone.utc)),
    ])
    db.commit()

    with pytest.raises(AppError) as exc:
        update_direct_goods_receipt(
            db,
            20,
            DirectGoodsReceiptUpdateRequest(
                lines=[DirectGoodsReceiptLineIn(item_id=1, inventory_type="consumable", qty_received=Decimal("1000"), unit_cost=Decimal("1.0000"))]
            ),
            actor,
        )
    assert exc.value.code == "LINKED_INVOICE_EXCEEDS_PURCHASE"


def test_tax_cert_transition_matrix_and_approval_conflict():
    db, actor = _make_session()
    inv_void = Invoice(
        id=1, entity_id=1, invoice_no="INV-VOID", invoice_type="electronic_normal",
        direction="input", issue_date=date(2026, 8, 5), period_ym="2026-08",
        counterparty_name="S1", currency_code="CNY",
        amount_excl_tax=Decimal("100.00"), tax_amount=Decimal("6.00"), total_amount=Decimal("106.00"),
        base_amount_excl_tax=Decimal("100.00"), base_tax_amount=Decimal("6.00"), base_total_amount=Decimal("106.00"),
        tax_status="void", is_red=False, source_key="t:1", created_by=1,
    )
    inv_pend = Invoice(
        id=2, entity_id=1, invoice_no="INV-PEND", invoice_type="electronic_normal",
        direction="input", issue_date=date(2026, 8, 5), period_ym="2026-08",
        counterparty_name="S1", currency_code="CNY",
        amount_excl_tax=Decimal("100.00"), tax_amount=Decimal("6.00"), total_amount=Decimal("106.00"),
        base_amount_excl_tax=Decimal("100.00"), base_tax_amount=Decimal("6.00"), base_total_amount=Decimal("106.00"),
        tax_status="pending", is_red=False, source_key="t:2", created_by=1,
    )
    db.add_all([inv_void, inv_pend])
    db.commit()

    with pytest.raises(AppError) as exc1:
        submit_invoice_tax_cert_change(
            db, 1, InvoiceTaxCertChangeRequest(to_status="verified_deductible", event_date=date(2026, 8, 10), tax_period_ym="2026-08"), actor
        )
    assert exc1.value.code == "INVALID_TAX_STATUS_TRANSITION"

    req = submit_invoice_tax_cert_change(
        db, 2, InvoiceTaxCertChangeRequest(to_status="verified_deductible", event_date=date(2026, 8, 10), tax_period_ym="2026-08"), actor
    )
    # Simulate concurrent status mutation before approval executes
    inv_pend.tax_status = "non_deductible"
    db.commit()
    with pytest.raises(AppError) as exc2:
        _on_approve_tax_cert_change(db, req, actor)
    assert exc2.value.code == "TAX_STATUS_CONFLICT"


def test_reclassify_bank_tx_requires_posted_suspense_journal():
    db, actor = _make_session()
    db.add_all([
        Account(id=1, code="1002001", name="银行存款", category="asset", normal_side="debit", is_active=True),
        Account(id=2, code="5602001", name="办公费", category="expense", normal_side="debit", is_active=True),
        BankAccount(id=1, entity_id=1, account_code="BA1", account_name="基本户", bank_name="工行", currency_code="CNY", gl_account_id=1, is_active=True),
        JournalEntry(id=50, entry_no="JE-50", entity_id=1, entry_date=date(2026, 8, 10), period_ym="2026-08", entry_type="auto", status="reversed", description="suspense", total_base_debit=Decimal("100.00"), total_base_credit=Decimal("100.00"), created_by=1),
        BankTransaction(id=60, entity_id=1, bank_account_id=1, tx_date=date(2026, 8, 10), period_ym="2026-08", direction="out", amount=Decimal("100.00"), currency_code="CNY", claim_status="claimed_suspense", journal_entry_id=50, source_key="bt:60", created_by=1),
    ])
    db.commit()

    with pytest.raises(AppError) as exc:
        reclassify_bank_transaction(
            db, 60, BankTxReclassifyRequest(allocations=[BankTxAllocationIn(account_id=2, amount=Decimal("100.00"))]), actor
        )
    assert exc.value.code == "SUSPENSE_JOURNAL_NOT_POSTED"


def test_contract_mark_invoiced_guards_cancelled_and_amount_cap():
    db, actor = _make_session()
    db.add(BusinessLine(id=1, code="exhibition", name="会务项目", is_active=True))
    db.flush()
    db.add_all([
        ExhibitionProject(id=1, entity_id=1, business_line_id=1, project_no="EX-1", name="展会一", project_type="meeting", created_by=1),
        ExhibitionProject(id=2, entity_id=1, business_line_id=1, project_no="EX-2", name="展会二", project_type="meeting", created_by=1),
        ExhibitionContract(id=10, project_id=1, contract_no="HT-10", name="已终止合同", direction="income", contract_role="income_main", gross_amount=Decimal("1000.00"), status="terminated", note="", created_by=1),
        ExhibitionContract(id=11, project_id=2, contract_no="HT-11", name="有效合同", direction="income", contract_role="income_main", gross_amount=Decimal("1000.00"), status="signed", note="", created_by=1),
    ])
    db.commit()

    with pytest.raises(AppError) as exc1:
        cloud_invoice_mark_contract_invoiced(10, ContractMarkInvoicedIn(invoice_no="INV-1", amount="500.00"), db, actor)
    assert exc1.value.code == "CONTRACT_CANCELLED"

    res1 = cloud_invoice_mark_contract_invoiced(11, ContractMarkInvoicedIn(invoice_no="INV-1", amount="600.00"), db, actor)
    assert res1["invoiced"] is True
    assert "¥600.00" in res1["note"]

    # Exceeding gross_amount (600 + 500 > 1000) is blocked
    with pytest.raises(AppError) as exc2:
        cloud_invoice_mark_contract_invoiced(11, ContractMarkInvoicedIn(invoice_no="INV-2", amount="500.00"), db, actor)
    assert exc2.value.code == "CONTRACT_INVOICE_AMOUNT_EXCEEDED"


def test_explicit_zero_is_not_overridden_by_dispatch_ui():
    from types import SimpleNamespace
    from app.modules.coffee.service import _can_use_order_qty, sales_dispatch_qty
    order = SimpleNamespace(source_system="sales_ledger_31", raw_31_json={"实际出库数量": 0})
    line = SimpleNamespace(actual_outbound_qty=0, qty=5)
    assert not _can_use_order_qty(order, True)
    assert sales_dispatch_qty(order, line) == 0
    order.raw_31_json = {}
    assert sales_dispatch_qty(order, line) == 5


def test_chunked_sales_dispatch_prechecks_all_orders_and_respects_table_dates():
    db, actor = _make_session()
    db.add_all(
        [
            Account(id=5401, code="5401", name="主营业务成本", category="expense", normal_side="debit", is_active=True),
            Account(id=1405, code="1405", name="库存商品", category="asset", normal_side="debit", is_active=True),
            Warehouse(id=1, entity_id=1, code="WH1", name="正品仓", is_active=True, is_sellable=True),
            Item(
                id=1,
                entity_id=1,
                sku_code="SKU-COFFEE-1",
                name="测试咖啡1号",
                item_type="finished",
                uom_code="PCS",
                latest_purchase_unit_cost=Decimal("10.00"),
                safety_stock_qty=Decimal("0"),
                is_active=True,
            ),
        ]
    )
    db.add(
        InventoryLot(
            id=1,
            lot_no="LOT-20260801",
            entity_id=1,
            warehouse_id=1,
            item_id=1,
            receipt_date=date(2026, 8, 1),
            source_type="opening",
            source_id="1",
            unit_cost=Decimal("12.50"),
            original_qty=Decimal("10"),
            remaining_qty=Decimal("10"),
            created_by=1,
        )
    )
    # Seed 5 pending orders totaling 12 qty (> 10 lot qty) to verify Batch 1 pre-check aborts before mutating batch 1!
    for idx in range(1, 6):
        d = date(2026, 8, idx + 1)
        db.add(
            SalesOrderLedger(
                id=idx,
                entity_id=1,
                order_no=f"SO-202608-{idx:02d}",
                platform="天猫",
                shop_name="旗舰店",
                order_status="已完成",
                order_date=d,
                ship_date=d,
                currency_code="CNY",
                total_sales_amount=Decimal("50.00"),
                total_paid_amount=Decimal("50.00"),
                dispatch_status="pending",
                source_system="sales_ledger_31",
                source_key=f"SO-202608-{idx:02d}",
                raw_31_json={"实际销售日期": d.isoformat()},
                created_by=1,
            )
        )
        db.add(
            SalesOrderLedgerLine(
                id=idx,
                sales_order_id=idx,
                line_no=1,
                sku_code="SKU-COFFEE-1",
                goods_name="测试咖啡1号",
                item_id=1,
                qty=Decimal("3") if idx == 5 else Decimal("2"),
                actual_outbound_qty=Decimal("0"),
                unit_price=Decimal("25.00"),
                line_amount=Decimal("50.00"),
            )
        )
    db.commit()

    with pytest.raises(AppError) as exc_info:
        dispatch_sales_orders(
            db,
            SalesDispatchBatchRequest(
                entity_id=1,
                warehouse_id=1,
                allow_negative=False,
                use_order_quantity=True,
                max_orders=2,
            ),
            actor,
        )
    assert exc_info.value.code == "SALES_STOCK_INSUFFICIENT"
    # Verify nothing was dispatched when full pre-check failed
    assert db.get(SalesOrderLedger, 1).dispatch_status == "pending"

    # Top up lot to 11 so all 5 orders (2+2+2+2+3 = 11) pass pre-check, then dispatch in chunks of 2
    lot = db.get(InventoryLot, 1)
    lot.remaining_qty = Decimal("11")
    lot.original_qty = Decimal("11")
    db.commit()

    b1 = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(
            entity_id=1,
            warehouse_id=1,
            allow_negative=False,
            use_order_quantity=True,
            max_orders=2,
        ),
        actor,
    )
    assert b1.dispatched_count == 2
    assert b1.remaining_pending_count == 3
    assert [d.dispatch_date for d in b1.dispatches] == [date(2026, 8, 2), date(2026, 8, 3)]

    b2 = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(
            entity_id=1,
            warehouse_id=1,
            allow_negative=False,
            use_order_quantity=True,
            max_orders=2,
            after_order_date=b1.next_cursor_date,
            after_order_id=b1.next_cursor_id,
        ),
        actor,
    )
    assert b2.dispatched_count == 2
    assert b2.remaining_pending_count == 1
    assert [d.dispatch_date for d in b2.dispatches] == [date(2026, 8, 4), date(2026, 8, 5)]

    b3 = dispatch_sales_orders(
        db,
        SalesDispatchBatchRequest(
            entity_id=1,
            warehouse_id=1,
            allow_negative=False,
            use_order_quantity=True,
            max_orders=2,
            after_order_date=b2.next_cursor_date,
            after_order_id=b2.next_cursor_id,
        ),
        actor,
    )
    assert b3.dispatched_count == 1
    assert b3.remaining_pending_count == 0
    assert [d.dispatch_date for d in b3.dispatches] == [date(2026, 8, 6)]
    assert db.get(InventoryLot, 1).remaining_qty == Decimal("0")


def test_import_jobs_recent_and_clear_reuse_passed_db_session(monkeypatch):
    from app.core import import_jobs

    def forbid_pool_checkout(*_a, **_kw):
        raise AssertionError("Should reuse provided db session instead of opening a second pool connection")

    monkeypatch.setattr(import_jobs.engine, "connect", forbid_pool_checkout)
    monkeypatch.setattr(import_jobs.engine, "begin", forbid_pool_checkout)

    executed = []

    class FakeResult:
        rowcount = 2

        def mappings(self):
            return [{"id": 10, "kind": "input", "name": "a.xlsx", "state": "done", "detail": "ok"}]

    class FakeSession:
        committed = False

        def execute(self, stmt, params):
            executed.append(params)
            return FakeResult()

        def commit(self):
            self.committed = True

    fake_db = FakeSession()
    rows = import_jobs.recent("invoice", 1, "input", db=fake_db)
    assert len(rows) == 1 and rows[0]["id"] == 10
    cleared = import_jobs.clear("invoice", 1, "input", db=fake_db)
    assert cleared == {"deleted": 2}
    assert fake_db.committed is True


def test_predispatch_order_with_prefilled_actual_outbound_qty_remains_pending_not_error():
    from app.modules.coffee.service import serialize_sales_orders

    db, _actor = _make_session()
    db.add(
        Item(
            id=1,
            entity_id=1,
            sku_code="SKU-PREFILL-1",
            name="预填实发量咖啡",
            item_type="finished",
            uom_code="PCS",
            latest_purchase_unit_cost=Decimal("10.00"),
            safety_stock_qty=Decimal("0"),
            is_active=True,
        )
    )
    so = SalesOrderLedger(
        id=99,
        entity_id=1,
        order_no="SO-PREFILL-99",
        platform="天猫",
        shop_name="旗舰店",
        order_status="已完成",
        order_date=date(2026, 8, 5),
        ship_date=date(2026, 8, 5),
        currency_code="CNY",
        total_sales_amount=Decimal("160.00"),
        total_paid_amount=Decimal("160.00"),
        dispatch_status="pending",
        source_system="manual",
        source_key="SO-PREFILL-99",
        raw_31_json={},
        created_by=1,
    )
    db.add(so)
    db.add(
        SalesOrderLedgerLine(
            id=99,
            sales_order_id=99,
            line_no=1,
            sku_code="SKU-PREFILL-1",
            goods_name="预填实发量咖啡",
            item_id=1,
            qty=Decimal("2"),
            actual_outbound_qty=Decimal("2"),
            unit_price=Decimal("80.00"),
            line_amount=Decimal("160.00"),
        )
    )
    db.commit()

    serialized = serialize_sales_orders(db, [so])
    assert len(serialized) == 1
    assert serialized[0].dispatch_status == "pending"


