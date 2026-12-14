"""Request-scoped, credential-free performance logging for both deployments."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
import os
from time import perf_counter

from starlette.types import ASGIApp, Receive, Scope, Send

logger = logging.getLogger("uvicorn.error")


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
            logger.info(json.dumps({
                "event": "work_os.request_performance",
                "service": os.environ.get("K_SERVICE") or "work-os",
                "deployment": "cloud-run" if os.environ.get("K_SERVICE") else "non-cloud-run",
                "revision": os.environ.get("K_REVISION") or os.environ.get("APP_RELEASE_SHA"),
                "method": scope.get("method"),
                "route": route,
                "status": status,
                "failed": failed,
                "duration_ms": ms(perf_counter() - started),
                "sql_count": metrics.sql_count,
                "sql_errors": metrics.sql_errors,
                "sql_ms": ms(metrics.sql_seconds),
                "sql_max_ms": ms(metrics.sql_max_seconds),
                "db_acquisition_count": metrics.acquisition_count,
                "db_acquisition_ms": ms(metrics.acquisition_seconds),
                "db_acquisition_errors": metrics.acquisition_errors,
            }, ensure_ascii=False))
