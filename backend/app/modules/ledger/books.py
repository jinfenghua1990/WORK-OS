"""Full account balance sheet (期初/本期/本年累计/期末) and account subsidiary ledger."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import calendar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.ledger.models import Account, JournalEntry, JournalLine

ZERO = Decimal("0.00")


def _period_bounds(period_ym: str) -> tuple[date, date, date]:
    try:
        year_s, month_s = period_ym.split("-")
        year, month = int(year_s), int(month_s)
        if not (1900 <= year <= 2100 and 1 <= month <= 12):
            raise ValueError
    except ValueError as exc:
        raise AppError("INVALID_PERIOD", "期间格式须为 YYYY-MM", status_code=422) from exc
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    year_start = date(year, 1, 1)
    return year_start, start, end


def _split_dr_cr(net_debit: Decimal) -> tuple[Decimal, Decimal]:
    if net_debit > 0:
        return net_debit, ZERO
    if net_debit < 0:
        return ZERO, -net_debit
    return ZERO, ZERO


def _direction(net_debit: Decimal) -> str:
    if net_debit > 0:
        return "借"
    if net_debit < 0:
        return "贷"
    return "平"


def full_account_balance_sheet(db: Session, entity_id: int, period_ym: str) -> dict:
    year_start, period_start, period_end = _period_bounds(period_ym)
    accounts = {
        a.id: a
        for a in db.scalars(select(Account).order_by(Account.code)).all()
    }
    rows_raw = db.execute(
        select(
            JournalLine.account_id,
            JournalEntry.entry_date,
            JournalEntry.period_ym,
            JournalEntry.source_type,
            JournalLine.base_debit,
            JournalLine.base_credit,
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.journal_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status == "posted",
            JournalEntry.entry_date <= period_end,
        )
    ).all()

    buckets: dict[int, dict[str, Decimal]] = {}
    for acc_id, entry_date, p_ym, src_type, dr, cr in rows_raw:
        b = buckets.setdefault(
            acc_id,
            {
                "open_net": ZERO,
                "period_dr": ZERO,
                "period_cr": ZERO,
                "ytd_dr": ZERO,
                "ytd_cr": ZERO,
            },
        )
        dr_d = Decimal(str(dr or 0))
        cr_d = Decimal(str(cr or 0))
        is_opening = src_type == "opening_balance"
        if entry_date < period_start or (is_opening and p_ym == period_ym):
            b["open_net"] += dr_d - cr_d
        if p_ym == period_ym and not is_opening:
            b["period_dr"] += dr_d
            b["period_cr"] += cr_d
        if year_start <= entry_date <= period_end and not is_opening:
            b["ytd_dr"] += dr_d
            b["ytd_cr"] += cr_d

    out_rows = []
    tot_open_dr = tot_open_cr = ZERO
    tot_per_dr = tot_per_cr = ZERO
    tot_ytd_dr = tot_ytd_cr = ZERO
    tot_end_dr = tot_end_cr = ZERO

    for acc_id in sorted(buckets.keys(), key=lambda i: accounts[i].code if i in accounts else str(i)):
        acc = accounts.get(acc_id)
        if not acc:
            continue
        b = buckets[acc_id]
        open_dr, open_cr = _split_dr_cr(b["open_net"])
        end_net = b["open_net"] + b["period_dr"] - b["period_cr"]
        end_dr, end_cr = _split_dr_cr(end_net)
        if (
            open_dr == 0 and open_cr == 0
            and b["period_dr"] == 0 and b["period_cr"] == 0
            and b["ytd_dr"] == 0 and b["ytd_cr"] == 0
        ):
            continue
        tot_open_dr += open_dr
        tot_open_cr += open_cr
        tot_per_dr += b["period_dr"]
        tot_per_cr += b["period_cr"]
        tot_ytd_dr += b["ytd_dr"]
        tot_ytd_cr += b["ytd_cr"]
        tot_end_dr += end_dr
        tot_end_cr += end_cr
        out_rows.append(
            {
                "account_id": acc.id,
                "account_code": acc.code,
                "account_name": acc.name,
                "category": acc.category,
                "opening_debit": f"{open_dr:.2f}",
                "opening_credit": f"{open_cr:.2f}",
                "period_debit": f"{b['period_dr']:.2f}",
                "period_credit": f"{b['period_cr']:.2f}",
                "ytd_debit": f"{b['ytd_dr']:.2f}",
                "ytd_credit": f"{b['ytd_cr']:.2f}",
                "ending_debit": f"{end_dr:.2f}",
                "ending_credit": f"{end_cr:.2f}",
            }
        )

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "rows": out_rows,
        "totals": {
            "opening_debit": f"{tot_open_dr:.2f}",
            "opening_credit": f"{tot_open_cr:.2f}",
            "opening_balanced": tot_open_dr == tot_open_cr,
            "period_debit": f"{tot_per_dr:.2f}",
            "period_credit": f"{tot_per_cr:.2f}",
            "period_balanced": tot_per_dr == tot_per_cr,
            "ytd_debit": f"{tot_ytd_dr:.2f}",
            "ytd_credit": f"{tot_ytd_cr:.2f}",
            "ytd_balanced": tot_ytd_dr == tot_ytd_cr,
            "ending_debit": f"{tot_end_dr:.2f}",
            "ending_credit": f"{tot_end_cr:.2f}",
            "ending_balanced": tot_end_dr == tot_end_cr,
        },
    }


def account_subsidiary_ledger(db: Session, entity_id: int, account_id: int, period_ym: str) -> dict:
    year_start, period_start, period_end = _period_bounds(period_ym)
    acc = db.get(Account, account_id)
    if not acc:
        raise AppError("ACCOUNT_NOT_FOUND", "科目不存在", status_code=404)

    rows_raw = db.execute(
        select(
            JournalEntry.id,
            JournalEntry.entry_no,
            JournalEntry.entry_date,
            JournalEntry.period_ym,
            JournalEntry.source_type,
            JournalEntry.description,
            JournalLine.memo,
            JournalLine.base_debit,
            JournalLine.base_credit,
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.journal_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status == "posted",
            JournalLine.account_id == account_id,
            JournalEntry.entry_date <= period_end,
        )
        .order_by(JournalEntry.entry_date.asc(), JournalEntry.id.asc(), JournalLine.id.asc())
    ).all()

    open_net = ZERO
    period_dr = period_cr = ZERO
    ytd_dr = ytd_cr = ZERO
    entries = []
    running = ZERO

    for jid, entry_no, entry_date, p_ym, src_type, desc, memo, dr, cr in rows_raw:
        dr_d = Decimal(str(dr or 0))
        cr_d = Decimal(str(cr or 0))
        is_opening = src_type == "opening_balance"
        if entry_date < period_start or (is_opening and p_ym == period_ym):
            open_net += dr_d - cr_d
            continue
        if year_start <= entry_date <= period_end and not is_opening:
            ytd_dr += dr_d
            ytd_cr += cr_d
        if p_ym == period_ym and not is_opening:
            period_dr += dr_d
            period_cr += cr_d
            entries.append((jid, entry_no, entry_date, memo or desc or "", dr_d, cr_d))

    running = open_net
    lines = []
    for jid, entry_no, entry_date, summary, dr_d, cr_d in entries:
        running += dr_d - cr_d
        lines.append(
            {
                "journal_id": jid,
                "entry_no": entry_no,
                "entry_date": entry_date.isoformat(),
                "summary": summary,
                "debit": f"{dr_d:.2f}",
                "credit": f"{cr_d:.2f}",
                "direction": _direction(running),
                "balance": f"{abs(running):.2f}",
            }
        )

    return {
        "entity_id": entity_id,
        "account_id": acc.id,
        "account_code": acc.code,
        "account_name": acc.name,
        "period_ym": period_ym,
        "opening_direction": _direction(open_net),
        "opening_balance": f"{abs(open_net):.2f}",
        "lines": lines,
        "period_debit": f"{period_dr:.2f}",
        "period_credit": f"{period_cr:.2f}",
        "ytd_debit": f"{ytd_dr:.2f}",
        "ytd_credit": f"{ytd_cr:.2f}",
        "ending_direction": _direction(running),
        "ending_balance": f"{abs(running):.2f}",
    }
