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
from app.modules.evidence.models import ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.evidence.invoice_projection import DISPLAY_KEY, project_invoice_rows
from app.modules.evidence.bank_projection import BANK_DISPLAY_KEY, BANK_HEADERS_KEY, bank_display_grid, bank_display_cells
from app.modules.evidence import service as evidence
from app.modules.evidence.raw_db import serialize
from app.modules.evidence.raw_payloads import RawPayloadReader, prepare_payloads
from app.modules.evidence.original_view import summarize_raw


def parse_original_rows(db, batch, ef, data):
    """Use the same parser as the original import entry point."""
    filename = (batch.summary_json or {}).get("uploaded_filename") or ef.original_filename
    if batch.batch_type.startswith("invoice_register_"):
        from app.modules.treasury import invoice_import
        entity = invoice_import.entity_for(db, batch.entity_id)
        direction = batch.batch_type.removeprefix("invoice_register_")
        return invoice_import.parse(data, direction, entity)["raw_rows"]
    if batch.batch_type == "erp_goods_receipt":
        from app.modules.coffee.receipt_service import _parse_erp_rows
        return _parse_erp_rows(data, filename)
    return evidence._parse_tabular_rows(data, filename)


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
    if not rows:
        return result
    if not restore and 0 < refs < len(rows):
        raise RuntimeError("Mixed archive state: restore the batch before re-archiving")
    if [row.row_number for row in rows] != list(range(1, len(rows)+1)):
        raise RuntimeError("Non-contiguous original row numbers; refusing archive")
    reader = RawPayloadReader(storage)
    original = list(reader.iter_rows(rows))
    ef, data = evidence.download_evidence_bytes(db, storage, batch.evidence_file_id)
    parsed = parse_original_rows(db, batch, ef, data)
    if original != parsed:
        raise RuntimeError("Original rows differ from the verified original file; refusing archive/restore")
    result["original_verified"] = True
    result["original_json_bytes"] = sum(len(serialize(row).encode("utf-8")) for row in original)
    if not apply or (restore and not refs) or (not restore and refs == len(rows)):
        return result
    if restore:
        prepared = [(payload, None) for payload in original]
    else:
        prepared = prepare_payloads(batch_id, original, storage, enabled=True, batch_code=batch.batch_code, file_sha256=ef.sha256)
    for row, (payload, ref) in zip(rows, prepared, strict=True):
        row.raw_data = payload
        row.raw_archive_ref = ref
    checked = RawPayloadReader(storage)
    if list(checked.iter_rows(rows)) != original:
        raise RuntimeError("Round-trip verification failed")
    if batch.batch_type == "bank_statement":
        grid=bank_display_grid(data,ef.original_filename)
        batch.summary_json={**(batch.summary_json or {}),BANK_HEADERS_KEY:grid[0]}
        by_number={row.row_number:payload for row,payload in zip(rows,original)}
        for staged in db.scalars(select(ImportStagedRow).where(ImportStagedRow.batch_id == batch_id)):
            if staged.row_number in by_number:
                staged.normalized_data={**staged.normalized_data,BANK_DISPLAY_KEY:bank_display_cells(grid,staged.row_number,by_number[staged.row_number])}
    if batch.batch_type.startswith("invoice_register_"):
        displays = project_invoice_rows(original)
        for staged in db.scalars(select(ImportStagedRow).where(ImportStagedRow.batch_id == batch_id)):
            if staged.source_key in displays:
                staged.normalized_data = {**staged.normalized_data, DISPLAY_KEY: displays[staged.source_key]}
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
