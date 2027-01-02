from __future__ import annotations

from datetime import datetime, timezone
from html import escape
import logging
import os
import platform
from importlib.metadata import version
from pathlib import Path
import shutil
import time
from uuid import uuid4

from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.deployment_targets import validate_live_runtime
from app.core.architecture_monitor import ArchitectureMonitor, build_metadata
from app.core.capacity import capacity_report, read_business_size
from app.core.database import engine, get_db, health_snapshot
from app.core.errors import AppError, register_exception_handlers
from app.core.health_probes import pool_snapshot, queue_snapshot, register_worker
from app.core.runtime import cloud_run_runtime, local_queue_runtime
from app.core.security import session_cookie_name
from app.core.login_limits import LoginAttemptLimiter
from app.core.performance import RequestPerformanceMiddleware, recent_latency
from app.modules.ledger.historical import router as historical_router
from app.modules.ledger.historical_classification import router as historical_classification_router
from app.modules.ledger.historical_invoice_categories import router as historical_invoice_categories_router
from app.modules.ledger.historical_trial import router as historical_trial_router
from app.modules.ledger.historical_workflow import router as historical_workflow_router
from app.modules.ledger.historical_operational_drafts import router as historical_operational_drafts_router
from app.modules import accountant_pack, analytics, coffee, evidence, foundation, ledger, projects, treasury
from app.modules.business_bridge.router import router as business_bridge_router
from app.modules.database_center.router import router as database_center_router
from app.modules.data_rebuild.router import router as data_rebuild_router
from app.modules.tax_integration.router import router as tax_integration_source_router
from fastapi import APIRouter
from app.modules.foundation.deps import CurrentUser, get_current_user, get_session_profile, require_roles

ROADMAP_STAGES = [
    {"stage": 0, "layer": "Core", "title": "全新工程及公共框架", "acceptance": "能稳定运行", "status": "done"},
    {"stage": 1, "layer": "L1", "title": "主数据、权限、原件中心", "acceptance": "数据隔离和审计通过", "status": "done"},
    {"stage": 2, "layer": "L2", "title": "财务核算引擎", "acceptance": "借贷平衡、核销正确", "status": "done"},
    {"stage": 3, "layer": "L3", "title": "银行、发票、报销", "acceptance": "实际文件导入正确", "status": "done"},
    {"stage": 4, "layer": "L4", "title": "咖啡采购与库存", "acceptance": "先进先出计价、耗材扣减正确", "status": "done"},
    {"stage": 5, "layer": "L4", "title": "咖啡销售", "acceptance": "销售导入、防重、成本正确", "status": "active"},
    {"stage": 6, "layer": "L5", "title": "会务项目", "acceptance": "预算、费用、利润正确", "status": "active"},
    {"stage": 7, "layer": "L5", "title": "ALSVID 对接", "acceptance": "接口及财务关联正确", "status": "planned"},
    {"stage": 8, "layer": "L6", "title": "经营分析", "acceptance": "各模块数据汇总核平", "status": "planned"},
]

_STARTED_AT = time.time()
_UVICORN_VERSION = version("uvicorn")
_FASTAPI_VERSION = version("fastapi")


def _reported_port(settings: Settings) -> int:
    """Report the actual listening port without letting a bad PORT break monitor."""
    raw = os.environ.get("PORT")
    if raw:
        try:
            port = int(raw)
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
    return settings.app_port


