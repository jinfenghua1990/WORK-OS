"""Meeting sessions: one project keeps one contract while sessions carry the schedule.

Runs against the disposable workos_v2_test database migrated to latest head.
"""

from __future__ import annotations

import secrets

from test_stage2_l2 import stage2_client, _login
from test_exhibition_projects import _contract_party

BASE = "/api/v1/projects/exhibitions"


def _entity(client) -> int:
    suffix = secrets.token_hex(4)
    entity = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"SS{suffix}", "name": f"场次测试主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    )
    assert entity.status_code == 201, entity.text
    return entity.json()["id"]


def _project(client, entity_id: int, name: str) -> dict:
    response = client.post(
        BASE + "/projects",
        json={
            "entity_id": entity_id,
            "name": name,
            "project_type": "meeting",
            "meeting_mode": "offline",
            "starts_on": "2026-12-12",
            "start_time": "09:00",
            "end_time": "17:00",
            "city": "恩施",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_sessions_drive_project_schedule(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    suffix = secrets.token_hex(4)
    project = _project(client, _entity(client), f"多场次会议-{suffix}")

    first = client.post(
        BASE + f"/projects/{project['id']}/sessions",
        json={
            "session_on": "2026-12-15",
            "start_time": "18:30",
            "end_time": "20:15",
            "meeting_mode": "online",
            "city": "杭州",
            "venue": "腾讯会议",
        },
    )
    assert first.status_code == 200, first.text
    assert len(first.json()) == 1

    second = client.post(
        BASE + f"/projects/{project['id']}/sessions",
        json={
            "session_on": "2026-12-08",
            "start_time": "19:00",
            "end_time": "20:00",
            "meeting_mode": "offline",
            "city": "恩施",
            "venue": "酒店二楼",
        },
    )
    assert second.status_code == 200, second.text
    rows = second.json()
    assert [row["session_on"] for row in rows] == ["2026-12-08", "2026-12-15"]

    detail = client.get(BASE + f"/projects/{project['id']}").json()
    assert detail["session_count"] == 2
    assert detail["starts_on"] == "2026-12-08"
    assert detail["ends_on"] == "2026-12-15"
    assert detail["start_time"] == "19:00:00"
    assert detail["meeting_mode"] == "offline"
    assert detail["city"] == "恩施"

    listed = client.get(BASE + "/projects").json()
    assert next(row for row in listed if row["id"] == project["id"])["session_count"] == 2

    invalid = client.post(
        BASE + f"/projects/{project['id']}/sessions",
        json={"session_on": "2026-12-20", "start_time": "20:00", "end_time": "19:00"},
    )
    assert invalid.status_code == 422

    session_id = rows[0]["id"]
    updated = client.put(BASE + f"/projects/{project['id']}/sessions/{session_id}", json={"venue": "更新会场"})
    assert updated.status_code == 200, updated.text
    assert updated.json()[0]["venue"] == "更新会场"

    removed = client.delete(BASE + f"/projects/{project['id']}/sessions/{session_id}")
    assert removed.status_code == 200, removed.text
    assert len(removed.json()) == 1
    assert client.get(BASE + f"/projects/{project['id']}").json()["starts_on"] == "2026-12-15"


def test_session_owns_its_money_records(stage2_client) -> None:
    client, _ = stage2_client
    _login(client, "jinfenghua")
    suffix = secrets.token_hex(4)
    project = _project(client, _entity(client), f"场次费用-{suffix}")
    project_id = project["id"]
    sessions = client.post(BASE + f"/projects/{project_id}/sessions", json={"session_on": "2026-12-20", "city": "杭州"}).json()
    first = sessions[0]["id"]
    second = client.post(
        BASE + f"/projects/{project_id}/sessions", json={"session_on": "2026-12-21", "city": "恩施"}
    ).json()[-1]["id"]

    contract = client.post(
        BASE + f"/projects/{project_id}/contracts",
        json={"name": "会议收入主合同", "direction": "income", "contract_role": "income_main", "gross_amount": "100000", "status": "signed", "party_id": _contract_party(client,project["entity_id"])},
    )
    assert contract.status_code == 200, contract.text

    travel = client.post(
        BASE + "/expenses",
        json={
            "project_id": project_id,
            "session_id": first,
            "category": "travel",
            "amount": "800",
            "incurred_on": "2026-12-20",
            "description": "交通费",
        },
    )
    assert travel.status_code == 200, travel.text
    assert travel.json()[0]["session_id"] == first
    travel_id = travel.json()[0]["id"]

    payment = client.post(
        BASE + f"/projects/{project_id}/payments",
        json={"session_id": first, "direction": "out", "amount": "500", "paid_on": "2026-12-20", "counterparty": "酒店"},
    )
    assert payment.status_code == 200, payment.text
    payment_id = payment.json()[0]["id"]

    payers = client.get(BASE + f"/projects/{project_id}/expense-payers").json()
    hotel = client.post(
        BASE + "/expenses",
        json={
            "project_id": project_id,
            "session_id": first,
            "category": "accommodation",
            "amount": "1200",
            "incurred_on": "2026-12-20",
            "description": "住宿费",
            "payer_type": "employee",
            "payer_user_id": payers[0]["id"],
            "reimbursement_status": "pending",
        },
    )
    assert hotel.status_code == 200, hotel.text

    overview = client.get(BASE + f"/projects/{project_id}/sessions/{first}/overview")
    assert overview.status_code == 200, overview.text
    data = overview.json()
    assert data["session"]["id"] == first
    assert sorted(row["description"] for row in data["expenses"]) == ["交通费", "住宿费"]
    assert [row["id"] for row in data["payments"]] == [payment_id]
    assert [row["contract_role"] for row in data["contracts"]] == ["income_main"]
    assert data["invoices"] == []
    assert data["bank_transactions"] == []
    assert [row["description"] for row in data["reimbursements"]] == ["住宿费"]
    assert data["reimbursements"][0]["finance_state"] == "awaiting_submission"
    assert data["summary"]["expense_total"] == "2000.0000"
    assert data["summary"]["payment_out_total"] == "500.0000"
    assert data["summary"]["reimbursement_pending"] == "1200.0000"

    other = client.get(BASE + f"/projects/{project_id}/sessions/{second}/overview").json()
    assert other["expenses"] == []
    assert other["payments"] == []
    assert [row["contract_role"] for row in other["contracts"]] == ["income_main"]

    foreign = client.post(
        BASE + "/expenses",
        json={
            "project_id": project_id,
            "session_id": 999999,
            "category": "travel",
            "amount": "1",
            "incurred_on": "2026-12-20",
            "description": "越界费用",
        },
    )
    assert foreign.status_code == 404, foreign.text

    moved = client.put(BASE + f"/expenses/{travel_id}", json={"session_id": second})
    assert moved.status_code == 200, moved.text
    assert next(row for row in moved.json() if row["id"] == travel_id)["session_id"] == second
    moved_payment = client.put(BASE + f"/payments/{payment_id}", json={"session_id": second})
    assert moved_payment.status_code == 200, moved_payment.text
    assert moved_payment.json()[0]["session_id"] == second

    blocked = client.delete(BASE + f"/projects/{project_id}/sessions/{first}")
    assert blocked.status_code == 409, blocked.text
    blocked_second = client.delete(BASE + f"/projects/{project_id}/sessions/{second}")
    assert blocked_second.status_code == 409, blocked_second.text
