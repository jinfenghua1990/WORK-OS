from datetime import date
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

import app.main
from app.core.database import Base
from app.core.errors import AppError
from app.modules.business_bridge import router as bridge
from app.modules.business_bridge.invoice_drafts import DraftOptions
from app.modules.coffee.models import GoodsReceipt, GoodsReceiptLine, CoffeePurchaseFinanceLink, PurchaseSource
from app.modules.foundation.models import Currency, Entity, BusinessLine, Party
from app.modules.ledger import service
from app.modules.ledger.models import Account, AccountingPeriod, JournalEntry, SubledgerItem, ApprovalRequest
from app.modules.treasury.models import BankAccount, BankTransaction, Invoice, InvoiceSubledgerLink, OperatingExpense
from app.modules.projects.models import ExhibitionInvoiceLink

DAY = date(2026,10,2)
maker = Obj(id=1,username="maker",ip_address=None,roles={"finance_clerk"})
reviewer = Obj(id=2,username="reviewer",ip_address=None,roles={"finance_approver"})


@pytest.fixture
def db(monkeypatch):
    # Isolated ORM harness: emulate PostgreSQL column types without touching configured databases.
    engine = create_engine("sqlite://")
    monkeypatch.setattr(bridge, "lock_invoice_families", lambda *args: None)
    with Session(engine,autoflush=False,expire_on_commit=False) as session:
        for table in Base.metadata.tables.values():
            cols=[]
            for c in table.columns:
                typ = c.type._type_affinity.__name__
                sqltype = {"Integer":"INTEGER","Numeric":"NUMERIC","Boolean":"INTEGER"}.get(typ,"TEXT")
                if c.name=="id" and c.primary_key:
                    sqltype="INTEGER PRIMARY KEY"
                cols.append(f'"{c.name}" {sqltype}')
            session.execute(text(f'CREATE TABLE "{table.name}" ({",".join(cols)})'))
        session.execute(text("CREATE UNIQUE INDEX uq_biz_claim_active ON biz_invoice_classifications(allocation_id) WHERE active"))
        yield session


def seed(db,code):
    db.add_all([Entity(id=1,base_currency="CNY"), Currency(code="CNY",minor_unit=2),
        BusinessLine(id=1,name=code,code=code,is_active=True),
        Party(id=1,entity_id=1,name="测试供应商",party_roles=["supplier"],is_active=True),
        AccountingPeriod(id=1,entity_id=1,period_ym="2026-10",status="open"),
        Invoice(id=1,entity_id=1,issue_date=DAY,period_ym="2026-10",invoice_no="T1",direction="input",
            currency_code="CNY",amount_excl_tax=D(100),tax_amount=D(13),total_amount=D(113),
            party_id=1,tax_status="verified_deductible",is_red=False),
        BankAccount(id=1,entity_id=1,gl_account_id=4,currency_code="CNY")])
    for i,(acc,cat) in enumerate([("5602016","expense"),("2202","liability"),("222100101","liability"),
                                  ("1002","asset"),("1405","asset"),("1403","asset")],1):
        db.add(Account(id=i,name=acc,code=acc,category=cat,is_active=True))
    for i,amount in enumerate([40,73,114],1):
        db.add(BankTransaction(id=i,entity_id=1,tx_date=DAY,period_ym="2026-10",bank_account_id=1,
            direction="out",source_key=f"B{i}",counterparty_raw="测试供应商",amount=D(amount),
            currency_code="CNY",claim_status="unclaimed"))
    db.execute(bridge.alloc.insert().values(id=1,invoice_id=1,business_line_id=1,net=100,tax=13,active=True))
    if code=="coffee":
        db.add_all([PurchaseSource(id=1,entity_id=1,currency_code="CNY"),
            CoffeePurchaseFinanceLink(id=1,entity_id=1,target_id=1,link_kind="invoice",status="active",
                                      linked_amount=D(113),purchase_source_id=1),
            GoodsReceipt(id=1,entity_id=1,receipt_no="R1",purchase_source_id=1,period_ym="2026-10",status="posted"),
            GoodsReceiptLine(id=1,receipt_id=1,line_cost_total=D(100),inventory_type_snapshot="finished")])
    if code=="exhibition":
        db.execute(bridge.classify.insert().values(id=1,allocation_id=1,net=100,tax=13,active=True))
        db.add(ExhibitionInvoiceLink(id=1,claim_id=1,project_id=10,account_id=1,payer_type="company"))
    db.commit()


