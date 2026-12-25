"""Durable local queue for bank statement and sales ledger imports."""
from __future__ import annotations

import asyncio
import io
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, UploadFile

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.errors import AppError
from app.core.runtime import local_queue_runtime
from app.modules.evidence.router import get_storage, upload_evidence_file
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.models import User
from app.modules.foundation.service import get_user_roles

ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")
FINANCE_ROLES = ("owner", "finance_approver", "finance_clerk")
MAX_FILES = 50
# A single submission is bounded so one request cannot pin gigabytes of payload
# in the worker database or in this process' memory.
MAX_TOTAL_BYTES = 256 * 1024 * 1024
signal = threading.Event()
router = APIRouter(prefix="/api/v1/import-queue", tags=["import-queue"])


def require_local_queue() -> None:
    """Reject queue traffic where no worker can drain it (Cloud Run, tests)."""
    if not local_queue_runtime():
        raise AppError(
            "QUEUE_UNAVAILABLE",
            "导入队列仅在本机运行环境中可用；云端请使用原件中心的同步上传接口",
            status_code=503,
        )


@contextmanager
def queue():
    folder = Path.home() / ".workos" / "import-queue"
    folder.mkdir(parents=True, exist_ok=True)
    scope = sha256(str(get_settings().database_url).encode()).hexdigest()[:16]
    conn = sqlite3.connect(folder / (scope + ".sqlite"), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, kind TEXT NOT NULL,
                name TEXT NOT NULL, data BLOB, state TEXT NOT NULL, detail TEXT NOT NULL)""")
            yield conn
    finally:
        conn.close()


async def handle(job):
    with SessionLocal() as db:
        user = db.get(User, job["uid"])
        roles = frozenset(get_user_roles(db, job["uid"]))
        if not user or not user.is_active or not roles.intersection(ROLES):
            raise AppError("FORBIDDEN", "账户已无导入权限", status_code=403)
        actor = CurrentUser(id=user.id, username=user.username, display_name=user.display_name,
                            email=user.email, roles=roles, ip_address=None)
        storage = get_storage()
        file = UploadFile(file=io.BytesIO(job["data"]), filename=job["name"])
        result = await upload_evidence_file(file=file, file_category="auto:" + job["kind"],
            entity_id=None, auto_process=False, require_r2=True, actor=actor, db=db,
            storage=storage, period_code=None)
        if result.archive_parse_error:
            raise AppError("IMPORT_PROCESS", "原件已归档，" + result.archive_parse_error)
        batch = result.auto_processed_batch
        if not batch or batch.batch_type != job["kind"]:
            raise AppError("IMPORT_PROCESS", "原件已归档，未生成业务批次，请核对原件中心")
        if batch.status not in ("posted", "dedup_archived"):
            raise AppError("IMPORT_PROCESS", f"原件已归档，批次 #{batch.id} 需要核对，状态 {batch.status}")
        return "原件已归档，已入库" if batch.status == "posted" else "原件已归档，重复数据已跳过"


def work(stop):
    folder = Path.home() / ".workos" / "import-queue"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "worker.lock").open("a+b") as lock:
        while not stop.is_set():
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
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
        logging.exception("Import queue startup recovery failed")
    while not stop.is_set():
        try:
            with queue() as conn:
                job = conn.execute(
                    "UPDATE jobs SET state='running' WHERE id = (SELECT id FROM jobs WHERE state='queued' ORDER BY id LIMIT 1) AND state='queued' RETURNING *"
                ).fetchone()
            if not job:
                signal.wait(5)
                signal.clear()
                continue
            try:
                detail = asyncio.run(handle(job))
                state = "done"
            except AppError as exc:
                state, detail = "error", exc.message
            except Exception:
                logging.exception("Background import failed")
                state, detail = "error", "处理未完成，请核对原始凭证中心后重试"
            with queue() as conn:
                conn.execute("UPDATE jobs SET state=?,detail=?,data=NULL WHERE id=?",
                             (state, detail, job["id"]))
        except Exception:
            logging.exception("Import queue unavailable")
            stop.wait(5)


@router.post("/{kind}", status_code=202)
def submit(kind: Literal["bank_statement", "sales_ledger"],
           files: list[UploadFile] = File(...), actor: CurrentUser = Depends(require_roles(*ROLES)),
           _: None = Depends(require_local_queue)):
    if kind == "bank_statement" and not actor.roles.intersection(FINANCE_ROLES):
        raise AppError("FORBIDDEN", "当前角色无权导入银行流水，请联系财务人员处理", status_code=403)
    if not files or len(files) > MAX_FILES:
        raise AppError("IMPORT_SCOPE", f"每次请选择 1 至 {MAX_FILES} 个文件", status_code=422)
    limit = get_settings().evidence_max_upload_bytes
    total = 0
    ids = []
    with queue() as conn:
        for file in files:
            # Reject oversized uploads before reading them into memory.
            if file.size is not None and file.size > limit:
                raise AppError("INVALID_FILE", "文件为空、过大或格式不受支持", status_code=422)
            data = file.file.read(limit + 1)
            if not data or len(data) > limit or not (file.filename or "").lower().endswith((".xlsx", ".csv")):
                raise AppError("INVALID_FILE", "文件为空、过大或格式不受支持", status_code=422)
            total += len(data)
            if total > MAX_TOTAL_BYTES:
                raise AppError("IMPORT_SCOPE", "单次提交的文件总大小超过上限，请分批上传", status_code=422)
            ids.append(conn.execute(
                "INSERT INTO jobs(uid,kind,name,data,state,detail) VALUES(?,?,?,?,'queued','')",
                (actor.id, kind, file.filename, data)).lastrowid)
    signal.set()
    return {"ids": ids}


@router.get("/{kind}")
def list_jobs(kind: Literal["bank_statement", "sales_ledger"],
              actor: CurrentUser = Depends(require_roles(*ROLES)),
              _: None = Depends(require_local_queue)):
    with queue() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id,name,state,detail FROM jobs WHERE uid=? AND kind=? ORDER BY id DESC LIMIT 100",
            (actor.id, kind))]


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, actor: CurrentUser = Depends(require_roles(*ROLES)),
               _: None = Depends(require_local_queue)):
    """清理单条已完成/异常任务（处理中的不允许删）。"""
    with queue() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE id=? AND uid=? AND state IN ('done','error')", (job_id, actor.id))
        if cur.rowcount == 0:
            raise AppError("JOB_NOT_FOUND", "任务不存在、无权清理或仍在处理中", status_code=404)
    return {"deleted": 1}


@router.delete("/{kind}")
def clear_jobs(kind: Literal["bank_statement", "sales_ledger", "all"],
               actor: CurrentUser = Depends(require_roles(*ROLES)),
               _: None = Depends(require_local_queue)):
    """清理已完成/异常任务（保留排队中和处理中的）。"""
    with queue() as conn:
        if kind == "all":
            cur = conn.execute("DELETE FROM jobs WHERE uid=? AND state IN ('done','error')", (actor.id,))
        else:
            cur = conn.execute("DELETE FROM jobs WHERE uid=? AND kind=? AND state IN ('done','error')", (actor.id, kind))
    return {"deleted": cur.rowcount}
