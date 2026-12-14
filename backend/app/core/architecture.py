"""Owner-only probes. Never return DSNs, credentials or provider errors."""
import os
from pathlib import Path
from datetime import datetime, timezone
from time import perf_counter

from sqlalchemy.engine import make_url
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

PROJECTS = {"business": "moltgkfigzzpnpcbhmxt", "originals": "zkklsljbsnxxdjaydbxt"}


def matches(dsn, project):
    if not dsn:
        return False
    url = make_url(dsn)
    host = (url.host or "").lower()
    return (host == f"db.{project}.supabase.co" or
            (host.endswith(".pooler.supabase.com") and url.username == f"postgres.{project}"))


def database(dsn):
    engine = create_engine(make_url(dsn).set(drivername="postgresql+psycopg"),
                           poolclass=NullPool, connect_args={"connect_timeout": 4})
    with engine.connect() as conn:
        conn.execute(text("SET LOCAL statement_timeout = '3s'"))
        version, size = conn.execute(text(
            "SELECT current_setting('server_version'), pg_database_size(current_database())"
        )).one()
        return {"version": version, "bytes": size}


def bucket(settings):
    import boto3
    from botocore.config import Config
    client = boto3.client("s3", endpoint_url=settings.r2_endpoint_url,
                          aws_access_key_id=settings.r2_access_key_id,
                          aws_secret_access_key=settings.r2_secret_access_key,
                          region_name=settings.r2_region,
                          config=Config(connect_timeout=3, read_timeout=4, retries={"max_attempts": 0}))
    client.head_bucket(Bucket=settings.r2_bucket)
    try:
        page = client.list_objects_v2(Bucket=settings.r2_bucket, MaxKeys=1000)
        if not page["IsTruncated"]:
            return {"bytes": sum(o["Size"] for o in page.get("Contents", []))}
    except Exception:
        pass  # No listing permission: bucket is reachable, size is unknown.
    return {}


def probe(name, check):
    if not check:
        return {"status": "未配置"}
    start = perf_counter()
    try:
        result = check()
        result["status"] = "正常"
        limit = os.getenv(name.upper() + "_LIMIT_BYTES", "")
        if limit.isdecimal() and int(limit) and "bytes" in result:
            ratio = result["bytes"] / int(limit)
            result["percent"] = round(ratio * 100, 2)
            if ratio >= .7:
                result["status"] = "紧急扩容" if ratio >= .9 else "规划扩容" if ratio >= .8 else "容量提醒"
    except Exception:
        result = {"status": "检测失败"}
    return dict(result, ms=round((perf_counter() - start) * 1000),
                checked=datetime.now(timezone.utc).isoformat())


def limits():
    try:
        quota, period = Path("/sys/fs/cgroup/cpu.max").read_text().split()
        memory = int(Path("/sys/fs/cgroup/memory.max").read_text())
        return f"{int(quota)/int(period):g} vCPU · {memory // 1048576} MiB"
    except (OSError, ValueError, ZeroDivisionError):
        return None


def snapshot(settings):
    dsn = settings.database_url
    host = (make_url(dsn).host or "").lower()
    active = matches(dsn, PROJECTS["business"])
    run = bool(os.getenv("K_SERVICE"))
    result = {
        "environment": settings.app_env,
        "limits": limits() if run else None,
        "service": os.getenv("K_SERVICE"),
        "region": os.getenv("DEPLOY_REGION") if run else None,
        "revision": os.getenv("K_REVISION"),
        "primary": "Supabase Business" if active else "Neon" if host.endswith(".neon.tech") else "其他 PostgreSQL",
    }
    for key, project in PROJECTS.items():
        source = dsn if key == "business" and active else os.getenv(key.upper() + "_DATABASE_URL")
        if source and not matches(source, project):
            result[key] = {"status": "项目不匹配"}
        else:
            result[key] = probe(key, (lambda: database(source)) if source else None)
            if source:
                result[key]["address"] = ("db.***.supabase.co" if make_url(source).host.startswith("db.")
                                          else "***.pooler.supabase.com")
    result["r2"] = probe("r2", (lambda: bucket(settings)) if settings.storage_backend == "r2" else None)
    result["r2"]["region"] = settings.r2_region if settings.storage_backend == "r2" else None
    return result
