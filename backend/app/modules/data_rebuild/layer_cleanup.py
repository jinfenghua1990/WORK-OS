"""Explicit owner-only layer cleanup. Cross-store deletes are not atomic.

Business commits first, then Originals and R2 are processed under locks. A
failed external step retains the file metadata for a new preview and retry.
No unreferenced/global cleanup, no automatic background deletes.
"""
from __future__ import annotations

import hashlib
import logging

from sqlalchemy import delete, func, select, tuple_
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.deployment_targets import check_raw_cleanup_permissions
from app.core.archive_layout import GROUPS
from app.modules.data_rebuild import cleanup
from app.modules.data_rebuild.service import _json
from app.modules.evidence import removal
from app.modules.evidence.models import EvidenceFile, EvidenceLink, ImportBatch, ImportRawRow, ImportStagedRow
from app.modules.evidence.raw_db import chunks, digest, serialize, get_raw_engine, get_raw_cleanup_engine
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log

logger = logging.getLogger(__name__)
CONFIRMATION = "确认清理所选层"
LAYERS = {"business", "originals", "r2"}
# Inline original rows are re-verified against the archived file before any
# destructive step; larger files are refused rather than verified partially.
MAX_VERIFY_FILE_BYTES = 30_000_000


def _scope(db, entity_id, category, file_ids):
    ids = sorted(set(file_ids))
    if category not in cleanup.CATEGORIES or not ids or len(ids) > 20 or any(i <= 0 for i in ids):
        cleanup.fail("请选择有效分类与1至20份文件")
    entity = db.get(Entity, entity_id)
    if not entity or not entity.is_active:
        cleanup.fail("经营主体不存在或已停用")
    files = list(db.scalars(select(EvidenceFile).where(EvidenceFile.id.in_(ids)).order_by(EvidenceFile.id)))
    if [f.id for f in files] != ids or any(f.file_category not in GROUPS[category] or f.entity_id not in (None, entity_id) for f in files):
        cleanup.fail("文件已变化或不属于当前分类及主体")
    return ids, files


def _lock_scope(db, entity_id, category, file_ids):
    _, files = _scope(db, entity_id, category, file_ids)
    # Same digest lock as archive_evidence_file; obtain before table locks.
    for sha in sorted({f.sha256 for f in files}):
        db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended("evidence:" + sha, 0))))
    removal._lock(db)
    db.expire_all()


def _verify_inline_rows(db, storage, files, batches, bids, warnings=None):
    """Re-verify inline original rows against the archived file.

    Single-database mode keeps original rows in the business database, so there
    is no cross-database reference to check before deleting them. Compare the
    stored rows with a fresh parse of the R2 original instead.

    A proven mismatch always blocks the cleanup. When the comparison simply
    cannot be performed (original missing from R2, too large to re-parse, or a
    transient read failure) the caller is told instead of being locked out
    forever: ``warnings`` collects those cases so the owner can acknowledge them
    explicitly. Callers that pass no list keep the strict behaviour.
    """
    if get_settings().raw_db_enabled or storage is None:
        return
    from app.modules.evidence.archive_admin import parse_original_rows
    from app.modules.evidence.raw_payloads import RawPayloadReader

    def unverifiable(reason: str) -> None:
        if warnings is None:
            cleanup.fail(reason)
        warnings.append(reason)

    by_batch: dict[int, list[ImportRawRow]] = {}
    for row in db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(bids))
                          .order_by(ImportRawRow.batch_id, ImportRawRow.row_number)):
        by_batch.setdefault(row.batch_id, []).append(row)
    files_by_id = {f.id: f for f in files}
    for batch in batches:
        rows = by_batch.get(batch.id) or []
        if not rows or any(row.raw_archive_ref is not None for row in rows):
            continue
        ef = files_by_id.get(batch.evidence_file_id)
        if ef is None or ef.storage_backend != "r2":
            unverifiable(f"批次 #{batch.id} 的原件缺失或不在 R2，原始行无法核对")
            continue
        if ef.byte_size > MAX_VERIFY_FILE_BYTES:
            unverifiable(f"批次 #{batch.id} 的原件超过 {MAX_VERIFY_FILE_BYTES} 字节，原始行未逐行核对")
            continue
        try:
            data = storage.get_bytes(ef.object_key, expected_sha256=ef.sha256)
            parsed = parse_original_rows(db, batch, ef, data)
            stored = list(RawPayloadReader(storage).iter_rows(rows))
        except Exception as exc:
            # A read or parse failure says nothing about data integrity; it must
            # not become a permanent block on a cleanup the owner still needs.
            unverifiable(f"批次 #{batch.id} 的原件读取或解析失败（{type(exc).__name__}），原始行未核对")
            continue
        if parsed != stored:
            cleanup.fail("原始行与已归档原件不一致，禁止清理")


