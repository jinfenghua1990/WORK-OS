"""Independent CX23 monitoring worker. No app startup/background thread required."""
from __future__ import annotations

from app.ops.file_lock import exclusive_file_lock

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from sqlalchemy import create_engine, text

from app.core.capacity import capacity_status
from app.core.capacity_trend import record_capacity, target_key, forecast
from app.core.deployment_targets import checked_url, same_database, supabase_project

DEFAULT_HEALTH = "https://work-os.alsvidbike.com/api/v1/health"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def https_url(value):
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise ValueError("Only explicitly configured HTTPS targets are accepted")
    return value


def read_health(url):
    https_url(url)
    req = Request(url, headers={"Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(req, timeout=12) as response:
            data = json.loads(response.read(64 * 1024))
            return response.status == 200 and data.get("status") == "ok" and data.get("db_ok") is True
    except Exception:
        return False


def post_webhook(url, message):
    """Generic JSON text webhook; URL and response bodies never logged."""
    https_url(url)
    req = Request(url, data=json.dumps({"text": message}, ensure_ascii=False).encode(),
                  headers={"Content-Type": "application/json"}, method="POST")
    with build_opener(NoRedirect()).open(req, timeout=12) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError("Webhook delivery failed")


def latest_backup(root, now, max_age_minutes=60):
    if not root.is_dir():
        return "backup_directory_unavailable"
    manifests = sorted(root.glob("workos-*/manifest.json"), reverse=True)
    for path in manifests[:1]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            started = datetime.fromisoformat(data["started_at"])
            completed = datetime.fromisoformat(data["completed_at"])
            if data.get("schema") != 1 or len(data.get("databases", [])) != 2 or not started <= completed <= now:
                return "backup_manifest_invalid"
            if {e["file"] for e in data["databases"]} != {"business.dump", "raw.dump"}:
                return "backup_manifest_invalid"
            for entry in data["databases"]:
                file = path.parent / entry["file"]
                if not file.is_file() or file.stat().st_size != entry["size"] or entry["size"] <= 0:
                    return "backup_file_missing_or_incomplete"
            if not (path.parent / "objects").is_dir():
                return "backup_file_missing_or_incomplete"
            if now - started > timedelta(minutes=max_age_minutes):
                return "backup_overdue"
            return None
        except (OSError, ValueError, KeyError, TypeError):
            return "backup_manifest_invalid"
    return "backup_missing"


def measure(url):
    engine = create_engine(url.set(drivername="postgresql+psycopg"), hide_parameters=True, connect_args={"connect_timeout": 5, "options": "-c statement_timeout=15000"})
    try:
        with engine.connect() as conn:
            return int(conn.execute(text("SELECT pg_database_size(current_database())")).scalar_one())
    finally:
        engine.dispose()


def collect(env, now):
    """Only validated, explicitly configured DBs. Errors produce alerts, not zero size."""
    if env.get("APP_ENV") != "production" or env.get("OPS_MONITOR_ENABLED") != "true":
        raise ValueError("Monitoring is disabled")
    issues = {}
    samples = {}
    urls = [("business", env.get("DATABASE_URL"), env.get("OPS_MONITOR_DB01_URL"), int(env.get("DB_CAPACITY_MB", "500"))),
            ("raw", env.get("RAW_DATABASE_URL"), env.get("OPS_MONITOR_DB02_URL"), int(env.get("RAW_DB_CAPACITY_MB", "500")))]
    business_monitor = None
    business_app = None
    for name, app_url, monitor_url, budget in urls:
        if name == "raw" and env.get("RAW_DB_ENABLED") != "true":
            # A disabled raw database is retired, not broken. Measuring it would
            # raise a permanent false alarm from a store that is no longer used.
            continue
        if not 1 <= budget <= 1_000_000:
            raise ValueError("Invalid capacity budget")
        try:
            a, m = checked_url(app_url), checked_url(monitor_url)
            if m.query.get("sslmode") not in ("require", "verify-ca", "verify-full") or not same_database(a, m):
                raise ValueError("Monitoring target differs from application DB")
            if name == "business":
                business_monitor = m
                business_app = a
            elif business_app is not None and (same_database(a, business_app) or
                    supabase_project(a) and supabase_project(a) == supabase_project(business_app)):
                raise ValueError("Monitoring databases are not independent")
            size = measure(m)
            key = target_key(app_url)
            samples[name] = (key, size, budget)
            report = capacity_status(size, budget)
            if report["level"] in ("notice", "warning", "critical"):
                issues[f"{name}_capacity"] = f"{name} 容量 {report['used_pct']}%（{report['level']}）"
        except Exception:
            issues[f"{name}_database"] = f"{name} 数据库不可用或监控配置不正确"
    if business_monitor is not None:
        try:
            eng = create_engine(business_monitor.set(drivername="postgresql+psycopg"), hide_parameters=True, connect_args={"connect_timeout": 5, "options": "-c statement_timeout=15000"})
            try:
                with eng.begin() as conn:
                    for name, (key, size, budget) in samples.items():
                        record_capacity(conn, key, size, now)
                        rows = conn.execute(text("""
                            SELECT observed_at, used_bytes FROM ops_capacity_samples
                            WHERE target_key = :key AND observed_at >= :cutoff
                        """), {"key": key, "cutoff": now - timedelta(days=30)}).all()
                        trend = forecast(rows, budget, now)
                        if trend["status"] == "estimated" and trend["days_to_budget"] <= 14:
                            issues[f"{name}_forecast"] = f"{name} 数据库预计 {trend['days_to_budget']} 天达到容量预算（估算）"
            finally:
                eng.dispose()
        except Exception:
            issues["capacity_history"] = "容量历史记录写入或读取失败"
    for i, url in enumerate(env.get("OPS_HEALTH_URLS", DEFAULT_HEALTH).split(",")):
        try:
            url = https_url(url.strip())
            healthy = read_health(url)
        except ValueError:
            healthy = False
        if not healthy:
            issues[f"health_{i}"] = f"运行入口 {i+1} 健康检查失败"
    if env.get("OPS_BACKUP_DIRECTORY"):
        root = Path(env["OPS_BACKUP_DIRECTORY"])
        state = latest_backup(root, now)
        if state:
            issues["backup_primary"] = f"主备份异常：{state}"
        if root.is_dir():
            import shutil
            disk = shutil.disk_usage(root)
            if disk.free < max(1_000_000_000, disk.total // 10):
                issues["backup_disk"] = "备份磁盘剩余空间不足"
    if env.get("OPS_MIRROR_DIRECTORY"):
        state = latest_backup(Path(env["OPS_MIRROR_DIRECTORY"]), now)
        if state:
            issues["backup_mirror"] = f"第二备份异常：{state}"
    return issues


def notification_plan(previous, issues, now, repeat_hours=6):
    old = previous.get("issues", {})
    expired = now - timedelta(hours=repeat_hours)
    messages = []
    for key, value in issues.items():
        prior = old.get(key)
        try:
            repeat = not prior or datetime.fromisoformat(prior["sent_at"]) <= expired
        except (KeyError, ValueError, TypeError):
            repeat = True
        ranks = {"notice": 1, "warning": 2, "critical": 3}
        def rank(value):
            return next((v for k, v in ranks.items() if f"（{k}）" in value), 0)
        if repeat or rank(value) > rank(prior.get("message", "")):
            messages.append(f"异常：{value}")
    for key, prior in old.items():
        if key not in issues:
            messages.append(f"恢复：{prior['message']}")
    return messages


def save_state(path, previous, issues, now, messages):
    old = previous.get("issues", {})
    next_state = {"issues": {key: {"message": value, "sent_at": now.isoformat()
                     if f"异常：{value}" in messages else old[key]["sent_at"]}
                     for key, value in issues.items()}}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ops-state-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(next_state, handle, ensure_ascii=False)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def run(state_file, env=os.environ):
    # CX23 systemd runs a single service instance. File lock prevents manual overlap.
    state_file.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_lock(state_file.with_suffix(".lock")):
        now = datetime.now(timezone.utc)
        issues = collect(env, now)
        try:
            previous = json.loads(state_file.read_text(encoding="utf-8")) if state_file.exists() else {}
        except (OSError, ValueError):
            previous = {}
        messages = notification_plan(previous, issues, now)
        if messages:
            hook = env.get("OPS_WEBHOOK_URL")
            if hook:
                post_webhook(hook, "WORK-OS 监控\n" + "\n".join(messages))
                save_state(state_file, previous, issues, now, messages)
            else:
                # No receiver is configured: emit local journal status, do not mark delivered.
                print("Monitoring anomalies detected; webhook not configured:", len(messages))
        elif state_file.exists():
            save_state(state_file, previous, issues, now, messages)
        print("Monitoring check complete; active issues:", len(issues))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-file", required=True, type=Path)
    args = parser.parse_args()
    try:
        run(args.state_file)
    except Exception as exc:
        raise SystemExit(f"Monitoring failed ({type(exc).__name__}); no notification delivery recorded.") from None
