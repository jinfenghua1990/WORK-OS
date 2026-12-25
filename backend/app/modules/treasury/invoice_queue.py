"""Shared import queue."""
import threading
from app.core.database import SessionLocal, engine
from app.core import import_jobs
from app.core.errors import AppError
from app.modules.foundation.models import User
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
