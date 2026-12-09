from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.storage import StorageBackend, get_storage_backend
from app.modules.evidence import service
from app.modules.evidence.models import (
    EvidenceFile,
    EvidenceLink,
    ImportBatch,
    ImportMappingTemplate,
    ImportRawRow,
    ImportStagedRow,
)
from app.modules.evidence.schemas import (
    EvidenceFileOut,
    EvidenceLinkCreateRequest,
    EvidenceLinkOut,
    EvidenceUploadResponse,
    ImportAcknowledgeRequest,
    ImportBatchDetailOut,
    ImportBatchOut,
    ImportConfirmRequest,
    ImportMapRequest,
    ImportRawRowOut,
    ImportRejectRequest,
    ImportStagedRowOut,
    ImportTemplateOut,
)
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles

router = APIRouter(prefix="/api/v1/evidence", tags=["evidence"])

WRITE_ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")
CONFIRM_ROLES = ("owner", "finance_approver", "finance_clerk")


def get_storage() -> StorageBackend:
    return get_storage_backend(get_settings())


@router.get("/status")
def evidence_status() -> dict[str, object]:
    return {"module": "evidence", "layer": "L1", "stage": 1, "status": "ready"}


@router.get("/files", response_model=list[EvidenceFileOut])
def list_evidence_files(
    category: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EvidenceFileOut]:
    stmt = select(EvidenceFile).order_by(EvidenceFile.id.desc()).limit(limit)
    if category:
        stmt = stmt.where(EvidenceFile.file_category == category)
    rows = db.execute(stmt).scalars().all()
    return [EvidenceFileOut.model_validate(r) for r in rows]


