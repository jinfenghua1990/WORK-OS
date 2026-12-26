from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
HEALTH_TIMEOUT = 30.0


def local_port() -> int:
    env_file = ROOT / ".env"
    if env_file.is_file():
        match = re.search(r"^\s*APP_PORT\s*=\s*['\"]?(\d+)['\"]?", env_file.read_text(encoding="utf-8"), re.M)
        if match:
            port = int(match.group(1))
            if 1 <= port <= 65535:
                return port
    return 8086


def is_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=HEALTH_TIMEOUT) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> int:
    port = local_port()
    # Two consecutive failed probes avoid a slow remote DB query triggering a restart.
    if is_healthy(port) or is_healthy(port):
        return 0
    script = Path(__file__).resolve().with_name("watchdog-backend.ps1")
    proc = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-WindowStyle",
            "Hidden",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
        ],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
        check=False,
    )
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
