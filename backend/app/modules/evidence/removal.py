"""Owner-only cancellation of selected, unposted original evidence imports.

The immutable object stays in storage as a recovery copy. The active metadata,
raw rows, staged rows and batch links are removed in a single PostgreSQL transaction.
Posted, confirmed, shared or otherwise referenced imports are deliberately blocked:
full stock/FIFO/tax and cross-database reversal is not implemented here.
"""
from __future__ import annotations

import hashlib

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.data_rebuild.service import _fk_references, _qualified, _json
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.foundation.service import write_audit_log

ALLOWED_STATES = {"uploaded", "mapped", "validated", "rejected"}
CONFIRMATION = "确认撤销导入"
MAX_FILES = 20


def fail(message, code="EVIDENCE_REMOVE_BLOCKED"):
    raise AppError(code, message, status_code=409)


def _lock(db):
    # Existing writers do not share an advisory lock. A short table lock protects
    # the dependency scan and atomic removal against concurrent imports/posting.
    tables = db.execute(text("""
        SELECT schemaname, tablename FROM pg_tables WHERE schemaname = 'public'
        ORDER BY schemaname, tablename
    """)).all()
    if not tables:
        fail("无法确定业务表范围")
    db.execute(text("SET LOCAL lock_timeout = '3s'"))
    names = ", ".join(_qualified(db, schema, table) for schema, table in tables)
    db.execute(text(f"LOCK TABLE {names} IN SHARE ROW EXCLUSIVE MODE"))


def _external_fk(db, parent, ids, allowed):
    if not ids:
        return []
    q = db.get_bind().dialect.identifier_preparer.quote
    blockers = []
    for schema, table, col in _fk_references(db, parent):
        if (schema, table, col) in allowed:
            continue
        sql = f"SELECT count(*) FROM {_qualified(db, schema, table)} WHERE {q(col)} = ANY(CAST(:ids AS bigint[]))"
        n = db.scalar(text(sql), {"ids": ids}) or 0
        if n:
            blockers.append(f"存在下游引用：{table}.{col}（{n} 条）")
    return blockers


def _snapshot(rows):
    return [{col.name: getattr(row, col.name) for col in row.__table__.columns} for row in rows]


def _plan(db: Session, file_ids: list[int]):
    ids = sorted(set(file_ids))
    if not ids or len(ids) > MAX_FILES or any(i <= 0 for i in ids):
        fail("请选择 1 至 20 份原始文件", "EVIDENCE_REMOVE_SCOPE")
    files = db.scalars(select(EvidenceFile).where(EvidenceFile.id.in_(ids)).order_by(EvidenceFile.id)).all()
    if [f.id for f in files] != ids:
        fail("部分文件不存在或已撤销，请刷新清单", "EVIDENCE_REMOVE_STALE")
    batches = db.scalars(select(ImportBatch).where(ImportBatch.evidence_file_id.in_(ids)).order_by(ImportBatch.id)).all()
    bids = [b.id for b in batches]
    raw = db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(bids)).order_by(ImportRawRow.id)).all()
    staged = db.scalars(select(ImportStagedRow).where(ImportStagedRow.batch_id.in_(bids)).order_by(ImportStagedRow.id)).all()
    rids, sids = [r.id for r in raw], [r.id for r in staged]
    links = db.scalars(select(EvidenceLink).where(EvidenceLink.evidence_file_id.in_(ids)).order_by(EvidenceLink.id)).all()
    by_batch = {str(b.id): b.evidence_file_id for b in batches}
    blockers = []
    for f in files:
        if f.file_category == "conference_contract":
            blockers.append(f"文件 #{f.id} 是会议合同附件，必须从合同处理")
    for b in batches:
        if b.status not in ALLOWED_STATES or b.confirmed_at is not None or b.confirmed_by is not None or b.posted_at is not None or b.posted_by is not None:
            blockers.append(f"批次 {b.batch_code} 已确认、入库或参与历史去重；须先完成业务冲销和重算")
    for link in links:
        if not (link.target_type == "import_batch" and link.relation_role == "source_file"
                and by_batch.get(link.target_id) == link.evidence_file_id):
            blockers.append(f"文件 #{link.evidence_file_id} 存在业务引用：{link.target_type}")
    if any(s.raw_row_id not in set(rids) for s in staged):
        blockers.append("加工行存在跨批次原始行关联")
    # Restrict actual FK cascades to the explicitly selected import graph.
    blockers += _external_fk(db, EvidenceFile, ids, {
        ("public", "import_batches", "evidence_file_id"), ("public", "evidence_links", "evidence_file_id")})
    blockers += _external_fk(db, ImportBatch, bids, {
        ("public", "import_raw_rows", "batch_id"), ("public", "import_staged_rows", "batch_id")})
    blockers += _external_fk(db, ImportRawRow, rids, {("public", "import_staged_rows", "raw_row_id")})
    blockers += _external_fk(db, ImportStagedRow, sids, set())
    if rids and db.scalar(select(func.count()).select_from(ImportStagedRow).where(
            ImportStagedRow.raw_row_id.in_(rids), ImportStagedRow.batch_id.not_in(bids))):
        blockers.append("其他批次引用了所选原始行")
    # JSON array references are not FK-enforced (e.g. coffee purchase attachments).
    arrays = db.execute(text("""
        SELECT table_schema, table_name, column_name FROM information_schema.columns
        WHERE table_schema='public' AND data_type='jsonb'
        AND column_name IN ('evidence_file_ids','import_batch_ids','raw_row_ids','staged_row_ids')
    """)).all()
    targets = {"evidence_file_ids": ids, "import_batch_ids": bids, "raw_row_ids": rids, "staged_row_ids": sids}
    quote = db.get_bind().dialect.identifier_preparer.quote
    for schema, table, col in arrays:
        selected = targets[col]
        if not selected:
            continue
        column = quote(col)
        n = db.scalar(text(f"""SELECT count(*) FROM {_qualified(db, schema, table)}
            WHERE EXISTS (SELECT 1 FROM unnest(CAST(:ids AS bigint[])) AS t(id)
            WHERE {column} @> jsonb_build_array(t.id) OR {column} @> jsonb_build_array(t.id::text))"""),
            {"ids": selected}) or 0
        if n:
            blockers.append(f"存在业务附件/批次数组引用：{table}.{col}（{n} 条）")
    # Conservatively block overlapping source keys in retained processing batches.
    # Removing an earlier source must not invalidate other batches' dedup decisions.
    keys = sorted({s.source_key for s in staged if s.source_key})
    if keys and db.scalar(select(func.count()).select_from(ImportStagedRow).where(
            ImportStagedRow.source_key.in_(keys), ImportStagedRow.batch_id.not_in(bids))):
        blockers.append("其他批次存在相同来源记录，须先核对跨批去重")
    # Detect non-FK references to evidence or batches recorded by business/finance links.
    from app.modules.ledger.models import ApprovalRequest, JournalEntry, SubledgerItem
    types = ("evidence_file", "import_batch", "import_raw_row", "import_staged_row")
    for model, tc, ic in ((ApprovalRequest, ApprovalRequest.target_type, ApprovalRequest.target_id),
                          (JournalEntry, JournalEntry.source_type, JournalEntry.source_id),
                          (SubledgerItem, SubledgerItem.source_type, SubledgerItem.source_id)):
        for typ, selected in zip(types, (ids, bids, rids, sids)):
            if selected and db.scalar(select(func.count()).select_from(model).where(
                    tc == typ, ic.in_([str(i) for i in selected]))):
                blockers.append(f"存在财务或审批关联：{model.__tablename__} / {typ}")
    blockers = sorted(set(blockers))
    file_items = [{"id": f.id, "filename": f.original_filename, "storage_backend": f.storage_backend,
                   "batch_count": sum(b.evidence_file_id == f.id for b in batches)}
                  for f in files]
    snapshot = {"files": _snapshot(files), "batches": _snapshot(batches),
                "raw": _snapshot(raw), "staged": _snapshot(staged), "links": _snapshot(links),
                "blockers": blockers}
    result = {"file_ids": ids, "files": file_items, "batch_count": len(bids), "raw_rows": len(raw),
              "staged_rows": len(staged), "link_count": len(links), "can_remove": not blockers,
              "blockers": blockers, "original_object_retained": True,
              "fingerprint": hashlib.sha256(_json(snapshot).encode()).hexdigest()}
    return result, files, bids, snapshot


