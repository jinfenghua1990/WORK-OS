"""Full account balance sheet (期初/本期/本年累计/期末) and account subsidiary ledger."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
import calendar

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.ledger.models import Account, JournalEntry, JournalLine
from app.modules.ledger.service import REPORTABLE_JOURNAL_STATUSES

from .archive_cutover import START, archive_rows, enabled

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


def full_account_balance_sheet(db: Session, entity_id: int, period_ym: str, *, closing_lines=None) -> dict:
    year_start, period_start, period_end = _period_bounds(period_ym)
    accounts = {
        a.id: a
        for a in db.scalars(select(Account).order_by(Account.code)).all()
    }
    archived = enabled(db, entity_id)
    rows_query = (
        select(
            JournalLine.account_id,
            JournalEntry.entry_date,
            JournalEntry.period_ym,
            JournalEntry.source_type,
            func.sum(JournalLine.base_debit),
            func.sum(JournalLine.base_credit),
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
            JournalEntry.entry_date <= period_end,
        )
        .group_by(JournalLine.account_id, JournalEntry.entry_date,
                  JournalEntry.period_ym, JournalEntry.source_type)
    )
    if archived:
        rows_query = rows_query.where(JournalEntry.period_ym >= START)
    rows_raw = db.execute(rows_query).all()

    history = archive_rows(db, entity_id, period_ym)
    if history is not None:
        rows_raw = [(r[6], r[2], r[3], r[4], r[7], r[8]) for r in history] + [
            r for r in rows_raw if r[2] >= START]
    if closing_lines is not None:
        if history:
            profit_ids = {a.id for a in accounts.values() if a.code == "3103"}
            closing_ids = {r[0] for r in history if r[6] in profit_ids and (r[7] or r[8])}
            closing_lines.extend((r[6], r[3], r[7], r[8]) for r in history
                                 if r[0] in closing_ids and "结转损益" in r[5])
        closing_lines.extend((aid, ym, dr, cr) for aid, _, ym, src, dr, cr in rows_raw
                             if src in ("closing_pnl", "rule_bookkeep:close_pnl", "lemon_backfill:closing_equity"))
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
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
            JournalLine.account_id == account_id,
            JournalEntry.entry_date <= period_end,
        )
        .order_by(JournalEntry.entry_date.asc(), JournalEntry.id.asc(), JournalLine.id.asc())
    ).all()

    history = archive_rows(db, entity_id, period_ym)
    if history is not None:
        rows_raw = [(*r[:6], r[5], r[7], r[8]) for r in history if r[6] == account_id] + [
            r for r in rows_raw if r[3] >= START]
    open_net = ZERO
    period_dr = period_cr = ZERO
    ytd_dr = ytd_cr = ZERO
    entries = []
    running = ZERO

    for jid, entry_no, entry_date, p_ym, src_type, desc, memo, dr, cr in rows_raw:
        dr_d = Decimal(str(dr or 0))
        cr_d = Decimal(str(cr or 0))
        is_opening = src_type == "opening_balance"
        if year_start <= entry_date <= period_end and not is_opening:
            ytd_dr += dr_d
            ytd_cr += cr_d
        if entry_date < period_start or (is_opening and p_ym == period_ym):
            open_net += dr_d - cr_d
            continue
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


def financial_statements(db: Session, entity_id: int, period_ym: str) -> dict:
    """Compute standard Balance Sheet & Income Statement directly from full_account_balance_sheet."""
    closing_lines = []
    sheet = full_account_balance_sheet(db, entity_id, period_ym, closing_lines=closing_lines)
    rows = sheet["rows"]

    assets = []
    liabilities = []
    equity = []
    revenues = []
    expenses = []

    def _net_dr(r: dict) -> Decimal:
        return Decimal(r["ending_debit"]) - Decimal(r["ending_credit"])

    def _net_cr(r: dict) -> Decimal:
        return Decimal(r["ending_credit"]) - Decimal(r["ending_debit"])

    def _open_dr(r: dict) -> Decimal:
        return Decimal(r["opening_debit"]) - Decimal(r["opening_credit"])

    def _open_cr(r: dict) -> Decimal:
        return Decimal(r["opening_credit"]) - Decimal(r["opening_debit"])

    tot_asset_end = tot_asset_open = ZERO
    tot_liab_end = tot_liab_open = ZERO
    tot_eq_end = tot_eq_open = ZERO
    rev_per = rev_ytd = ZERO
    exp_per = exp_ytd = ZERO

    for r in rows:
        cat = (r.get("category") or "").lower()
        item = {
            "account_code": r["account_code"],
            "account_name": r["account_name"],
            "opening": f"{_open_dr(r) if cat in ('asset', 'assets') else _open_cr(r):.2f}",
            "ending": f"{_net_dr(r) if cat in ('asset', 'assets') else _net_cr(r):.2f}",
        }
        if cat in ("asset", "assets"):
            tot_asset_open += _open_dr(r)
            tot_asset_end += _net_dr(r)
            assets.append(item)
        elif cat in ("liability", "liabilities"):
            tot_liab_open += _open_cr(r)
            tot_liab_end += _net_cr(r)
            liabilities.append(item)
        elif cat in ("equity", "capital"):
            tot_eq_open += _open_cr(r)
            tot_eq_end += _net_cr(r)
            equity.append(item)
        elif cat in ("revenue", "income"):
            p_val = Decimal(r["period_credit"]) - Decimal(r["period_debit"])
            y_val = Decimal(r["ytd_credit"]) - Decimal(r["ytd_debit"])
            rev_per += p_val
            rev_ytd += y_val
            revenues.append({
                "account_code": r["account_code"],
                "account_name": r["account_name"],
                "period": f"{p_val:.2f}",
                "ytd": f"{y_val:.2f}",
            })
        elif cat in ("expense", "expenses", "cost", "costs"):
            p_val = Decimal(r["period_debit"]) - Decimal(r["period_credit"])
            y_val = Decimal(r["ytd_debit"]) - Decimal(r["ytd_credit"])
            exp_per += p_val
            exp_ytd += y_val
            expenses.append({
                "account_code": r["account_code"],
                "account_name": r["account_name"],
                "period": f"{p_val:.2f}",
                "ytd": f"{y_val:.2f}",
            })

    # Include unclosed P&L in equity so Assets == Liabilities + Equity balances continuously.
    unclosed_open = (rev_ytd - rev_per) - (exp_ytd - exp_per)
    unclosed_end = rev_ytd - exp_ytd
    if unclosed_open != 0 or unclosed_end != 0:
        equity.append({
            "account_code": "PL-YTD",
            "account_name": "未结转本年净利润（自动计算）",
            "opening": f"{unclosed_open:.2f}",
            "ending": f"{unclosed_end:.2f}",
        })
        tot_eq_open += unclosed_open
        tot_eq_end += unclosed_end

    le_open = tot_liab_open + tot_eq_open
    le_end = tot_liab_end + tot_eq_end

    # Only the income statement excludes closing turnover. Equity uses actual balances.
    if closing_lines:
        accounts_by_id = {r["account_id"]: r for r in rows}
        corrections = {}
        for account_id, ym, debit, credit in closing_lines:
            row = accounts_by_id.get(account_id)
            if not row:
                continue
            cat = (row.get("category") or "").lower()
            if cat in ("revenue", "income"):
                delta = debit - credit
                kind = "revenue"
            elif cat in ("expense", "expenses", "cost", "costs"):
                delta = credit - debit
                kind = "expense"
            else:
                continue
            year = ym[:4] == period_ym[:4]
            current = ym == period_ym
            key = (kind, row["account_code"])
            cp, cy = corrections.get(key, (ZERO, ZERO))
            corrections[key] = (cp + (delta if current else ZERO), cy + (delta if year else ZERO))
        for (kind, code), (dp, dy) in corrections.items():
            target = revenues if kind == "revenue" else expenses
            for item in target:
                if item["account_code"] == code:
                    item["period"] = f'{Decimal(item["period"]) + dp:.2f}'
                    item["ytd"] = f'{Decimal(item["ytd"]) + dy:.2f}'
                    break
            if kind == "revenue":
                rev_per += dp
                rev_ytd += dy
            else:
                exp_per += dp
                exp_ytd += dy

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "balance_sheet": {
            "assets": assets,
            "liabilities": liabilities,
            "equity": equity,
            "assets_opening_total": f"{tot_asset_open:.2f}",
            "assets_ending_total": f"{tot_asset_end:.2f}",
            "liabilities_opening_total": f"{tot_liab_open:.2f}",
            "liabilities_ending_total": f"{tot_liab_end:.2f}",
            "equity_opening_total": f"{tot_eq_open:.2f}",
            "equity_ending_total": f"{tot_eq_end:.2f}",
            "liab_equity_opening_total": f"{le_open:.2f}",
            "liab_equity_ending_total": f"{le_end:.2f}",
            "balanced": tot_asset_end == le_end,
        },
        "income_statement": {
            "revenues": revenues,
            "expenses": expenses,
            "revenue_period_total": f"{rev_per:.2f}",
            "revenue_ytd_total": f"{rev_ytd:.2f}",
            "expense_period_total": f"{exp_per:.2f}",
            "expense_ytd_total": f"{exp_ytd:.2f}",
            "net_profit_period": f"{rev_per - exp_per:.2f}",
            "net_profit_ytd": f"{rev_ytd - exp_ytd:.2f}",
        },
    }


def cash_flow_statement(db: Session, entity_id: int, period_ym: str) -> dict:
    """Direct-method Cash Flow Statement derived from posted entries touching cash/bank accounts."""
    year_start, period_start, period_end = _period_bounds(period_ym)
    accounts = {a.id: a for a in db.scalars(select(Account)).all()}
    cash_codes = ("1001", "1002", "1012")
    cash_ids = {aid for aid, a in accounts.items() if any(a.code.startswith(p) for p in cash_codes)}
    if not cash_ids:
        return {
            "entity_id": entity_id,
            "period_ym": period_ym,
            "opening_cash": "0.00",
            "period_inflow": "0.00",
            "period_outflow": "0.00",
            "net_change": "0.00",
            "ending_cash": "0.00",
            "lines": [],
        }

    raw = db.execute(
        select(
            JournalEntry.id,
            JournalEntry.entry_date,
            JournalEntry.period_ym,
            JournalEntry.source_type,
            JournalEntry.description,
            JournalLine.account_id,
            JournalLine.base_debit,
            JournalLine.base_credit,
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
            JournalEntry.entry_date <= period_end,
        )
        .order_by(JournalEntry.entry_date.asc(), JournalEntry.id.asc())
    ).all()

    history = archive_rows(db, entity_id, period_ym)
    if history is not None:
        raw = [(r[0], *r[2:]) for r in history] + [
            r for r in raw if r[2] >= START]
    by_entry: dict[int, list] = {}
    for row in raw:
        by_entry.setdefault(row[0], []).append(row)

    open_cash = ZERO
    inflow = outflow = ZERO
    items = []
    for jid, erows in by_entry.items():
        cash_delta = sum(
            (Decimal(str(r[6] or 0)) - Decimal(str(r[7] or 0)) for r in erows if r[5] in cash_ids),
            ZERO,
        )
        if cash_delta == 0:
            continue
        entry_date, p_ym, src_type, desc = erows[0][1], erows[0][2], erows[0][3], erows[0][4]
        is_opening = src_type == "opening_balance"
        if entry_date < period_start or (is_opening and p_ym == period_ym):
            open_cash += cash_delta
            continue
        if p_ym == period_ym and not is_opening:
            if cash_delta > 0:
                inflow += cash_delta
            else:
                outflow += -cash_delta
            # Classify counter-account heuristically by Chinese COA prefix.
            counter_codes = [accounts[r[5]].code for r in erows if r[5] not in cash_ids and r[5] in accounts]
            bucket = "经营活动"
            if any(c.startswith(("16", "17", "18")) for c in counter_codes):
                bucket = "投资活动"
            elif any(c.startswith(("2001", "2501", "3001", "3002")) for c in counter_codes):
                bucket = "筹资活动"
            items.append({
                "journal_id": jid,
                "entry_date": entry_date.isoformat(),
                "bucket": bucket,
                "summary": desc or "",
                "amount": f"{cash_delta:.2f}",
            })

    net_change = inflow - outflow
    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "opening_cash": f"{open_cash:.2f}",
        "period_inflow": f"{inflow:.2f}",
        "period_outflow": f"{outflow:.2f}",
        "net_change": f"{net_change:.2f}",
        "ending_cash": f"{open_cash + net_change:.2f}",
        "lines": items,
    }


def export_vouchers_csv(db: Session, entity_id: int, period_ym: str) -> str:
    """Export posted journal entries for one period as a UTF-8-SIG CSV ready for LemonCloud/Excel."""
    import csv
    import io

    _, _, period_end = _period_bounds(period_ym)
    accounts = {a.id: a for a in db.scalars(select(Account)).all()}
    rows = db.execute(
        select(
            JournalEntry.entry_no,
            JournalEntry.entry_date,
            JournalEntry.description,
            JournalEntry.source_type,
            JournalLine.account_id,
            JournalLine.memo,
            JournalLine.base_debit,
            JournalLine.base_credit,
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(
            JournalEntry.entity_id == entity_id,
            JournalEntry.status.in_(REPORTABLE_JOURNAL_STATUSES),
            JournalEntry.period_ym == period_ym,
            JournalEntry.entry_date <= period_end,
        )
        .order_by(JournalEntry.entry_date.asc(), JournalEntry.id.asc(), JournalLine.id.asc())
    ).all()

    if period_ym < START:
        history = archive_rows(db, entity_id, period_ym)
        if history is not None:
            rows = [(no, dt, memo, src, aid, memo, dr, cr)
                    for _, no, dt, ym, src, memo, aid, dr, cr in history if ym == period_ym]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["日期", "凭证号", "摘要", "科目编码", "科目名称", "借方金额", "贷方金额", "来源类型"])
    for entry_no, entry_date, desc, src_type, acc_id, memo, dr, cr in rows:
        acc = accounts.get(acc_id)
        writer.writerow([
            entry_date.isoformat(),
            entry_no,
            memo or desc or "",
            acc.code if acc else str(acc_id),
            acc.name if acc else "",
            f"{Decimal(str(dr or 0)):.2f}",
            f"{Decimal(str(cr or 0)):.2f}",
            src_type or "",
        ])
    return "\ufeff" + buf.getvalue()


def closing_pnl_preview(db: Session, entity_id: int, period_ym: str) -> dict:
    """Preview balanced period-end P&L closing entry to 本年利润 (3103)."""
    _, _, period_end = _period_bounds(period_ym)
    accounts = {a.id: a for a in db.scalars(select(Account)).all()}
    profit_acc = next((a for a in accounts.values() if a.code == "3103"), None)
    from .close_readiness import _closing_entry
    already_id = db.scalar(_closing_entry(entity_id, period_ym))
    sheet = full_account_balance_sheet(db, entity_id, period_ym)
    lines = []
    rev_total = ZERO
    exp_total = ZERO
    for r in sheet["rows"]:
        cat = (r.get("category") or "").lower()
        p_dr = Decimal(r["period_debit"])
        p_cr = Decimal(r["period_credit"])
        if cat in ("revenue", "income"):
            net = p_cr - p_dr
            if net != 0:
                rev_total += net
                lines.append({
                    "account_id": r["account_id"],
                    "account_code": r["account_code"],
                    "account_name": r["account_name"],
                    "debit": f"{net:.2f}" if net > 0 else "0.00",
                    "credit": f"{-net:.2f}" if net < 0 else "0.00",
                    "memo": f"结转{period_ym}收入至本年利润",
                })
        elif cat in ("expense", "expenses", "cost", "costs"):
            net = p_dr - p_cr
            if net != 0:
                exp_total += net
                lines.append({
                    "account_id": r["account_id"],
                    "account_code": r["account_code"],
                    "account_name": r["account_name"],
                    "debit": f"{-net:.2f}" if net < 0 else "0.00",
                    "credit": f"{net:.2f}" if net > 0 else "0.00",
                    "memo": f"结转{period_ym}成本费用至本年利润",
                })

    net_profit = rev_total - exp_total
    if lines and profit_acc and net_profit != 0:
        lines.append({
            "account_id": profit_acc.id,
            "account_code": profit_acc.code,
            "account_name": profit_acc.name,
            "debit": f"{-net_profit:.2f}" if net_profit < 0 else "0.00",
            "credit": f"{net_profit:.2f}" if net_profit > 0 else "0.00",
            "memo": f"{period_ym}结转本年利润",
        })
    blocker = None
    if already_id:
        blocker = f"本期已存在结转损益凭证（#{already_id}），请勿重复生成"
    elif not profit_acc:
        blocker = "科目表缺少 3103（本年利润）科目，请先在科目体系中新增"
    elif not lines:
        blocker = "本期没有可结转的收入或成本费用发生额"
    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "entry_date": period_end.isoformat(),
        "revenue_total": f"{rev_total:.2f}",
        "expense_total": f"{exp_total:.2f}",
        "net_profit": f"{net_profit:.2f}",
        "already_closed": bool(already_id),
        "blocker": blocker,
        "can_close": blocker is None,
        "lines": lines,
    }
