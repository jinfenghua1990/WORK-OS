"""Run against a disposable PostgreSQL workos_v2_test DB migrated to the latest head."""
import secrets
from test_stage2_l2 import stage2_client, _login

BASE="/api/v1/business-bridge"
def test_two_level_assignment_and_scope(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    e=c.post("/api/v1/foundation/entities",json={"code":"BR"+token,"name":"归属测试"+token,"taxpayer_type":"general","base_currency":"CNY"})
    assert e.status_code==201,e.text
    eid=e.json()["id"]
    p=c.post("/api/v1/ledger/periods",json={"entity_id":eid,"period_ym":"2026-12","is_opening":True})
    assert p.status_code==201,p.text
    lines={x["code"]:x["id"] for x in c.get("/api/v1/foundation/business-lines").json()}
    users={x["username"]:x["id"] for x in c.get("/api/v1/foundation/users").json()}
    for direction in ("input","output"):
        inv=c.post("/api/v1/treasury/invoices/"+direction,json={"entity_id":eid,"invoice_no":token+direction,"issue_date":"2026-12-08","counterparty_name":"样例往来","lines":[{"item_name":"样例","amount_excl_tax":"100","tax_amount":"13","tax_rate":"0.13"}]})
        assert inv.status_code in (200,201),inv.text
        iid=inv.json()["id"]
        edit=BASE+f"/finance/invoices/{iid}/allocations"
        read=BASE+f"/finance/invoices/{iid}"
        assert c.get(read).json()["assignment_status"]=="unassigned"
        splits=[{"business_line_id":lines["coffee"],"net":"40","tax":"5"},{"business_line_id":lines["exhibition"],"net":"60","tax":"8"}]
        bad=c.put(edit,json={"version":0,"reason":"超额","splits":[{"business_line_id":lines["coffee"],"net":"101","tax":"0"}]})
        assert bad.status_code==422,bad.text
        good=c.put(edit,json={"version":0,"reason":"分配","splits":splits})
        assert good.status_code==200,good.text
        assert good.json()["assignment_status"]=="assigned"
        assert c.put(edit,json={"version":0,"reason":"过期","splits":splits}).status_code==409
        m=c.put(BASE+"/admin/memberships",json={"user_id":users["linyue"],"entity_id":eid,"business_line_id":lines["exhibition"],"can_classify":True})
        assert m.status_code==200,m.text
        _login(c,"linyue")
        q={"entity_id":eid,"business_line_id":lines["exhibition"]}
        inbox=c.get(BASE+"/project/inbox",params=q)
        assert inbox.status_code==200,inbox.text
        if direction=="output":
            # 开具发票保留自己的台账，不进入取得发票的项目领取池。
            assert all(x["invoice_id"]!=iid for x in inbox.json())
            _login(c,"jinfenghua")
            revoked=c.put(edit,json={"version":1,"reason":"撤回财务归属","splits":[]})
            assert revoked.status_code==200,revoked.text
            assert revoked.json()["assignment_status"]=="unassigned"
            continue
        a=next(x for x in inbox.json() if x["invoice_id"]==iid)
        assert a["net"]=="60.0000" and "total" not in a
        assert c.get(BASE+"/project/inbox",params={**q,"business_line_id":lines["coffee"]}).status_code==403
        assert c.get(read).status_code==403
        t=c.post(BASE+"/project/targets",json={**q,"code":"ZH-"+token+direction,"name":"公立医院高质量发展","kind":"meeting"})
        assert t.status_code==201,t.text
        url=BASE+f"/project/allocations/{a['id']}/classifications"
        payload={"version":a["version"],"reason":"会议归集","splits":[{"target_id":t.json()["id"],"net":"60","tax":"8"}]}
        done=c.put(url,json=payload)
        assert done.status_code==200,done.text
        assert done.json()["classification_status"]=="assigned"
        _login(c,"jinfenghua")
        assert c.put(edit,json={"version":done.json()["version"],"reason":"撤回","splits":[]}).status_code==409
        _login(c,"linyue")
        undone=c.put(url,json={"version":done.json()["version"],"reason":"撤回内部归类","splits":[]})
        assert undone.status_code==200,undone.text
        _login(c,"jinfenghua")
        revoked=c.put(edit,json={"version":undone.json()["version"],"reason":"撤回财务归属","splits":[]})
        assert revoked.status_code==200,revoked.text
        assert revoked.json()["assignment_status"]=="unassigned"
