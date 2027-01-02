"""Read-only system architecture probes. No data migration or credential disclosure."""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic, perf_counter

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.deployment_targets import WORKOS_NEON_HOST, WORKOS_SUPABASE_SINGLE_REF, supabase_project
from app.modules.evidence.raw_db import get_raw_engine

BUSINESS_REF = "moltgkfigzzpnpcbhmxt"
ORIGINALS_REF = "zkklsljbsnxxdjaydbxt"
BUSINESS_NAME = "WORK-OS-Production-Business"
ORIGINALS_NAME = "WORK-OS-Production-Originals"
CACHE_SECONDS = 60


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_metadata() -> dict:
    path = Path(__file__).resolve().parents[3] / "frontend" / "dist" / "workos-build.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        version = payload.get("version")
        built_at = payload.get("built_at")
        if isinstance(version, str) and re.fullmatch(r"\d{4}\.\d{2}\.\d{2}\.\d{6}", version) and isinstance(built_at, str):
            return {"version": version, "built_at": built_at}
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {"version": None, "built_at": None}


def quota(name: str) -> int | None:
    # Explicit, verified deployment configuration only. No assumed free-plan limits.
    try:
        value = int(os.environ.get(name, ""))
        return value if value > 0 else None
    except ValueError:
        return None


def row(key: str, status: str, **fields) -> dict:
    return {"key": key, "status": status, "checked_at": now_iso(), "name": None,
            "region": None, "version": None, "used_bytes": None, "quota_bytes": None,
            "latency_ms": None, "details": {}, **fields}


def matches_project(url, ref: str) -> bool:
    # Pooler usernames use <application role>.<ref>.
    # Reject routing overrides rather than inferring a target from a misleading URL.
    if {"host", "hostaddr", "service", "dbname", "user"}.intersection(url.query):
        return False
    return supabase_project(url) == ref


def probe_business(db: Session, settings: Settings | None = None) -> dict:
    start = perf_counter()
    result = row("business", "unverified", details={"目标项目": BUSINESS_NAME})
    try:
        bind = db.get_bind()
        url = make_url(bind.engine.url if hasattr(bind, "engine") else bind.url)
        host = (url.host or "").lower().rstrip(".")
        neon = bool(settings and getattr(settings, "db_provider", None) == "neon" and host in (
            WORKOS_NEON_HOST, WORKOS_NEON_HOST.replace("biic3rj8.", "biic3rj8-pooler.")))
        single_supabase = bool(settings and settings.db_provider == "supabase" and not settings.raw_db_enabled
                               and matches_project(url, WORKOS_SUPABASE_SINGLE_REF))
        self_hosted_q4 = bool(settings and getattr(settings, "db_provider", None) == "self_hosted"
                              and not settings.raw_db_enabled)
        tailnet_target = (os.environ.get("TAILSCALE_DB_TARGET_HOST") or "").strip() if self_hosted_q4 else ""
        matched = neon or single_supabase or self_hosted_q4 or matches_project(url, BUSINESS_REF)
        if self_hosted_q4:
            provider = "ZSpace Q4 PostgreSQL（Tailscale 尾网）" if tailnet_target else "ZSpace Q4 PostgreSQL"
        elif neon:
            provider = "Neon PostgreSQL"
        elif single_supabase:
            provider = "Supabase WORK-OS-Production"
        elif matched:
            provider = "Supabase Business"
        elif host.endswith(".neon.tech"):
            provider = "Neon（历史数据库）"
        elif host.endswith(".supabase.co") or host.endswith(".pooler.supabase.com"):
            provider = "Supabase（非目标项目或身份未确认）"
        elif host in {"localhost", "127.0.0.1", "::1"}:
            provider = "本地 PostgreSQL"
        else:
            provider = "其他 PostgreSQL（供应商未确认）"
        # Use the application's existing session/engine, not a management API connection.
        with db.begin_nested():
            db.execute(text("SET LOCAL statement_timeout = '3000ms'"))
            version, size = db.execute(text(
                "SELECT current_setting('server_version'), pg_database_size(current_database())"
            )).one()
        target_name = (
            "WORK-OS Q4 主库" if self_hosted_q4
            else "WORK-OS-Production" if single_supabase
            else "WORK-OS Neon 单库" if neon
            else BUSINESS_NAME
        )
        target_region = (
            "ZSpace Q4（Tailscale 尾网）" if tailnet_target
            else "ZSpace Q4 本地" if self_hosted_q4
            else "新加坡 ap-southeast-1" if neon
            else "东京 ap-northeast-1"
        )
        region_code = (
            "zspace-q4-tailnet" if tailnet_target
            else "zspace-q4" if self_hosted_q4
            else "ap-southeast-1" if neon
            else "ap-northeast-1" if matched
            else None
        )
        result.update(status="ok" if matched else "mismatch",
                      name=provider if (neon or single_supabase or self_hosted_q4) else BUSINESS_NAME if matched else provider,
                      region=region_code,
                      version=f"PostgreSQL {version}", used_bytes=int(size),
                      quota_bytes=quota("BUSINESS_DB_QUOTA_BYTES") if matched else None,
                      details={"当前连接": provider, "目标项目": target_name, "目标区域": target_region,
                               "连接校验": "目标匹配" if matched else "当前连接未匹配冻结的 Business 项目",
                               "目标项目 ref": WORKOS_SUPABASE_SINGLE_REF if single_supabase else None if (neon or self_hosted_q4) else BUSINESS_REF,
                               "连接说明": "应用数据库 SQL 只读检测成功"})
    except Exception:
        # Never return exception text: driver errors can contain connection credentials.
        result.update(status="error", details={"目标项目": BUSINESS_NAME, "连接说明": "数据库只读检测失败"})
    result["latency_ms"] = round((perf_counter() - start) * 1000, 1)
    result["checked_at"] = now_iso()
    return result


