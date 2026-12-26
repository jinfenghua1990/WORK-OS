from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
import pytest

from app.core.database import get_db
from app.core.login_limits import LoginAttemptLimiter
from app.core.errors import AppError
from app.main import create_app
from app.modules.foundation import service


def test_login_attempts_are_bounded_and_expire(monkeypatch):
    monkeypatch.setattr("app.core.login_limits.monotonic", lambda: 100.0)
    limit = LoginAttemptLimiter(limit=2, window=10, capacity=2)
    assert limit.allow("alice")
    assert limit.allow(" alice ")
    assert not limit.allow("alice")
    assert limit.allow("bob")
    assert not limit.allow("charlie")
    limit.reset("bob")
    assert limit.allow("charlie")
    monkeypatch.setattr("app.core.login_limits.monotonic", lambda: 111.0)
    assert limit.allow("alice")


def test_login_throttle_response(monkeypatch):
    app = create_app()
    app.state.login_attempts = LoginAttemptLimiter(limit=2)
    app.dependency_overrides[get_db] = lambda: Mock()
    authenticate = Mock(side_effect=AppError("INVALID_CREDENTIALS", "invalid", status_code=401))
    monkeypatch.setattr(service, "authenticate_user", authenticate)
    with TestClient(app) as client:
        body = {"username": "alice", "password": "badpassword"}
        assert client.post("/api/v1/foundation/auth/login", json=body).status_code == 401
        assert client.post("/api/v1/foundation/auth/login", json=body).status_code == 401
        assert client.post("/api/v1/foundation/auth/login", json=body).status_code == 429
        assert authenticate.call_count == 2


def test_health_reports_database_failure():
    db = Mock()
    db.execute.side_effect = OperationalError("SELECT 1", {}, Exception("unreachable"))
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        response = client.get("/api/v1/health")
    assert response.status_code == 503
    assert response.json()["db_ok"] is False
    assert response.json()["status"] == "degraded"
    db.rollback.assert_called_once()


def test_spa_unknown_api_is_json_404():
    if not (Path(__file__).resolve().parents[2] / "frontend/dist/index.html").is_file():
        pytest.skip("Run frontend build before checking SPA routing")
    app = create_app()
    app.dependency_overrides[get_db] = lambda: Mock()
    with TestClient(app) as client:
        res = client.get("/api/v1/does-not-exist")
        assert res.status_code == 404
        assert res.json()["code"] == "API_NOT_FOUND"
        page = client.get("/coffee/sales")
        assert page.status_code == 200
        assert page.headers["content-type"].startswith("text/html")
        assert page.headers["cache-control"] == "private, no-store"



def test_authenticated_monitor_shows_production_runtime_without_connection_details(monkeypatch):
    from app.core.config import get_settings
    from app.modules.foundation.deps import get_current_user

    monkeypatch.setenv("K_SERVICE", "work-os-production")
    monkeypatch.setenv("K_REVISION", "work-os-production-00002")
    monkeypatch.setenv("DEPLOY_REGION", "asia-east1")
    monkeypatch.setenv("APP_RELEASE_SHA", "abcdef1234567890")
    monkeypatch.setenv("PORT", "8087")
    settings = get_settings().model_copy(update={
        "app_env": "production",
        "database_url": "postgresql+psycopg://example:secret@db.moltgkfigzzpnpcbhmxt.supabase.co/postgres?sslmode=require",
        "raw_database_url": "postgresql+psycopg://example:secret@db.zkklsljbsnxxdjaydbxt.supabase.co/postgres?sslmode=require",
        "raw_db_enabled": True,
        "storage_backend": "r2",
        "r2_bucket": "work-os-production",
        "r2_endpoint_url": "https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com",
    })
    # The production-shaped fixture must never open a real cloud connection.
    raw_engine = MagicMock()
    raw_engine.connect.return_value.__enter__.return_value.execute.return_value.scalar_one.return_value = 1_000_000
    monkeypatch.setattr("app.core.capacity.get_raw_engine", lambda _: raw_engine)
    app = create_app(settings)
    db = Mock()
    db.execute.return_value.mappings.return_value.one.return_value = {
        "db_version": "18.1",
        "db_size": "42 MB",
        "db_size_bytes": 42_000_000,
        "conn_total": 0,
        "conn_active": 0,
        "conn_idle": 0,
        "import_batches_total": 0,
        "import_batches_attention": 0,
        "pending_approvals": 0,
        "audit_logs_total": 0,
        "latest_audit_at": None,
        "revision": "0034_advance_split",
    }
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as client:
        assert client.get("/api/v1/system/monitor").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: Mock()
        response = client.get("/api/v1/system/monitor")
        assert response.status_code == 200
        data = response.json()
        assert data["app_port"] == 8087
        assert data["db"]["version"] == "18.1"
        assert data["capacity"]["business"]["used_bytes"] == 42_000_000
        assert data["capacity"]["business"]["used_pct"] == 8.4
        assert data["alembic_revision"] == "0034_advance_split"
        runtime = data["runtime"]
        assert runtime["environment"] == "production"
        assert runtime["server"] == "Google Cloud Run"
        assert runtime["storage"] == "Cloudflare R2"
        assert runtime["database"] == "Supabase PostgreSQL"
        assert runtime["revision"] == "work-os-production-00002"
        assert runtime["release"] == "abcdef1234567890"
        assert runtime["runtime"].startswith("Python ")
        assert "moltgkfigzzpnpcbhmxt" not in response.text and "secret" not in response.text


