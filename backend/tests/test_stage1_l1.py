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
def stage1_client(tmp_path: Path):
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


def test_rbac_auth_master_data_and_immutable_audit(stage1_client) -> None:
    client, session_factory = stage1_client
    suffix = secrets.token_hex(3).upper()

    # 1. Unauthenticated access must fail with 401
    assert client.get("/api/v1/foundation/entities").status_code == 401

    # 2. Viewer role can read, but write endpoints must return 403
    me = _login(client, "shenji")
    assert "viewer" in me["roles"]
    assert client.get("/api/v1/foundation/currencies").status_code == 200
    deny_ent = client.post(
        "/api/v1/foundation/entities",
        json={"code": f"ENT{suffix}", "name": "无权创建主体", "taxpayer_type": "general", "base_currency": "CNY"},
    )
    assert deny_ent.status_code == 403
    deny_upload = client.post(
        "/api/v1/evidence/files/upload",
        files={"file": ("test.txt", b"viewer cannot upload", "text/plain")},
    )
    assert deny_upload.status_code == 403

    # 3. Owner role can create entities, parties, tax rates; binary floats are rejected
    _login(client, "jinfenghua")
    ent_res = client.post(
        "/api/v1/foundation/entities",
        json={
            "code": f"ENT{suffix}",
            "name": f"测试咖啡主体-{suffix}",
            "tax_id": "9133-0100-MA2K88991X",
            "taxpayer_type": "general",
            "base_currency": "CNY",
        },
    )
    assert ent_res.status_code == 201, ent_res.text
    entity_id = ent_res.json()["id"]

    party_res = client.post(
        "/api/v1/foundation/parties",
        json={
            "entity_id": entity_id,
            "code": f"SUP{suffix}",
            "name": "云南保山测试庄园",
            "party_roles": ["supplier"],
            "tax_id": "9153 0502 ma6n88",
            "default_currency": "CNY",
        },
    )
    assert party_res.status_code == 201, party_res.text
    assert party_res.json()["normalized_tax_id"] == "91530502MA6N88"

    # Binary float rejected on tax_rate
    bad_tax = client.post(
        "/api/v1/foundation/tax-rates",
        json={"code": f"FLOAT{suffix}", "name": "bad", "rate": 0.13, "effective_from": "2026-01-01"},
    )
    assert bad_tax.status_code == 422

    ok_tax = client.post(
        "/api/v1/foundation/tax-rates",
        json={"code": f"VAT3_{suffix}", "name": "测试3%", "rate": "0.03", "effective_from": "2026-01-01"},
    )
    assert ok_tax.status_code == 201, ok_tax.text
    assert ok_tax.json()["rate"] == "0.030000"

    # 4. Audit logs captured actions AND database trigger blocks UPDATE/DELETE
    logs = client.get("/api/v1/foundation/audit-logs?limit=20").json()
    actions = {item["action"] for item in logs}
    assert {"auth.login", "entity.create", "party.create", "tax_rate.create"}.issubset(actions)
    first_log_id = logs[0]["id"]

    with session_factory() as db:
        with pytest.raises(Exception, match="append-only"):
            db.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE id = :i"), {"i": first_log_id})
            db.commit()
        db.rollback()
        with pytest.raises(Exception, match="append-only"):
            db.execute(text("DELETE FROM audit_logs WHERE id = :i"), {"i": first_log_id})
            db.commit()
        db.rollback()


