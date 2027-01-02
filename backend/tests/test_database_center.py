from __future__ import annotations

import os
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DATABASE_URL", "postgresql+psycopg://tester:secret@localhost:5432/workos_test")
os.environ.setdefault("AUTH_SECRET_KEY", "0123456789abcdef0123456789abcdef")

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from app.modules.database_center import config_store, sync_service  # noqa: E402
from app.modules.database_center.markers import (  # noqa: E402
    SyncBlocked,
    evaluate_sync_guard,
    post_sync_markers,
    promotion_markers,
)
from app.modules.foundation.deps import CurrentUser, get_current_user  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    monkeypatch.setenv("WORKOS_DB_CENTER_DIR", str(tmp_path / "db-center"))
    monkeypatch.delenv("WORKOS_DB_Q4_URL", raising=False)
    monkeypatch.delenv("WORKOS_DB_NEON_URL", raising=False)
    monkeypatch.delenv("WORKOS_DB_SUPABASE_URL", raising=False)
    monkeypatch.delenv("WORKOS_DB_SUPABASE_ENABLED", raising=False)
    return tmp_path / "db-center"


# ---------------------------------------------------------------------------
# Anti-split-brain guard
# ---------------------------------------------------------------------------

def test_sync_guard_blocks_promoted_or_newer_target():
    source = {"node_key": "q4", "role": "primary", "generation": 3}
    with pytest.raises(SyncBlocked) as exc:
        evaluate_sync_guard("q4", "neon", source, {"node_key": "neon", "role": "primary", "generation": 3})
    assert exc.value.code == "TARGET_IS_PRIMARY"
    with pytest.raises(SyncBlocked) as exc:
        evaluate_sync_guard("q4", "neon", source, {"node_key": "neon", "role": "standby", "generation": 4})
    assert exc.value.code == "TARGET_NEWER"
    with pytest.raises(SyncBlocked) as exc:
        evaluate_sync_guard("q4", "neon", {"node_key": "q4", "role": "standby", "generation": 3},
                            {"node_key": "neon", "role": "standby", "generation": 3})
    assert exc.value.code == "SOURCE_NOT_PRIMARY"
    with pytest.raises(SyncBlocked) as exc:
        evaluate_sync_guard("q4", "q4", source, source)
    assert exc.value.code == "SAME_NODE"


def test_sync_guard_allows_fresh_and_equal_generation():
    plan = evaluate_sync_guard("q4", "neon", None, None)
    assert plan["new_generation"] == 1
    plan = evaluate_sync_guard(
        "q4", "neon",
        {"node_key": "q4", "role": "primary", "generation": 2},
        {"node_key": "neon", "role": "standby", "generation": 2},
    )
    assert plan["new_generation"] == 3


def test_promotion_blocks_stale_q4_and_allows_reverse_sync():
    promoted, demoted = promotion_markers("neon", "q4", {"generation": 3}, {"generation": 3})
    assert promoted == {"node_key": "neon", "role": "primary", "generation": 4}
    assert demoted == {"node_key": "q4", "role": "standby", "generation": 4}
    # Stale Q4 must never overwrite the promoted Neon primary.
    with pytest.raises(SyncBlocked) as exc:
        evaluate_sync_guard("q4", "neon", demoted, promoted)
    assert exc.value.code == "TARGET_IS_PRIMARY"
    # Reverse sync Neon -> Q4 is allowed after promotion.
    reverse_plan = evaluate_sync_guard("neon", "q4", promoted, demoted)
    assert reverse_plan["new_generation"] == 5
    source_marker, target_marker = post_sync_markers("neon", "q4", reverse_plan, "job1")
    assert target_marker["role"] == "standby"
    assert target_marker["generation"] == source_marker["generation"] == 5
    # Forward sync Q4 -> Neon stays blocked while Neon is primary.
    with pytest.raises(SyncBlocked):
        evaluate_sync_guard("q4", "neon", target_marker, source_marker)


def test_post_sync_markers_make_next_forward_sync_allowed():
    plan = evaluate_sync_guard("q4", "neon", None, None)
    source, target = post_sync_markers("q4", "neon", plan, "sync-1")
    assert source["role"] == "primary" and target["role"] == "standby"
    assert source["generation"] == target["generation"] == 1
    next_plan = evaluate_sync_guard("q4", "neon", source, target)
    assert next_plan["new_generation"] == 2


