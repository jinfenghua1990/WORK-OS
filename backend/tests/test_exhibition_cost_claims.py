"""The same canonical allocation must not enter both a meeting and team/person archive."""
import secrets
from test_project_invoice_claim import stage2_client, _login, _setup, _invoice, _allocate, BASE

COST="/api/v1/projects/exhibitions/cost-claims"


def claim(c,eid,aid,kind="team",**extra):
    return c.post(COST,json={"entity_id":eid,"allocation_ids":[aid],"kind":kind,
        "purpose":"展会筹备差旅","payer_type":"company","reimbursement_intent":"none",
        "reason":"业务用途核对",**extra})


def test_cost_and_meeting_claims_are_exclusive(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,users=_setup(c,token)
    ex=lines["exhibition"]
    iid=_invoice(c,eid,token+"C")
    alloc=_allocate(c,iid,[{"business_line_id":ex,"net":"100","tax":"13"}])
    aid=alloc["allocations"][0]["id"]
    q={"entity_id":eid,"business_line_id":ex}
    t=c.post(BASE+"/project/targets",json={**q,"kind":"meeting","code":"ZH-"+token,"name":"测试会议"})
    assert t.status_code==201,t.text
    r=claim(c,eid,aid)
    assert r.status_code==200,r.text
    tid=r.json()["target"]["id"]
    assert claim(c,eid,aid).json()["skipped"]==1
    other=c.post(BASE+"/project/claims",json={**q,"target_id":t.json()["id"],"allocation_ids":[aid],"reason":"会议重复领取"})
    assert other.status_code==409,other.text
    assert c.get(BASE+"/project/inbox",params={**q,"claim":"unclaimed"}).json()==[]
    archive=c.get(COST,params={"entity_id":eid,"kind":"team"}).json()
    assert len(archive)==1 and archive[0]["purpose"]=="展会筹备差旅"
    assert archive[0]["total"]=="113.0000"
    assert archive[0]["reimbursement_state"]=="not_requested"
    r=c.post(BASE+f"/project/allocations/{aid}/release",json={**q,"target_id":tid,"reason":"更正归属"})
    assert r.status_code==200,r.text
    assert len(c.get(BASE+"/project/inbox",params={**q,"claim":"unclaimed"}).json())==1
    assert c.get(COST,params={"entity_id":eid,"kind":"team"}).json()==[]


def test_personal_archive_scope_and_reimbursement_intent(stage2_client):
    c,_=stage2_client
    _login(c,"jinfenghua")
    token=secrets.token_hex(4)
    eid,lines,users=_setup(c,token)
    ex=lines["exhibition"]
    iid=_invoice(c,eid,token+"P")
    aid=_allocate(c,iid,[{"business_line_id":ex,"net":"100","tax":"13"}])["allocations"][0]["id"]
    q={"entity_id":eid,"business_line_id":ex}
    owner=users["jinfenghua"]
    assert c.put(BASE+"/admin/memberships",json={**q,"user_id":users["linyue"],"can_classify":True}).status_code==200
    # Non-employee payer cannot claim a reimbursement; payer and archive owner are independent.
    assert claim(c,eid,aid,"personal",person_user_id=owner,reimbursement_intent="pending").status_code==422
    r=claim(c,eid,aid,"personal",person_user_id=owner,payer_type="employee",payer_user_id=users["linyue"],reimbursement_intent="self_paid")
    assert r.status_code==200,r.text
    tid=r.json()["target"]["id"]
    archive=c.get(COST,params={"entity_id":eid,"kind":"personal","person_user_id":owner}).json()
    assert archive[0]["reimbursement_intent"]=="self_paid"
    assert archive[0]["payer_type"]=="employee"
    assert archive[0]["reimbursement_state"]=="self_paid"
    _login(c,"linyue")
    assert c.get(COST,params={"entity_id":eid,"kind":"personal","person_user_id":owner}).status_code==403
    assert c.get(BASE+"/project/archive",params={**q,"target_id":tid}).status_code==403
    assert c.get(BASE+"/project/claims/history",params={"allocation_id":aid}).status_code==403
    assert c.get(BASE+"/project/inbox",params={**q,"claim":"all"}).json()==[]
    assert c.post(BASE+f"/project/allocations/{aid}/release",json={**q,"target_id":tid,"reason":"非法撤回"}).status_code==403