def test_runtime_local_install_does_not_claim_neon_or_cloud_run(monkeypatch):
    from app.core.config import get_settings
    from app.main import runtime_details

    for key in ("K_SERVICE", "K_REVISION", "DEPLOY_REGION", "APP_RELEASE_SHA"):
        monkeypatch.delenv(key, raising=False)
    settings = get_settings().model_copy(update={
        "app_env": "development",
        "database_url": "postgresql+psycopg://example:secret@localhost/workos",
        "storage_backend": "local",
    })
    runtime = runtime_details(settings)
    assert runtime["environment"] == "development"
    assert runtime["database"] == "PostgreSQL"
    assert runtime["server"] != "Google Cloud Run"
    assert runtime["revision"] is None and runtime["storage_protocol"] is None


def test_architecture_r2_upload_rejects_local_and_parses_original_without_auto_posting(monkeypatch):
    import asyncio
    from datetime import datetime, timezone
    from io import BytesIO
    from types import SimpleNamespace
    from fastapi import UploadFile
    from app.modules.evidence.router import upload_evidence_file
    from app.modules.evidence import service as evidence_service

    archive = Mock(return_value=(SimpleNamespace(
        id=1, entity_id=None, sha256="a" * 64, storage_backend="r2",
        object_key="originals/aa/aa/" + "a" * 64, original_filename="bank.csv",
        content_type="text/csv", byte_size=5, file_category="bank_statement",
        uploaded_by=1, verified_at=None, created_at=datetime.now(timezone.utc),
    ), False))
    now = datetime.now(timezone.utc)
    process = Mock(return_value=SimpleNamespace(
        id=8, batch_code="RAW-TEST", entity_id=None, batch_type="archive_raw",
        evidence_file_id=1, template_id=None, status="uploaded",
        total_rows=1, valid_rows=0, error_rows=0, summary_json={}, created_by=1,
        confirmed_by=None, confirmed_at=None, posted_by=None, posted_at=None,
        rejected_reason=None, created_at=now, updated_at=now,
    ))
    monkeypatch.setattr(evidence_service, "archive_evidence_file", archive)
    monkeypatch.setattr(evidence_service, "process_archived_evidence_file", process)
    kwargs = dict(file_category="bank_statement", entity_id=None, auto_process=True,
                  require_r2=True, period_code="2026-11", actor=Mock(), db=Mock())
    with pytest.raises(AppError) as exc:
        asyncio.run(upload_evidence_file(
            file=UploadFile(BytesIO("交易日期,金额\n2026-11-15,1\n".encode()), filename="bank.csv"),
            storage=SimpleNamespace(backend_name="local"), **kwargs))
    assert exc.value.code == "R2_REQUIRED"
    archive.assert_not_called()
    result = asyncio.run(upload_evidence_file(
        file=UploadFile(BytesIO("交易日期,金额\n2026-11-15,1\n".encode()), filename="bank.csv"),
        storage=SimpleNamespace(backend_name="r2"), **kwargs))
    assert result.file.storage_backend == "r2"
    assert result.auto_processed_batch.batch_type == "archive_raw"
    assert result.auto_processed_batch.status == "uploaded"
    assert result.archive_parse_error is None
    archive.assert_called_once()
    assert process.call_count == 2
    assert process.call_args_list[0].kwargs["batch_type"] == "archive_raw"
    assert process.call_args_list[0].kwargs["auto_process"] is False
    assert process.call_args_list[1].kwargs["batch_type"] == "bank_statement"
    assert process.call_args_list[1].kwargs["auto_process"] is True

    process.side_effect = AppError("ARCHIVE_PARSE_FAILED", "cannot parse")
    failed = asyncio.run(upload_evidence_file(
        file=UploadFile(BytesIO("\u4ea4\u6613\u65e5\u671f,\u91d1\u989d\n2026-11-15,1\n".encode()), filename="bank.csv"),
        storage=SimpleNamespace(backend_name="r2"), **kwargs))
    assert failed.file.id == result.file.id and failed.auto_processed_batch is None
    assert failed.archive_parse_error == "cannot parse"
    kwargs["db"].rollback.assert_called_once()