@router.post("/files/upload", response_model=EvidenceUploadResponse, status_code=201)
async def upload_evidence_file(
    file: UploadFile = File(...),
    file_category: str = Form(default="general"),
    entity_id: int | None = Form(default=None),
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> EvidenceUploadResponse:
    data = await file.read()
    ef, deduplicated = service.archive_evidence_file(
        db,
        storage,
        data=data,
        filename=file.filename or "unnamed.bin",
        content_type=file.content_type or "application/octet-stream",
        file_category=file_category,
        entity_id=entity_id,
        actor=actor,
    )
    return EvidenceUploadResponse(file=EvidenceFileOut.model_validate(ef), deduplicated=deduplicated)


@router.get("/files/{file_id}/download")
def download_evidence_file(
    file_id: int,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> Response:
    ef, data = service.download_evidence_bytes(db, storage, file_id)
    encoded_name = quote(ef.original_filename)
    return Response(
        content=data,
        media_type=ef.content_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
            "X-Evidence-SHA256": ef.sha256,
        },
    )


@router.get("/links", response_model=list[EvidenceLinkOut])
def list_evidence_links(
    target_type: str | None = None,
    target_id: str | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[EvidenceLinkOut]:
    stmt = select(EvidenceLink).order_by(EvidenceLink.id.desc()).limit(200)
    if target_type:
        stmt = stmt.where(EvidenceLink.target_type == target_type)
    if target_id:
        stmt = stmt.where(EvidenceLink.target_id == target_id)
    return [EvidenceLinkOut.model_validate(r) for r in db.execute(stmt).scalars().all()]


@router.post("/links", response_model=EvidenceLinkOut, status_code=201)
def create_evidence_link(
    payload: EvidenceLinkCreateRequest,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> EvidenceLinkOut:
    link = service.create_evidence_link(
        db,
        evidence_file_id=payload.evidence_file_id,
        target_type=payload.target_type,
        target_id=payload.target_id,
        relation_role=payload.relation_role,
        actor=actor,
    )
    return EvidenceLinkOut.model_validate(link)


@router.get("/import-templates", response_model=list[ImportTemplateOut])
def list_import_templates(
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ImportTemplateOut]:
    rows = db.execute(select(ImportMappingTemplate).order_by(ImportMappingTemplate.id)).scalars().all()
    return [ImportTemplateOut.model_validate(r) for r in rows]


@router.get("/import-batches", response_model=list[ImportBatchOut])
def list_import_batches(
    status: str | None = None,
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ImportBatchOut]:
    stmt = select(ImportBatch).order_by(ImportBatch.id.desc()).limit(100)
    if status:
        stmt = stmt.where(ImportBatch.status == status)
    return [ImportBatchOut.model_validate(r) for r in db.execute(stmt).scalars().all()]


@router.post("/import-batches/upload", response_model=ImportBatchOut, status_code=201)
async def upload_import_batch(
    file: UploadFile = File(...),
    batch_type: str = Form(default="bank_statement"),
    entity_id: int | None = Form(default=None),
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
    storage: StorageBackend = Depends(get_storage),
) -> ImportBatchOut:
    data = await file.read()
    batch, _, _ = service.create_import_batch_from_upload(
        db,
        storage,
        data=data,
        filename=file.filename or "import.csv",
        content_type=file.content_type or "text/csv",
        batch_type=batch_type,
        entity_id=entity_id,
        actor=actor,
    )
    return ImportBatchOut.model_validate(batch)


@router.get("/import-batches/{batch_id}", response_model=ImportBatchDetailOut)
def get_import_batch_detail(
    batch_id: int,
    limit: int = Query(default=200, ge=1, le=1000),
    _: CurrentUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ImportBatchDetailOut:
    batch = db.execute(select(ImportBatch).where(ImportBatch.id == batch_id)).scalar_one_or_none()
    if not batch:
        raise AppError("BATCH_NOT_FOUND", f"导入批次 {batch_id} 不存在", status_code=404)
    ef = db.execute(select(EvidenceFile).where(EvidenceFile.id == batch.evidence_file_id)).scalar_one()
    raw_rows = db.execute(
        select(ImportRawRow).where(ImportRawRow.batch_id == batch.id).order_by(ImportRawRow.row_number).limit(limit)
    ).scalars().all()
    staged_rows = db.execute(
        select(ImportStagedRow).where(ImportStagedRow.batch_id == batch.id).order_by(ImportStagedRow.row_number).limit(limit)
    ).scalars().all()
    return ImportBatchDetailOut(
        batch=ImportBatchOut.model_validate(batch),
        evidence_file=EvidenceFileOut.model_validate(ef),
        raw_rows=[ImportRawRowOut.model_validate(r) for r in raw_rows],
        staged_rows=[ImportStagedRowOut.model_validate(r) for r in staged_rows],
    )


@router.post("/import-batches/{batch_id}/map", response_model=ImportBatchOut)
def map_import_batch(
    batch_id: int,
    payload: ImportMapRequest,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    batch = service.map_import_batch(
        db,
        batch_id=batch_id,
        template_id=payload.template_id,
        column_mapping=payload.column_mapping,
        source_system=payload.source_system,
        actor=actor,
    )
    return ImportBatchOut.model_validate(batch)


@router.post("/import-batches/{batch_id}/validate", response_model=ImportBatchOut)
def validate_import_batch(
    batch_id: int,
    actor: CurrentUser = Depends(require_roles(*WRITE_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(service.validate_import_batch(db, batch_id=batch_id, actor=actor))


@router.post("/import-batches/{batch_id}/rows/{row_id}/acknowledge", response_model=ImportStagedRowOut)
def acknowledge_import_row(
    batch_id: int,
    row_id: int,
    payload: ImportAcknowledgeRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportStagedRowOut:
    row = service.acknowledge_staged_row(
        db,
        batch_id=batch_id,
        row_id=row_id,
        acknowledged=payload.acknowledged,
        actor=actor,
    )
    return ImportStagedRowOut.model_validate(row)


@router.post("/import-batches/{batch_id}/acknowledge-all", response_model=ImportBatchOut)
def acknowledge_all_warnings(
    batch_id: int,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.acknowledge_all_warnings(db, batch_id=batch_id, actor=actor)
    )


@router.post("/import-batches/{batch_id}/confirm", response_model=ImportBatchOut)
def confirm_import_batch(
    batch_id: int,
    payload: ImportConfirmRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.confirm_import_batch(db, batch_id=batch_id, note=payload.note, actor=actor)
    )


@router.post("/import-batches/{batch_id}/post", response_model=ImportBatchOut)
def post_import_batch(
    batch_id: int,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(service.post_import_batch(db, batch_id=batch_id, actor=actor))


@router.post("/import-batches/{batch_id}/reject", response_model=ImportBatchOut)
def reject_import_batch(
    batch_id: int,
    payload: ImportRejectRequest,
    actor: CurrentUser = Depends(require_roles(*CONFIRM_ROLES)),
    db: Session = Depends(get_db),
) -> ImportBatchOut:
    return ImportBatchOut.model_validate(
        service.reject_import_batch(db, batch_id=batch_id, reason=payload.reason, actor=actor)
    )
