from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.core.storage import StorageBackend
from app.modules.data_rebuild import cleanup, service
from app.modules.evidence.models import ImportBatch
from app.modules.evidence.router import get_storage
from app.modules.foundation.deps import CurrentUser, require_roles

router = APIRouter(prefix="/api/v1/system/data-rebuild", tags=["data-rebuild"])


class Scope(BaseModel):
    entity_id: int = Field(gt=0)
    batch_id: int = Field(gt=0)
    file_id: int | None = Field(default=None, gt=0)
    mode: Literal["replace", "preserve"] = "replace"


class ExecuteRequest(Scope):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(max_length=32)


class ResetBusinessDataRequest(BaseModel):
    confirmation: str = Field(max_length=64)


def _verify_file_scope(db: Session, payload: Scope) -> None:
    if payload.file_id is None:
        return
    matched = db.scalar(
        select(ImportBatch.id).where(
            ImportBatch.id == payload.batch_id,
            ImportBatch.evidence_file_id == payload.file_id,
        )
    )
    if matched is None:
        raise AppError("REBUILD_FILE_MISMATCH", "所选批次不属于该原件，请重新选择", status_code=409)


@router.get("/batches")
def batches(entity_id: int = Query(gt=0), db: Session = Depends(get_db),
            _: CurrentUser = Depends(require_roles("owner"))):
    return service.list_batches(db, entity_id)


@router.post("/preview")
def preview(payload: Scope, db: Session = Depends(get_db),
            storage: StorageBackend = Depends(get_storage),
            _: CurrentUser = Depends(require_roles("owner"))):
    _verify_file_scope(db, payload)
    return service.preview(db, storage, payload.entity_id, payload.batch_id, payload.mode)


@router.post("/execute")
def execute(payload: ExecuteRequest, db: Session = Depends(get_db),
            storage: StorageBackend = Depends(get_storage),
            actor: CurrentUser = Depends(require_roles("owner"))):
    _verify_file_scope(db, payload)
    return service.execute(db, storage, payload.entity_id, payload.batch_id,
                           payload.fingerprint, payload.confirmation, actor, payload.mode)


@router.post("/reset-business-data")
def reset_business_data(payload: ResetBusinessDataRequest, db: Session = Depends(get_db),
                        actor: CurrentUser = Depends(require_roles("owner"))):
    return service.reset_business_data(db, confirmation=payload.confirmation, actor=actor)



class CleanupScope(BaseModel):
    entity_id: int = Field(gt=0)
    category: Literal["sales_ledger", "purchase_finished", "purchase_consumable", "bank", "input", "output"]
    file_ids: list[int] = Field(min_length=1, max_length=20)


class CleanupRequest(CleanupScope):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(max_length=32)
    reason: str = Field(min_length=1, max_length=500)
    source_backup_confirmed: Literal[True]


@router.get("/cleanup/files")
def cleanup_files(category: Literal["sales_ledger", "purchase_finished", "purchase_consumable", "bank", "input", "output"],
                  entity_id: int = Query(gt=0), after_id: int = Query(default=0, ge=0),
                  db: Session = Depends(get_db),
                  _: CurrentUser = Depends(require_roles("owner"))):
    return cleanup.list_files(db, entity_id, category, after_id)


@router.post("/cleanup/preview")
def cleanup_preview(payload: CleanupScope, db: Session = Depends(get_db),
                    _: CurrentUser = Depends(require_roles("owner"))):
    return cleanup.preview(db, payload.entity_id, payload.category, payload.file_ids)


@router.post("/cleanup/execute")
def cleanup_execute(payload: CleanupRequest, db: Session = Depends(get_db),
                    actor: CurrentUser = Depends(require_roles("owner"))):
    return cleanup.execute(db, **payload.model_dump(), actor=actor)


class LayerCleanupScope(CleanupScope):
    layers: list[Literal["business", "originals", "r2"]] = Field(min_length=1, max_length=3)


class LayerCleanupRequest(LayerCleanupScope):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(max_length=32)
    reason: str = Field(min_length=1, max_length=500)
    source_backup_confirmed: Literal[True]
    # Set only after reviewing the preview's `warnings`: it acknowledges that
    # some original rows could not be re-verified against the archived file.
    acknowledge_unverified: bool = False


@router.post("/cleanup/layers/preview")
def layer_cleanup_preview(payload: LayerCleanupScope, db: Session = Depends(get_db),
                          storage: StorageBackend = Depends(get_storage),
                          _: CurrentUser = Depends(require_roles("owner"))):
    from app.modules.data_rebuild import layer_cleanup
    return layer_cleanup.preview(db, storage, **payload.model_dump())


@router.post("/cleanup/layers/execute")
def layer_cleanup_execute(payload: LayerCleanupRequest, db: Session = Depends(get_db),
                          storage: StorageBackend = Depends(get_storage),
                          actor: CurrentUser = Depends(require_roles("owner"))):
    from app.modules.data_rebuild import layer_cleanup
    return layer_cleanup.execute(db, storage, **payload.model_dump(), actor=actor)
