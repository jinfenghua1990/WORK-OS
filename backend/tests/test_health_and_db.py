from __future__ import annotations

import json
import logging

from fastapi.testclient import TestClient
import pytest

from app.core.config import Settings, get_settings
from app.core.database import build_engine, build_session_factory, get_db
from app.main import create_app
from app.modules.foundation.deps import CurrentUser, get_current_user


@pytest.mark.parametrize("field", ["database_url", "test_database_url", "raw_database_url", "raw_test_database_url"])
@pytest.mark.parametrize("unsupported_url", ["sqlite:///./legacy.db", "mysql://user:pass@localhost/db"])
def test_settings_requires_postgresql(field: str, unsupported_url: str) -> None:
    values = {
        "database_url": "postgresql+psycopg://user:pass@localhost/workos_v2",
        "auth_secret_key": "0123456789abcdef0123456789abcdef",
        field: unsupported_url,
    }
    with pytest.raises(ValueError, match="requires a PostgreSQL database URL"):
        Settings(_env_file=None, raw_db_enabled=False, storage_backend="local", **values)


def test_postgresql_url_checks_scheme_not_password() -> None:
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:sqlite-text@localhost/workos_v2",
        auth_secret_key="0123456789abcdef0123456789abcdef",
        raw_db_enabled=False,
        storage_backend="local",
    )
    assert settings.database_url.startswith("postgresql+psycopg://")


def test_health_and_roadmap_against_postgres_test_db(caplog) -> None:
    caplog.set_level(logging.INFO, logger="uvicorn.error")
    settings = get_settings()
    test_db_url = settings.test_database_url or settings.database_url
    assert "workos_v2_test" in test_db_url

    test_engine = build_engine(test_db_url)
    test_session_factory = build_session_factory(test_engine)

    def override_get_db():
        db = test_session_factory()
        try:
            yield db
        finally:
            db.close()

    app = create_app(settings)
    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as client:
            res = client.get("/api/v1/health")
            assert res.status_code == 200
            body = res.json()
            assert body["status"] == "ok"
            assert body["db_ok"] is True
            assert body["alembic_revision"] and body["alembic_revision"][0].isdigit()
            assert body["storage_backend"] == "local"
            assert body["base_currency"] == "CNY"
            assert body["stage"] == 5

            def latest_metrics(path):
                records = []
                for record in caplog.records:
                    if record.name == "uvicorn.error" and record.message.startswith("{"):
                        entry = json.loads(record.message)
                        if entry.get("event") == "work_os.request_performance" and entry["route"] == path:
                            records.append(entry)
                return records[-1]

            assert latest_metrics("/api/v1/health")["sql_count"] == 1

            roadmap_res = client.get("/api/v1/meta/roadmap")
            assert roadmap_res.status_code == 200
            assert len(roadmap_res.json()["stages"]) == 9

            assert client.get("/api/v1/system/monitor").status_code == 401
            assert client.get("/api/v1/system/database-capacity").status_code == 401
            assert client.get("/api/v1/system/capacity-trend").status_code == 401
            assert client.get("/api/v1/evidence/consistency/batches").status_code == 401
            assert client.get("/api/v1/evidence/consistency/unreferenced-chunks").status_code == 401
            app.dependency_overrides[get_current_user] = lambda: CurrentUser(
                1, "monitor", "Monitor", None, frozenset(), None
            )
            try:
                assert client.get("/api/v1/evidence/consistency/batches").status_code == 403
                assert client.get("/api/v1/evidence/consistency/unreferenced-chunks").status_code == 403
                assert client.get("/api/v1/system/monitor").status_code == 403
                capacity_res = client.get("/api/v1/system/database-capacity")
                assert capacity_res.status_code == 200
                cap = capacity_res.json()
                assert cap["business"]["used_bytes"] > 0
                if settings.raw_db_enabled and settings.raw_test_database_url:
                    assert cap["raw"]["used_bytes"] > 0
                else:
                    assert cap["raw"]["level"] == "not_configured"
                assert cap["business"]["budget_bytes"] == 500_000_000
                assert cap["thresholds"] == [70, 80, 90]
                trend = client.get("/api/v1/system/capacity-trend")
                assert trend.status_code == 200
                assert trend.json()["status"] == "ok"
                assert trend.json()["business"]["status"] == "insufficient"
                assert trend.headers["Cache-Control"] == "no-store"
                for endpoint in ("summary", "users", "parties"):
                    path = f"/api/v1/foundation/{endpoint}"
                    assert client.get(path).status_code == 200
                    assert latest_metrics(path)["sql_count"] == 1
                app.dependency_overrides[get_current_user] = lambda: CurrentUser(
                    1, "monitor", "Monitor", None, frozenset({"owner"}), None
                )
                monitor_res = client.get("/api/v1/system/monitor")
                assert latest_metrics("/api/v1/system/monitor")["sql_count"] == 1
                for prefix in ("foundation", "evidence", "ledger", "treasury", "coffee", "projects", "analytics"):
                    mod_res = client.get(f"/api/v1/{prefix}/status")
                    assert mod_res.status_code == 200
                    assert mod_res.json()["module"] == prefix
            finally:
                del app.dependency_overrides[get_current_user]
            assert monitor_res.status_code == 200
            mon = monitor_res.json()
            assert mon["status"] == "ok"
            assert mon["db"]["ok"] is True
            assert mon["capacity"]["business"]["used_bytes"] > 0
            if settings.raw_db_enabled and settings.raw_test_database_url:
                assert mon["capacity"]["raw"]["used_bytes"] > 0
            else:
                assert mon["capacity"]["raw"]["level"] == "not_configured"
            assert mon["db"]["latency_ms"] >= 0
            assert mon["disk"]["free_gb"] > 0
            assert mon["uptime_seconds"] >= 0
    finally:
        test_engine.dispose()


def test_architecture_monitor_is_owner_only_and_never_fakes_dual_database() -> None:
    from app.core.architecture_monitor import matches_project, BUSINESS_REF, ORIGINALS_REF
    from sqlalchemy.engine import make_url

    assert matches_project(make_url(f"postgresql://postgres.{BUSINESS_REF}:test@aws-0-ap-northeast-1.pooler.supabase.com/postgres"), BUSINESS_REF)
    assert not matches_project(make_url(f"postgresql://postgres.{ORIGINALS_REF}:test@aws-0-ap-northeast-1.pooler.supabase.com/postgres"), BUSINESS_REF)
    assert not matches_project(make_url(f"postgresql://postgres:test@db.{BUSINESS_REF}.supabase.co/postgres?host=other"), BUSINESS_REF)
    settings = get_settings()
    app = create_app(settings)
    with TestClient(app) as client:
        assert client.get("/api/v1/system/architecture").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            1, "clerk", "Clerk", None, frozenset({"ops_clerk"}), None
        )
        assert client.get("/api/v1/system/architecture").status_code == 403
        assert client.get("/api/v1/system/build").status_code == 200
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            1, "owner", "Owner", None, frozenset({"owner"}), None
        )
        response = client.get("/api/v1/system/architecture")
        assert response.status_code == 200
        data = response.json()
        rows = {item["key"]: item for item in data["services"]}
        assert set(rows) == {"run", "business", "originals", "r2"}
        assert rows["originals"]["status"] == "unconfigured"
        assert rows["business"]["status"] == "mismatch"
        assert rows["r2"]["status"] == "unconfigured"
        assert data["healthy"] is False
        assert "test-only-not-a-production-secret" not in response.text
        assert client.get("/api/v1/system/architecture").json()["checked_at"] == data["checked_at"]
