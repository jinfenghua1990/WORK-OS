"""Unified monthly close readiness & anomaly alerts (zero migration, read-only)."""
from __future__ import annotations

import calendar
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.coffee.models import GoodsReceipt, SalesOrderLedger
from app.modules.ledger.models import Account, JournalEntry, JournalLine, SubledgerItem
from app.modules.treasury.models import BankTransaction, Invoice


def _closing_entry(entity_id: int, period: str):
    # Lemon groups equity transfers and P&L closing together. Require both legs.
    def has_line(condition):
        return select(JournalLine.id).join(Account, Account.id == JournalLine.account_id).where(
            JournalLine.entry_id == JournalEntry.id,
            (JournalLine.base_debit > 0) | (JournalLine.base_credit > 0),
            condition,
        ).exists()

    imported = (
        (JournalEntry.source_type == "lemon_backfill:closing_equity")
        & (JournalEntry.status == "posted")
        & has_line(Account.code == "3103")
        & has_line(Account.category.in_(("revenue", "expense")))
    )
    return select(JournalEntry.id).where(
        JournalEntry.entity_id == entity_id,
        JournalEntry.period_ym == period,
        JournalEntry.status != "reversed",
        JournalEntry.source_type.in_(("closing_pnl", "rule_bookkeep:close_pnl")) | imported,
    ).limit(1)