@pytest.mark.parametrize("code",["shared","exhibition","coffee"])
def test_invoice_to_bank(db,code):
    seed(db,code)
    opts=DraftOptions(version=0,party_id=1,account_id=None if code=="coffee" else 1,prepare_purchase=code=="coffee")
    opts.preview=bridge.invoice_expense_draft(1,opts,db,maker)["preview"]
    opts.confirm=True
    bridge.invoice_expense_draft(1,opts,db,maker)
    assert db.scalar(select(SubledgerItem.id)) is None
    journal=db.scalar(select(JournalEntry))
    req=service.submit_journal_for_approval(db,journal.id,"复核",maker)
    service.approve_request(db,req.id,"同意",reviewer)
    db.expire_all()
    item=db.scalars(select(SubledgerItem)).one()
    assert item.orig_amount==113 and item.journal_entry_id==journal.id
    assert db.scalars(select(InvoiceSubledgerLink)).one().linked_amount==113
    assert len(db.scalars(select(OperatingExpense)).all())==int(code=="shared")
    if code=="coffee":
        assert db.get(GoodsReceipt,1).subledger_item_id==item.id
    ap=bridge.invoice_expense_draft(1,opts,db,maker)["payable"]
    assert {t["id"] for t in ap["candidates"]}=={1,2}
    for tx_id,balance in [(1,73),(2,0)]:
        bridge.request_invoice_settlement(1,tx_id,db,maker)
        req=db.scalars(select(ApprovalRequest).where(ApprovalRequest.status=="pending")).one()
        service.approve_request(db,req.id,"同意",reviewer)
        db.expire_all()
        assert item.orig_amount-item.settled_orig_amount==balance
        assert db.get(BankTransaction,tx_id).claim_status=="claimed_subledger"
    assert item.status=="settled"
    assert len(db.scalars(select(JournalEntry)).all())==3


def draft(db, code):
    seed(db,code)
    options = DraftOptions(version=0, account_id=None if code=="coffee" else 1, prepare_purchase=True)
    options.preview = bridge.invoice_expense_draft(1, options, db, maker)["preview"]
    options.confirm = True
    bridge.invoice_expense_draft(1, options, db, maker)
    return db.scalars(select(JournalEntry)).one()


def test_release_receipt_on_delete(db):
    entry = draft(db,"coffee")
    service.delete_draft_journal_entry(db,entry.id,maker)
    db.expire_all()
    assert db.get(GoodsReceipt,1).journal_entry_id is None
    assert db.get(Invoice,1).journal_entry_id is None
    assert db.scalar(select(SubledgerItem.id)) is None


def test_cost_change_stops_review(db):
    entry = draft(db,"coffee")
    req = service.submit_journal_for_approval(db,entry.id,"复核",maker)
    db.get(GoodsReceiptLine,1).line_cost_total = D(98)
    db.commit()
    with pytest.raises(AppError, match="入库成本"):
        service.approve_request(db,req.id,"同意",reviewer)
    db.rollback()
    assert entry.status == "draft"
    assert db.scalar(select(SubledgerItem.id)) is None


def test_duplicate_and_reject(db):
    entry = draft(db,"exhibition")
    req = service.submit_journal_for_approval(db,entry.id,"复核",maker)
    service.approve_request(db,req.id,"同意",reviewer)
    bridge.request_invoice_settlement(1,1,db,maker)
    db.expire_all()
    assert db.get(BankTransaction,1).project_id == 10
    with pytest.raises(AppError):
        bridge.request_invoice_settlement(1,1,db,maker)
    db.rollback()
    req=db.scalars(select(ApprovalRequest).where(ApprovalRequest.status=="pending")).one()
    service.reject_request(db,req.id,"退回",reviewer)
    db.expire_all()
    tx=db.get(BankTransaction,1)
    assert (tx.claim_status,tx.project_id,tx.business_line_id,tx.party_id)==("unclaimed",None,None,None)
    assert db.scalars(select(SubledgerItem)).one().settled_orig_amount==0


