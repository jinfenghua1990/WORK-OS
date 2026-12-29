"""Financial-level inventory (进销存) summary table by inventory category (zero migration)."""
from __future__ import annotations

import calendar
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.coffee.models import InventoryMovement, SalesOrderLedger

ZERO = Decimal("0.00")
CENT = Decimal("0.01")

CAT_LABELS = {
    "finished": "正品（1405 库存商品）",
    "consumable": "耗材/包材（1403 原材料）",
}
CAT_ORDER = ("finished", "consumable")


def _q2(val: Decimal | None) -> Decimal:
    return (val or ZERO).quantize(CENT, rounding=ROUND_HALF_UP)


def _money(val: Decimal | None) -> str:
    return f"{_q2(val):.2f}"


def _qty(val: Decimal | None) -> str:
    v = (val or ZERO).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{v:.0f}" if v == v.to_integral_value() else f"{v:.2f}"


def _period_bounds(period_ym: str | None) -> tuple[date | None, date | None]:
    p = (period_ym or "").strip()
    if not p:
        return None, None
    try:
        y_s, m_s = p.split("-")
        y, m = int(y_s), int(m_s)
        if not (1900 <= y <= 2100 and 1 <= m <= 12):
            raise ValueError
    except ValueError as exc:
        raise AppError("PERIOD_INVALID", "会计期间格式应为 YYYY-MM", status_code=422) from exc
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def inbound_activity():
    """A reversal reduces its original column, including returns of consumed packaging."""
    return (InventoryMovement.qty_delta >= 0) != (InventoryMovement.movement_type == "reversal")


def inventory_activity(db: Session, entity_id: int) -> list[dict]:
    """Daily net quantities and packaging cost, independent of the movement list page size."""
    mv = InventoryMovement
    packaging_return = and_(mv.movement_type == "reversal", mv.source_type == "goods_receipt_reversal",
                            mv.inventory_type == "consumable", mv.qty_delta > 0)
    stmt = (
        select(
            mv.movement_date, mv.item_id,
            func.sum(case((inbound_activity(), mv.qty_delta), else_=0)),
            func.sum(case((inbound_activity(), 0), else_=-mv.qty_delta)),
            func.sum(case(((mv.movement_type == "packaging_use") | packaging_return, mv.total_cost), else_=0)),
        )
        .where(mv.entity_id == entity_id)
        .group_by(mv.movement_date, mv.item_id)
        .order_by(mv.movement_date, mv.item_id)
    )
    return [
        dict(movement_date=day.isoformat(), item_id=item, in_qty=str(in_qty),
             out_qty=str(out_qty), packaging_cost=str(pkg))
        for day, item, in_qty, out_qty, pkg in db.execute(stmt)
    ]


def get_inventory_summary(
    db: Session,
    entity_id: int | None = None,
    period_ym: str | None = None,
) -> dict:
    start, end = _period_bounds(period_ym)

    stmt = select(InventoryMovement, inbound_activity())
    if entity_id is not None:
        stmt = stmt.where(InventoryMovement.entity_id == entity_id)
    if end is not None:
        stmt = stmt.where(InventoryMovement.movement_date <= end)

    buckets: dict[str, dict[str, Decimal]] = {
        c: {
            "open_qty": ZERO,
            "open_amt": ZERO,
            "in_qty": ZERO,
            "in_amt": ZERO,
            "out_qty": ZERO,
            "out_amt": ZERO,
        }
        for c in CAT_ORDER
    }

    for mv, is_inbound in db.execute(stmt):
        cat = mv.inventory_type if mv.inventory_type in buckets else "finished"
        b = buckets[cat]
        qty = mv.qty_delta or ZERO
        # total_cost is signed or positive depending on movement; align sign with qty_delta
        cost_abs = abs(mv.total_cost or ZERO)
        signed_cost = cost_abs if qty >= 0 else -cost_abs

        if start is not None and mv.movement_date < start:
            b["open_qty"] += qty
            b["open_amt"] += signed_cost
        elif is_inbound:
            b["in_qty"] += qty
            b["in_amt"] += signed_cost
        else:
            b["out_qty"] -= qty
            b["out_amt"] -= signed_cost

    rows = []
    tot = {k: ZERO for k in ("open_qty", "open_amt", "in_qty", "in_amt", "out_qty", "out_amt", "end_qty", "end_amt")}
    for cat in CAT_ORDER:
        b = buckets[cat]
        end_qty = b["open_qty"] + b["in_qty"] - b["out_qty"]
        end_amt = b["open_amt"] + b["in_amt"] - b["out_amt"]
        rows.append(
            {
                "key": cat,
                "category": CAT_LABELS[cat],
                "open_qty": _qty(b["open_qty"]),
                "open_amt": _money(b["open_amt"]),
                "in_qty": _qty(b["in_qty"]),
                "in_amt": _money(b["in_amt"]),
                "out_qty": _qty(b["out_qty"]),
                "out_amt": _money(b["out_amt"]),
                "end_qty": _qty(end_qty),
                "end_amt": _money(end_amt),
            }
        )
        for k in ("open_qty", "open_amt", "in_qty", "in_amt", "out_qty", "out_amt"):
            tot[k] += b[k]
        tot["end_qty"] += end_qty
        tot["end_amt"] += end_amt

    rows.append(
        {
            "key": "total",
            "category": "合计",
            "open_qty": _qty(tot["open_qty"]),
            "open_amt": _money(tot["open_amt"]),
            "in_qty": _qty(tot["in_qty"]),
            "in_amt": _money(tot["in_amt"]),
            "out_qty": _qty(tot["out_qty"]),
            "out_amt": _money(tot["out_amt"]),
            "end_qty": _qty(tot["end_qty"]),
            "end_amt": _money(tot["end_amt"]),
            "is_total": True,
        }
    )

    # Sales order total reference (non-cancelled)
    s_stmt = select(
        func.count(SalesOrderLedger.id),
        func.coalesce(func.sum(SalesOrderLedger.total_sales_amount), 0),
    ).where(SalesOrderLedger.dispatch_status != "skipped_cancelled")
    if entity_id is not None:
        s_stmt = s_stmt.where(SalesOrderLedger.entity_id == entity_id)
    if start is not None and end is not None:
        s_stmt = s_stmt.where(SalesOrderLedger.order_date >= start, SalesOrderLedger.order_date <= end)
    s_row = db.execute(s_stmt).one()

    return {
        "entity_id": entity_id,
        "period_ym": (period_ym or "").strip() or None,
        "kpi": {
            "purchase_in_amt": _money(tot["in_amt"]),
            "sales_order_count": int(s_row[0] or 0),
            "sales_order_amt": _money(Decimal(str(s_row[1] or 0))),
            "outbound_cost_amt": _money(tot["out_amt"]),
            "ending_inventory_qty": _qty(tot["end_qty"]),
            "ending_inventory_amt": _money(tot["end_amt"]),
        },
        "rows": rows,
    }
