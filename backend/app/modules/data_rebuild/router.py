from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.storage import StorageBackend
from app.modules.data_rebuild import service
from app.modules.evidence.router import get_storage
from app.modules.foundation.deps import CurrentUser, require_roles

router = APIRouter(prefix="/api/v1/system/data-rebuild", tags=["data-rebuild"])


class Scope(BaseModel):
    entity_id: int = Field(gt=0)
    batch_id: int = Field(gt=0)
    mode: Literal["replace", "preserve"] = "replace"


class ExecuteRequest(Scope):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    confirmation: str = Field(max_length=32)


class ResetBusinessDataRequest(BaseModel):
    confirmation: str = Field(max_length=64)


@router.get("/batches")
def batches(entity_id: int = Query(gt=0), db: Session = Depends(get_db),
            _: CurrentUser = Depends(require_roles("owner"))):
    return service.list_batches(db, entity_id)


@router.post("/preview")
def preview(payload: Scope, db: Session = Depends(get_db),
            storage: StorageBackend = Depends(get_storage),
            _: CurrentUser = Depends(require_roles("owner"))):
    return service.preview(db, storage, payload.entity_id, payload.batch_id, payload.mode)


@router.post("/execute")
def execute(payload: ExecuteRequest, db: Session = Depends(get_db),
            storage: StorageBackend = Depends(get_storage),
            actor: CurrentUser = Depends(require_roles("owner"))):
    return service.execute(db, storage, payload.entity_id, payload.batch_id,
                           payload.fingerprint, payload.confirmation, actor, payload.mode)


@router.post("/reset-business-data")
def reset_business_data(payload: ResetBusinessDataRequest, db: Session = Depends(get_db),
                        actor: CurrentUser = Depends(require_roles("owner"))):
    return service.reset_business_data(db, confirmation=payload.confirmation, actor=actor)