# ---------------------------------------------------------------------------
# Schedule / configuration persistence
# ---------------------------------------------------------------------------

def test_default_schedule_config_and_persistence():
    state = config_store.load_state()
    config = config_store.public_config(state)
    assert config["active_primary"] == "q4"
    assert config["schedule_time"] == "03:00"
    assert config["schedule_frequency"] == "daily"
    assert config["timezone"] == "Asia/Shanghai"
    assert config["auto_sync_enabled"] is True
    assert config["snapshot_enabled"] is False

    updated = config_store.update_config({
        "auto_sync_enabled": True,
        "schedule_frequency": "daily",
        "schedule_time": "03:30",
        "snapshot_enabled": True,
    })
    assert updated["schedule_time"] == "03:30"
    reloaded = config_store.public_config(config_store.load_state())
    assert reloaded["schedule_time"] == "03:30"
    assert reloaded["snapshot_enabled"] is True


def test_schedule_validation_rejects_bad_values():
    for patch in (
        {"schedule_time": "25:00"},
        {"schedule_time": "3:00"},
        {"schedule_time": "03:60"},
        {"schedule_frequency": "hourly"},
        {"auto_sync_enabled": "yes"},
        {"active_primary": "supabase"},
        {"active_primary": "unknown"},
    ):
        with pytest.raises(config_store.ConfigError):
            config_store.update_config(patch)


def test_next_run_at_is_asia_shanghai():
    config = {"auto_sync_enabled": True, "schedule_frequency": "daily", "schedule_time": "03:00"}
    now = datetime(2026, 12, 30, 18, 0, tzinfo=timezone.utc)  # 2026-12-31 02:00 Shanghai
    result = config_store.next_run_at(config, now)
    assert result is not None and result.startswith("2026-12-31T03:00:00")
    assert result.endswith("+08:00")
    disabled = config_store.next_run_at({**config, "auto_sync_enabled": False}, now)
    assert disabled is None


def test_connection_secrets_never_returned_or_logged():
    secret_url = "postgresql+psycopg://workos:SuperSecretPwd@127.0.0.1:5432/workos?sslmode=prefer"
    masked = config_store.update_connections({"q4": secret_url})
    assert masked["q4"]["configured"] is True
    assert masked["q4"]["display"] == "127.0.0.1:5432/workos"
    assert "SuperSecretPwd" not in str(masked)
    assert "workos:SuperSecretPwd" not in str(config_store.public_config())
    assert config_store.resolve_connection("q4") == secret_url
    # Environment variables take precedence over stored URLs.
    os.environ["WORKOS_DB_Q4_URL"] = "postgresql+psycopg://env:EnvPwd@q4.local:5432/workos"
    try:
        assert config_store.resolve_connection("q4").startswith("postgresql+psycopg://env:EnvPwd@q4.local")
    finally:
        os.environ.pop("WORKOS_DB_Q4_URL", None)
    with pytest.raises(config_store.ConfigError):
        config_store.update_connections({"q4": "sqlite:///local.db"})


# ---------------------------------------------------------------------------
# Sync direction, lock and execution
# ---------------------------------------------------------------------------

def test_direction_and_locked_node_validation():
    state = config_store.load_state()
    assert sync_service.resolve_direction("auto", state) == ("q4", "neon")
    with pytest.raises(SyncBlocked) as exc:
        sync_service.resolve_direction("neon_to_q4", state)
    assert exc.value.code == "DIRECTION_MISMATCH"
    assert sync_service.resolve_direction("q4_to_neon", state) == ("q4", "neon")

    config_store.update_connections({
        "q4": "postgresql+psycopg://u:p@127.0.0.1:5432/q4",
        "neon": "postgresql+psycopg://u:p@127.0.0.1:5432/neon",
        "supabase": "postgresql+psycopg://u:p@127.0.0.1:5432/supabase",
    })
    with pytest.raises(SyncBlocked) as exc:
        sync_service.validate_sync_request("q4", "supabase", state)
    assert exc.value.code == "NODE_LOCKED"
    with pytest.raises(SyncBlocked) as exc:
        sync_service.validate_sync_request("neon", "q4", state)
    assert exc.value.code == "SOURCE_NOT_ACTIVE_PRIMARY"