def test_rollback_on_link_failure(db,monkeypatch):
    from app.modules.treasury import service as treasury
    entry = draft(db,"shared")
    req = service.submit_journal_for_approval(db,entry.id,"复核",maker)
    def reject(*args,**kwargs):
        raise AppError("FAIL","关联失败",status_code=409)
    monkeypatch.setattr(treasury,"link_invoice_to_subledger",reject)
    with pytest.raises(AppError, match="关联失败"):
        service.approve_request(db,req.id,"同意",reviewer)
    db.rollback()
    assert entry.status=="draft"
    assert db.scalar(select(SubledgerItem.id)) is None
    assert db.scalar(select(OperatingExpense.id)) is None


from app.modules.business_bridge import invoice_batch as batch
from app.modules.treasury.models import InvoiceLine


@pytest.mark.parametrize("mode", ["supplier","cash","employee","bank","other","delete"])
def test_batch_flow(db,mode):
    seed(db,"shared")
    db.add_all([Account(id=7,code="1001",name="现金",category="asset",is_active=True),
        Account(id=8,code="5602004",name="办公",category="expense",is_active=True),
        Account(id=9,code="2241001",name="其他应付款-测试",category="liability",is_active=True),
        Party(id=2,name="测试",entity_id=1,is_active=True,party_roles=["supplier" if mode=="other" else "employee"])])
    for n in (1,2):
        db.add(InvoiceLine(invoice_id=1,line_no=n,item_name=str(n),amount_excl_tax=D(50),tax_amount=D("6.5"),total_amount=D("56.5")))
    db.add(Invoice(id=2,entity_id=1,issue_date=DAY,period_ym="2026-10",invoice_no="T2",direction="input",
            currency_code="CNY",amount_excl_tax=D(100),tax_amount=D(13),total_amount=D(113),
            party_id=1,tax_status="verified_deductible",is_red=False))
    db.execute(bridge.alloc.insert().values(id=2,invoice_id=2,business_line_id=1,net=100,tax=13,active=True))
    db.commit()
    req=batch.Batch(rows=[dict(id=1,version=0,detail={1:1,2:8},mode="bank" if mode=="delete" else mode,tx_id=1,creditor=2),
                          dict(id=2,version=0,account_id=1)])
    req.preview=batch.draft(db,req,maker)["preview"]
    assert D(req.preview["journal"]["lines"][0]["orig_debit"])==150
    batch.draft(db,req,maker)
    journal=db.scalar(select(JournalEntry))
    if mode=="delete":
        service.delete_draft_journal_entry(db,journal.id,maker)
        assert not db.get(BankTransaction,1).journal_entry_id
        assert all(not i.journal_entry_id for i in db.scalars(select(Invoice)))
        return
    approval=service.submit_journal_for_approval(db,journal.id,"复核",maker)
    service.approve_request(db,approval.id,"同意",reviewer)
    assert len(db.scalars(select(OperatingExpense)).all())==3
    assert journal.total_base_credit==226
    assert sum(i.orig_amount for i in db.scalars(select(SubledgerItem)))=={"cash":113,"bank":186}.get(mode,226)
    if mode=="bank":
        assert db.get(BankTransaction,1).claim_status=="claimed_direct"
        bridge.request_invoice_settlement(1,2,db,maker)