def test_evidence_sha256_dedup_and_six_stage_import_state_machine(stage1_client) -> None:
    client, _ = stage1_client
    suffix = secrets.token_hex(3).upper()
    _login(client, "chenhang")  # finance_clerk

    # 1. Evidence upload + SHA-256 deduplication + verified download
    payload_bytes = f"Work-OS 2.0 real bank receipt content {suffix}".encode("utf-8")
    r1 = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "bank_receipt"},
        files={"file": ("receipt.txt", payload_bytes, "text/plain")},
    )
    assert r1.status_code == 201, r1.text
    f1 = r1.json()
    assert f1["deduplicated"] is False

    r2 = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "bank_receipt"},
        files={"file": ("receipt_copy.txt", payload_bytes, "text/plain")},
    )
    assert r2.status_code == 201, r2.text
    f2 = r2.json()
    assert f2["deduplicated"] is True
    assert f2["file"]["id"] == f1["file"]["id"]
    assert f2["file"]["sha256"] == f1["file"]["sha256"]

    dl = client.get(f"/api/v1/evidence/files/{f1['file']['id']}/download")
    assert dl.status_code == 200
    assert dl.content == payload_bytes
    assert dl.headers["x-evidence-sha256"] == f1["file"]["sha256"]

    # 2. Six-stage import using real Desktop\数据 standard CSV column headers
    csv_text = (
        "交易日期,收支方向,金额,账户,流水号,币种,摘要\n"
        f"2026-12-08 12:00:01,收入,10000.00,1394,BK_{suffix}_01,CNY,天猫结算回款\n"
        f"2026-12-08 12:00:02,支出,1700.236,1394,BK_{suffix}_02,CNY,尾差预警测试\n"
    ).encode("utf-8-sig")

    up = client.post(
        "/api/v1/evidence/import-batches/upload",
        data={"batch_type": "bank_statement", "auto_process": "false"},
        files={"file": ("bank_2026.csv", csv_text, "text/csv")},
    )
    assert up.status_code == 201, up.text
    batch_id = up.json()["id"]
    assert up.json()["status"] == "uploaded"
    assert up.json()["total_rows"] == 2

    # Skipping human confirmation to post directly MUST be blocked (409)
    skip_post = client.post(f"/api/v1/evidence/import-batches/{batch_id}/post")
    assert skip_post.status_code == 409

    # Stage 3: Map (auto-maps real Chinese headers)
    mapped = client.post(
        f"/api/v1/evidence/import-batches/{batch_id}/map",
        json={"source_system": f"bank_{suffix}"},
    )
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["status"] == "mapped"

    # Stage 4: Validate -> row 2 has 3-decimal CNY amount, triggers warning
    validated = client.post(f"/api/v1/evidence/import-batches/{batch_id}/validate")
    assert validated.status_code == 200, validated.text
    assert validated.json()["status"] == "validated"
    assert validated.json()["valid_rows"] == 1
    assert validated.json()["error_rows"] == 0

    # Stage 5 confirm MUST fail while warning row is unacknowledged
    blocked_confirm = client.post(f"/api/v1/evidence/import-batches/{batch_id}/confirm", json={})
    assert blocked_confirm.status_code == 409

    # Acknowledge warning row explicitly
    detail = client.get(f"/api/v1/evidence/import-batches/{batch_id}").json()
    warn_rows = [r for r in detail["staged_rows"] if r["validation_status"] == "warning"]
    assert len(warn_rows) == 1
    ack = client.post(
        f"/api/v1/evidence/import-batches/{batch_id}/rows/{warn_rows[0]['id']}/acknowledge",
        json={"acknowledged": True},
    )
    assert ack.status_code == 200, ack.text

    # Stage 5: Confirm succeeds and records confirmed_by + confirmed_at
    confirmed = client.post(
        f"/api/v1/evidence/import-batches/{batch_id}/confirm",
        json={"note": "人工核对尾差 1700.24 通过"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["confirmed_by"] is not None
    assert confirmed.json()["confirmed_at"] is not None

    # Stage 6: Post succeeds after confirmation
    posted = client.post(f"/api/v1/evidence/import-batches/{batch_id}/post")
    assert posted.status_code == 200, posted.text
    assert posted.json()["status"] == "posted"

    # 2b. Re-uploading duplicate source_key + filename year mismatch triggers auto-dedup & cross-year warning
    dup_csv = (
        "交易日期,收支方向,金额,账户,流水号,币种,摘要\n"
        f"2026-12-08 12:00:01,收入,10000.00,1394,BK_{suffix}_01,CNY,重复回款自动去重\n"
        f"2026-12-08 12:00:03,支出,-50.00,1394,BK_{suffix}_NEW,CNY,新负数红冲测试\n"
    ).encode("utf-8-sig")
    dup_up = client.post(
        "/api/v1/evidence/import-batches/upload",
        data={"batch_type": "bank_statement"},
        files={"file": ("bank_2022_dup.csv", dup_csv, "text/csv")},
    )
    assert dup_up.status_code == 201, dup_up.text
    dup_id = dup_up.json()["id"]
    client.post(f"/api/v1/evidence/import-batches/{dup_id}/map", json={"source_system": f"bank_{suffix}_b2"})
    dup_val = client.post(f"/api/v1/evidence/import-batches/{dup_id}/validate")
    assert dup_val.status_code == 200, dup_val.text
    dup_body = dup_val.json()
    assert dup_body["error_rows"] == 0
    assert dup_body["summary_json"]["dedup_skipped_rows"] == 1
    assert dup_body["summary_json"]["warning_rows"] == 2
    assert dup_body["summary_json"]["total_amount"] == "-50.00"

    # Acknowledge all warnings in one click, then confirm & post
    ack_all = client.post(f"/api/v1/evidence/import-batches/{dup_id}/acknowledge-all")
    assert ack_all.status_code == 200, ack_all.text
    assert client.post(f"/api/v1/evidence/import-batches/{dup_id}/confirm", json={"note": "已复核去重与跨年预警"}).status_code == 200
    assert client.post(f"/api/v1/evidence/import-batches/{dup_id}/post").status_code == 200

    # 3. Direction isolation check: sales row inside invoice_input batch MUST produce error
    bad_inv_csv = (
        "发票号码,方向,往来单位,开票日期,价税合计,税额,币种,汇率,汇率日期\n"
        f"INV_{suffix}_BAD,sales,误传销项票,2026-12-08,100.00,11.50,CNY,1,2026-12-08\n"
    ).encode("utf-8-sig")
    bad_up = client.post(
        "/api/v1/evidence/import-batches/upload",
        data={"batch_type": "invoice_input", "auto_process": "false"},
        files={"file": ("bad_in.csv", bad_inv_csv, "text/csv")},
    )
    bad_id = bad_up.json()["id"]
    client.post(f"/api/v1/evidence/import-batches/{bad_id}/map", json={"source_system": f"inv_{suffix}"})
    bad_val = client.post(f"/api/v1/evidence/import-batches/{bad_id}/validate")
    assert bad_val.json()["error_rows"] == 1
    assert client.post(f"/api/v1/evidence/import-batches/{bad_id}/confirm", json={}).status_code == 409
    assert client.post(f"/api/v1/evidence/import-batches/{bad_id}/reject", json={"reason": "方向错误批次驳回清理"}).status_code == 200


def test_evidence_auto_processing_and_pure_duplicate_archive(stage1_client) -> None:
    client, _ = stage1_client
    suffix = secrets.token_hex(3).upper()
    _login(client, "jinfenghua")

    # 1. Upload tabular CSV directly to Evidence Center -> auto-archive + auto-map + auto-validate
    in_csv = (
        "发票号码,方向,往来单位,开票日期,价税合计,税额,币种\n"
        f"INV_AUTO_{suffix}_01,purchase,咖啡豆供应商A,2026-11-09,1200.00,138.05,CNY\n"
        f"INV_AUTO_{suffix}_02,purchase,包材供应商B,2026-12-02,800.00,92.04,CNY\n"
    ).encode("utf-8-sig")
    r1 = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "invoice_input"},
        files={"file": (f"进项发票_2026_{suffix}.csv", in_csv, "text/csv")},
    )
    assert r1.status_code == 201, r1.text
    body1 = r1.json()
    b1 = body1["auto_processed_batch"]
    assert b1 is not None
    assert b1["status"] == "posted"
    assert b1["summary_json"]["effective_new_rows"] == 2
    assert b1["summary_json"]["dedup_skipped_rows"] == 0
    assert b1["summary_json"]["processing_outcome"] == "ready_to_confirm"

    # One-click confirm-and-post (still records confirmed_by + posted_by)
    posted = client.post(
        f"/api/v1/evidence/import-batches/{b1['id']}/confirm-and-post",
        json={"note": "自动加工核对无误"},
    )
    assert posted.status_code == 200, posted.text
    pb = posted.json()
    assert pb["status"] == "posted"
    assert pb["confirmed_by"] is not None
    assert pb["posted_by"] is not None

    # 2. Upload 100% duplicate CSV (distinct file SHA-256) with 2022 filename -> auto-archived as dedup_archived with cross-year warning
    dup_2022_csv = (
        "发票号码,方向,往来单位,开票日期,价税合计,税额,币种\n"
        f"INV_AUTO_{suffix}_02,purchase,包材供应商B,2026-12-02,800.00,92.04,CNY\n"
        f"INV_AUTO_{suffix}_01,purchase,咖啡豆供应商A,2026-11-09,1200.00,138.05,CNY\n"
    ).encode("utf-8-sig")
    r2 = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "invoice_input"},
        files={"file": (f"进项发票_2022_重复_{suffix}.csv", dup_2022_csv, "text/csv")},
    )
    assert r2.status_code == 201, r2.text
    b2 = r2.json()["auto_processed_batch"]
    assert b2 is not None
    assert b2["status"] == "dedup_archived"
    assert b2["summary_json"]["effective_new_rows"] == 0
    assert b2["summary_json"]["dedup_skipped_rows"] == 2
    assert b2["summary_json"]["total_amount"] == "0"
    assert "2022" in (b2["summary_json"]["cross_year_warning"] or "")

    # Posting a dedup_archived batch must be blocked cleanly
    repost = client.post(f"/api/v1/evidence/import-batches/{b2['id']}/confirm-and-post", json={})
    assert repost.status_code == 409

    # 3. Partial overlap (1 dup + 1 clean new) -> pure dup auto-acknowledged, ready for 1-click confirm-and-post
    partial_csv = (
        "发票号码,方向,往来单位,开票日期,价税合计,税额,币种\n"
        f"INV_AUTO_{suffix}_01,purchase,咖啡豆供应商A,2026-11-09,1200.00,138.05,CNY\n"
        f"INV_AUTO_{suffix}_03,purchase,新供应商C,2026-12-05,500.00,57.52,CNY\n"
    ).encode("utf-8-sig")
    r3 = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "invoice_input"},
        files={"file": (f"进项发票_2026_增量_{suffix}.csv", partial_csv, "text/csv")},
    )
    assert r3.status_code == 201, r3.text
    b3 = r3.json()["auto_processed_batch"]
    assert b3["status"] == "posted"
    assert b3["summary_json"]["effective_new_rows"] == 1
    assert b3["summary_json"]["dedup_skipped_rows"] == 1
    assert b3["summary_json"]["unacked_warning_rows"] == 0
    assert b3["summary_json"]["total_amount"] == "500.00"
    assert b3["summary_json"]["processing_outcome"] == "ready_to_confirm"

    p3 = client.post(f"/api/v1/evidence/import-batches/{b3['id']}/confirm-and-post", json={})
    assert p3.status_code == 200, p3.text
    assert p3.json()["status"] == "posted"

    # 4. Evidence Center file listing includes attached processing status
    files = client.get("/api/v1/evidence/files?limit=20").json()
    matched = [f for f in files if f["id"] == r2.json()["file"]["id"]]
    assert len(matched) == 1
    assert matched[0]["processing"]["status"] == "dedup_archived"
    assert matched[0]["processing"]["dedup_skipped_rows"] == 2

