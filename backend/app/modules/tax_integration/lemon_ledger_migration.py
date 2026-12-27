"""Migrate audited LemonCloud vouchers into formal posted journal_entries.

Designed to run either locally (`python scripts/migrate_lemon_ledger.py ...`) or inside
the production Tokyo Cloud Run Job (`python -m app.modules.tax_integration.lemon_ledger_migration ...`)
using GitHub production secrets (`DATABASE_URL`, `LEMONCLAW_API_KEY`, etc.).

Never prints secrets or environment variable values.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Entity, User
from app.modules.tax_integration import historical_backfill, lemon_read

REQUIRED_CONFIRM = "柠檬云原样迁移"
DEFAULT_MIGRATION_NOTE = "用户2026-12-21授权：柠檬云已审核凭证原样迁移为正式凭证，免双人审批"
CENT = Decimal("0.01")


def _parse_money(val: Any) -> Decimal:
    if val is None:
        return Decimal("0.00")
    s = str(val).replace(",", "").strip()
    if not s:
        return Decimal("0.00")
    try:
        return Decimal(s)
    except InvalidOperation:
        return Decimal("0.00")


def _fmt(val: Decimal) -> str:
    return f"{val.quantize(CENT):.2f}"


def resolve_actor(db: Session, username: str) -> CurrentUser:
    user = db.scalars(
        select(User).where(User.username == username, User.is_active.is_(True))
    ).first()
    if not user:
        raise AppError("ACTOR_NOT_FOUND", f"未找到启用的执行人账号：{username}", status_code=404)
    return CurrentUser(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        email=user.email or "",
        roles=frozenset({"owner"}),
        ip_address=None,
    )


def export_migration_backup(db: Session, entity_id: int, output_path: Path) -> dict[str, Any]:
    """Export pre-migration snapshot of journal_entries, journal_lines, linked invoices/bank_tx, and periods."""
    def _serialize(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for r in rows:
            item = {}
            for k, v in r.items():
                if isinstance(v, (Decimal,)):
                    item[k] = str(v)
                elif hasattr(v, "isoformat"):
                    item[k] = v.isoformat()
                else:
                    item[k] = v
            out.append(item)
        return out

    je_rows = [
        dict(r)
        for r in db.execute(
            text("SELECT * FROM journal_entries WHERE entity_id = :eid ORDER BY id"),
            {"eid": entity_id},
        ).mappings().all()
    ]
    jl_rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT jl.*
                FROM journal_lines jl
                JOIN journal_entries je ON je.id = jl.entry_id
                WHERE je.entity_id = :eid
                ORDER BY jl.entry_id, jl.line_no
                """
            ),
            {"eid": entity_id},
        ).mappings().all()
    ]
    inv_rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, journal_entry_id
                FROM invoices
                WHERE entity_id = :eid AND journal_entry_id IS NOT NULL
                ORDER BY id
                """
            ),
            {"eid": entity_id},
        ).mappings().all()
    ]
    btx_rows = [
        dict(r)
        for r in db.execute(
            text(
                """
                SELECT id, journal_entry_id
                FROM bank_transactions
                WHERE entity_id = :eid AND journal_entry_id IS NOT NULL
                ORDER BY id
                """
            ),
            {"eid": entity_id},
        ).mappings().all()
    ]
    period_rows = [
        dict(r)
        for r in db.execute(
            text("SELECT * FROM accounting_periods WHERE entity_id = :eid ORDER BY period_ym"),
            {"eid": entity_id},
        ).mappings().all()
    ]

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "entity_id": entity_id,
        "counts": {
            "journal_entries": len(je_rows),
            "journal_lines": len(jl_rows),
            "linked_invoices": len(inv_rows),
            "linked_bank_transactions": len(btx_rows),
            "accounting_periods": len(period_rows),
        },
        "journal_entries": _serialize(je_rows),
        "journal_lines": _serialize(jl_rows),
        "linked_invoices": _serialize(inv_rows),
        "linked_bank_transactions": _serialize(btx_rows),
        "accounting_periods": _serialize(period_rows),
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "backup_path": str(output_path),
        "bytes": output_path.stat().st_size,
        "counts": payload["counts"],
    }


def fetch_live_lemon_periods(entity: Entity, *, from_period: str = "2026-06") -> dict[str, Any]:
    """Query live LemonCloud periods & voucher headers >= from_period (read-only)."""
    with lemon_read._lock:
        lemon_read._account(entity)
        raw_periods = lemon_read._query("setting-period-list").get("数据列表") or []
        period_id_map: dict[str, int] = {}
        period_details: list[dict[str, Any]] = []

        for p in raw_periods:
            ym = f"{int(p['会计年度']):04d}-{int(p['会计月份']):02d}"
            pid = int(p["内部期间ID"])
            period_id_map[ym] = pid
            if ym < from_period:
                continue

            # Fetch all voucher rows for this period (paginating if needed)
            all_rows: list[dict[str, Any]] = []
            page_idx = 1
            total = 0
            while True:
                data = lemon_read._query(
                    "voucher-paging-list",
                    {
                        "pageIndex": page_idx,
                        "pageSize": 1000,
                        "selectorType": 0,
                        "startPId": pid,
                        "endPId": pid,
                    },
                )
                batch = data.get("数据列表") or []
                total = int(data.get("总数") or len(batch))
                all_rows.extend(r for r in batch if isinstance(r, dict))
                if not batch or len(all_rows) >= total:
                    break
                page_idx += 1

            voucher_nos = sorted(
                f"{str(r.get('凭证字') or '').strip()}-{str(r.get('凭证号数字') or '').strip()}"
                for r in all_rows
            )
            p_states = sorted({str(r.get("期间状态")) for r in all_rows if r.get("期间状态") is not None})
            a_states = sorted({str(r.get("审核状态")) for r in all_rows if r.get("审核状态") is not None})
            v_states = sorted({str(r.get("凭证状态")) for r in all_rows if r.get("凭证状态") is not None})
            period_details.append(
                {
                    "period_ym": ym,
                    "period_id": pid,
                    "live_total": total,
                    "fetched_rows": len(all_rows),
                    "voucher_nos": voucher_nos,
                    "period_states": p_states,
                    "audit_states": a_states,
                    "voucher_states": v_states,
                    "all_closed_and_audited": (
                        total > 0
                        and len(all_rows) == total
                        and p_states == ["3"]
                        and a_states == ["1"]
                    ),
                }
            )
        lemon_read._account(entity)

    period_details.sort(key=lambda x: x["period_ym"])
    non_empty = [d for d in period_details if d["live_total"] > 0]
    latest_with_vouchers = non_empty[-1]["period_ym"] if non_empty else None
    latest_closed = (
        [d["period_ym"] for d in non_empty if d["all_closed_and_audited"]][-1]
        if any(d["all_closed_and_audited"] for d in non_empty)
        else None
    )
    unclosed_periods = [
        d["period_ym"] for d in non_empty if not d["all_closed_and_audited"]
    ]

    return {
        "period_id_map": period_id_map,
        "periods": period_details,
        "latest_with_vouchers": latest_with_vouchers,
        "latest_closed": latest_closed,
        "unclosed_periods": unclosed_periods,
    }


def compare_live_vs_historical_vouchers(
    db: Session,
    entity_id: int,
    live_info: dict[str, Any],
    through_period: str,
    *,
    from_period: str = "2026-06",
) -> dict[str, Any]:
    """Compare live LemonCloud voucher counts & voucher numbers vs DB historical_vouchers."""
    hv_rows = db.execute(
        text(
            """
            SELECT period_ym, voucher_no
            FROM historical_vouchers
            WHERE entity_id = :eid AND period_ym >= :from_p AND period_ym <= :through_p
            ORDER BY period_ym, voucher_no
            """
        ),
        {"eid": entity_id, "from_p": from_period, "through_p": through_period},
    ).fetchall()

    hv_by_period: dict[str, list[str]] = defaultdict(list)
    for p_ym, v_no in hv_rows:
        hv_by_period[str(p_ym)].append(str(v_no).strip())
    for k in hv_by_period:
        hv_by_period[k].sort()

    mismatches: list[dict[str, Any]] = []
    compared: list[dict[str, Any]] = []
    for d in live_info["periods"]:
        ym = d["period_ym"]
        if ym < from_period or ym > through_period:
            continue
        live_vnos = d["voucher_nos"]
        db_vnos = hv_by_period.get(ym, [])
        equal = (d["live_total"] == len(db_vnos)) and (live_vnos == db_vnos)
        entry = {
            "period_ym": ym,
            "live_total": d["live_total"],
            "db_total": len(db_vnos),
            "equal": equal,
            "all_closed_and_audited": d["all_closed_and_audited"],
        }
        compared.append(entry)
        if not equal:
            mismatches.append(
                {
                    **entry,
                    "live_only": sorted(set(live_vnos) - set(db_vnos)),
                    "db_only": sorted(set(db_vnos) - set(live_vnos)),
                }
            )

    return {
        "compared": compared,
        "mismatches": mismatches,
        "all_match": len(mismatches) == 0 and len(compared) > 0,
    }


def reconcile_trial_balances_for_rows(
    period_ym: str,
    lemon_rows: list[dict[str, Any]],
    cumulative_by_code: dict[str, tuple[Decimal, Decimal]],
    period_by_code: dict[str, tuple[Decimal, Decimal]],
    red_flip_by_code: dict[str, Decimal],
) -> dict[str, Any]:
    """Compare LemonCloud trial balance rows against WORK-OS posted ledger balances for one period.

    Each LemonCloud row `code` is compared against the sum of all WORK-OS account codes
    starting with `code` (so both leaf and parent summary rows reconcile cleanly).
    """
    ending_diffs: list[dict[str, Any]] = []
    movement_diffs_explained: list[dict[str, Any]] = []
    movement_diffs_unexplained: list[dict[str, Any]] = []

    for row in lemon_rows:
        code = str(row.get("科目编码") or "").strip()
        if not code:
            continue
        name = str(row.get("科目名称") or "").strip()
        lemon_end_dr = _parse_money(row.get("期末余额-借方"))
        lemon_end_cr = _parse_money(row.get("期末余额-贷方"))
        lemon_end_net = (lemon_end_dr - lemon_end_cr).quantize(CENT)

        lemon_per_dr = _parse_money(row.get("本期发生-借方"))
        lemon_per_cr = _parse_money(row.get("本期发生-贷方"))

        wo_cum_dr = Decimal("0.00")
        wo_cum_cr = Decimal("0.00")
        for ac, (dr, cr) in cumulative_by_code.items():
            if ac.startswith(code):
                wo_cum_dr += dr
                wo_cum_cr += cr
        wo_end_net = (wo_cum_dr - wo_cum_cr).quantize(CENT)

        end_diff = (wo_end_net - lemon_end_net).quantize(CENT)
        if end_diff != Decimal("0.00"):
            ending_diffs.append(
                {
                    "period_ym": period_ym,
                    "code": code,
                    "name": name,
                    "workos_ending_net": _fmt(wo_end_net),
                    "lemon_ending_net": _fmt(lemon_end_net),
                    "diff": _fmt(end_diff),
                }
            )

        wo_per_dr = Decimal("0.00")
        wo_per_cr = Decimal("0.00")
        for ac, (dr, cr) in period_by_code.items():
            if ac.startswith(code):
                wo_per_dr += dr
                wo_per_cr += cr
        dr_diff = (wo_per_dr - lemon_per_dr).quantize(CENT)
        cr_diff = (wo_per_cr - lemon_per_cr).quantize(CENT)
        if dr_diff != Decimal("0.00") or cr_diff != Decimal("0.00"):
            flip_sum = sum(
                (amt for ac, amt in red_flip_by_code.items() if ac.startswith(code)),
                Decimal("0.00"),
            ).quantize(CENT)
            item = {
                "period_ym": period_ym,
                "code": code,
                "name": name,
                "dr_diff": _fmt(dr_diff),
                "cr_diff": _fmt(cr_diff),
                "red_flip_total": _fmt(flip_sum),
            }
            if dr_diff == cr_diff and dr_diff == flip_sum:
                movement_diffs_explained.append(item)
            else:
                movement_diffs_unexplained.append(item)

    return {
        "period_ym": period_ym,
        "checked_rows": len(lemon_rows),
        "ending_diffs": ending_diffs,
        "movement_diffs_explained_count": len(movement_diffs_explained),
        "movement_diffs_unexplained": movement_diffs_unexplained,
    }


def reconcile_all_periods(
    db: Session,
    entity: Entity,
    through_period: str,
    live_period_id_map: dict[str, int],
) -> dict[str, Any]:
    """Reconcile every period from earliest posted period through `through_period` against LemonCloud."""
    # Aggregate WORK-OS posted journal_lines by (period_ym, account_code)
    agg_rows = db.execute(
        text(
            """
            SELECT je.period_ym,
                   a.code AS account_code,
                   SUM(jl.base_debit) AS dr,
                   SUM(jl.base_credit) AS cr
            FROM journal_entries je
            JOIN journal_lines jl ON jl.entry_id = je.id
            JOIN accounts a ON a.id = jl.account_id
            WHERE je.entity_id = :eid
              AND je.status IN ('posted', 'reversed')
              AND je.period_ym <= :through_p
            GROUP BY je.period_ym, a.code
            ORDER BY je.period_ym, a.code
            """
        ),
        {"eid": entity.id, "through_p": through_period},
    ).mappings().all()

    by_period_code: dict[str, dict[str, tuple[Decimal, Decimal]]] = defaultdict(dict)
    for r in agg_rows:
        by_period_code[str(r["period_ym"])][str(r["account_code"]).strip()] = (
            Decimal(str(r["dr"] or 0)),
            Decimal(str(r["cr"] or 0)),
        )

    # Compute red-flip amounts per (period_ym, account_code) from historical_vouchers
    hv_rows = db.execute(
        text(
            """
            SELECT period_ym, lines
            FROM historical_vouchers
            WHERE entity_id = :eid AND period_ym <= :through_p
            """
        ),
        {"eid": entity.id, "through_p": through_period},
    ).mappings().all()
    red_flips: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(lambda: Decimal("0.00")))
    total_red_flip_lines = 0
    for hv in hv_rows:
        p_ym = str(hv["period_ym"])
        for ln in hv["lines"] or []:
            code = str(ln.get("subject_code") or "").strip()
            if not code:
                continue
            orig_d = _parse_money(ln.get("debit"))
            orig_c = _parse_money(ln.get("credit"))
            norm_d, norm_c, flipped = historical_backfill._normalize_line_amounts(orig_d, orig_c)
            if flipped:
                total_red_flip_lines += 1
                red_flips[p_ym][code] += (norm_d - orig_d)

    # Load DB historical_trial_balances
    htb_rows = db.execute(
        text(
            """
            SELECT period_ym, rows
            FROM historical_trial_balances
            WHERE entity_id = :eid AND period_ym <= :through_p
            ORDER BY period_ym
            """
        ),
        {"eid": entity.id, "through_p": through_period},
    ).mappings().all()
    htb_map: dict[str, list[dict[str, Any]]] = {}
    for r in htb_rows:
        raw = r["rows"]
        htb_map[str(r["period_ym"])] = raw if isinstance(raw, list) else json.loads(raw)

    # Determine full list of periods to verify (2022-01 .. through_period)
    all_periods = sorted(set(by_period_code.keys()) | set(htb_map.keys()))
    # Include all months up to through_period present in live_period_id_map >= 2022-01
    for ym in sorted(live_period_id_map.keys()):
        if "2022-01" <= ym <= through_period and ym not in all_periods:
            all_periods.append(ym)
    all_periods.sort()

    cumulative: dict[str, tuple[Decimal, Decimal]] = {}
    period_results: list[dict[str, Any]] = []
    all_ending_diffs: list[dict[str, Any]] = []
    total_movement_explained = 0
    all_movement_unexplained: list[dict[str, Any]] = []
    live_tb_periods: list[str] = []

    for ym in all_periods:
        # Advance cumulative balances with this period's posted lines
        p_map = by_period_code.get(ym, {})
        for ac, (dr, cr) in p_map.items():
            prev_dr, prev_cr = cumulative.get(ac, (Decimal("0.00"), Decimal("0.00")))
            cumulative[ac] = (prev_dr + dr, prev_cr + cr)

        if ym in htb_map:
            lemon_tb = htb_map[ym]
            source = "historical_trial_balances"
        else:
            pid = live_period_id_map.get(ym)
            if pid is None:
                raise AppError("LEMON_PERIOD_MISSING", f"无法获取期间 {ym} 的柠檬云余额表", status_code=409)
            lemon_tb = lemon_read.read_finance(entity, pid)
            source = "lemon_live"
            live_tb_periods.append(ym)

        res = reconcile_trial_balances_for_rows(
            ym,
            lemon_tb,
            cumulative,
            p_map,
            red_flips.get(ym, {}),
        )
        res["source"] = source
        period_results.append(
            {
                "period_ym": ym,
                "source": source,
                "checked_rows": res["checked_rows"],
                "ending_diff_count": len(res["ending_diffs"]),
                "movement_diffs_explained_count": res["movement_diffs_explained_count"],
                "movement_diffs_unexplained_count": len(res["movement_diffs_unexplained"]),
            }
        )
        all_ending_diffs.extend(res["ending_diffs"])
        total_movement_explained += res["movement_diffs_explained_count"]
        all_movement_unexplained.extend(res["movement_diffs_unexplained"])

    return {
        "through_period": through_period,
        "periods_checked": len(period_results),
        "live_tb_periods": live_tb_periods,
        "total_red_flip_lines": total_red_flip_lines,
        "all_ending_zero": len(all_ending_diffs) == 0,
        "ending_diff_count": len(all_ending_diffs),
        "ending_diffs": all_ending_diffs[:50],
        "movement_diffs_explained_total": total_movement_explained,
        "movement_diffs_unexplained_count": len(all_movement_unexplained),
        "movement_diffs_unexplained": all_movement_unexplained[:30],
        "periods": period_results,
    }


def run_preview(db: Session, entity_id: int, through_arg: str) -> dict[str, Any]:
    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", f"主体 {entity_id} 不存在", status_code=404)

    live_info = fetch_live_lemon_periods(entity, from_period="2026-06")
    if through_arg.strip().lower() == "auto":
        if live_info["unclosed_periods"]:
            raise AppError(
                "LEMON_UNCLOSED_PERIOD",
                f"柠檬云存在未结账/未审核的有凭证期间：{live_info['unclosed_periods']}，请先确认切换月",
                status_code=409,
            )
        if not live_info["latest_closed"]:
            raise AppError("LEMON_NO_CLOSED_PERIOD", "未在柠檬云找到 >= 2026-06 的已结账期间", status_code=409)
        cutover = live_info["latest_closed"]
    else:
        cutover = through_arg.strip()

    live_cmp = compare_live_vs_historical_vouchers(db, entity_id, live_info, cutover)
    bp = historical_backfill.next_period_ym(cutover)
    backfill_prev = historical_backfill.preview_historical_backfill(db, entity_id, bp)
    rb_info = historical_backfill.inspect_rule_bookkeep_drafts(db, entity_id, cutover)

    hv_count = int(
        db.execute(
            text("SELECT COUNT(*) FROM historical_vouchers WHERE entity_id = :eid AND period_ym <= :tp"),
            {"eid": entity_id, "tp": cutover},
        ).scalar()
        or 0
    )
    je_lemon_drafts = int(
        db.execute(
            text(
                """
                SELECT COUNT(*) FROM journal_entries
                WHERE entity_id = :eid AND idempotency_key LIKE 'lemon_hist_v1:%'
                  AND status = 'draft' AND period_ym <= :tp
                """
            ),
            {"eid": entity_id, "tp": cutover},
        ).scalar()
        or 0
    )
    je_lemon_posted = int(
        db.execute(
            text(
                """
                SELECT COUNT(*) FROM journal_entries
                WHERE entity_id = :eid AND idempotency_key LIKE 'lemon_hist_v1:%'
                  AND status = 'posted' AND period_ym <= :tp
                """
            ),
            {"eid": entity_id, "tp": cutover},
        ).scalar()
        or 0
    )

    dummy_actor = CurrentUser(
        id=0,
        username="preview",
        display_name="preview",
        email="",
        roles=frozenset({"owner"}),
        ip_address=None,
    )
    link_prev = historical_backfill.link_invoices_to_lemon_journals(
        db, entity_id, cutover, dummy_actor, dry_run=True
    )

    return {
        "mode": "preview",
        "entity_id": entity_id,
        "entity_name": entity.name,
        "detected_cutover": cutover,
        "before_period": bp,
        "live_lemon_summary": {
            "latest_with_vouchers": live_info["latest_with_vouchers"],
            "latest_closed": live_info["latest_closed"],
            "unclosed_periods": live_info["unclosed_periods"],
            "periods": [
                {
                    "period_ym": d["period_ym"],
                    "live_total": d["live_total"],
                    "period_states": d["period_states"],
                    "audit_states": d["audit_states"],
                    "all_closed_and_audited": d["all_closed_and_audited"],
                }
                for d in live_info["periods"]
            ],
        },
        "live_vs_db_historical": live_cmp,
        "backfill_preview": backfill_prev,
        "rule_bookkeep": {
            "total": rb_info["total"],
            "by_status": rb_info["by_status"],
            "non_draft_count": len(rb_info["non_draft_entries"]),
            "fk_counts": rb_info["fk_counts"],
        },
        "expected_totals": {
            "historical_vouchers_le_cutover": hv_count,
            "existing_lemon_drafts": je_lemon_drafts,
            "existing_lemon_posted": je_lemon_posted,
            "new_lemon_drafts_to_create": backfill_prev["new_drafts"],
            "total_to_post": je_lemon_drafts + backfill_prev["new_drafts"],
        },
        "invoice_link_preview": link_prev,
        "ready_to_apply": (
            live_cmp["all_match"]
            and bool(backfill_prev["ready"])
            and len(rb_info["non_draft_entries"]) == 0
            and all(k in historical_backfill.UNLINKABLE_RULE_BOOKKEEP_FKS for k in rb_info["fk_counts"].keys())
        ),
    }


def run_apply(
    db: Session,
    entity_id: int,
    through_arg: str,
    actor_username: str,
    confirm: str,
    *,
    skip_lock: bool = False,
) -> dict[str, Any]:
    if confirm != REQUIRED_CONFIRM:
        raise AppError("CONFIRM_REQUIRED", f"必须传入 --confirm \"{REQUIRED_CONFIRM}\" 才允许执行正式迁移", status_code=400)

    entity = db.get(Entity, entity_id)
    if not entity:
        raise AppError("ENTITY_NOT_FOUND", f"主体 {entity_id} 不存在", status_code=404)
    actor = resolve_actor(db, actor_username)

    live_info = fetch_live_lemon_periods(entity, from_period="2026-06")
    if through_arg.strip().lower() == "auto":
        if live_info["unclosed_periods"]:
            raise AppError(
                "LEMON_UNCLOSED_PERIOD",
                f"柠檬云存在未结账/未审核的有凭证期间：{live_info['unclosed_periods']}，拒绝自动执行",
                status_code=409,
            )
        if not live_info["latest_closed"]:
            raise AppError("LEMON_NO_CLOSED_PERIOD", "未在柠檬云找到 >= 2026-06 的已结账期间", status_code=409)
        cutover = live_info["latest_closed"]
    else:
        cutover = through_arg.strip()

    live_cmp = compare_live_vs_historical_vouchers(db, entity_id, live_info, cutover)
    if not live_cmp["all_match"]:
        raise AppError(
            "LIVE_HISTORICAL_MISMATCH",
            f"柠檬云实时凭证与 historical_vouchers 不一致，拒绝写入：{live_cmp['mismatches']}",
            status_code=409,
        )

    bp = historical_backfill.next_period_ym(cutover)
    backfill_prev = historical_backfill.preview_historical_backfill(db, entity_id, bp)
    if not backfill_prev["ready"]:
        raise AppError(
            "BACKFILL_NOT_READY",
            f"历史反推预检未通过：{backfill_prev}",
            status_code=409,
        )

    # Step a: remove superseded rule_bookkeep drafts
    rb_res = historical_backfill.remove_rule_bookkeep_drafts(db, entity_id, cutover, actor)

    # Step b: backfill missing LemonCloud drafts (2026-06..cutover)
    bf_res = historical_backfill.apply_historical_backfill(
        db, entity_id, bp, actor.id, actor.username, ip_address=None
    )

    # Step c: post all LemonCloud backfill drafts <= cutover
    post_res = historical_backfill.post_lemon_migration(
        db, entity_id, cutover, actor, note=DEFAULT_MIGRATION_NOTE
    )

    # Step d: link invoices (Category A & B)
    link_res = historical_backfill.link_invoices_to_lemon_journals(
        db, entity_id, cutover, actor, dry_run=False
    )

    # Step e-pre: strict trial balance reconciliation across ALL periods 2022-01..cutover
    recon_res = reconcile_all_periods(db, entity, cutover, live_info["period_id_map"])
    if not recon_res["all_ending_zero"]:
        raise AppError(
            "TRIAL_BALANCE_MISMATCH",
            f"逐期余额核对发现 {recon_res['ending_diff_count']} 处期末余额差异，已停止锁账！前10项：{recon_res['ending_diffs'][:10]}",
            status_code=409,
        )

    # Step e: lock migrated periods ONLY when all ending balances match 0.00
    lock_res: dict[str, Any]
    if skip_lock:
        lock_res = {"skipped": True, "locked_count": 0}
    else:
        lock_res = historical_backfill.lock_migrated_periods(db, entity_id, cutover, actor)

    # Final DB verification summary
    final_counts = {
        "posted_journals_le_cutover": int(
            db.execute(
                text("SELECT COUNT(*) FROM journal_entries WHERE entity_id = :eid AND period_ym <= :tp AND status = 'posted'"),
                {"eid": entity_id, "tp": cutover},
            ).scalar()
            or 0
        ),
        "draft_journals_le_cutover": int(
            db.execute(
                text("SELECT COUNT(*) FROM journal_entries WHERE entity_id = :eid AND period_ym <= :tp AND status = 'draft'"),
                {"eid": entity_id, "tp": cutover},
            ).scalar()
            or 0
        ),
        "historical_vouchers_le_cutover": int(
            db.execute(
                text("SELECT COUNT(*) FROM historical_vouchers WHERE entity_id = :eid AND period_ym <= :tp"),
                {"eid": entity_id, "tp": cutover},
            ).scalar()
            or 0
        ),
        "remaining_rule_bookkeep": int(
            db.execute(
                text("SELECT COUNT(*) FROM journal_entries WHERE entity_id = :eid AND source_type LIKE 'rule_bookkeep:%'"),
                {"eid": entity_id},
            ).scalar()
            or 0
        ),
        "invoices_with_journal_entry_id": int(
            db.execute(
                text("SELECT COUNT(*) FROM invoices WHERE entity_id = :eid AND journal_entry_id IS NOT NULL"),
                {"eid": entity_id},
            ).scalar()
            or 0
        ),
        "closed_periods_le_cutover": int(
            db.execute(
                text("SELECT COUNT(*) FROM accounting_periods WHERE entity_id = :eid AND period_ym <= :tp AND status = 'closed'"),
                {"eid": entity_id, "tp": cutover},
            ).scalar()
            or 0
        ),
        "open_periods_le_cutover": int(
            db.execute(
                text("SELECT COUNT(*) FROM accounting_periods WHERE entity_id = :eid AND period_ym <= :tp AND status <> 'closed'"),
                {"eid": entity_id, "tp": cutover},
            ).scalar()
            or 0
        ),
    }

    return {
        "mode": "apply",
        "entity_id": entity_id,
        "cutover": cutover,
        "remove_rule_bookkeep": rb_res,
        "backfill_apply": bf_res,
        "post_migration": post_res,
        "invoice_linking": link_res,
        "reconciliation": {
            k: v for k, v in recon_res.items() if k != "periods"
        },
        "period_lock": lock_res,
        "final_verification": final_counts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LemonCloud formal ledger migration runner")
    parser.add_argument("--mode", choices=("backup", "preview", "apply"), default="preview")
    parser.add_argument("--entity", type=int, default=1)
    parser.add_argument("--through", default="auto", help="Cutover period YYYY-MM or 'auto'")
    parser.add_argument("--actor", default="jinfenghua")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--skip-lock", action="store_true")
    parser.add_argument("--backup-out", type=Path, default=Path("/tmp/backup_before_lemon_migration.json"))
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        if args.mode == "backup":
            result = export_migration_backup(db, args.entity, args.backup_out)
        elif args.mode == "preview":
            result = run_preview(db, args.entity, args.through)
        else:
            result = run_apply(
                db,
                args.entity,
                args.through,
                args.actor,
                args.confirm,
                skip_lock=args.skip_lock,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        return 0
    except AppError as exc:
        print(
            json.dumps(
                {"error": exc.code, "message": exc.message, "status_code": exc.status_code},
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stderr,
            flush=True,
        )
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
