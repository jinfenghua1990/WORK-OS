from __future__ import annotations

import os
from pathlib import Path
import sys
import traceback


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
LOG_DIR = REPO_ROOT / ".local"
LOG_FILE = LOG_DIR / "uvicorn-8086.log"
HOST = "127.0.0.1"
PORT = 8086


def main() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_FILE.open("a", encoding="utf-8", buffering=1)
    sys.stdout = log
    sys.stderr = log
    try:
        os.chdir(BACKEND_DIR)
        sys.path.insert(0, str(BACKEND_DIR))
        import uvicorn

        from app.core.config import get_settings
        from app.core.deployment_targets import validate_live_runtime

        settings = get_settings()
        validate_live_runtime(settings)
        uvicorn.run("app.main:app", host=HOST, port=PORT)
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