def test_original_archive_batch_summary_and_original_grid(stage1_client) -> None:
    client, _ = stage1_client
    _login(client, "chenhang")
    suffix = secrets.token_hex(3).upper()
    original = (
        "交易日期,收支方向,金额,账户,流水号,币种,摘要,原始扩展列\n"
        f"2026-12-01,收入,100.00,1394,BK-{suffix},CNY,客户回款,  保留空格  \n"
    ).encode("utf-8-sig")

    uploaded = client.post(
        "/api/v1/evidence/files/upload",
        data={"file_category": "bank_statement", "auto_process": "true"},
        files={"file": (f"银行流水-{suffix}.csv", original, "text/csv")},
    )
    assert uploaded.status_code == 201, uploaded.text
    file_id = uploaded.json()["file"]["id"]
    batch_id = uploaded.json()["auto_processed_batch"]["id"]

    archive = client.get("/api/v1/evidence/archive-batches?category=bank").json()
    file_page = client.get("/api/v1/evidence/archive-batches", params={
        "category": "bank", "files_only": "true", "verify_storage": "false", "limit": 1
    }).json()
    assert len({row["file"]["id"] for row in file_page["items"]}) == 1
    assert file_page["total"] >= 1
    next_page = client.get("/api/v1/evidence/archive-batches", params={
        "category": "bank", "files_only": "true", "verify_storage": "false", "limit": 1, "offset": 1
    }).json()
    assert not ({row["file"]["id"] for row in file_page["items"]} &
                {row["file"]["id"] for row in next_page["items"]})
    item = next(row for row in archive["items"] if row["batch"] and row["batch"]["id"] == batch_id)

    other_archive = client.get("/api/v1/evidence/archive-batches?category=other").json()
    assert all(row["file"]["id"] != file_id for row in other_archive["items"])
    sale_archive = client.get("/api/v1/evidence/archive-batches?category=sale").json()
    assert sale_archive["total"] == 0
    assert sale_archive["items"] == []
    assert client.get("/api/v1/evidence/archive-batches?category=unknown_category").status_code == 422
    assert item["original_summary"]["record_count"] == 1
    assert item["original_summary"]["date_start"] == "2026-12-01"
    assert item["original_summary"]["date_end"] == "2026-12-01"
    assert item["original_summary"]["amounts"]["CNY"] == {"收入": "100.00", "支出": "0"}

    grid = client.get(f"/api/v1/evidence/files/{file_id}/original-grid?offset=0&limit=10").json()
    assert grid["rows"][0] == ["交易日期", "收支方向", "金额", "账户", "流水号", "币种", "摘要", "原始扩展列"]
    assert grid["rows"][1][-1] == "  保留空格  "
    assert grid["total_rows"] == 2

    downloaded = client.get(f"/api/v1/evidence/files/{file_id}/download")
    assert downloaded.status_code == 200
    assert downloaded.content == original

    # Resolve this entity-less batch so subsequent period-close tests in shared DB see no unresolved global imports
    assert client.post(
        f"/api/v1/evidence/import-batches/{batch_id}/confirm-and-post",
        json={"note": "原件归档测试入库清理", "acknowledge_warnings": True},
    ).status_code == 200

