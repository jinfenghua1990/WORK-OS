"""VAT and surcharge working-paper summary (zero migration, read-only calculation).

Rates are explicitly parameterized and never pretend to be official tax-bureau filings.
"""
import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.coffee.models import SalesOrderLedger
from .models import Invoice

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


def get_vat_summary(
    db: Session,
    entity_id: int,
    period_ym: str,
    urban_tax_rate: Decimal = Decimal("0.07"),
    edu_rate: Decimal = Decimal("0.03"),
    local_edu_rate: Decimal = Decimal("0.02"),
    surcharge_half_relief: bool = False,
) -> dict:
    period = period_ym.strip()
    start, end = _period_bounds(period)

    invoices = list(
        db.scalars(
            select(Invoice).where(Invoice.entity_id == entity_id)
        )
    )

    out_blue_excl = out_blue_tax = out_blue_total = ZERO
    out_red_excl = out_red_tax = out_red_total = ZERO
    out_count = out_red_count = 0

    in_deduct_excl = in_deduct_tax = in_deduct_total = ZERO
    in_pending_tax = in_pending_total = ZERO
    in_nondeduct_tax = in_nondeduct_total = ZERO
    in_deduct_count = in_pending_count = in_nondeduct_count = 0
    in_cross_period_count = 0

    rate_buckets: dict[str, dict] = {}

    for inv in invoices:
        if inv.tax_status == "void":
            continue

        if inv.direction == "output" and inv.period_ym == period:
            out_count += 1
            if inv.is_red:
                out_red_count += 1
                out_red_excl += inv.amount_excl_tax
                out_red_tax += inv.tax_amount
                out_red_total += inv.total_amount
            else:
                out_blue_excl += inv.amount_excl_tax
                out_blue_tax += inv.tax_amount
                out_blue_total += inv.total_amount

            if inv.amount_excl_tax != ZERO:
                eff_rate = ((inv.tax_amount / inv.amount_excl_tax) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                rate_label = f"{eff_rate}%"
            else:
                rate_label = "0.00%"
            b = rate_buckets.setdefault(
                rate_label,
                {"rate": rate_label, "count": 0, "excl_tax": ZERO, "tax": ZERO, "total": ZERO},
            )
            b["count"] += 1
            b["excl_tax"] += inv.amount_excl_tax
            b["tax"] += inv.tax_amount
            b["total"] += inv.total_amount

        elif inv.direction == "input":
            cert_period = inv.tax_cert_period_ym or inv.period_ym
            if inv.tax_status == "verified_deductible" and cert_period == period:
                in_deduct_count += 1
                in_deduct_excl += inv.amount_excl_tax
                in_deduct_tax += inv.tax_amount
                in_deduct_total += inv.total_amount
                if inv.period_ym != period:
                    in_cross_period_count += 1
            elif inv.tax_status == "pending" and inv.period_ym == period:
                in_pending_count += 1
                in_pending_tax += inv.tax_amount
                in_pending_total += inv.total_amount
            elif inv.tax_status == "non_deductible" and inv.period_ym == period:
                in_nondeduct_count += 1
                in_nondeduct_tax += inv.tax_amount
                in_nondeduct_total += inv.total_amount

    out_net_excl = out_blue_excl + out_red_excl
    out_net_tax = out_blue_tax + out_red_tax
    out_net_total = out_blue_total + out_red_total

    net_vat = out_net_tax - in_deduct_tax
    payable_vat = _q2(net_vat) if net_vat > ZERO else ZERO
    credit_carryforward = _q2(-net_vat) if net_vat < ZERO else ZERO

    relief_factor = Decimal("0.5") if surcharge_half_relief else Decimal("1")
    urban_tax = _q2(payable_vat * urban_tax_rate * relief_factor)
    edu_surcharge = _q2(payable_vat * edu_rate * relief_factor)
    local_edu_surcharge = _q2(payable_vat * local_edu_rate * relief_factor)
    total_surcharges = urban_tax + edu_surcharge + local_edu_surcharge

    # Coffee sales ledger reference (non-cancelled orders in period)
    sales_row = db.execute(
        select(
            func.count(SalesOrderLedger.id),
            func.coalesce(func.sum(SalesOrderLedger.total_sales_amount), 0),
        ).where(
            SalesOrderLedger.entity_id == entity_id,
            SalesOrderLedger.order_date >= start,
            SalesOrderLedger.order_date <= end,
            SalesOrderLedger.dispatch_status != "skipped_cancelled",
        )
    ).one()
    sales_order_count = int(sales_row[0] or 0)
    sales_order_total = _q2(Decimal(str(sales_row[1] or 0)))

    return {
        "entity_id": entity_id,
        "period_ym": period,
        "output": {
            "count": out_count,
            "red_count": out_red_count,
            "blue_excl_tax": _money(out_blue_excl),
            "blue_tax": _money(out_blue_tax),
            "blue_total": _money(out_blue_total),
            "red_excl_tax": _money(out_red_excl),
            "red_tax": _money(out_red_tax),
            "red_total": _money(out_red_total),
            "net_excl_tax": _money(out_net_excl),
            "net_tax": _money(out_net_tax),
            "net_total": _money(out_net_total),
            "by_rate": [
                {
                    "rate": v["rate"],
                    "count": v["count"],
                    "excl_tax": _money(v["excl_tax"]),
                    "tax": _money(v["tax"]),
                    "total": _money(v["total"]),
                }
                for v in sorted(rate_buckets.values(), key=lambda x: x["rate"])
            ],
        },
        "input": {
            "deductible_count": in_deduct_count,
            "deductible_excl_tax": _money(in_deduct_excl),
            "deductible_tax": _money(in_deduct_tax),
            "deductible_total": _money(in_deduct_total),
            "cross_period_deductible_count": in_cross_period_count,
            "pending_count": in_pending_count,
            "pending_tax": _money(in_pending_tax),
            "pending_total": _money(in_pending_total),
            "non_deductible_count": in_nondeduct_count,
            "non_deductible_tax": _money(in_nondeduct_tax),
            "non_deductible_total": _money(in_nondeduct_total),
        },
        "vat": {
            "payable_vat": _money(payable_vat),
            "credit_carryforward": _money(credit_carryforward),
            "total_tax_and_surcharges": _money(payable_vat + total_surcharges),
        },
        "surcharges": {
            "urban_tax_rate": str(urban_tax_rate),
            "edu_rate": str(edu_rate),
            "local_edu_rate": str(local_edu_rate),
            "half_relief": surcharge_half_relief,
            "urban_tax": _money(urban_tax),
            "edu_surcharge": _money(edu_surcharge),
            "local_edu_surcharge": _money(local_edu_surcharge),
            "total_surcharges": _money(total_surcharges),
        },
        "sales_reference": {
            "coffee_order_count": sales_order_count,
            "coffee_sales_total": _money(sales_order_total),
            "unbilled_reference": _money(sales_order_total - _q2(out_net_total)),
        },
        "note": "本表为内部测算底稿，正式纳税申报及税率适用以电子税务局核定为准。",
    }
