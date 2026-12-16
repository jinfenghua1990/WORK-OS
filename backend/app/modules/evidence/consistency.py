"""Read-only, bounded consistency checks. Never repair or remove business data."""
from __future__ import annotations

from datetime import datetime, timezone
from itertools import zip_longest

from sqlalchemy import func, or_, select

from app.core.errors import AppError
from app.modules.evidence.archive_admin import parse_original_rows
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.evidence.raw_db import chunks, digest, get_raw_engine, serialize
from app.modules.evidence.raw_payloads import RawPayloadReader

MAX_AUDIT_ROWS = 10_000
MAX_AUDIT_FILE_BYTES = 30_000_000


def audit_batch(db, storage, batch, ef):
    issues = []
    result = {"batch_id": batch.id, "batch_type": batch.batch_type, "file_id": batch.evidence_file_id,
              "status": "verified", "issues": issues, "raw_rows": None, "archived_rows": None}
    def issue(code):
        if code not in issues:
            issues.append(code)

    if ef is None:
        issue("FILE_RECORD_MISSING")
        result["status"] = "inconsistent"
        return result
    if ef.entity_id is not None and ef.entity_id != batch.entity_id:
        issue("FILE_ENTITY_MISMATCH")
    count, archived = db.execute(select(func.count(), func.count(ImportRawRow.raw_archive_ref))
                                .where(ImportRawRow.batch_id == batch.id)).one()
    result.update(raw_rows=count, archived_rows=archived)
    if not count:
        issue("RAW_ROWS_MISSING")
    if 0 < archived < count:
        issue("MIXED_RAW_STORAGE")
    if not batch.batch_type.startswith("invoice_register_") and count != batch.total_rows:
        issue("RAW_COUNT_MISMATCH")
    bad_stage = db.scalar(select(func.count()).select_from(ImportStagedRow)
        .outerjoin(ImportRawRow, ImportRawRow.id == ImportStagedRow.raw_row_id)
        .where(ImportStagedRow.batch_id == batch.id, or_(ImportRawRow.id.is_(None),
             ImportRawRow.batch_id != batch.id, ImportRawRow.row_number != ImportStagedRow.row_number)))
    if bad_stage:
        issue("STAGED_ROW_REFERENCE_MISMATCH")
    if not db.scalar(select(EvidenceLink.id).where(EvidenceLink.evidence_file_id == ef.id,
        EvidenceLink.target_type == "import_batch", EvidenceLink.target_id == str(batch.id),
        EvidenceLink.relation_role == "source_file").limit(1)):
        issue("SOURCE_LINK_MISSING")

    if count > MAX_AUDIT_ROWS or ef.byte_size > MAX_AUDIT_FILE_BYTES:
        result["status"] = "inconsistent" if issues else "not_verified"
        issue("AUDIT_LIMIT_EXCEEDED")
        return result

    rows = list(db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id == batch.id)
                           .order_by(ImportRawRow.row_number).limit(MAX_AUDIT_ROWS + 1)))
    if len(rows) != count:
        result["status"] = "not_verified"
        issue("BATCH_CHANGED_DURING_CHECK")
        return result
    if any(r.row_number != i for i, r in enumerate(rows, 1)):
        issue("RAW_ROW_SEQUENCE_MISMATCH")
    expected_token = digest(serialize([batch.batch_code, ef.sha256]))
    if any(r.raw_archive_ref is not None and
           (not isinstance(r.raw_archive_ref, dict) or r.raw_archive_ref.get("batch_token") != expected_token)
           for r in rows):
        issue("RAW_BATCH_TOKEN_MISMATCH")

    try:
        data = storage.get_bytes(ef.object_key, expected_sha256=ef.sha256)
        if len(data) != ef.byte_size:
            issue("FILE_SIZE_MISMATCH")
    except Exception:
        issue("FILE_UNAVAILABLE_OR_CORRUPT")
        result["status"] = "inconsistent"
        return result
    try:
        parsed = parse_original_rows(db, batch, ef, data)
    except Exception:
        issue("ORIGINAL_PARSE_FAILED")
        result["status"] = "not_verified"
        return result
    if len(parsed) > MAX_AUDIT_ROWS:
        issue("AUDIT_LIMIT_EXCEEDED")
        result["status"] = "not_verified"
        return result

    # Compare original file values against every stored row, not only row totals.
    try:
        mismatch = False
        sentinel = object()
        for original, stored in zip_longest(parsed, RawPayloadReader(storage).iter_rows(rows), fillvalue=sentinel):
            if original != stored:
                mismatch = True
        if mismatch:
            issue("RAW_FILE_CONTENT_MISMATCH")
    except AppError:
        issue("RAW_DATABASE_UNAVAILABLE_OR_CORRUPT")
        result["status"] = "inconsistent"
        return result
    if issues:
        result["status"] = "inconsistent"
    return result


def audit_batches(db, storage, *, after_id=0, limit=5, file_id=None):
    stmt = (
        select(ImportBatch, EvidenceFile)
        .outerjoin(EvidenceFile, EvidenceFile.id == ImportBatch.evidence_file_id)
        .where(ImportBatch.id > after_id)
    )
    if file_id is not None:
        stmt = stmt.where(ImportBatch.evidence_file_id == file_id)
    pairs = db.execute(stmt.order_by(ImportBatch.id).limit(limit + 1)).all()
    checked = [audit_batch(db, storage, b, ef) for b, ef in pairs[:limit]]
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "items": checked,
            "next_after_id": checked[-1]["batch_id"] if len(pairs) > limit and checked else None,
            "read_only": True}


def unreferenced_chunks(db, *, after_sha="", limit=100, raw_engine=None):
    """Find same-batch unreferenced candidates, not proven orphans.

    DB02 commits before DB01, so a concurrent import may appear here temporarily.
    No cleanup, payload reads, or claims of a cross-database atomic snapshot.
    """
    try:
        raw_engine = raw_engine if raw_engine is not None else get_raw_engine()
        with raw_engine.connect() as conn:
            rows = conn.execute(select(chunks.c.sha256, chunks.c.batch_id)
                                .where(chunks.c.sha256 > after_sha).order_by(chunks.c.sha256)
                                .limit(limit + 1)).all()
    except Exception as exc:
        raise AppError("RAW_AUDIT_UNAVAILABLE", "无法读取原始凭证库，未完成对账", status_code=503) from exc
    page = rows[:limit]
    candidates = []
    if page:
        keys = [r.sha256 for r in page]
        sha = ImportRawRow.raw_archive_ref["sha256"].astext
        refs = set(db.execute(select(ImportRawRow.batch_id, sha)
            .where(ImportRawRow.batch_id.in_({r.batch_id for r in page}), sha.in_(keys))).all())
        candidates = [{"batch_id": r.batch_id, "sha256": r.sha256}
                      for r in page if (r.batch_id, r.sha256) not in refs]
    return {"checked_at": datetime.now(timezone.utc).isoformat(), "scanned_chunks": len(page),
            "candidates": candidates, "next_after_sha": page[-1].sha256 if len(rows) > limit else None,
            "read_only": True, "consistent_snapshot": False}
