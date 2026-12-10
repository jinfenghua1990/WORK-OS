"""会议日历：按档期窗口聚合会务项目（合同 / 预算 / 费用 / 发票 / 任务 / 成员）。

日历不建新表：事件来源就是会务项目的 starts_on / ends_on，内容从既有记录聚合。
Runs against the disposable workos_v2_test database migrated to latest head.
"""

from __future__ import annotations

import secrets

from test_stage2_l2 import stage2_client, _login

BASE = "/api/v1/projects/exhibitions"
CAL = BASE + "/calendar"


def _entity(client) -> int:
    suffix = secrets.token_hex(4)
    entity = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"CA{suffix}", "name": f"日历测试主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    )
    assert entity.status_code == 201, entity.text
    entity_id = entity.json()["id"]
    period = client.post(
        "/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": "2027-03", "is_opening": True}
    )
    assert period.status_code == 201, period.text
    return entity_id


def _project(client, entity_id: int, name: str, starts_on: str, ends_on: str | None = None, project_type: str = "meeting") -> dict:
    body = {"entity_id": entity_id, "name": name, "project_type": project_type, "starts_on": starts_on}
    if ends_on:
        body["ends_on"] = ends_on
    created = client.post(BASE + "/projects", json=body)
    assert created.status_code == 200, created.text
    return created.json()


def test_calendar_aggregates_window_and_duration(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id = _entity(client)
    meeting = _project(client, entity_id, "日历三天会", "2027-03-10", "2027-03-12")
    member = client.get("/api/v1/foundation/users").json()[0]
    added = client.post(f"{BASE}/projects/{meeting['id']}/members", json={"user_id": member["id"], "role": "lead"})
    assert added.status_code in (200, 201), added.text
    task = client.post(
        f"{BASE}/projects/{meeting['id']}/tasks",
        json={"title": "确认会场", "assignee_id": member["id"], "due_on": "2027-03-05"},
    )
    assert task.status_code in (200, 201), task.text

    resp = client.get(CAL, params={"from": "2027-03-01", "to": "2027-03-31"})
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["from"] == "2027-03-01" and payload["to"] == "2027-03-31"
    row = next((item for item in payload["items"] if item["id"] == meeting["id"]), None)
    assert row is not None, payload
    assert row["duration_days"] == 3
    assert row["starts_on"] == "2027-03-10" and row["ends_on"] == "2027-03-12"
    assert row["task_total"] >= 1 and row["task_open"] >= 1
    assert row["member_count"] >= 1 and row["members"]
    for key in ("contract_count", "contract_income", "budget_total", "actual_expense", "invoice_count"):
        assert key in row
    totals = payload["totals"]
    assert totals["meetings"] == len(payload["items"]) >= 1
    for key in ("contract_income", "contract_expense", "budget_total", "actual_expense", "invoice_count", "task_open"):
        assert key in totals


def test_calendar_single_day_has_one_day_duration(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id = _entity(client)
    single = _project(client, entity_id, "日历单日会", "2027-03-18")
    resp = client.get(CAL, params={"from": "2027-03-01", "to": "2027-03-31"})
    assert resp.status_code == 200, resp.text
    row = next((item for item in resp.json()["items"] if item["id"] == single["id"]), None)
    assert row is not None, resp.text
    assert row["duration_days"] == 1


def test_calendar_excludes_outside_window_and_filters_type(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    entity_id = _entity(client)
    inside = _project(client, entity_id, "窗口内会议", "2027-03-22")
    outside = _project(client, entity_id, "窗口外会议", "2027-06-01")
    expo = _project(client, entity_id, "窗口内展会", "2027-03-23", project_type="exhibition")

    resp = client.get(CAL, params={"from": "2027-03-01", "to": "2027-03-31"})
    assert resp.status_code == 200, resp.text
    ids = {item["id"] for item in resp.json()["items"]}
    assert inside["id"] in ids
    assert outside["id"] not in ids
    assert expo["id"] in ids

    only_meeting = client.get(CAL, params={"from": "2027-03-01", "to": "2027-03-31", "project_type": "meeting"})
    assert only_meeting.status_code == 200, only_meeting.text
    meeting_ids = {item["id"] for item in only_meeting.json()["items"]}
    assert inside["id"] in meeting_ids and expo["id"] not in meeting_ids

    scoped = client.get(CAL, params={"from": "2027-03-01", "to": "2027-03-31", "entity_id": entity_id})
    assert scoped.status_code == 200, scoped.text
    assert {item["id"] for item in scoped.json()["items"]} == {inside["id"], expo["id"]}


def test_calendar_rejects_invalid_range(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    reversed_range = client.get(CAL, params={"from": "2027-03-31", "to": "2027-03-01"})
    assert reversed_range.status_code == 422
    too_long = client.get(CAL, params={"from": "2027-01-01", "to": "2028-06-01"})
    assert too_long.status_code == 422


def test_calendar_requires_login(stage2_client) -> None:
    client, _ = stage2_client
    client.cookies.clear()
    assert client.get(CAL, params={"from": "2027-03-01", "to": "2027-03-31"}).status_code == 401
