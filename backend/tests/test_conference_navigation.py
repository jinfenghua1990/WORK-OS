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