def test_original_period_policy_rejects_mixed_or_missing_dates():
    from app.modules.evidence.periods import inspect_upload, inferred_code
    from datetime import date
    def check(text, period):
        return inspect_upload(text.encode(), "bank.csv", "bank_statement", period)
    result = check("交易日期,金额\n2026-10-31,1\n", "INIT")
    assert result["period_end"] == date(2026,10,31)
    result = check("交易日期,金额\n2026-11-30,1\n", "2026-11")
    assert result["period_rows"] == 1
    for data, code in [
        ("交易日期,金额\n2026-11-01,1\n", "INIT"),
        ("交易日期,金额\n2026-10-31,1\n2026-11-01,2\n", "2026-11"),
        ("交易日期,金额\n2026-12-01,1\n", "2026-11"),
        ("交易日期,金额\n,1\n", "2026-11"),
        ("交易日期,金额\n2026-10-31,1\n", "2026-10"),
    ]:
        with pytest.raises(AppError):
            check(data, code)
    assert inferred_code(date(2026,10,31),date(2026,11,1)) == "MIXED"
    assert inferred_code(date(2026,1,1),date(2026,10,31)) == "INIT"


def test_period_auto_inference_uses_file_dates_and_blocks_mixed():
    from app.modules.evidence.periods import inspect_upload
    def read(body, code=None):
        return inspect_upload(body.encode(), "bank.csv", "bank_statement", code)
    assert read("交易日期,金额\n2026-10-31,1\n")["period_code"] == "INIT"
    assert read("交易日期,金额\n2026-11-02,1\n2026-11-29,2\n")["period_code"] == "2026-11"
    assert read("交易日期,金额\n2026-12-01,1\n")["period_code"] == "2026-12"
    for body in ["交易日期,金额\n2026-10-31,1\n2026-11-01,2\n", "交易日期,金额\n2026-11-30,1\n2026-12-01,2\n"]:
        assert read(body)["period_code"] == "MIXED"
    with pytest.raises(AppError):
        read("交易日期,金额\n,1\n")
    with pytest.raises(AppError):
        read("交易日期,金额\n2026-11-30,1\n", "2026-12")


def test_quick_import_detects_types_from_contents():
    from types import SimpleNamespace
    from io import BytesIO
    from openpyxl import Workbook
    from app.modules.evidence.periods import detect_category, inspect_upload
    from test_invoice_workbook import workbook
    entity = SimpleNamespace(id=42, name="本公司", tax_id="A")
    bank = "交易日期,流水号,金额\n2026-11-20,ABC,10\n".encode()
    assert detect_category(bank, "任意.csv", []) == ("bank_statement", None)
    assert inspect_upload(bank, "任意.csv", "bank_statement")["period_code"] == "2026-11"
    assert detect_category(workbook("input"), "任意.xlsx", [entity]) == ("invoice_input", 42)
    assert detect_category(workbook("output"), "任意.xlsx", [entity]) == ("invoice_output", 42)
    wb = Workbook()
    wb.active.append(["订单号","下单时间","销售渠道","货品编码","分摊后金额"])
    wb.active.append(["A","2026-11-20","店铺","SKU1",40.7])
    buf = BytesIO()
    wb.save(buf)
    with pytest.raises(AppError, match="原版"):
        detect_category(buf.getvalue(), "任意.xlsx", [])
    from test_sales_original_template import workbook as sales_workbook
    assert detect_category(sales_workbook([40.7]), "任意.xlsx", []) == ("sales_ledger", None)
    assert inspect_upload(sales_workbook([40.7]), "任意.xlsx", "sales_ledger")["period_code"] == "2026-11"
    with pytest.raises(AppError):
        detect_category(workbook("input"), "销项.xlsx", [])
    with pytest.raises(AppError):
        detect_category(b"x,y\n1,2\n", "销售单.csv", [])


