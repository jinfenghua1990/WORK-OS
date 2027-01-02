"""Explicit invoice-confirmed repricing; posted entries are preserved with balanced adjustments."""
from uuid import uuid4
from collections import defaultdict
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.precision import quantize_money as money, quantize_price as price
from app.modules.foundation.service import write_audit_log
from app.modules.treasury.models import Invoice
from app.modules.ledger import service as ledger
from app.modules.ledger.schemas import JournalEntryCreateRequest, JournalLineIn
from . import service as inventory
from .finance_recon_service import build_reconciliation_detail, _invoice_available_amount
from .models import (PurchaseSource, GoodsReceipt, GoodsReceiptLine, InventoryLot,
                     InventoryMovement, FifoConsumption, CoffeePurchaseFinanceLink,
                     SalesDispatch, SalesOrderLedger, Item)

ZERO = Decimal("0")
COST_CORRECTION_FINANCE_ROLES = {"owner", "finance_approver", "finance_clerk"}


def reject(message):
    raise AppError("COST_CORRECTION_BLOCKED", message, status_code=409)


def _authorize_cost_correction(db: Session, actor, entity_id: int, *, is_qty_correction: bool, scope_verified: bool):
    if is_qty_correction:
        if "owner" not in actor.roles:
            raise AppError("FORBIDDEN", "采购历史数量更正暂仅系统管理员可操作", status_code=403)
        return
    if scope_verified or (actor.roles & COST_CORRECTION_FINANCE_ROLES):
        return
    if "ops_clerk" in actor.roles:
        from app.modules.business_bridge.models import scope
        from app.modules.foundation.models import BusinessLine
        has_scope = db.execute(
            select(scope.c.user_id)
            .join(BusinessLine, BusinessLine.id == scope.c.business_line_id)
            .where(
                scope.c.user_id == actor.id,
                scope.c.entity_id == entity_id,
                scope.c.can_classify.is_(True),
                BusinessLine.code == "coffee",
                BusinessLine.is_active.is_(True),
            )
            .limit(1)
        ).first()
        if has_scope:
            return
    raise AppError("FORBIDDEN", "当前账号没有咖啡采购成本修正权限", status_code=403)


def allocate_line_costs(lines, target, line_overrides=None):
    """Apportion cents proportionally or by explicit per-line overrides with exact total conservation."""
    target = money(target)
    if target <= 0:
        reject("采购成本或发票金额无有效正数，不能自动分摊")
    if line_overrides is not None:
        if len(line_overrides) != len(lines):
            reject("手工分摊明细行数与入库明细不一致，请刷新核对")
        override_map = {}
        for item in line_overrides:
            lid = item.line_id
            if lid in override_map:
                reject("手工分摊明细行重复")
            amt = money(item.amount)
            if amt < 0 or amt != item.amount:
                reject("手工分摊金额必须为非负数且精确到分")
            override_map[lid] = amt
        if set(override_map.keys()) != {ln.id for ln in lines}:
            reject("手工分摊明细行与入库明细不匹配，请刷新核对")
        if money(sum(override_map.values(), ZERO)) != target:
            reject("手工分摊明细金额合计必须精确等于目标发票总额")
        return [(ln, price(override_map[ln.id] / ln.qty_received), override_map[ln.id]) for ln in lines]

    total = sum((ln.line_cost_total for ln in lines), ZERO)
    if total <= 0:
        reject("采购成本或发票金额无有效正数，不能自动分摊")
    cumulative = ZERO
    previous = ZERO
    result = []
    for ln in lines:
        cumulative += ln.line_cost_total
        allocated = money(target * cumulative / total)
        amount = allocated - previous
        previous = allocated
        unit = price(amount / ln.qty_received)
        result.append((ln, unit, amount))
    if previous != target:
        reject("采购金额分摊不平衡")
    return result