def _raw_plan(db, files, storage=None, warnings=None):
    ids = [f.id for f in files]
    batches = list(db.scalars(select(ImportBatch).where(ImportBatch.evidence_file_id.in_(ids)).order_by(ImportBatch.id)))
    bids = [b.id for b in batches]
    rows = list(db.scalars(select(ImportRawRow).where(ImportRawRow.batch_id.in_(bids)).order_by(ImportRawRow.id)))
    sha_by_file = {f.id: f.sha256 for f in files}
    tokens = {b.id: digest(serialize([b.batch_code, sha_by_file[b.evidence_file_id]])) for b in batches}
    expected = {}
    for row in rows:
        ref = row.raw_archive_ref
        if ref is None:
            continue
        if not isinstance(ref, dict) or ref.get("batch_token") != tokens.get(row.batch_id) or not isinstance(ref.get("sha256"), str):
            cleanup.fail("原始行的跨库引用不一致，禁止清理")
        sha = ref["sha256"]
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            cleanup.fail("原始分块标识无效")
        if sha in expected and expected[sha] != row.batch_id:
            cleanup.fail("原始分块被多个批次共享")
        expected[sha] = row.batch_id
    engine = None
    found = []
    if expected or (tokens and get_settings().raw_db_enabled):
        try:
            engine = get_raw_engine()
            with engine.connect() as conn:
                found = list(conn.execute(select(chunks.c.sha256, chunks.c.batch_id, chunks.c.batch_token)
                    .where(tuple_(chunks.c.batch_id, chunks.c.batch_token).in_(list(tokens.items())))
                    .order_by(chunks.c.sha256)))
                if expected:
                    actual = list(conn.execute(select(chunks.c.sha256, chunks.c.batch_id, chunks.c.batch_token)
                        .where(chunks.c.sha256.in_(list(expected)))))
                    if any(expected[r.sha256] != r.batch_id or tokens[r.batch_id] != r.batch_token for r in actual):
                        cleanup.fail("原始分块身份与引用不一致")
        except AppError:
            raise
        except Exception as exc:
            raise AppError("RAW_CLEANUP_UNAVAILABLE", "Originals 原始库读取失败，未执行清理", status_code=503) from exc
    keys = set(expected) | {r.sha256 for r in found}
    if keys and db.scalar(select(func.count()).select_from(ImportRawRow).where(
            ImportRawRow.batch_id.not_in(bids), ImportRawRow.raw_archive_ref["sha256"].astext.in_(keys))):
        cleanup.fail("其他原始批次仍引用所选分块")
    _verify_inline_rows(db, storage, files, batches, bids, warnings)
    return bids, rows, engine, found


def _originals_cleanup_engine():
    settings = get_settings()
    engine = get_raw_cleanup_engine(settings)
    if settings.app_env != "test":
        with engine.connect() as conn:
            check_raw_cleanup_permissions(conn)
    return engine


