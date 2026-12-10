"""Conference rename preserves the existing business line and project identity."""
from test_stage2_l2 import stage2_client, _login
from test_exhibition_projects import _setup, BASE


def test_conference_labels_and_categories(stage2_client):
    client, _ = stage2_client
    _login(client, "jinfenghua")
    eid, lines, _ = _setup(client)
    line = next(x for x in client.get("/api/v1/foundation/business-lines").json() if x["code"] == "exhibition")
    assert line["id"] == lines["exhibition"]
    assert line["name"] == "会务项目"
    role=next(r for r in client.get("/api/v1/foundation/roles").json() if r["code"]=="ops_clerk")
    assert role["description"]=="咖啡采销、盘点与会务项目单据录入与导入"
    accounts={r["code"]:r for r in client.get("/api/v1/ledger/accounts").json()}
    assert accounts["1406"]["name"]=="发出商品（样品与在途）"
    assert accounts["1406"]["category"]=="asset"
    assert accounts["660102"]["name"]=="销售费用-会务及样品费"
    assert accounts["660102"]["category"]=="expense"
    response = client.post(BASE + "/projects", json={
        "entity_id": eid, "name": "酒店学术会议", "venue": "测试酒店",
        "starts_on": "2026-12-18", "ends_on": "2026-12-20"})
    assert response.status_code == 200, response.text
    project = response.json()
    assert project["project_type"] == "meeting"
    assert project["project_no"].startswith("ZH-")
    assert project["business_line_id"] == line["id"]
    assert project["venue"] == "测试酒店"
    pid = project["id"]
    response = client.put(BASE + f"/projects/{pid}/budgets", json={"lines": [
        {"category": "accommodation", "initial_amount": "1500"},
        {"category": "photography", "initial_amount": "500"},
        {"category": "booth", "initial_amount": "200"},
    ]})
    assert response.status_code == 200, response.text
    assert {"accommodation", "photography", "booth"}.issubset({r["category"] for r in response.json()})
    report = client.get(BASE + "/operating-overview", params={"period": "2026-12"})
    assert report.status_code == 200, report.text
    meeting = next(r for r in report.json()["projects"] if r["id"] == pid)
    assert meeting["profit"] is None
    summary = next(r for r in report.json()["totals"] if r["entity_id"] == eid)
    assert summary["project_count"] == 1 and summary["booked_project_count"] == 0
    assert summary["profit"] is None
