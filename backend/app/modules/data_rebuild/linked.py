"""ID-preserving rebuild. Historical stock and posted journal facts are never rewritten."""
from collections import defaultdict
from decimal import Decimal
from datetime import date

from sqlalchemy import select, or_, text, func
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.precision import quantize_price
from app.modules.coffee import service as coffee
from app.modules.coffee.models import (
    FifoConsumption, InventoryLot, InventoryMovement, SalesDispatch,
)
from app.modules.ledger.models import Account, ApprovalRequest, JournalEntry, JournalLine, SubledgerItem
from app.modules.treasury.models import Invoice

ZERO = Decimal("0")


def rows_snapshot(rows):
    return [{c.name: getattr(row, c.name) for c in row.__table__.columns} for row in rows]


def _decimal(value):
    return None if value is None or value == "" else Decimal(str(value))


def _patch(patches, row, values):
    changes = {key: value for key, value in values.items() if getattr(row, key) != value}
    if changes:
        patches.append((row, changes))


def invoice_patches(db: Session, old, children, records):
    """Restore descriptions only if all monetary, tax, identity and red facts agree."""
    by_key = {r["invoice_no"]: r for r in records}
    details = defaultdict(list)
    for line in children:
        details[line.invoice_id].append(line)
    patches, errors, dependencies = [], [], []
    for inv in old:
        src = by_key.get(inv.invoice_no)
        if not src:
            errors.append(f"发票 {inv.invoice_no} 在原件中不存在")
            continue
        prefix = f"发票 {inv.invoice_no}"
        expected = {
            "invoice_code": src["invoice_code"], "invoice_type": src["invoice_type"] or "数电普通发票",
            "is_red": src["is_red"], "original_invoice_no": src["original_invoice_no"] or None,
            "counterparty_name": src["counterparty_name"], "currency_code": "CNY",
            "exchange_rate": Decimal("1"), "issue_date": date.fromisoformat(src["issue_date"]),
            "period_ym": src["issue_date"][:7], "amount_excl_tax": Decimal(src["net"]),
            "tax_amount": Decimal(src["tax"]), "total_amount": Decimal(src["gross"]),
            "base_amount_excl_tax": Decimal(src["net"]), "base_tax_amount": Decimal(src["tax"]),
            "base_total_amount": Decimal(src["gross"]),
        }
        mismatches = [key for key, value in expected.items() if getattr(inv, key) != value]
        if mismatches:
            errors.append(f"{prefix} 金额、税务或身份字段不一致（{', '.join(mismatches)}），须联合财务重算")
        if src["original_invoice_no"]:
            original = db.get(Invoice, inv.original_invoice_id) if inv.original_invoice_id else None
            if (not original or original.invoice_no != src["original_invoice_no"] or original.is_red
                    or original.entity_id != inv.entity_id or original.direction != inv.direction):
                errors.append(f"{prefix} 红蓝票关系与原件不一致")
            elif original:
                dependencies.append(rows_snapshot([original])[0])
        elif inv.original_invoice_id is not None:
            errors.append(f"{prefix} 存在原件未确认的红蓝票关联")
        lines = sorted(details[inv.id], key=lambda x: x.line_no)
        if len(lines) != len(src["lines"]):
            errors.append(f"{prefix} 明细数量不同，不能保留原关联重建")
            continue
        for i, (line, source) in enumerate(zip(lines, src["lines"]), start=1):
            if (line.line_no != i or line.item_name != source["item_name"] or
                    line.tax_rate != Decimal(source["tax_rate"]) or
                    line.amount_excl_tax != Decimal(source["amount_excl_tax"]) or
                    line.tax_amount != Decimal(source["tax_amount"]) or
                    line.total_amount != Decimal(source["amount_excl_tax"]) + Decimal(source["tax_amount"]) or
                    line.quantity != _decimal(source.get("quantity")) or
                    line.unit_price != _decimal(source.get("unit_price"))):
                errors.append(f"{prefix} 第 {i} 行税额、金额或商品事实不同")
            _patch(patches, line, {"spec": source.get("spec") or None, "unit": source.get("unit") or None})
        _patch(patches, inv, {"remark": src["remark"].strip()})
    return patches, errors, dependencies


