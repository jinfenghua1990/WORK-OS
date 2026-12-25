"""Runtime mode helpers shared by background workers and local-only endpoints.

The durable SQLite queues (``~/.workos/*.sqlite``) can only be drained by the
process that owns the local worker threads. Cloud Run instances are stateless
and short-lived, so the same endpoints must never accept work there: a 202
response would promise processing that can never happen and the payload would
be lost when the instance is recycled.
"""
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
