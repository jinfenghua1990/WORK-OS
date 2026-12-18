"""Local durable queue for structured master-data and procurement imports."""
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
TYPES = ("bank_statement", "sales_ledger")
signal = threading.Event()


@contextmanager
def queue():
    folder = Path.home() / ".workos" / "structured-import-queue"
    folder.mkdir(parents=True, exist_ok=True)
    scope = sha256(str(get_settings().database_url).encode()).hexdigest()[:16]
    conn = sqlite3.connect(folder / (scope + ".sqlite"), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute("PRAGMA secure_delete=ON")
            conn.execute("""CREATE TABLE IF NOT EXISTS jobs(
                id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, kind TEXT NOT NULL,
                name TEXT NOT NULL, data BLOB, state TEXT NOT NULL, detail TEXT NOT NULL,
                settings TEXT NOT NULL)""")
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
        settings = json.loads(job["settings"])
        entity_id = settings.get("entity_id")
        if job["kind"] == "original":
            category = settings["file_category"]
            file = UploadFile(file=io.BytesIO(job["data"]), filename=job["name"])
            result = await upload_evidence_file(file=file, file_category=category,
                entity_id=entity_id, auto_process=settings.get("auto_process", False),
                require_r2=True, actor=actor, db=db, storage=storage,
                period_code=settings.get("period_code"))
            if result.archive_parse_error:
                raise AppError("IMPORT_PROCESS", "原件已归档，" + result.archive_parse_error)
            batch = result.auto_processed_batch
            if batch and batch.batch_type != "archive_raw" and batch.status not in ("posted","dedup_archived"):
                raise AppError("IMPORT_PROCESS", f"原件已归档，批次 #{batch.id} 需要核对，状态 {batch.status}")
            return "原件已归档" + ("，重复文件已跳过" if result.deduplicated else "")
        if job["kind"] in ("item_archive", "warehouse_archive"):
            if job["kind"] == "item_archive":
                from app.modules.coffee.item_import import import_archive
                preview = import_archive(db, actor, job["data"], job["name"], entity_id,
                                         settings["item_type"], settings["uom_code"], False)
            else:
                from app.modules.coffee.warehouse_import import import_archive
                preview = import_archive(db, actor, job["data"], job["name"], entity_id, False)
            counts = preview["counts"]
            if counts["invalid"] or counts["conflict"]:
                details = [f"第{r['row']}行 {r.get('reason') or r['status']}" for r in preview["rows"]
                           if r["status"] in ("invalid", "conflict")][:8]
                raise AppError("IMPORT_INVALID", "存在无效或冲突行，未写入：" + "；".join(details))
            if job["kind"] == "item_archive":
                result = import_archive(db, actor, job["data"], job["name"], entity_id,
                                        settings["item_type"], settings["uom_code"], True)
                if not result["imported"] and result["counts"]["duplicate"]:
                    from app.modules.evidence.service import archive_evidence_file
                    category = "consumable_archive" if settings["item_type"] == "consumable" else "item_archive"
                    original, _ = archive_evidence_file(db, storage, data=job["data"], filename=job["name"],
                        content_type="application/octet-stream", file_category=category, entity_id=entity_id,
                        actor=actor, period_metadata={"period_code":None,"period_source":"master_data"}, commit=False)
                    if original.file_category != category or original.entity_id != entity_id:
                        raise AppError("ITEM_IMPORT_SOURCE_CONFLICT", "相同文件已归档至其他主体或分类")
                    db.commit()
            else:
                result = import_archive(db, actor, job["data"], job["name"], entity_id, True)
            return f"新增 {result['imported']} 条，重复 {result['counts']['duplicate']} 条"
        from app.modules.coffee.router import process_receipt_original
        file = UploadFile(file=io.BytesIO(job["data"]), filename=job["name"])
        category = "purchase_inbound_" + ("consumable" if settings["item_type"] == "consumable" else "finished")
        result = await upload_evidence_file(file=file, file_category=category,
            entity_id=entity_id, auto_process=False, require_r2=True, actor=actor, db=db,
            storage=storage, period_code=None)
        if result.archive_parse_error:
            raise AppError("IMPORT_PROCESS", "原件已归档，" + result.archive_parse_error)
        imported = process_receipt_original(result.file.id, entity_id=entity_id,
            warehouse_id=settings["warehouse_id"], packaging_warehouse_id=settings.get("packaging_warehouse_id"),
            dry_run=False, auto_confirm=settings["auto_confirm"], db=db, actor=actor)
        return f"新增 {imported['created']} 张，确认入库 {imported['confirmed']} 张，重复 {imported['duplicate_count']} 张"


def work(stop):
    import os
    if os.name == "nt":
        import msvcrt
        folder = Path.home() / ".workos" / "structured-import-queue"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "worker.lock").open("a+b") as lock:
            while not stop.is_set():
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    stop.wait(3)
                    continue
                return drain(stop)
    else:
        import fcntl
        folder = Path.home() / ".workos" / "structured-import-queue"
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "worker.lock").open("a+b") as lock:
            while not stop.is_set():
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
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
            or request.headers.get("host") not in ("127.0.0.1:18088", "localhost:18088")
            or not request.url.path.startswith("/api/v1/structured-import/")):
        return Response(status_code=403)
    return await call_next(request)