def preview(db: Session, file_ids: list[int]) -> dict:
    return _plan(db, file_ids)[0]


def execute(db: Session, file_ids: list[int], fingerprint: str, confirmation: str, reason: str, actor) -> dict:
    if "owner" not in actor.roles:
        raise AppError("FORBIDDEN", "仅系统所有者可撤销原始导入", status_code=403)
    if confirmation != CONFIRMATION or not reason.strip():
        fail("请输入撤销原因及确认文字", "EVIDENCE_REMOVE_CONFIRMATION")
    try:
        _lock(db)
        db.expire_all()
        plan, files, bids, snapshot = _plan(db, file_ids)
        if not plan["can_remove"]:
            fail("存在下游引用或已入库记录，未撤销任何文件")
        if fingerprint != plan["fingerprint"]:
            fail("影响范围已变化，请重新预览", "EVIDENCE_REMOVE_STALE")
        ids = plan["file_ids"]
        db.execute(delete(EvidenceLink).where(EvidenceLink.evidence_file_id.in_(ids)))
        if bids:
            db.execute(delete(ImportStagedRow).where(ImportStagedRow.batch_id.in_(bids)))
            db.execute(delete(ImportRawRow).where(ImportRawRow.batch_id.in_(bids)))
            db.execute(delete(ImportBatch).where(ImportBatch.id.in_(bids)))
        db.execute(delete(EvidenceFile).where(EvidenceFile.id.in_(ids)))
        db.flush()
        # Only active metadata/processing is removed. R2 immutable bytes stay available
        # for recovery and same-hash re-import. Never pretend this is physical purge.
        result = {"removed_files": len(ids), "removed_batches": len(bids),
                  "removed_raw_rows": plan["raw_rows"], "removed_staged_rows": plan["staged_rows"],
                  "original_object_retained": True}
        for f in snapshot["files"]:
            write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                            action="evidence.cancel_import", resource_type="evidence_file", resource_id=f["id"],
                            before_snapshot=f, after_snapshot={**result, "reason": reason.strip(),
                                "file_ids": ids, "batch_ids": bids}, ip_address=actor.ip_address)
        db.commit()
        return result
    except SQLAlchemyError as exc:
        db.rollback()
        raise AppError("EVIDENCE_REMOVE_TRANSACTION_BLOCKED", "数据库忙或存在关联，撤销已回滚", status_code=409) from exc
    except Exception:
        db.rollback()
        raise
