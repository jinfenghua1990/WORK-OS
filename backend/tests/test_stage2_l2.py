from __future__ import annotations

import secrets
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.core.config import get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.core.storage import LocalStorageBackend
from app.main import create_app
from app.modules.evidence.router import get_storage


@pytest.fixture()
def stage2_client(tmp_path: Path):
    settings = get_settings()
    test_db_url = settings.test_database_url or settings.database_url
    assert "workos_v2_test" in test_db_url

    test_engine = build_engine(test_db_url)
    test_session_factory = build_session_factory(test_engine)
    storage = LocalStorageBackend(tmp_path / "storage")

    def override_get_db():
        db = test_session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app(settings)
    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage] = lambda: storage

    try:
        with TestClient(app) as client:
            yield client, test_session_factory
    finally:
        test_engine.dispose()


def _login(client: TestClient, username: str, password: str = "WorkOS2026!") -> dict:
    res = client.post("/api/v1/foundation/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return res.json()


def test_stage2_l2_journals_dual_approval_cny_settlement_and_hard_close(stage2_client) -> None:
    client, session_factory = stage2_client
    suffix = secrets.token_hex(3).upper()

    # Setup isolated entity & party for this test run
    _login(client, "jinfenghua")
    ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"L2E{suffix}", "name": f"L2测试主体-{suffix}", "taxpayer_type": "general", "base_currency": "CNY"},
    )
    assert ent.status_code == 201, ent.text
    entity_id = ent.json()["id"]

    data = {
        "entity_id": entity_id,
        "code": f"P{suffix}",
        "name": f"海外咖啡豆客户-{suffix}",
        "party_roles": ["customer", "supplier"],
        "default_currency": "USD",
    }
    rejected = client.post("/api/v1/foundation/parties", json=data)
    assert rejected.status_code == 400 and rejected.json()["code"] == "CNY_REQUIRED"
    data["default_currency"] = "CNY"
    party = client.post("/api/v1/foundation/parties", json=data)
    assert party.status_code == 201, party.text
    party_id = party.json()["id"]

    # 1. Verify seeded standard Chart of Accounts
    accounts = client.get("/api/v1/ledger/accounts").json()
    acc_by_code = {a["code"]: a["id"] for a in accounts}
    assert {"1002", "1122", "2202", "4001", "5001", "5602", "560302"}.issubset(acc_by_code.keys())

    # Open periods 2026-10 (opening) and 2026-11
    p10 = client.post("/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": "2026-10", "is_opening": True})
    assert p10.status_code == 201, p10.text
    p10_id = p10.json()["id"]
    p11 = client.post("/api/v1/ledger/periods", json={"entity_id": entity_id, "period_ym": "2026-11", "is_opening": False})
    assert p11.status_code == 201, p11.text
    p11_id = p11.json()["id"]

    # 2. Unbalanced journal entry MUST be rejected on submit & direct post
    bad_je = client.post(
        "/api/v1/ledger/journals",
        json={
            "entity_id": entity_id,
            "entry_date": "2026-10-15",
            "entry_type": "manual",
            "description": "借贷不平测试",
            "lines": [
                {"account_id": acc_by_code["1002"], "orig_debit": "1000.00", "orig_credit": "0", "currency_code": "CNY"},
                {"account_id": acc_by_code["4001"], "orig_debit": "0", "orig_credit": "900.00", "currency_code": "CNY"},
            ],
        },
    )
    assert bad_je.status_code == 201, bad_je.text
    bad_je_id = bad_je.json()["id"]
    assert client.post(f"/api/v1/ledger/journals/{bad_je_id}/submit-approval", json={}).status_code == 409
    assert client.post(f"/api/v1/ledger/journals/{bad_je_id}/post").status_code == 409

    # Binary float rejected (422)
    float_je = client.post(
        "/api/v1/ledger/journals",
        json={
            "entity_id": entity_id,
            "entry_date": "2026-10-15",
            "entry_type": "manual",
            "description": "float拦截",
            "lines": [
                {"account_id": acc_by_code["1002"], "orig_debit": 100.5, "orig_credit": "0"},
                {"account_id": acc_by_code["4001"], "orig_debit": "0", "orig_credit": "100.50"},
            ],
        },
    )
    assert float_je.status_code == 422

    # 3. Normative Opening Entry requires real archived evidence file
    no_ev = client.post(
        "/api/v1/ledger/journals",
        json={
            "entity_id": entity_id,
            "entry_date": "2026-10-01",
            "entry_type": "opening",
            "description": "无原件期初单据拦截测试",
            "lines": [
                {"account_id": acc_by_code["1002"], "orig_debit": "50000.00", "orig_credit": "0"},
                {"account_id": acc_by_code["4001"], "orig_debit": "0", "orig_credit": "50000.00"},
            ],
        },
    )
    assert no_ev.status_code == 400

    ev_res = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "general", "entity_id": str(entity_id), "auto_process": "false"},
        files={"file": (f"opening_bank_{suffix}.txt", f"Bank opening proof {suffix}".encode(), "text/plain")},
    )
    assert ev_res.status_code == 201, ev_res.text
    ev_id = ev_res.json()["file"]["id"]

    open_je = client.post(
        "/api/v1/ledger/journals",
        json={
            "entity_id": entity_id,
            "entry_date": "2026-10-01",
            "entry_type": "opening",
            "description": "2026-10 规范期初实收资本入账",
            "evidence_file_id": ev_id,
            "lines": [
                {"account_id": acc_by_code["1002"], "orig_debit": "50000.00", "orig_credit": "0"},
                {"account_id": acc_by_code["4001"], "orig_debit": "0", "orig_credit": "50000.00"},
            ],
        },
    )
    assert open_je.status_code == 201, open_je.text
    open_je_id = open_je.json()["id"]

    # Submit by jinfenghua -> jinfenghua CANNOT self-approve (403)
    sub_apr = client.post(f"/api/v1/ledger/journals/{open_je_id}/submit-approval", json={"note": "期初提交审批"})
    assert sub_apr.status_code == 201, sub_apr.text
    apr_id = sub_apr.json()["id"]

    self_approve = client.post(f"/api/v1/ledger/approvals/{apr_id}/approve", json={"note": "尝试自审"})
    assert self_approve.status_code == 403

    # Verify DB-level CHECK constraint approved_by <> requested_by directly
    with session_factory() as db:
        with pytest.raises(Exception):
            db.execute(
                text("UPDATE approval_requests SET approved_by = requested_by, status = 'approved' WHERE id = :id"),
                {"id": apr_id},
            )
            db.commit()
        db.rollback()

    # Different approver (limin) approves -> journal posts cleanly
    _login(client, "limin")
    ok_apr = client.post(f"/api/v1/ledger/approvals/{apr_id}/approve", json={"note": "核对银行期初原件一致，批准过账"})
    assert ok_apr.status_code == 200, ok_apr.text
    assert ok_apr.json()["status"] == "approved"

    # Verify posted journal immutability trigger in PostgreSQL
    with session_factory() as db:
        with pytest.raises(Exception, match="immutable"):
            db.execute(text("UPDATE journal_entries SET description = 'tampered' WHERE id = :id"), {"id": open_je_id})
            db.commit()
        db.rollback()
        with pytest.raises(Exception, match="immutable"):
            db.execute(text("DELETE FROM journal_lines WHERE entry_id = :id"), {"id": open_je_id})
            db.commit()
        db.rollback()

    # 4. Reversal (红冲) creates balanced mirror entry & marks original reversed
    # First create a manual adjustment in 2026-11, approve it, then reverse it
    _login(client, "chenhang")
    business_line = client.get("/api/v1/foundation/business-lines").json()[0]["id"]
    adj_je = client.post(
        "/api/v1/ledger/journals",
        json={
            "entity_id": entity_id,
            "entry_date": "2026-11-05",
            "entry_type": "manual",
            "description": "误计管理费测试凭证",
            "lines": [
                {"account_id": acc_by_code["5602"], "business_line_id": business_line, "orig_debit": "200.00", "orig_credit": "0"},
                {"account_id": acc_by_code["1002"], "orig_debit": "0", "orig_credit": "200.00"},
            ],
        },
    ).json()
    adj_apr = client.post(f"/api/v1/ledger/journals/{adj_je['id']}/submit-approval", json={}).json()
    _login(client, "jinfenghua")
    assert client.post(f"/api/v1/ledger/approvals/{adj_apr['id']}/approve", json={}).status_code == 200
    rev = client.post(
        f"/api/v1/ledger/journals/{adj_je['id']}/reverse",
        json={"reversal_date": "2026-11-06", "reason": "科目归类错误红字冲销"},
    )
    assert rev.status_code == 201, rev.text
    assert rev.json()["entry_type"] == "reversal"
    assert rev.json()["status"] == "posted"

    # 5. RMB only, including partial settlement and overpayment checks
    data = {
        "item_type": "ar",
        "entity_id": entity_id,
        "party_id": party_id,
        "doc_date": "2026-11-10",
        "due_date": "2026-12-10",
        "currency_code": "USD",
        "orig_amount": "1000.00",
        "exchange_rate": "1",
        "memo": "出口咖啡豆应收",
        "auto_post_journal": True,
    }
    rejected = client.post("/api/v1/ledger/subledger-items", json=data)
    assert rejected.status_code == 400 and rejected.json()["code"] == "CNY_REQUIRED"
    data["currency_code"] = "CNY"
    ar_item = client.post("/api/v1/ledger/subledger-items", json=data)
    assert ar_item.status_code == 201, ar_item.text
    ar_id = ar_item.json()["id"]
    assert ar_item.json()["base_amount"] == "1000.00"

    data = {"settlement_date": "2026-11-15", "settled_orig_amount": "400.00", "settlement_rate": "7.30000000"}
    rejected = client.post(f"/api/v1/ledger/subledger-items/{ar_id}/settle", json=data)
    assert rejected.status_code == 400 and rejected.json()["code"] == "BASE_CURRENCY_RATE_INVALID"
    data["settlement_rate"] = "1"
    stl1 = client.post(f"/api/v1/ledger/subledger-items/{ar_id}/settle", json=data)
    assert stl1.status_code == 201, stl1.text
    assert stl1.json()["bank_base_amount"] == "400.00"
    assert stl1.json()["book_base_amount"] == "400.00"
    assert stl1.json()["realized_fx_diff"] == "0.00"

    # Over-settlement blocked (700 > remaining 600)
    assert (
        client.post(
            f"/api/v1/ledger/subledger-items/{ar_id}/settle",
            json={"settlement_date": "2026-11-16", "settled_orig_amount": "700.00", "settlement_rate": "1"},
        ).status_code
        == 409
    )

    stl2 = client.post(
        f"/api/v1/ledger/subledger-items/{ar_id}/settle",
        json={"settlement_date": "2026-11-20", "settled_orig_amount": "600.00", "settlement_rate": "1"},
    )
    assert stl2.status_code == 201, stl2.text
    assert stl2.json()["realized_fx_diff"] == "0.00"

    ap_item = client.post(
        "/api/v1/ledger/subledger-items",
        json={
            "item_type": "ap",
            "entity_id": entity_id,
            "party_id": party_id,
            "doc_date": "2026-11-12",
            "currency_code": "CNY",
            "orig_amount": "500.00",
            "exchange_rate": "1",
            "memo": "进口生豆应付",
            "auto_post_journal": True,
        },
    ).json()
    stl_ap = client.post(
        f"/api/v1/ledger/subledger-items/{ap_item['id']}/settle",
        json={"settlement_date": "2026-11-25", "settled_orig_amount": "500.00", "settlement_rate": "1"},
    )
    assert stl_ap.status_code == 201, stl_ap.text
    assert stl_ap.json()["bank_base_amount"] == "500.00"
    assert stl_ap.json()["book_base_amount"] == "500.00"
    assert stl_ap.json()["realized_fx_diff"] == "0.00"

    # Trial balance must be strictly balanced
    tb = client.get(f"/api/v1/ledger/trial-balance?entity_id={entity_id}").json()
    assert tb["balanced"] is True
    assert tb["total_debit"] == tb["total_credit"]

    # 6. Hard Period Close: blocked while draft bad_je exists in 2026-10!
    chk10 = client.get(f"/api/v1/ledger/periods/{p10_id}/close-check").json()
    assert chk10["can_close"] is False
    assert client.post(f"/api/v1/ledger/periods/{p10_id}/request-close", json={}).status_code == 409

    # Also 2026-11 close blocked because prior period 2026-10 is still open
    chk11 = client.get(f"/api/v1/ledger/periods/{p11_id}/close-check").json()
    assert chk11["can_close"] is False

    # Delete the draft bad_je via API (drafts are deletable; posted entries remain immutable)
    assert client.delete(f"/api/v1/ledger/journals/{bad_je_id}").status_code == 200
    assert client.delete(f"/api/v1/ledger/journals/{open_je_id}").status_code == 409

    chk10_ok = client.get(f"/api/v1/ledger/periods/{p10_id}/close-check").json()
    assert chk10_ok["can_close"] is True, chk10_ok

    # Request close by chenhang, approve by limin -> 2026-10 locked
    _login(client, "chenhang")
    close_req = client.post(f"/api/v1/ledger/periods/{p10_id}/request-close", json={"note": "2026-10结账申请"})
    assert close_req.status_code == 201, close_req.text
    _login(client, "limin")
    close_ok = client.post(f"/api/v1/ledger/approvals/{close_req.json()['id']}/approve", json={"note": "同意硬关账"})
    assert close_ok.status_code == 200, close_ok.text

    # 7. Closed period HARD BLOCKS any write operation into 2026-10
    blocked_je = client.post(
        "/api/v1/ledger/journals",
        json={
            "entity_id": entity_id,
            "entry_date": "2026-10-28",
            "entry_type": "manual",
            "description": "向已关账期间强写测试",
            "lines": [
                {"account_id": acc_by_code["1002"], "orig_debit": "10.00", "orig_credit": "0"},
                {"account_id": acc_by_code["5001"], "orig_debit": "0", "orig_credit": "10.00"},
            ],
        },
    )
    assert blocked_je.status_code == 409
    assert blocked_je.json()["code"] == "PERIOD_CLOSED"
