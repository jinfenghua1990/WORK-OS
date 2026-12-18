"""Local durable queue for imports accepted from the 8086 workbench."""
import os
os.environ["DB_POOL_SIZE"] = "2"
os.environ["DB_MAX_OVERFLOW"] = "0"
os.environ["RAW_DB_POOL_SIZE"] = "1"
os.environ["RAW_DB_MAX_OVERFLOW"] = "0"
import asyncio
import io
import json
import logging
import sqlite3
import threading
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, UploadFile
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import Response

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.errors import AppError, register_exception_handlers
from app.modules.foundation.deps import CurrentUser, require_roles
from app.modules.foundation.models import User
from app.modules.foundation.service import get_user_roles
from app.modules.evidence.router import get_storage, upload_evidence_file

ORIGINS = ("http://127.0.0.1:8086", "http://localhost:8086")
ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")
FINANCE_ROLES = ("owner", "finance_approver", "finance_clerk")
TYPES = ("bank_statement", "sales_ledger")
signal = threading.Event()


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
    with queue() as conn:
        conn.execute("UPDATE jobs SET state='queued' WHERE state='running'")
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


@asynccontextmanager
async def lifespan(app):
    stop = threading.Event()
    threading.Thread(target=work, args=(stop,), daemon=True).start()
    try:
        yield
    finally:
        stop.set()
        signal.set()


app = FastAPI(lifespan=lifespan)
register_exception_handlers(app)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True,
                   allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type"])


@app.middleware("http")
async def guard(request, call_next):
    if (request.headers.get("origin") not in ORIGINS
            or request.headers.get("host") not in ("127.0.0.1:18087", "localhost:18087")
            or not request.url.path.startswith("/api/v1/import-queue/")):
        return Response(status_code=403)
    return await call_next(request)


@app.post("/api/v1/import-queue/{kind}", status_code=202)
def submit(kind: Literal["bank_statement", "sales_ledger"],
           files: list[UploadFile] = File(...), actor: CurrentUser = Depends(require_roles(*ROLES))):
    if kind == "bank_statement" and not actor.roles.intersection(FINANCE_ROLES):
        raise AppError("FORBIDDEN", "当前角色无权导入银行流水，请联系财务人员处理", status_code=403)
    if not files or len(files) > 50:
        raise AppError("IMPORT_SCOPE", "每次请选择 1 至 50 个文件", status_code=422)
    ids = []
    with queue() as conn:
        for file in files:
            data = file.file.read(get_settings().evidence_max_upload_bytes + 1)
            if not data or len(data) > get_settings().evidence_max_upload_bytes or not (file.filename or "").lower().endswith((".xlsx", ".csv")):
                raise AppError("INVALID_FILE", "文件为空、过大或格式不受支持", status_code=422)
            ids.append(conn.execute(
                "INSERT INTO jobs(uid,kind,name,data,state,detail) VALUES(?,?,?,?,'queued','')",
                (actor.id, kind, file.filename, data)).lastrowid)
    signal.set()
    return {"ids": ids}


@app.get("/api/v1/import-queue/{kind}")
def list_jobs(kind: Literal["bank_statement", "sales_ledger"],
              actor: CurrentUser = Depends(require_roles(*ROLES))):
    with queue() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT id,name,state,detail FROM jobs WHERE uid=? AND kind=? ORDER BY id DESC LIMIT 100",
            (actor.id, kind))]


@app.delete("/api/v1/import-queue/jobs/{job_id}")
def delete_job(job_id: int, actor: CurrentUser = Depends(require_roles(*ROLES))):
    """清理单条已完成/异常任务（处理中的不允许删）。"""
    with queue() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE id=? AND uid=? AND state IN ('done','error')", (job_id, actor.id))
        if cur.rowcount == 0:
            raise AppError("JOB_NOT_FOUND", "任务不存在、无权清理或仍在处理中", status_code=404)
    return {"deleted": 1}


@app.delete("/api/v1/import-queue/{kind}")
def clear_jobs(kind: Literal["bank_statement", "sales_ledger", "all"],
               actor: CurrentUser = Depends(require_roles(*ROLES))):
    """清理已完成/异常任务（保留排队中和处理中的）。"""
    with queue() as conn:
        if kind == "all":
            cur = conn.execute("DELETE FROM jobs WHERE uid=? AND state IN ('done','error')", (actor.id,))
        else:
            cur = conn.execute("DELETE FROM jobs WHERE uid=? AND kind=? AND state IN ('done','error')", (actor.id, kind))
    return {"deleted": cur.rowcount}
