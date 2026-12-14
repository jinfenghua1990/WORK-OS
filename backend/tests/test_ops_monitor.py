from datetime import datetime, timedelta, timezone
import json

import pytest
from app.ops import monitor, backup_dual

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def test_notification_escalation_repeat_recovery(tmp_path):
    path = tmp_path / "monitor.json"
    issues = {"capacity": "容量（notice）"}
    plan = monitor.notification_plan({}, issues, NOW)
    assert len(plan) == 1
    monitor.save_state(path, {}, issues, NOW, plan)
    previous = json.loads(path.read_text(encoding="utf-8"))
    assert not monitor.notification_plan(previous, issues, NOW + timedelta(minutes=15))
    assert monitor.notification_plan(previous, issues, NOW + timedelta(hours=6))
    assert monitor.notification_plan(previous, {"capacity": "容量（critical）"}, NOW + timedelta(minutes=15))
    assert monitor.notification_plan(previous, {}, NOW) == ["恢复：容量（notice）"]


def test_failed_notification_not_marked_delivered(tmp_path, monkeypatch):
    path = tmp_path / "monitor.json"
    monkeypatch.setattr(monitor, "collect", lambda env, now: {"offline": "offline"})
    def fail(*args):
        raise RuntimeError("delivery failed")
    monkeypatch.setattr(monitor, "post_webhook", fail)
    env = {"OPS_WEBHOOK_URL": "https://example.invalid"}
    with pytest.raises(RuntimeError):
        monitor.run(path, env)
    assert not path.exists()
    calls = []
    monkeypatch.setattr(monitor, "post_webhook", lambda *args: calls.append(args))
    monitor.run(path, env)
    monitor.run(path, env)
    assert len(calls) == 1


def make_backup(root):
    source = root / "workos-20261213"
    source.mkdir()
    (source / "objects").mkdir()
    files = []
    for name in ("business.dump", "raw.dump"):
        p = source / name
        p.write_bytes(name.encode())
        files.append({"file": name, "size": p.stat().st_size, "sha256": backup_dual.sha256_file(p)})
    (source / "manifest.json").write_text(json.dumps({"schema": 1, "started_at": (NOW - timedelta(minutes=10)).isoformat(),
        "completed_at": NOW.isoformat(), "databases": files, "originals": []}))
    return source


def test_backup_freshness_and_missing_file(tmp_path):
    assert monitor.latest_backup(tmp_path, NOW) == "backup_missing"
    source = make_backup(tmp_path)
    assert monitor.latest_backup(tmp_path, NOW) is None
    assert monitor.latest_backup(tmp_path, NOW + timedelta(hours=1)) == "backup_overdue"
    (source / "raw.dump").unlink()
    assert monitor.latest_backup(tmp_path, NOW) == "backup_file_missing_or_incomplete"


def test_mirror_requires_separate_filesystem_and_checksums(tmp_path, monkeypatch):
    primary, mirror = tmp_path / "primary", tmp_path / "secondary"
    primary.mkdir()
    mirror.mkdir()
    source = make_backup(primary)
    with pytest.raises(ValueError):
        backup_dual.mirror_backup(source, mirror)
    monkeypatch.setattr(backup_dual, "separate_filesystem", lambda *args: True)
    (source / "raw.dump").write_bytes(b"bad")
    with pytest.raises(RuntimeError):
        backup_dual.mirror_backup(source, mirror)
    assert not list(mirror.glob("workos-*"))
    (source / "raw.dump").write_bytes(b"raw.dump")
    result = backup_dual.mirror_backup(source, mirror)
    assert (result / "raw.dump").read_bytes() == b"raw.dump"
    assert monitor.latest_backup(mirror, NOW) is None


def test_monitor_failure_not_zero_capacity(monkeypatch):
    monkeypatch.setattr(monitor, "measure", lambda url: (_ for _ in ()).throw(RuntimeError("secret")))
    monkeypatch.setattr(monitor, "create_engine", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("secret")))
    monkeypatch.setattr(monitor, "read_health", lambda url: True)
    url = "postgresql://u:secret@db.project1.supabase.co/postgres?sslmode=require"
    env = {"APP_ENV": "production", "OPS_MONITOR_ENABLED": "true", "DATABASE_URL": url, "OPS_MONITOR_DB01_URL": url}
    issues = monitor.collect(env, NOW)
    assert "business_database" in issues and "business_capacity" not in issues
    assert "secret" not in str(issues)
    assert "capacity_history" in issues
    with pytest.raises(ValueError):
        monitor.collect({}, NOW)
    with pytest.raises(ValueError):
        monitor.https_url("http://example.invalid")
