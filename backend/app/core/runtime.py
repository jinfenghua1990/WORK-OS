"""Runtime mode helpers for shared imports and local worker threads."""
from __future__ import annotations

import os

from app.core.config import Settings, get_settings


def local_queue_runtime(settings: Settings | None = None) -> bool:
    """Return True only when the local queue workers can actually run."""
    cfg = settings or get_settings()
    return cfg.app_env != "test" and not os.environ.get("K_SERVICE")


def cloud_run_runtime() -> bool:
    """Return True when the process runs inside Google Cloud Run."""
    return bool(os.environ.get("K_SERVICE"))
