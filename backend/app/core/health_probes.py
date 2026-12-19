"""Read-only runtime probes shown in the system monitor panel.

All probes are best-effort and never raise: a probe that cannot be performed
reports ``available: false`` instead of failing the monitor endpoint.

Deliberate constraints:
- Never execute SQLAlchemy statements here (the monitor endpoint's SQL count
  is asserted by tests); SQLite queue files are read with the stdlib driver
  and connection-pool numbers come from the pool object itself.
- Never expose credentials, SQL text or DSNs.
"""
from __future__ import annotations

import socket
import sqlite3
import threading
from pathlib import Path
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


def _queue_counts(folder: Path) -> dict[str, int] | None:
    """Sum job states across every scope database in one queue folder."""
    if not folder.is_dir():
        return None
    counts = dict(_EMPTY_STATES)
    try:
        files = sorted(folder.glob("*.sqlite"))
    except OSError:
        return None
    for path in files:
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)
            try:
                for state, total in conn.execute("SELECT state, count(*) FROM jobs GROUP BY state"):
                    if state in counts:
                        counts[state] += int(total or 0)
            finally:
                conn.close()
        except sqlite3.Error:
            # A busy/partially written database must not break the probe.
            continue
    return counts


def queue_snapshot() -> dict[str, Any]:
    """Local loopback queue service health plus job backlog."""
    services: list[dict[str, Any]] = []
    backlog = 0
    errors = 0
    for key, label, port, folder in QUEUE_SERVICES:
        counts = _queue_counts(Path.home() / ".workos" / folder)
        states = counts or dict(_EMPTY_STATES)
        pending = states["queued"] + states["running"]
        backlog += pending
        errors += states["error"]
        worker_thread = _EMBEDDED_WORKERS.get(key)
        embedded_alive = bool(worker_thread and worker_thread.is_alive())
        services.append({
            "key": key,
            "label": label,
            "port": port,
            "mode": "embedded" if worker_thread is not None else "sidecar",
            "listening": embedded_alive or _port_listening(port),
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
