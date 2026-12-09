"""Separate meeting/team scope and reimbursement intent."""
from test_exhibition_projects import _setup, BASE
from test_stage2_l2 import stage2_client, _login


def test_payment_intent_and_real_payer(stage2_client):
    client, _ = stage2_client
    _login(client,"jinfenghua")
    entity, _, users = _setup(client)
    project=client.post(BASE+"/projects",json={"entity_id":entity,"name":"费用核对","owner_user_id":users["linyue"]})
    assert project.status_code==200,project.text
    pid=project.json()["id"]
    people=client.get(BASE+f"/projects/{pid}/expense-payers").json()
    assert users["linyue"] in {p["id"] for p in people}
    expense={"project_id":pid,"amount":"100","incurred_on":"2026-12-09","description":"差旅"}
    def create(**extra):
        return client.post(BASE+"/expenses",json={**expense,**extra})
    assert create(payer_type="company",reimbursement_status="pending").status_code==422
    assert create(payer_type="employee",payer_user_id=999999999,reimbursement_status="pending").status_code==422
    pending=create(payer_type="employee",payer_user_id=users["linyue"],reimbursement_status="pending")
    assert pending.status_code==200,pending.text
    assert pending.json()[0]["finance_state"]=="awaiting_submission"
    self_paid=create(payer_type="employee",payer_user_id=users["linyue"],reimbursement_status="self_paid")
    assert self_paid.status_code==200,self_paid.text
    assert self_paid.json()[0]["finance_state"]=="self_paid"
    assert create(payer_type="employee",payer_user_id=users["linyue"],reimbursement_status="reimbursed").status_code==409
    assert client.get(BASE+"/expenses",params={"entity_id":entity,"scope":"team"}).json()==[]
