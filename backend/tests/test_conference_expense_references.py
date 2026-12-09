"""One linked invoice, one bank payment, optional contract; no duplicated finance facts."""
from decimal import Decimal
from types import SimpleNamespace
import secrets

from app.modules.projects.expense_references import valid_claim
from test_project_invoice_claim import _invoice, _allocate, _setup as claim_setup
from test_stage2_l2 import stage2_client, _login
from test_bank_tx_accounting_modes import bank_client, _setup as bank_setup, _import_bank_rows, _claim, _create_account

BASE="/api/v1/projects/exhibitions"
BRIDGE="/api/v1/business-bridge"


def test_reference_requires_valid_equal_input_invoice():
    expense=SimpleNamespace(amount=Decimal("113"))
    row={"claim_active":True,"allocation_active":True,"direction":"input","is_red":False,"tax_status":"pending","total":Decimal("113")}
    assert valid_claim(row,expense)
    for wrong in ({"total":Decimal("112")},{"direction":"output"},{"is_red":True},{"tax_status":"void"},{"claim_active":False},{"allocation_active":False}):
        assert not valid_claim({**row,**wrong},expense)


def test_expense_invoice_and_optional_contract(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,_=claim_setup(c,token)
    line=lines["exhibition"]
    p=c.post(BASE+"/projects",json={"entity_id":eid,"name":"支出核对 "+token})
    assert p.status_code==200,p.text
    pid=p.json()["id"]
    target=p.json()["target_id"]
    contracts=c.post(BASE+f"/projects/{pid}/contracts",json={"name":"酒店场地","direction":"expense","gross_amount":"113","status":"signed"})
    assert contracts.status_code==200,contracts.text
    contract_id=contracts.json()[0]["id"]
    invoice_id=_invoice(c,eid,token+"INV")
    aid=_allocate(c,invoice_id,[{"business_line_id":line,"net":"100","tax":"13"}])["allocations"][0]["id"]
    pool_preview=c.get(BASE+f"/invoice-pool/{aid}/preview")
    assert pool_preview.status_code==200,pool_preview.text
    assert pool_preview.json()["scope_only"] is False
    claim=c.post(BRIDGE+"/project/claims",json={"entity_id":eid,"business_line_id":line,"target_id":target,"allocation_ids":[aid],"reason":"会议领票"})
    assert claim.status_code==200,claim.text
    claim_id=claim.json()["invoices"][0]["claim_id"]
    assert c.get(BASE+f"/invoice-pool/{aid}/preview").status_code==404
    preview=c.get(BASE+f"/projects/{pid}/invoice-preview/{claim_id}")
    assert preview.status_code==200,preview.text
    assert preview.json()["preview"]["record"]["number"]==token+"INV"
    other_project=c.post(BASE+"/projects",json={"entity_id":eid,"name":"另一会议 "+token}).json()["id"]
    assert c.get(BASE+f"/projects/{other_project}/invoice-preview/{claim_id}").status_code==404
    def expense(description,amount="113"):
        result=c.post(BASE+"/expenses",json={"project_id":pid,"amount":amount,"incurred_on":"2026-12-09","description":description})
        assert result.status_code==200,result.text
        return next(r for r in result.json() if r["description"]==description)["id"]
    one=expense("酒店")
    other=expense("第二条")
    unequal=expense("不等额","100")
    def link(eid,**data):
        return c.put(BASE+f"/expenses/{eid}/references",json=data)
    assert link(unequal,claim_id=claim_id).status_code==409
    r=link(one,claim_id=claim_id,contract_id=contract_id)
    assert r.status_code==200,r.text
    assert r.json()["invoice_state"]=="matched" and r.json()["reference_state"]=="pending"
    assert r.json()["contract_id"]==contract_id
    assert link(other,claim_id=claim_id).status_code==409
    assert c.get(BASE+f"/expenses/{other}/invoice-preview/{claim_id}").status_code==404
    detail=c.get(BASE+f"/expenses/{one}/detail")
    assert detail.status_code==200 and detail.json()["invoice_state"]=="matched"
    assert c.get(BASE+f"/expenses/{one}/invoice-preview/{claim_id}").status_code==200
    assert c.get(BASE+f"/contracts/{contract_id}/detail").json()["id"]==contract_id
    assert c.post(BRIDGE+f"/project/allocations/{aid}/release",json={"entity_id":eid,"business_line_id":line,"target_id":target,"reason":"误撤回"}).status_code==409
    invoice=c.get(BASE+f"/projects/{pid}/invoices").json()[0]
    assert invoice["expense_id"]==one and invoice["contract_id"]==contract_id
    report=c.get(BASE+f"/projects/{pid}/operating-report").json()
    assert Decimal(report["reconciliation"]["contracts"][0]["invoice_gross"])==113
    assert link(one,claim_id=None).status_code==200
    assert link(other,claim_id=claim_id).status_code==200


def test_expense_bank_reuse_and_direct_link(bank_client):
    c,_=bank_client
    token=secrets.token_hex(3).upper()
    ctx=bank_setup(c,token)
    eid=ctx["entity_id"]
    line=next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"]=="exhibition")
    project=c.post(BASE+"/projects",json={"entity_id":eid,"name":"银行支出 "+token})
    assert project.status_code==200,project.text
    pid=project.json()["id"]
    contract=c.post(BASE+f"/projects/{pid}/contracts",json={"name":"酒店","direction":"expense","gross_amount":"200","status":"signed"}).json()[0]["id"]
    account=_create_account(c,"EXE"+token,"会务费用测试",category="expense",normal_side="debit")
    txs=_import_bank_rows(c,eid,token,[
        ("EX-"+token+"-1","A"+token,"支出","100","酒店","酒店"),
        ("EX-"+token+"-2","A"+token,"支出","100","会议","会议"),
    ])
    ids=[txs["EX-"+token+"-"+str(i)]["id"] for i in (1,2)]
    for tx in ids:
        _login(c,"jinfenghua")
        r=_claim(c,tx,{"accounting_mode":"direct","business_line_id":line,
            "allocations":[{"account_id":account,"amount":"100","business_line_id":line}]})
        assert r.status_code==200,r.text
        _login(c,"limin")
        ok=c.post(f"/api/v1/ledger/approvals/{r.json()['approval_request_id']}/approve",json={"note":"复核"})
        assert ok.status_code==200,ok.text
    _login(c,"jinfenghua")
    payment=c.post(BASE+f"/projects/{pid}/payments",json={"contract_id":contract,"direction":"out","amount":"100","paid_on":"2026-06-15"})
    assert payment.status_code==200,payment.text
    payment_id=payment.json()[0]["id"]
    def bank(kind,target,source):
        return c.post(BASE+"/finance-links",json={"kind":kind,"target_id":target,"source_id":source,"reason":"核对原始流水"})
    assert bank("payment",payment_id,ids[0]).status_code==200
    def new_expense(label):
        r=c.post(BASE+"/expenses",json={"project_id":pid,"amount":"100","incurred_on":"2026-06-15","description":label})
        assert r.status_code==200,r.text
        return next(x["id"] for x in r.json() if x["description"]==label)
    a,b=new_expense("已付款"),new_expense("直接付款")
    def refs(expense,**data):
        return c.put(BASE+f"/expenses/{expense}/references",json=data)
    r=refs(a,contract_id=contract,payment_id=payment_id)
    assert r.status_code==200,r.text
    assert r.json()["bank_tx_id"]==ids[0]
    assert refs(b,contract_id=contract,payment_id=payment_id).status_code==409
    assert refs(b,contract_id=contract).status_code==200
    assert bank("expense",b,ids[0]).status_code==409
    assert bank("expense",b,ids[1]).status_code==200
    preview=c.get(BASE+f"/details/expense/{a}/bank-preview/{ids[0]}")
    assert preview.status_code==200,preview.text
    assert preview.json()["id"]==ids[0]
    assert "evidence_file_id" not in preview.json() and "import_batch_id" not in preview.json()
    assert c.get(BASE+f"/details/expense/{a}/bank-preview/{ids[1]}").status_code==404
    assert c.get(BASE+f"/payments/{payment_id}/detail").status_code==200
    report=c.get(BASE+f"/projects/{pid}/operating-report").json()
    assert Decimal(report["reconciliation"]["contracts"][0]["verified_payment"])==200
    assert Decimal(report["reconciliation"]["contracts"][0]["contract_payment_gap"])==0

def test_partial_pool_preview_does_not_expose_whole_invoice(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,_=claim_setup(c,token)
    inv=_invoice(c,eid,token+"PART")
    allocations=_allocate(c,inv,[
        {"business_line_id":lines["exhibition"],"net":"40","tax":"5.20"},
        {"business_line_id":lines["coffee"],"net":"60","tax":"7.80"}])["allocations"]
    aid=next(a["id"] for a in allocations if a["business_line_id"]==lines["exhibition"])
    r=c.get(BASE+f"/invoice-pool/{aid}/preview")
    assert r.status_code==200,r.text
    body=r.json()
    assert body["scope_only"] is True and "preview" not in body
    assert Decimal(body["total"])==Decimal("45.20")
    other=next(a["id"] for a in allocations if a["business_line_id"]==lines["coffee"])
    assert c.get(BASE+f"/invoice-pool/{other}/preview").status_code==404
