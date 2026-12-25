from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as Obj
from unittest.mock import Mock

import pytest
import app.main
from app.core.errors import AppError
from app.modules.business_bridge import invoice_drafts as drafts, router as bridge
from app.modules.ledger import service
from app.modules.ledger.account_codes import VAT_INPUT, PAYABLE_SUPPLIER
from app.modules.treasury.models import OperatingExpense


@pytest.fixture
def case(monkeypatch):
    inv = Obj(id=1, entity_id=3, direction="input", currency_code="CNY", tax_status="non_deductible",
              is_red=False, amount_excl_tax=D("100"), tax_amount=D("13"), total_amount=D("113"),
              evidence_file_id=None, issue_date=date(2026, 12, 1), invoice_no="TEST", party_id=5, journal_entry_id=None)
    db = Mock()
    def account(i, code, category):
        return Obj(id=i, code=code, category=category, parent_code=None, requires_project=False)
    db.scalars.return_value.all.return_value = [account(1,"5602016","expense"),
        account(2,VAT_INPUT,"liability"),account(3,PAYABLE_SUPPLIER,"liability")]
    db.get.side_effect = lambda model, key: Obj(base_currency="CNY") if model is drafts.Entity else Obj(
        id=5, name="测试", entity_id=3, is_active=True, party_roles=["supplier"])
    db.scalar.return_value = None
    line = Obj(id=7, code="shared", name="公共")
    monkeypatch.setattr(bridge,"invoice",lambda *a,**kw:inv)
    monkeypatch.setattr(bridge,"guard",Mock())
    monkeypatch.setattr(bridge,"guard_reimbursement",Mock())
    monkeypatch.setattr(bridge,"version",lambda *a:1)
    monkeypatch.setattr(bridge,"active_line",lambda *a:line)
    monkeypatch.setattr(bridge,"allocations",lambda *a:[dict(id=2,business_line_id=7,net=D("100"),tax=D("13"))])
    return db, inv, line, drafts.DraftOptions(account_id=1,version=1)


@pytest.mark.parametrize("tax,expected", [("verified_deductible",[100,13,0]), ("non_deductible",[113,0])])
def test_preview_and_review(case,tax,expected,monkeypatch):
    monkeypatch.setattr(drafts, "create_payable", Mock())
    db,inv,_,opts=case
    inv.tax_status=tax
    payload=drafts.build(db,inv,opts)
    assert [x.orig_debit for x in payload.lines]==expected
    assert payload.lines[-1].orig_credit==113 and payload.entry_type=="manual"
    db.add.assert_not_called()
    entry=Obj(**payload.model_dump(), id=9,created_by=4,period_ym="2026-12")
    inv.journal_entry_id=9
    lines=[Obj(**x.model_dump(),line_no=i) for i,x in enumerate(payload.lines)]
    drafts.before_post(db,entry,lines,Obj(id=2))
    exp=db.add.call_args.args[0]
    assert isinstance(exp,OperatingExpense) and exp.amount==expected[0]
    inv.tax_status="pending"
    with pytest.raises(AppError):
        drafts.before_post(db,entry,lines,Obj(id=2))


def test_meeting_and_advance(case,monkeypatch):
    db,inv,line,opts=case
    line.code="exhibition"
    monkeypatch.setattr(bridge,"classifications",lambda *a:[dict(id=8,net=D("100"),tax=D("13"))])
    link=Obj(project_id=18,account_id=1,payer_type="company")
    db.scalar.side_effect=[None]*4+[link]+[None]*4+[link]
    assert all(x.project_id==18 for x in drafts.build(db,inv,opts).lines)
    link.payer_type="employee"
    with pytest.raises(AppError):
        drafts.build(db,inv,opts)


def test_preview_confirmation_and_retry(case,monkeypatch):
    db,inv,line,opts=case
    journal=Obj(id=2,entry_no="JE",entity_id=3,status="draft")
    create=Mock(return_value=journal)
    monkeypatch.setattr(service,"create_journal_entry",create)
    preview=bridge.invoice_expense_draft(1,opts,db,None)["preview"]
    opts.confirm=True
    with pytest.raises(AppError):
        bridge.invoice_expense_draft(1,opts,db,None)
    create.assert_not_called()
    opts.preview=preview
    bridge.invoice_expense_draft(1,opts,db,None)
    assert inv.journal_entry_id==2
    db.get.side_effect=None
    db.get.return_value=journal
    assert bridge.invoice_expense_draft(1,opts,db,None)["entry"]=="JE"
    assert create.call_count==1 and not create.call_args.kwargs["auto_post"]


def test_coffee_never_creates_entry(case,monkeypatch):
    db,inv,line,opts=case
    line.code="coffee"
    monkeypatch.setattr(drafts,"coffee_entries",lambda *a:["JE"])
    assert bridge.invoice_expense_draft(1,opts,db,None)=={"coffee":["JE"]}
    db.commit.assert_not_called()


@pytest.mark.parametrize("change", [
    dict(is_red=True), dict(tax_status="void"), dict(currency_code="USD"),
    dict(total_amount=D(112)), dict(direction="output"), dict(tax_status="pending"),
])
def test_invalid_invoice(case,change):
    db,inv,_,opts=case
    vars(inv).update(change)
    with pytest.raises(AppError):
        drafts.build(db,inv,opts)
    db.add.assert_not_called()


def test_previous_expense_blocks_draft(case):
    db,inv,_,opts=case
    db.scalar.side_effect=[None, 17]
    with pytest.raises(AppError,match="经营费用"):
        drafts.build(db,inv,opts)


def test_zero_tax_pending(case):
    db,inv,_,opts=case
    inv.tax_amount=D(0)
    inv.total_amount=D(100)
    inv.tax_status="pending"
    assert drafts.amounts(inv)==(D(100),D(0))
