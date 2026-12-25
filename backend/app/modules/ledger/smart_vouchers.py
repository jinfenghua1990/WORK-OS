"""Smart monthly draft voucher generator from sales, purchase receipts, and bank statements."""
from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.coffee.models import GoodsReceipt, GoodsReceiptLine, SalesOrderLedger
from app.modules.ledger import service as ledger_service
from app.modules.ledger.account_codes import PAYABLE_SUPPLIER, REVENUE_MAIN
from app.modules.ledger.models import Account, JournalEntry
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
from app.modules.treasury.models import BankTransaction

ZERO = Decimal("0.00")


def _period_bounds(period_ym: str) -> tuple[date, date]:
    try:
        y_s, m_s = period_ym.split("-")
        y, m = int(y_s), int(m_s)
        if not (1900 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except ValueError as exc:
        raise AppError("INVALID_PERIOD", "期间格式须为 YYYY-MM", status_code=422) from exc
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _acc(accounts: dict[str, Account], code: str) -> Account | None:
    return accounts.get(code) if accounts.get(code) and accounts[code].is_active else None


def eligible_sales():
    return (
        SalesOrderLedger.dispatch_status.in_(("pending", "dispatched"))
        & func.trim(SalesOrderLedger.order_status).not_in(("", "待核对"))
    )


def pending_receipt_filters():
    """Keep receipts already handled by the inventory accounting path out of monthly drafts."""
    return (
        GoodsReceipt.status == "posted",
        GoodsReceipt.journal_entry_id.is_(None),
        GoodsReceipt.subledger_item_id.is_(None),
    )


def preview_smart_vouchers(db: Session, entity_id: int, period_ym: str, kind: str = "all") -> dict:
    start, end = _period_bounds(period_ym)
    accounts = {a.code: a for a in db.scalars(select(Account)).all()}
    candidates = []

    def _exists(src_type: str) -> int | None:
        return db.scalar(
            select(JournalEntry.id).where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period_ym,
                JournalEntry.source_type == src_type,
                JournalEntry.status != "reversed",
            ).limit(1)
        )

    # 1. Sales revenue (non-cancelled coffee sales orders)
    if kind in ("all", "sales"):
        src_type = "smart_sales"
        existing = _exists(src_type)
        row = db.execute(
            select(
                func.count(SalesOrderLedger.id),
                func.coalesce(func.sum(SalesOrderLedger.total_sales_amount), 0),
            ).where(
                SalesOrderLedger.entity_id == entity_id,
                SalesOrderLedger.order_date >= start,
                SalesOrderLedger.order_date <= end,
                eligible_sales(),
            )
        ).one()
        cnt, amt = int(row[0] or 0), Decimal(str(row[1] or 0)).quantize(Decimal("0.01"))
        ar_acc, rev_acc = _acc(accounts, "1122"), _acc(accounts, REVENUE_MAIN)
        blocker = None
        if existing:
            blocker = f"已生成凭证 #{existing}"
        elif cnt == 0 or amt <= 0:
            blocker = "本期无可汇总销售金额，待核对、取消及异常订单已排除"
        elif not ar_acc or not rev_acc:
            blocker = "缺少科目 1122（应收账款）或 5001（主营业务收入）"
        candidates.append({
            "kind": "sales",
            "source_type": src_type,
            "title": f"{period_ym} 销售收入汇总凭证",
            "source_count": cnt,
            "amount": f"{amt:.2f}",
            "can_generate": blocker is None,
            "blocker": blocker,
            "lines": [
                {"account_id": ar_acc.id, "account_code": ar_acc.code, "account_name": ar_acc.name, "debit": f"{amt:.2f}", "credit": "0.00", "memo": f"{period_ym} 销售收入挂账"},
                {"account_id": rev_acc.id, "account_code": rev_acc.code, "account_name": rev_acc.name, "debit": "0.00", "credit": f"{amt:.2f}", "memo": f"{period_ym} 销售收入"},
            ] if ar_acc and rev_acc and amt > 0 else [],
        })

    # 2. Purchase receipts (posted goods receipts)
    if kind in ("all", "purchase"):
        src_type = "smart_purchase"
        existing = _exists(src_type)
        row = db.execute(
            select(
                func.count(func.distinct(GoodsReceipt.id)),
                func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0),
            )
            .join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
            .where(
                GoodsReceipt.entity_id == entity_id,
                GoodsReceipt.period_ym == period_ym,
                *pending_receipt_filters(),
            )
        ).one()
        cnt, amt = int(row[0] or 0), Decimal(str(row[1] or 0)).quantize(Decimal("0.01"))
        inv_acc, ap_acc = _acc(accounts, "1405"), _acc(accounts, PAYABLE_SUPPLIER)
        blocker = None
        if existing:
            blocker = f"已生成凭证 #{existing}"
        elif cnt == 0 or amt <= 0:
            blocker = "本期无待制单的已确认采购入库单"
        elif not inv_acc or not ap_acc:
            blocker = "缺少科目 1405（库存商品）或 2202（应付账款）"
        candidates.append({
            "kind": "purchase",
            "source_type": src_type,
            "title": f"{period_ym} 采购入库汇总凭证",
            "source_count": cnt,
            "amount": f"{amt:.2f}",
            "can_generate": blocker is None,
            "blocker": blocker,
            "lines": [
                {"account_id": inv_acc.id, "account_code": inv_acc.code, "account_name": inv_acc.name, "debit": f"{amt:.2f}", "credit": "0.00", "memo": f"{period_ym} 采购入库"},
                {"account_id": ap_acc.id, "account_code": ap_acc.code, "account_name": ap_acc.name, "debit": "0.00", "credit": f"{amt:.2f}", "memo": f"{period_ym} 应付货款"},
            ] if inv_acc and ap_acc and amt > 0 else [],
        })

    # 3. Bank statement summary (draft for accountant to classify counter-accounts)
    if kind in ("all", "bank"):
        src_type = "smart_bank"
        existing = _exists(src_type)
        amounts = {
            direction: (count, amount)
            for direction, count, amount in db.execute(
                select(BankTransaction.direction, func.count(BankTransaction.id),
                       func.sum(BankTransaction.amount))
                .where(
                    BankTransaction.entity_id == entity_id,
                    BankTransaction.tx_date.between(start, end),
                    BankTransaction.currency_code == "CNY",
                    BankTransaction.claim_status == "unclaimed",
                    BankTransaction.journal_entry_id.is_(None),
                    BankTransaction.subledger_settlement_id.is_(None),
                )
                .group_by(BankTransaction.direction)
            )
        }
        in_row = amounts.get("in", (0, ZERO))
        out_row = amounts.get("out", (0, ZERO))
        cnt = int(in_row[0] or 0) + int(out_row[0] or 0)
        in_amt = Decimal(str(in_row[1] or 0)).quantize(Decimal("0.01"))
        out_amt = Decimal(str(out_row[1] or 0)).quantize(Decimal("0.01"))
        bank_acc = _acc(accounts, "1002")
        other_acc = _acc(accounts, "2241") or _acc(accounts, "1221")
        blocker = None
        if existing:
            blocker = f"已生成凭证 #{existing}"
        elif cnt == 0 or (in_amt <= 0 and out_amt <= 0):
            blocker = "本期无待认领且未记账的人民币流水"
        elif not bank_acc or not other_acc:
            blocker = "缺少科目 1002（银行存款）或 2241（其他应付款）"
        lines = []
        if bank_acc and other_acc:
            if in_amt > 0:
                lines.append({"account_id": bank_acc.id, "account_code": bank_acc.code, "account_name": bank_acc.name, "debit": f"{in_amt:.2f}", "credit": "0.00", "memo": f"{period_ym} 银行收款汇总（待会计重分类）"})
                lines.append({"account_id": other_acc.id, "account_code": other_acc.code, "account_name": other_acc.name, "debit": "0.00", "credit": f"{in_amt:.2f}", "memo": f"{period_ym} 银行收款对方科目"})
            if out_amt > 0:
                lines.append({"account_id": other_acc.id, "account_code": other_acc.code, "account_name": other_acc.name, "debit": f"{out_amt:.2f}", "credit": "0.00", "memo": f"{period_ym} 银行付款对方科目"})
                lines.append({"account_id": bank_acc.id, "account_code": bank_acc.code, "account_name": bank_acc.name, "debit": "0.00", "credit": f"{out_amt:.2f}", "memo": f"{period_ym} 银行付款汇总（待会计重分类）"})
        candidates.append({
            "kind": "bank",
            "source_type": src_type,
            "title": f"{period_ym} 银行流水收付汇总凭证（草稿）",
            "source_count": cnt,
            "amount": f"{(in_amt + out_amt):.2f}",
            "can_generate": blocker is None,
            "blocker": blocker,
            "lines": lines,
        })

    return {
        "entity_id": entity_id,
        "period_ym": period_ym,
        "entry_date": end.isoformat(),
        "candidates": candidates,
    }