def test_resume_mapped_batch_stops_at_unreviewed_warning(monkeypatch):
    from app.modules.evidence import service as evidence
    db = Mock()
    db.scalar.return_value = 11
    batch = Mock(id=1, status="mapped", error_rows=0)
    checked = Mock(id=1, status="validated", error_rows=0)
    monkeypatch.setattr(evidence, "validate_import_batch", Mock(return_value=checked))
    confirm = Mock()
    monkeypatch.setattr(evidence, "confirm_import_batch", confirm)
    assert evidence._resume_batch(db, batch, Mock(), Mock(), "sales_ledger") is checked
    confirm.assert_not_called()


def test_r2_sales_resume_posts_and_syncs_only_once(monkeypatch):
    from app.modules.evidence import service as evidence
    from app.modules.coffee import service as coffee
    db = Mock()
    batch = Mock(id=42, batch_type="sales_ledger", status="validated", error_rows=0,
                 entity_id=None, summary_json={})
    db.scalar.side_effect = [None, batch, batch]
    db.scalars.return_value.all.return_value = [7]
    def confirm(*args, **kwargs):
        batch.status = "confirmed"
        return batch
    monkeypatch.setattr(evidence, "confirm_import_batch", confirm)
    monkeypatch.setattr(evidence, "write_audit_log", Mock())
    sync = Mock(return_value=Mock(orders_created=732, orders_skipped_duplicate=0,
                                  model_dump=lambda: {"orders_created": 732}))
    monkeypatch.setattr(coffee, "sync_sales_ledger_from_imports", sync)
    store, actor = Mock(backend_name="r2"), Mock()
    for _ in range(2):
        result = evidence._resume_batch(db, batch, actor, store, "sales_ledger")
        assert result.status == "posted"
        assert result.summary_json["business_sync"]["orders_created"] == 732
    sync.assert_called_once_with(db, entity_id=7, batch_ids=[42], actor=actor, storage=store, commit=False)
    db.commit.assert_called_once()


def test_r2_post_does_not_commit_on_business_failure(monkeypatch):
    from app.modules.evidence import service as evidence
    from app.modules.treasury import service as treasury
    db = Mock()
    db.scalar.return_value = Mock(id=1, status="confirmed", entity_id=2, batch_type="bank_statement")
    monkeypatch.setattr(treasury, "sync_from_posted_imports", Mock(side_effect=RuntimeError("failed")))
    with pytest.raises(RuntimeError, match="failed"):
        evidence.post_import_batch(db, batch_id=1, actor=Mock(), storage=Mock(backend_name="r2"))
    db.commit.assert_not_called()


def test_archive_batches_category_filter_blocks_legacy_sale_and_unknown(monkeypatch):
    import importlib

    from sqlalchemy.dialects import postgresql

    from app.core.errors import AppError
    evidence_router = importlib.import_module("app.modules.evidence.router")

    monkeypatch.setattr(evidence_router, "_audit_evidence_read", Mock())
    actor = Mock(roles={"owner"})
    storage = Mock()

    with pytest.raises(AppError) as exc:
        evidence_router.archive_batches(
            category="unknown_category", offset=0, limit=50, year=None,
            period="all", search="", status="all", processing=False,
            actor=actor, db=Mock(), storage=storage,
        )
    assert exc.value.status_code == 422

    def _run_with_capture(category: str):
        captured = []

        def _execute(stmt):
            captured.append(str(stmt.compile(dialect=postgresql.dialect())))
            return Mock(scalar_one=Mock(return_value=0), all=Mock(return_value=[]))

        db = Mock()
        db.execute.side_effect = _execute
        res = evidence_router.archive_batches(
            category=category, offset=0, limit=50, year=None,
            period="all", search="", status="all", processing=False,
            actor=actor, db=db, storage=storage,
        )
        return res, captured

    sale_res, sale_sqls = _run_with_capture("sale")
    assert sale_res["total"] == 0
    assert sale_res["items"] == []
    assert any(("false" in sql.lower() or "0 = 1" in sql) for sql in sale_sqls)

    other_res, other_sqls = _run_with_capture("other")
    assert other_res["total"] == 0
    assert other_res["items"] == []
    assert any("not in" in sql.lower() for sql in other_sqls)


