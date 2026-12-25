from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import urllib.request


def is_healthy() -> bool:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8086/api/v1/health", timeout=10) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> int:
    if is_healthy():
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
