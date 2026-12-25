"""Exercise two independent PostgreSQL connections, never production."""
from sqlalchemy import text
from app.core import import_jobs as jobs
from app.core.config import get_settings
from app.core.errors import AppError
import pytest


def test_import_claim_and_privacy(monkeypatch):
    assert "workos_v2_test" in str(get_settings().database_url)
    with jobs.engine.begin() as conn:
        uid = conn.execute(text("SELECT id FROM users ORDER BY id LIMIT 1")).scalar_one()
        key = jobs.enqueue(conn, "structured", uid, "item_archive", "sample.csv", b"items")
    try:
        with jobs.engine.begin() as a, jobs.engine.begin() as b:
            assert jobs.claim(a, "structured", key)["data"] == b"items"
            assert not jobs.claim(b, "structured", key)
            a.rollback()
        assert not any(row["id"] == key for row in jobs.feed(-1, True, True))
        with pytest.raises(AppError):
            jobs.clear("structured", uid, job_id=key)
        seen = []
        monkeypatch.setenv("K_SERVICE", "workos-test")
        jobs.dispatch("structured", lambda job: seen.append(job["id"]) or "ok", [key, key], None)
        assert seen == [key]
        with jobs.engine.connect() as conn:
            assert conn.execute(text("SELECT state,data FROM workos_import_jobs WHERE id=:key"), {"key": key}).one() == ("done", None)
        assert any(row["id"] == key and "data" not in row for row in jobs.feed(uid, True, True))
        with pytest.raises(AppError):
            jobs.clear("structured", -1, job_id=key)
        assert jobs.clear("structured", uid, job_id=key)["deleted"] == 1
    finally:
        with jobs.engine.begin() as conn:
            conn.execute(text("DELETE FROM workos_import_jobs WHERE id=:key"), {"key": key})


def test_fallback_scan_wakes_only_pending_families(monkeypatch):
    from unittest.mock import Mock, MagicMock
    stop = Mock()
    stop.is_set.side_effect = [False, True]
    connection = MagicMock()
    monkeypatch.setattr(jobs, "engine", connection)
    conn = connection.connect.return_value.execution_options.return_value.__enter__.return_value
    conn.execute.return_value.scalars.return_value.all.return_value = ["structured"]
    signals = {"structured": Mock(), "invoice": Mock(), "import": Mock()}
    jobs.poll_pending(stop, signals)
    conn.execute.assert_called_once()
    signals["structured"].set.assert_called_once()
    signals["invoice"].set.assert_not_called()
    signals["import"].set.assert_not_called()
