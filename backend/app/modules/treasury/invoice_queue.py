"""Shared import queue."""
import json
import threading
import time
from sqlalchemy import text
from app.core.database import SessionLocal, engine
from app.core import import_jobs
from app.core.errors import AppError
from app.core.runtime import cloud_run_runtime
from app.modules.foundation.models import Entity, User
from app.modules.foundation.service import get_user_roles
from app.modules.foundation.deps import CurrentUser
from app.modules.evidence.router import get_storage
from . import invoice_import

wake = threading.Event()


def enqueue(files, uid, direction, entity):
    if not files or len(files) > 50:
        raise AppError("INVALID_FILE_COUNT", "单次请上传 1 至 50 份 XLSX 文件", status_code=422)
    ids = []
    with engine.begin() as conn:
        for f in files:
            data = f.file.read(invoice_import.MAX_BYTES+1)
            if not data or len(data)>invoice_import.MAX_BYTES or not (f.filename or "").lower().endswith(".xlsx"):
                raise AppError("INVALID_FILE","请选择非空、单份不超过30MB的 XLSX 文件",status_code=422)
            ids.append(import_jobs.enqueue(conn, "invoice", uid, direction, f.filename, data, entity=entity))
    import_jobs.dispatch("invoice", process, ids, wake)
    return ids


def enqueue_lemon_sync(params: dict, uid: int, entity_id: int, label: str) -> tuple[int, bool]:
    payload_json = json.dumps(params, ensure_ascii=False)
    payload_bytes = payload_json.encode("utf-8")
    with engine.begin() as conn:
        existing_id = conn.execute(text("""
            SELECT id FROM workos_import_jobs
            WHERE family='invoice' AND kind='lemon_sync' AND entity=:entity
              AND state IN ('queued','running')
            ORDER BY id DESC LIMIT 1
        """), dict(entity=entity_id)).scalar_one_or_none()
        if existing_id is not None:
            if not cloud_run_runtime():
                wake.set()
            return int(existing_id), True
        job_id = import_jobs.enqueue(
            conn,
            "invoice",
            uid,
            "lemon_sync",
            label,
            payload_bytes,
            settings=payload_json,
            entity=entity_id,
        )
    if not cloud_run_runtime():
        wake.set()
    return int(job_id), False


def drain_lemon_sync(job_id: int) -> bool:
    return import_jobs.run_one("invoice", process, job_id)


def recent(uid, direction, db=None):
    return import_jobs.recent("invoice", uid, direction, db=db)


def delete_job(uid, job_id, db=None):
    return import_jobs.clear("invoice", uid, job_id=job_id, db=db)


def clear(uid, direction, db=None):
    return import_jobs.clear("invoice", uid, direction, db=db)


def process(job):
    with SessionLocal() as db:
        u = db.get(User,job["uid"])
        roles = frozenset(get_user_roles(db,job["uid"]))
        if not u or not u.is_active or not roles.intersection({"owner","finance_clerk","finance_approver"}):
            raise AppError("DENIED","当前账号已无登记权限")
        actor = CurrentUser(id=u.id,username=u.username,display_name=u.display_name,email=u.email,roles=roles,ip_address=None)
        storage = get_storage()
        if (job.get("kind") or job.get("direction")) == "lemon_sync":
            from app.modules.tax_integration.router import CloudInvoiceRecentSyncRequest, run_recent_sync_from_payload

            raw_cfg = json.loads(job["settings"] or (job["data"].decode("utf-8") if job.get("data") else "{}"))
            req = CloudInvoiceRecentSyncRequest(**raw_cfg)
            ent = db.get(Entity, int(job["entity"] or req.entity_id))
            if not ent or not ent.is_active:
                raise AppError("ENTITY_INVALID", "经营主体不存在或已停用", status_code=422)
            last_report = [0.0]

            def _report(msg: str) -> None:
                now = time.monotonic()
                if now - last_report[0] < 1.0:
                    return
                last_report[0] = now
                if not db.new and not db.dirty and not db.deleted:
                    db.execute(
                        text("UPDATE workos_import_jobs SET detail=:d WHERE id=:id AND state='running'"),
                        dict(d=msg[:500], id=job["id"]),
                    )
                    db.commit()

            res = run_recent_sync_from_payload(
                db,
                storage,
                ent,
                actor,
                req,
                batch_paginated=False,
                progress_callback=_report,
            )
            if res["failed_periods"] > 0 and res["imported_count"] == 0 and res["periods_checked"] == res["failed_periods"]:
                first_err = next((d.get("error") for d in res.get("details", []) if d.get("error")), "柠檬云读取异常")
                raise AppError("LEMON_SYNC_FAILED", f"同步失败：{first_err}")
            extras: list[str] = []
            if res.get("late_entry_backfill_yms"):
                extras.append("跨期补扫 " + ",".join(res["late_entry_backfill_yms"]))
            if res.get("late_entry_truncated"):
                extras.append("近30天跨期补扫超页截断，请按范围或全量补查")
            if res.get("uncredited_input_count"):
                extras.append(f"云端暂不入账 {res['uncredited_input_count']} 张")
            if res.get("latest_cloud_issue_date"):
                extras.append(f"云财务最新开票 {res['latest_cloud_issue_date']}")
            if res.get("latest_cloud_entry_date"):
                extras.append(f"最新录入 {res['latest_cloud_entry_date']}")
            if res["failed_periods"]:
                extras.append(f"异常 {res['failed_periods']} 期")
            extra_text = ("；" + "，".join(extras)) if extras else ""
            return (
                f"完成（共查 {res['periods_checked']} 期，最新期间 {res.get('latest_cloud_period_ym') or '—'}）："
                f"新增 {res['imported_count']} 张，重复跳过 {res['duplicate_count']} 张，"
                f"待核对 {res['mismatch_count'] + res['review_count']} 张{extra_text}"
            )
        if storage.backend_name!="r2":
            raise AppError("STORAGE","未连接 R2")
        p = invoice_import.preview_upload(db,storage,job["data"],job["name"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",job["entity"],job["direction"],actor)
        if p["errors"]:
            raise AppError("INVALID","；".join(p["errors"][:3]))
        if p["status"] in ("posted","dedup_archived"):
            return "已登记或重复，跳过"
        result = invoice_import.confirm(db,storage,p["batch_id"],actor)
        return f"登记 {result['created']} 张，重复 {result['duplicates']} 张"


def worker(stop):
    import_jobs.worker(stop, wake, "invoice", process)