def _period_bounds(period_ym: str) -> tuple[date, date]:
    try:
        y_s, m_s = period_ym.strip().split("-")
        y, m = int(y_s), int(m_s)
        if not (1900 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except ValueError as exc:
        raise AppError("PERIOD_INVALID", "会计期间格式应为 YYYY-MM", status_code=422) from exc
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def get_close_readiness(db: Session, entity_id: int, period_ym: str) -> dict:
    period = period_ym.strip()
    start, end = _period_bounds(period)
    today = date.today()

    from .archive_cutover import START, enabled
    if period < START and enabled(db, entity_id):
        return {
            "entity_id": entity_id, "period_ym": period,
            "ready_to_close": False, "score": 100,
            "archived": True,
            "summary": {"total": 0, "ok": 0, "warning": 0, "error": 0},
            "checks": [],
        }

    checks: list[dict] = []

    def add_check(
        key: str,
        category: str,
        title: str,
        count: int,
        severity_if_nonzero: str,
        detail: str,
        target_path: str,
    ) -> None:
        status = "ok" if count == 0 else severity_if_nonzero
        checks.append(
            {
                "key": key,
                "category": category,
                "title": title,
                "count": count,
                "status": status,
                "detail": detail,
                "target_path": target_path,
            }
        )

    # 1. Draft vouchers in period
    draft_count = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period,
                JournalEntry.status == "draft",
            )
        )
        or 0
    )
    add_check(
        "draft_vouchers",
        "会计凭证",
        "未记账草稿凭证",
        draft_count,
        "warning",
        f"当期有 {draft_count} 张草稿凭证待审核记账。" if draft_count else "当期无待记账草稿凭证。",
        "/yct/accounting",
    )

    # 2. Unbalanced vouchers in period (non-reversed)
    unbalanced_count = int(
        db.scalar(
            select(func.count(JournalEntry.id)).where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period,
                JournalEntry.status != "reversed",
                JournalEntry.total_base_debit != JournalEntry.total_base_credit,
            )
        )
        or 0
    )
    add_check(
        "unbalanced_vouchers",
        "会计凭证",
        "借贷不平衡凭证",
        unbalanced_count,
        "error",
        f"发现 {unbalanced_count} 张借贷不平衡凭证，需修正后方可关账。" if unbalanced_count else "全部凭证借贷平衡。",
        "/yct/accounting",
    )

    # 3. Unlinked red-ink invoices in period
    unlinked_red_count = int(
        db.scalar(
            select(func.count(Invoice.id)).where(
                Invoice.entity_id == entity_id,
                Invoice.period_ym == period,
                Invoice.is_red.is_(True),
                Invoice.original_invoice_id.is_(None),
            )
        )
        or 0
    )
    add_check(
        "unlinked_red_invoices",
        "发票中心",
        "未关联原蓝票的红字发票",
        unlinked_red_count,
        "warning",
        f"当期有 {unlinked_red_count} 张红字发票未关联原蓝字发票。" if unlinked_red_count else "红字发票均已关联原蓝票。",
        "/yct/invoices",
    )

    # 4. Pending input invoices in period
    pending_input_count = int(
        db.scalar(
            select(func.count(Invoice.id)).where(
                Invoice.entity_id == entity_id,
                Invoice.period_ym == period,
                Invoice.direction == "input",
                Invoice.tax_status == "pending",
            )
        )
        or 0
    )
    add_check(
        "pending_input_invoices",
        "发票与税务",
        "待认证进项发票",
        pending_input_count,
        "warning",
        f"当期有 {pending_input_count} 张进项发票处于待认证状态。" if pending_input_count else "当期无待认证进项发票。",
        "/yct/tax",
    )

    # 5. Unclaimed bank transactions in period (ignore rows already linked to a rule/journal entry)
    unclaimed_bank_count = int(
        db.scalar(
            select(func.count(BankTransaction.id)).where(
                BankTransaction.entity_id == entity_id,
                BankTransaction.period_ym == period,
                BankTransaction.claim_status == "unclaimed",
                BankTransaction.journal_entry_id.is_(None),
            )
        )
        or 0
    )
    add_check(
        "unclaimed_bank_tx",
        "资金与财务",
        "未入账/未认领银行流水",
        unclaimed_bank_count,
        "warning",
        f"当期有 {unclaimed_bank_count} 笔银行流水尚未认领或关联记账凭证。" if unclaimed_bank_count else "当期银行流水已全部处理。",
        "/treasury/bank",
    )

    # 6. Overdue open subledger items
    overdue_ar_ap_count = int(
        db.scalar(
            select(func.count(SubledgerItem.id)).where(
                SubledgerItem.entity_id == entity_id,
                SubledgerItem.status.in_(("open", "partial")),
                SubledgerItem.due_date.is_not(None),
                SubledgerItem.due_date < today,
            )
        )
        or 0
    )
    add_check(
        "overdue_subledger",
        "往来管理",
        "已逾期未结应收应付",
        overdue_ar_ap_count,
        "warning",
        f"共有 {overdue_ar_ap_count} 笔往来单据已逾期未结清。" if overdue_ar_ap_count else "当前无逾期未结往来。",
        "/yct/finance",
    )

    # 7. Smart voucher coverage check
    from .smart_vouchers import eligible_sales, pending_receipt_filters
    unchecked = db.scalar(select(func.count(SalesOrderLedger.id)).where(
        SalesOrderLedger.entity_id == entity_id,
        SalesOrderLedger.order_date.between(start, end),
        SalesOrderLedger.dispatch_status != "skipped_cancelled",
        ~eligible_sales(),
    )) or 0
    add_check("unchecked_sales", "智能制证", "待核对或异常销售单", unchecked, "warning",
              f"{unchecked} 笔销售单未纳入收入汇总，请核对销售明细。" if unchecked else "无待核对或异常销售单。",
              "/yct/accounting")
    sales_count = int(
        db.scalar(
            select(func.count(SalesOrderLedger.id)).where(
                SalesOrderLedger.entity_id == entity_id,
                SalesOrderLedger.order_date >= start,
                SalesOrderLedger.order_date <= end,
                eligible_sales(),
            )
        )
        or 0
    )
    has_smart_sales = bool(
        db.scalar(
            select(JournalEntry.id).where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period,
                JournalEntry.source_type.in_(("smart_sales", "rule_bookkeep:output_sales")),
                JournalEntry.status != "reversed",
            ).limit(1)
        )
    )
    missing_sales_voucher = 1 if (sales_count > 0 and not has_smart_sales) else 0
    add_check(
        "smart_sales_voucher",
        "智能制证",
        "当期销售收入汇总凭证",
        missing_sales_voucher,
        "warning",
        f"当期有 {sales_count} 笔有效销售单，尚未生成智能销售凭证。" if missing_sales_voucher else "无需补生成或已生成销售凭证。",
        "/yct/accounting",
    )

    receipt_count = int(
        db.scalar(
            select(func.count(GoodsReceipt.id)).where(
                GoodsReceipt.entity_id == entity_id,
                GoodsReceipt.period_ym == period,
                *pending_receipt_filters(),
            )
        )
        or 0
    )
    has_smart_purchase = bool(
        db.scalar(
            select(JournalEntry.id).where(
                JournalEntry.entity_id == entity_id,
                JournalEntry.period_ym == period,
                (
                    (JournalEntry.source_type == "smart_purchase")
                    | (JournalEntry.source_type.like("rule_bookkeep:input_%"))
                ),
                JournalEntry.status != "reversed",
            ).limit(1)
        )
    )
    missing_purchase_voucher = 1 if (receipt_count > 0 and not has_smart_purchase) else 0
    add_check(
        "smart_purchase_voucher",
        "智能制证",
        "当期采购入库汇总凭证",
        missing_purchase_voucher,
        "warning",
        f"当期有 {receipt_count} 张已过账入库单，尚未生成智能采购凭证。" if missing_purchase_voucher else "无需补生成或已生成采购凭证。",
        "/yct/accounting",
    )

    # Surface the same hard blockers used by the actual close operation.
    from .models import AccountingPeriod
    from .service import evaluate_period_close_checks
    period_id = db.scalar(select(AccountingPeriod.id).where(
        AccountingPeriod.entity_id == entity_id, AccountingPeriod.period_ym == period))
    if period_id is not None:
        close_check = evaluate_period_close_checks(db, period_id)
        for check in close_check.checks:
            if check.blocking:
                add_check(check.code, "关账校验", check.title,
                          int(not check.passed), "error", check.detail, "/yct/accounting")

    else:
        add_check("missing_period", "关账校验", "缺少会计期间", 1, "error",
                  "请先建立当期会计期间。", "/yct/accounting")

    error_count = sum(1 for c in checks if c["status"] == "error")
    warning_count = sum(1 for c in checks if c["status"] == "warning")
    ok_count = sum(1 for c in checks if c["status"] == "ok")
    total_checks = len(checks)
    score = int(round((ok_count / total_checks) * 100)) if total_checks else 100

    return {
        "entity_id": entity_id,
        "period_ym": period,
        "ready_to_close": error_count == 0 and warning_count == 0,
        "score": score,
        "summary": {
            "total": total_checks,
            "ok": ok_count,
            "warning": warning_count,
            "error": error_count,
        },
        "checks": checks,
    }