@app.post("/api/v1/structured-import/{kind}", status_code=202)
def submit(kind: Literal["item_archive", "warehouse_archive", "purchase_inbound", "original"],
           files: list[UploadFile] = File(...), settings: str = Form(...),
           actor: CurrentUser = Depends(require_roles(*ROLES))):
    try:
        params = json.loads(settings)
        if not isinstance(params, dict):
            raise ValueError()
        if kind != "original" and (isinstance(params.get("entity_id"), bool) or not isinstance(params.get("entity_id"), int) or params["entity_id"] <= 0):
            raise ValueError()
        if kind == "original":
            allowed = {"auto", "auto:invoice_input", "auto:invoice_output", "auto:bank_statement",
                       "auto:sales_ledger", "purchase_inbound_finished", "purchase_inbound_consumable",
                       "bank_receipt", "tax_return", "general"}
            if params.get("file_category") not in allowed or not isinstance(params.get("auto_process", False), bool):
                raise ValueError()
            if params.get("file_category") in {"auto:invoice_input", "auto:invoice_output", "auto:bank_statement"} and not actor.roles.intersection({"owner", "finance_approver", "finance_clerk"}):
                raise AppError("FORBIDDEN", "当前角色无权提交财务类原件自动入库任务", status_code=403)
            if params.get("entity_id") is not None and (isinstance(params["entity_id"], bool)
                    or not isinstance(params["entity_id"], int) or params["entity_id"] <= 0):
                raise ValueError()
            if params.get("period_code") is not None and not isinstance(params["period_code"], str):
                raise ValueError()
        if kind in ("item_archive", "purchase_inbound") and params.get("item_type") not in ("finished", "gift", "consumable"):
            raise ValueError()
        if kind == "item_archive" and (not isinstance(params.get("uom_code"), str) or not params["uom_code"] or len(params["uom_code"]) > 32):
            raise ValueError()
        if kind == "purchase_inbound" and (params["item_type"] == "gift" or isinstance(params.get("warehouse_id"), bool)
                or not isinstance(params.get("warehouse_id"), int) or params["warehouse_id"] <= 0
                or not isinstance(params.get("auto_confirm"), bool)):
            raise ValueError()
        if params.get("packaging_warehouse_id") is not None and (isinstance(params["packaging_warehouse_id"], bool)
                or not isinstance(params["packaging_warehouse_id"], int) or params["packaging_warehouse_id"] <= 0):
            raise ValueError()
    except (ValueError, TypeError, KeyError):
        raise AppError("IMPORT_SETTINGS", "请选择有效的主体、类型和仓库", status_code=422)
    if not files or len(files) > 50:
        raise AppError("IMPORT_SCOPE", "每次请选择 1 至 50 个文件", status_code=422)
    ids = []
    with queue() as conn:
        for file in files:
            data = file.file.read(get_settings().evidence_max_upload_bytes + 1)
            if not data or len(data) > get_settings().evidence_max_upload_bytes or not file.filename or (
                    kind != "original" and not file.filename.lower().endswith((".xlsx", ".csv"))):
                raise AppError("INVALID_FILE", "文件为空、过大或格式不受支持", status_code=422)
            ids.append(conn.execute(
                "INSERT INTO jobs(uid,kind,name,data,state,detail,settings) VALUES(?,?,?,?,'queued','',?)",
                (actor.id, kind, file.filename, data, json.dumps(params))).lastrowid)
    signal.set()
    return {"ids": ids}


@app.get("/api/v1/structured-import/{kind}")
def list_jobs(kind: Literal["item_archive", "warehouse_archive", "purchase_inbound", "original", "all"],
              actor: CurrentUser = Depends(require_roles(*ROLES))):
    with queue() as conn:
        if kind == "all":
            return [dict(row) for row in conn.execute(
                "SELECT id,kind,name,state,detail FROM jobs WHERE uid=? ORDER BY id DESC LIMIT 100", (actor.id,))]
        return [dict(row) for row in conn.execute(
            "SELECT id,name,state,detail FROM jobs WHERE uid=? AND kind=? ORDER BY id DESC LIMIT 100",
            (actor.id, kind))]


@app.delete("/api/v1/structured-import/jobs/{job_id}")
def delete_job(job_id: int, actor: CurrentUser = Depends(require_roles(*ROLES))):
    """清理单条已完成/异常任务（处理中的不允许删）。"""
    with queue() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE id=? AND uid=? AND state IN ('done','error')", (job_id, actor.id))
        if cur.rowcount == 0:
            raise AppError("JOB_NOT_FOUND", "任务不存在、无权清理或仍在处理中", status_code=404)
    return {"deleted": 1}


@app.delete("/api/v1/structured-import/{kind}")
def clear_jobs(kind: Literal["item_archive", "warehouse_archive", "purchase_inbound", "original", "all"],
               actor: CurrentUser = Depends(require_roles(*ROLES))):
    """清理已完成/异常任务（保留排队中和处理中的）。"""
    with queue() as conn:
        if kind == "all":
            cur = conn.execute("DELETE FROM jobs WHERE uid=? AND state IN ('done','error')", (actor.id,))
        else:
            cur = conn.execute("DELETE FROM jobs WHERE uid=? AND kind=? AND state IN ('done','error')", (actor.id, kind))
    return {"deleted": cur.rowcount}
