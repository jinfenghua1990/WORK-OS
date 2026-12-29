"""Safe, idempotent backfill of missing invoice line dimensions for ACC invoices.

Only fills empty spec/unit/quantity/unit_price fields on ``ningmengyun_acc`` invoice
lines; never overwrites existing values or touches amounts/tax. Default is dry-run.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select

from app.core.errors import AppError
from app.modules.evidence.models import EvidenceFile, EvidenceLink
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import Invoice, InvoiceLine

from . import cloud_invoice_import as cii

TARGET_FIELDS = ("spec", "unit", "quantity", "unit_price")
EMPTY = (None, "")
logger = logging.getLogger(__name__)


def _is_empty(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _plain_value(value: object) -> str | None:
    if _is_empty(value):
        return None
    return str(value)


def canonical_from_acc_row(row: dict) -> dict | None:
    """Convert one raw ACC entry row into a canonical cloud line (None if unusable)."""
    if not isinstance(row, dict):
        return None
    name = str(row.get("ename") or "").strip()
    if not name:
        return None
    try:
        net = cii.money(row.get("金额"))
        tax = cii.money(row.get("税额"))
    except AppError:
        return None
    dims, reasons = cii.extract_line_dimensions(row, amount_excl_tax=net, tax_amount=tax)
    raw_date = str(row.get("开票日期") or "").strip()[:10]
    return {
        "item_name": name,
        "amount_excl_tax": net,
        "tax_amount": tax,
        "dims": dims,
        "reasons": reasons,
        "issue_date": raw_date or None,
    }


def canonical_from_snapshot_line(line: dict) -> dict | None:
    if not isinstance(line, dict):
        return None
    name = str(line.get("item_name") or "").strip()
    if not name:
        return None
    try:
        net = cii.money(line.get("amount_excl_tax"))
        tax = cii.money(line.get("tax_amount"))
    except AppError:
        return None
    dims = {field: _plain_value(line.get(field)) for field in TARGET_FIELDS}
    return {
        "item_name": name,
        "amount_excl_tax": net,
        "tax_amount": tax,
        "dims": dims,
        "reasons": [],
    }


def cloud_lines_have_dimensions(lines: list[dict]) -> bool:
    return any(line["dims"].get(field) is not None for line in lines for field in TARGET_FIELDS)


def _collapse_repeated_cloud_block(cloud_lines: list[dict], expected_len: int) -> list[dict]:
    """Collapse exact k-fold repeated dumps of the same invoice while preserving genuine multi-line duplicates."""
    if expected_len <= 0 or len(cloud_lines) <= expected_len or len(cloud_lines) % expected_len != 0:
        return cloud_lines
    unit = cloud_lines[:expected_len]

    def _sig(item: dict) -> tuple:
        return (item.get("item_name"), item.get("amount_excl_tax"), item.get("tax_amount"), item.get("dims"))

    unit_sig = [_sig(x) for x in unit]
    repeats = len(cloud_lines) // expected_len
    if all([_sig(x) for x in cloud_lines[i * expected_len : (i + 1) * expected_len]] == unit_sig for i in range(1, repeats)):
        return unit
    return cloud_lines


def plan_invoice_backfill(local_lines: list[InvoiceLine], cloud_lines: list[dict]) -> dict:
    """Build a strict 1:1 per-line update plan; never overwrites non-empty fields."""
    if not cloud_lines:
        return {"status": "skipped", "reason": "no_cloud_lines", "plans": [], "warnings": []}
    cloud_lines = _collapse_repeated_cloud_block(cloud_lines, len(local_lines))
    if len(cloud_lines) != len(local_lines):
        return {
            "status": "skipped",
            "reason": "line_count_mismatch",
            "plans": [],
            "warnings": [],
            "detail": f"local={len(local_lines)} cloud={len(cloud_lines)}",
        }
    plans: list[dict] = []
    warnings: list[str] = []
    for local, cloud in zip(local_lines, cloud_lines):
        local_name = (local.item_name or "").strip()
        if cloud["item_name"] != local_name:
            return {
                "status": "skipped",
                "reason": "line_name_mismatch",
                "plans": [],
                "warnings": warnings,
                "detail": f"line={local.line_no} local={local_name!r} cloud={cloud['item_name']!r}",
            }
        local_net = Decimal(str(local.amount_excl_tax))
        local_tax = Decimal(str(local.tax_amount))
        if cloud["amount_excl_tax"] != local_net or cloud["tax_amount"] != local_tax:
            return {
                "status": "skipped",
                "reason": "line_amount_mismatch",
                "plans": [],
                "warnings": warnings,
                "detail": f"line={local.line_no} local={local_net}/{local_tax} cloud={cloud['amount_excl_tax']}/{cloud['tax_amount']}",
            }
        warnings.extend(cloud.get("reasons") or [])
        updates: dict[str, str] = {}
        before: dict[str, str | None] = {}
        for field in TARGET_FIELDS:
            new_value = cloud["dims"].get(field)
            if new_value is None:
                continue
            old_value = getattr(local, field)
            before[field] = _plain_value(old_value)
            if not _is_empty(old_value):
                # Existing non-empty data is never overwritten.
                continue
            updates[field] = new_value
        if updates:
            plans.append(
                {
                    "line": local,
                    "line_no": local.line_no,
                    "updates": updates,
                    "before": before,
                    "after": {**before, **updates},
                }
            )
    if not plans:
        if not cloud_lines_have_dimensions(cloud_lines):
            return {"status": "skipped", "reason": "cloud_has_no_dimensions", "plans": [], "warnings": warnings}
        if warnings:
            return {"status": "skipped", "reason": "invalid_dimensions", "plans": [], "warnings": warnings}
        return {"status": "skipped", "reason": "no_missing_fields", "plans": [], "warnings": warnings}
    return {"status": "planned", "reason": None, "plans": plans, "warnings": warnings}


def load_db_snapshots(db, storage, invoice_ids: list[int], *, max_workers: int = 8) -> tuple[dict[int, list[dict]], dict]:
    """Load stored cloud snapshots for invoices; returns (canonical lines map, stats)."""
    stats = {"linked": 0, "loaded": 0, "failed": 0, "with_dimensions": 0}
    if not invoice_ids:
        return {}, stats
    links = db.execute(
        select(EvidenceLink.target_id, EvidenceFile)
        .join(EvidenceFile, EvidenceFile.id == EvidenceLink.evidence_file_id)
        .where(
            EvidenceLink.target_type == "invoice",
            EvidenceLink.relation_role == "cloud_snapshot",
            EvidenceLink.target_id.in_([str(i) for i in invoice_ids]),
        )
    ).all()
    by_invoice: dict[int, list[EvidenceFile]] = defaultdict(list)
    for target_id, ef in links:
        try:
            by_invoice[int(target_id)].append(ef)
        except (TypeError, ValueError):
            continue
    stats["linked"] = len(by_invoice)
    files = [ef for efs in by_invoice.values() for ef in efs]
    if not files:
        return {}, stats

    def _fetch(ef: EvidenceFile):
        try:
            return ef.id, json.loads(storage.get_bytes(ef.object_key, expected_sha256=ef.sha256).decode("utf-8"))
        except Exception:
            logger.warning("Failed to load cloud invoice snapshot evidence_file_id=%s key=%s", ef.id, ef.object_key, exc_info=True)
            return ef.id, None

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        payloads = dict(pool.map(_fetch, files))
    result: dict[int, list[dict]] = {}
    for invoice_id, efs in by_invoice.items():
        best: list[dict] | None = None
        for ef in efs:
            snapshot = payloads.get(ef.id)
            if not isinstance(snapshot, dict):
                stats["failed"] += 1
                continue
            stats["loaded"] += 1
            lines = [c for c in (canonical_from_snapshot_line(x) for x in snapshot.get("lines") or []) if c]
            if best is None or (not cloud_lines_have_dimensions(best) and cloud_lines_have_dimensions(lines)):
                best = lines
        if best is not None:
            result[invoice_id] = best
            if cloud_lines_have_dimensions(best):
                stats["with_dimensions"] += 1
    return result, stats


def load_source_snapshot_file(path: Path) -> tuple[dict[tuple[str, str], list[dict]], dict]:
    """Load a local Lemon source snapshot JSON (headers/entries) into canonical lines."""
    raw = path.read_bytes()
    sidecar = path.with_name(path.name + ".sha256")
    if sidecar.is_file():
        expected = sidecar.read_text(encoding="utf-8").strip().split()[0]
        if hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError("来源快照校验失败")
    snapshot = json.loads(raw.decode("utf-8"))
    result: dict[tuple[str, str], list[dict]] = defaultdict(list)
    seen_entry_ids: set[tuple[str, str, str]] = set()
    entries = 0
    for direction, data in (snapshot.get("directions") or {}).items():
        header_totals: dict[str, tuple[Decimal, Decimal]] = {}
        for h in data.get("headers") or []:
            if not isinstance(h, dict):
                continue
            h_no = str(h.get("发票号码") or "").strip()
            if not h_no or h_no in header_totals:
                continue
            try:
                header_totals[h_no] = (cii.money(h.get("合计金额")), cii.money(h.get("合计税额")))
            except AppError:
                continue
        for row in data.get("entries") or []:
            number = str(row.get("发票号码") or "").strip()
            if not number:
                continue
            entry_id = row.get("id") or row.get("entryId") or row.get("detailId") or row.get("明细ID")
            if entry_id is not None and str(entry_id).strip():
                dedup_key = (direction, number, str(entry_id).strip())
                if dedup_key in seen_entry_ids:
                    continue
                seen_entry_ids.add(dedup_key)
            canonical = canonical_from_acc_row(row)
            if canonical is None:
                continue
            entries += 1
            result[(direction, number)].append(canonical)
        for h_no, (h_net, h_tax) in header_totals.items():
            lines = result.get((direction, h_no))
            if not lines or len(lines) < 2:
                continue
            for m in range(1, len(lines) // 2 + 1):
                if len(lines) % m != 0:
                    continue
                collapsed = _collapse_repeated_cloud_block(lines, m)
                if len(collapsed) == m:
                    c_net = sum((x["amount_excl_tax"] for x in collapsed), Decimal("0"))
                    c_tax = sum((x["tax_amount"] for x in collapsed), Decimal("0"))
                    if c_net == h_net and c_tax == h_tax:
                        entries -= len(lines) - m
                        result[(direction, h_no)] = collapsed
                        break
    stats = {"path": str(path), "invoices": len(result), "entries": entries}
    return dict(result), stats


def fetch_acc_lines(db, invoices: list[Invoice]) -> tuple[dict[int, list[dict]], dict]:
    """Read-only ACC fetch for invoices, grouped by (entity, direction, period)."""
    from . import lemon_read
    from app.modules.foundation.models import Entity

    stats = {"periods_requested": 0, "periods_loaded": 0, "periods_failed": 0, "invoices_covered": 0, "errors": []}
    groups: dict[tuple[int, str, str], list[Invoice]] = defaultdict(list)
    for inv in invoices:
        groups[(inv.entity_id, inv.direction, inv.period_ym)].append(inv)
    result: dict[int, list[dict]] = {}
    for (entity_id, direction, period_ym), group in sorted(groups.items()):
        stats["periods_requested"] += 1
        entity = db.get(Entity, entity_id)
        try:
            year, month = int(period_ym[:4]), int(period_ym[5:7])
            period_id = year * 100 + month
            _headers, entries, _truncated = lemon_read.read_period_invoices(entity, direction, period_id)
            stats["periods_loaded"] += 1
        except Exception as exc:  # noqa: BLE001 - report and continue per period
            stats["periods_failed"] += 1
            stats["errors"].append({"period_ym": period_ym, "direction": direction, "error": str(exc)[:200]})
            continue
        by_number: dict[str, list[dict]] = defaultdict(list)
        for row in entries:
            number = str(row.get("发票号码") or "").strip()
            if number:
                by_number[number].append(row)
        for inv in group:
            rows = by_number.get(inv.invoice_no) or []
            issue = inv.issue_date.isoformat()
            dated = [r for r in rows if not str(r.get("开票日期") or "")[:10] or str(r.get("开票日期"))[:10] == issue]
            lines = [c for c in (canonical_from_acc_row(r) for r in dated) if c]
            if lines:
                result[inv.id] = lines
                stats["invoices_covered"] += 1
    return result, stats


def run_backfill(
    db,
    storage,
    *,
    apply: bool = False,
    entity_id: int | None = None,
    direction: str | None = None,
    invoice_no: str | None = None,
    source_snapshot: Path | None = None,
    fetch_acc: bool = False,
    skip_db_snapshots: bool = False,
    focus_invoice_no: str = "26312000008460134986",
    max_skip_examples: int = 30,
    actor_username: str = "system:cloud_invoice_line_backfill",
) -> dict:
    invoice_stmt = select(Invoice).where(Invoice.source_system == "ningmengyun_acc").order_by(Invoice.id)
    if entity_id is not None:
        invoice_stmt = invoice_stmt.where(Invoice.entity_id == entity_id)
    if direction is not None:
        invoice_stmt = invoice_stmt.where(Invoice.direction == direction)
    if invoice_no is not None:
        invoice_stmt = invoice_stmt.where(Invoice.invoice_no == invoice_no)
    invoices = list(db.scalars(invoice_stmt))
    lines_by_invoice: dict[int, list[InvoiceLine]] = defaultdict(list)
    if invoices:
        for line in db.scalars(
            select(InvoiceLine)
            .where(InvoiceLine.invoice_id.in_([inv.id for inv in invoices]))
            .order_by(InvoiceLine.invoice_id, InvoiceLine.line_no)
        ):
            lines_by_invoice[line.invoice_id].append(line)

    scanned_lines = 0
    missing_lines = 0
    needing: list[Invoice] = []
    for inv in invoices:
        inv_missing = False
        for line in lines_by_invoice.get(inv.id, []):
            scanned_lines += 1
            if any(_is_empty(getattr(line, field)) for field in TARGET_FIELDS):
                missing_lines += 1
                inv_missing = True
        if inv_missing:
            needing.append(inv)

    source_stats: dict[str, dict] = {}
    candidates: dict[int, tuple[str, list[dict]]] = {}
    fallback_no_dims: dict[int, tuple[str, list[dict]]] = {}

    def _remember(invoice_id: int, source: str, lines: list[dict]) -> None:
        if cloud_lines_have_dimensions(lines):
            if invoice_id not in candidates:
                candidates[invoice_id] = (source, lines)
        elif invoice_id not in candidates:
            # Later sources are consulted only when earlier ones had no dimensions;
            # keep the latest source for skip reporting.
            fallback_no_dims[invoice_id] = (source, lines)

    needing_ids = [inv.id for inv in needing]
    if not skip_db_snapshots and needing_ids:
        db_snapshots, db_stats = load_db_snapshots(db, storage, needing_ids)
        source_stats["db_snapshots"] = db_stats
        for invoice_id, lines in db_snapshots.items():
            _remember(invoice_id, "db_snapshot", lines)

    source_covered: set[int] = set()
    if source_snapshot is not None:
        file_lines, file_stats = load_source_snapshot_file(source_snapshot)
        source_stats["source_snapshot"] = file_stats
        covered = 0
        for inv in needing:
            raw_lines = file_lines.get((inv.direction, inv.invoice_no))
            if raw_lines:
                issue = inv.issue_date.isoformat()
                lines = [c for c in raw_lines if not c.get("issue_date") or c["issue_date"] == issue]
                if lines:
                    covered += 1
                    source_covered.add(inv.id)
                    _remember(inv.id, "source_snapshot", lines)
        file_stats["invoices_matched"] = covered

    if fetch_acc:
        unresolved = [inv for inv in needing if inv.id not in candidates and inv.id not in source_covered]
        acc_lines, acc_stats = fetch_acc_lines(db, unresolved)
        source_stats["acc_fetch"] = acc_stats
        for invoice_id, lines in acc_lines.items():
            _remember(invoice_id, "acc", lines)

    results = {
        "invoices_planned": 0,
        "lines_planned": 0,
        "fields_planned": Counter(),
        "invoices_skipped": Counter(),
        "lines_skipped": 0,
        "skip_reasons": Counter(),
        "dimension_warnings": Counter(),
        "skip_examples": [],
        "existing_preserved": 0,
        "applied_invoices": 0,
        "applied_lines": 0,
        "applied_fields": Counter(),
    }
    plans_by_invoice: dict[int, dict] = {}
    for inv in needing:
        local_lines = lines_by_invoice.get(inv.id, [])
        if inv.id in candidates:
            source, cloud_lines = candidates[inv.id]
        elif inv.id in fallback_no_dims:
            source, cloud_lines = fallback_no_dims[inv.id]
        else:
            source, cloud_lines = None, []
        if source is None:
            plan = {"status": "skipped", "reason": "no_cloud_source", "plans": [], "warnings": []}
        else:
            plan = plan_invoice_backfill(local_lines, cloud_lines)
        plan["source"] = source
        results["dimension_warnings"].update(plan.get("warnings") or [])
        if plan["status"] != "planned":
            results["invoices_skipped"][plan["reason"]] += 1
            results["skip_reasons"][plan["reason"]] += 1
            results["lines_skipped"] += len(local_lines)
            if len(results["skip_examples"]) < max_skip_examples:
                results["skip_examples"].append(
                    {
                        "invoice_id": inv.id,
                        "invoice_no": inv.invoice_no,
                        "direction": inv.direction,
                        "period_ym": inv.period_ym,
                        "reason": plan["reason"],
                        "detail": plan.get("detail"),
                        "source": source,
                    }
                )
            continue
        plans_by_invoice[inv.id] = plan
        results["invoices_planned"] += 1
        results["lines_planned"] += len(plan["plans"])
        for item in plan["plans"]:
            results["fields_planned"].update(item["updates"].keys())
            for field in TARGET_FIELDS:
                if field in item["before"] and item["before"][field] is not None and field not in item["updates"]:
                    results["existing_preserved"] += 1

    if apply and plans_by_invoice:
        for inv in needing:
            plan = plans_by_invoice.get(inv.id)
            if not plan:
                continue
            before_snapshot = []
            after_snapshot = []
            applied_any = False
            for item in plan["plans"]:
                line = item["line"]
                # Re-check emptiness right before writing; never overwrite concurrent values.
                effective = {}
                for field, new_value in item["updates"].items():
                    if _is_empty(getattr(line, field)):
                        effective[field] = new_value
                if not effective:
                    continue
                applied_any = True
                before_snapshot.append(
                    {"line_no": line.line_no, **{field: _plain_value(getattr(line, field)) for field in TARGET_FIELDS}}
                )
                for field, new_value in effective.items():
                    setattr(line, field, new_value)
                after_snapshot.append(
                    {"line_no": line.line_no, **{field: _plain_value(getattr(line, field)) for field in TARGET_FIELDS}}
                )
                results["applied_lines"] += 1
                results["applied_fields"].update(effective.keys())
            if applied_any:
                results["applied_invoices"] += 1
                write_audit_log(
                    db,
                    actor_user_id=None,
                    actor_username=actor_username,
                    action="invoice.cloud_line_dimensions_backfill",
                    resource_type="invoice",
                    resource_id=inv.id,
                    before_snapshot={"lines": before_snapshot},
                    after_snapshot={"lines": after_snapshot, "source": plan.get("source")},
                    flush=False,
                )
        db.commit()

    focus = None
    focus_inv = next((inv for inv in invoices if inv.invoice_no == focus_invoice_no), None)
    if focus_inv is not None:
        local_lines = lines_by_invoice.get(focus_inv.id, [])
        before = [
            {"line_no": line.line_no, **{field: _plain_value(getattr(line, field)) for field in TARGET_FIELDS}}
            for line in local_lines
        ]
        plan = plans_by_invoice.get(focus_inv.id)
        after = [dict(row) for row in before]
        if plan:
            by_no = {row["line_no"]: row for row in after}
            for item in plan["plans"]:
                by_no[item["line_no"]].update(item["updates"])
        elif focus_inv.id in candidates or focus_inv.id in fallback_no_dims:
            pass
        focus = {
            "invoice_id": focus_inv.id,
            "invoice_no": focus_inv.invoice_no,
            "direction": focus_inv.direction,
            "issue_date": focus_inv.issue_date.isoformat(),
            "status": plan["status"] if plan else ("already_complete" if not any(_is_empty(getattr(l, f)) for l in local_lines for f in TARGET_FIELDS) else "skipped"),
            "source": plan.get("source") if plan else (candidates.get(focus_inv.id) or fallback_no_dims.get(focus_inv.id) or (None,))[0],
            "before": before,
            "after": after,
        }

    def _serialize(value):
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, Counter):
            return dict(value)
        if isinstance(value, Path):
            return str(value)
        raise TypeError(type(value).__name__)

    summary = {
        "mode": "apply" if apply else "dry_run",
        "filters": {"entity_id": entity_id, "direction": direction, "invoice_no": invoice_no},
        "scanned": {
            "acc_invoices": len(invoices),
            "acc_lines": scanned_lines,
            "invoices_with_missing_fields": len(needing),
            "lines_with_missing_fields": missing_lines,
        },
        "sources": source_stats,
        "results": results,
        "focus_invoice": focus,
    }
    return json.loads(json.dumps(summary, ensure_ascii=False, default=_serialize))
