"""Admin/owner API for the Database Management Center."""
from __future__ import annotations

import os

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.errors import AppError
from app.modules.database_center import config_store, sync_service
from app.modules.database_center.markers import SyncBlocked
from app.modules.foundation.deps import CurrentUser, require_roles

def require_q4_environment():
    if os.getenv("K_SERVICE"):
        raise AppError("Q4_ONLY", "请在 Q4 管理数据库同步", status_code=403)
    provider = (os.getenv("DB_PROVIDER") or "").strip().lower()
    if os.getenv("APP_ENV") == "production" and provider != "self_hosted":
        raise AppError("Q4_ONLY", "请在 Q4 管理数据库同步", status_code=403)


router = APIRouter(prefix="/api/v1/system/database-center", tags=["database-center"],
                   dependencies=[Depends(require_q4_environment)])


class ScheduleConfigRequest(BaseModel):
    auto_sync_enabled: bool | None = None
    schedule_frequency: str | None = Field(default=None, max_length=16)
    schedule_time: str | None = Field(default=None, max_length=5)
    snapshot_enabled: bool | None = None


class ConnectionsRequest(BaseModel):
    q4: str | None = Field(default=None, max_length=2048)
    neon: str | None = Field(default=None, max_length=2048)
    supabase: str | None = Field(default=None, max_length=2048)


class SyncRequest(BaseModel):
    direction: str | None = Field(default="auto", max_length=32)


class SwitchPrimaryRequest(BaseModel):
    target_node: str = Field(min_length=1, max_length=32)
    sync_first: bool = True
    verify_consistency: bool = True


def _blocked(exc: SyncBlocked) -> AppError:
    status_code = 409 if exc.code in ("SYNC_LOCKED", "TARGET_IS_PRIMARY", "TARGET_NEWER", "ALREADY_PRIMARY") else 400
    return AppError(exc.code, str(exc), status_code=status_code)


@router.get("/status")
def status(_: CurrentUser = Depends(require_roles("owner"))):
    return sync_service.status_overview()


@router.put("/schedule")
def update_schedule(payload: ScheduleConfigRequest, _: CurrentUser = Depends(require_roles("owner"))):
    patch = {key: value for key, value in payload.model_dump().items() if value is not None}
    try:
        config_store.update_config(patch)
    except config_store.ConfigError as exc:
        raise AppError("INVALID_SCHEDULE_CONFIG", str(exc), status_code=422) from None
    state = config_store.load_state()
    return {"config": config_store.public_config(state)}


@router.put("/connections")
def update_connections(payload: ConnectionsRequest, _: CurrentUser = Depends(require_roles("owner"))):
    try:
        masked = config_store.update_connections(payload.model_dump())
    except config_store.ConfigError as exc:
        raise AppError("INVALID_CONNECTION_CONFIG", str(exc), status_code=422) from None
    return {"connections": masked}


@router.post("/sync")
def trigger_sync(payload: SyncRequest | None = None, actor: CurrentUser = Depends(require_roles("owner"))):
    direction = (payload.direction if payload else None) or "auto"
    try:
        return sync_service.start_sync_job(direction, trigger="manual", actor=actor.username)
    except SyncBlocked as exc:
        raise _blocked(exc) from None


@router.get("/jobs/{job_id}")
def get_job(job_id: str, _: CurrentUser = Depends(require_roles("owner"))):
    state = config_store.load_state()
    for entry in state.get("history", []):
        if entry.get("id") == job_id:
            return entry
    raise AppError("JOB_NOT_FOUND", "未找到该同步任务", status_code=404)


@router.post("/consistency-check")
def consistency_check(_: CurrentUser = Depends(require_roles("owner"))):
    return sync_service.run_consistency_check()


@router.post("/switch-primary")
def switch_primary(payload: SwitchPrimaryRequest, actor: CurrentUser = Depends(require_roles("owner"))):
    try:
        return sync_service.switch_primary(
            payload.target_node,
            sync_first=payload.sync_first,
            verify_consistency=payload.verify_consistency,
            actor=actor.username,
        )
    except SyncBlocked as exc:
        raise _blocked(exc) from None
