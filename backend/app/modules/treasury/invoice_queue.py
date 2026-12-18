"""Persistent spool for the single-process local 8086 server."""
import sqlite3
import threading
import logging
from contextlib import contextmanager
from pathlib import Path
from hashlib import sha256
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.errors import AppError
from app.modules.foundation.models import User
from app.modules.foundation.service import get_user_roles
from app.modules.foundation.deps import CurrentUser
from app.modules.evidence.router import get_storage
from . import invoice_import

wake = threading.Event()

@contextmanager
def queue():
    cfg = get_settings()
    scope = sha256(str(cfg.database_url).encode()).hexdigest()[:16]
    folder = Path.home()/".workos"/"invoice-queue"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(folder/(scope+".sqlite"), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("""CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, uid INTEGER,
                direction TEXT, entity INTEGER, name TEXT, data BLOB, state TEXT, detail TEXT)""")
            yield conn
    finally:
        conn.close()

def enqueue(files, uid, direction, entity):
    if not files or len(files) > 50:
        raise AppError("INVALID_FILE_COUNT", "单次请上传 1 至 50 份 XLSX 文件", status_code=422)
    ids = []
    with queue() as conn:
        for f in files:
            data = f.file.read(invoice_import.MAX_BYTES+1)
            if not data or len(data)>invoice_import.MAX_BYTES or not (f.filename or "").lower().endswith(".xlsx"):
                raise AppError("INVALID_FILE","请选择非空、单份不超过30MB的 XLSX 文件",status_code=422)
            ids.append(conn.execute("INSERT INTO jobs(uid,direction,entity,name,data,state,detail) VALUES(?,?,?,?,?,'queued','')",
                (uid,direction,entity,f.filename,data)).lastrowid)
    wake.set()
    return ids

def recent(uid,direction):
    with queue() as conn:
        return [dict(r) for r in conn.execute("SELECT id,name,state,detail FROM jobs WHERE uid=? AND direction=? ORDER BY id DESC LIMIT 100",(uid,direction))]


def delete_job(uid, job_id):
    """清理单条已完成/异常任务（处理中的不允许删）。"""
    with queue() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE id=? AND uid=? AND state IN ('done','error')", (job_id, uid))
        if cur.rowcount == 0:
            raise AppError("JOB_NOT_FOUND", "任务不存在、无权清理或仍在处理中", status_code=404)
    return {"deleted": 1}


def clear(uid, direction):
    """清理某方向已完成/异常任务（保留排队中和处理中的）。"""
    with queue() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE uid=? AND direction=? AND state IN ('done','error')", (uid, direction))
    return {"deleted": cur.rowcount}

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

def run_one():
    with queue() as conn:
        job = conn.execute(
            "UPDATE jobs SET state='running' WHERE id = (SELECT id FROM jobs WHERE state='queued' ORDER BY id LIMIT 1) AND state='queued' RETURNING *"
        ).fetchone()
        if not job:
            return False
    try:
        detail = process(job)
        state = "done"
    except AppError as exc:
        state,detail = "error",exc.message
    except Exception as exc:
        state,detail = "error",f"处理未完成（{type(exc).__name__}），请核对批次后重传"
    with queue() as conn:
        conn.execute("UPDATE jobs SET state=?,detail=?,data=NULL WHERE id=?",(state,detail,job["id"]))
    return True

def worker(stop):
    import os
    folder = Path.home()/".workos"/"invoice-queue"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/"worker.lock").open("a+b") as lock:
        while not stop.is_set():
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                stop.wait(3)
                continue
            return drain(stop)

def drain(stop):
    try:
        with queue() as conn:
            conn.execute("UPDATE jobs SET state='queued' WHERE state='running'")
    except Exception:
        logging.exception("Invoice queue startup recovery failed")
    while not stop.is_set():
        try:
            while not stop.is_set() and run_one():
                pass
        except Exception:
            logging.exception("Invoice queue unavailable")
        wake.wait(10)
        wake.clear()
