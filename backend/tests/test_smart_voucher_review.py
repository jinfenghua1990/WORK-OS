from decimal import Decimal
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.main
from app.core.errors import AppError
from app.modules.ledger import service
from app.modules.ledger.models import Account, JournalEntry
from app.modules.ledger.smart_vouchers import generate_smart_vouchers, preview_smart_vouchers, validate_smart_draft


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    for model in (Account, JournalEntry):
        model.__table__.create(engine)
    with Session(engine) as session:
        for i, code in enumerate(("1002", "2241", "1405", "2202", "1122", "5001"), 1):
            session.add(Account(id=i, code=code, name=code, category="asset", normal_side="debit"))
        for sql in (
            "create table bank_transactions(id,entity_id,tx_date,direction,amount,currency_code,claim_status,journal_entry_id,subledger_settlement_id)",
            """insert into bank_transactions values
            (1,1,'2026-10-01','in',10,'CNY','unclaimed',null,null),
            (2,1,'2026-10-31','out',5,'CNY','unclaimed',null,null),
            (3,1,'2026-10-02','out',8,'CNY','claimed_direct',4,null),
            (4,1,'2026-10-02','in',9,'CNY','pending_approval',null,null),
            (5,2,'2026-10-02','in',10,'CNY','unclaimed',null,null),
            (6,1,'2026-10-02','in',11,'CNY','unclaimed',8,null),
            (7,1,'2026-10-02','in',12,'CNY','unclaimed',null,7)""",
            "create table goods_receipts(id,entity_id,period_ym,status,journal_entry_id,subledger_item_id)",
            """insert into goods_receipts values
            (1,1,'2026-10','posted',null,null),(2,1,'2026-10','posted',9,null),
            (3,1,'2026-10','posted',null,8),(4,1,'2026-10','draft',null,null)""",
            "create table goods_receipt_lines(receipt_id,line_cost_total)",
            "insert into goods_receipt_lines values (1,4),(1,9),(2,20),(3,30),(4,40)",
            "create table sales_order_ledger(id,entity_id,order_date,dispatch_status,order_status,total_sales_amount)",
            """insert into sales_order_ledger values
            (1,1,'2026-10-01','pending','待核对',900),(2,1,'2026-10-02','error','已完成',60),
            (3,1,'2026-10-03','dispatched','已完成',45),(4,1,'2026-10-04','skipped_cancelled','已取消',50)""",
        ):
            session.execute(text(sql))
        session.commit()
        yield session


def test_preview_filters(db):
    rows = preview_smart_vouchers(db, 1, "2026-10")["candidates"]
    assert [(r["kind"], r["source_count"], r["amount"]) for r in rows] == [
        ("sales",1,"45.00"),("purchase",1,"13.00"),("bank",2,"15.00")]
    for row in rows:
        assert sum(Decimal(x["debit"])-Decimal(x["credit"]) for x in row["lines"]) == 0


def test_bank_changed_before_approval(db):
    entry = Obj(source_type="smart_bank", entity_id=1, period_ym="2026-10")
    row = preview_smart_vouchers(db, 1, "2026-10", "bank")["candidates"][0]
    lines = [Obj(line_no=i, account_id=x["account_id"], base_debit=Decimal(x["debit"]),
                 base_credit=Decimal(x["credit"])) for i,x in enumerate(row["lines"])]
    validate_smart_draft(db, entry, lines)
    db.execute(text("update bank_transactions set claim_status='claimed_direct' where id=1"))
    with pytest.raises(AppError):
        validate_smart_draft(db, entry, lines)


def test_smart_drafts_require_review(db, monkeypatch):
    create = Mock(return_value=Obj(id=1,entry_no="JE"))
    monkeypatch.setattr(service,"create_journal_entry",create)
    result = generate_smart_vouchers(db, 1, "2026-10", "all", Obj(id=1))
    assert len(result["created"]) == 3
    for call in create.call_args_list:
        assert call.args[1].entry_type == "manual"
        assert call.kwargs == {"auto_post":False,"commit":False}


def test_creator_cannot_review_others_submission():
    db = Mock()
    request = Obj(status="pending", requested_by=2, approval_type="manual_journal", target_id="3")
    db.execute.return_value.scalar_one_or_none.side_effect = [request,Obj(created_by=1)]
    with pytest.raises(AppError, match="制单人"):
        service.approve_request(db,4,"",Obj(id=1))
    db.commit.assert_not_called()