def _journal_ok(db, order, dispatch, cost, dependencies, *, allow_unposted: bool = False):
    journals = db.scalars(select(JournalEntry).where(
        JournalEntry.source_type.in_(("sales_dispatch", "sales_cost_correction")),
        JournalEntry.source_id == str(order.id)).order_by(JournalEntry.id)).all()
    dependencies.extend(rows_snapshot(journals))
    originals = [j for j in journals if j.source_type == "sales_dispatch"]
    if dispatch.journal_entry_id is None:
        if journals:
            return False
        if allow_unposted:
            return True
    elif len(originals) != 1 or dispatch.journal_entry_id != originals[0].id:
        return False
    signed = ZERO
    for j in journals:
        if (j.entity_id != order.entity_id or j.status != "posted" or j.entry_date != dispatch.dispatch_date
                or j.entry_type != "auto" or j.reversed_by_entry_id is not None or j.reverses_entry_id is not None
                or j.total_base_debit <= 0 or j.total_base_debit != j.total_base_credit):
            return False
        lines = db.execute(select(JournalLine, Account.code).join(Account, Account.id == JournalLine.account_id)
                           .where(JournalLine.entry_id == j.id).order_by(JournalLine.line_no)).all()
        dependencies.extend((rows_snapshot([ln])[0], code) for ln, code in lines)
        amount = j.total_base_debit
        actual = sorted((code, ln.base_debit, ln.base_credit, ln.currency_code,
                         ln.orig_debit, ln.orig_credit, ln.exchange_rate) for ln, code in lines)
        positive = sorted([("5401", amount, ZERO, "CNY", amount, ZERO, Decimal("1")),
                           ("1405", ZERO, amount, "CNY", ZERO, amount, Decimal("1"))])
        negative = sorted([("1405", amount, ZERO, "CNY", amount, ZERO, Decimal("1")),
                           ("5401", ZERO, amount, "CNY", ZERO, amount, Decimal("1"))])
        if actual == positive:
            signed += amount
        elif j.source_type == "sales_cost_correction" and actual == negative:
            signed -= amount
        else:
            return False
    return signed == cost