def test_execute_sync_blocks_split_brain_before_running_tools(monkeypatch):
    config_store.update_connections({
        "q4": "postgresql+psycopg://u:p@127.0.0.1:5432/q4",
        "neon": "postgresql+psycopg://u:p@127.0.0.1:5432/neon",
    })
    monkeypatch.setattr(sync_service, "probe_node", lambda node, url: {
        "connectivity": "ok", "latency_ms": 1, "alembic_revision": "0062", "size_bytes": 1,
        "server_version": "16", "marker": {"node_key": node, "role": "primary" if node == "neon" else "standby",
                                           "generation": 9 if node == "neon" else 1},
        "error": None,
    })
    called = []
    monkeypatch.setattr(sync_service, "run_command", lambda *a, **k: called.append(a))
    entry = sync_service.execute_sync("q4", "neon", trigger="manual", actor="owner")
    assert entry["status"] == "failed"
    assert "主库" in entry["message"] or "代次" in entry["message"]
    assert called == []


def _wire_sync_fakes(monkeypatch, *, restore_rc=0, target_marker=None):
    config_store.update_connections({
        "q4": "postgresql+psycopg://u:p@127.0.0.1:5432/q4",
        "neon": "postgresql+psycopg://u:p@127.0.0.1:5432/neon",
    })
    markers = {
        "q4": {"node_key": "q4", "role": "primary", "generation": 2},
        "neon": target_marker or {"node_key": "neon", "role": "standby", "generation": 2},
    }
    monkeypatch.setattr(sync_service, "probe_node", lambda node, url: {
        "connectivity": "ok", "latency_ms": 1, "alembic_revision": "0062", "size_bytes": 1,
        "server_version": "16", "marker": markers[node], "error": None,
    })
    marker_writes = []
    monkeypatch.setattr(sync_service, "write_marker_to",
                        lambda url, node, role, generation, sync_id=None: marker_writes.append((node, role, generation)))
    snapshot = {"table_count": 10, "key_tables": {"users": 4, "invoices": 2}}
    monkeypatch.setattr(sync_service, "consistency_snapshot", lambda url: snapshot)
    monkeypatch.setattr(sync_service, "_tool_path", lambda env, binary: binary)
    commands = []

    def fake_run(args, timeout=3600):
        commands.append(args)
        if args[0] == "pg_dump":
            path = args[args.index("--file") + 1]
            with open(path, "wb") as handle:
                handle.write(b"dump-bytes")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        return SimpleNamespace(returncode=restore_rc, stdout="", stderr="restore boom" if restore_rc else "")

    monkeypatch.setattr(sync_service, "run_command", fake_run)
    return commands, marker_writes


def test_execute_sync_uses_single_transaction_and_updates_markers(monkeypatch):
    commands, marker_writes = _wire_sync_fakes(monkeypatch)
    entry = sync_service.execute_sync("q4", "neon", trigger="manual", actor="owner")
    assert entry["status"] == "succeeded", entry["message"]
    assert entry["consistency"]["status"] == "ok"
    assert len(commands) == 2
    assert commands[0][0] == "pg_dump"
    restore = commands[1]
    assert restore[0] == "pg_restore"
    for flag in ("--single-transaction", "--exit-on-error", "--clean", "--if-exists"):
        assert flag in restore
    assert marker_writes[0][0] == "q4" and marker_writes[0][1] == "primary"
    # Target marker is written as standby after restore (critical anti-split-brain step).
    target_writes = [item for item in marker_writes if item[0] == "neon"]
    assert target_writes and target_writes[-1][1] == "standby"
    assert target_writes[-1][2] == 3
    history = config_store.recent_history()
    assert history[0]["id"] == entry["id"] and history[0]["status"] == "succeeded"


def test_execute_sync_restore_failure_keeps_target_untouched(monkeypatch):
    commands, marker_writes = _wire_sync_fakes(monkeypatch, restore_rc=1)
    entry = sync_service.execute_sync("q4", "neon", trigger="manual", actor="owner")
    assert entry["status"] == "failed"
    assert "回滚" in entry["message"]
    assert not [item for item in marker_writes if item[0] == "neon"]
    assert not sync_service.lock_is_held()


# ---------------------------------------------------------------------------
# Planned primary switch
# ---------------------------------------------------------------------------

