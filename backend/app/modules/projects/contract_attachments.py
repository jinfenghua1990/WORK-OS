"""Meeting contract attachments use the canonical immutable evidence archive."""
from hashlib import sha256
import logging
from urllib.parse import quote

from fastapi import Response
from sqlalchemy import or_, select

from app.core.errors import AppError
from app.modules.evidence import service
from app.modules.evidence.models import EvidenceFile, EvidenceLink
from .models import ExhibitionContract, ExhibitionProject

TARGET = "conference_contract_attachment"
CATEGORY = "conference_contract"
MAX_BYTES = 25 * 1024 * 1024
logger = logging.getLogger(__name__)


def fail(code, message, status=422):
    raise AppError(code, message, status_code=status)


def contract_context(db, user, contract_id, write=False, lock=False):
    from .router import ensure_edit, ensure_view
    from .finance_links import guard_project
    query = select(ExhibitionContract).where(ExhibitionContract.id == contract_id)
    contract = db.execute(query.with_for_update() if lock else query).scalar_one_or_none()
    if not contract:
        fail("CONTRACT_NOT_FOUND", "合同不存在", 404)
    query = select(ExhibitionProject).where(ExhibitionProject.id == contract.project_id)
    project = db.execute(query.with_for_update() if lock else query).scalar_one_or_none()
    if not project:
        fail("PROJECT_NOT_FOUND", "会议项目不存在", 404)
    if write:
        guard_project(project)
        ensure_edit(db, user, project, "contract")
    else:
        ensure_view(db, user, project)
    return contract, project


def files(db, contract, project):
    # Include the existing primary evidence pointer, even if no link exists.
    linked = select(EvidenceLink.evidence_file_id).where(
        EvidenceLink.target_type == TARGET, EvidenceLink.target_id == str(contract.id))
    return db.execute(select(EvidenceFile).where(
        or_(EvidenceFile.id == contract.evidence_file_id, EvidenceFile.id.in_(linked)),
        or_(EvidenceFile.entity_id == project.entity_id,
            (EvidenceFile.id == contract.evidence_file_id) & EvidenceFile.entity_id.is_(None))
    ).order_by(EvidenceFile.id)).scalars().all()


def metadata(row, contract):
    return {"id": row.id, "original_filename": row.original_filename, "content_type": row.content_type,
            "byte_size": row.byte_size, "sha256": row.sha256, "primary": row.id == contract.evidence_file_id}


def list_files(db, user, contract_id):
    contract, project = contract_context(db, user, contract_id)
    return [metadata(row, contract) for row in files(db, contract, project)]


def safe_media(data):
    # Never render active HTML/SVG or Office documents inline.
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "application/octet-stream"


def validate_primary(db, project, file_id, *, scoped=False):
    if file_id is None:
        return
    row = db.get(EvidenceFile, file_id)
    if not row or row.entity_id != project.entity_id:
        fail("CONTRACT_EVIDENCE_SCOPE", "合同原件须属于当前经营主体")
    if not scoped and row.file_category == CATEGORY:
        fail("CONTRACT_ATTACHMENT_ROUTE", "请通过合同附件入口关联原件")


def upload(db, storage, user, contract_id, data, filename):
    contract, project = contract_context(db, user, contract_id, write=True, lock=True)
    if not data or len(data) > MAX_BYTES:
        fail("ATTACHMENT_SIZE", "附件不能为空，单文件不得超过25MB")
    # Canonical archive deduplication is global; never associate another entity's original.
    existing = db.execute(select(EvidenceFile).where(EvidenceFile.sha256 == sha256(data).hexdigest())).scalar_one_or_none()
    if existing and existing.entity_id != project.entity_id:
        fail("CONTRACT_EVIDENCE_SCOPE", "相同原件已归档至其他主体或未指定主体，请财务核验", 409)
    row, deduplicated = service.archive_evidence_file(db, storage, data=data, filename=filename,
        content_type=safe_media(data), file_category=CATEGORY, entity_id=project.entity_id, actor=user, commit=False)
    try:
        validate_primary(db, project, row.id, scoped=True)
        if contract.evidence_file_id is None:
            from .router import audit
            contract.evidence_file_id = row.id
            audit(db, user, "exhibition.contract.evidence", "exhibition_contract", contract.id,
                  after={"evidence_file_id": row.id})
        service.create_evidence_link(db, evidence_file_id=row.id, target_type=TARGET,
            target_id=str(contract.id), relation_role="attachment", actor=user)
        db.commit()
    except Exception:
        db.rollback()
        if not deduplicated:
            try:
                storage.delete_object(row.object_key)
            except Exception:
                logger.warning("Failed to delete orphaned contract attachment object %s after rollback", row.object_key, exc_info=True)
        raise
    return list_files(db, user, contract_id)


def download(db, storage, user, contract_id, file_id, preview):
    contract, project = contract_context(db, user, contract_id)
    if not any(row.id == file_id for row in files(db, contract, project)):
        fail("ATTACHMENT_NOT_FOUND", "原件不属于本合同", 404)
    row, data = service.download_evidence_bytes(db, storage, file_id)
    media = safe_media(data)
    inline = preview and media != "application/octet-stream"
    return Response(content=data, media_type=media if inline else "application/octet-stream", headers={
        "Content-Disposition": ("inline" if inline else "attachment") + "; filename*=UTF-8''" + quote(row.original_filename, safe=""),
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store", "X-Evidence-SHA256": row.sha256,
    })