def sales_patches(db: Session, entity_id: int, batch_id: int, old, children, source_snapshot):
    """Rebuild commercial facts and dispatch aggregates, only against verified stock/COGS."""
    grouped = defaultdict(list)
    for _, source_key, norm, _, _, raw in source_snapshot:
        key = str(source_key or norm.get("source_key") or raw.get("订单号") or
                  raw.get("网店订单号") or raw.get("单据编号") or "").strip()
        grouped[key].append((norm, raw))
    details = defaultdict(list)
    for line in children:
        details[line.sales_order_id].append(line)
    patches, errors, dependencies = [], [], []
    _, minor = coffee._get_entity_and_minor(db, entity_id)
    uom_map = coffee._get_uom_map(db)
    checked_lots = set()
    for order in old:
        prefix = f"销售单 {order.order_no}"
        items = grouped.get(order.order_no)
        if not items:
            errors.append(f"{prefix} 在原件中不存在")
            continue
        try:
            src, src_lines = coffee.build_imported_sales_order(
                db, eff_entity_id=entity_id, batch_id=batch_id, order_no=order.order_no,
                items_list=items, actor_id=order.created_by, base_minor=minor,
                uom_map=uom_map, create_items=False,
            )
        except (AppError, ValueError) as exc:
            errors.append(f"{prefix} 原件解析异常：{exc}")
            continue
        if src is None:
            errors.append(f"{prefix} 原件无有效明细")
            continue
        lines = sorted(details[order.id], key=lambda x: x.line_no)
        if len(lines) != len(src_lines):
            errors.append(f"{prefix} 明细行数发生变化")
            continue
        status = order.dispatch_status
        if status not in ("pending", "dispatched", "skipped_cancelled"):
            errors.append(f"{prefix} 处于异常状态")
            continue
        if (order.order_date != src.order_date or order.currency_code != src.currency_code
                or (status == "skipped_cancelled") != (src.dispatch_status == "skipped_cancelled")):
            errors.append(f"{prefix} 日期、币种或取消状态变化，须联合财务重算")
        line_ids = [line.id for line in lines]
        # Include every matching movement even if it is malformed or belongs to another entity.
        movements = db.scalars(select(InventoryMovement).where(
            InventoryMovement.source_type == "sales_order",
            or_(InventoryMovement.source_id == str(order.id), InventoryMovement.source_line_id.in_(line_ids))
        ).order_by(InventoryMovement.id)).all()
        dispatches = db.scalars(select(SalesDispatch).where(SalesDispatch.sales_order_id == order.id)).all()
        dependencies.extend(rows_snapshot(movements))
        dependencies.extend(rows_snapshot(dispatches))
        if status == "dispatched" and len(dispatches) != 1:
            errors.append(f"{prefix} 已出库但出库单不唯一")
            continue
        if status != "dispatched" and (movements or dispatches):
            errors.append(f"{prefix} 未出库状态存在库存流水")
            continue
        dispatch = dispatches[0] if dispatches else None
        if dispatch and (dispatch.entity_id != entity_id or
                         (src.ship_date is not None and dispatch.dispatch_date != src.ship_date) or
                         (order.ship_date is not None and dispatch.dispatch_date != order.ship_date)):
            errors.append(f"{prefix} 出库日期或主体不同")
        by_line = defaultdict(list)
        for mv in movements:
            if mv.source_line_id not in line_ids or mv.source_id != str(order.id):
                errors.append(f"{prefix} 存在无法唯一匹配明细的历史流水")
            else:
                by_line[mv.source_line_id].append(mv)
        total_qty, total_cost = ZERO, ZERO
        for row, incoming in zip(lines, src_lines):
            if (row.line_no != incoming.line_no or row.item_id != incoming.item_id
                    or row.sku_code != incoming.sku_code or row.qty != incoming.qty):
                errors.append(f"{prefix} 第 {row.line_no} 行 SKU、数量或行号变化，须重算库存")
                continue
            expected_qty = coffee.sales_dispatch_qty(src, incoming) if dispatch else ZERO
            actual_qty = ZERO
            for mv in by_line[row.id]:
                if (not dispatch or mv.entity_id != entity_id or mv.warehouse_id != dispatch.warehouse_id
                        or mv.item_id != row.item_id or mv.movement_date != dispatch.dispatch_date
                        or mv.movement_type != "outbound" or mv.qty_delta >= 0 or mv.shortage_qty != 0
                        or mv.is_negative_stock or mv.total_cost < 0):
                    errors.append(f"{prefix} 第 {row.line_no} 行库存事实异常或暂估成本")
                    continue
                consumption = db.execute(select(FifoConsumption, InventoryLot)
                    .join(InventoryLot, InventoryLot.id == FifoConsumption.lot_id)
                    .where(FifoConsumption.movement_id == mv.id)
                    .order_by(FifoConsumption.id)).all()
                dependencies.extend((rows_snapshot([part])[0], rows_snapshot([lot])[0]) for part, lot in consumption)
                qty = sum((part.qty_consumed for part, _ in consumption), ZERO)
                cost = sum((part.cost_total for part, _ in consumption), ZERO)
                if (qty != -mv.qty_delta or cost != mv.total_cost
                    or mv.unit_cost != quantize_price(cost / -mv.qty_delta) or any(
                    lot.entity_id != entity_id or lot.warehouse_id != mv.warehouse_id
                    or lot.item_id != mv.item_id or lot.receipt_date > mv.movement_date
                    or lot.inventory_type != mv.inventory_type or part.unit_cost != lot.unit_cost
                    or part.qty_consumed <= 0 or part.cost_total < 0 for part, lot in consumption)):
                    errors.append(f"{prefix} 第 {row.line_no} 行 库存批次扣减数量或成本与现有库存流水不平")
                for part, lot in consumption:
                    if lot.id not in checked_lots:
                        checked_lots.add(lot.id)
                        allocated = db.scalar(select(func.coalesce(func.sum(FifoConsumption.qty_consumed), 0))
                                              .where(FifoConsumption.lot_id == lot.id)) or ZERO
                        dependencies.append({"lot_id": lot.id, "total_consumed": allocated})
                        if allocated + lot.remaining_qty != lot.original_qty:
                            errors.append(f"{prefix} 库存批次 {lot.lot_no} 原始量、扣减量与剩余量不平")
                actual_qty += -mv.qty_delta
                total_cost += cost
            if actual_qty != expected_qty:
                errors.append(f"{prefix} 第 {row.line_no} 行原件实发量和库存流水不一致")
            total_qty += actual_qty
            _patch(patches, row, {"goods_name": incoming.goods_name, "actual_outbound_qty": incoming.actual_outbound_qty,
                                  "unit_price": incoming.unit_price, "line_amount": incoming.line_amount})
        order_ids = [str(order.id), *map(str, line_ids), *[str(d.id) for d in dispatches]]
        for model, type_col, id_col in ((ApprovalRequest, ApprovalRequest.target_type, ApprovalRequest.target_id),
                                       (SubledgerItem, SubledgerItem.source_type, SubledgerItem.source_id)):
            if db.scalar(select(model.id).where(type_col.in_(("sales_order", "sales_order_ledger", "sales_order_line", "sales_dispatch")),
                                                id_col.in_(order_ids)).limit(1)):
                errors.append(f"{prefix} 存在其他财务审批或核销关联")
        if db.scalar(select(JournalEntry.id).where(JournalEntry.source_type.in_(
                ("sales_order", "sales_order_ledger", "sales_order_line")),
                JournalEntry.source_id.in_(order_ids)).limit(1)):
            errors.append(f"{prefix} 存在非出库成本凭证")
        if db.scalar(text("SELECT id FROM invoices WHERE entity_id = :eid AND source_order_refs ? :ref LIMIT 1"),
                     {"eid": entity_id, "ref": order.order_no}):
            errors.append(f"{prefix} 存在发票订单引用，须先联合财务核验")
        if dispatch:
            if total_qty <= 0 or not _journal_ok(db, order, dispatch, total_cost, dependencies):
                errors.append(f"{prefix} 出库成本和原记账凭证不一致")
            _patch(patches, dispatch, {"total_qty": total_qty, "total_cogs_cost": total_cost, "has_negative_stock": False})
        elif db.scalar(select(JournalEntry.id).where(JournalEntry.source_type.in_(("sales_dispatch", "sales_cost_correction")),
                                                  JournalEntry.source_id == str(order.id)).limit(1)):
            errors.append(f"{prefix} 无出库单但存在成本凭证")
        values = {"platform": src.platform, "shop_name": src.shop_name, "order_status": src.order_status,
                  "total_sales_amount": src.total_sales_amount, "total_paid_amount": src.total_paid_amount,
                  "raw_31_json": src.raw_31_json}
        if src.ship_date is not None and not dispatch:
            values["ship_date"] = src.ship_date
        _patch(patches, order, values)
    return patches, errors, dependencies