def runtime_details(settings: Settings) -> dict[str, str | None]:
    host = (make_url(settings.database_url).host or "").lower().rstrip(".")
    cloud_run = cloud_run_runtime()
    self_hosted_q4 = settings.db_provider == "self_hosted" and not settings.raw_db_enabled
    tailnet_target = (os.environ.get("TAILSCALE_DB_TARGET_HOST") or "").strip() if self_hosted_q4 else ""
    if self_hosted_q4:
        database = "ZSpace Q4 PostgreSQL（Tailscale 尾网）" if tailnet_target else "ZSpace Q4 PostgreSQL"
    elif host.endswith(".neon.tech"):
        database = "Neon PostgreSQL"
    elif host.endswith((".supabase.co", ".pooler.supabase.com")):
        database = "Supabase PostgreSQL"
    else:
        database = "PostgreSQL"
    q4_runtime = not cloud_run and (
        (os.environ.get("DEPLOY_RUNTIME") or "").strip().lower() == "zspace-q4"
        or self_hosted_q4
    )
    return {
        "environment": settings.app_env,
        "service": os.environ.get("K_SERVICE") or settings.app_name,
        "server": "Google Cloud Run" if cloud_run else ("ZSpace Q4 (Docker)" if q4_runtime else platform.system()),
        "region": os.environ.get("DEPLOY_REGION") if cloud_run else ("zspace-q4" if q4_runtime else None),
        "revision": os.environ.get("K_REVISION") if cloud_run else None,
        "release": os.environ.get("APP_RELEASE_SHA") or None,
        "runtime": f"Python {platform.python_version()} · FastAPI {_FASTAPI_VERSION} · Uvicorn {_UVICORN_VERSION}",
        "database": database,
        "storage": "Cloudflare R2" if settings.storage_backend == "r2" else "本地文件系统",
        "storage_protocol": "S3-compatible API" if settings.storage_backend == "r2" else None,
    }


