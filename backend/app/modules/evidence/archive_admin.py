"""Explicit single-batch archive/restore command; defaults to dry run.

Run from backend: python -m app.modules.evidence.archive_admin --batch-id 123
Use --apply only after backup and during a maintenance window.
"""
from __future__ import annotations
import argparse
import json

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.storage import get_storage_backend
from app.modules.evidence.models import EvidenceFile, ImportBatch, ImportRawRow
from app.modules.evidence.raw_payloads import RawPayloadReader, prepare_payloads
from app.modules.evidence.original_view import summarize_raw


def change_batch(db, storage, batch_id: int, *, apply: bool = False, restore: bool = False):
    stmt = select(ImportBatch).where(ImportBatch.id == batch_id)
    if apply:
        stmt = stmt.with_for_update()
    batch = db.scalar(stmt)
    if batch is None:
        raise RuntimeError("Batch does not exist")
    stmt = select(ImportRawRow).where(ImportRawRow.batch_id == batch_id).order_by(ImportRawRow.row_number)
    if apply:
        stmt = stmt.with_for_update()
    rows = list(db.scalars(stmt))
    refs = sum(row.raw_archive_ref is not None for row in rows)
    result = {"batch_id": batch_id, "raw_rows": len(rows), "archived_rows": refs,
              "requested": "restore" if restore else "archive", "applied": False}
    if not apply or not rows:
        return result
    if restore and not refs or not restore and refs == len(rows):
        return result
    if not restore and refs:
        raise RuntimeError("Mixed archive state: restore the batch before re-archiving")
    if [row.row_number for row in rows] != list(range(1, len(rows)+1)):
        raise RuntimeError("Non-contiguous original row numbers; refusing archive")
    reader = RawPayloadReader(storage)
    original = [reader.read(row) for row in rows]
    if restore:
        prepared = [(payload, None) for payload in original]
    else:
        ef = db.get(EvidenceFile, batch.evidence_file_id)
        if ef is None:
            raise RuntimeError("Original evidence file missing")
        prepared = prepare_payloads(batch_id, original, storage, enabled=True, batch_code=batch.batch_code, file_sha256=ef.sha256)
    for row, (payload, ref) in zip(rows, prepared, strict=True):
        row.raw_data = payload
        row.raw_archive_ref = ref
    checked = RawPayloadReader(storage)
    if [checked.read(row) for row in rows] != original:
        raise RuntimeError("Round-trip verification failed")
    batch.summary_json = {**(batch.summary_json or {}), "original_summary": summarize_raw(original, batch.batch_type)}
    db.flush()
    result["applied"] = True
    result["archived_rows"] = sum(row.raw_archive_ref is not None for row in rows)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch-id", type=int, required=True)
    parser.add_argument("--apply", action="store_true", help="Persist verified single-batch changes")
    parser.add_argument("--restore", action="store_true", help="Reverse archive references into inline rows")
    args = parser.parse_args()
    settings = get_settings()
    storage = get_storage_backend(settings)
    with SessionLocal() as db:
        result = change_batch(db, storage, args.batch_id, apply=args.apply, restore=args.restore)
        if args.apply:
            db.commit()
        else:
            db.rollback()
        print(json.dumps(result))


if __name__ == "__main__":
    main()