def test_switch_primary_rejects_locked_supabase():
    with pytest.raises(SyncBlocked) as exc:
        sync_service.switch_primary("supabase")
    assert exc.value.code == "NODE_LOCKED"
    assert config_store.load_state()["config"]["active_primary"] == "q4"


def test_switch_primary_runs_precheck_sync_and_promotes(monkeypatch):
    config_store.update_connections({
        "q4": "postgresql+psycopg://u:p@127.0.0.1:5432/q4",
        "neon": "postgresql+psycopg://u:p@127.0.0.1:5432/neon",
    })
    markers = {
        "q4": {"node_key": "q4", "role": "primary", "generation": 1},
        "neon": {"node_key": "neon", "role": "standby", "generation": 1},
    }
    monkeypatch.setattr(sync_service, "probe_node", lambda node, url: {
        "connectivity": "ok", "latency_ms": 1, "alembic_revision": "0062", "size_bytes": 1,
        "server_version": "16", "marker": markers[node], "error": None,
    })
    monkeypatch.setattr(sync_service, "execute_sync",
                        lambda *a, **k: {"status": "succeeded", "id": "job-1", "message": "ok"})
    snapshot = {"table_count": 10, "key_tables": {"users": 4}}
    monkeypatch.setattr(sync_service, "consistency_snapshot", lambda url: snapshot)
    writes = []
    monkeypatch.setattr(sync_service, "write_marker_to",
                        lambda url, node, role, generation, sync_id=None: writes.append((node, role, generation)))
    result = sync_service.switch_primary("neon", sync_first=True, verify_consistency=True, actor="owner")
    assert result["status"] == "switched"
    assert result["active_primary"] == "neon"
    assert result["previous_primary"] == "q4"
    assert result["restart_required"] is True
    assert "DATABASE_URL" in result["restart_instruction"]
    assert result["generation"] == 2
    assert writes == [("neon", "primary", 2), ("q4", "standby", 2)]
    state = config_store.load_state()
    assert state["config"]["active_primary"] == "neon"
    # After the switch, reverse sync Neon -> Q4 becomes the active direction.
    assert sync_service.resolve_direction("auto", state) == ("neon", "q4")


def test_switch_primary_aborts_on_consistency_mismatch(monkeypatch):
    config_store.update_connections({
        "q4": "postgresql+psycopg://u:p@127.0.0.1:5432/q4",
        "neon": "postgresql+psycopg://u:p@127.0.0.1:5432/neon",
    })
    monkeypatch.setattr(sync_service, "probe_node", lambda node, url: {
        "connectivity": "ok", "latency_ms": 1, "alembic_revision": "0062", "size_bytes": 1,
        "server_version": "16", "marker": None, "error": None,
    })
    monkeypatch.setattr(sync_service, "execute_sync",
                        lambda *a, **k: {"status": "succeeded", "id": "job-1", "message": "ok"})
    snapshots = iter([
        {"table_count": 10, "key_tables": {"users": 4}},
        {"table_count": 10, "key_tables": {"users": 3}},
    ])
    monkeypatch.setattr(sync_service, "consistency_snapshot", lambda url: next(snapshots))
    monkeypatch.setattr(sync_service, "write_marker_to", lambda *a, **k: pytest.fail("must not promote"))
    with pytest.raises(SyncBlocked) as exc:
        sync_service.switch_primary("neon")
    assert exc.value.code == "CONSISTENCY_FAILED"
    assert config_store.load_state()["config"]["active_primary"] == "q4"


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

def _client(roles=("owner",)):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: Mock()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        id=1, username="owner", email="owner@example.com", display_name="Owner",
        roles=set(roles), ip_address="127.0.0.1",
    )
    return TestClient(app)


def test_database_center_requires_owner():
    with _client(roles=("viewer",)) as client:
        assert client.get("/api/v1/system/database-center/status").status_code == 403
        assert client.post("/api/v1/system/database-center/sync", json={}).status_code == 403
        assert client.put("/api/v1/system/database-center/schedule", json={}).status_code == 403
        assert client.post("/api/v1/system/database-center/switch-primary", json={"target_node": "neon"}).status_code == 403