def test_mixed_stock_batch(db):
    seed(db,"coffee")
    db.get(GoodsReceiptLine,1).line_cost_total=D(80)
    db.add(GoodsReceiptLine(id=2,receipt_id=1,line_cost_total=D(20),inventory_type_snapshot="consumable"))
    db.commit()
    req=batch.Batch(rows=[dict(id=1,version=0)])
    req.preview=batch.draft(db,req,maker)["preview"]
    assert {x["account_id"]:D(x["orig_debit"]) for x in req.preview["journal"]["lines"]}=={5:80,6:20,3:13,2:0}
    batch.draft(db,req,maker)
    approval=service.submit_journal_for_approval(db,db.scalar(select(JournalEntry.id)),"复核",maker)
    service.approve_request(db,approval.id,"同意",reviewer)
    assert db.get(GoodsReceipt,1).subledger_item_id


def test_stale_batch(db):
    seed(db,"shared")
    req=batch.Batch(rows=[dict(id=1,version=0,account_id=1)])
    req.preview=batch.draft(db,req,maker)["preview"]
    req.preview["sources"][0]["number"]="changed"
    with pytest.raises(AppError):
        batch.draft(db,req,maker)
    with pytest.raises(AppError):
        batch.draft(db,batch.Batch(rows=req.rows*2),maker)
    assert not db.scalar(select(JournalEntry.id))


def approve_batch(db, actor=maker, **options):
    request = batch.Batch(rows=[dict(id=1,version=0,**options)])
    request.preview = batch.draft(db, request, actor)["preview"]
    batch.draft(db, request, actor)
    approval = service.submit_journal_for_approval(db, db.scalar(select(JournalEntry.id)), "复核", maker)
    service.approve_request(db, approval.id, "同意", reviewer)
    db.expire_all()
    return db.scalars(select(SubledgerItem)).one()


@pytest.mark.parametrize("mixed", [False, True])
def test_multiple_exhibition_projects(db,mixed):
    seed(db,"exhibition")
    if mixed:
        db.add(BusinessLine(id=2,code="shared",name="公共",is_active=True))
        db.execute(bridge.alloc.update().values(net=80,tax=D("10.40")))
        db.execute(bridge.alloc.insert().values(id=2,invoice_id=1,business_line_id=2,net=20,tax=D("2.60"),active=True))
    from app.modules.projects.models import ExhibitionProject
    for i in (10,11):
        db.add(ExhibitionProject(id=i,entity_id=1,business_line_id=1,status="active",project_no=str(i),name=str(i)))
    if mixed:
        db.execute(bridge.classify.update().values(net=80,tax=D("10.40")))
    db.commit()
    owner=Obj(**{**vars(maker),"roles":{"owner"}})
    shares=[dict(project=10,net="40",tax="5.20"),dict(project=11,net="40" if mixed else "60",
                                                      tax="5.20" if mixed else "7.80")]
    item = approve_batch(db,actor=owner,account_id=1,mode="bank",tx_id=1,shares=shares)
    from app.modules.ledger.models import JournalLine
    assert {l.project_id:l.orig_debit for l in db.scalars(select(JournalLine))
            if l.account_id==1 and l.project_id} == {10:40,11:40 if mixed else 60}
    assert item.orig_amount == 73
    assert item.business_line_id == (None if mixed else 1)
    tx=db.get(BankTransaction,1)
    assert tx.project_id is None and tx.business_line_id==item.business_line_id
    assert db.scalar(select(JournalEntry)).total_base_debit == 113
    if mixed:
        assert db.scalars(select(OperatingExpense)).one().amount == 20
    bridge.request_invoice_settlement(1,2,db,maker)
    approval=db.scalars(select(ApprovalRequest).where(ApprovalRequest.status=="pending")).one()
    service.approve_request(db,approval.id,"同意",reviewer)
    assert db.get(BankTransaction,2).project_id is None
    assert item.status=="settled"


