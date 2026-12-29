"""Read-only LemonCloud voucher draft push preflight using local subject mappings.

Does NOT execute any LemonCloud write action (no voucher-draft-create / submit / post).
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from app.modules.treasury.models import Invoice
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.ledger.models import Account, JournalEntry, JournalLine
from . import lemon_read
from .models import TaxSubjectMapping


def _money(val: Decimal | None) -> str:
    return f"{(val or Decimal('0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def preview_voucher_push(db: Session, entity_id: int, period_ym: str) -> dict:
    period = period_ym.strip()
    if len(period) != 7 or period[4] != "-":
        raise AppError("PERIOD_INVALID", "会计期间格式应为 YYYY-MM", status_code=422)

    try:
        start = date.fromisoformat(period + "-01")
        end = date(start.year + int(start.month == 12), start.month % 12 + 1, 1)
    except ValueError:
        raise AppError("PERIOD_INVALID", "无效会计月份", status_code=422) from None
    invoice_counts = {direction: {"total": 0, "unlinked": 0} for direction in ("input", "output")}
    for direction, total, linked in db.execute(
        select(Invoice.direction, func.count(), func.count(Invoice.journal_entry_id))
        .where(Invoice.entity_id == entity_id, Invoice.issue_date >= start, Invoice.issue_date < end,
               Invoice.tax_status != "void").group_by(Invoice.direction)
    ):
        invoice_counts[direction] = {"total": total, "unlinked": total - linked}
    entries = list(
        db.scalars(
            select(JournalEntry)
            .where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period,
                JournalEntry.status != "reversed",
            )
            .order_by(JournalEntry.entry_date, JournalEntry.id)
        )
    )

    summary = dict(invoice_counts=invoice_counts,
                   dispatch_count=sum(e.source_type == "sales_dispatch" for e in entries),
                   draft_count=sum(e.status == "draft" for e in entries))
    if not entries:
        return {
            "entity_id": entity_id,
            "period_ym": period,
            "book_key_configured": bool(lemon_read.book_fingerprint()),
            "total": 0,
            "ready": 0,
            "blocked": 0,
            "total_debit": "0.00",
            "total_credit": "0.00",
            "unmapped_accounts": [],
            "rows": [],
            "push_enabled": False, **summary,
        }

    entry_ids = [e.id for e in entries]
    lines = list(
        db.scalars(
            select(JournalLine)
            .where(JournalLine.entry_id.in_(entry_ids))
            .order_by(JournalLine.entry_id, JournalLine.line_no)
        )
    )
    lines_by_entry: dict[int, list[JournalLine]] = {}
    account_ids: set[int] = set()
    for line in lines:
        lines_by_entry.setdefault(line.entry_id, []).append(line)
        account_ids.add(line.account_id)

    accounts = (
        {a.id: a for a in db.scalars(select(Account).where(Account.id.in_(account_ids)))}
        if account_ids
        else {}
    )

    book_key = lemon_read.book_fingerprint()
    mappings = {
        m.account_id: m
        for m in db.scalars(
            select(TaxSubjectMapping).where(
                TaxSubjectMapping.entity_id == entity_id,
                TaxSubjectMapping.book_key == book_key,
            )
        )
    }

    rows: list[dict] = []
    unmapped_global: dict[int, dict] = {}
    ready_count = 0
    blocked_count = 0
    sum_debit = Decimal("0")
    sum_credit = Decimal("0")

    for entry in entries:
        entry_lines = lines_by_entry.get(entry.id, [])
        d_total = sum((ln.base_debit or Decimal("0") for ln in entry_lines), Decimal("0"))
        c_total = sum((ln.base_credit or Decimal("0") for ln in entry_lines), Decimal("0"))
        sum_debit += d_total
        sum_credit += c_total

        blockers: list[str] = []
        if entry.status == "draft":
            blockers.append("凭证仍为草稿，尚未过账")
        if not entry_lines:
            blockers.append("无分录明细")
        if d_total != c_total:
            blockers.append(f"借贷不平衡（借 {_money(d_total)} / 贷 {_money(c_total)}）")
        if d_total <= 0 and c_total <= 0:
            blockers.append("借贷金额均为 0")

        mapped_lines: list[dict] = []
        unmapped_codes: list[str] = []
        for ln in entry_lines:
            acct = accounts.get(ln.account_id)
            mapping = mappings.get(ln.account_id)
            if not mapping:
                code = acct.code if acct else str(ln.account_id)
                name = acct.name if acct else "未知科目"
                unmapped_codes.append(f"{code} {name}")
                unmapped_global[ln.account_id] = {
                    "account_id": ln.account_id,
                    "code": code,
                    "name": name,
                }
            mapped_lines.append(
                {
                    "line_no": ln.line_no,
                    "local_code": acct.code if acct else "",
                    "local_name": acct.name if acct else "",
                    "cloud_code": mapping.cloud_code if mapping else None,
                    "cloud_name": mapping.cloud_name if mapping else None,
                    "memo": ln.memo or entry.description,
                    "debit": _money(ln.base_debit),
                    "credit": _money(ln.base_credit),
                    "mapped": mapping is not None,
                }
            )

        if unmapped_codes:
            unique_unmapped = list(dict.fromkeys(unmapped_codes))
            blockers.append(f"缺少柠檬云科目映射：{', '.join(unique_unmapped[:3])}" + (" 等" if len(unique_unmapped) > 3 else ""))

        is_ready = len(blockers) == 0
        if is_ready:
            ready_count += 1
        else:
            blocked_count += 1

        rows.append(
            {
                "id": entry.id,
                "entry_no": entry.entry_no,
                "entry_date": entry.entry_date.isoformat(),
                "entry_type": entry.entry_type,
                "status": entry.status,
                "description": entry.description,
                "source_type": entry.source_type,
                "total_debit": _money(d_total),
                "total_credit": _money(c_total),
                "line_count": len(entry_lines),
                "ready": is_ready,
                "blockers": blockers,
                "lines": mapped_lines,
            }
        )

    return {
        "entity_id": entity_id,
        "period_ym": period,
        "total": len(rows),
        "ready": ready_count,
        "blocked": blocked_count,
        "total_debit": _money(sum_debit),
        "total_credit": _money(sum_credit),
        "unmapped_accounts": sorted(unmapped_global.values(), key=lambda x: x["code"]),
        "rows": rows,
        "push_enabled": False, **summary,
    }
