"""Scheduled & on-demand read-only Lemon Cloud batch invoice sync.

Strictly complies with docs/business-rules/lemon-finance-integration.md:
- Read-only against Lemon Cloud (never writes to Lemon Cloud).
- Only imports verified 'new' invoices; duplicates are skipped, mismatch/review
  items are left untouched for manual verification.
- Gentle serial pacing with backoff to avoid rate-limit bursts.
"""
from __future__ import annotations

import argparse
import calendar
from datetime import date, datetime, timedelta, timezone
import json
import logging
import time
from typing import Callable, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.errors import AppError
from app.core.storage import StorageBackend, get_storage_backend
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Entity, Role, User, UserRole
from app.modules.foundation.service import get_user_roles, write_audit_log

from . import cloud_invoice_import, lemon_read
from .models import TaxSyncJob

logger = logging.getLogger(__name__)


def _call_with_backoff(fn, *, retries: int = 2, base_delay: float = 2.0):
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return fn()
        except AppError as exc:
            last_exc = exc
            # Only retry transient provider/network failures (503/502/429).
            if exc.status_code not in (429, 502, 503, 504) or attempt >= retries:
                raise
            wait = base_delay * (2**attempt)
            logger.warning("Lemon sync transient error (%s), retrying in %.1fs...", exc.code, wait)
            time.sleep(wait)
    assert last_exc is not None
    raise last_exc


_CN_TZ = timezone(timedelta(hours=8))
MAX_ATTENTION_ITEMS = 200


def _merge_max_date(current: str | None, candidate: str | None) -> str | None:
    cand = (candidate or "").strip()[:10]
    if len(cand) != 10:
        return current
    if current is None or cand > current:
        return cand
    return current


def _valid_ym(value: str | None) -> tuple[int, int] | None:
    text = (value or "").strip()[:7]
    if len(text) != 7 or text[4] != "-":
        return None
    try:
        y, m = int(text[:4]), int(text[5:7])
    except ValueError:
        return None
    if 2000 <= y <= 2100 and 1 <= m <= 12:
        return y, m
    return None


def _period_ym(period: dict) -> str:
    return f"{int(period.get('year') or 0):04d}-{int(period.get('month') or 0):02d}"


def _next_ym(year: int, month: int) -> tuple[int, int]:
    return (year + 1, 1) if month >= 12 else (year, month + 1)


def extend_with_calendar_months_through_today(
    periods: list[dict],
    *,
    today: date | None = None,
    through_ym: str | None = None,
) -> list[dict]:
    """Append virtual calendar months up to Beijing today so invoices issued in
    not-yet-opened LemonCloud accounting periods (e.g. Nov/Dec when ledger is at Oct)
    are never invisible to invoice sync.
    """
    now_d = today or datetime.now(_CN_TZ).date()
    today_ym = f"{now_d.year:04d}-{now_d.month:02d}"
    ny, nm = _next_ym(now_d.year, now_d.month)
    max_allowed_ym = f"{ny:04d}-{nm:02d}"
    ceiling_ym = today_ym
    if through_ym and through_ym > ceiling_ym:
        ceiling_ym = min(through_ym, max_allowed_ym)

    ordered = sorted(
        periods,
        key=lambda p: (int(p.get("year") or 0), int(p.get("month") or 0), int(p.get("id") or 0)),
    )
    existing_yms = {_period_ym(p) for p in ordered}
    if ordered:
        cur_y, cur_m = int(ordered[-1]["year"]), int(ordered[-1]["month"])
        cur_y, cur_m = _next_ym(cur_y, cur_m)
    else:
        cur_y, cur_m = now_d.year, 1

    result = list(ordered)
    while f"{cur_y:04d}-{cur_m:02d}" <= ceiling_ym:
        ym = f"{cur_y:04d}-{cur_m:02d}"
        if ym not in existing_yms:
            result.append({"id": cur_y * 100 + cur_m, "year": cur_y, "month": cur_m, "virtual": True})
            existing_yms.add(ym)
        cur_y, cur_m = _next_ym(cur_y, cur_m)
    return result


def _group_contiguous_periods(periods: list[dict], *, max_span: int = 24) -> list[list[dict]]:
    """Group sorted periods into contiguous calendar-month spans of at most `max_span` months."""
    spans: list[list[dict]] = []
    current: list[dict] = []
    for p in periods:
        y, m = int(p["year"]), int(p["month"])
        if not current:
            current = [p]
            continue
        py, pm = int(current[-1]["year"]), int(current[-1]["month"])
        ey, em = _next_ym(py, pm)
        if (y, m) == (ey, em) and len(current) < max_span:
            current.append(p)
        else:
            spans.append(current)
            current = [p]
    if current:
        spans.append(current)
    return spans


