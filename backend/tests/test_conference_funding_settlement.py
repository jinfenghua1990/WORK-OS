"""Cooperation payout plans reference posted cash, never manufacture finance facts."""
import secrets
from decimal import Decimal

from test_bank_tx_accounting_modes import bank_client, _setup, _login, _import_bank_rows, _claim, _create_account, _journal
from test_exhibition_projects import _contract_party

BASE="/api/v1/projects/exhibitions"


def test_cooperation_payout_and_settle(bank_client):
    c,_=bank_client
    token=secrets.token_hex(3).upper()
    ctx=_setup(c,token)
    eid=ctx["entity_id"]
    line=next(x["id"] for x in c.get("/api/v1/foundation/business-lines").json() if x["code"]=="exhibition")
    p=c.post(BASE+"/projects",json={"entity_id":eid,"name":"合作结算 "+token})
    assert p.status_code==200,p.text
    pid=p.json()["id"]
    party=c.post("/api/v1/foundation/parties",json={"entity_id":eid,"code":"INV"+token,"name":"合作人A","party_roles":["other"]})
    assert party.status_code==201,party.text
    party_id=party.json()["id"]
    fund=c.post(BASE+f"/projects/{pid}/fundings",json={"investor_name":"合作人A","investor_party_id":party_id,"committed_amount":"200000"})
    assert fund.status_code==200,fund.text
    fid=fund.json()[0]["id"]
    account=_create_account(c,"EXL"+token,"参与资金往来",category="liability",normal_side="credit")
    rev=_create_account(c,"EXR"+token,"会议收入",category="revenue",normal_side="credit")
    contract=c.post(BASE+f"/projects/{pid}/contracts",json={"name":"会议主合同","contract_role":"income_main","direction":"income","gross_amount":"10000","status":"signed","party_id":_contract_party(c,eid)})
    assert contract.status_code==200,contract.text
    txs=_import_bank_rows(c,eid,token,[
        ("EX-"+token+"-1","A"+token,"收入","200000","投入","合作人A"),
        ("EX-"+token+"-2","A"+token,"支出","100000","退回本金","合作人A"),
        ("EX-"+token+"-3","A"+token,"收入","10000","会务收入","客户"),
        ("EX-"+token+"-4","A"+token,"支出","5000","分配","合作人A"),
        ("EX-"+token+"-5","A"+token,"支出","5000","无项目分配","合作人A"),
    ])
    ids=[txs["EX-"+token+"-"+str(i)]["id"] for i in range(1,6)]
    journals=[]
    for i,(tx,acc,amt) in enumerate(zip(ids,[account,account,rev,account,account],["200000","100000","10000","5000","5000"])):
        _login(c,"jinfenghua")
        scope={"business_line_id":line}
        if i!=4:scope["project_id"]=pid
        if i!=2:scope["party_id"]=party_id
        r=_claim(c,tx,{"accounting_mode":"direct",**scope,"allocations":[{"account_id":acc,"amount":amt,**scope}]})
        assert r.status_code==200,r.text
        journals.append(r.json()["journal_entry_id"])
        _login(c,"limin")
        ok=c.post(f"/api/v1/ledger/approvals/{r.json()['approval_request_id']}/approve",json={"note":"财务复核"})
        assert ok.status_code==200,ok.text
    _login(c,"jinfenghua")
    def link(kind,target,tx):
        return c.post(BASE+"/finance-links",json={"kind":kind,"target_id":target,"source_id":tx,"reason":"按合作协议核对"})
    def plan(kind,amount):
        return c.post(BASE+f"/fundings/{fid}/payouts",json={"kind":kind,"amount":amount,"planned_on":"2026-06-15","reason":"协议书确认"})
    def summary():
        r=c.get(BASE+f"/projects/{pid}/funding-settlement")
        assert r.status_code==200,r.text
        return r.json()
    assert plan("principal_return","1").status_code==409
    receipt=link("funding",fid,ids[0])
    assert receipt.status_code==200,receipt.text
    assert plan("principal_return","200001").status_code==409
    a=plan("principal_return","100000")
    assert a.status_code==201,a.text
    aid=a.json()["id"]
    assert plan("profit_distribution","10001").status_code==409
    b=plan("profit_distribution","5000")
    assert b.status_code==201,b.text
    bid=b.json()["id"]
    assert plan("profit_distribution","6000").status_code==409
    assert summary()["issues"]
    assert Decimal(summary()["remaining_principal"])==200000
    assert link("payout",aid,ids[1]).status_code==200
    assert link("payout",bid,ids[4]).status_code==409 # no meeting dimension
    assert link("payout",bid,ids[3]).status_code==200
    assert link("payout",bid,ids[3]).status_code==409
    # Globally unique original bank transaction, shared with existing payment/expense links.
    pay=c.post(BASE+f"/projects/{pid}/payments",json={"direction":"out","amount":"5000","paid_on":"2026-06-15"})
    assert pay.status_code==200,pay.text
    payment_id=pay.json()[0]["id"]
    assert link("payment",payment_id,ids[3]).status_code==409
    assert c.delete(BASE+f"/payments/{payment_id}").status_code==200
    assert c.post(BASE+f"/finance-links/{receipt.json()['id']}/release",json={"reason":"误撤回"}).status_code==409
    assert c.post(BASE+f"/payouts/{aid}/cancel",json={"reason":"误取消"}).status_code==409
    cancelled=plan("principal_return","1").json()["id"]
    assert c.post(BASE+f"/payouts/{cancelled}/cancel",json={"reason":"取消未发生的付款计划"}).status_code==200
    s=summary()
    assert not s["issues"],s["issues"]
    assert Decimal(s["principal_return_verified"])==100000
    assert Decimal(s["remaining_principal"])==100000
    assert Decimal(s["profit_distribution_verified"])==5000
    assert Decimal(s["accounting_profit"])==10000
    cf=c.get(BASE+f"/projects/{pid}/funding-cashflow")
    assert cf.status_code==200,cf.text
    cf_body=cf.json()
    assert cf_body["totals"]["investor_count"]==1
    assert Decimal(cf_body["totals"]["verified_inflow"])==200000
    assert Decimal(cf_body["totals"]["verified_outflow"])==105000
    assert Decimal(cf_body["totals"]["verified_net_cash"])==95000
    assert Decimal(cf_body["totals"]["remaining_principal"])==100000
    assert len(cf_body["entries"])==4 # 1 inflow + 2 verified payouts + 1 cancelled payout
    assert any(e["state"]=="cancelled" and not e["counts_in_balance"] for e in cf_body["entries"])
    assert all(e["journal_entry_no"] for e in cf_body["entries"] if e["state"]=="verified")
    overview=c.get(BASE+"/cooperation-overview")
    assert overview.status_code==200,overview.text
    summary_row=next(x for x in overview.json()["projects"] if x["id"]==pid)
    assert Decimal(summary_row["verified_amount"])==200000
    assert Decimal(summary_row["principal_return_verified"])==100000
    assert Decimal(summary_row["profit_distribution_verified"])==5000
    assert Decimal(summary_row["verified_cooperation_net_cash"])==95000
    assert "fundings" not in summary_row
    assert any(x["id"]==pid for x in overview.json()["creatable_projects"])
    grouped=next(x for x in overview.json()["totals"] if x["entity_id"]==eid and x["currency"]=="CNY")
    assert Decimal(grouped["verified_cooperation_net_cash"])==95000
    assert c.get(BASE+f"/details/payout/{aid}/bank-preview/{ids[1]}").status_code==200
    assert c.get(BASE+f"/details/payout/{aid}/bank-preview/{ids[3]}").status_code==404
    assert c.put(BASE+f"/projects/{pid}",json={"status":"settled"}).status_code==409
    close=BASE+f"/projects/{pid}/funding-settlement/confirm"
    assert c.post(close,json={"reason":"确认"}).status_code==409
    r=c.post(close,json={"reason":"协议确认保留未退本金、原合同差额另有结算附件","accept_remaining":True})
    assert r.status_code==200,r.text
    assert summary()["project_status"]=="settled"
    assert not any(x["id"]==pid for x in c.get(BASE+"/cooperation-overview").json()["creatable_projects"])
    assert plan("principal_return","1").status_code==409
    assert c.put(BASE+f"/projects/{pid}",json={"status":"executing"}).status_code==409
    for journal in journals:
        assert _journal(c,eid,journal)["status"]=="posted"