def preview(db, storage, entity_id, category, file_ids, layers):
    layers = sorted(set(layers))
    if not layers or not set(layers).issubset(LAYERS):
        cleanup.fail("请选择清理层")
    ids, files = _scope(db, entity_id, category, file_ids)
    blockers = []
    if "originals" in layers and "business" not in layers:
        blockers.append("清理 Originals 必须同时清理 Business，避免留下失效的业务引用")
    plan = None
    if "business" in layers:
        plan, _, _ = cleanup._plan(db, entity_id, category, ids, allow_empty=len(layers)>1)
        blockers.extend(plan["blockers"])
    full = set(layers) == LAYERS
    if full and plan and plan["purchase_sources_retained"]:
        blockers.append("存在需保留的采购来源，不能彻底移除原件档案")
    raw_rows, batch_count, raw_keys = 0, 0, []
    warnings: list[str] = []
    if "originals" in layers:
        bids, rows, _, found = _raw_plan(db, files, storage, warnings)
        raw_rows, batch_count = len(rows), len(bids)
        raw_keys = [r.sha256 for r in found]
        if found:
            try:
                _originals_cleanup_engine()
            except Exception:
                blockers.append("Originals cleanup account unavailable; no selected layers will be changed")
    objects = []
    if "r2" in layers:
        for f in files:
            if f.storage_backend != "r2" or storage.backend_name != "r2":
                blockers.append(f"文件 #{f.id} 不在当前 R2 存储")
                continue
            if db.scalar(select(EvidenceFile.id).where(EvidenceFile.object_key == f.object_key,
                    EvidenceFile.id != f.id).limit(1)):
                blockers.append(f"文件 #{f.id} 的存储路径还被其他文件引用")
                continue
            try:
                objects.append({"id": f.id, "key": f.object_key, "exists": storage.exists(f.object_key)})
            except Exception:
                blockers.append(f"文件 #{f.id} 的 R2 状态无法核实")
    snapshot = removal._snapshot(files)
    warnings = sorted(set(warnings))
    signature = {"entity_id": entity_id, "category": category, "layers": layers, "files": snapshot,
                 "business": plan["fingerprint"] if plan else None, "raw_keys": raw_keys,
                 "raw_rows": raw_rows, "batch_count": batch_count, "objects": objects,
                 "blockers": blockers, "warnings": warnings}
    return {**(plan or {"entity_id": entity_id, "category": category, "file_ids": ids,
        "files": [{"id": f.id, "filename": f.original_filename} for f in files],
        "deleted": {}, "batches_reset": 0, "purchase_sources_retained": 0,
        "raw_rows_retained": 0}), "layers": layers, "raw_rows_to_delete": raw_rows,
        "raw_batches_to_delete": batch_count, "raw_chunks_to_delete": len(raw_keys),
        "r2_objects_to_delete": sum(o["exists"] for o in objects),
        "blockers": sorted(set(blockers)), "can_cleanup": not blockers,
        "warnings": warnings, "requires_unverified_ack": bool(warnings),
        "fingerprint": hashlib.sha256(_json(signature).encode()).hexdigest()}


