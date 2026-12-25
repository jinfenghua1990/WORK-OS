"""Read-only runtime probes shown in the system monitor panel.

All probes are best-effort and never raise: a probe that cannot be performed
reports ``available: false`` instead of failing the monitor endpoint.

Deliberate constraints:
- Never execute SQLAlchemy statements here (the monitor endpoint's SQL count
  is asserted by tests); queue counts come from the monitor query
  and connection-pool numbers come from the pool object itself.
- Never expose credentials, SQL text or DSNs.
"""
from __future__ import annotations

import socket
import threading
from typing import Any

# Queue services embedded inside the 8086 API process (ports kept as fallback probes
# when standalone sidecar processes are used instead of embedded worker threads).
QUEUE_SERVICES: tuple[tuple[str, str, int, str], ...] = (
    ("invoice", "发票队列", 18086, "invoice-queue"),
    ("import", "导入队列", 18087, "import-queue"),
    ("structured", "结构化导入队列", 18088, "structured-import-queue"),
)

_EMBEDDED_WORKERS: dict[str, threading.Thread] = {}


def register_worker(key: str, thread: threading.Thread) -> None:
    _EMBEDDED_WORKERS[key] = thread

_EMPTY_STATES = {"queued": 0, "running": 0, "done": 0, "error": 0}


def _port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def queue_snapshot(rows=()) -> dict[str, Any]:
    """Shared job counts and local worker status."""
    from app.core.runtime import cloud_run_runtime
    cloud = cloud_run_runtime()
    services: list[dict[str, Any]] = []
    backlog = 0
    errors = 0
    for key, label, port, folder in QUEUE_SERVICES:
        states = dict(_EMPTY_STATES)
        states.update({r["state"]: r["total"] for r in rows if r["family"] == key})
        pending = states["queued"] + states["running"]
        backlog += pending
        errors += states["error"]
        worker_thread = _EMBEDDED_WORKERS.get(key)
        embedded_alive = bool(worker_thread and worker_thread.is_alive())
        services.append({
            "key": key,
            "label": label,
            "port": port,
            "mode": "request" if cloud else "embedded" if worker_thread is not None else "sidecar",
            "listening": cloud or embedded_alive or _port_listening(port),
            "pending": pending,
            "states": states,
        })
    return {"services": services, "backlog": backlog, "errors": errors}


def pool_snapshot(db: Any, settings: Any) -> dict[str, Any] | None:
    """Database connection-pool occupancy for the session's engine."""
    try:
        bind = db.get_bind()
        engine = getattr(bind, "engine", bind)
        pool = getattr(engine, "pool", None)
        if pool is None:
            return None
        size = pool.size()
        checked_out = pool.checkedout()
    except Exception:
        return None
    if not isinstance(size, int) or not isinstance(checked_out, int):
        return None
    max_overflow = int(getattr(settings, "db_max_overflow", 0) or 0)
    capacity = size + max_overflow
    # ``overflow()`` is an internal offset relative to pool_size (starts at
    # -pool_size); the number of overflow connections currently in use is
    # checked_out beyond pool_size.
    overflow_in_use = max(0, checked_out - size)
    return {
        "size": size,
        "checked_out": checked_out,
        "max_overflow": max_overflow,
        "capacity": capacity,
        "overflow_in_use": overflow_in_use,
        "pre_ping": bool(getattr(settings, "db_pool_pre_ping", True)),
        "recycle_seconds": int(getattr(settings, "db_pool_recycle", -1)),
        "use_lifo": bool(getattr(settings, "db_pool_use_lifo", False)),
    }