def test_evidence_removal_execute_purges_unreferenced_storage_after_commit(monkeypatch):
    from app.core.errors import AppError
    from app.modules.evidence import removal

    storage = Mock(backend_name="r2")
    owner = Mock(id=1, username="owner", roles={"owner"}, ip_address="127.0.0.1")
    non_owner = Mock(id=2, username="clerk", roles={"finance_clerk"}, ip_address="127.0.0.1")

    with pytest.raises(AppError) as err_role:
        removal.execute(Mock(), storage, [1], "a" * 64, "确认删除", "误传", non_owner)
    assert err_role.value.status_code == 403

    with pytest.raises(AppError) as err_confirm:
        removal.execute(Mock(), storage, [1], "a" * 64, "错误确认词", "误传", owner)
    assert err_confirm.value.code == "EVIDENCE_REMOVE_CONFIRMATION"

    monkeypatch.setattr(removal, "_lock", Mock())
    monkeypatch.setattr(removal, "write_audit_log", Mock())

    f1 = Mock(id=1, original_filename="a.xlsx", storage_backend="r2", object_key="原始凭证/银行流水/2026-11/a.xlsx")
    f2 = Mock(id=2, original_filename="b.xlsx", storage_backend="r2", object_key="原始凭证/银行流水/2026-11/b.xlsx")
    impact = {
        "bank_transactions": 2, "invoices": 0, "sales_orders": 0,
        "goods_receipts": 0, "inventory_lots": 0, "inventory_movements": 0, "items": 0,
    }
    plan = {
        "file_ids": [1, 2], "files": [], "batch_count": 1, "raw_rows": 2, "staged_rows": 2,
        "link_count": 1, "business_impact": impact, "can_remove": True, "blockers": [],
        "original_object_retained": False, "fingerprint": "f" * 64,
    }
    snapshot = {"files": [{"id": 1}, {"id": 2}]}
    targets = {
        "bank_tx_ids": [10, 11], "invoice_ids": [], "sales_order_ids": [],
        "receipt_ids": [], "lot_ids": [], "movement_ids": [],
        "deletable_ps_ids": [], "strip_ps_ids": [], "deletable_item_ids": [],
    }
    monkeypatch.setattr(removal, "_plan", Mock(return_value=(plan, [f1, f2], [9], snapshot, targets)))

    events = []
    db = Mock()
    db.scalars.return_value.all.return_value = [f2.object_key]
    db.commit.side_effect = lambda: events.append("commit")
    storage.delete_object.side_effect = lambda key: (events.append(("delete", key)), True)[1]

    res = removal.execute(db, storage, [1, 2], "f" * 64, "确认删除", "删除测试文件", owner)
    assert res["removed_files"] == 2
    assert res["business_impact"] == impact
    assert res["deleted_storage_objects"] == 1
    assert res["storage_delete_warnings"] == []
    assert events == ["commit", ("delete", f1.object_key)]

    events.clear()
    db2 = Mock()
    db2.scalars.return_value.all.return_value = []
    db2.commit.side_effect = lambda: events.append("commit")
    storage_err = Mock(backend_name="r2")
    storage_err.delete_object.side_effect = RuntimeError("r2 down")

    res_warn = removal.execute(db2, storage_err, [1, 2], "f" * 64, "确认撤销导入", "兼容旧确认词", owner)
    assert events == ["commit"]
    assert res_warn["deleted_storage_objects"] == 0
    assert len(res_warn["storage_delete_warnings"]) == 2
    assert "r2 down" in res_warn["storage_delete_warnings"][0]


def test_check_period_overlap_blocks_overlapping_and_allows_disjoint_or_same_sha():
    import importlib
    from datetime import date

    from app.core.errors import AppError

    evidence_router = importlib.import_module("app.modules.evidence.router")
    meta = {"period_start": date(2026, 1, 5), "period_end": date(2026, 10, 31)}

    conflict = Mock(
        original_filename="开具-2026.xlsx",
        period_start=date(2026, 1, 5),
        period_end=date(2026, 12, 7),
    )
    db_conflict = Mock()
    db_conflict.scalars.return_value.all.return_value = [conflict]
    with pytest.raises(AppError) as exc:
        evidence_router._check_period_overlap(
            db_conflict, file_category="invoice_output", period_metadata=meta, file_sha256="a" * 64,
        )
    assert exc.value.status_code == 409
    assert exc.value.code == "PERIOD_OVERLAP"
    assert "开具-2026.xlsx" in exc.value.message

    db_clean = Mock()
    db_clean.scalars.return_value.all.return_value = []
    evidence_router._check_period_overlap(
        db_clean, file_category="invoice_output", period_metadata=meta, file_sha256="a" * 64,
    )

    db_purchase = Mock()
    evidence_router._check_period_overlap(
        db_purchase, file_category="purchase_inbound_finished", period_metadata=meta, file_sha256="a" * 64,
    )
    db_purchase.scalars.assert_not_called()


