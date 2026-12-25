"""PostgreSQL job store shared by all Work-OS instances."""
import asyncio
from contextlib import nullcontext
import inspect
import logging
from sqlalchemy import text

from app.core.database import engine
from app.core.errors import AppError
from app.core.runtime import cloud_run_runtime


def enqueue(conn, family, uid, kind, name, data, settings=None, entity=None):
    return conn.execute(text("""
        INSERT INTO workos_import_jobs(family,uid,kind,name,data,settings,entity)
        VALUES (:family,:uid,:kind,:name,:data,:settings,:entity) RETURNING id
    """), dict(family=family, uid=uid, kind=kind, name=name, data=data,
               settings=settings, entity=entity)).scalar_one()


def feed(uid, finance, operations, db=None):
    # Reuse the session that authenticated the request, including its checkout.
    with (nullcontext(db) if db is not None else engine.connect()) as conn:
        return [dict(row) for row in conn.execute(text("""
            SELECT id,family,kind,name,state,detail FROM workos_import_jobs
            WHERE uid=:uid AND (CASE WHEN family='invoice' OR kind='bank_statement'
                                     THEN :finance ELSE :operations END)
            ORDER BY (state IN ('running','queued')) DESC, id DESC LIMIT 500
        """), dict(uid=uid, finance=finance, operations=operations)).mappings()]


def recent(family, uid, kind, db=None):
    with (nullcontext(db) if db is not None else engine.connect()) as conn:
        return [dict(row) for row in conn.execute(text("""
            SELECT id,kind,name,state,detail FROM workos_import_jobs
            WHERE family=:family AND uid=:uid AND (:kind='all' OR kind=:kind)
            ORDER BY id DESC LIMIT 100
        """), dict(family=family, uid=uid, kind=kind)).mappings()]


def clear(family, uid, kind="all", job_id=None, db=None):
    with (nullcontext(db) if db is not None else engine.begin()) as conn:
        count = conn.execute(text("""
            DELETE FROM workos_import_jobs WHERE family=:family AND uid=:uid
            AND state IN ('done','error') AND (:kind='all' OR kind=:kind)
            AND (:job_id=0 OR id=:job_id)
        """), dict(family=family, uid=uid, kind=kind, job_id=0 if job_id is None else job_id)).rowcount
        if job_id is not None and (job_id <= 0 or not count):
            raise AppError("JOB_NOT_FOUND", "任务不存在、无权清理或仍在处理中", status_code=404)
        if db is not None:
            db.commit()
        return {"deleted": count}


def claim(conn, family, target=0):
    # A crashed process may already have committed business changes. Never replay blindly.
    return conn.execute(text("""
        WITH expired AS (
        UPDATE workos_import_jobs SET state='error', data=NULL, finished_at=now(),
               detail='任务长时间未返回，请先核对原件和业务单据，勿重复提交'
        WHERE family=:family AND state='running' AND started_at < now() - interval '2 hours'
        )
        UPDATE workos_import_jobs SET state='running', started_at=now()
        WHERE id=(SELECT id FROM workos_import_jobs
                  WHERE family=:family AND state='queued' AND (:target=0 OR id=:target)
                  ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
        RETURNING id,uid,kind,kind AS direction,entity,name,settings,data
    """), dict(family=family, target=target)).mappings().first()


def run_one(family, handler, target=0):
    with engine.begin() as conn:
        job = claim(conn, family, target)
    if not job:
        return False
    try:
        result = handler(job)
        detail = asyncio.run(result) if inspect.isawaitable(result) else result
        state = "done"
    except AppError as exc:
        state, detail = "error", exc.message
    except Exception:
        logging.exception("Import job %s failed", job["id"])
        state, detail = "error", "处理未完成，请核对原始凭证中心后重试"
    with engine.begin() as conn:
        conn.execute(text("""
            UPDATE workos_import_jobs SET state=:state,detail=:detail,data=NULL,finished_at=now()
            WHERE id=:id AND state='running'
        """), dict(state=state, detail=detail or "", id=job["id"]))
    return True


def dispatch(family, handler, ids, wake):
    if cloud_run_runtime():
        # Cloud Run throttles CPU outside requests. Keep this request alive until
        # each submitted job is handled here or claimed by a local worker.
        for job_id in ids:
            run_one(family, handler, job_id)
    else:
        wake.set()


def poll_pending(stop, signals):
    """One fallback scan for all devices. Local submissions signal immediately."""
    while not stop.is_set():
        try:
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                families = conn.execute(text("""
                    SELECT DISTINCT family FROM workos_import_jobs
                    WHERE state='queued' OR
                        (state='running' AND started_at < now() - interval '2 hours')
                """)).scalars().all()
            for family in families:
                signals[family].set()
        except Exception:
            logging.exception("Shared queue fallback scan failed")
        stop.wait(60)


def worker(stop, wake, family, handler):
    while not stop.is_set():
        wake.wait()
        wake.clear()
        try:
            while not stop.is_set() and run_one(family, handler):
                pass
        except Exception:
            logging.exception("Shared queue worker failed: %s", family)
