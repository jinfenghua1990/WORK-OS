"""Project report: booked P&L, signed contracts and cross-period reversal."""
import secrets
from decimal import Decimal

from test_stage2_l2 import stage2_client, _login
from test_exhibition_projects import _setup, _contract_party, BASE


def test_operating_report_uses_only_scoped_posted_profit(stage2_client):
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity, lines, _ = _setup(client)
    create = client.post(BASE + "/projects", json={"entity_id": entity, "name": "核算测试-" + secrets.token_hex(3)})
    assert create.status_code == 200, create.text
    pid = create.json()["id"]
    url = BASE + f"/projects/{pid}/operating-report"
    contract = client.post(BASE + f"/projects/{pid}/contracts", json={
        "name": "收入合同", "direction": "income", "gross_amount": "1000", "status": "signed", "party_id": _contract_party(client,entity)})
    assert contract.status_code == 200, contract.text
    cid = contract.json()[0]["id"]
    payment = client.post(BASE + f"/projects/{pid}/payments", json={
        "contract_id": cid, "direction": "in", "amount": "200", "paid_on": "2026-12-09"})
    assert payment.status_code == 200, payment.text
    report = client.get(url).json()
    assert report["accounting"]["profit"] is None
    assert Decimal(report["reconciliation"]["contracts"][0]["contract_payment_gap"]) == 1000
    assert report["reconciliation"]["issues"]["unverified_payment"] == 1
    summary = report["reconciliation"]["contract_totals"]["income"]
    assert Decimal(summary["contract_amount"]) == 1000
    assert Decimal(summary["verified_payment"]) == 0
    assert Decimal(summary["payment_remaining"]) == 1000
    detail = report["reconciliation"]["issue_details"]
    assert len(detail) == 1
    assert detail[0]["kind"] == "unverified_payment"
    assert detail[0]["contract_id"] == cid
    assert Decimal(detail[0]["amount"]) == 200
    assert client.get(url, params={"period": "2026-13"}).status_code == 422
    dashboard = client.get(BASE + f"/projects/{pid}/dashboard")
    assert dashboard.status_code == 200, dashboard.text
    d = dashboard.json()
    assert d["accounting"]["profit"] is None and d["budget_total"] is None
    assert Decimal(d["contract_income"]) == 1000 and Decimal(d["cash_in"]) == 0
    assert d["issue_counts"]["unverified_payment"] == 1
    assert d["issue_counts"]["contract_payment_remaining"] == 1
    rows = client.get(BASE + f"/projects/{pid}/contracts").json()
    assert rows[0]["payment_state"] == "pending"
    assert Decimal(rows[0]["payment_remaining"]) == 1000
    budget = client.put(BASE + f"/projects/{pid}/budgets", json={"lines": [
        {"category": "venue", "initial_amount": "400", "approved_adjustment": "50"}]})
    assert budget.status_code == 200, budget.text
    d = client.get(BASE + f"/projects/{pid}/dashboard").json()
    assert Decimal(d["budget_total"]) == 450 and Decimal(d["budget_surplus"]) == 550


    period = client.post("/api/v1/ledger/periods", json={"entity_id": entity, "period_ym": "2027-01"})
    assert period.status_code == 201, period.text
    acc = {a["code"]: a["id"] for a in client.get("/api/v1/ledger/accounts").json()}

    other = client.post(BASE + "/projects", json={"entity_id": entity, "name": "其他项目-" + secrets.token_hex(3)})
    assert other.status_code == 200, other.text

    def journal(code, debit, credit, scoped=True, post=True):
        _login(client, "jinfenghua")
        dim = {"business_line_id": lines["exhibition"], "project_id": pid if scoped else other.json()["id"]}
        response = client.post("/api/v1/ledger/journals", json={
            "entity_id": entity, "entry_date": "2026-12-10", "entry_type": "manual",
            "description": "项目损益核算测试", "lines": [
                {"account_id": acc[code], "orig_debit": debit, "orig_credit": credit, **dim},
                {"account_id": acc["1002"], "orig_debit": credit, "orig_credit": debit, **dim},
            ]})
        assert response.status_code == 201, response.text
        jid = response.json()["id"]
        if post:
            approval = client.post(f"/api/v1/ledger/journals/{jid}/submit-approval", json={})
            assert approval.status_code == 201, approval.text
            _login(client, "limin")
            ok = client.post(f"/api/v1/ledger/approvals/{approval.json()['id']}/approve", json={"note": "复核"})
            assert ok.status_code == 200, ok.text
        return jid

    rev_id = journal("5001", "0", "1000")
    journal("5602", "400", "0")
    journal("4001", "0", "200000")  # ownership funding, not operating revenue
    journal("5001", "0", "777", scoped=False)
    journal("5001", "0", "999", post=False)
    report = client.get(url, params={"period": "2026-12"}).json()["accounting"]
    assert Decimal(report["revenue"]) == 1000
    assert Decimal(report["expense"]) == 400
    assert Decimal(report["profit"]) == 600

    _login(client, "jinfenghua")
    rev = client.post(f"/api/v1/ledger/journals/{rev_id}/reverse",
                      json={"reversal_date": "2027-01-02", "reason": "跨期更正测试"})
    assert rev.status_code == 201, rev.text
    assert Decimal(client.get(url, params={"period": "2026-12"}).json()["accounting"]["profit"]) == 600
    assert Decimal(client.get(url, params={"period": "2027-01"}).json()["accounting"]["profit"]) == -1000
    assert Decimal(client.get(url).json()["accounting"]["profit"]) == -400