@pytest.mark.parametrize("environment", ["development", "production"])
def test_live_runtime_requires_shared_cloud_targets(environment):
    from app.core.config import get_settings
    from app.core.deployment_targets import validate_live_runtime
    settings = get_settings().model_copy(update={
        "app_env": environment,
        "database_url": "postgresql+psycopg://runtime:secret@db.moltgkfigzzpnpcbhmxt.supabase.co/postgres?sslmode=require",
        "raw_database_url": "postgresql+psycopg://runtime:secret@db.zkklsljbsnxxdjaydbxt.supabase.co/postgres?sslmode=require",
        "raw_db_enabled": True,
        "storage_backend": "r2",
        "r2_bucket": "work-os-production",
        "r2_endpoint_url": "https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com",
    })
    validate_live_runtime(settings)
    for change in (
        {"database_url": "postgresql+psycopg://runtime:secret@127.0.0.1:5439/workos_v2"},
        {"raw_database_url": "postgresql+psycopg://runtime:secret@localhost/workos_raw"},
        {"raw_database_url": settings.database_url},
        {"raw_db_enabled": False},
        {"storage_backend": "local"},
        {"r2_bucket": "other"},
        {"r2_endpoint_url": "https://other.r2.cloudflarestorage.com"},
    ):
        with pytest.raises(ValueError):
            validate_live_runtime(settings.model_copy(update=change))


@pytest.mark.parametrize("warehouse_names, matching_count, should_import", [
    ([""], 1, False),
    (["A", ""], 1, False),
    (["A", "B"], 1, False),
    (["A"], 0, False),
    (["A"], 2, False),
    (["A", " A "], 1, True),
])
def test_purchase_original_is_archived_before_warehouse_guard(monkeypatch, warehouse_names, matching_count, should_import):
    import asyncio
    from datetime import datetime, timezone
    from io import BytesIO
    from types import SimpleNamespace
    from fastapi import UploadFile
    from importlib import import_module
    from app.modules.evidence import periods, service
    router = import_module("app.modules.evidence.router")
    from app.modules.coffee import receipt_service

    now = datetime.now(timezone.utc)
    category = "purchase_inbound_finished"
    evidence = SimpleNamespace(
        id=1, entity_id=3, sha256="a"*64, storage_backend="r2",
        object_key="originals/test", original_filename="receipt.xlsx",
        content_type="application/xlsx", byte_size=5, file_category=category,
        uploaded_by=1, verified_at=None, created_at=now,
    )
    raw = SimpleNamespace(
        id=8, batch_code="RAW-TEST", entity_id=3, batch_type="archive_raw",
        evidence_file_id=1, template_id=None, status="uploaded", total_rows=1,
        valid_rows=0, error_rows=0, summary_json={}, created_by=1,
        confirmed_by=None, confirmed_at=None, posted_by=None, posted_at=None,
        rejected_reason=None, created_at=now, updated_at=now,
    )
    db = Mock()
    db.scalars.return_value.all.return_value = [SimpleNamespace(id=i+10) for i in range(matching_count)]
    db.scalar.return_value = None
    events = []
    def archive(*args, **kwargs):
        events.append("R2")
        return evidence, False
    def parse(*args, **kwargs):
        assert kwargs["batch_type"] == "archive_raw"
        events.append("Originals")
        return raw
    def import_receipts(*args, **kwargs):
        events.append("Business")
        assert kwargs["warehouse_id"] == 10 and kwargs["entity_id"] == 3
    monkeypatch.setattr(periods, "inspect_upload", lambda *a: None)
    monkeypatch.setattr(router, "_check_period_overlap", lambda *a, **kw: None)
    monkeypatch.setattr(service, "archive_evidence_file", archive)
    monkeypatch.setattr(service, "process_archived_evidence_file", parse)
    monkeypatch.setattr(receipt_service, "_parse_erp_rows", lambda *a: [{"入库仓库": name} for name in warehouse_names])
    monkeypatch.setattr(receipt_service, "import_erp_goods_receipts", import_receipts)
    result = asyncio.run(router.upload_evidence_file(
        file=UploadFile(BytesIO(b"file!"), filename="receipt.xlsx"), file_category=category,
        entity_id=3, auto_process=True, require_r2=True, period_code=None, actor=Mock(),
        db=db, storage=SimpleNamespace(backend_name="r2"),
    ))
    assert events == ["R2", "Originals"] + (["Business"] if should_import else [])
    assert result.file.id == 1 and result.auto_processed_batch.batch_type == "archive_raw"
    assert (result.archive_parse_error is None) == should_import


