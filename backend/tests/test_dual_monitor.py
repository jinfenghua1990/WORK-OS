from types import SimpleNamespace
from unittest.mock import MagicMock

from sqlalchemy.engine import make_url

from app.core import architecture_monitor as monitor


def test_originals_probe(monkeypatch):
    engine = MagicMock()
    monkeypatch.setattr(monitor, "get_raw_engine", lambda settings: engine)
    settings = SimpleNamespace(raw_db_enabled=True)
    url = "postgresql://app_role.{}@aws-0-ap-northeast-1.pooler.supabase.com/postgres"
    engine.url = make_url(url.format(monitor.BUSINESS_REF))
    assert monitor.matches_project(engine.url, monitor.BUSINESS_REF)
    assert monitor.probe_originals(settings)["status"] == "mismatch"
    engine.connect.assert_not_called()
    engine.url = make_url(url.format(monitor.ORIGINALS_REF))
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.return_value.one.return_value = ("17", 123)
    result = monitor.probe_originals(settings)
    assert result["status"] == "ok" and result["used_bytes"] == 123
    assert "workos_raw_payload_chunks" in str(conn.execute.call_args.args[0])
    conn.execute.side_effect = RuntimeError("sensitive")
    result = monitor.probe_originals(settings)
    assert result["status"] == "error" and "sensitive" not in str(result)


def test_q4_self_hosted_single_database_probes(monkeypatch):
    monkeypatch.setenv("TAILSCALE_DB_TARGET_HOST", "100.75.210.38")
    settings = SimpleNamespace(
        db_provider="self_hosted",
        raw_db_enabled=False,
        database_url="postgresql+psycopg://workos_app:secret@127.0.0.1:15432/workos",
    )
    originals = monitor.probe_originals(settings)
    assert originals["status"] == "ok"
    assert originals["name"] == "业务库内原始解析行"

    db = MagicMock()
    db.get_bind.return_value = SimpleNamespace(
        url=make_url("postgresql+psycopg://workos_app:secret@127.0.0.1:15432/workos")
    )
    db.execute.return_value.one.return_value = ("18.7", 67108864)
    business = monitor.probe_business(db, settings)
    assert business["status"] == "ok"
    assert business["region"] == "zspace-q4-tailnet"
    assert business["version"] == "PostgreSQL 18.7"
    assert "secret" not in str(business)


def test_runtime_details_reports_q4_local_and_tailnet(monkeypatch):
    from app.main import runtime_details

    base = dict(
        app_env="production",
        app_name="work-os",
        db_provider="self_hosted",
        raw_db_enabled=False,
        database_url="postgresql+psycopg://workos_app:secret@127.0.0.1:15432/workos",
        storage_backend="r2",
    )
    monkeypatch.delenv("TAILSCALE_DB_TARGET_HOST", raising=False)
    assert runtime_details(SimpleNamespace(**base))["database"] == "ZSpace Q4 PostgreSQL"

    monkeypatch.setenv("TAILSCALE_DB_TARGET_HOST", "100.75.210.38")
    assert runtime_details(SimpleNamespace(**base))["database"] == "ZSpace Q4 PostgreSQL（Tailscale 尾网）"
    assert runtime_details(SimpleNamespace(**base))["server"] == "ZSpace Q4 (Docker)"


def test_architecture_monitor_reports_q4_cloudflare_tunnel_healthy(tmp_path, monkeypatch):
    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.delenv("K_REVISION", raising=False)
    monkeypatch.setenv("DEPLOY_RUNTIME", "zspace-q4")
    monkeypatch.setenv("PUBLIC_EDGE_MODE", "cloudflare-tunnel")
    monkeypatch.setenv("APP_RELEASE_SHA", "abcdef1234567890")
    monkeypatch.setenv("WORKOS_DB_CENTER_DIR", str(tmp_path / "db-center"))
    monkeypatch.setenv("WORKOS_DB_NEON_URL", "postgresql+psycopg://neondb_owner:secret@ep-red-resonance-biic3rj8.c-5.ap-southeast-1.aws.neon.tech/neondb?sslmode=require")
    monkeypatch.setattr(monitor, "probe_r2", lambda _settings: monitor.row("r2", "ok", name="work-os-production"))

    settings = SimpleNamespace(
        app_env="production",
        app_name="work-os",
        db_provider="self_hosted",
        raw_db_enabled=False,
        trust_forwarded_for=True,
        database_url="postgresql+psycopg://workos:secret@workos-q4-db:5432/workos",
        storage_backend="r2",
        r2_bucket="work-os-production",
    )
    db = MagicMock()
    db.get_bind.return_value = SimpleNamespace(
        url=make_url("postgresql+psycopg://workos:secret@workos-q4-db:5432/workos")
    )
    db.execute.return_value.one.return_value = ("18.7", 67108864)

    snap = monitor.ArchitectureMonitor().read(settings, db)
    rows = {item["key"]: item for item in snap["services"]}
    assert snap["healthy"] is True
    assert snap["backend_version"] == "abcdef123456"
    assert rows["run"]["status"] == "ok"
    assert rows["run"]["region"] == "zspace-q4"
    assert "Cloudflare Tunnel" in rows["run"]["details"]["公网入口"]
    assert rows["business"]["backup_target"]["target"] == "Neon 第一备用库"
