"""Guards for the single local 8086 launcher and its watchdog/delegation scripts."""
from __future__ import annotations

import importlib.util
from importlib.machinery import SourceFileLoader
import os
from pathlib import Path
from types import SimpleNamespace
import urllib.error
import urllib.request

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_pyw(module_name: str, filename: str):
    path = REPO_ROOT / "scripts" / filename
    loader = SourceFileLoader(module_name, str(path))
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_launcher_http_host_normalizes_bind_addresses():
    mod = _load_pyw("workos_launcher_host", "run_8086_service.pyw")
    assert mod._http_host("0.0.0.0") == "127.0.0.1"
    assert mod._http_host("::") == "127.0.0.1"
    assert mod._http_host("127.0.0.1") == "127.0.0.1"
    assert mod._http_host("::1") == "[::1]"


def test_launcher_rotates_log_only_when_over_limit(tmp_path, monkeypatch):
    mod = _load_pyw("workos_launcher_rotate", "run_8086_service.pyw")
    log = tmp_path / "uvicorn-8086.log"
    rotated = log.with_suffix(".log.1")
    monkeypatch.setattr(mod, "LOG_FILE", log)
    monkeypatch.setattr(mod, "MAX_LOG_BYTES", 100)

    log.write_text("small", encoding="utf-8")
    mod._rotate_log_if_needed()
    assert log.exists()
    assert not rotated.exists()

    log.write_text("x" * 101, encoding="utf-8")
    mod._rotate_log_if_needed()
    assert not log.exists()
    assert rotated.read_text(encoding="utf-8") == "x" * 101

    log.write_text("y" * 101, encoding="utf-8")
    mod._rotate_log_if_needed()
    assert rotated.read_text(encoding="utf-8") == "y" * 101


def test_launcher_detects_healthy_unhealthy_and_unreachable(monkeypatch):
    mod = _load_pyw("workos_launcher_probe", "run_8086_service.pyw")

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: FakeResponse())
    assert mod._existing_service(8086, "127.0.0.1") is True

    def raise_http(*a, **k):
        raise urllib.error.HTTPError("http://127.0.0.1:8086/api/v1/health", 503, "degraded", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", raise_http)
    assert mod._existing_service(8086, "127.0.0.1") is False

    def raise_conn(*a, **k):
        raise OSError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", raise_conn)
    assert mod._existing_service(8086, "127.0.0.1") is None


@pytest.mark.skipif(os.name != "nt", reason="Windows named mutex")
def test_instance_lock_blocks_second_launcher():
    mod = _load_pyw("workos_launcher_mutex", "run_8086_service.pyw")
    assert mod._acquire_instance_lock(65500) is True
    try:
        assert mod._acquire_instance_lock(65500) is False
    finally:
        import ctypes

        if mod._INSTANCE_LOCK:
            ctypes.WinDLL("kernel32").CloseHandle(mod._INSTANCE_LOCK)


def test_watchdog_reads_port_from_env_with_safe_fallback(tmp_path, monkeypatch):
    mod = _load_pyw("workos_watchdog_silent", "watchdog_silent.pyw")
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    env = tmp_path / ".env"

    env.write_text("APP_PORT=8099\n", encoding="utf-8")
    assert mod.local_port() == 8099

    env.write_text("APP_PORT=70000\n", encoding="utf-8")
    assert mod.local_port() == 8086

    env.unlink()
    assert mod.local_port() == 8086


def test_all_local_scripts_delegate_to_single_launcher():
    scripts = REPO_ROOT / "scripts"
    for name in (
        "run-backend.cmd",
        "start-local-8086.cmd",
        "watchdog-backend.ps1",
        "watchdog_silent.pyw",
        "dev-start.ps1",
    ):
        text = (scripts / name).read_text(encoding="utf-8")
        assert "run_8086_service.pyw" in text or "watchdog-backend.ps1" in text, name
    for path in scripts.iterdir():
        if path.suffix in (".ps1", ".cmd", ".pyw"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert "-m uvicorn app.main:app" not in text, path.name


def test_dev_start_and_build_script_robustness_guards():
    dev_start = (REPO_ROOT / "scripts" / "dev-start.ps1").read_text(encoding="utf-8")
    assert "still in use after stopping previous backend processes" in dev_start
    assert "Start-Sleep -Milliseconds 500" in dev_start
    build = (REPO_ROOT / "scripts" / "build-frontend.ps1").read_text(encoding="utf-8")
    assert "Test-DependenciesFresh" in build
    assert "skipping npm ci" in build


def test_queue_snapshot_ignores_unknown_states_and_never_probes_ports(monkeypatch):
    from app.core import health_probes

    monkeypatch.setattr("app.core.runtime.cloud_run_runtime", lambda: False)
    monkeypatch.setattr(health_probes, "_EMBEDDED_WORKERS", {})
    rows = [
        {"family": "invoice", "state": "queued", "total": 3},
        {"family": "invoice", "state": "unknown_state", "total": 99},
        {"family": "import", "state": "error", "total": 2},
    ]
    snap = health_probes.queue_snapshot(rows)
    invoice = next(s for s in snap["services"] if s["key"] == "invoice")
    assert invoice["states"] == {"queued": 3, "running": 0, "done": 0, "error": 0}
    assert all("unknown_state" not in s["states"] for s in snap["services"])
    assert all(not s["listening"] for s in snap["services"])
    assert snap["backlog"] == 3
    assert snap["errors"] == 2


def test_session_cookie_name_follows_configured_port(monkeypatch):
    from app.core.security import session_cookie_name

    settings = SimpleNamespace(app_port=8086)
    monkeypatch.setattr("app.core.config.get_settings", lambda: settings)
    assert session_cookie_name(SimpleNamespace(scope={"server": ("127.0.0.1", 8086)})) == "workos_8086_session"
    assert session_cookie_name(SimpleNamespace(scope={"server": ("0.0.0.0", 8080)})) == "workos_v2_session"
    settings.app_port = 8090
    assert session_cookie_name(SimpleNamespace(scope={"server": ("127.0.0.1", 8090)})) == "workos_8090_session"