def _is_period_clipped_by_dates(ym: str, start_date: str | None, end_date: str | None) -> bool:
    if not start_date and not end_date:
        return False
    year_s, month_s = ym.split("-")
    last_day_num = calendar.monthrange(int(year_s), int(month_s))[1]
    first_day = f"{ym}-01"
    last_day = f"{ym}-{last_day_num:02d}"
    return bool((start_date and start_date > first_day) or (end_date and end_date < last_day))


def _filter_preview_by_dates(preview: dict, start_date: str | None, end_date: str | None) -> dict:
    if not start_date and not end_date:
        return preview
    filtered_items: list[dict] = []
    counts = {"total": 0, "new": 0, "duplicate": 0, "mismatch": 0, "review": 0}
    for it in preview.get("items", []):
        d = str(it.get("issue_date") or "")[:10]
        cls = str(it.get("classification") or "")
        if d:
            if (start_date and d < start_date) or (end_date and d > end_date):
                continue
        elif cls != "review":
            continue
        filtered_items.append(it)
        counts["total"] += 1
        if cls in counts:
            counts[cls] += 1
    return {
        **preview,
        "summary": counts,
        "items": filtered_items,
    }


def select_target_periods(
    periods: list[dict],
    *,
    months: int = 2,
    start_ym: str | None = None,
    end_ym: str | None = None,
    after_ym: str | None = None,
    synced_yms: set[str] | None = None,
    recheck_recent: int = 2,
    max_periods: int | None = None,
    oldest_first_cap: bool = False,
) -> tuple[list[dict], int]:
    """Select target periods sorted oldest-first.

    - When `end_ym` or `start_ym` is provided: filters by [start_ym, end_ym].
      If `start_ym` is omitted and `synced_yms` is provided, skips already-synced
      historical periods while always re-checking the latest `recheck_recent` periods <= end_ym.
    - When `months <= 0`: selects all periods (optionally skipping `synced_yms`
      except the latest `recheck_recent` periods).
    - When `after_ym` is provided: filters strictly to periods with `ym > after_ym`
      for cursor-based batched pagination.
    Returns `(selected_periods, remaining_skipped_by_cap)`.
    """
    ordered = sorted(
        periods,
        key=lambda p: (int(p.get("year") or 0), int(p.get("month") or 0), int(p.get("id") or 0)),
    )
    if start_ym or end_ym:
        filtered = [
            p for p in ordered
            if (not start_ym or _period_ym(p) >= start_ym)
            and (not end_ym or _period_ym(p) <= end_ym)
        ]
        if not start_ym and synced_yms:
            always_recheck = {_period_ym(p) for p in filtered[-recheck_recent:]} if recheck_recent > 0 else set()
            filtered = [
                p for p in filtered
                if _period_ym(p) in always_recheck or _period_ym(p) not in synced_yms
            ]
    elif months <= 0:
        filtered = list(ordered)
        if synced_yms:
            always_recheck = {_period_ym(p) for p in filtered[-recheck_recent:]} if recheck_recent > 0 else set()
            filtered = [
                p for p in filtered
                if _period_ym(p) in always_recheck or _period_ym(p) not in synced_yms
            ]
    else:
        filtered = ordered[-months:]

    if after_ym:
        filtered = [p for p in filtered if _period_ym(p) > after_ym]

    remaining = 0
    if max_periods and max_periods > 0 and len(filtered) > max_periods:
        remaining = len(filtered) - max_periods
        filtered = filtered[:max_periods] if oldest_first_cap else filtered[-max_periods:]
    return filtered, remaining


def _truncated_attempts(db: Session | None, entity_id: int, ym: str, direction: str) -> int:
    """Count earlier runs that could not read this period in full."""
    if db is None:
        return 0
    return int(db.scalar(
        select(func.count()).select_from(TaxSyncJob).where(
            TaxSyncJob.entity_id == entity_id,
            TaxSyncJob.period_ym == ym,
            TaxSyncJob.direction == direction,
            TaxSyncJob.status == "truncated",
        )
    ) or 0)


