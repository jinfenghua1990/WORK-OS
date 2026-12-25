"""Isolated regression tests for Batch 5: M-2 (closing P&L), M-1 (no nested commit), M-3 (cross-entity dimensions)."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import BigInteger, create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import AuditLog, Currency, Entity, Party
from app.modules.ledger import books, service as ledger_service
from app.modules.ledger.router import create_close_pnl_voucher
from app.modules.ledger.models import (
    Account,
    AccountingPeriod,
    ApprovalRequest,
    JournalEntry,
    JournalLine,
)
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
from app.modules.projects.models import ExhibitionProject


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_sqlite(_type, _compiler, **_kw):
    return "INTEGER"


def _make_session():
    engine = create_engine("sqlite:///:memory:")
    for tbl in (
        Entity.__table__,
        Currency.__table__,
        Party.__table__,
        AuditLog.__table__,
        Account.__table__,
        AccountingPeriod.__table__,
        ApprovalRequest.__table__,
        JournalEntry.__table__,
        JournalLine.__table__,
        ExhibitionProject.__table__,
    ):
        tbl.create(bind=engine, checkfirst=True)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def _actor() -> CurrentUser:
    return CurrentUser(
        id=1,
        username="fin",
        display_name="Finance",
        email="fin@test.local",
        roles={"finance_approver"},
        ip_address="127.0.0.1",
    )


def _seed(db):
    db.add_all([
        Entity(id=1, code="E1", name="主体一", base_currency="CNY"),
        Entity(id=2, code="E2", name="主体二", base_currency="CNY"),
        Currency(code="CNY", name="人民币", symbol="¥", minor_unit=2, is_active=True),
        Account(id=10, code="1002", name="银行存款", category="asset", normal_side="debit"),
        Account(id=20, code="5001", name="主营业务收入", category="revenue", normal_side="credit"),
        Account(id=21, code="5602", name="管理费用", category="expense", normal_side="debit"),
        Account(id=30, code="3103", name="本年利润", category="equity", normal_side="credit"),
        AccountingPeriod(id=1, entity_id=1, period_ym="2026-10", status="open"),
    ])
    db.commit()


def test_m2_closing_pnl_handles_negative_balances_and_creates_valid_draft():
    db = _make_session()
    try:
        _seed(db)
        # Net debit on revenue (e.g. sales return 200) and net credit on expense (e.g. refund 50)
        je = JournalEntry(
            entry_no="JV-202610-001",
            entity_id=1,
            entry_date=date(2026, 10, 15),
            period_ym="2026-10",
            entry_type="manual",
            description="退货及费用冲回",
            source_type="manual",
            status="posted",
            total_base_debit=Decimal("200.00"),
            total_base_credit=Decimal("200.00"),
            created_by=1,
            posted_by=1,
        )
        db.add(je)
        db.flush()
        db.add_all([
            JournalLine(
                entry_id=je.id, line_no=1, account_id=20, memo="销售退回",
                currency_code="CNY", orig_debit=Decimal("200.00"), orig_credit=Decimal("0.00"),
                exchange_rate=Decimal("1"), base_debit=Decimal("200.00"), base_credit=Decimal("0.00"),
            ),
            JournalLine(
                entry_id=je.id, line_no=2, account_id=21, memo="费用返还",
                currency_code="CNY", orig_debit=Decimal("0.00"), orig_credit=Decimal("50.00"),
                exchange_rate=Decimal("1"), base_debit=Decimal("0.00"), base_credit=Decimal("50.00"),
            ),
            JournalLine(
                entry_id=je.id, line_no=3, account_id=10, memo="退款净额",
                currency_code="CNY", orig_debit=Decimal("0.00"), orig_credit=Decimal("150.00"),
                exchange_rate=Decimal("1"), base_debit=Decimal("0.00"), base_credit=Decimal("150.00"),
            ),
        ])
        db.commit()

        plan = books.closing_pnl_preview(db, 1, "2026-10")
        assert plan["can_close"] is True
        assert plan["revenue_total"] == "-200.00"
        assert plan["expense_total"] == "-50.00"
        assert plan["net_profit"] == "-150.00"
        tot_dr = sum(Decimal(ln["debit"]) for ln in plan["lines"])
        tot_cr = sum(Decimal(ln["credit"]) for ln in plan["lines"])
        assert tot_dr == tot_cr == Decimal("200.00")

        # Router endpoint must succeed (entry_type="auto" passes schema & DB CHECK)
        created = create_close_pnl_voucher(entity_id=1, period_ym="2026-10", actor=_actor(), db=db)
        assert created["status"] == "draft"
        assert created["net_profit"] == "-150.00"
    finally:
        db.close()


def test_m1_delete_draft_with_commit_false_respects_outer_rollback():
    db = _make_session()
    try:
        _seed(db)
        draft = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=1,
                entry_date=date(2026, 10, 15),
                entry_type="manual",
                description="待驳回草稿",
                lines=[
                    JournalLineIn(account_id=10, memo="借", currency_code="CNY", orig_debit="100.00", orig_credit="0.00"),
                    JournalLineIn(account_id=20, memo="贷", currency_code="CNY", orig_debit="0.00", orig_credit="100.00"),
                ],
            ),
            _actor(),
            auto_post=False,
        )
        draft_id = draft.id

        # Delete with commit=False, then simulate an outer error & rollback
        ledger_service.delete_draft_journal_entry(db, draft_id, _actor(), commit=False)
        db.rollback()

        # Draft must still exist because no premature nested commit occurred
        assert db.get(JournalEntry, draft_id) is not None
    finally:
        db.close()


def test_m3_rejects_cross_entity_project_on_journal_line():
    db = _make_session()
    try:
        _seed(db)
        other_proj = ExhibitionProject(id=99, entity_id=2, business_line_id=1, project_no="PRJ-E2", name="主体二项目", created_by=1)
        db.add(other_proj)
        db.commit()

        with pytest.raises(AppError) as exc_info:
            ledger_service.create_journal_entry(
                db,
                JournalEntryCreateRequest(
                    entity_id=1,
                    entry_date=date(2026, 10, 15),
                    entry_type="manual",
                    description="跨主体项目测试",
                    lines=[
                        JournalLineIn(
                            account_id=10, project_id=99, memo="借",
                            currency_code="CNY", orig_debit="100.00", orig_credit="0.00",
                        ),
                        JournalLineIn(
                            account_id=20, memo="贷",
                            currency_code="CNY", orig_debit="0.00", orig_credit="100.00",
                        ),
                    ],
                ),
                _actor(),
                auto_post=False,
            )
        assert exc_info.value.code == "PROJECT_ENTITY_MISMATCH"
        assert exc_info.value.status_code == 409
    finally:
        db.close()