def correct_purchase_cost(db: Session, source_id, payload, actor, *, commit: bool = True, scope_verified: bool = False, return_meta: bool = False):
    from .schemas import ReceiptQuantityCorrection
    correction = isinstance(payload, ReceiptQuantityCorrection)
    src = db.get(PurchaseSource, source_id)
    if not src or src.currency_code != "CNY":
        if not src:
            # Verify role before exposing missing source to unauthorized callers.
            _authorize_cost_correction(db, actor, 0, is_qty_correction=correction, scope_verified=scope_verified)
        reject("采购来源不存在或非人民币")
    _authorize_cost_correction(db, actor, src.entity_id, is_qty_correction=correction, scope_verified=scope_verified)
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(
        f"psrc:{src.entity_id}:{src.platform_code}:{src.platform_order_no}", 0))))
    receipts = db.scalars(select(GoodsReceipt).where(
        GoodsReceipt.purchase_source_id == source_id).order_by(GoodsReceipt.id).with_for_update()).all()
    if (not receipts or len({r.status for r in receipts}) != 1 or
        any(r.entity_id != src.entity_id or r.po_id is not None or r.status not in ("draft", "posted")
            or r.journal_entry_id or r.packaging_journal_entry_id or r.subledger_item_id for r in receipts)):
        reject("仅全部草稿或全部已入库、未关联会计凭证且无冲销的采购订单支持修正")
    lines = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id.in_(
        [r.id for r in receipts])).order_by(GoodsReceiptLine.receipt_id, GoodsReceiptLine.line_no, GoodsReceiptLine.id).with_for_update()).all()
    if not lines:
        reject("无采购明细")
    old = money(sum((ln.line_cost_total for ln in lines), ZERO))
    line_overrides = None if correction else getattr(payload, "line_overrides", None)
    links = []
    packaging_changes = []
    selected = None
    if correction:
        selected = next((l for l in lines if l.id == payload.line_id and l.receipt_id == payload.receipt_id), None)
        if not selected or receipts[0].status != "posted" or selected.qty_received != payload.expected_qty or selected.line_cost_total != payload.expected_amount:
            reject("原数量、金额或单据状态已变化，请刷新")
        item = db.get(Item, selected.item_id)
        from app.core.precision import quantize_qty
        if not item or item.item_type != "finished" or payload.qty == selected.qty_received or payload.qty != quantize_qty(payload.qty, decimal_places=inventory._get_uom_decimals(db, item.uom_code)):
            reject("请填写符合正品单位精度的新实收数量")
        target = old
    else:
        links = db.scalars(select(CoffeePurchaseFinanceLink).where(
            CoffeePurchaseFinanceLink.purchase_source_id == src.id,
            CoffeePurchaseFinanceLink.link_kind == "invoice",
            CoffeePurchaseFinanceLink.status != "released")).all()
        if not links or any(l.status != "active" for l in links):
            reject("发票尚未全部确认关联")
        locked_targets = {l.target_id for l in links}
        from app.modules.business_bridge.router import lock_invoice_families
        lock_invoice_families(db, sorted(locked_targets))
        links = db.scalars(select(CoffeePurchaseFinanceLink).where(
            CoffeePurchaseFinanceLink.purchase_source_id == src.id,
            CoffeePurchaseFinanceLink.link_kind == "invoice",
            CoffeePurchaseFinanceLink.status != "released").with_for_update().execution_options(populate_existing=True)).all()
        if not links or any(l.status != "active" for l in links) or {l.target_id for l in links} != locked_targets:
            reject("发票关联已变化，请刷新")
        target = ZERO
        for link in links:
            inv = db.get(Invoice, link.target_id, populate_existing=True)
            if (not inv or inv.entity_id != src.entity_id or inv.is_red or inv.tax_status == "void"
                or inv.direction != "input" or inv.currency_code != "CNY" or link.linked_amount is None
                or link.linked_amount <= 0):
                reject("存在无效或红冲发票关联，请先核对")
            available = _invoice_available_amount(db, inv, src.id)
            if available < link.linked_amount:
                reject("发票可用金额因红冲或重新分配发生变化，请先核对")
            target += link.linked_amount
        target = money(target)
        if old != payload.expected_purchase_amount or target != payload.expected_invoice_amount:
            reject("采购或发票金额已变化，请刷新后确认")
        if old == target and not line_overrides:
            detail = build_reconciliation_detail(db, src, actor=actor)
            if return_meta:
                return detail, {"purchase_source_id": src.id, "old_purchase_amount": str(old),
                                "new_purchase_amount": str(target), "adjustment_journal_ids": [],
                                "archive_gl_skipped_delta": "0.00"}
            return detail

        if receipts[0].status == "draft":
            plan = allocate_line_costs(lines, target, line_overrides=line_overrides)
            before = {"purchase_amount": str(old), "lines": [
                {"id": ln.id, "unit_cost": str(ln.unit_cost), "amount": str(ln.line_cost_total)} for ln in lines]}
            for ln, unit, amount in plan:
                ln.unit_cost, ln.line_cost_total = unit, amount
            write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                action="coffee.purchase_cost.correct_draft_from_invoice", resource_type="purchase_source",
                resource_id=src.id, before_snapshot=before,
                after_snapshot={"qty": None, "packaging": packaging_changes, "purchase_amount": str(target),
                    "allocation_mode": "manual" if line_overrides else "proportional",
                    "invoice_ids": [l.target_id for l in links],
                    "lines": [{"id": ln.id, "unit_cost": str(unit), "amount": str(amount)}
                              for ln, unit, amount in plan]}, ip_address=actor.ip_address)
            if commit:
                db.commit()
            else:
                db.flush()
            detail = build_reconciliation_detail(db, src, actor=actor)
            if return_meta:
                return detail, {"purchase_source_id": src.id, "old_purchase_amount": str(old),
                                "new_purchase_amount": str(target), "adjustment_journal_ids": [],
                                "archive_gl_skipped_delta": "0.00"}
            return detail

    # Lock all relevant warehouses before inspecting FIFO facts. The normal outbound path
    # takes the same warehouse locks. A direct receipt's packaging consumption stays in its own warehouse.
    warehouses = {r.warehouse_id for r in receipts}
    if correction:
        warehouses.update(db.scalars(select(InventoryMovement.warehouse_id).where(
            InventoryMovement.source_line_id == selected.id, InventoryMovement.movement_type == "packaging_use",
            InventoryMovement.entity_id == src.entity_id)))
    for wid in sorted(warehouses):
        inventory.lock_stock(db, src.entity_id, wid)
    checked_months = set()
    def check_period(day):
        month = day.strftime("%Y-%m")
        if month not in checked_months:
            inventory._check_inventory_period(db, src.entity_id, day)
            checked_months.add(month)
    for r in receipts:
        check_period(r.receipt_date)
    receipt_map = {r.id: r for r in receipts}
    lots = db.scalars(select(InventoryLot).where(InventoryLot.entity_id == src.entity_id,
        InventoryLot.source_type == "goods_receipt", InventoryLot.source_id.in_(
            [str(r.id) for r in receipts])).order_by(InventoryLot.id).with_for_update()).all()
    # A receipt returned to draft retains the prior, exhausted batch for audit.
    # Its latest confirmation creates one new lot per current receipt line.
    receipt_ids = [str(r.id) for r in receipts]
    reverse_rows = db.execute(select(InventoryMovement.source_id, func.max(InventoryMovement.id)).where(
        InventoryMovement.entity_id == src.entity_id,
        InventoryMovement.source_type == "goods_receipt_reversal",
        InventoryMovement.source_id.in_(receipt_ids), InventoryMovement.movement_type == "reversal",
        InventoryMovement.qty_delta < 0,
    ).group_by(InventoryMovement.source_id)).all()
    reversal_cutoffs = dict(reverse_rows)
    line_counts = defaultdict(int)
    for ln in lines:
        line_counts[str(ln.receipt_id)] += 1
    current_lots_by_receipt = {}
    current_lots = []
    for rid in receipt_ids:
        r_lots = [lot for lot in lots if lot.source_id == rid]
        if rid in reversal_cutoffs:
            count = line_counts[rid]
            historic = r_lots[:-count] if count else r_lots
            if any(lot.remaining_qty != 0 for lot in historic):
                reject("历史退回批次仍有结存，不能自动修正")
            r_lots = r_lots[-count:] if count else []
        current_lots_by_receipt[int(rid)] = r_lots
        current_lots.extend(r_lots)
    lots = current_lots
    in_mvs = db.scalars(select(InventoryMovement).where(
        InventoryMovement.entity_id == src.entity_id, InventoryMovement.source_type == "goods_receipt",
        InventoryMovement.source_id.in_([str(r.id) for r in receipts]),
        InventoryMovement.movement_type == "purchase_in").order_by(InventoryMovement.id).with_for_update()).all()
    in_mvs = [m for m in in_mvs if m.id > reversal_cutoffs.get(m.source_id, 0)]
    in_by_line = {m.source_line_id: m for m in in_mvs}
    if len(lots) != len(lines) or len(in_mvs) != len(lines) or len(in_by_line) != len(lines):
        reject("采购批次与明细数量不一致")

    # Deterministic 1:1 lot matching per receipt, supporting duplicate (item_id, qty, unit_cost) lines.
    lot_by_line = {}
    lines_by_receipt = defaultdict(list)
    for ln in lines:
        lines_by_receipt[ln.receipt_id].append(ln)
    for r in receipts:
        r_lines = sorted(lines_by_receipt[r.id], key=lambda x: in_by_line[x.id].id)
        r_lots = current_lots_by_receipt.get(r.id, [])
        if len(r_lines) != len(r_lots):
            reject("采购批次与明细数量不一致")
        if all(
            (lot.item_id, lot.original_qty, lot.unit_cost, lot.warehouse_id)
            == (ln.item_id, ln.qty_received, ln.unit_cost, r.warehouse_id)
            for ln, lot in zip(r_lines, r_lots)
        ):
            for ln, lot in zip(r_lines, r_lots):
                lot_by_line[ln.id] = lot
        else:
            by_key = defaultdict(list)
            for lot in r_lots:
                by_key[(lot.item_id, lot.original_qty, lot.unit_cost, lot.warehouse_id)].append(lot)
            for ln in r_lines:
                matches = by_key[(ln.item_id, ln.qty_received, ln.unit_cost, r.warehouse_id)]
                if not matches:
                    reject("原采购批次无法唯一追溯至明细，不能自动修正")
                lot_by_line[ln.id] = matches.pop(0)

    plan = []
    if correction:
        new_price = price(selected.line_cost_total / payload.qty)
        if money(new_price * payload.qty) != selected.line_cost_total:
            reject("单价精度不足以保持采购总额")
        allocations = [(selected, new_price, selected.line_cost_total)]
    else:
        allocations = allocate_line_costs(lines, target, line_overrides=line_overrides)
    for ln, unit, amount in allocations:
        r = receipt_map[ln.receipt_id]
        lot = lot_by_line.get(ln.id)
        mv = in_by_line.get(ln.id)
        if (not lot or not mv or mv.source_id != str(r.id) or mv.item_id != ln.item_id
            or mv.qty_delta != ln.qty_received or mv.unit_cost != ln.unit_cost
            or mv.total_cost != ln.line_cost_total or mv.journal_entry_id):
            reject("原采购批次无法唯一追溯至明细，不能自动修正")
        if lot.warehouse_id != r.warehouse_id or mv.warehouse_id != r.warehouse_id:
            reject("采购批次仓库不一致")
        plan.append((ln, lot, mv, unit, amount))
    changed_lot_ids = [lot.id for ln, lot, mv, unit, amount in plan
                       if correction or unit != lot.unit_cost or amount != mv.total_cost]
    parts = db.scalars(select(FifoConsumption).where(FifoConsumption.lot_id.in_(changed_lot_ids))
        .order_by(FifoConsumption.id).with_for_update()).all() if changed_lot_ids else []
    # A receipt returned to draft (or a reversed sales dispatch) restores its consumed lots
    # and writes a `pkg_rev:<movement_id>` or `sd_rev:<movement_id>` reversal. Those consumptions
    # are history only: the lot quantity was already given back, so they must not take part in repricing.
    if parts:
        part_mv_ids = {p.movement_id for p in parts}
        rev_keys = [f"pkg_rev:{i}" for i in part_mv_ids] + [f"sd_rev:{i}" for i in part_mv_ids]
        reversed_mv_ids = {int(k.split(":", 1)[1]) for k in db.scalars(select(InventoryMovement.idempotency_key).where(
            InventoryMovement.idempotency_key.in_(rev_keys))).all() if k}
        parts = [p for p in parts if p.movement_id not in reversed_mv_ids]
    parts_by_lot = defaultdict(list)
    for part in parts:
        parts_by_lot[part.lot_id].append(part)
    affected_ids = {p.movement_id for p in parts}
    movements = {m.id: m for m in db.scalars(select(InventoryMovement).where(
        InventoryMovement.id.in_(affected_ids)).with_for_update()).all()} if affected_ids else {}
    deltas = defaultdict(lambda: ZERO)
    part_plan = []
    # Validate exact existing quantity and cost conservation, then reproduce the
    # rounded-balance method using exact lot total cost so 6-decimal unit price
    # rounding never breaks cent-level conservation. No FIFO allocation or quantities change.
    for ln, lot, mv, unit, amount in plan:
        if not correction and unit == lot.unit_cost and amount == mv.total_cost:
            continue
        remaining = lot.original_qty
        shift = payload.qty - remaining if correction else ZERO
        if lot.remaining_qty + shift < 0:
            reject("更正数量小于已出库数量")
        if correction and db.scalar(select(FifoConsumption.id).join(InventoryLot, InventoryLot.id == FifoConsumption.lot_id).where(
            InventoryLot.item_id == lot.item_id, InventoryLot.warehouse_id == lot.warehouse_id,
            InventoryLot.entity_id == src.entity_id, InventoryLot.id > lot.id).limit(1)):
            reject("后续批次已出库，需先复核先进先出顺序")
        new_orig_qty = lot.original_qty + shift
        for part in parts_by_lot[lot.id]:
            out = movements.get(part.movement_id)
            if (not out or out.entity_id != src.entity_id or out.item_id != lot.item_id
                or out.warehouse_id != lot.warehouse_id or out.qty_delta >= 0
                or out.movement_type not in ("outbound", "packaging_use")
                or out.journal_entry_id or out.is_negative_stock or out.shortage_qty > 0
                or part.unit_cost != lot.unit_cost or part.qty_consumed > remaining):
                reject("存在会计过账、负库存或异常出库，不能自动修正")
            check_period(out.movement_date)
            if out.movement_type == "packaging_use":
                gr = db.get(GoodsReceipt, int(out.source_id or "0"))
                if not gr or gr.status != "posted" or gr.po_id is not None or gr.packaging_journal_entry_id:
                    reject("耗材已关联旧版成品成本或会计凭证，需财务核对")
            new_remaining = remaining - part.qty_consumed
            orig_by_unit = money(remaining * lot.unit_cost) - money(new_remaining * lot.unit_cost)
            orig_by_total = (money(mv.total_cost * remaining / lot.original_qty)
                             - money(mv.total_cost * new_remaining / lot.original_qty))
            if part.cost_total not in (orig_by_unit, orig_by_total):
                reject("历史先进先出金额不一致，请先核对")
            new_cost = (money(amount * (remaining + shift) / new_orig_qty)
                        - money(amount * (new_remaining + shift) / new_orig_qty))
            deltas[out.id] += new_cost - part.cost_total
            part_plan.append((part, unit, new_cost))
            remaining = new_remaining
        if remaining != lot.remaining_qty:
            reject("批次剩余数量与历史扣减不平衡")
    dispatch_deltas = defaultdict(lambda: ZERO)
    for mid, delta in deltas.items():
        mv = movements[mid]
        if mv.source_type == "sales_order":
            dispatch_deltas[int(mv.source_id)] += delta
        elif mv.source_type not in ("inventory_issue", "goods_receipt"):
            reject("出库来源未支持自动修正，请先核对")
    dispatches = db.scalars(select(SalesDispatch).where(
        SalesDispatch.sales_order_id.in_(dispatch_deltas)).with_for_update()).all() if dispatch_deltas else []
    if len(dispatches) != len(dispatch_deltas):
        reject("销售成本缺少出库汇总")
    from app.modules.data_rebuild.linked import _journal_ok
    from app.modules.ledger import archive_cutover
    archive_active = archive_cutover.enabled(db, src.entity_id)
    # Reconcile complete affected movement costs before applying deltas, including
    # unaffected FIFO parts of the same outbound, and verify the original journal.
    totals = {mid: (cost, qty) for mid, cost, qty in db.execute(
        select(FifoConsumption.movement_id, func.sum(FifoConsumption.cost_total),
               func.sum(FifoConsumption.qty_consumed))
        .where(FifoConsumption.movement_id.in_(affected_ids))
        .group_by(FifoConsumption.movement_id)).all()} if affected_ids else {}
    if any(totals.get(mid) != (mv.total_cost, -mv.qty_delta)
           for mid, mv in movements.items()):
        reject("出库流水与 FIFO 明细不平衡")
    sales_by_id = defaultdict(list)
    if dispatch_deltas:
        raw_sales_mvs = db.scalars(select(InventoryMovement).where(
            InventoryMovement.source_type == "sales_order",
            InventoryMovement.source_id.in_([str(oid) for oid in dispatch_deltas]))).all()
        sales_rev_ids = {
            int(k.split(":", 1)[1])
            for k in db.scalars(select(InventoryMovement.idempotency_key).where(
                InventoryMovement.idempotency_key.in_([f"sd_rev:{mv.id}" for mv in raw_sales_mvs])
            )).all() if k
        } if raw_sales_mvs else set()
        for mv in raw_sales_mvs:
            if mv.id not in sales_rev_ids:
                sales_by_id[mv.source_id].append(mv)
    orders = {o.id: o for o in db.scalars(select(SalesOrderLedger).where(
        SalesOrderLedger.id.in_(dispatch_deltas)))} if dispatch_deltas else {}
    ledger_months = set()
    postable_dispatch_ids = set()
    archive_gl_skipped_delta = ZERO
    archive_gl_skipped_orders = []
    for d in dispatches:
        if d.entity_id != src.entity_id or d.has_negative_stock:
            reject("销售出库主体不符或存在负库存")
        order = orders.get(d.sales_order_id)
        if not order or order.entity_id != src.entity_id:
            reject("销售单主体不符")
        sales_movements = sales_by_id[str(d.sales_order_id)]
        if (not sales_movements or any(m.entity_id != src.entity_id or m.warehouse_id != d.warehouse_id
                or m.movement_date != d.dispatch_date or m.movement_type != "outbound"
                or m.qty_delta >= 0 or m.is_negative_stock or m.shortage_qty > 0 for m in sales_movements)
            or sum((m.total_cost for m in sales_movements), ZERO) != d.total_cogs_cost
            or sum((-m.qty_delta for m in sales_movements), ZERO) != d.total_qty):
            reject("销售出库成本、数量与原出库流水不一致")
        delta = money(dispatch_deltas[d.sales_order_id])
        if d.total_cogs_cost + delta < 0:
            reject("修正后销售成本不可为负数")
        month = d.dispatch_date.strftime("%Y-%m")
        is_archive_dispatch = archive_active and month < archive_cutover.START
        if d.journal_entry_id is None:
            # Pure supply-chain dispatch (no GL entry): verify no orphan journal exists and skip GL posting.
            if not _journal_ok(db, order, d, d.total_cogs_cost, [], allow_unposted=True):
                reject("销售出库缺少凭证关联但存在孤立成本凭证，请先核对")
            if is_archive_dispatch and delta:
                archive_gl_skipped_delta += delta
                archive_gl_skipped_orders.append({
                    "sales_order_id": d.sales_order_id,
                    "dispatch_date": d.dispatch_date.isoformat(),
                    "delta": str(delta),
                    "had_journal_entry": False,
                })
        elif is_archive_dispatch:
            # Archive period (<2026-10) red line: never write/modify/delete GL entries.
            if delta:
                archive_gl_skipped_delta += delta
                archive_gl_skipped_orders.append({
                    "sales_order_id": d.sales_order_id,
                    "dispatch_date": d.dispatch_date.isoformat(),
                    "delta": str(delta),
                    "had_journal_entry": True,
                })
        else:
            if not _journal_ok(db, order, d, d.total_cogs_cost, [], allow_unposted=False):
                reject("销售出库成本、数量与原记账凭证不一致")
            if delta:
                if month not in ledger_months:
                    ledger.ensure_period_open(db, src.entity_id, d.dispatch_date)
                    ledger_months.add(month)
                postable_dispatch_ids.add(d.sales_order_id)
    if correction:
        packaging_changes = adjust_packaging(db, src, selected, payload.qty, check_period)
    # No mutation is performed until all affected records pass checks.
    before = {"purchase_amount": str(old), "lines": [{"id": ln.id, "unit_cost": str(ln.unit_cost),
        "amount": str(ln.line_cost_total), "lot_id": lot.id} for ln, lot, mv, unit, amount in plan],
        "outbound": [{"id": mid, "cost": str(movements[mid].total_cost)} for mid in deltas]}
    for ln, lot, mv, unit, amount in plan:
        if correction:
            before["qty"] = str(ln.qty_received)
            lot.remaining_qty += payload.qty - ln.qty_received
            lot.original_qty = ln.qty_received = mv.qty_delta = payload.qty
        ln.unit_cost = lot.unit_cost = mv.unit_cost = unit
        ln.line_cost_total = mv.total_cost = amount
    for part, unit, amount in part_plan:
        part.unit_cost, part.cost_total = unit, amount
    for mid, delta in deltas.items():
        mv = movements[mid]
        mv.total_cost = money(mv.total_cost + delta)
        mv.unit_cost = price(mv.total_cost / abs(mv.qty_delta))
    adjustment_ids = []
    adjustments = []
    if postable_dispatch_ids:
        cogs = ledger.get_account_by_code(db, "5401")
        inv = ledger.get_account_by_code(db, "1405")
    label = "采购数量更正" if correction else "采购到票成本修正"
    correction_id = uuid4().hex
    for d in dispatches:
        delta = money(dispatch_deltas[d.sales_order_id])
        if delta and d.sales_order_id in postable_dispatch_ids:
            # Keep original posted entry untouched. A separate, balanced auto
            # adjustment in the original (still open) period reconciles FIFO COGS.
            amount = abs(delta)
            debit, credit = (cogs, inv) if delta > 0 else (inv, cogs)
            adjustments.append(JournalEntryCreateRequest(
                entity_id=src.entity_id, entry_date=d.dispatch_date, entry_type="auto",
                description=f"{label} · 采购 {src.id} · 销售 {d.sales_order_id}",
                source_type="sales_cost_correction", source_id=str(d.sales_order_id),
                idempotency_key=f"coffee_cost:{correction_id}:{d.sales_order_id}",
                lines=[JournalLineIn(account_id=debit.id, currency_code="CNY", orig_debit=amount),
                       JournalLineIn(account_id=credit.id, currency_code="CNY", orig_credit=amount)]
            ))
        d.total_cogs_cost = money(d.total_cogs_cost + delta)
    if adjustments:
        entity, minor = ledger._get_entity_and_base_minor(db, src.entity_id)
        entries = ledger.create_auto_journal_entries_batch(db, entity=entity, base_minor=minor,
            payloads=adjustments, actor=actor, checked_open_periods=ledger_months)
        adjustment_ids = [entry.id for entry in entries]
    db.flush()
    # Refresh only a corrected lot that was the current latest confirmed purchase
    # and whose reference value still matched the old batch. Never overwrite a later price.
    for item_id in {ln.item_id for ln, lot, mv, unit, amount in plan}:
        item = db.get(Item, item_id, with_for_update=True, populate_existing=True)
        latest = db.scalar(select(InventoryLot).where(InventoryLot.entity_id == src.entity_id,
            InventoryLot.item_id == item_id, InventoryLot.source_type == "goods_receipt")
            .order_by(InventoryLot.id.desc()).limit(1))
        for prev, (ln, lot, mv, unit, amount) in zip(before["lines"], plan):
            if (latest and latest.id == lot.id and item.id == item_id
                and item.latest_purchase_unit_cost == Decimal(prev["unit_cost"])):
                item.latest_purchase_unit_cost = unit
                break
    archive_skipped_str = str(money(archive_gl_skipped_delta))
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
        action="coffee.purchase.correct_qty" if correction else "coffee.purchase_cost.correct_from_invoice", resource_type="purchase_source",
        resource_id=src.id, before_snapshot=before,
        after_snapshot={"qty": str(selected.qty_received) if correction else None, "packaging": packaging_changes,
            "purchase_amount": str(target),
            "allocation_mode": "quantity" if correction else ("manual" if line_overrides else "proportional"),
            "invoice_ids": [l.target_id for l in links],
            "lines": [{"id": ln.id, "unit_cost": str(unit), "amount": str(amount)}
                for ln, lot, mv, unit, amount in plan],
            "outbound": [{"id": mid, "cost": str(movements[mid].total_cost)} for mid in deltas],
            "affected_sales_orders": list(dispatch_deltas),
            "adjustment_journal_ids": adjustment_ids,
            "archive_gl_skipped_delta": archive_skipped_str,
            "archive_gl_skipped_orders": archive_gl_skipped_orders}, ip_address=actor.ip_address)
    if correction:
        from .receipt_service import serialize_direct_goods_receipts
        result = serialize_direct_goods_receipts(db, [receipt_map[selected.receipt_id]], actor=actor)[0]
        if commit:
            db.commit()
        else:
            db.flush()
        return result
    if commit:
        db.commit()
    else:
        db.flush()
    detail = build_reconciliation_detail(db, src, actor=actor)
    if return_meta:
        return detail, {
            "purchase_source_id": src.id,
            "old_purchase_amount": str(old),
            "new_purchase_amount": str(target),
            "adjustment_journal_ids": adjustment_ids,
            "archive_gl_skipped_delta": archive_skipped_str,
        }
    return detail