def probe_originals(settings: Settings) -> dict:
    if (getattr(settings, "db_provider", None) in ("neon", "self_hosted") or
            (getattr(settings, "db_provider", None) == "supabase" and
             supabase_project(make_url(settings.database_url)) == WORKOS_SUPABASE_SINGLE_REF)) and not settings.raw_db_enabled:
        return row("originals", "ok", name="业务库内原始解析行", details={"连接说明": "原始解析行与业务数据存于同一数据库"})
    details = {"目标项目": ORIGINALS_NAME, "目标项目 ref": ORIGINALS_REF, "目标区域": "东京 ap-northeast-1"}
    if not settings.raw_db_enabled:
        return row("originals", "unconfigured", details={**details, "连接说明": "独立原始库未启用"})
    start = perf_counter()
    result = row("originals", "error", details=details)
    try:
        engine = get_raw_engine(settings)
        if not matches_project(engine.url, ORIGINALS_REF):
            result["status"] = "mismatch"
            details["连接说明"] = "原始库连接未匹配目标项目"
        else:
            with engine.connect() as conn:
                conn.execute(text("SET LOCAL statement_timeout = '3000ms'"))
                version, size = conn.execute(text(
                    "SELECT current_setting('server_version'), pg_database_size(current_database())"
                )).one()
                conn.execute(text("SELECT sha256 FROM workos_evidence.workos_raw_payload_chunks LIMIT 0"))
            result.update(status="ok", name=ORIGINALS_NAME, region="ap-northeast-1",
                          version=f"PostgreSQL {version}", used_bytes=int(size),
                          quota_bytes=quota("ORIGINALS_DB_QUOTA_BYTES"))
            details["连接说明"] = "独立原始库连接及原始数据表只读检测成功"
    except Exception:
        details["连接说明"] = "原始库连接配置或数据表只读检测失败"
    result.update(latency_ms=round((perf_counter() - start) * 1000, 1), checked_at=now_iso())
    return result


