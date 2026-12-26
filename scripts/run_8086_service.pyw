from __future__ import annotations

import os
from pathlib import Path
import sys
import traceback
import urllib.error
import urllib.request


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
LOG_DIR = REPO_ROOT / ".local"
LOG_FILE = LOG_DIR / "uvicorn-8086.log"
MAX_LOG_BYTES = 20 * 1024 * 1024
HEALTH_TIMEOUT = 30.0
_INSTANCE_LOCK = None


def _rotate_log_if_needed() -> None:
    """Bound the local service log on each launch; no external dependencies."""
    if not LOG_FILE.exists():
        return
    try:
        if LOG_FILE.stat().st_size < MAX_LOG_BYTES:
            return
        rotated = LOG_FILE.with_suffix(".log.1")
        if rotated.exists():
            rotated.unlink()
        LOG_FILE.replace(rotated)
    except OSError:
        pass


def _http_host(host: str) -> str:
    if host in ("0.0.0.0", "::"):
        return "127.0.0.1"
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def _existing_service(port: int, host: str) -> bool | None:
    """Return True if healthy, False if responding but unhealthy, None if unreachable."""
    url = f"http://{_http_host(host)}:{port}/api/v1/health"
    try:
        with urllib.request.urlopen(url, timeout=HEALTH_TIMEOUT) as resp:
            return resp.status == 200
    except urllib.error.HTTPError:
        return False
    except Exception:
        return None


def _acquire_instance_lock(port: int) -> bool:
    """Hold a Windows named mutex for the whole service lifetime.

    The scheduled task fires every 5 minutes; without this guard a second
    launcher can race the live process and fail binding with Errno 10048.
    """
    global _INSTANCE_LOCK
    if os.name != "nt":
        return True
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.CreateMutexW(None, False, f"Local\\WorkOS-Service-{port}")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _INSTANCE_LOCK = handle
    return True


def main() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    _rotate_log_if_needed()
    log = LOG_FILE.open("a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    try:
        os.chdir(BACKEND_DIR)
        if str(BACKEND_DIR) not in sys.path:
            sys.path.insert(0, str(BACKEND_DIR))
        import uvicorn

        from app.core.config import get_settings
        from app.core.deployment_targets import validate_live_runtime

        settings = get_settings()
        host = settings.app_host
        port = settings.app_port

        if not _acquire_instance_lock(port):
            print(f"[launcher] existing WorkOS instance on {host}:{port}; skipping", flush=True)
            return 0

        state = _existing_service(port, host)
        if state is True:
            print(f"[launcher] service already healthy on {host}:{port}; skipping", flush=True)
            return 0
        if state is False:
            print(f"[launcher] service on {host}:{port} is unhealthy; not binding a second instance", flush=True)
            return 1

        validate_live_runtime(settings)
        uvicorn.run("app.main:app", host=host, port=port)
        return 0
    except Exception:
        traceback.print_exc()
        return 1
    finally:
        try:
            log.flush()
            log.close()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
