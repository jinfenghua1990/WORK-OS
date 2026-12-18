"""Request-scoped, credential-free performance logging for both deployments."""
from __future__ import annotations

from collections import deque
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
import os
from threading import Lock
from time import perf_counter

from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("uvicorn.error")

# In-process rolling window of recent API durations for the system monitor
# panel. Bounded, credential-free and reset on process restart.
_RECENT_LIMIT = 200
_recent_lock = Lock()
_recent: deque[dict] = deque(maxlen=_RECENT_LIMIT)


def record_recent(route: str, status: int, duration_ms: float, sql_count: int) -> None:
    try:
        with _recent_lock:
            _recent.append({
                "route": route,
                "status": status,
                "duration_ms": duration_ms,
                "sql_count": sql_count,
            })
    except Exception:
        # Probe bookkeeping must never affect request handling.
        pass


def recent_latency() -> dict:
    """Summarise the last requests: p50/p95/max and the slowest routes."""
    with _recent_lock:
        samples = list(_recent)
    if not samples:
        return {"samples": 0, "p50_ms": None, "p95_ms": None, "max_ms": None, "slowest": []}
    durations = sorted(float(s["duration_ms"]) for s in samples)
    count = len(durations)

    def _pct(ordered: list[float], ratio: float) -> float:
        index = min(len(ordered) - 1, int(len(ordered) * ratio))
        return round(ordered[index], 2)

    per_route: dict[str, list[float]] = {}
    for sample in samples:
        per_route.setdefault(str(sample["route"]), []).append(float(sample["duration_ms"]))
    slowest = sorted(
        (
            {
                "route": route,
                "samples": len(values),
                "p95_ms": _pct(sorted(values), 0.95),
                "max_ms": round(max(values), 2),
            }
            for route, values in per_route.items()
        ),
        key=lambda item: item["p95_ms"],
        reverse=True,
    )[:3]
    return {
        "samples": count,
        "p50_ms": _pct(durations, 0.5),
        "p95_ms": _pct(durations, 0.95),
        "max_ms": round(durations[-1], 2),
        "slowest": slowest,
    }


@dataclass
class RequestMetrics:
    sql_count: int = 0
    sql_errors: int = 0
    sql_seconds: float = 0.0
    sql_max_seconds: float = 0.0
    acquisition_count: int = 0
    acquisition_seconds: float = 0.0
    acquisition_errors: int = 0

    def record_sql(self, elapsed: float, failed: bool = False) -> None:
        self.sql_count += 1
        self.sql_errors += int(failed)
        self.sql_seconds += elapsed
        self.sql_max_seconds = max(self.sql_max_seconds, elapsed)


# A mutable per-request object is intentionally shared with AnyIO worker threads.
# ContextVar assignments in a sync dependency would not propagate back to ASGI.
current_metrics: ContextVar[RequestMetrics | None] = ContextVar(
    "work_os_request_metrics", default=None
)


class RequestPerformanceMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return

        metrics = RequestMetrics()
        token = current_metrics.set(metrics)
        started = perf_counter()
        status = 500
        failed = False

        async def timed_send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, timed_send)
        except BaseException:
            failed = True
            raise
        finally:
            current_metrics.reset(token)
            # Only a registered route template, never the raw URL, query string,
            # headers, cookies, request body, SQL text or parameters.
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            ms = lambda seconds: round(seconds * 1000, 2)
            duration_ms = ms(perf_counter() - started)
            record_recent(route, status, duration_ms, metrics.sql_count)
            logger.info(json.dumps({
                "event": "work_os.request_performance",
                "service": os.environ.get("K_SERVICE") or "work-os",
                "deployment": "cloud-run" if os.environ.get("K_SERVICE") else "non-cloud-run",
                "revision": os.environ.get("K_REVISION") or os.environ.get("APP_RELEASE_SHA"),
                "method": scope.get("method"),
                "route": route,
                "status": status,
                "failed": failed,
                "duration_ms": duration_ms,
                "sql_count": metrics.sql_count,
                "sql_errors": metrics.sql_errors,
                "sql_ms": ms(metrics.sql_seconds),
                "sql_max_ms": ms(metrics.sql_max_seconds),
                "db_acquisition_count": metrics.acquisition_count,
                "db_acquisition_ms": ms(metrics.acquisition_seconds),
                "db_acquisition_errors": metrics.acquisition_errors,
            }, ensure_ascii=False))