def test_status_overview_reports_three_nodes_without_secrets():
    with _client() as client:
        response = client.get("/api/v1/system/database-center/status")
    assert response.status_code == 200
    body = response.json()
    keys = [node["key"] for node in body["nodes"]]
    assert keys == ["q4", "neon", "supabase"]
    supabase = next(node for node in body["nodes"] if node["key"] == "supabase")
    assert supabase["locked"] is True
    assert "暂未接入" in supabase["message"]
    assert supabase["connectivity"] == "locked"
    assert body["config"]["schedule_time"] == "03:00"
    assert body["config"]["timezone"] == "Asia/Shanghai"
    assert body["anti_split_brain"]["locked"] is False
    assert "secret" not in response.text.lower()


def test_schedule_endpoint_updates_and_validates():
    with _client() as client:
        ok = client.put("/api/v1/system/database-center/schedule", json={
            "auto_sync_enabled": False,
            "schedule_frequency": "daily",
            "schedule_time": "04:15",
            "snapshot_enabled": True,
        })
        assert ok.status_code == 200
        config = ok.json()["config"]
        assert config["schedule_time"] == "04:15"
        assert config["auto_sync_enabled"] is False
        assert config["snapshot_enabled"] is True
        assert config["next_run_at"] is None
        bad = client.put("/api/v1/system/database-center/schedule", json={"schedule_time": "99:99"})
        assert bad.status_code == 422
        assert bad.json()["code"] == "INVALID_SCHEDULE_CONFIG"


def test_connections_endpoint_masks_passwords():
    with _client() as client:
        response = client.put("/api/v1/system/database-center/connections", json={
            "q4": "postgresql+psycopg://owner:TopSecret@127.0.0.1:5432/workos",
        })
    assert response.status_code == 200
    assert "TopSecret" not in response.text
    assert response.json()["connections"]["q4"]["display"] == "127.0.0.1:5432/workos"


def test_sync_and_switch_endpoints_guard_locked_supabase():
    with _client() as client:
        locked = client.post("/api/v1/system/database-center/switch-primary", json={"target_node": "supabase"})
        assert locked.status_code == 400
        assert locked.json()["code"] == "NODE_LOCKED"
        # No node connections configured yet -> sync rejected cleanly (not 500).
        no_config = client.post("/api/v1/system/database-center/sync", json={"direction": "auto"})
        assert no_config.status_code == 400
        assert no_config.json()["code"] == "NODE_NOT_CONFIGURED"


def test_sync_endpoint_returns_background_job(monkeypatch):
    fake_job = {
        "id": "abc123", "kind": "sync", "source": "q4", "target": "neon", "trigger": "manual",
        "actor": "owner", "status": "running", "started_at": "2026-12-30T00:00:00+00:00",
        "finished_at": None, "duration_ms": None, "message": "同步任务已开始", "logs": [],
    }
    captured = {}

    def fake_start(direction, *, trigger, actor):
        captured.update(direction=direction, trigger=trigger, actor=actor)
        return fake_job

    monkeypatch.setattr(sync_service, "start_sync_job", fake_start)
    with _client() as client:
        response = client.post("/api/v1/system/database-center/sync", json={"direction": "auto"})
        assert response.status_code == 200
        assert response.json()["id"] == "abc123"
        job = client.get("/api/v1/system/database-center/jobs/abc123")
        # Job was not persisted by the fake; endpoint reports a clean 404.
        assert job.status_code == 404
    assert captured == {"direction": "auto", "trigger": "manual", "actor": "owner"}


# ---------------------------------------------------------------------------
# deployment_targets: self-hosted single database mode
# ---------------------------------------------------------------------------

