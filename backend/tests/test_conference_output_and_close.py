"""Meeting output invoices use their own pool; ordinary closure cannot bypass finance."""
from decimal import Decimal
import secrets

from test_stage2_l2 import stage2_client, _login
from test_project_invoice_claim import _setup, _allocate, _invoice
from test_exhibition_projects import _contract_party

P="/api/v1/projects/exhibitions"
B="/api/v1/business-bridge"


def test_output_invoice_claim_into_income_contract(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,_=_setup(c,token)
    line=lines["exhibition"]
    meeting=c.post(P+"/projects",json={"entity_id":eid,"name":"会务开票 "+token}).json()
    pid=meeting["id"]
    income=c.post(P+f"/projects/{pid}/contracts",json={"name":"会议收入","direction":"income","gross_amount":"113","status":"signed","party_id":_contract_party(c,eid)})
    assert income.status_code==200,income.text
    contract=income.json()[0]["id"]
    output=c.post("/api/v1/treasury/invoices/output",json={"entity_id":eid,"invoice_no":"OUT"+token,
        "issue_date":"2026-12-08","counterparty_name":"会议委托方",
        "lines":[{"item_name":"会议服务","amount_excl_tax":"100","tax_amount":"13","tax_rate":"0.13"}]})
    assert output.status_code in (200,201),output.text
    iid=output.json()["id"]
    r=_allocate(c,iid,[{"business_line_id":line,"net":"100","tax":"13"}])
    assert r["claim_status"]=="available"
    aid=r["allocations"][0]["id"]
    q={"entity_id":eid,"business_line_id":line,"claim":"unclaimed"}
    assert all(x["id"]!=aid for x in c.get(B+"/project/inbox",params=q).json())
    assert any(x["id"]==aid for x in c.get(B+"/project/inbox",params={**q,"direction":"output"}).json())
    assert c.get(P+f"/invoice-pool/{aid}/preview").status_code==200
    claim=c.post(B+"/project/claims",json={"entity_id":eid,"business_line_id":line,
        "target_id":meeting["target_id"],"allocation_ids":[aid],"reason":"收入发票归入会议"})
    assert claim.status_code==200,claim.text
    cid=claim.json()["invoices"][0]["claim_id"]
    assert c.get(B+f"/finance/invoices/{iid}").json()["claim_status"]=="claimed"
    assert c.put(P+f"/projects/{pid}/invoices/{cid}",json={"contract_id":contract}).status_code==200
    r=c.get(P+f"/projects/{pid}/operating-report").json()
    assert Decimal(r["reconciliation"]["contracts"][0]["invoice_gross"])==113
    assert c.get(P+f"/projects/{pid}/invoice-preview/{cid}").status_code==200
    assert c.get(P+f"/invoice-pool/{aid}/preview").status_code==404
    archive=B+"/project/archive"
    params={**q,"target_id":meeting["target_id"]}
    assert c.get(archive,params={**params,"direction":"input"}).json()["count"]==0
    assert c.get(archive,params={**params,"direction":"output"}).json()["count"]==1
    release=B+f"/project/allocations/{aid}/release"
    release_body={"entity_id":eid,"business_line_id":line,"target_id":meeting["target_id"],"reason":"更正归属"}
    rejected=c.post(release,json=release_body)
    assert rejected.status_code==409 and rejected.json()["code"]=="CONTRACT_REFERENCE_IN_USE"
    assert c.delete(P+f"/projects/{pid}/invoices/{cid}").status_code==200
    assert c.post(release,json=release_body).status_code==200
    assert any(x["id"]==aid for x in c.get(B+"/project/inbox",params={**q,"direction":"output"}).json())


def test_ordinary_closure_requires_financial_checks(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,_=_setup(c,token)
    closed=c.post(P+"/projects",json={"entity_id":eid,"name":"禁止直建结清","status":"settled"})
    assert closed.status_code==422,closed.text
    meeting=c.post(P+"/projects",json={"entity_id":eid,"name":"会务结项 "+token}).json()
    pid=meeting["id"]
    path=P+f"/projects/{pid}"
    assert c.put(path,json={"status":"archived"}).status_code==409
    contract=c.post(path+"/contracts",json={"name":"会议收入","direction":"income","gross_amount":"113","status":"signed","party_id":_contract_party(c,eid)})
    assert contract.status_code==200,contract.text
    assert c.put(path,json={"status":"settled"}).json()["code"]=="USE_PROJECT_SETTLEMENT"
    close=path+"/settlement/confirm"
    rejected=c.post(close,json={"reason":"不能绕过总账","accept_remaining":True})
    assert rejected.status_code==409 and rejected.json()["code"]=="PROJECT_PROFIT_UNCONFIRMED"
    assert c.get(path).json()["status"]!="settled"
    assert c.put(path,json={"status":"cancelled"}).status_code==409

    # Even if contract gaps are explicitly accepted, a draft expense contract
    # with invoice activity is a distinct financial review blocker.
    draft=c.post(path+"/contracts",json={"name":"未生效支出合同","direction":"expense",
        "gross_amount":"113","status":"draft","party_id":_contract_party(c,eid)})
    assert draft.status_code==200,draft.text
    contract_id=next(x["id"] for x in draft.json() if x["name"]=="未生效支出合同")
    invoice_id=_invoice(c,eid,"DRAFT"+token)
    line=lines["exhibition"]
    aid=_allocate(c,invoice_id,[{"business_line_id":line,"net":"100","tax":"13"}])["allocations"][0]["id"]
    claimed=c.post(B+"/project/claims",json={"entity_id":eid,"business_line_id":line,
        "target_id":meeting["target_id"],"allocation_ids":[aid],"reason":"待签合同发票"})
    assert claimed.status_code==200,claimed.text
    cid=claimed.json()["invoices"][0]["claim_id"]
    assert c.put(path+f"/invoices/{cid}",json={"contract_id":contract_id}).status_code==200
    report=c.get(path+"/operating-report").json()["reconciliation"]
    assert report["issues"]["inactive_contract"]==1
    assert Decimal(report["contract_totals"]["expense"]["invoice_amount"])==0
    rejected=c.post(close,json={"reason":"合同待复核","accept_remaining":True})
    assert rejected.status_code==409 and rejected.json()["code"]=="PROJECT_INACTIVE_CONTRACT"
