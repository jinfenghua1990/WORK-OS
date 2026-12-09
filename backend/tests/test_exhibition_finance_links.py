"""Real-finance linkage regression; isolated PostgreSQL test DB only."""
import secrets
from decimal import Decimal

from test_bank_tx_accounting_modes import (
    bank_client, _setup, _login, _import_bank_rows, _claim, _create_account, _journal,
)

BASE = "/api/v1/projects/exhibitions"


def test_funding_matches_posted_bank_without_duplicate_journal(bank_client):
    c, _ = bank_client
    token = secrets.token_hex(3).upper()
    ctx = _setup(c, token)
    eid = ctx["entity_id"]
    line = next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"]=="exhibition")
    project = c.post(BASE+"/projects",json={"entity_id":eid,"name":"投入核对 "+token})
    assert project.status_code==200,project.text
    pid=project.json()["id"]
    record=c.post(BASE+f"/projects/{pid}/fundings",json={"investor_name":"朋友A","committed_amount":"200000",
        "receipts":[{"amount":"80000","received_on":"2026-06-15"}]})
    assert record.status_code==200,record.text
    row=record.json()[0]
    assert Decimal(row["verified_amount"])==0
    fid=row["id"]
    account=_create_account(c,"EXL"+token,"项目投入测试负债",category="liability",normal_side="credit")
    revenue=_create_account(c,"EXR"+token,"收入对照",category="revenue",normal_side="credit")
    txs=_import_bank_rows(c,eid,token,[
        ("EX-"+token+"-1","A"+token,"收入","80000","投入","朋友A"),
        ("EX-"+token+"-2","A"+token,"收入","100","营业收入","朋友B"),
        ("EX-"+token+"-3","A"+token,"收入","130000","超出约定","朋友A"),
    ])
    ids=[txs["EX-"+token+"-"+str(i)]["id"] for i in range(1,4)]
    def link(tx, target=fid):
        return c.post(BASE+"/finance-links",json={"kind":"funding","target_id":target,"source_id":tx,"reason":"协议及流水核对"})
    assert link(ids[0]).status_code==409
    journal_ids=[]
    for tx,acc,amt in zip(ids,[account,revenue,account],["80000","100","130000"]):
        _login(c,"jinfenghua")
        r=_claim(c,tx,{"accounting_mode":"direct","business_line_id":line,
            "allocations":[{"account_id":acc,"amount":amt,"business_line_id":line}]})
        assert r.status_code==200,r.text
        body=r.json()
        _login(c,"limin")
        a=c.post(f"/api/v1/ledger/approvals/{body['approval_request_id']}/approve",json={"note":"复核"})
        assert a.status_code==200,a.text
        journal_ids.append(body["journal_entry_id"])
    _login(c,"jinfenghua")
    r=link(ids[0])
    assert r.status_code==200,r.text
    link_id=r.json()["id"]
    assert r.json()["accounts"][0]["code"]=="EXL"+token
    assert link(ids[0]).status_code==409
    assert link(ids[1]).json()["code"]=="FUNDING_ACCOUNT_INVALID"
    assert link(ids[2]).json()["code"]=="FUNDING_OVERFLOW"
    row=c.get(BASE+f"/projects/{pid}/fundings").json()[0]
    assert Decimal(row["received_amount"])==80000
    assert Decimal(row["verified_amount"])==80000  # not 160000
    assert Decimal(row["verified_outstanding"])==120000
    assert c.delete(BASE+f"/fundings/{fid}").status_code==409
    assert c.put(BASE+f"/fundings/{fid}",json={"committed_amount":"1"}).status_code==409
    # Existing accounting fact stays intact even when the business link is released.
    assert c.post(BASE+f"/finance-links/{link_id}/release",json={"reason":"核对更正"}).status_code==200
    assert Decimal(c.get(BASE+f"/projects/{pid}/fundings").json()[0]["verified_amount"])==0
    assert _journal(c,eid,journal_ids[0])["status"]=="posted"
    assert c.delete(BASE+f"/fundings/{fid}").status_code==409  # history retained


def test_expense_cannot_assert_reimbursed_manually(bank_client):
    c, _ = bank_client
    ctx=_setup(c,secrets.token_hex(3).upper())
    r=c.post(BASE+"/expenses",json={"entity_id":ctx["entity_id"],"amount":"100",
        "incurred_on":"2026-06-15","category":"travel","payer_type":"company",
        "reimbursement_status":"reimbursed","description":"假报销"})
    assert r.status_code==409,r.text
    assert r.json()["code"]=="USE_FINANCE_SETTLEMENT"
