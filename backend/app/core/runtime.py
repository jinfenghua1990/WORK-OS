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
from app.core.errors import AppError


def local_queue_runtime(settings: Settings | None = None) -> bool:
    """Return True only when the local queue workers can actually run."""
    cfg = settings or get_settings()
    return cfg.app_env != "test" and not os.environ.get("K_SERVICE")


def cloud_run_runtime() -> bool:
    """Return True when the process runs inside Google Cloud Run."""
    return bool(os.environ.get("K_SERVICE"))


def require_local_queue() -> None:
    """Reject queue traffic where no worker can drain it (Cloud Run, tests).

    Kept next to the predicate it enforces so the endpoint gate and the worker
    start-up can never drift apart: a queue endpoint that accepts work while no
    worker runs promises processing that can never happen.
    """
    if not local_queue_runtime():
        raise AppError(
            "QUEUE_UNAVAILABLE",
            "导入队列仅在本机运行环境中可用；云端请使用原件中心的同步上传接口",
            status_code=503,
        )
