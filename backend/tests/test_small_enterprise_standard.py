from app.modules.ledger.account_codes import is_forbidden
from app.modules.ledger.models import JournalLine
from app.modules.ledger import books

def test_forbidden_accounts():
    for code in ("6001", "660302", "4103", "6401", "6051", "6602"):
        assert is_forbidden(code)
    for code in ("5001", "5603003", "3103", "4001", "3001"):
        assert not is_forbidden(code)

def test_book_join_uses_real_foreign_key():
    assert hasattr(JournalLine, "entry_id")
    assert not hasattr(JournalLine, "journal_id")
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.modules.ledger.models import AccountingPeriod, Account, JournalEntry, JournalLine
from app.modules.ledger.books import full_account_balance_sheet, financial_statements, closing_pnl_preview
from datetime import date

def test_books_with_posted_entries():
    engine = create_engine("sqlite://")
    for model in (AccountingPeriod, Account, JournalEntry, JournalLine):
        model.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            Account(id=1,code="1002",name="Bank",category="asset",normal_side="debit"),
            Account(id=2,code="5001",name="Revenue",category="revenue",normal_side="credit"),
            Account(id=3,code="3103",name="Profit",category="equity",normal_side="credit"),
            JournalEntry(id=1,entity_id=1,entry_no="TEST",entry_date=date(2026,1,2),period_ym="2026-01",description="Test",status="posted",created_by=1),
            JournalLine(id=1,entry_id=1,line_no=1,account_id=1,currency_code="CNY",base_debit=100,base_credit=0),
            JournalLine(id=2,entry_id=1,line_no=2,account_id=2,currency_code="CNY",base_debit=0,base_credit=100),
        ])
        db.flush()
        sheet=full_account_balance_sheet(db,1,"2026-01")
        assert sheet["totals"]["period_balanced"]
        assert financial_statements(db,1,"2026-01")
        assert closing_pnl_preview(db,1,"2026-01")

        db.add_all([
            JournalEntry(id=2,entity_id=1,entry_no="CLOSE",entry_date=date(2026,1,31),
                         period_ym="2026-01",description="Close",status="posted",
                         source_type="rule_bookkeep:close_pnl",created_by=1),
            JournalLine(id=3,entry_id=2,line_no=1,account_id=2,currency_code="CNY",base_debit=100,base_credit=0),
            JournalLine(id=4,entry_id=2,line_no=2,account_id=3,currency_code="CNY",base_debit=0,base_credit=100),
        ])
        db.flush()
        report = financial_statements(db,1,"2026-01")
        assert report["income_statement"]["revenue_period_total"] == "100.00"
        assert report["balance_sheet"]["balanced"]
        assert financial_statements(db,1,"2026-02")["income_statement"]["net_profit_ytd"] == "100.00"
