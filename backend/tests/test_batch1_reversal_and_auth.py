"""Isolated regression tests for Batch 1: H-1 (reportable statuses), H-8 (reversal linkage), M-27 (auto-match auth)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from fastapi import HTTPException  # noqa: F401
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.coffee.models import GoodsReceipt, InventoryMovement, SalesDispatch, Stocktake
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, Entity, Party
from app.modules.ledger.books import (
    account_subsidiary_ledger,
    cash_flow_statement,
    closing_pnl_preview,
    export_vouchers_csv,
    full_account_balance_sheet,
)
from app.modules.ledger.models import (
    Account,
    AccountingPeriod,
    JournalEntry,
    JournalLine,
    SubledgerItem,
    SubledgerSettlement,
)
from app.modules.ledger.service import REPORTABLE_JOURNAL_STATUSES, reverse_journal_entry
from app.modules.projects.router import auto_match_preview
from app.modules.treasury.models import (
    BankAccount,
    BankTransaction,
    BankTxAllocation,
    ExpenseAllocation,
    Invoice,
    InvoiceTaxEvent,
    OperatingExpense,
    PersonalAdvance,
    TaxReconciliationPeriod,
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
        Entity.__table__,
        Party.__table__,
        AuditLog.__table__,
        Account.__table__,
        AccountingPeriod.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        SubledgerItem.__table__,
        SubledgerSettlement.__table__,
        BankAccount.__table__,
        BankTransaction.__table__,
        BankTxAllocation.__table__,
        Invoice.__table__,
        InvoiceTaxEvent.__table__,
        OperatingExpense.__table__,
        ExpenseAllocation.__table__,
        PersonalAdvance.__table__,
        TaxReconciliationPeriod.__table__,
        GoodsReceipt.__table__,
        InventoryMovement.__table__,
        Stocktake.__table__,
        SalesDispatch.__table__,
    ]
    for tbl in tables:
        tbl.create(bind=engine, checkfirst=True)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    return Session()


def _seed_base(db):
    ent = Entity(id=1, code="E1", name="测试主体", base_currency="CNY")
    acc_bank = Account(id=10, code="1002", name="银行存款", category="asset", normal_side="debit")
    acc_rev = Account(id=20, code="5001", name="主营业务收入", category="revenue", normal_side="credit")
    acc_profit = Account(id=30, code="3103", name="本年利润", category="equity", normal_side="credit")
    p10 = AccountingPeriod(id=1, entity_id=1, period_ym="2026-10", status="open")
    p11 = AccountingPeriod(id=2, entity_id=1, period_ym="2026-11", status="open")
    db.add_all([ent, acc_bank, acc_rev, acc_profit, p10, p11])
    db.commit()
    return CurrentUser(id=1, username="tester", display_name="Tester", email="t@test.local", roles={"finance_approver"}, ip_address="127.0.0.1")


def _post_revenue_entry(db, *, entry_date=date(2026, 10, 15), amount=Decimal("1000.00"), entry_no="JV-202610-001"):
    je = JournalEntry(
        entry_no=entry_no,
        entity_id=1,
        entry_date=entry_date,
        period_ym=entry_date.strftime("%Y-%m"),
        entry_type="manual",
        description="测试收入凭证",
        source_type="manual",
        status="posted",
        total_base_debit=amount,
        total_base_credit=amount,
        created_by=1,
        posted_by=1,
    )
    db.add(je)
    db.flush()
    db.add_all([
        JournalLine(
            entry_id=je.id, line_no=1, account_id=10, memo="收款",
            currency_code="CNY", orig_debit=amount, orig_credit=Decimal("0.00"),
            exchange_rate=Decimal("1"), base_debit=amount, base_credit=Decimal("0.00"),
        ),
        JournalLine(
            entry_id=je.id, line_no=2, account_id=20, memo="收入",
            currency_code="CNY", orig_debit=Decimal("0.00"), orig_credit=amount,
            exchange_rate=Decimal("1"), base_debit=Decimal("0.00"), base_credit=amount,
        ),
    ])
    db.commit()
    return je


def test_h1_same_period_reversal_nets_to_zero_across_all_books():
    assert REPORTABLE_JOURNAL_STATUSES == ("posted", "reversed")
    db = _make_session()
    try:
        actor = _seed_base(db)
        orig = _post_revenue_entry(db, entry_date=date(2026, 10, 15), amount=Decimal("1000.00"))
        rev = reverse_journal_entry(
            db, entry_id=orig.id, reversal_date=date(2026, 10, 20), reason="同月红冲", actor=actor
        )
        assert orig.status == "reversed"
        assert rev.status == "posted"

        sheet = full_account_balance_sheet(db, 1, "2026-10")
        assert sheet["totals"]["ending_balanced"] is True
        by_code = {r["account_code"]: r for r in sheet["rows"]}
        assert by_code["1002"]["ending_debit"] == "0.00"
        assert by_code["1002"]["ending_credit"] == "0.00"
        assert by_code["5001"]["ending_debit"] == "0.00"
        assert by_code["5001"]["ending_credit"] == "0.00"

        sub = account_subsidiary_ledger(db, 1, 10, "2026-10")
        assert sub["ending_balance"] == "0.00"
        assert sub["ending_direction"] == "平"
        assert len(sub["lines"]) == 2

        cf = cash_flow_statement(db, 1, "2026-10")
        assert cf["net_change"] == "0.00"
        assert cf["ending_cash"] == "0.00"

        pnl = closing_pnl_preview(db, 1, "2026-10")
        assert pnl["revenue_total"] == "0.00"
        assert pnl["lines"] == []

        csv_text = export_vouchers_csv(db, 1, "2026-10")
        assert orig.entry_no in csv_text
        assert rev.entry_no in csv_text
    finally:
        db.close()


def test_h1_cross_period_reversal_preserves_prior_period_and_zeros_reversal_period():
    db = _make_session()
    try:
        actor = _seed_base(db)
        orig = _post_revenue_entry(db, entry_date=date(2026, 10, 15), amount=Decimal("1000.00"))
        reverse_journal_entry(
            db, entry_id=orig.id, reversal_date=date(2026, 11, 2), reason="跨月红冲", actor=actor
        )

        oct_sheet = {r["account_code"]: r for r in full_account_balance_sheet(db, 1, "2026-10")["rows"]}
        assert oct_sheet["1002"]["ending_debit"] == "1000.00"
        assert oct_sheet["5001"]["ending_credit"] == "1000.00"

        nov_sheet = {r["account_code"]: r for r in full_account_balance_sheet(db, 1, "2026-11")["rows"]}
        assert nov_sheet["1002"]["ending_debit"] == "0.00"
        assert nov_sheet["1002"]["ending_credit"] == "0.00"
        assert nov_sheet["5001"]["ending_debit"] == "0.00"
        assert nov_sheet["5001"]["ending_credit"] == "0.00"
    finally:
        db.close()


def test_h8_reversal_blocks_linked_operational_docs_and_rolls_back_direct_bank_and_invoice():
    db = _make_session()
    try:
        actor = _seed_base(db)

        # Case 1: Linked OperatingExpense must block standalone reversal (409)
        orig_blocked = _post_revenue_entry(db, entry_no="JV-202610-002")
        exp = OperatingExpense(
            expense_no="EXP-001",
            entity_id=1,
            expense_date=date(2026, 10, 15),
            period_ym="2026-10",
            account_id=20,
            amount=Decimal("100.00"),
            description="测试经营费用",
            journal_entry_id=orig_blocked.id,
            created_by=1,
        )
        db.add(exp)
        db.commit()
        with pytest.raises(AppError) as exc_info:
            reverse_journal_entry(
                db, entry_id=orig_blocked.id, reversal_date=date(2026, 10, 20), reason="尝试单独冲销", actor=actor
            )
        assert exc_info.value.code == "LINKED_BUSINESS_DOCUMENT_EXISTS"
        assert exc_info.value.status_code == 409

        # Case 2: Direct BankTransaction + Invoice links are cleanly rolled back in the same transaction
        orig_direct = _post_revenue_entry(db, entry_no="JV-202610-003")
        bank_acc = BankAccount(id=1, entity_id=1, account_code="BA-01", account_name="公户", gl_account_id=10, currency_code="CNY")
        db.add(bank_acc)
        db.flush()
        tx = BankTransaction(
            entity_id=1,
            bank_account_id=1,
            tx_date=date(2026, 10, 15),
            period_ym="2026-10",
            direction="in",
            currency_code="CNY",
            amount=Decimal("1000.00"),
            source_key="tx-batch1-test-1",
            claim_status="claimed_direct",
            accounting_mode="direct",
            journal_entry_id=orig_direct.id,
            claimed_by=1,
            created_by=1,
        )
        inv = Invoice(
            entity_id=1,
            direction="output",
            invoice_no="INV-202610-0001",
            issue_date=date(2026, 10, 15),
            period_ym="2026-10",
            currency_code="CNY",
            amount_excl_tax=Decimal("943.40"),
            tax_amount=Decimal("56.60"),
            total_amount=Decimal("1000.00"),
            base_amount_excl_tax=Decimal("943.40"),
            base_tax_amount=Decimal("56.60"),
            base_total_amount=Decimal("1000.00"),
            source_key="inv-batch1-test-1",
            journal_entry_id=orig_direct.id,
            created_by=1,
        )
        db.add_all([tx, inv])
        db.commit()

        reverse_journal_entry(
            db, entry_id=orig_direct.id, reversal_date=date(2026, 10, 20), reason="直接凭证红冲", actor=actor
        )
        db.refresh(tx)
        db.refresh(inv)
        assert tx.claim_status == "unclaimed"
        assert tx.journal_entry_id is None
        assert tx.accounting_mode is None
        assert tx.claimed_by is None
        assert inv.journal_entry_id is None
    finally:
        db.close()


def test_m27_auto_match_preview_rejects_unauthorized_role():
    non_finance = CurrentUser(id=99, username="sales_user", display_name="Sales", email="s@test.local", roles={"sales"}, ip_address="127.0.0.1")
    with pytest.raises(AppError) as exc_info:
        auto_match_preview(entity_id=1, db=None, user=non_finance)  # type: ignore[arg-type]
    assert exc_info.value.code == "FORBIDDEN"
    assert exc_info.value.status_code == 403

    finance_user = CurrentUser(id=2, username="fin", display_name="Finance", email="f@test.local", roles={"finance_clerk"}, ip_address="127.0.0.1")
    with patch("app.modules.projects.router.exhibition_auto_match.preview_exhibition_auto_match", return_value={"ok": True}) as mock_fn:
        out = auto_match_preview(entity_id=1, db=None, user=finance_user)  # type: ignore[arg-type]
    assert out == {"ok": True}
    mock_fn.assert_called_once()