@pytest.mark.parametrize("selected_id, expected_error", [
    (13, None), (None, None), (14, "PACKAGING_WAREHOUSE_MISMATCH"),
])
def test_purchase_consumable_deduction_respects_selected_warehouse(monkeypatch, selected_id, expected_error):
    from decimal import Decimal
    from types import SimpleNamespace as Obj
    from app.modules.coffee import service as coffee

    db = MagicMock()
    db.execute.return_value.scalars.return_value.all.return_value = [
        Obj(consumable_item_id=99, qty_per_unit=Decimal("1"), id=9)
    ]
    db.execute.return_value.scalar_one.return_value = Obj(
        id=99, entity_id=1, item_type="consumable", logical_warehouse_id=13, sku_code="BAG", uom_code="EA",
    )
    lock = Mock(return_value=Obj(id=13, name="Packaging"))
    outbound = Mock(return_value=(Obj(id=55), Decimal("2")))
    monkeypatch.setattr(coffee, "lock_stock", lock)
    monkeypatch.setattr(coffee, "_execute_outbound_fifo", outbound)
    receipt = Obj(id=2, entity_id=1, receipt_date=None, warehouse_id=77)
    line = Obj(id=3, qty_received=Decimal("2"))
    item = Obj(id=4, sku_code="COFFEE", item_type="finished", packaging_mode="bom")
    if expected_error:
        with pytest.raises(AppError) as exc:
            coffee.consume_packaging(db, receipt, line, item, {"EA": 0}, None, 2, packaging_warehouse_id=selected_id)
        assert exc.value.code == expected_error
        lock.assert_not_called()
        outbound.assert_not_called()
        return
    cost, rows = coffee.consume_packaging(db, receipt, line, item, {"EA": 0}, None, 2, packaging_warehouse_id=selected_id)
    lock.assert_called_once_with(db, 1, 13)
    assert outbound.call_args.kwargs["warehouse_id"] == 13
    assert outbound.call_args.kwargs["allow_negative"] is False
    assert [r["warehouse_id"] for r in rows] == [13]
    assert cost == Decimal("2")


def test_selected_consumable_warehouse_refuses_shortage(monkeypatch):
    from datetime import date
    from decimal import Decimal
    from types import SimpleNamespace as Obj
    from app.modules.coffee import service as coffee

    db = MagicMock()
    bom = Mock()
    bom.scalars.return_value.all.return_value = [
        Obj(consumable_item_id=99, qty_per_unit=Decimal("1"), id=9)
    ]
    item = Mock()
    item.scalar_one.return_value = Obj(
        id=99, entity_id=1, item_type="consumable", logical_warehouse_id=13,
        sku_code="BAG", uom_code="EA", is_active=True,
    )
    out = Mock()
    out.scalars.return_value.all.return_value = []
    db.execute.side_effect = [bom, item, out]
    lock = Mock(return_value=Obj(id=13, name="Packaging"))
    monkeypatch.setattr(coffee, "lock_stock", lock)
    with pytest.raises(AppError) as exc:
        coffee.consume_packaging(
            db, Obj(id=2, entity_id=1, receipt_date=date(2026, 12, 1)), Obj(id=3, qty_received=Decimal("2")),
            Obj(id=4, sku_code="COFFEE", item_type="finished", packaging_mode="bom"),
            {"EA": 0}, None, 2, packaging_warehouse_id=13,
        )
    assert exc.value.code == "INSUFFICIENT_STOCK"
    assert [c.args[2] for c in lock.call_args_list] == [13, 13]
    db.add.assert_not_called()


