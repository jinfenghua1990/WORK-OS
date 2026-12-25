from types import SimpleNamespace
import pytest
from app.core import capacity

@pytest.mark.parametrize("size,level", [
    (0, "normal"), (349_999_999, "normal"), (350_000_000, "notice"),
    (399_999_999, "notice"), (400_000_000, "warning"),
    (449_999_999, "warning"), (450_000_000, "critical"), (501_000_000, "critical"),
    (None, "unknown"),
])
def test_default_thresholds(size, level):
    result = capacity.capacity_status(size, 500)
    assert result["level"] == level
    if size is not None:
        assert result["remaining_bytes"] == max(0, 500_000_000 - size)
    else:
        assert result["used_pct"] is None


def test_separate_budget():
    assert capacity.capacity_status(700_000_000, 1000)["level"] == "notice"
    assert capacity.capacity_status(700_000_000, 500)["level"] == "critical"


def test_raw_unconfigured_and_unavailable(monkeypatch):
    settings = SimpleNamespace(app_env="production", raw_database_url=None, raw_db_capacity_mb=500, raw_db_enabled=False)
    assert capacity.raw_capacity(settings)["level"] == "not_configured"
    settings.raw_database_url = "configured"
    settings.raw_db_enabled = True
    def unavailable(_):
        raise RuntimeError("secret-connection-info")
    monkeypatch.setattr(capacity, "get_raw_engine", unavailable)
    result = capacity.raw_capacity(settings)
    assert result["level"] == "unknown"
    assert result["used_bytes"] is None
    assert "secret" not in str(result)


def test_raw_disabled_never_dials_a_leftover_url(monkeypatch):
    """A retired raw database must not be measured just because its URL remains."""
    settings = SimpleNamespace(app_env="production", raw_database_url="postgresql://retired/db",
                               raw_db_capacity_mb=500, raw_db_enabled=False)
    def must_not_connect(_):
        raise AssertionError("disabled raw database must not be dialled")
    monkeypatch.setattr(capacity, "get_raw_engine", must_not_connect)
    result = capacity.raw_capacity(settings)
    assert result["level"] == "not_configured"
    assert result["configured"] is False
    assert result["enabled"] is False
    assert result["used_bytes"] is None


def test_capacity_targets_skip_disabled_raw():
    from app.core.capacity_trend import capacity_targets
    url = "postgresql://u:secret@db.project1.supabase.co/postgres?sslmode=require"
    settings = SimpleNamespace(app_env="production", database_url=url, test_database_url=None,
                               raw_database_url=url.replace("project1", "project2"),
                               raw_test_database_url=None, raw_db_enabled=False)
    assert capacity_targets(settings)["raw"] is None
    settings.raw_db_enabled = True
    assert capacity_targets(settings)["raw"] is not None


def test_capacity_trend_conservative():
    from datetime import datetime, timedelta, timezone
    from app.core.capacity_trend import forecast
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    rows = [(now - timedelta(days=d), (400 - d * 5) * capacity.MB) for d in (9, 6, 3, 0)]
    result = forecast(rows, 500, now)
    assert result["status"] == "estimated"
    assert result["days_to_budget"] == 20
    assert result["growth_bytes_per_day"] == 5 * capacity.MB
    assert forecast(rows[-3:], 500, now)["status"] == "insufficient"
    assert forecast(rows[:-1], 500, now)["status"] == "stale"
    assert forecast([(t, 400 * capacity.MB) for t, _ in rows], 500, now)["status"] == "not_growing"
    assert forecast([(now, 500 * capacity.MB)], 500, now)["days_to_budget"] == 0


def test_capacity_target_stable_and_separate():
    from app.core.capacity_trend import target_key
    direct = "postgresql://one:secret@db.project1.supabase.co/postgres?sslmode=require"
    session = "postgresql://two.project1:other@aws-0-ap-northeast-1.pooler.supabase.com:5432/postgres?sslmode=require"
    assert target_key(direct) == target_key(session)
    assert target_key(direct) != target_key(direct.replace("project1", "project2"))
    assert "secret" not in target_key(direct)
