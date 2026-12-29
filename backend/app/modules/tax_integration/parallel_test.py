"""Read-only WORK-OS vs LemonCloud parallel accounting & invoice calculation test.

Follows 《小企业会计准则》 account codes (5001 / 5401 / 5601 / 5602 / 5603 / 3103).
Never executes formal invoice issuance or writes to LemonCloud / production ledger.
"""
from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session, aliased

from app.core.errors import AppError
from app.modules.coffee.models import GoodsReceipt, GoodsReceiptLine, InventoryMovement, SalesOrderLedger
from app.modules.ledger.account_codes import (
    COST_MAIN,
    EXPENSE_ADMIN,
    EXPENSE_FINANCE,
    EXPENSE_SALES,
    REVENUE_MAIN,
)
from app.modules.ledger.models import JournalEntry
from app.modules.treasury.models import BankTransaction, Invoice
from . import lemon_read

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def _q2(val: Decimal | None) -> Decimal:
    return (val or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)


def _money(val: Decimal | None) -> str:
    return f"{_q2(val):.2f}"


def _period_bounds(period_ym: str) -> tuple[date, date]:
    try:
        y_s, m_s = period_ym.strip().split("-")
        y, m = int(y_s), int(m_s)
        if not (1900 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except ValueError as exc:
        raise AppError("PERIOD_INVALID", "会计期间格式应为 YYYY-MM", status_code=422) from exc
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def _try_lemon_snapshot(entity, period_ym: str) -> dict:
    """Best-effort strictly read-only snapshot from LemonCloud for comparison."""
    try:
        periods = lemon_read.read_finance(entity)
        target_y, target_m = int(period_ym[:4]), int(period_ym[5:7])
        matched = next(
            (p for p in periods if int(p["year"]) == target_y and int(p["month"]) == target_m),
            None,
        )
        if not matched:
            return {"status": "period_not_found", "message": f"柠檬云绑定账套中无期间 {period_ym}"}

        pid = int(matched["id"])
        tb_rows = lemon_read.read_finance(entity, pid)
        vouchers = lemon_read.read_report(entity, "vouchers", pid, page=1)

        def _sum_period_amount(code_prefix: str, side: str) -> Decimal:
            total = ZERO
            col = "本期发生-借方" if side == "debit" else "本期发生-贷方"
            for r in tb_rows:
                code = str(r.get("科目编码") or "").strip()
                if code.startswith(code_prefix):
                    raw = str(r.get(col) or "0").replace(",", "").strip()
                    if raw:
                        total += Decimal(raw)
            return _q2(total)

        rev = _sum_period_amount(REVENUE_MAIN, "credit")
        cost = _sum_period_amount(COST_MAIN, "debit")
        exp = (
            _sum_period_amount(EXPENSE_SALES, "debit")
            + _sum_period_amount(EXPENSE_ADMIN, "debit")
            + _sum_period_amount(EXPENSE_FINANCE, "debit")
        )
        return {
            "status": "ok",
            "period_id": pid,
            "voucher_count": int(vouchers.get("total") or 0),
            "revenue": _money(rev),
            "cost": _money(cost),
            "expenses": _money(exp),
            "profit": _money(rev - cost - exp),
        }
    except AppError as exc:
        return {"status": "unavailable", "message": exc.message}
    except Exception:
        return {"status": "unavailable", "message": "柠檬云只读对照暂不可用（本机未登录或网络受限）"}


def _active_outbound(db: Session, eid: int, start: date, end: date) -> tuple[int, Decimal]:
    reversal = aliased(InventoryMovement)
    outbound_row = db.execute(
        select(
            func.count(InventoryMovement.id),
            func.coalesce(func.sum(func.abs(InventoryMovement.total_cost)), 0),
        ).where(
            InventoryMovement.entity_id == eid,
            InventoryMovement.movement_date >= start,
            InventoryMovement.movement_date <= end,
            InventoryMovement.movement_type == "outbound",
            ~select(reversal.id).where(
                reversal.entity_id == InventoryMovement.entity_id,
                reversal.movement_type == "reversal",
                reversal.idempotency_key == "sd_rev:" + cast(InventoryMovement.id, String),
            ).exists(),
        )
    ).one()
    outbound_count = int(outbound_row[0] or 0)
    outbound_cost = _q2(Decimal(str(outbound_row[1] or 0)))
    return outbound_count, outbound_cost


def run_parallel_test(db: Session, entity, period_ym: str) -> dict:
    period = period_ym.strip()
    start, end = _period_bounds(period)
    eid = entity.id

    # 1. Sales ledger (coffee)
    sales_row = db.execute(
        select(
            func.count(SalesOrderLedger.id),
            func.coalesce(func.sum(SalesOrderLedger.total_sales_amount), 0),
        ).where(
            SalesOrderLedger.entity_id == eid,
            SalesOrderLedger.order_date >= start,
            SalesOrderLedger.order_date <= end,
            SalesOrderLedger.dispatch_status != "skipped_cancelled",
        )
    ).one()
    sales_count = int(sales_row[0] or 0)
    sales_total = _q2(Decimal(str(sales_row[1] or 0)))

    # 2. Actual outbound COGS (FIFO InventoryMovement.movement_type == 'outbound') + purchase receipt reference
    outbound_count, outbound_cost = _active_outbound(db, eid, start, end)

    receipt_row = db.execute(
        select(
            func.count(GoodsReceiptLine.id),
            func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0),
        )
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
        .where(
            GoodsReceipt.entity_id == eid,
            GoodsReceipt.period_ym == period,
            GoodsReceipt.status == "posted",
        )
    ).one()
    receipt_cost = _q2(Decimal(str(receipt_row[1] or 0)))

    # 3. Invoices & simulated invoice-draft calculation check
    invs = list(
        db.scalars(
            select(Invoice).where(
                Invoice.entity_id == eid,
                Invoice.period_ym == period,
                Invoice.tax_status != "void",
            )
        )
    )
    out_excl = out_tax = out_total = ZERO
    in_excl = in_tax = in_total = ZERO
    out_count = in_count = draft_calc_mismatch = 0

    for inv in invs:
        if _q2(inv.amount_excl_tax + inv.tax_amount) != _q2(inv.total_amount):
            draft_calc_mismatch += 1
        if inv.direction == "output":
            out_count += 1
            out_excl += inv.amount_excl_tax
            out_tax += inv.tax_amount
            out_total += inv.total_amount
        elif inv.direction == "input":
            in_count += 1
            in_excl += inv.amount_excl_tax
            in_tax += inv.tax_amount
            in_total += inv.total_amount

    # 4. Bank transactions
    bank_in = _q2(
        db.scalar(
            select(func.coalesce(func.sum(BankTransaction.amount), 0)).where(
                BankTransaction.entity_id == eid,
                BankTransaction.period_ym == period,
                BankTransaction.direction == "in",
            )
        )
    )
    bank_out = _q2(
        db.scalar(
            select(func.coalesce(func.sum(BankTransaction.amount), 0)).where(
                BankTransaction.entity_id == eid,
                BankTransaction.period_ym == period,
                BankTransaction.direction == "out",
            )
        )
    )

    # 5. Local vouchers
    v_row = db.execute(
        select(
            func.count(JournalEntry.id),
            func.coalesce(func.sum(JournalEntry.total_base_debit), 0),
            func.coalesce(func.sum(JournalEntry.total_base_credit), 0),
        ).where(
            JournalEntry.entity_id == eid,
            JournalEntry.period_ym == period,
            JournalEntry.status != "reversed",
        )
    ).one()
    local_voucher_count = int(v_row[0] or 0)
    local_debit = _q2(Decimal(str(v_row[1] or 0)))
    local_credit = _q2(Decimal(str(v_row[2] or 0)))

    lemon = _try_lemon_snapshot(entity, period)
    lemon_ok = lemon.get("status") == "ok"

    def _diff(w_val: Decimal, l_key: str) -> tuple[str | None, str | None, str]:
        if not lemon_ok or l_key not in lemon:
            return None, None, "pending_lemon"
        l_val = Decimal(str(lemon[l_key]))
        diff = _q2(w_val - l_val)
        return _money(l_val), _money(diff), ("match" if diff == ZERO else "diff")

    w_profit = _q2(out_excl - outbound_cost)
    sales_l, sales_d, sales_s = _diff(sales_total, "revenue")
    rev_l, rev_d, rev_s = _diff(out_excl, "revenue")
    cost_l, cost_d, cost_s = _diff(outbound_cost, "cost")
    prof_l, prof_d, prof_s = _diff(w_profit, "profit")

    comparisons = [
        {
            "key": "sales_ledger",
            "item": "销售收入（咖啡业务单据参考）",
            "workos_value": _money(sales_total),
            "lemon_value": sales_l,
            "diff": sales_d,
            "status": sales_s,
            "note": f"有效销售单 {sales_count} 笔（含税）",
        },
        {
            "key": "output_revenue",
            "item": f"销项不含税收入（{REVENUE_MAIN} 主营业务收入）",
            "workos_value": _money(out_excl),
            "lemon_value": rev_l,
            "diff": rev_d,
            "status": rev_s,
            "note": f"销项发票 {out_count} 张",
        },
        {
            "key": "cost_main",
            "item": f"销售出库成本（{COST_MAIN} 主营业务成本）",
            "workos_value": _money(outbound_cost),
            "lemon_value": cost_l,
            "diff": cost_d,
            "status": cost_s,
            "note": f"已确认出库 {outbound_count} 笔（同期采购入库参考 {_money(receipt_cost)}）",
        },
        {
            "key": "input_tax",
            "item": "进项税额（发票汇总）",
            "workos_value": _money(in_tax),
            "lemon_value": None,
            "diff": None,
            "status": "pending_lemon",
            "note": f"进项发票 {in_count} 张，不含税 {_money(in_excl)}",
        },
        {
            "key": "output_tax",
            "item": "销项税额（发票汇总）",
            "workos_value": _money(out_tax),
            "lemon_value": None,
            "diff": None,
            "status": "pending_lemon",
            "note": f"价税合计 {_money(out_total)}",
        },
        {
            "key": "bank_flow",
            "item": "银行流水收 / 支",
            "workos_value": f"{_money(bank_in)} / {_money(bank_out)}",
            "lemon_value": None,
            "diff": None,
            "status": "local_only",
            "note": "以手动上传银行流水为准",
        },
        {
            "key": "vouchers",
            "item": "会计凭证数量（张）",
            "workos_value": str(local_voucher_count),
            "lemon_value": str(lemon["voucher_count"]) if lemon_ok else None,
            "diff": str(local_voucher_count - lemon["voucher_count"]) if lemon_ok else None,
            "status": ("match" if lemon_ok and local_voucher_count == lemon["voucher_count"] else ("diff" if lemon_ok else "pending_lemon")),
            "note": f"本地借/贷合计 {_money(local_debit)} / {_money(local_credit)}",
        },
        {
            "key": "profit",
            "item": "毛利参考（不含税销项 - 入库成本）",
            "workos_value": _money(w_profit),
            "lemon_value": prof_l,
            "diff": prof_d,
            "status": prof_s,
            "note": "小企业会计准则口径对照",
        },
    ]

    return {
        "entity_id": eid,
        "entity_name": entity.name,
        "period_ym": period,
        "accounting_standard": "小企业会计准则",
        "lemon": lemon,
        "invoice_draft_check": {
            "checked_count": len(invs),
            "mismatch_count": draft_calc_mismatch,
            "all_balanced": draft_calc_mismatch == 0,
            "formal_issue_executed": False,
            "note": "仅校验不含税金额 + 税额 = 价税合计的计算逻辑，不执行正式数电开票。",
        },
        "comparisons": comparisons,
    }