def probe_r2(settings: Settings) -> dict:
    if settings.storage_backend != "r2":
        return row("r2", "unconfigured", details={"连接说明": "当前应用未启用 R2，不能将本地文件系统视为云对象库"})
    result = row("r2", "unverified", name=settings.r2_bucket,
                 version="S3-compatible API", quota_bytes=quota("R2_QUOTA_BYTES"))
    start = perf_counter()
    client = None
    try:
        client = boto3.client("s3", endpoint_url=settings.r2_endpoint_url,
                              aws_access_key_id=settings.r2_access_key_id,
                              aws_secret_access_key=settings.r2_secret_access_key,
                              region_name=settings.r2_region,
                              config=Config(connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 1}))
        client.list_objects_v2(Bucket=settings.r2_bucket, MaxKeys=1)
        result.update(status="ok", details={"连接说明": "当前应用凭据只读列举成功；容量未接入权威统计"})
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        result.update(status="error", details={"连接说明": "无列举权限" if code in {"403", "AccessDenied", "Forbidden"} else "R2 只读检测失败"})
    except Exception:
        result.update(status="error", details={"连接说明": "R2 连接失败或超时"})
    finally:
        if client is not None:
            client.close()
    result["latency_ms"] = round((perf_counter() - start) * 1000, 1)
    result["checked_at"] = now_iso()
    return result


class ArchitectureMonitor:
    def __init__(self) -> None:
        self._lock = Lock()
        self._cached: dict | None = None
        self._expires = 0.0

    def read(self, settings: Settings, db: Session) -> dict:
        # Per-process bounded refresh; manual refresh does not bypass the cache.
        with self._lock:
            if self._cached is not None and monotonic() < self._expires:
                return self._cached
            build = build_metadata()
            cloud_run = bool(os.environ.get("K_SERVICE") and os.environ.get("K_REVISION"))
            q4_runtime = bool(
                not cloud_run
                and (
                    (os.environ.get("DEPLOY_RUNTIME") or "").strip().lower() == "zspace-q4"
                    or (getattr(settings, "db_provider", None) == "self_hosted" and not settings.raw_db_enabled)
                )
            )
            public_edge = (os.environ.get("PUBLIC_EDGE_MODE") or "").strip().lower()
            via_cf_tunnel = public_edge == "cloudflare-tunnel" or (
                q4_runtime and bool(getattr(settings, "trust_forwarded_for", False))
            )
            release = os.environ.get("APP_RELEASE_SHA", "")
            sha = release[:12] if re.fullmatch(r"[0-9a-fA-F]{7,64}", release) else None
            if cloud_run:
                run = row("run", "ok",
                          name=os.environ.get("K_SERVICE"),
                          region=os.environ.get("DEPLOY_REGION"),
                          version=build["version"] or sha,
                          details={"运行说明": "当前请求由 Cloud Run revision 响应",
                                   "Revision": os.environ.get("K_REVISION"),
                                   "提交": sha, "CPU / 内存": None})
            elif q4_runtime:
                run = row("run", "ok",
                          name=settings.app_name or "workos-q4-app",
                          region="zspace-q4",
                          version=build["version"] or sha,
                          details={
                              "运行说明": (
                                  "当前请求由 ZSpace Q4 应用服务响应（Cloudflare Tunnel 公网直连）"
                                  if via_cf_tunnel
                                  else "当前请求由 ZSpace Q4 应用服务响应"
                              ),
                              "公网入口": "Cloudflare Tunnel (work-os.alsvidbike.com)" if via_cf_tunnel else "内网 / Tailscale",
                              "提交": sha,
                          })
            else:
                run = row("run", "unconfigured",
                          name=None,
                          region=None,
                          version=build["version"] or sha,
                          details={"运行说明": "当前进程不在已识别的 Cloud Run 环境",
                                   "Revision": None,
                                   "提交": sha, "CPU / 内存": None})
            business = probe_business(db, settings)
            if q4_runtime:
                from app.modules.database_center.sync_service import architecture_backup_summary

                backup = architecture_backup_summary()
                if backup:
                    business["backup_target"] = backup
            originals = probe_originals(settings)
            r2 = probe_r2(settings)
            rows = [run, business, originals, r2]
            self._cached = {"environment": settings.app_env, "build": build,
                            "backend_version": sha or None, "published_at": None,
                            "checked_at": now_iso(), "healthy": all(item["status"] == "ok" for item in rows),
                            "services": rows, "cache_seconds": CACHE_SECONDS}
            self._expires = monotonic() + CACHE_SECONDS
            return self._cached
