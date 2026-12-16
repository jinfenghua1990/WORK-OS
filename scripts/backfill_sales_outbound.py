"""Historical dry-run only. No stock or journals may be posted by this script.

The old monthly replay did not create the required per-order SalesDispatch record.
Use the normal sales dispatch API with verified actual quantities and dates for posting.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.modules.coffee.models import (
    InventoryMovement,
    Warehouse,
    Item,
    SalesOrderLedger,
    SalesOrderLedgerLine,
)
from app.modules.coffee.service import _execute_outbound_fifo, sales_dispatch_qty, _check_inventory_period
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Currency, Entity, User

APPLY = "--apply" in sys.argv
WAREHOUSE_ID = 1
OUTBOUND_STATUSES = ("已完成", "发货在途")


def main() -> int:
    if APPLY:
        print("ERROR: legacy replay cannot create verified sales dispatch documents; use the normal dispatch API.")
        return 2
    with SessionLocal() as db:
        warehouse = db.get(Warehouse, WAREHOUSE_ID)
        if not warehouse or not warehouse.is_active:
            print("ERROR: warehouse unavailable")
            return 1
        entity = db.scalar(select(Entity).where(Entity.is_active.is_(True), Entity.id == warehouse.entity_id))
        if not entity:
            print("ERROR: no active entity")
            return 1
        user = db.execute(select(User).where(User.is_active.is_(True)).order_by(User.id)).scalars().first()
        if not user:
            print("ERROR: no active user")
            return 1
        actor = CurrentUser(
            id=user.id,
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            roles=frozenset({"admin"}),
            ip_address="127.0.0.1",
        )
        curr = db.execute(select(Currency).where(Currency.code == entity.base_currency)).scalar_one_or_none()
        base_minor = curr.minor_unit if curr else 2

        items = {i.id: i for i in db.execute(select(Item).where(Item.entity_id == entity.id)).scalars().all()}
        orders = db.execute(
            select(SalesOrderLedger)
            .where(SalesOrderLedger.entity_id == entity.id, SalesOrderLedger.dispatch_status == "pending",
                   SalesOrderLedger.order_status.in_(OUTBOUND_STATUSES))
            .order_by(SalesOrderLedger.order_date, SalesOrderLedger.id).with_for_update()
        ).scalars().all()

        print(f"entity      : {entity.name} ({entity.base_currency})")
        print(f"orders      : {len(orders)} (status in {OUTBOUND_STATUSES})")
        print(f"warehouse   : {WAREHOUSE_ID}")
        print(f"mode        : {'APPLY' if APPLY else 'DRY-RUN (full simulation, rolled back)'}")
        print("-" * 100)

        monthly_cost: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        monthly_qty: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
        done = skipped = failed = 0
        neg_orders = 0
        total_cost = Decimal("0")
        total_qty = Decimal("0")
        fail_samples: list[str] = []

        for order in orders:
            already = db.execute(
                select(func.count()).select_from(InventoryMovement).where(
                    InventoryMovement.source_type == "sales_order",
                    InventoryMovement.source_id == str(order.id),
                )
            ).scalar_one()
            if already:
                skipped += 1
                continue

            lines = db.execute(
                select(SalesOrderLedgerLine)
                .where(SalesOrderLedgerLine.sales_order_id == order.id)
                .order_by(SalesOrderLedgerLine.line_no)
            ).scalars().all()
            if not lines:
                skipped += 1
                continue

            out_date = order.ship_date
            if out_date is None:
                skipped += 1
                continue
            ym = out_date.strftime("%Y-%m")
            order_cost = Decimal("0")
            order_qty = Decimal("0")
            order_neg = False

            try:
                with db.begin_nested():
                    _check_inventory_period(db, entity.id, out_date)
                    for ln in lines:
                        item = items.get(ln.item_id)
                        qty = sales_dispatch_qty(order, ln)
                        if not qty:
                            continue
                        if not item or not item.is_active:
                            raise ValueError(f"Invalid item: {ln.sku_code}")
                        mv, cost = _execute_outbound_fifo(
                            db,
                            entity_id=entity.id,
                            warehouse_id=WAREHOUSE_ID,
                            item=item,
                            movement_date=out_date,
                            qty=qty,
                            source_line_id=ln.id,
                            idempotency_key=f"sales_out:{ln.id}",
                            movement_type="outbound",
                            allow_negative=True,
                            source_type="sales_order",
                            source_id=str(order.id),
                            note=f"销售出库 {order.order_no}",
                            actor=actor,
                            base_minor=base_minor,
                            receipt_cutoff=True,
                        )
                        order_cost += cost
                        order_qty += qty
                        if mv.is_negative_stock:
                            order_neg = True
                    if not order_qty:
                        skipped += 1
                        continue
                    order.dispatch_status = "dispatched"
                monthly_cost[ym] += order_cost
                monthly_qty[ym] += order_qty
                total_cost += order_cost
                total_qty += order_qty
                if order_neg:
                    neg_orders += 1
                done += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                if len(fail_samples) < 5:
                    fail_samples.append(f"{order.order_no}: {type(exc).__name__}: {exc}")

        print(f"orders done : {done}")
        print(f"orders skip : {skipped} (already had movements)")
        print(f"orders fail : {failed}")
        print(f"qty out     : {total_qty}")
        print(f"total cost  : {total_cost}")
        print(f"neg-stock orders: {neg_orders}")
        if fail_samples:
            print("fail samples:")
            for s in fail_samples:
                print("  ", s)
        print("-" * 100)
        print(f"{'month':<9}{'qty':>12}{'cost':>16}")
        for ym in sorted(monthly_cost):
            print(f"{ym:<9}{monthly_qty[ym]:>12}{monthly_cost[ym]:>16}")

        if failed:
            db.rollback()
            print("No changes saved because order replay failed.")
            return 2
        db.rollback()
        print("-" * 100)
        print("DRY-RUN: all movements rolled back, nothing written.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