def create_app(settings_override: Settings | None = None) -> FastAPI:
    """Assemble the Work-OS 2.0 modular monolith FastAPI application."""
    settings = settings_override or get_settings()
    if settings.app_env != "test":
        validate_live_runtime(settings)
    from contextlib import asynccontextmanager
    @asynccontextmanager
    async def queue_lifespan(app):
        import threading
        from app.modules.treasury import invoice_queue
        from app.modules.evidence import import_queue, structured_queue
        stop = threading.Event()
        # Local workers poll PostgreSQL. Cloud Run handles jobs during upload requests.
        if local_queue_runtime(settings):
            for key, target in (
                ("invoice", invoice_queue.worker),
                ("import", import_queue.work),
                ("structured", structured_queue.work),
            ):
                t = threading.Thread(target=target, args=(stop,), daemon=True, name=f"workos-queue-{key}")
                register_worker(key, t)
                t.start()
            from app.core.import_jobs import poll_pending
            signals = {"invoice": invoice_queue.wake, "import": import_queue.signal,
                       "structured": structured_queue.signal}
            recovery = threading.Thread(target=poll_pending, args=(stop, signals), daemon=True,
                                        name="workos-queue-recovery")
            register_worker("queue-recovery", recovery)
            recovery.start()
            from app.modules.ledger.subject_refresh_worker import local_runtime, refresh_worker
            if local_runtime(settings) and settings.lemonclaw_read_enabled and settings.lemonclaw_subject_auto_refresh:
                t = threading.Thread(target=refresh_worker, args=(stop, settings), daemon=True,
                                     name="workos-lemon-subject-refresh")
                register_worker("lemon-subject-refresh", t)
                t.start()
            if settings.db_provider == "self_hosted":
                from app.modules.database_center.sync_service import scheduler_worker

                db_sync_t = threading.Thread(
                    target=scheduler_worker,
                    args=(stop,),
                    daemon=True,
                    name="workos-db-center-scheduler",
                )
                register_worker("db-center-scheduler", db_sync_t)
                db_sync_t.start()

            def _prewarm_database():
                # The remote pooler is hundreds of milliseconds away and a new
                # TLS/auth handshake takes seconds. Open the common pool slots
                # in the background so the first page load finds warm sockets.
                from concurrent.futures import ThreadPoolExecutor
                from sqlalchemy import text as sql_text
                from app.core.capacity import raw_capacity

                count = max(1, min(6, settings.db_pool_size))

                def warm_business() -> None:
                    try:
                        with engine.connect() as conn:
                            conn.execute(sql_text("SELECT 1"))
                    except Exception:
                        pass

                with ThreadPoolExecutor(max_workers=count, thread_name_prefix="workos-db-warm") as pool:
                    list(pool.map(lambda _: warm_business(), range(count)))
                try:
                    raw_capacity(settings)
                except Exception:
                    pass

            threading.Thread(target=_prewarm_database, daemon=True, name="workos-db-prewarm").start()
        try:
            yield
        finally:
            stop.set()
            invoice_queue.wake.set()
            import_queue.signal.set()
            structured_queue.signal.set()

    local_docs = not cloud_run_runtime() and settings.app_host in ("127.0.0.1", "localhost", "::1")
    app = FastAPI(
        lifespan=queue_lifespan,
        title=settings.app_name,
        version=settings.app_version,
        docs_url=("/api/docs" if (settings.app_env != "production" or local_docs) else None),
        openapi_url=("/api/openapi.json" if (settings.app_env != "production" or local_docs) else None),
    )
    register_exception_handlers(app)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    if settings.request_performance_logging:
        app.add_middleware(RequestPerformanceMiddleware)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Correlate logs and errors with a server-issued identifier. Echoing a
        # client-supplied one lets a caller pin unrelated requests to the same
        # id, which makes an incident look like a single request.
        request.state.request_id = uuid4().hex
        try:
            response = await call_next(request)
        except Exception:
            # Starlette renders its last-resort 500 outside this middleware, so
            # an unhandled error would otherwise reach the client with none of
            # the headers below. Answer it here instead.
            logging.getLogger("uvicorn.error").exception(
                "Unhandled error on %s %s", request.method, request.url.path)
            response = JSONResponse(status_code=500, content={
                "code": "INTERNAL_ERROR", "message": "服务内部错误，请稍后重试或联系管理员",
                "detail": None, "request_id": request.state.request_id})
        response.headers.setdefault("X-Request-ID", request.state.request_id)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "geolocation=(), camera=(), microphone=()")
        # The SPA is same-origin only: external scripts and plugins are refused,
        # while the inline styles Ant Design injects and the blob: URLs used for
        # file previews and downloads stay allowed.
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'self'; form-action 'self'; frame-ancestors 'self'; "
            "script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; connect-src 'self'; frame-src 'self' blob:; object-src 'none'")
        # Behind the Cloud Run load balancer the request scheme is http, so the
        # edge's own forwarded proto is what decides whether HSTS applies.
        forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
        if forwarded_proto == "https" or (not forwarded_proto and request.url.scheme == "https"):
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    app.state.login_attempts = LoginAttemptLimiter()
    # Per-source throttle: bounds how fast one client can create new account
    # buckets, so the account limiter's fixed capacity cannot be exhausted.
    app.state.login_ip_attempts = LoginAttemptLimiter(limit=60, window=300, capacity=8192)
    architecture_monitor = ArchitectureMonitor()

    @app.get("/api/v1/system/architecture", tags=["system"])
    def architecture_status(_: CurrentUser = Depends(require_roles("owner")), db: Session = Depends(get_db)) -> JSONResponse:
        return JSONResponse(architecture_monitor.read(settings, db), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/v1/system/build", tags=["system"])
    def current_build(_: CurrentUser = Depends(get_current_user)) -> JSONResponse:
        return JSONResponse(build_metadata(), headers={"Cache-Control": "private, no-store"})

    @app.get("/api/v1/health", tags=["system"])
    def health(db: Session = Depends(get_db)) -> JSONResponse:
        db_ok = False
        revision = None
        meta = None
        try:
            revision, meta = health_snapshot(db)
            db_ok = True
        except SQLAlchemyError:
            db.rollback()
            db_ok = False
            revision = None
            meta = None
        return JSONResponse(status_code=200 if db_ok else 503, content={
            "status": "ok" if db_ok else "degraded",
            "app_name": settings.app_name,
            "app_env": settings.app_env,
            "app_version": meta["app_version"] if meta else settings.app_version,
            "schema_epoch": meta["schema_epoch"] if meta else "unknown",
            "db_ok": db_ok,
            "alembic_revision": revision,
            "storage_backend": settings.storage_backend,
            "base_currency": meta["base_currency"] if meta else settings.base_currency,
            "app_port": _reported_port(settings),
            "stage": 5,
        })

    @app.get("/api/v1/meta/roadmap", tags=["system"])
    def roadmap() -> dict[str, object]:
        return {
            "current_stage": 5,
            "stages": ROADMAP_STAGES,
            "layers": ["L1 系统基础", "L2 财务引擎", "L3 财务业务", "L4 咖啡业务", "L5 项目及外部", "L6 经营分析"],
        }

    @app.get("/api/v1/system/database-capacity", tags=["system"])
    def database_capacity(
        _: CurrentUser = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        return JSONResponse(content=capacity_report(settings, read_business_size(db)),
                            headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/system/capacity-trend", tags=["system"])
    def capacity_trend(
        _: CurrentUser = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> JSONResponse:
        from app.core.capacity_trend import trend_report
        return JSONResponse(content=trend_report(db, settings), headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/system/monitor", tags=["system"])
    def system_monitor(
        _: CurrentUser = Depends(require_roles("owner", "auditor", "finance_approver")),
        db: Session = Depends(get_db),
    ) -> dict[str, object]:
        repo_root = Path(__file__).resolve().parents[2]
        db_ok = False
        revision: str | None = None
        latency_ms = 0.0
        db_size = "unknown"
        db_size_bytes: int | None = None
        db_version: str | None = None
        conn_active = 0
        conn_idle = 0
        conn_total = 0
        import_batches_total = 0
        queue_counts = []
        import_batches_attention = 0
        pending_approvals = 0
        audit_logs_total = 0
        latest_audit_at: str | None = None
        t0 = time.perf_counter()
        try:
            # One round trip keeps the dashboard responsive over the remote
            # pooler; the previous implementation issued six sequential queries.
            snapshot = db.execute(text(
                "SELECT current_setting('server_version') AS db_version, "
                "pg_size_pretty(pg_database_size(current_database())) AS db_size, "
                "pg_database_size(current_database()) AS db_size_bytes, "
                "(SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()) AS conn_total, "
                "(SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'active') AS conn_active, "
                "(SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND state = 'idle') AS conn_idle, "
                "(SELECT json_agg(q) FROM (SELECT family,state,count(*) AS total "
                "FROM workos_import_jobs GROUP BY family,state) q) AS queue_counts, "
                "(SELECT count(*) FROM import_batches) AS import_batches_total, "
                "(SELECT count(*) FROM import_batches WHERE status NOT IN ('posted', 'dedup_archived')) AS import_batches_attention, "
                "(SELECT count(*) FROM approval_requests WHERE status = 'pending') AS pending_approvals, "
                "(SELECT count(*) FROM audit_logs) AS audit_logs_total, "
                "(SELECT max(created_at) FROM audit_logs) AS latest_audit_at, "
                "(SELECT version_num FROM alembic_version LIMIT 1) AS revision"
            )).mappings().one()
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)
            db_ok = True
            revision = snapshot["revision"]
            db_version = snapshot["db_version"]
            db_size = snapshot["db_size"] or "unknown"
            db_size_bytes = int(snapshot["db_size_bytes"]) if snapshot["db_size_bytes"] is not None else None
            conn_total = int(snapshot["conn_total"] or 0)
            conn_active = int(snapshot["conn_active"] or 0)
            conn_idle = int(snapshot["conn_idle"] or 0)
            queue_counts = snapshot.get("queue_counts") or []
            import_batches_total = int(snapshot["import_batches_total"] or 0)
            import_batches_attention = int(snapshot["import_batches_attention"] or 0)
            pending_approvals = int(snapshot["pending_approvals"] or 0)
            audit_logs_total = int(snapshot["audit_logs_total"] or 0)
            latest = snapshot["latest_audit_at"]
            latest_audit_at = latest.isoformat() if latest is not None else None
        except SQLAlchemyError:
            db.rollback()
            latency_ms = round((time.perf_counter() - t0) * 1000, 2)

        usage = shutil.disk_usage(repo_root)
        total_gb = round(usage.total / (1024**3), 2)
        free_gb = round(usage.free / (1024**3), 2)
        used_pct = round(((usage.total - usage.free) / usage.total) * 100, 1) if usage.total else 0.0

        return {
            "status": "ok" if db_ok else "degraded",
            "checked_at": datetime.now(timezone.utc).astimezone().isoformat(),
            "pid": os.getpid(),
            "app_port": _reported_port(settings),
            "runtime": runtime_details(settings),
            "uptime_seconds": int(max(0, time.time() - _STARTED_AT)),
            "alembic_revision": revision,
            "db": {
                "ok": db_ok,
                "latency_ms": latency_ms,
                "size": db_size,
                "version": db_version,
                "connections_active": conn_active,
                "connections_idle": conn_idle,
                "connections_total": conn_total,
            },
            "capacity": capacity_report(settings, db_size_bytes),
            "disk": {
                "drive": repo_root.drive or repo_root.anchor or str(repo_root),
                "free_gb": free_gb,
                "total_gb": total_gb,
                "used_pct": used_pct,
            },
            "operations": {
                "import_batches_total": import_batches_total,
                "import_batches_attention": import_batches_attention,
                "pending_approvals": pending_approvals,
                "audit_logs_total": audit_logs_total,
                "latest_audit_at": latest_audit_at,
            },
            "queues": queue_snapshot(queue_counts),
            "db_pool": pool_snapshot(db, settings),
            "latency": recent_latency(),
        }

    # Expose only provider read endpoints until the local workflow migrations are deployed.
    tax_read_router = APIRouter()
    allowed_tax_reads = {"/api/v1/tax-integration/cloud-finance/default-entity",
                         "/api/v1/tax-integration/cloud-finance/subject-mapping-preview",
                         "/api/v1/tax-integration/cloud-finance/periods",
                         "/api/v1/tax-integration/cloud-finance/trial-balance",
                         "/api/v1/tax-integration/cloud-finance/reports/{kind}",
                         "/api/v1/tax-integration/cloud-finance/voucher-detail",
                         "/api/v1/tax-integration/cloud-finance/invoice-preview",
                         "/api/v1/tax-integration/cloud-finance/invoice-sync-preview",
                         "/api/v1/tax-integration/cloud-finance/invoice-sync-history",
                         "/api/v1/tax-integration/cloud-finance/invoice-sync-latest-report",
                         "/api/v1/tax-integration/cloud-finance/bank-mappings",
                         "/api/v1/tax-integration/cloud-finance/bank-reconciliation",
                         "/api/v1/tax-integration/cloud-finance/voucher-push-preview",
                         "/api/v1/tax-integration/cloud-finance/parallel-test",
                         "/api/v1/tax-integration/historical-backfill/summary",
                         "/api/v1/tax-integration/historical-backfill/preview",
                         "/api/v1/tax-integration/cloud-invoice/status",
                         "/api/v1/tax-integration/cloud-invoice/dashboard-summary",
                         "/api/v1/tax-integration/cloud-invoice/company",
                         "/api/v1/tax-integration/cloud-invoice/customers",
                         "/api/v1/tax-integration/cloud-invoice/items",
                         "/api/v1/tax-integration/cloud-invoice/contracts",
                         "/api/v1/tax-integration/cloud-invoice/issue-result"}
    tax_read_router.routes.extend(route for route in tax_integration_source_router.routes
                                  if (route.path in allowed_tax_reads and route.methods == {"GET"})
                                  or (route.path in {"/api/v1/tax-integration/cloud-finance/invoice-confirm",
                                                      "/api/v1/tax-integration/cloud-finance/invoice-sync-confirm",
                                                      "/api/v1/tax-integration/cloud-finance/invoice-sync-recent",
                                                      "/api/v1/tax-integration/cloud-finance/invoice-sync-queue",
                                                      "/api/v1/tax-integration/cloud-finance/invoice-sync-drain/{job_id}",
                                                      "/api/v1/tax-integration/cloud-finance/bank-mappings",
                                                      "/api/v1/tax-integration/cloud-finance/subject-mapping",
                                                      "/api/v1/tax-integration/historical-backfill/apply",
                                                      "/api/v1/tax-integration/cloud-invoice/tax-items/resolve",
                                                      "/api/v1/tax-integration/cloud-invoice/items/sync",
                                                      "/api/v1/tax-integration/cloud-invoice/preview",
                                                      "/api/v1/tax-integration/cloud-invoice/save-draft",
                                                      "/api/v1/tax-integration/cloud-invoice/issue",
                                                      "/api/v1/tax-integration/cloud-invoice/contracts/{contract_id}/mark-invoiced"}
                                      and route.methods == {"POST"}))
    app.include_router(tax_read_router)

    from app.modules.evidence.import_queue import router as import_queue_router
    from app.modules.evidence.structured_queue import router as structured_queue_router

    for module_router in (
        foundation.router,
        evidence.router,
        import_queue_router,
        structured_queue_router,
        ledger.router,
        historical_router,
        historical_classification_router,
        historical_invoice_categories_router,
        historical_trial_router,
        historical_workflow_router,
        historical_operational_drafts_router,
        treasury.router,
        coffee.router,
        projects.router,
        analytics.router,
        accountant_pack.router,
        business_bridge_router,
        database_center_router,
        data_rebuild_router,
    ):
        app.include_router(module_router)

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        # Browsers request this automatically. Never build a personalized SPA page for it.
        return Response(status_code=204, headers={"Cache-Control": "public, max-age=86400"})

    class _ImmutableStaticFiles(StaticFiles):
        async def get_response(self, path: str, scope):
            response = await super().get_response(path, scope)
            if response.status_code == 200:
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            return response

    frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    assets_dir = frontend_dist / "assets"
    if assets_dir.exists():
        app.mount("/assets", _ImmutableStaticFiles(directory=str(assets_dir)), name="frontend-assets")

    index_html = frontend_dist / "index.html"
    if index_html.is_file():
        # The SPA shell is read on every navigation; re-read only when the build changed.
        index_cache: dict[str, object] = {"mtime_ns": None, "size": None, "html": ""}

        def read_index_html() -> str:
            st = index_html.stat()
            key = (st.st_mtime_ns, st.st_size)
            if (index_cache["mtime_ns"], index_cache["size"]) != key:
                index_cache["html"] = index_html.read_text(encoding="utf-8")
                index_cache["mtime_ns"], index_cache["size"] = key
            return index_cache["html"]  # type: ignore[return-value]

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa_fallback(full_path: str, request: Request, db: Session = Depends(get_db)) -> Response:
            # Unknown API requests must never look like a successful HTML response.
            if full_path == "api" or full_path.startswith("api/"):
                raise AppError("API_NOT_FOUND", "接口不存在", status_code=404)
            candidate = (frontend_dist / full_path).resolve()
            if candidate != index_html.resolve() and frontend_dist.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            if full_path.startswith("assets/"):
                raise AppError("ASSET_NOT_FOUND", "静态资源不存在", status_code=404)
            # Resolve HttpOnly cookies before the first render. Never cache a user's HTML.
            profile = "null"
            invalid_session = False
            if request.cookies.get(session_cookie_name(request)):
                try:
                    profile = get_session_profile(request, db).model_dump_json()
                except AppError as exc:
                    if exc.status_code != 401:
                        raise
                    invalid_session = True
                except SQLAlchemyError:
                    # A transient DB outage must not block the SPA shell itself.
                    profile = "null"

            html = read_index_html().replace(
                '<div id="root">',
                f'<div id="root" data-session="{escape(profile, quote=True)}" data-environment="{settings.app_env}">', 1
            )
            response = HTMLResponse(html, headers={"Cache-Control": "private, no-store", "Vary": "Cookie"})
            if invalid_session:
                response.delete_cookie(session_cookie_name(request), path="/")
            return response

    return app


app = create_app()