@pytest.mark.parametrize("separate", [False,True])
def test_multiple_receipts(db,separate):
    seed(db,"coffee")
    db.get(GoodsReceiptLine,1).line_cost_total=D(60)
    if separate:
        db.get(CoffeePurchaseFinanceLink,1).linked_amount=D("67.8")
        db.add(PurchaseSource(id=2,entity_id=1,currency_code="CNY"))
        db.add(CoffeePurchaseFinanceLink(id=2,entity_id=1,target_id=1,link_kind="invoice",status="active",
                                      linked_amount=D("45.2"),purchase_source_id=2))
    db.add(GoodsReceipt(id=2,entity_id=1,receipt_no="R2",purchase_source_id=2 if separate else 1,
                        period_ym="2026-10",status="posted"))
    db.add(GoodsReceiptLine(id=2,receipt_id=2,line_cost_total=D(40),inventory_type_snapshot="consumable"))
    db.commit()
    item=approve_batch(db)
    assert item.orig_amount==113
    assert all(r.journal_entry_id==item.journal_entry_id and r.subledger_item_id==item.id
               for r in db.scalars(select(GoodsReceipt)))


@pytest.mark.parametrize("reason",["role","amount","closed","duplicate"])
def test_reject_project_split(db,reason):
    from app.modules.projects.models import ExhibitionProject
    seed(db,"exhibition")
    for i in (10,11):
        db.add(ExhibitionProject(id=i,entity_id=1,business_line_id=1,
            status="archived" if reason=="closed" and i==11 else "active",project_no=str(i),name=str(i)))
    db.commit()
    actor=maker if reason=="role" else Obj(**{**vars(maker),"roles":{"owner"}})
    shares=[dict(project=10,net="40",tax="5.20"),
            dict(project=10 if reason=="duplicate" else 11,net="60",tax="7.81" if reason=="amount" else "7.80")]
    with pytest.raises(AppError):
        batch.draft(db,batch.Batch(rows=[dict(id=1,version=0,shares=shares)]),actor)
    assert not db.scalar(select(JournalEntry.id))


def test_duplicate_bank_across_invoices(db):
    seed(db,"shared")
    db.add(Invoice(id=2,entity_id=1,issue_date=DAY,period_ym="2026-10",invoice_no="T2",direction="input",
        currency_code="CNY",amount_excl_tax=D(100),tax_amount=D(13),total_amount=D(113),
        party_id=1,tax_status="verified_deductible",is_red=False))
    db.execute(bridge.alloc.insert().values(id=2,invoice_id=2,business_line_id=1,net=100,tax=13,active=True))
    db.commit()
    with pytest.raises(AppError,match="同一笔流水"):
        batch.draft(db,batch.Batch(rows=[dict(id=i,version=0,account_id=1,mode="bank",tx_id=1)
                                         for i in (1,2)]),maker)
    assert db.get(BankTransaction,1).claim_status=="unclaimed"

def test_linked_coffee_purchase_cannot_be_expensed(db):
    seed(db, "coffee")
    options = DraftOptions(version=0, account_id=1, prepare_purchase=True)
    with pytest.raises(AppError, match="发票已关联咖啡采购"):
        bridge.invoice_expense_draft(1, options, db, maker)
    assert db.scalar(select(JournalEntry.id)) is None


def test_imported_close_requires_posted_profit_and_loss_lines(db):
    from app.modules.ledger.models import JournalLine
    from app.modules.ledger.close_readiness import _closing_entry

    seed(db, "shared")
    entry = JournalEntry(id=42, entity_id=1, period_ym="2026-09",
                         source_type="lemon_backfill:closing_equity", status="posted")
    db.add_all([entry, Account(id=42, code="3103", category="equity", name="本年利润"),
                JournalLine(id=41, entry_id=42, account_id=42, base_debit=100, base_credit=0)])
    other = JournalLine(id=42, entry_id=42, account_id=2, base_credit=100, base_debit=0)
    db.add(other)
    db.flush()
    query = _closing_entry(1, "2026-09")
    assert db.scalar(query) is None
    other.account_id = 1
    db.flush()
    assert db.scalar(query) == 42
    assert db.scalar(_closing_entry(2, "2026-09")) is None
    assert db.scalar(_closing_entry(1, "2026-10")) is None
    entry.status = "reversed"
    db.flush()
    assert db.scalar(query) is None