def validate_smart_draft(db, entry, lines):
    """Recompute amounts at review so later claims cannot silently duplicate a draft."""
    kind = entry.source_type.removeprefix("smart_")
    plan = preview_smart_vouchers(db, entry.entity_id, entry.period_ym, kind)
    candidate = plan["candidates"][0]
    expected = [(x["account_id"], Decimal(x["debit"]), Decimal(x["credit"])) for x in candidate["lines"]]
    actual = [(x.account_id, x.base_debit, x.base_credit) for x in sorted(lines, key=lambda x: x.line_no)]
    if not expected or expected != actual:
        raise AppError("SMART_DRAFT_CHANGED", "汇总来源或金额已变化，请驳回并重新生成草稿", status_code=409)


def generate_smart_vouchers(db: Session, entity_id: int, period_ym: str, kind: str, actor) -> dict:
    plan = preview_smart_vouchers(db, entity_id, period_ym, kind)
    entry_day = date.fromisoformat(plan["entry_date"])
    created = []
    skipped = []
    for c in plan["candidates"]:
        if not c["can_generate"]:
            skipped.append({"kind": c["kind"], "reason": c["blocker"]})
            continue
        key = f"smart:{c['kind']}:{entity_id}:{period_ym}"
        if db.scalar(select(JournalEntry.id).where(JournalEntry.idempotency_key == key)):
            skipped.append({"kind": c["kind"], "reason": "原汇总凭证已存在或已冲销，请核对原凭证"})
            continue
        je = ledger_service.create_journal_entry(
            db,
            JournalEntryCreateRequest(
                entity_id=entity_id,
                entry_date=entry_day,
                entry_type="manual",
                description=c["title"],
                source_type=c["source_type"],
                source_id=f"{entity_id}:{period_ym}",
                idempotency_key=key,
                lines=[
                    JournalLineIn(
                        account_id=ln["account_id"],
                        memo=ln["memo"],
                        currency_code="CNY",
                        orig_debit=ln["debit"],
                        orig_credit=ln["credit"],
                        exchange_rate="1.00000000",
                    )
                    for ln in c["lines"]
                ],
            ),
            actor,
            auto_post=False,
            commit=False,
        )
        created.append({"kind": c["kind"], "journal_id": je.id, "entry_no": je.entry_no})
    if created:
        db.commit()
    return {"created": created, "skipped": skipped}