def test_self_hosted_single_database_targets_and_runtime_validation():
    from app.core.deployment_targets import (
        production_targets,
        raw_archive_ready,
        single_database_runtime,
        validate_live_runtime,
    )

    url = "postgresql+psycopg://workos:secret@127.0.0.1:5432/workos?sslmode=disable"
    env = {"DB_PROVIDER": "self_hosted", "RAW_DB_ENABLED": "false", "DATABASE_URL": url}
    targets = production_targets(env)
    assert targets["provider"] == "self_hosted"
    assert targets["raw_enabled"] is False
    assert targets["business"].host == "127.0.0.1"
    assert targets["business_migration"].host == "127.0.0.1"

    settings = SimpleNamespace(
        app_env="production", db_provider="self_hosted", database_url=url, raw_db_enabled=False,
        storage_backend="r2", r2_bucket="work-os-production",
        r2_endpoint_url="https://6023c5c1a7870ab69144389d71bca0a8.r2.cloudflarestorage.com",
    )
    assert single_database_runtime(settings) is True
    assert raw_archive_ready(settings) is True
    validate_live_runtime(settings)
    # Self-hosted Q4 may run with local or R2 storage in single-DB and dual-DB modes.
    validate_live_runtime(SimpleNamespace(**{**settings.__dict__, "storage_backend": "local"}))
    dual = SimpleNamespace(
        app_env="production", db_provider="self_hosted",
        database_url=url, raw_database_url="postgresql+psycopg://workos:secret@127.0.0.1:5432/workos_raw",
        raw_db_enabled=True, storage_backend="local", r2_bucket=None, r2_endpoint_url=None,
    )
    validate_live_runtime(dual)
    with pytest.raises(ValueError):
        production_targets({**env, "DATABASE_URL": "sqlite:///local.db"})
    with pytest.raises(ValueError):
        production_targets({"DB_PROVIDER": "self_hosted", "RAW_DB_ENABLED": "true", "DATABASE_URL": url})


def test_snapshot_pruning_keeps_latest_five_versions_locally_and_in_r2(tmp_path):
    snap_dir = tmp_path / "snapshots"
    snap_dir.mkdir()
    names = [f"2027010{i}-030000-job{i}.dump.gz" for i in range(1, 8)]
    for name in names:
        (snap_dir / name).write_bytes(b"gz")
    # Non-snapshot files must never be touched.
    (snap_dir / "keep.txt").write_text("ok", encoding="utf-8")

    removed = sync_service._prune_local_snapshots(snap_dir, keep=5)
    assert removed == 2
    remaining = sorted(p.name for p in snap_dir.iterdir())
    assert remaining == names[2:] + ["keep.txt"]

    deleted_keys: list[str] = []

    class FakeR2Client:
        def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
            if ContinuationToken is None:
                return {
                    "Contents": [{"Key": f"{Prefix}{n}"} for n in names[:4]],
                    "IsTruncated": True,
                    "NextContinuationToken": "page2",
                }
            return {
                "Contents": [{"Key": f"{Prefix}{n}"} for n in names[4:]] + [{"Key": f"{Prefix}readme.txt"}],
                "IsTruncated": False,
            }

        def delete_object(self, Bucket, Key):
            deleted_keys.append(Key)

    pruned_r2 = sync_service._prune_r2_snapshots(FakeR2Client(), "work-os-production", "db-snapshots/q4/", keep=5)
    assert pruned_r2 == 2
    assert deleted_keys == [f"db-snapshots/q4/{names[0]}", f"db-snapshots/q4/{names[1]}"]


def test_require_q4_environment_allows_q4_production_and_blocks_cloud_run(monkeypatch):
    from app.core.errors import AppError
    from app.modules.database_center.router import require_q4_environment

    monkeypatch.delenv("K_SERVICE", raising=False)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DB_PROVIDER", "self_hosted")
    require_q4_environment()

    monkeypatch.setenv("DB_PROVIDER", "supabase")
    with pytest.raises(AppError) as exc:
        require_q4_environment()
    assert exc.value.code == "Q4_ONLY"

    monkeypatch.setenv("DB_PROVIDER", "self_hosted")
    monkeypatch.setenv("K_SERVICE", "work-os-production")
    with pytest.raises(AppError) as exc2:
        require_q4_environment()
    assert exc2.value.code == "Q4_ONLY"


def test_state_dir_falls_back_to_workos_db_center_state_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("WORKOS_DB_CENTER_DIR", raising=False)
    expected = tmp_path / "persisted-state"
    monkeypatch.setenv("WORKOS_DB_CENTER_STATE_DIR", str(expected))
    assert config_store.state_dir() == expected


def test_scheduler_dedup_checks_persisted_history():
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    state = {
        "history": [
            {"trigger": "manual", "started_at": "2027-01-02T19:00:00+00:00"},
            {"trigger": "schedule", "started_at": "2027-01-02T19:00:05+00:00"},
        ]
    }
    # 2027-01-02T19:00:05Z is 2027-01-03 03:00:05 Asia/Shanghai
    assert sync_service._already_scheduled_today(state, "2027-01-03", tz) is True
    assert sync_service._already_scheduled_today(state, "2027-01-04", tz) is False
