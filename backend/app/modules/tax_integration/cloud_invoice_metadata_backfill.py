"""Idempotent, dry-run-capable backfill for counterparty tax IDs and input VAT certification metadata.

Strictly read-only against LemonCloud ACC:
- Never writes to LemonCloud.
- Never creates new invoices, never modifies invoice amounts/dates/lines/dedup keys,
  and never overwrites immutable archived evidence_files.
- Safely backfills:
  1) Counterparty tax ID via existing `parties.tax_id` + `invoices.party_id` (skipping
     natural-person/individual invoices without a tax ID so no junk Party rows are created).
  2) Input invoice certification status & tax period via existing `invoices.tax_status`,
     `invoices.tax_cert_period_ym`, and `invoices.tax_cert_note` (supporting cross-period
     certification such as issue 2023-09 / cert 2023-10).
- Conflicts (mismatched amount/date, conflicting existing tax_id/tax_status/tax_cert_period_ym,
  or void invoices) are reported and left untouched for manual review.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
from pathlib import Path
from typing import Literal

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.cache import invalidate as invalidate_cache
from app.core.database import SessionLocal
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Entity
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import Invoice

from . import cloud_invoice_import, lemon_read
from .daily_invoice_sync import _call_with_backoff, _resolve_actor

logger = logging.getLogger(__name__)
_CN_TZ = timezone(timedelta(hours=8))
MAX_REPORT_CONFLICTS = 200
MAX_SAMPLE_CHANGES = 50


def _header_matches_local_invoice(header: dict, inv: Invoice) -> str | None:
    raw_date = str(header.get("开票日期") or "")[:10]
    if raw_date and raw_date != inv.issue_date.isoformat():
        return f"开票日期不一致（云端 {raw_date} / 本地 {inv.issue_date.isoformat()}）"
    cloud_total = cloud_invoice_import._optional_money(header.get("价税合计"))
    local_total = Decimal(str(inv.total_amount)).quantize(Decimal("0.01"))
    if cloud_total is not None and cloud_total != local_total:
        return f"价税合计不一致（云端 {cloud_total} / 本地 {local_total}）"
    return None


def enrich_invoices_from_cloud_headers(
    db: Session,
    entity: Entity,
    direction: Literal["input", "output"],
    headers: list[dict],
    actor: CurrentUser,
    *,
    dry_run: bool = True,
    party_cache: dict | None = None,
    write_audit: bool = True,
) -> dict:
    """Safely enrich existing local invoices for one direction from LemonCloud header rows."""
    by_no: dict[str, dict] = {}
    duplicate_cloud_nos: set[str] = set()
    for row in headers:
        if not isinstance(row, dict):
            continue
        no = str(row.get("发票号码") or "").strip()
        if not no:
            continue
        if no in by_no:
            duplicate_cloud_nos.add(no)
            continue
        by_no[no] = row

    numbers = sorted(by_no.keys())
    local_map: dict[str, Invoice] = {}
    if numbers:
        for inv in db.scalars(
            select(Invoice).where(
                Invoice.entity_id == entity.id,
                Invoice.direction == direction,
                Invoice.invoice_no.in_(numbers),
            )
        ):
            local_map[inv.invoice_no] = inv

    cache = party_cache if party_cache is not None else {}
    stats = {
        "direction": direction,
        "cloud_headers_total": len(by_no),
        "matched_local_invoices": 0,
        "cloud_only_skipped": 0,
        "updated_invoices": 0,
        "unchanged_invoices": 0,
        "tax_id_linked_count": 0,
        "tax_id_party_updated_count": 0,
        "parties_created_count": 0,
        "natural_person_no_tax_id_count": 0,
        "cert_updated_count": 0,
        "cross_period_cert_count": 0,
        "conflict_count": 0,
        "conflicts": [],
        "sample_changes": [],
        "any_party_mutated": False,
    }

    for no in sorted(duplicate_cloud_nos):
        stats["conflict_count"] += 1
        if len(stats["conflicts"]) < MAX_REPORT_CONFLICTS:
            stats["conflicts"].append({
                "direction": direction,
                "invoice_no": no,
                "reason": "云端列表中出现重复发票号码，已跳过元数据补齐",
            })

    for no in numbers:
        if no in duplicate_cloud_nos:
            continue
        header = by_no[no]
        inv = local_map.get(no)
        if inv is None:
            stats["cloud_only_skipped"] += 1
            continue

        stats["matched_local_invoices"] += 1
        mismatch_reason = _header_matches_local_invoice(header, inv)
        if mismatch_reason:
            stats["conflict_count"] += 1
            if len(stats["conflicts"]) < MAX_REPORT_CONFLICTS:
                stats["conflicts"].append({
                    "direction": direction,
                    "invoice_no": no,
                    "invoice_id": inv.id,
                    "reason": f"{mismatch_reason}，跳过元数据补齐",
                })
            continue

        partner = str(header.get("供应商名称" if direction == "input" else "客户名称") or "").strip() or inv.counterparty_name
        tax_id = cloud_invoice_import.extract_counterparty_tax_id(header)
        tax_cert = cloud_invoice_import.extract_input_tax_cert(
            header,
            direction,
            tax_amount=Decimal(str(inv.tax_amount)).quantize(Decimal("0.01")),
        )

        res = cloud_invoice_import.apply_cloud_invoice_metadata(
            db,
            inv,
            entity_id=entity.id,
            direction=direction,
            counterparty_name=partner,
            counterparty_tax_id=tax_id,
            tax_cert=tax_cert,
            actor=actor,
            dry_run=dry_run,
            write_audit=write_audit,
            party_cache=cache,
        )

        if res["party_action"] == "no_tax_id":
            stats["natural_person_no_tax_id_count"] += 1
        elif res["party_action"] == "created_party":
            stats["parties_created_count"] += 1
            if res["before"]["party_id"] is None:
                stats["tax_id_linked_count"] += 1
        elif res["party_action"] == "backfilled_party_tax_id":
            stats["tax_id_party_updated_count"] += 1
            if res["before"]["party_id"] is None:
                stats["tax_id_linked_count"] += 1
        elif res["party_action"] == "matched_tax_id" and res["before"]["party_id"] is None:
            stats["tax_id_linked_count"] += 1

        if res["party_mutated"]:
            stats["any_party_mutated"] = True

        if res["cert_action"] in ("updated", "updated_period"):
            stats["cert_updated_count"] += 1
            if res["cross_period"]:
                stats["cross_period_cert_count"] += 1

        if res["conflicts"]:
            for reason in res["conflicts"]:
                stats["conflict_count"] += 1
                if len(stats["conflicts"]) < MAX_REPORT_CONFLICTS:
                    stats["conflicts"].append({
                        "direction": direction,
                        "invoice_no": no,
                        "invoice_id": inv.id,
                        "reason": reason,
                    })

        if res["changed"]:
            stats["updated_invoices"] += 1
            if len(stats["sample_changes"]) < MAX_SAMPLE_CHANGES:
                stats["sample_changes"].append({
                    "direction": direction,
                    "invoice_id": inv.id,
                    "invoice_no": no,
                    "issue_date": inv.issue_date.isoformat(),
                    "period_ym": inv.period_ym,
                    "party_action": res["party_action"],
                    "cert_action": res["cert_action"],
                    "cross_period": res["cross_period"],
                    "counterparty_tax_id": tax_id,
                    "before": res["before"],
                    "after": res["after"],
                })
        else:
            stats["unchanged_invoices"] += 1

    return stats


def backfill_cloud_invoice_metadata(
    db: Session,
    entity: Entity,
    actor: CurrentUser,
    *,
    start_date: str = "2020-01-01",
    end_date: str | None = None,
    directions: tuple[Literal["input", "output"], ...] = ("input", "output"),
    dry_run: bool = True,
    headers_by_direction: dict[str, list[dict]] | None = None,
) -> dict:
    """Backfill counterparty tax IDs and input VAT certification metadata onto existing local invoices.

    Defaults to `dry_run=True` so previews never modify the database.
    """
    eff_end = end_date or datetime.now(_CN_TZ).date().isoformat()

    fetched: dict[str, list[dict]] = {}
    truncated = False
    if headers_by_direction is not None:
        for d in directions:
            fetched[d] = list(headers_by_direction.get(d) or [])
    else:
        for d in directions:
            rows, d_trunc = _call_with_backoff(
                lambda d=d: lemon_read.read_invoice_headers_by_date_range(entity, d, start_date, eff_end)
            )
            fetched[d] = rows
            truncated = truncated or bool(d_trunc)

    if not dry_run:
        db.execute(select(Entity.id).where(Entity.id == entity.id).with_for_update()).one()

    party_cache: dict = {}
    all_conflicts: list[dict] = []
    all_samples: list[dict] = []
    per_direction: dict[str, dict] = {}
    any_party_mutated = False

    totals = {
        "cloud_headers_total": 0,
        "matched_local_invoices": 0,
        "cloud_only_skipped": 0,
        "updated_invoices": 0,
        "unchanged_invoices": 0,
        "tax_id_linked_count": 0,
        "tax_id_party_updated_count": 0,
        "parties_created_count": 0,
        "natural_person_no_tax_id_count": 0,
        "cert_updated_count": 0,
        "cross_period_cert_count": 0,
        "conflict_count": 0,
    }

    for d in directions:
        res = enrich_invoices_from_cloud_headers(
            db,
            entity,
            d,
            fetched.get(d, []),
            actor,
            dry_run=dry_run,
            party_cache=party_cache,
            write_audit=True,
        )
        for key in totals:
            totals[key] += int(res[key])
        any_party_mutated = any_party_mutated or bool(res["any_party_mutated"])
        if len(all_conflicts) < MAX_REPORT_CONFLICTS:
            all_conflicts.extend(res["conflicts"][: MAX_REPORT_CONFLICTS - len(all_conflicts)])
        if len(all_samples) < MAX_SAMPLE_CHANGES:
            all_samples.extend(res["sample_changes"][: MAX_SAMPLE_CHANGES - len(all_samples)])
        per_direction[d] = {
            k: res[k]
            for k in (
                "cloud_headers_total",
                "matched_local_invoices",
                "cloud_only_skipped",
                "updated_invoices",
                "unchanged_invoices",
                "tax_id_linked_count",
                "tax_id_party_updated_count",
                "parties_created_count",
                "natural_person_no_tax_id_count",
                "cert_updated_count",
                "cross_period_cert_count",
                "conflict_count",
            )
        }

    summary = {
        "entity_id": entity.id,
        "entity_name": entity.name,
        "dry_run": dry_run,
        "start_date": start_date,
        "end_date": eff_end,
        "directions": list(directions),
        "truncated": truncated,
        **totals,
        "by_direction": per_direction,
        "conflicts": all_conflicts,
        "sample_changes": all_samples,
    }

    if not dry_run:
        if totals["updated_invoices"] > 0 or any_party_mutated:
            write_audit_log(
                db,
                actor_user_id=getattr(actor, "id", None),
                actor_username=getattr(actor, "username", "system"),
                action="tax.lemon_invoice.metadata_backfill",
                resource_type="entity",
                resource_id=entity.id,
                after_snapshot={
                    "start_date": start_date,
                    "end_date": eff_end,
                    "directions": list(directions),
                    "truncated": truncated,
                    **totals,
                },
                ip_address=getattr(actor, "ip_address", None),
            )
        db.commit()
        if any_party_mutated:
            invalidate_cache("foundation:parties")

    return summary


def _load_snapshot_headers(snapshot_path: Path) -> dict[str, list[dict]]:
    raw = json.loads(snapshot_path.read_text(encoding="utf-8"))
    directions_obj = raw.get("directions") if isinstance(raw, dict) else None
    if not isinstance(directions_obj, dict):
        raise ValueError("快照文件缺少 directions 对象")
    out: dict[str, list[dict]] = {}
    for d in ("input", "output"):
        node = directions_obj.get(d)
        if isinstance(node, list):
            out[d] = node
        elif isinstance(node, dict) and isinstance(node.get("headers"), list):
            out[d] = node["headers"]
        else:
            out[d] = []
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Idempotent LemonCloud metadata backfill (counterparty tax ID & input VAT certification). Defaults to --dry-run."
    )
    parser.add_argument("--entity-id", type=int, default=1)
    parser.add_argument("--start-date", type=str, default="2020-01-01")
    parser.add_argument("--end-date", type=str, default=None)
    parser.add_argument("--direction", choices=("both", "input", "output"), default="both")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit metadata updates to the local database (default is read-only dry-run)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying the database (default behavior unless --apply is passed)",
    )
    parser.add_argument(
        "--snapshot-file",
        type=Path,
        default=None,
        help="Optional local read-only snapshot JSON file instead of querying LemonCloud live",
    )
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Output only aggregate counts without per-invoice names, numbers, or tax IDs (safe for CI logs)",
    )
    parser.add_argument("--actor-username", type=str, default=None)
    args = parser.parse_args()

    if args.apply and args.dry_run:
        raise SystemExit("不能同时指定 --apply 和 --dry-run")
    dry_run = not args.apply
    directions: tuple[Literal["input", "output"], ...] = (
        ("input", "output") if args.direction == "both" else (args.direction,)
    )
    headers_override = _load_snapshot_headers(args.snapshot_file) if args.snapshot_file else None

    db = SessionLocal()
    try:
        if dry_run:
            db.execute(text("SET TRANSACTION READ ONLY"))
        entity = db.get(Entity, args.entity_id)
        if not entity:
            raise RuntimeError(f"Entity {args.entity_id} not found")
        actor = _resolve_actor(db, args.actor_username)
        result = backfill_cloud_invoice_metadata(
            db,
            entity,
            actor,
            start_date=args.start_date,
            end_date=args.end_date,
            directions=directions,
            dry_run=dry_run,
            headers_by_direction=headers_override,
        )
        if args.summary_only:
            output = {
                k: v
                for k, v in result.items()
                if k not in ("entity_name", "conflicts", "sample_changes")
            }
        else:
            output = result
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 1 if result["truncated"] and not dry_run else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