def sync_recent_periods(
    db: Session,
    storage: StorageBackend,
    entity: Entity,
    actor: CurrentUser,
    *,
    months: int = 2,
    start_ym: str | None = None,
    end_ym: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    after_ym: str | None = None,
    skip_synced: bool = False,
    recheck_recent: int = 2,
    max_periods: int | None = None,
    oldest_first_cap: bool = False,
    directions: tuple[Literal["input", "output"], ...] = ("input", "output"),
    delay_seconds: float = 0.6,
    dry_run: bool = False,
    trigger: str = "scheduled",
    include_unopened_months: bool = True,
    use_bulk_range_read: bool = False,
    entry_lookback_days: int = 0,
    check_uncredited: bool = False,
    progress_callback: Callable[[str], None] | None = None,
) -> dict:
    """Sync verified new invoices across latest `months`, date/month range, or all periods."""
    if progress_callback:
        progress_callback("正在读取柠檬云会计期间列表...")
    all_periods = _call_with_backoff(lambda: lemon_read.read_finance(entity))
    eff_start_ym = start_ym or (start_date[:7] if start_date else None)
    eff_end_ym = end_ym or (end_date[:7] if end_date else None)
    has_exact_dates = bool(start_date or end_date)
    now_d = datetime.now(_CN_TZ).date()

    if include_unopened_months and all_periods:
        ordered_all = extend_with_calendar_months_through_today(all_periods, today=now_d, through_ym=eff_end_ym)
    else:
        ordered_all = sorted(
            all_periods,
            key=lambda p: (int(p.get("year") or 0), int(p.get("month") or 0), int(p.get("id") or 0)),
        )
    latest_cloud_ym = _period_ym(ordered_all[-1]) if ordered_all else None
    latest_cloud_issue_date: str | None = None
    latest_cloud_entry_date: str | None = None
    late_entry_backfill_yms: list[str] = []
    late_entry_truncated = False
    late_entry_truncated_directions: list[str] = []
    uncredited_input_count: int | None = None

    synced_yms: set[str] | None = None
    if (((eff_end_ym and not eff_start_ym and not has_exact_dates) or (months <= 0 and skip_synced)) and db is not None):
        # Consider a period already synced only when every requested direction's latest
        # effective job status is "completed". Any newer needs_review / partial /
        # truncated / failed / manual_required status supersedes an earlier completion
        # so unresolved items keep being re-checked automatically.
        job_rows = db.execute(
            select(TaxSyncJob.period_ym, TaxSyncJob.direction, TaxSyncJob.status)
            .where(
                TaxSyncJob.entity_id == entity.id,
                TaxSyncJob.direction.in_(directions),
                TaxSyncJob.status.notin_(("dry_run", "mock_completed")),
            )
            .order_by(TaxSyncJob.id.asc())
        ).all()
        latest_status: dict[tuple[str, str], str] = {}
        ever_completed: set[tuple[str, str]] = set()
        for row in job_rows:
            if len(row) >= 3:
                ym_val, dir_val, st_val = row[0], row[1], row[2]
            else:
                # Backward compatibility for lightweight test stubs returning (period_ym, direction).
                ym_val, dir_val, st_val = row[0], row[1], "completed"
            if st_val == "completed":
                ever_completed.add((ym_val, dir_val))
                latest_status[(ym_val, dir_val)] = st_val
            elif st_val == "range_completed":
                if (ym_val, dir_val) not in ever_completed:
                    latest_status[(ym_val, dir_val)] = st_val
            else:
                latest_status[(ym_val, dir_val)] = st_val
        by_ym: dict[str, set[str]] = {}
        for (ym_val, dir_val), st_val in latest_status.items():
            if st_val == "completed":
                by_ym.setdefault(ym_val, set()).add(dir_val)
        needed = set(directions)
        synced_yms = {ym_val for ym_val, dirs in by_ym.items() if needed.issubset(dirs)}

        # Self-healing baseline guard: if local invoices were cleared/reset (0 cloud-synced
        # invoices for a requested direction) while stale TaxSyncJob 'completed' marks remained,
        # automatically drop those stale marks so this run performs a full first-time backfill.
        if synced_yms and hasattr(db, "scalar"):
            from app.modules.treasury.models import Invoice

            for d in directions:
                local_cnt = int(
                    db.scalar(
                        select(func.count()).select_from(Invoice).where(
                            Invoice.entity_id == entity.id,
                            Invoice.direction == d,
                            Invoice.source_system == "ningmengyun_acc",
                        )
                    )
                    or 0
                )
                if local_cnt == 0 and any(dir_val == d for _, dir_val in ever_completed):
                    logger.info(
                        "Entity %s has 0 local ningmengyun_acc %s invoices despite prior sync marks; forcing full baseline backfill",
                        entity.id,
                        d,
                    )
                    synced_yms = set()
                    break

    # Late-entry backfill discovery: find invoices recently entered/collected into LemonCloud
    # whose issue date falls in an older, already-completed accounting month so incremental
    # sync never silently misses cross-month late collections.
    if (
        entry_lookback_days > 0
        and skip_synced
        and not has_exact_dates
        and not eff_start_ym
        and not eff_end_ym
        and hasattr(lemon_read, "read_recently_entered_invoice_headers")
    ):
        entry_start = (now_d - timedelta(days=entry_lookback_days)).isoformat()
        entry_end = now_d.isoformat()
        issue_end = (now_d + timedelta(days=31)).isoformat()
        if progress_callback:
            progress_callback(f"正在按录入日期补扫近 {entry_lookback_days} 天新增入池发票...")
        discovered_yms: set[str] = set()
        for d in directions:
            try:
                recent_headers, recent_truncated = _call_with_backoff(
                    lambda d=d: lemon_read.read_recently_entered_invoice_headers(
                        entity,
                        d,
                        entry_start,
                        entry_end,
                        issue_end_date=issue_end,
                    )
                )
            except Exception as exc:
                logger.warning("Late-entry lookback scan failed for %s (%s); continuing with standard periods", d, exc)
                continue
            if recent_truncated:
                late_entry_truncated = True
                late_entry_truncated_directions.append(d)
                logger.warning(
                    "Late-entry lookback scan truncated for %s (%s..%s); older late-collected invoices may require range or force_all sync",
                    d,
                    entry_start,
                    entry_end,
                )
            for h in recent_headers:
                if not isinstance(h, dict):
                    continue
                issue_d = str(h.get("开票日期") or "")[:10]
                entry_d = str(h.get("录入日期") or h.get("entryDate") or "")[:10]
                latest_cloud_issue_date = _merge_max_date(latest_cloud_issue_date, issue_d)
                latest_cloud_entry_date = _merge_max_date(latest_cloud_entry_date, entry_d)
                parsed_ym = _valid_ym(issue_d)
                if parsed_ym:
                    discovered_yms.add(f"{parsed_ym[0]:04d}-{parsed_ym[1]:02d}")
        if discovered_yms:
            existing_yms = {_period_ym(p) for p in ordered_all}
            added_virtual = False
            for ym_s in sorted(discovered_yms):
                if ym_s not in existing_yms:
                    parsed_ym = _valid_ym(ym_s)
                    if parsed_ym:
                        ordered_all.append(
                            {"id": parsed_ym[0] * 100 + parsed_ym[1], "year": parsed_ym[0], "month": parsed_ym[1], "virtual": True}
                        )
                        existing_yms.add(ym_s)
                        added_virtual = True
            if added_virtual:
                ordered_all.sort(key=lambda p: (int(p.get("year") or 0), int(p.get("month") or 0), int(p.get("id") or 0)))
                latest_cloud_ym = _period_ym(ordered_all[-1]) if ordered_all else latest_cloud_ym
            if synced_yms:
                recheck_set = {_period_ym(p) for p in ordered_all[-recheck_recent:]} if recheck_recent > 0 else set()
                pulled_back = sorted(ym_s for ym_s in discovered_yms if ym_s in synced_yms and ym_s not in recheck_set)
                if pulled_back:
                    late_entry_backfill_yms = pulled_back
                    synced_yms = synced_yms - set(pulled_back)
                    logger.info(
                        "Late-entry lookback pulled %s back into incremental sync for entity %s",
                        pulled_back,
                        entity.id,
                    )

    if check_uncredited and "input" in directions and hasattr(lemon_read, "count_uncredited_purchase_invoices"):
        try:
            uncredited_input_count = _call_with_backoff(
                lambda: lemon_read.count_uncredited_purchase_invoices(entity, "2020-01-01", now_d.isoformat())
            )
            if uncredited_input_count:
                logger.warning(
                    "Entity %s has %s purchase invoice(s) parked in LemonCloud uncredited (暂不入账) pool",
                    entity.id,
                    uncredited_input_count,
                )
        except Exception as exc:
            logger.warning("Failed to count LemonCloud uncredited purchase invoices (%s); continuing", exc)

    targets, remaining_periods = select_target_periods(
        ordered_all,
        months=months,
        start_ym=eff_start_ym,
        end_ym=eff_end_ym,
        after_ym=after_ym,
        synced_yms=synced_yms,
        recheck_recent=recheck_recent,
        max_periods=max_periods,
        oldest_first_cap=oldest_first_cap,
    )
    next_after_ym = _period_ym(targets[-1]) if targets else after_ym

    attention_items: list[dict] = []
    attention_total = 0
    summary = {
        "entity_id": entity.id,
        "entity_name": entity.name,
        "trigger": trigger,
        "dry_run": dry_run,
        "latest_cloud_period_ym": latest_cloud_ym,
        "latest_cloud_issue_date": latest_cloud_issue_date,
        "latest_cloud_entry_date": latest_cloud_entry_date,
        "late_entry_backfill_yms": late_entry_backfill_yms,
        "late_entry_truncated": late_entry_truncated,
        "late_entry_truncated_directions": late_entry_truncated_directions,
        "uncredited_input_count": uncredited_input_count,
        "total_cloud_periods": len(ordered_all),
        "next_after_ym": next_after_ym,
        "periods_checked": len(targets),
        "remaining_periods": remaining_periods,
        "imported_count": 0,
        "duplicate_count": 0,
        "metadata_updated_count": 0,
        "mismatch_count": 0,
        "review_count": 0,
        "failed_count": 0,
        "failed_periods": 0,
        "truncated_periods": 0,
        "manual_periods": 0,
        "needs_review_periods": 0,
        "attention_total": 0,
        "attention_truncated": False,
        "attention_items": attention_items,
        "details": [],
    }

    retry_limit = get_settings().lemonclaw_truncated_retry_limit

    bulk_previews: dict[tuple[str, str], dict] = {}
    if use_bulk_range_read and targets and hasattr(cloud_invoice_import, "preview_periods_bulk"):
        for direction in directions:
            dir_cn = "进项" if direction == "input" else "销项"
            eligible = [
                p for p in targets if _truncated_attempts(db, entity.id, _period_ym(p), direction) < retry_limit
            ]
            for span in _group_contiguous_periods(eligible, max_span=24):
                s_ym, e_ym = _period_ym(span[0]), _period_ym(span[-1])
                if progress_callback:
                    progress_callback(f"正在从柠檬云批量读取{dir_cn}发票池（{s_ym} ~ {e_ym}）...")
                try:
                    span_map = _call_with_backoff(
                        lambda d=direction, sp=span: cloud_invoice_import.preview_periods_bulk(db, entity, d, sp)
                    )
                except Exception as exc:
                    logger.warning("Bulk range invoice read failed for %s %s..%s (%s); falling back to per-period", direction, s_ym, e_ym, exc)
                    span_map = None
                if span_map is not None:
                    for ym_k, prev_v in span_map.items():
                        bulk_previews[(direction, ym_k)] = prev_v

    for idx, period in enumerate(targets):
        pid = int(period["id"])
        ym = f"{int(period['year']):04d}-{int(period['month']):02d}"
        for direction in directions:
            prior_truncations = _truncated_attempts(db, entity.id, ym, direction)
            if prior_truncations >= retry_limit:
                # Retrying a period the provider cannot serve in full only keeps
                # the scheduled job red forever. Escalate it to a human instead.
                logger.error(
                    "Lemon sync escalated for %s %s: %s truncated attempts; manual completion required",
                    ym, direction, prior_truncations)
                if not dry_run:
                    db.add(
                        TaxSyncJob(
                            entity_id=entity.id,
                            period_ym=ym,
                            direction=direction,
                            status="manual_required",
                            triggered_by=actor.id,
                        )
                    )
                    db.commit()
                summary["manual_periods"] += 1
                summary["details"].append(
                    {
                        "period_id": pid,
                        "period_ym": ym,
                        "direction": direction,
                        "status": "manual_required",
                        "prior_truncated_attempts": prior_truncations,
                    }
                )
                continue
            cached_preview = bulk_previews.get((direction, ym))
            if cached_preview is None and (idx > 0 or direction != directions[0]) and delay_seconds > 0:
                time.sleep(delay_seconds)
            try:
                if progress_callback:
                    dir_cn = "进项" if direction == "input" else "销项"
                    progress_callback(
                        f"正在核对 {ym} {dir_cn}（{idx + 1}/{len(targets)} 期）· 已新增 {summary['imported_count']} 张，跳过重复 {summary['duplicate_count']} 张"
                    )
                raw_preview = (
                    cached_preview
                    if cached_preview is not None
                    else _call_with_backoff(
                        lambda d=direction, p=pid: cloud_invoice_import.preview_period(db, entity, d, p)
                    )
                )
                preview = _filter_preview_by_dates(raw_preview, start_date, end_date)
                latest_cloud_issue_date = _merge_max_date(latest_cloud_issue_date, preview.get("latest_issue_date"))
                latest_cloud_entry_date = _merge_max_date(latest_cloud_entry_date, preview.get("latest_entry_date"))
                for it in preview.get("items", []):
                    latest_cloud_issue_date = _merge_max_date(latest_cloud_issue_date, it.get("issue_date"))
                    if it.get("classification") in ("review", "mismatch"):
                        attention_total += 1
                        if len(attention_items) < MAX_ATTENTION_ITEMS:
                            attention_items.append(
                                {
                                    "direction": direction,
                                    "period_ym": ym,
                                    "invoice_no": str(it.get("invoice_no") or ""),
                                    "issue_date": str(it.get("issue_date") or ""),
                                    "counterparty_name": str(it.get("counterparty_name") or ""),
                                    "cloud_total": str(it.get("cloud_total") or ""),
                                    "cloud_status": str(it.get("cloud_status") or ""),
                                    "classification": str(it.get("classification") or ""),
                                    "reason": str(it.get("reason") or ""),
                                    "existing_id": it.get("existing_id"),
                                }
                            )
                counts = preview["summary"]
                new_items = [
                    {"number": it["invoice_no"], "digest": it["digest"]}
                    for it in preview["items"]
                    if it.get("classification") == "new" and it.get("digest")
                ]
                imported_n = 0
                skipped_n = int(counts.get("duplicate", 0))
                failed_n = 0
                metadata_updated_n = 0
                if not dry_run and new_items:
                    for offset in range(0, len(new_items), 200):
                        chunk = new_items[offset : offset + 200]
                        res = cloud_invoice_import.confirm_batch(
                            db,
                            storage,
                            entity,
                            direction,
                            pid,
                            chunk,
                            actor,
                            preloaded_preview=preview,
                        )
                        imported_n += int(res["imported_count"])
                        skipped_n += int(res["skipped_duplicate_count"])
                        failed_n += int(res["failed_count"])
                elif dry_run:
                    imported_n = len(new_items)

                dup_patches = [
                    it["_metadata_patch"]
                    for it in preview.get("items", [])
                    if it.get("classification") == "duplicate" and isinstance(it.get("_metadata_patch"), dict)
                ]
                if dup_patches and db is not None and hasattr(db, "get"):
                    from app.core.cache import invalidate as invalidate_cache
                    from app.modules.treasury.models import Invoice

                    party_cache: dict = {}
                    any_party_mutated = False
                    for patch in dup_patches:
                        existing_inv = db.get(Invoice, patch["existing_id"])
                        if existing_inv is None:
                            continue
                        meta_res = cloud_invoice_import.apply_cloud_invoice_metadata(
                            db,
                            existing_inv,
                            entity_id=entity.id,
                            direction=direction,
                            counterparty_name=patch["counterparty_name"],
                            counterparty_tax_id=patch.get("counterparty_tax_id"),
                            tax_cert=patch.get("tax_cert"),
                            actor=actor,
                            dry_run=dry_run,
                            write_audit=True,
                            party_cache=party_cache,
                        )
                        if meta_res["changed"]:
                            metadata_updated_n += 1
                        if meta_res["party_mutated"]:
                            any_party_mutated = True
                    if not dry_run and (metadata_updated_n > 0 or any_party_mutated):
                        db.commit()
                        if any_party_mutated:
                            invalidate_cache("foundation:parties")

                review_n = int(counts.get("review", 0))
                mismatch_n = int(counts.get("mismatch", 0))
                clipped = _is_period_clipped_by_dates(ym, start_date, end_date)
                if dry_run:
                    status = "dry_run"
                elif failed_n > 0:
                    status = "partial"
                elif review_n > 0 or mismatch_n > 0:
                    # Keep periods with unresolved review/mismatch items out of
                    # "completed" so incremental sync keeps re-checking them
                    # even after they age past `recheck_recent` months.
                    status = "needs_review"
                    summary["needs_review_periods"] += 1
                elif clipped:
                    # Do not mark a date-clipped month as full "completed", so future
                    # incremental runs still sweep the remaining days of this month.
                    status = "range_completed"
                else:
                    status = "completed"
                truncated = bool(preview.get("truncated"))
                if truncated:
                    # The provider page cap was hit, so part of the period was
                    # never read. Never record it as completed: the next run
                    # must retry it instead of treating it as already synced.
                    if status == "needs_review":
                        summary["needs_review_periods"] -= 1
                    status = "dry_run" if dry_run else "truncated"
                    summary["truncated_periods"] += 1
                    logger.warning(
                        "Lemon sync truncated for %s %s: cloud rows exceed the page cap; "
                        "period left incomplete for a later retry", ym, direction)
                if not dry_run:
                    db.add(
                        TaxSyncJob(
                            entity_id=entity.id,
                            period_ym=ym,
                            direction=direction,
                            status=status,
                            triggered_by=actor.id,
                        )
                    )
                    db.commit()

                summary["imported_count"] += imported_n
                summary["duplicate_count"] += skipped_n
                summary["metadata_updated_count"] += metadata_updated_n
                summary["mismatch_count"] += int(counts.get("mismatch", 0))
                summary["review_count"] += int(counts.get("review", 0))
                summary["failed_count"] += failed_n
                summary["details"].append(
                    {
                        "period_id": pid,
                        "period_ym": ym,
                        "direction": direction,
                        "status": status,
                        "cloud_total": int(counts.get("total", 0)),
                        "new_candidates": len(new_items),
                        "imported": imported_n,
                        "duplicate": skipped_n,
                        "metadata_updated": metadata_updated_n,
                        "mismatch": int(counts.get("mismatch", 0)),
                        "review": int(counts.get("review", 0)),
                        "failed": failed_n,
                        "truncated": truncated,
                    }
                )
            except Exception as exc:
                db.rollback()
                logger.warning("Daily sync failed for %s %s: %s", ym, direction, exc)
                if not dry_run:
                    db.add(
                        TaxSyncJob(
                            entity_id=entity.id,
                            period_ym=ym,
                            direction=direction,
                            status="failed",
                            triggered_by=actor.id,
                        )
                    )
                    db.commit()
                summary["failed_periods"] += 1
                summary["details"].append(
                    {
                        "period_id": pid,
                        "period_ym": ym,
                        "direction": direction,
                        "status": "failed",
                        "error": str(exc)[:300],
                    }
                )

    # Cross-period certification sweep: discover input invoices issued in older months
    # that were recently certified in a later tax period (taxStartDate..taxEndDate).
    if (
        "input" in directions
        and entry_lookback_days > 0
        and skip_synced
        and not has_exact_dates
        and not eff_start_ym
        and not eff_end_ym
        and ordered_all
        and db is not None
        and hasattr(db, "scalars")
        and hasattr(lemon_read, "read_purchase_headers_by_tax_period")
    ):
        sweep_window = ordered_all[-max(1, recheck_recent):]
        tax_start_ym = _period_ym(sweep_window[0])
        tax_end_ym = _period_ym(sweep_window[-1])
        try:
            cert_headers, _ = _call_with_backoff(
                lambda: lemon_read.read_purchase_headers_by_tax_period(entity, tax_start_ym, tax_end_ym)
            )
            if cert_headers:
                from app.core.cache import invalidate as invalidate_cache
                from .cloud_invoice_metadata_backfill import enrich_invoices_from_cloud_headers

                sweep_res = enrich_invoices_from_cloud_headers(
                    db,
                    entity,
                    "input",
                    cert_headers,
                    actor,
                    dry_run=dry_run,
                    write_audit=True,
                )
                summary["metadata_updated_count"] += int(sweep_res["updated_invoices"])
                if not dry_run and (sweep_res["updated_invoices"] > 0 or sweep_res["any_party_mutated"]):
                    db.commit()
                    if sweep_res["any_party_mutated"]:
                        invalidate_cache("foundation:parties")
        except Exception as exc:
            db.rollback()
            logger.warning("Cross-period tax cert sweep failed (%s); continuing", exc)

    summary["latest_cloud_issue_date"] = latest_cloud_issue_date
    summary["latest_cloud_entry_date"] = latest_cloud_entry_date
    summary["attention_total"] = attention_total
    summary["attention_truncated"] = attention_total > len(attention_items)

    if not dry_run:
        write_audit_log(
            db,
            actor_user_id=actor.id,
            actor_username=actor.username,
            action="tax.lemon_invoice.daily_sync",
            resource_type="entity",
            resource_id=entity.id,
            after_snapshot={
                "trigger": trigger,
                "months": months,
                "imported_count": summary["imported_count"],
                "duplicate_count": summary["duplicate_count"],
                "metadata_updated_count": summary["metadata_updated_count"],
                "mismatch_count": summary["mismatch_count"],
                "review_count": summary["review_count"],
                "failed_count": summary["failed_count"],
                "failed_periods": summary["failed_periods"],
                "truncated_periods": summary["truncated_periods"],
                "manual_periods": summary["manual_periods"],
                "needs_review_periods": summary["needs_review_periods"],
                "latest_cloud_period_ym": summary["latest_cloud_period_ym"],
                "latest_cloud_issue_date": summary["latest_cloud_issue_date"],
                "latest_cloud_entry_date": summary["latest_cloud_entry_date"],
                "late_entry_backfill_yms": summary["late_entry_backfill_yms"],
                "late_entry_truncated": summary["late_entry_truncated"],
                "late_entry_truncated_directions": summary["late_entry_truncated_directions"],
                "uncredited_input_count": summary["uncredited_input_count"],
                "attention_total": summary["attention_total"],
                "attention_truncated": summary["attention_truncated"],
                "attention_items": attention_items,
            },
            ip_address=actor.ip_address,
        )
        db.commit()

    return summary