def test_login_limiter_check_does_not_consume_budget():
    limit = LoginAttemptLimiter(limit=2, window=300, capacity=8)
    assert limit.check("ip:203.0.113.9")
    assert limit.check("ip:203.0.113.9")
    assert limit.allow("ip:203.0.113.9")
    assert limit.allow("ip:203.0.113.9")
    assert not limit.check("ip:203.0.113.9")
    limit.reset("ip:203.0.113.9")
    assert limit.check("ip:203.0.113.9")


def _request_with_forwarded(value: str | None):
    from starlette.datastructures import Headers
    from app.modules.foundation.deps import get_client_ip

    request = Mock()
    request.headers = Headers({"x-forwarded-for": value} if value else {})
    request.client = Mock(host="10.1.2.3")
    return get_client_ip(request)


def test_client_ip_uses_the_hop_before_the_edge(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "work-os")
    # Google's edge appends <client-ip>,<its own forwarding-rule ip>; the caller
    # is the entry before the edge's own hop, and a forged prefix never moves it.
    assert _request_with_forwarded("8.8.8.8, 34.149.1.2") == "8.8.8.8"
    assert _request_with_forwarded("1.1.1.1, 8.8.8.8, 34.149.1.2") == "8.8.8.8"
    assert _request_with_forwarded("[2606:4700::1111]:443, 34.149.1.2") == "2606:4700::1111"
    assert _request_with_forwarded("93.184.216.34:51000, 34.149.1.2") == "93.184.216.34"
    # No caller entry before the edge hop, or an unparseable one: never fall
    # back to a caller-supplied value, use the transport peer.
    assert _request_with_forwarded("34.149.1.2") == "10.1.2.3"
    assert _request_with_forwarded("not-an-ip, 34.149.1.2") == "10.1.2.3"
    assert _request_with_forwarded(None) == "10.1.2.3"


def test_client_ip_ignores_the_header_without_a_managed_edge(monkeypatch):
    monkeypatch.delenv("K_SERVICE", raising=False)
    # On a direct local install the header is entirely caller-controlled.
    assert _request_with_forwarded("8.8.8.8, 34.149.1.2") == "10.1.2.3"


def test_successful_login_does_not_charge_the_source_bucket(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "work-os")
    app = create_app()
    app.state.login_attempts = LoginAttemptLimiter(limit=100)
    app.state.login_ip_attempts = LoginAttemptLimiter(limit=2, window=300, capacity=8)
    app.dependency_overrides[get_db] = lambda: Mock()
    user = Mock(id=1, username="alice", display_name="Alice", email=None,
                phone=None, is_active=True, created_at=datetime(2026, 1, 1, tzinfo=timezone.utc))
    monkeypatch.setattr(service, "authenticate_user",
                        lambda *a, **k: (user, ["owner"], "token"))
    with TestClient(app) as client:
        body = {"username": "alice", "password": "good-password"}
        headers = {"x-forwarded-for": "93.184.216.34, 34.149.1.2"}
        for _ in range(5):
            assert client.post("/api/v1/foundation/auth/login", json=body,
                               headers=headers).status_code == 200
        # Five successes must not exhaust a two-attempt source bucket.
        assert app.state.login_ip_attempts.check("ip:93.184.216.34")


def test_security_headers_survive_an_unhandled_error():
    from fastapi import APIRouter

    app = create_app()
    app.dependency_overrides[get_db] = lambda: Mock()

    boom_router = APIRouter()

    @boom_router.get("/api/v1/boom")
    def boom() -> dict:
        raise RuntimeError("boom")

    # The SPA catch-all already claims every path, so match this one first.
    app.router.routes.insert(0, boom_router.routes[0])

    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/boom", headers={"x-request-id": "client-supplied"})
    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" in response.headers
    assert response.headers["X-Request-ID"] != "client-supplied"


@pytest.mark.parametrize(
    ("port_env", "expected"),
    [
        (None, 8086),
        ("8086", 8086),
        ("8087", 8087),
        ("not-a-port", 8086),
        ("0", 8086),
        ("70000", 8086),
    ],
)
def test_monitor_reported_port_uses_config_or_valid_port_env(monkeypatch, port_env, expected):
    from app.main import _reported_port

    if port_env is None:
        monkeypatch.delenv("PORT", raising=False)
    else:
        monkeypatch.setenv("PORT", port_env)
    assert _reported_port(SimpleNamespace(app_port=8086)) == expected