def execute(db, storage, *, entity_id, category, file_ids, layers, fingerprint,
            confirmation, reason, source_backup_confirmed, actor,
            acknowledge_unverified: bool = False):
    if "owner" not in actor.roles:
        cleanup.fail("仅系统所有者可执行清理", "FORBIDDEN", 403)
    if confirmation != CONFIRMATION or not reason.strip() or not source_backup_confirmed:
        cleanup.fail("请先备份、填写原因并输入确认词", "CLEANUP_CONFIRMATION", 422)
    selected = set(layers)
    status = {layer: "not_selected" if layer not in selected else "pending" for layer in LAYERS}
    details = {}
    # Do not catch preflight errors as partially successful execution.
    try:
        _lock_scope(db, entity_id, category, file_ids)
        plan = preview(db, storage, entity_id, category, file_ids, layers)
        if not plan["can_cleanup"] or plan["fingerprint"] != fingerprint:
            cleanup.fail("清理范围变化或存在限制，请重新预览", "CLEANUP_STALE")
        if plan["warnings"] and not acknowledge_unverified:
            cleanup.fail(
                "部分原始行未能与原件逐行核对（" + "；".join(plan["warnings"]) +
                "）。确认已自行核对后可显式传 acknowledge_unverified 继续",
                "CLEANUP_UNVERIFIED", 409)
        _, files = _scope(db, entity_id, category, file_ids)
        identity = [(f.id, f.sha256, f.object_key) for f in files]
        raw_identity = None
        if "originals" in selected:
            early_warnings: list[str] = []
            bids, rows, _, found = _raw_plan(db, files, storage, early_warnings)
            if sorted(set(early_warnings)) != plan["warnings"]:
                cleanup.fail("原始行核对状态在清理期间变化，请重新预览", "CLEANUP_STALE")
            raw_identity = (bids, [row.id for row in rows], [row.sha256 for row in found])
        if "business" in selected:
            p, _, _ = cleanup._plan(db, entity_id, category, file_ids, allow_empty=True)
            if p["deleted"] or p["batches_reset"]:
                details["business"] = cleanup.execute(db, entity_id=entity_id, category=category, file_ids=file_ids,
                    fingerprint=p["fingerprint"], confirmation=cleanup.CONFIRMATION, reason=reason,
                    source_backup_confirmed=True, actor=actor)
            else:
                db.commit()
            status["business"] = "done"
        else:
            db.commit()
    except Exception:
        db.rollback()
        raise

    current = None
    try:
        if selected.intersection({"originals", "r2"}):
            _lock_scope(db, entity_id, category, file_ids)
            ids, files = _scope(db, entity_id, category, file_ids)
            if identity != [(f.id, f.sha256, f.object_key) for f in files]:
                cleanup.fail("文件身份已变化，停止后续清理")
            if "business" in selected:
                p, _, _ = cleanup._plan(db, entity_id, category, ids, allow_empty=True)
                if p["blockers"] or p["deleted"] or p["batches_reset"] or (selected == LAYERS and p["purchase_sources_retained"]):
                    cleanup.fail("清理期间产生新业务或关联，停止后续清理，请重新预览")
            if "originals" in selected:
                current = "originals"
                late_warnings: list[str] = []
                bids, rows, _, found = _raw_plan(db, files, storage, late_warnings)
                if raw_identity != (bids, [row.id for row in rows], [row.sha256 for row in found]):
                    cleanup.fail("原始批次或分块在清理期间变化，请重新预览")
                # The acknowledgement covered exactly the warnings in the
                # previewed fingerprint; a new one means the scope moved.
                if sorted(set(late_warnings)) != plan["warnings"]:
                    cleanup.fail("原始行核对状态在清理期间变化，请重新预览", "CLEANUP_STALE")
                if found:
                    with _originals_cleanup_engine().begin() as conn:
                        for row in found:
                            conn.execute(delete(chunks).where(chunks.c.sha256 == row.sha256,
                                chunks.c.batch_id == row.batch_id, chunks.c.batch_token == row.batch_token))
                        if conn.scalar(select(func.count()).select_from(chunks).where(
                                chunks.c.sha256.in_([r.sha256 for r in found]))):
                            cleanup.fail("原始分块未全部删除")
                # If this transaction fails, retain the metadata/refs so retry
                # can finish an already absent external chunk safely.
                db.execute(delete(EvidenceLink).where(EvidenceLink.evidence_file_id.in_(ids),
                    EvidenceLink.target_type == "import_batch", EvidenceLink.target_id.in_([str(b) for b in bids])))
                db.execute(delete(ImportStagedRow).where(ImportStagedRow.batch_id.in_(bids)))
                db.execute(delete(ImportRawRow).where(ImportRawRow.batch_id.in_(bids)))
                db.execute(delete(ImportBatch).where(ImportBatch.id.in_(bids)))
                db.flush()
                details["originals"] = {"raw_rows": len(rows), "batches": len(bids), "chunks": len(found)}
                # Keep locks until R2 is processed and local metadata commits.
            if "r2" in selected:
                current = "r2"
                if storage.backend_name != "r2":
                    cleanup.fail("当前未连接 R2")
                for f in files:
                    if f.storage_backend != "r2" or db.scalar(select(EvidenceFile.id).where(
                            EvidenceFile.object_key == f.object_key, EvidenceFile.id != f.id).limit(1)):
                        cleanup.fail("R2 文件归属已变化")
                    if storage.exists(f.object_key):
                        storage.get_bytes(f.object_key, expected_sha256=f.sha256)
                        storage.delete_object(f.object_key)
                    if storage.exists(f.object_key):
                        cleanup.fail("R2 文件仍存在")
                details["r2"] = {"verified_absent": len(files)}
                if selected == LAYERS:
                    db.execute(delete(EvidenceFile).where(EvidenceFile.id.in_(ids)))
                else:
                    # Metadata is the reference for retained rows and restore.
                    for f in files:
                        f.verified_at = None
            write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                action="system.cleanup_selected_layers", resource_type="entity", resource_id=entity_id,
                after_snapshot={"layers": sorted(selected), "file_ids": file_ids, "reason": reason.strip(),
                    "acknowledged_unverified": sorted(plan["warnings"]) if acknowledge_unverified else [],
                    "details": {k:v for k,v in details.items() if k != "business"}}, ip_address=actor.ip_address)
            db.commit()
            for layer in selected.intersection({"originals", "r2"}):
                status[layer] = "done"
    except Exception as exc:
        db.rollback()
        logger.warning("Layer cleanup interrupted: %s", type(exc).__name__)
        # Remote deletes may already have occurred. Never mark them rolled back.
        for layer in selected.intersection({"originals", "r2"}):
            if layer == current or layer in details:
                status[layer] = "needs_verification"
        try:
            write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                action="system.cleanup_selected_layers_partial", resource_type="entity", resource_id=entity_id,
                after_snapshot={"layers": sorted(selected), "file_ids": file_ids, "reason": reason.strip(),
                                "layer_status": status, "error_type": type(exc).__name__}, ip_address=actor.ip_address)
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Unable to save partial cleanup audit")
        return {**plan, "ok": False, "layer_status": status, "layer_details": details,
            "message": "部分步骤可能已执行。请刷新并重新预览剩余文件；未确认的存储层不得视为已清理。"}
    return {**plan, "ok": True, "layer_status": status, "layer_details": details,
        "message": "所选存储层已完成清理"}
