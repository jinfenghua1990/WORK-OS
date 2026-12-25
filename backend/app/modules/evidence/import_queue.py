"""Shared import queue."""
from __future__ import annotations

import io
import threading
from typing import Literal

from fastapi import APIRouter, Depends, File, UploadFile

from app.core.config import get_settings
from app.core.database import SessionLocal, engine, get_db
from app.core import import_jobs
from app.core.errors import AppError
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



async def handle(job):
    with SessionLocal() as db:
        user = db.get(User, job["uid"])
        roles = frozenset(get_user_roles(db, job["uid"]))
        if not user or not user.is_active or not roles.intersection(ROLES):
            raise AppError("FORBIDDEN", "账户已无导入权限", status_code=403)
        if job["kind"] == "bank_statement" and not roles.intersection(FINANCE_ROLES):
            raise AppError("FORBIDDEN", "账户已无财务导入权限", status_code=403)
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
    import_jobs.worker(stop, signal, "import", handle)


@router.post("/{kind}", status_code=202)
def submit(kind: Literal["bank_statement", "sales_ledger"],
           files: list[UploadFile] = File(...), actor: CurrentUser = Depends(require_roles(*ROLES))):
    if kind == "bank_statement" and not actor.roles.intersection(FINANCE_ROLES):
        raise AppError("FORBIDDEN", "当前角色无权导入银行流水，请联系财务人员处理", status_code=403)
    if not files or len(files) > MAX_FILES:
        raise AppError("IMPORT_SCOPE", f"每次请选择 1 至 {MAX_FILES} 个文件", status_code=422)
    limit = get_settings().evidence_max_upload_bytes
    total = 0
    ids = []
    with engine.begin() as conn:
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
            ids.append(import_jobs.enqueue(conn, "import", actor.id, kind, file.filename, data))
    import_jobs.dispatch("import", handle, ids, signal)
    return {"ids": ids}


@router.get("/tasks/mine")
def my_tasks(db=Depends(get_db), actor: CurrentUser = Depends(require_roles(*ROLES, "auditor", "viewer"))):
    return import_jobs.feed(actor.id, bool(actor.roles.intersection(FINANCE_ROLES + ("auditor", "viewer"))),
                            bool(actor.roles.intersection(ROLES)), db=db)


@router.get("/{kind}")
def list_jobs(kind: Literal["bank_statement", "sales_ledger"],
              db=Depends(get_db),
              actor: CurrentUser = Depends(require_roles(*ROLES))):
    return import_jobs.recent("import", actor.id, kind, db=db)


@router.delete("/jobs/{job_id}")
def delete_job(job_id: int, db=Depends(get_db), actor: CurrentUser = Depends(require_roles(*ROLES))):
    """清理单条已完成/异常任务（处理中的不允许删）。"""
    return import_jobs.clear("import", actor.id, job_id=job_id, db=db)


@router.delete("/{kind}")
def clear_jobs(kind: Literal["bank_statement", "sales_ledger", "all"],
               db=Depends(get_db),
               actor: CurrentUser = Depends(require_roles(*ROLES))):
    """清理已完成/异常任务（保留排队中和处理中的）。"""
    return import_jobs.clear("import", actor.id, kind, db=db)