def adjust_packaging(db, src, line, qty, check_period):
    """Replay active allocations within one lot. Never move usage across batches silently."""
    from .models import InventoryIssue, PackagingBom
    from app.core.precision import quantize_qty
    M, F = InventoryMovement, FifoConsumption
    boms = db.scalars(select(PackagingBom).where(PackagingBom.finished_item_id == line.item_id,
        PackagingBom.entity_id == src.entity_id, PackagingBom.is_active).with_for_update()).all()
    moves = db.scalars(select(M).where(M.entity_id == src.entity_id, M.source_type == "goods_receipt",
        M.source_id == str(line.receipt_id), M.source_line_id == line.id,
        M.movement_type == "packaging_use").with_for_update()).all()
    def active(m):
        return not db.scalar(select(M.id).where(M.idempotency_key == f"pkg_rev:{m.id}"))
    moves = [m for m in moves if active(m)]
    if sorted(m.item_id for m in moves) != sorted(b.consumable_item_id for b in boms):
        reject("关联耗材与原领用记录不一致")
    changes = []
    for bom in boms:
        m = next(x for x in moves if x.item_id == bom.consumable_item_id)
        cons_item = db.get(Item, m.item_id)
        if not cons_item:
            reject("关联耗材货品档案不存在")
        dp = inventory._get_uom_decimals(db, cons_item.uom_code)
        need = quantize_qty(qty * bom.qty_per_unit, decimal_places=dp)
        if need <= 0 or -m.qty_delta != quantize_qty(line.qty_received * bom.qty_per_unit, decimal_places=dp):
            reject("原耗材数量与配比不符")
        parts = db.scalars(select(F).where(F.movement_id == m.id).with_for_update()).all()
        if len(parts) != 1:
            reject("耗材涉及多个批次或缺少扣减记录，请先核对")
        lot = db.get(InventoryLot, parts[0].lot_id, with_for_update=True)
        shift = need + m.qty_delta
        if (not lot or lot.entity_id != src.entity_id or lot.item_id != m.item_id or lot.warehouse_id != m.warehouse_id
                or lot.remaining_qty < shift):
            reject("当前耗材批次库存不足或仓库不一致")
        if shift and db.scalar(select(F.id).join(InventoryLot, F.lot_id == InventoryLot.id).where(
                InventoryLot.warehouse_id == lot.warehouse_id, InventoryLot.item_id == lot.item_id,
                InventoryLot.id > lot.id).limit(1)):
            reject("耗材已使用后续批次，需复核先进先出顺序")
        balance = lot.original_qty
        for part, out in db.execute(select(F, M).join(M, M.id == F.movement_id).where(
                F.lot_id == lot.id).order_by(F.id).with_for_update()).all():
            if not active(out):
                continue
            if (out.movement_type != "packaging_use" or out.source_type != "goods_receipt"
                    or out.entity_id != src.entity_id or out.item_id != lot.item_id or out.warehouse_id != lot.warehouse_id
                    or out.journal_entry_id or out.is_negative_stock or out.shortage_qty
                    or part.qty_consumed != -out.qty_delta or part.cost_total != out.total_cost or part.unit_cost != lot.unit_cost):
                reject("耗材存在混合出库、凭证或批次异常")
            used = need if out.id == m.id else part.qty_consumed
            amount = money(balance * lot.unit_cost) - money((balance - used) * lot.unit_cost)
            balance -= used
            if amount == part.cost_total and used == part.qty_consumed:
                continue
            check_period(out.movement_date)
            parent = db.get(GoodsReceipt, int(out.source_id))
            issues = db.scalars(select(InventoryIssue).where(InventoryIssue.movement_id == out.id).with_for_update()).all()
            if (not parent or parent.status != "posted" or parent.po_id or parent.packaging_journal_entry_id
                    or len(issues) != 1 or issues[0].status != "confirmed" or issues[0].qty != part.qty_consumed):
                reject("耗材已记账或领用单不一致")
            changes.append(dict(movement=out.id, lot=lot.id, old_qty=str(part.qty_consumed),
                qty=str(used), old_cost=str(part.cost_total), cost=str(amount)))
            if out.id == m.id and shift:
                fg_item = db.get(Item, line.item_id)
                fg_code = fg_item.sku_code if fg_item else f"#{line.item_id}"
                issues[0].note = f"正品入库 {parent.receipt_no} 更正耗材出库（成品 {fg_code} × {qty}）"
            issues[0].qty = part.qty_consumed = used
            out.qty_delta = -used
            out.total_cost = part.cost_total = amount
            out.unit_cost = price(amount / used)
        if balance != lot.remaining_qty - shift:
            reject("耗材批次结余不一致")
        lot.remaining_qty = balance
    return changes