def _resolve_actor(db: Session, username: str | None = None) -> CurrentUser:
    """Attribute the scheduled import to a real, active owner account.

    The job writes invoices and audit records, so it must never borrow the
    identity of an arbitrary user or claim roles it does not hold.
    """
    stmt = (
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(User.is_active.is_(True), Role.code == "owner")
    )
    if username:
        stmt = stmt.where(User.username == username)
    user = db.execute(stmt.order_by(User.id.asc()).limit(1)).scalar_one_or_none()
    if not user:
        raise RuntimeError(
            "未找到可归属的活跃 owner 账号，请使用 --actor-username 指定系统所有者"
        )
    return CurrentUser(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email,
        roles=frozenset(get_user_roles(db, user.id)),
        ip_address="127.0.0.1",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Daily read-only Lemon Cloud invoice sync")
    parser.add_argument("--entity-id", type=int, default=1)
    parser.add_argument(
        "--months",
        type=int,
        default=0,
        help="0 = incremental across all historical + current calendar months (default); >0 = latest N months only",
    )
    parser.add_argument(
        "--recheck-recent",
        type=int,
        default=2,
        help="Always re-verify latest N calendar months during incremental sync (default 2)",
    )
    parser.add_argument(
        "--force-all",
        action="store_true",
        help="Re-scan all historical months even if previously marked completed",
    )
    parser.add_argument("--direction", choices=("both", "input", "output"), default="both")
    parser.add_argument("--delay-seconds", type=float, default=0.4)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--entry-lookback-days",
        type=int,
        default=30,
        help="Discover late-collected invoices entered into LemonCloud within the last N days across older months (default 30, 0 to disable)",
    )
    parser.add_argument("--actor-username", type=str, default=None)
    args = parser.parse_args()

    settings = get_settings()
    storage = get_storage_backend(settings)
    directions: tuple[Literal["input", "output"], ...] = (
        ("input", "output") if args.direction == "both" else (args.direction,)
    )

    db = SessionLocal()
    try:
        entity = db.get(Entity, args.entity_id)
        if not entity:
            raise RuntimeError(f"Entity {args.entity_id} not found")
        actor = _resolve_actor(db, args.actor_username)
        result = sync_recent_periods(
            db,
            storage,
            entity,
            actor,
            months=args.months,
            skip_synced=(args.months <= 0 and not args.force_all),
            recheck_recent=args.recheck_recent,
            directions=directions,
            delay_seconds=args.delay_seconds,
            dry_run=args.dry_run,
            trigger="scheduled_cli",
            include_unopened_months=True,
            use_bulk_range_read=True,
            entry_lookback_days=max(0, args.entry_lookback_days),
            check_uncredited=("input" in directions),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        # Structural incompleteness must fail the job: a truncated period or a
        # period that raised needs a human, not a silent green run. A period
        # already escalated to `manual_required` has been handed over, so it no
        # longer keeps every subsequent run red.
        incomplete = (
            result["failed_periods"] > 0
            or result["truncated_periods"] > 0
            or bool(result.get("late_entry_truncated"))
        )
        if result["manual_periods"] > 0:
            logger.error(
                "Lemon sync escalated %s period(s) for manual completion; "
                "raise lemonclaw_max_pages or complete them by hand",
                result["manual_periods"])
        return 1 if incomplete and not args.dry_run else 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
