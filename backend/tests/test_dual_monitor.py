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
