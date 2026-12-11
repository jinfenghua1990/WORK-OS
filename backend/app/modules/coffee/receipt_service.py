"""Direct Coffee Goods Receipts (platform-source driven), Inventory Balances, Movements & Issues."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.precision import quantize_money, quantize_price, quantize_qty
from app.modules.evidence.models import EvidenceFile
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Party, Uom
from app.modules.foundation.service import write_audit_log

from .finance_recon_service import build_reconciliation_detail, run_conservative_auto_match
from .models import (
    GoodsReceipt,
    GoodsReceiptLine,
    InventoryIssue,
    InventoryLot,
    InventoryMovement,
    Item,
    PurchaseSource,
    Warehouse,
)
from .schemas import (
    DirectGoodsReceiptCreateRequest,
    DirectGoodsReceiptLineOut,
    DirectGoodsReceiptListOut,
    DirectGoodsReceiptOut,
    DirectGoodsReceiptUpdateRequest,
    InventoryBalanceRowOut,
    InventoryIssueCreateRequest,
    InventoryIssueOut,
    PurchaseSourceIn,
    PurchaseSourceOut,
)

PLATFORM_LABELS = {
    "pdd": "拼多多 (PDD)",
    "1688": "1688",
    "taobao": "淘宝",
    "jd": "京东",
    "other": "其他",
}


def platform_label(code: str) -> str:
    return PLATFORM_LABELS.get(code.lower(), code)


def _next_doc_no(db: Session, prefix: str, ref_date: date, model_cls: type, attr_name: str) -> str:
    ymd = ref_date.strftime("%Y%m%d")
    head = f"{prefix}-{ymd}-"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(head, 0))))
    col = getattr(model_cls, attr_name)
    last = db.execute(
        select(col).where(col.like(f"{head}%")).order_by(col.desc()).limit(1)
    ).scalar_one_or_none()
    seq = 1
    if last and last.startswith(head):
        tail = last[len(head):]
        if tail.isdigit():
            seq = int(tail) + 1
    return f"{head}{seq:04d}"


def _uom_map(db: Session) -> dict[str, int]:
    return {u.code: u.decimal_places for u in db.execute(select(Uom)).scalars().all()}


def _check_evidence_ids(db: Session, ids: list[int], entity_id: int) -> list[int]:
    clean: list[int] = []
    seen: set[int] = set()
    for eid in ids:
        if eid in seen:
            continue
        ev = db.get(EvidenceFile, eid)
        if not ev or ev.entity_id != entity_id:
            raise AppError("EVIDENCE_INVALID", f"附件 #{eid} 不存在或不属于当前经营主体", status_code=409)
        seen.add(eid)
        clean.append(eid)
    return clean


def get_or_create_purchase_source(
    db: Session,
    *,
    entity_id: int,
    src_in: PurchaseSourceIn,
    actor: CurrentUser,
) -> tuple[PurchaseSource, bool]:
    pcode = src_in.platform_code.strip().lower()
    pno = src_in.platform_order_no.strip()
    if not pcode or not pno:
        raise AppError("INVALID_SOURCE", "采购平台与平台订单号不能为空", status_code=400)
    if src_in.payer_party_id is not None:
        party = db.get(Party, src_in.payer_party_id)
        if not party or (party.entity_id is not None and party.entity_id != entity_id):
            raise AppError("PAYER_INVALID", "付款人往来主体不存在或不属于当前经营主体", status_code=409)

    ev_ids = _check_evidence_ids(db, src_in.evidence_file_ids, entity_id)
    lock_key = f"psrc:{entity_id}:{pcode}:{pno}"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0))))

    existing = db.execute(
        select(PurchaseSource).where(
            PurchaseSource.entity_id == entity_id,
            PurchaseSource.platform_code == pcode,
            PurchaseSource.platform_order_no == pno,
        )
    ).scalar_one_or_none()
    if existing:
        # Update optional metadata if provided and previously blank
        if src_in.order_date and existing.order_date is None:
            existing.order_date = src_in.order_date
        if src_in.paid_at and existing.paid_at is None:
            existing.paid_at = src_in.paid_at
        if src_in.payer_party_id and existing.payer_party_id is None:
            existing.payer_party_id = src_in.payer_party_id
        if src_in.supplier_name.strip() and not existing.supplier_name:
            existing.supplier_name = src_in.supplier_name.strip()
        if src_in.paid_amount is not None and existing.paid_amount is None:
            existing.paid_amount = quantize_money(src_in.paid_amount)
        if ev_ids:
            merged = list(dict.fromkeys([*(existing.evidence_file_ids or []), *ev_ids]))
            existing.evidence_file_ids = merged
        return existing, False

    src = PurchaseSource(
        entity_id=entity_id,
        platform_code=pcode,
        platform_order_no=pno,
        order_date=src_in.order_date,
        paid_at=src_in.paid_at,
        payer_party_id=src_in.payer_party_id,
        supplier_name=src_in.supplier_name.strip(),
        paid_amount=quantize_money(src_in.paid_amount) if src_in.paid_amount is not None else None,
        currency_code=src_in.currency_code.upper(),
        evidence_file_ids=ev_ids,
        note=src_in.note.strip(),
        created_by=actor.id,
    )
    db.add(src)
    db.flush()
    return src, True


def _validate_receipt_lines(
    db: Session,
    entity_id: int,
    raw_lines: list,
    uom_map: dict[str, int],
) -> list[tuple[Item, str, Decimal, Decimal, Decimal, str]]:
    item_ids = {ln.item_id for ln in raw_lines}
    items = {
        it.id: it
        for it in db.execute(select(Item).where(Item.id.in_(item_ids))).scalars().all()
    }
    seen_item_types: dict[int, str] = {}
    checked: list[tuple[Item, str, Decimal, Decimal, Decimal, str]] = []
    for idx, ln in enumerate(raw_lines, 1):
        it = items.get(ln.item_id)
        if not it or it.entity_id != entity_id or not it.is_active:
            raise AppError("ITEM_INVALID", f"第 {idx} 行货品不存在、已停用或不属于当前主体", status_code=400)
        inv_type = ln.inventory_type or it.item_type
        if inv_type != it.item_type:
            raise AppError(
                "INVENTORY_TYPE_MISMATCH",
                f"第 {idx} 行 SKU {it.sku_code} 档案类型为 {it.item_type}，与入库类型 {inv_type} 不一致",
                status_code=400,
            )
        if it.id in seen_item_types and seen_item_types[it.id] != inv_type:
            raise AppError(
                "DUPLICATE_SKU_CONFLICT_TYPE",
                f"同一张入库单中 SKU {it.sku_code} 不可归入不同库存类型",
                status_code=400,
            )
        seen_item_types[it.id] = inv_type
        dp = uom_map.get(it.uom_code, 0)
        qty = quantize_qty(ln.qty_received, decimal_places=dp, field_name="qty_received")
        if qty <= Decimal("0"):
            raise AppError("INVALID_QTY", f"第 {idx} 行实收数量必须大于 0", status_code=400)
        if qty != Decimal(ln.qty_received):
            raise AppError("INVALID_QTY_PRECISION", f"第 {idx} 行实收数量超出计量单位小数精度", status_code=400)
        unit_cost = quantize_price(ln.unit_cost)
        if unit_cost < Decimal("0"):
            raise AppError("INVALID_COST", f"第 {idx} 行单价不可为负数", status_code=400)
        line_total = quantize_money(qty * unit_cost)
        checked.append((it, inv_type, qty, unit_cost, line_total, (ln.note or "").strip()))
    return checked


def create_direct_goods_receipt(
    db: Session,
    payload: DirectGoodsReceiptCreateRequest,
    actor: CurrentUser,
) -> DirectGoodsReceiptOut:
    wh = db.get(Warehouse, payload.warehouse_id)
    if not wh or wh.entity_id != payload.entity_id or not wh.is_active:
        raise AppError("WAREHOUSE_INVALID", "收货仓库不存在、已停用或不属于当前经营主体", status_code=400)

    ev_ids = _check_evidence_ids(db, payload.evidence_file_ids, payload.entity_id)
    uom_map = _uom_map(db)
    checked = _validate_receipt_lines(db, payload.entity_id, payload.lines, uom_map)

    src, _ = get_or_create_purchase_source(db, entity_id=payload.entity_id, src_in=payload.source, actor=actor)
    receipt_no = _next_doc_no(db, "GR", payload.receipt_date, GoodsReceipt, "receipt_no")

    gr = GoodsReceipt(
        receipt_no=receipt_no,
        erp_receipt_no=(payload.erp_receipt_no or "").strip() or None,
        entity_id=payload.entity_id,
        po_id=None,
        purchase_source_id=src.id,
        warehouse_id=wh.id,
        receipt_date=payload.receipt_date,
        period_ym=payload.receipt_date.strftime("%Y-%m"),
        status="draft",
        evidence_file_id=ev_ids[0] if ev_ids else None,
        evidence_file_ids=ev_ids,
        note=payload.note.strip(),
        created_by=actor.id,
    )
    db.add(gr)
    db.flush()

    for idx, (it, inv_type, qty, unit_cost, line_total, lnote) in enumerate(checked, 1):
        db.add(
            GoodsReceiptLine(
                receipt_id=gr.id,
                line_no=idx,
                po_line_id=None,
                item_id=it.id,
                sku_snapshot=it.sku_code,
                product_name_snapshot=it.name,
                inventory_type_snapshot=inv_type,
                uom_code=it.uom_code,
                qty_received=qty,
                unit_cost=unit_cost,
                line_cost_total=line_total,
                note=lnote,
            )
        )

    run_conservative_auto_match(db, src, actor.id)
    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.goods_receipt.create_draft",
        resource_type="goods_receipt",
        resource_id=gr.id,
        after_snapshot={
            "receipt_no": gr.receipt_no,
            "erp_receipt_no": gr.erp_receipt_no,
            "platform": src.platform_code,
            "platform_order_no": src.platform_order_no,
        },
        ip_address=actor.ip_address,
    )
    db.commit()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def update_direct_goods_receipt(
    db: Session,
    receipt_id: int,
    payload: DirectGoodsReceiptUpdateRequest,
    actor: CurrentUser,
) -> DirectGoodsReceiptOut:
    gr = db.execute(
        select(GoodsReceipt).where(GoodsReceipt.id == receipt_id).with_for_update()
    ).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    if gr.status != "draft":
        raise AppError("RECEIPT_NOT_DRAFT", "仅草稿状态入库单允许编辑；已入库单据请使用冲销", status_code=409)

    if payload.warehouse_id is not None:
        wh = db.get(Warehouse, payload.warehouse_id)
        if not wh or wh.entity_id != gr.entity_id or not wh.is_active:
            raise AppError("WAREHOUSE_INVALID", "收货仓库不存在、已停用或不属于当前经营主体", status_code=400)
        gr.warehouse_id = wh.id
    if payload.receipt_date is not None:
        gr.receipt_date = payload.receipt_date
        gr.period_ym = payload.receipt_date.strftime("%Y-%m")
    if payload.erp_receipt_no is not None:
        gr.erp_receipt_no = payload.erp_receipt_no.strip() or None
    if payload.evidence_file_ids is not None:
        ev_ids = _check_evidence_ids(db, payload.evidence_file_ids, gr.entity_id)
        gr.evidence_file_ids = ev_ids
        gr.evidence_file_id = ev_ids[0] if ev_ids else None
    if payload.note is not None:
        gr.note = payload.note.strip()
    if payload.source is not None:
        src, _ = get_or_create_purchase_source(db, entity_id=gr.entity_id, src_in=payload.source, actor=actor)
        gr.purchase_source_id = src.id
    if payload.lines is not None:
        if not payload.lines:
            raise AppError("EMPTY_LINES", "入库明细不能为空", status_code=400)
        uom_map = _uom_map(db)
        checked = _validate_receipt_lines(db, gr.entity_id, payload.lines, uom_map)
        db.query(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).delete()
        db.flush()
        for idx, (it, inv_type, qty, unit_cost, line_total, lnote) in enumerate(checked, 1):
            db.add(
                GoodsReceiptLine(
                    receipt_id=gr.id,
                    line_no=idx,
                    po_line_id=None,
                    item_id=it.id,
                    sku_snapshot=it.sku_code,
                    product_name_snapshot=it.name,
                    inventory_type_snapshot=inv_type,
                    uom_code=it.uom_code,
                    qty_received=qty,
                    unit_cost=unit_cost,
                    line_cost_total=line_total,
                    note=lnote,
                )
            )

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.goods_receipt.update_draft",
        resource_type="goods_receipt",
        resource_id=gr.id,
        after_snapshot={"receipt_no": gr.receipt_no},
        ip_address=actor.ip_address,
    )
    db.commit()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def confirm_direct_goods_receipt(db: Session, receipt_id: int, actor: CurrentUser) -> DirectGoodsReceiptOut:
    gr = db.execute(
        select(GoodsReceipt)
        .where(GoodsReceipt.id == receipt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    if gr.status == "posted":
        # Idempotent confirm
        return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]
    if gr.status != "draft":
        raise AppError("RECEIPT_NOT_CONFIRMABLE", f"当前状态 ({gr.status}) 不可确认入库", status_code=409)

    wh = db.get(Warehouse, gr.warehouse_id)
    if not wh or wh.entity_id != gr.entity_id or not wh.is_active:
        raise AppError("WAREHOUSE_INVALID", "收货仓库不存在、已停用或不属于当前经营主体", status_code=400)

    lines = db.execute(
        select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).order_by(GoodsReceiptLine.line_no)
    ).scalars().all()
    if not lines:
        raise AppError("EMPTY_RECEIPT", "入库单没有商品明细，不可确认入库", status_code=400)

    item_ids = {ln.item_id for ln in lines}
    items = {it.id: it for it in db.execute(select(Item).where(Item.id.in_(item_ids))).scalars().all()}
    uom_map = _uom_map(db)

    for ln in lines:
        it = items.get(ln.item_id)
        if not it or it.entity_id != gr.entity_id or not it.is_active:
            raise AppError("ITEM_INVALID", f"货品 ID {ln.item_id} 无效或已停用", status_code=400)
        if ln.inventory_type_snapshot != it.item_type:
            raise AppError("INVENTORY_TYPE_MISMATCH", f"SKU {it.sku_code} 库存类型与货品档案不一致", status_code=400)
        dp = uom_map.get(it.uom_code, 0)
        qty_rec = quantize_qty(ln.qty_received, decimal_places=dp)
        if qty_rec <= Decimal("0"):
            raise AppError("INVALID_QTY", f"SKU {it.sku_code} 实收数量必须大于 0", status_code=400)

        idem_key = f"gr_in:{gr.id}:{ln.id}"
        exists_mv = db.execute(
            select(InventoryMovement).where(InventoryMovement.idempotency_key == idem_key)
        ).scalar_one_or_none()
        if exists_mv:
            continue

        unit_cost = quantize_price(ln.unit_cost)
        line_cost = quantize_money(qty_rec * unit_cost)
        mv_no = _next_doc_no(db, "MOV", gr.receipt_date, InventoryMovement, "movement_no")
        db.add(
            InventoryMovement(
                movement_no=mv_no,
                entity_id=gr.entity_id,
                warehouse_id=wh.id,
                item_id=it.id,
                inventory_type=ln.inventory_type_snapshot,
                movement_date=gr.receipt_date,
                movement_type="purchase_in",
                qty_delta=qty_rec,
                unit_cost=unit_cost,
                total_cost=line_cost,
                shortage_qty=Decimal("0"),
                is_negative_stock=False,
                source_type="goods_receipt",
                source_id=str(gr.id),
                source_line_id=ln.id,
                idempotency_key=idem_key,
                note=f"采购入库 {gr.receipt_no} ({it.sku_code})",
                created_by=actor.id,
            )
        )
        lot_no = _next_doc_no(db, "LOT", gr.receipt_date, InventoryLot, "lot_no")
        db.add(
            InventoryLot(
                lot_no=lot_no,
                entity_id=gr.entity_id,
                warehouse_id=wh.id,
                item_id=it.id,
                inventory_type=ln.inventory_type_snapshot,
                receipt_date=gr.receipt_date,
                source_type="goods_receipt",
                source_id=str(gr.id),
                unit_cost=unit_cost,
                original_qty=qty_rec,
                remaining_qty=qty_rec,
                created_by=actor.id,
            )
        )
        db.flush()
        if unit_cost > Decimal("0"):
            it.latest_purchase_unit_cost = unit_cost

    gr.status = "posted"
    gr.confirmed_by = actor.id
    gr.confirmed_at = datetime.now(timezone.utc)

    if gr.purchase_source_id:
        src = db.get(PurchaseSource, gr.purchase_source_id)
        if src:
            run_conservative_auto_match(db, src, actor.id)

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.goods_receipt.confirm",
        resource_type="goods_receipt",
        resource_id=gr.id,
        after_snapshot={"receipt_no": gr.receipt_no, "status": "posted"},
        ip_address=actor.ip_address,
    )
    db.commit()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def reverse_direct_goods_receipt(
    db: Session,
    receipt_id: int,
    reason: str,
    actor: CurrentUser,
) -> DirectGoodsReceiptOut:
    gr = db.execute(
        select(GoodsReceipt)
        .where(GoodsReceipt.id == receipt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    if gr.status == "reversed":
        return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]
    if gr.status != "posted":
        raise AppError("RECEIPT_NOT_POSTED", "仅已入库单据可执行冲销", status_code=409)

    lines = db.execute(
        select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).order_by(GoodsReceiptLine.line_no)
    ).scalars().all()
    for ln in lines:
        on_hand = Decimal(
            db.execute(
                select(func.coalesce(func.sum(InventoryMovement.qty_delta), 0)).where(
                    InventoryMovement.entity_id == gr.entity_id,
                    InventoryMovement.warehouse_id == gr.warehouse_id,
                    InventoryMovement.item_id == ln.item_id,
                    InventoryMovement.inventory_type == ln.inventory_type_snapshot,
                )
            ).scalar_one()
            or 0
        )
        if on_hand < Decimal(ln.qty_received):
            raise AppError(
                "INSUFFICIENT_STOCK_FOR_REVERSE",
                f"无法冲销：SKU {ln.sku_snapshot} 当前可用库存 {on_hand} 小于入库数量 {ln.qty_received}",
                status_code=409,
            )

        idem_key = f"gr_rev:{gr.id}:{ln.id}"
        exists_rev = db.execute(
            select(InventoryMovement).where(InventoryMovement.idempotency_key == idem_key)
        ).scalar_one_or_none()
        if exists_rev:
            continue
        mv_no = _next_doc_no(db, "MOV", date.today(), InventoryMovement, "movement_no")
        db.add(
            InventoryMovement(
                movement_no=mv_no,
                entity_id=gr.entity_id,
                warehouse_id=gr.warehouse_id,
                item_id=ln.item_id,
                inventory_type=ln.inventory_type_snapshot,
                movement_date=date.today(),
                movement_type="reversal",
                qty_delta=-Decimal(ln.qty_received),
                unit_cost=Decimal(ln.unit_cost),
                total_cost=-Decimal(ln.line_cost_total),
                shortage_qty=Decimal("0"),
                is_negative_stock=False,
                source_type="goods_receipt_reversal",
                source_id=str(gr.id),
                source_line_id=ln.id,
                idempotency_key=idem_key,
                note=f"冲销入库单 {gr.receipt_no}：{reason.strip()}",
                created_by=actor.id,
            )
        )
        db.flush()

    gr.status = "reversed"
    gr.reversed_by = actor.id
    gr.reversed_at = datetime.now(timezone.utc)
    gr.reverse_reason = reason.strip()

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.goods_receipt.reverse",
        resource_type="goods_receipt",
        resource_id=gr.id,
        after_snapshot={"receipt_no": gr.receipt_no, "reason": gr.reverse_reason},
        ip_address=actor.ip_address,
    )
    db.commit()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def serialize_direct_goods_receipts(
    db: Session,
    rows: list[GoodsReceipt],
    *,
    actor: CurrentUser | None = None,
) -> list[DirectGoodsReceiptOut]:
    if not rows:
        return []
    r_ids = [r.id for r in rows]
    wh_ids = {r.warehouse_id for r in rows}
    src_ids = {r.purchase_source_id for r in rows if r.purchase_source_id is not None}

    wh_map = {w.id: w.name for w in db.execute(select(Warehouse).where(Warehouse.id.in_(wh_ids))).scalars().all()}
    src_map = (
        {s.id: s for s in db.execute(select(PurchaseSource).where(PurchaseSource.id.in_(src_ids))).scalars().all()}
        if src_ids
        else {}
    )
    lines = db.execute(
        select(GoodsReceiptLine)
        .where(GoodsReceiptLine.receipt_id.in_(r_ids))
        .order_by(GoodsReceiptLine.receipt_id, GoodsReceiptLine.line_no)
    ).scalars().all()
    item_ids = {ln.item_id for ln in lines}
    item_map = (
        {it.id: it for it in db.execute(select(Item).where(Item.id.in_(item_ids))).scalars().all()}
        if item_ids
        else {}
    )
    uom_map = _uom_map(db)

    lines_by_r: dict[int, list[DirectGoodsReceiptLineOut]] = {}
    qty_sum_by_r: dict[int, Decimal] = {}
    types_by_r: dict[int, list[str]] = {}
    for ln in lines:
        it = item_map.get(ln.item_id)
        sku = ln.sku_snapshot or (it.sku_code if it else "")
        iname = ln.product_name_snapshot or (it.name if it else "")
        itype = ln.inventory_type_snapshot or (it.item_type if it else "finished")
        ucode = ln.uom_code or (it.uom_code if it else "PCS")
        dp = uom_map.get(ucode, 0)
        q = quantize_qty(ln.qty_received, decimal_places=dp)
        lines_by_r.setdefault(ln.receipt_id, []).append(
            DirectGoodsReceiptLineOut(
                id=ln.id,
                line_no=ln.line_no,
                item_id=ln.item_id,
                sku_code=sku,
                item_name=iname,
                inventory_type=itype,
                uom_code=ucode,
                qty_received=str(q),
                unit_cost=str(quantize_price(ln.unit_cost)),
                line_cost_total=str(quantize_money(ln.line_cost_total)),
                note=ln.note,
            )
        )
        qty_sum_by_r[ln.receipt_id] = qty_sum_by_r.get(ln.receipt_id, Decimal("0")) + q
        if itype not in types_by_r.setdefault(ln.receipt_id, []):
            types_by_r[ln.receipt_id].append(itype)

    fin_by_src = {}
    for sid, src in src_map.items():
        fin_by_src[sid] = build_reconciliation_detail(db, src, actor=actor, auto_refresh=False).summary

    out: list[DirectGoodsReceiptOut] = []
    for r in rows:
        src = src_map.get(r.purchase_source_id) if r.purchase_source_id else None
        rlines = lines_by_r.get(r.id, [])
        if len(rlines) == 0:
            summary = "—"
        elif len(rlines) == 1:
            summary = f"{rlines[0].item_name} × {rlines[0].qty_received}"
        else:
            summary = f"{rlines[0].item_name} 等 {len(rlines)} 项"
        ev_ids = list(r.evidence_file_ids or ([] if r.evidence_file_id is None else [r.evidence_file_id]))
        out.append(
            DirectGoodsReceiptOut(
                id=r.id,
                receipt_no=r.receipt_no,
                erp_receipt_no=r.erp_receipt_no,
                entity_id=r.entity_id,
                purchase_source_id=r.purchase_source_id,
                platform_code=src.platform_code if src else "",
                platform_label=platform_label(src.platform_code) if src else "",
                platform_order_no=src.platform_order_no if src else "",
                warehouse_id=r.warehouse_id,
                warehouse_name=wh_map.get(r.warehouse_id, f"仓库 #{r.warehouse_id}"),
                receipt_date=r.receipt_date,
                status=r.status,
                total_qty=str(qty_sum_by_r.get(r.id, Decimal("0"))),
                item_summary=summary,
                inventory_types=types_by_r.get(r.id, []),
                evidence_file_ids=ev_ids,
                note=r.note,
                confirmed_by=r.confirmed_by,
                confirmed_at=r.confirmed_at,
                reversed_by=r.reversed_by,
                reversed_at=r.reversed_at,
                reverse_reason=r.reverse_reason,
                finance_summary=fin_by_src.get(r.purchase_source_id) if r.purchase_source_id else None,
                lines=rlines,
                created_at=r.created_at,
            )
        )
    return out


def list_direct_goods_receipts(
    db: Session,
    *,
    entity_id: int | None = None,
    platform_code: str | None = None,
    platform_order_no: str | None = None,
    receipt_no: str | None = None,
    erp_receipt_no: str | None = None,
    warehouse_id: int | None = None,
    inventory_type: str | None = None,
    status: str | None = None,
    finance_status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str = "",
    page: int = 1,
    page_size: int = 50,
    actor: CurrentUser | None = None,
) -> DirectGoodsReceiptListOut:
    filters = []
    if entity_id is not None:
        filters.append(GoodsReceipt.entity_id == entity_id)
    if warehouse_id is not None:
        filters.append(GoodsReceipt.warehouse_id == warehouse_id)
    if status:
        filters.append(GoodsReceipt.status == status)
    if date_from is not None:
        filters.append(GoodsReceipt.receipt_date >= date_from)
    if date_to is not None:
        filters.append(GoodsReceipt.receipt_date <= date_to)
    if receipt_no:
        filters.append(GoodsReceipt.receipt_no.contains(receipt_no.strip(), autoescape=True))
    if erp_receipt_no:
        filters.append(GoodsReceipt.erp_receipt_no.contains(erp_receipt_no.strip(), autoescape=True))
    if platform_code:
        sub = select(PurchaseSource.id).where(PurchaseSource.platform_code == platform_code.strip().lower())
        filters.append(GoodsReceipt.purchase_source_id.in_(sub))
    if platform_order_no:
        sub = select(PurchaseSource.id).where(
            PurchaseSource.platform_order_no.contains(platform_order_no.strip(), autoescape=True)
        )
        filters.append(GoodsReceipt.purchase_source_id.in_(sub))
    if inventory_type:
        sub = select(GoodsReceiptLine.receipt_id).where(GoodsReceiptLine.inventory_type_snapshot == inventory_type)
        filters.append(GoodsReceipt.id.in_(sub))
    if search.strip():
        kw = search.strip()
        src_sub = select(PurchaseSource.id).where(PurchaseSource.platform_order_no.contains(kw, autoescape=True))
        line_sub = select(GoodsReceiptLine.receipt_id).where(
            or_(
                GoodsReceiptLine.sku_snapshot.contains(kw, autoescape=True),
                GoodsReceiptLine.product_name_snapshot.contains(kw, autoescape=True),
            )
        )
        filters.append(
            or_(
                GoodsReceipt.receipt_no.contains(kw, autoescape=True),
                GoodsReceipt.erp_receipt_no.contains(kw, autoescape=True),
                GoodsReceipt.purchase_source_id.in_(src_sub),
                GoodsReceipt.id.in_(line_sub),
            )
        )

    rows = db.execute(
        select(GoodsReceipt).where(*filters).order_by(GoodsReceipt.receipt_date.desc(), GoodsReceipt.id.desc())
    ).scalars().all()
    serialized = serialize_direct_goods_receipts(db, list(rows), actor=actor)
    if finance_status:
        serialized = [
            r for r in serialized if (r.finance_summary and r.finance_summary.overall_status == finance_status)
        ]

    draft_count = sum(1 for r in serialized if r.status == "draft")
    posted_count = sum(1 for r in serialized if r.status == "posted")
    incomplete_finance_count = sum(
        1 for r in serialized if not r.finance_summary or r.finance_summary.overall_status != "completed"
    )
    total = len(serialized)
    start = (page - 1) * page_size
    return DirectGoodsReceiptListOut(
        items=serialized[start : start + page_size],
        total=total,
        draft_count=draft_count,
        posted_count=posted_count,
        incomplete_finance_count=incomplete_finance_count,
        page=page,
        page_size=page_size,
    )


def serialize_purchase_source(db: Session, src: PurchaseSource) -> PurchaseSourceOut:
    pname = None
    if src.payer_party_id:
        p = db.get(Party, src.payer_party_id)
        pname = p.name if p else None
    rcnt = db.execute(
        select(func.count(GoodsReceipt.id)).where(GoodsReceipt.purchase_source_id == src.id)
    ).scalar_one()
    return PurchaseSourceOut(
        id=src.id,
        entity_id=src.entity_id,
        platform_code=src.platform_code,
        platform_label=platform_label(src.platform_code),
        platform_order_no=src.platform_order_no,
        order_date=src.order_date,
        paid_at=src.paid_at,
        payer_party_id=src.payer_party_id,
        payer_name=pname,
        supplier_name=src.supplier_name,
        paid_amount=str(quantize_money(src.paid_amount)) if src.paid_amount is not None else None,
        currency_code=src.currency_code,
        evidence_file_ids=list(src.evidence_file_ids or []),
        note=src.note,
        receipt_count=rcnt,
        created_at=src.created_at,
    )


def get_inventory_balances(
    db: Session,
    *,
    entity_id: int | None = None,
    warehouse_id: int | None = None,
    inventory_type: str | None = None,
    search: str = "",
) -> list[InventoryBalanceRowOut]:
    uom_map = _uom_map(db)
    stmt = (
        select(
            Warehouse.entity_id,
            Warehouse.id,
            Warehouse.name,
            Item.id,
            Item.sku_code,
            Item.name,
            InventoryMovement.inventory_type,
            Item.uom_code,
            Item.safety_stock_qty,
            func.coalesce(
                func.sum(case((InventoryMovement.qty_delta > 0, InventoryMovement.qty_delta), else_=0)), 0
            ).label("in_qty"),
            func.coalesce(
                func.sum(case((InventoryMovement.qty_delta < 0, -InventoryMovement.qty_delta), else_=0)), 0
            ).label("out_qty"),
            func.coalesce(func.sum(InventoryMovement.qty_delta), 0).label("on_hand"),
        )
        .select_from(InventoryMovement)
        .join(Warehouse, Warehouse.id == InventoryMovement.warehouse_id)
        .join(Item, Item.id == InventoryMovement.item_id)
        .group_by(
            Warehouse.entity_id,
            Warehouse.id,
            Warehouse.name,
            Item.id,
            Item.sku_code,
            Item.name,
            InventoryMovement.inventory_type,
            Item.uom_code,
            Item.safety_stock_qty,
        )
        .order_by(Warehouse.id, Item.sku_code)
    )
    if entity_id is not None:
        stmt = stmt.where(Warehouse.entity_id == entity_id)
    if warehouse_id is not None:
        stmt = stmt.where(Warehouse.id == warehouse_id)
    if inventory_type:
        stmt = stmt.where(InventoryMovement.inventory_type == inventory_type)
    if search.strip():
        kw = search.strip()
        stmt = stmt.where(or_(Item.sku_code.contains(kw, autoescape=True), Item.name.contains(kw, autoescape=True)))

    rows = db.execute(stmt).all()
    out: list[InventoryBalanceRowOut] = []
    for eid, wid, wname, iid, sku, iname, itype, ucode, safety, in_q, out_q, on_hand in rows:
        dp = uom_map.get(ucode, 0)
        iq = quantize_qty(in_q, decimal_places=dp)
        oq = quantize_qty(out_q, decimal_places=dp)
        oh = quantize_qty(on_hand, decimal_places=dp)
        sf = quantize_qty(safety, decimal_places=dp)
        out.append(
            InventoryBalanceRowOut(
                entity_id=eid,
                warehouse_id=wid,
                warehouse_name=wname,
                item_id=iid,
                sku_code=sku,
                item_name=iname,
                inventory_type=itype,
                uom_code=ucode,
                in_qty=str(iq),
                out_qty=str(oq),
                on_hand_qty=str(oh),
                safety_stock_qty=str(sf),
                below_safety=oh < sf,
            )
        )
    return out


def create_inventory_issue(
    db: Session,
    payload: InventoryIssueCreateRequest,
    actor: CurrentUser,
) -> InventoryIssueOut:
    wh = db.get(Warehouse, payload.warehouse_id)
    if not wh or wh.entity_id != payload.entity_id or not wh.is_active:
        raise AppError("WAREHOUSE_INVALID", "出库仓库不存在、已停用或不属于当前主体", status_code=400)
    it = db.get(Item, payload.item_id)
    if not it or it.entity_id != payload.entity_id or not it.is_active:
        raise AppError("ITEM_INVALID", "货品不存在、已停用或不属于当前主体", status_code=400)
    inv_type = payload.inventory_type or it.item_type
    if inv_type != it.item_type:
        raise AppError("INVENTORY_TYPE_MISMATCH", f"货品 {it.sku_code} 档案类型为 {it.item_type}", status_code=400)

    dp = _uom_map(db).get(it.uom_code, 0)
    qty = quantize_qty(payload.qty, decimal_places=dp, field_name="qty")
    if qty <= Decimal("0"):
        raise AppError("INVALID_QTY", "出库数量必须大于 0", status_code=400)
    ev_ids = _check_evidence_ids(db, payload.evidence_file_ids, payload.entity_id)

    issue_no = _next_doc_no(db, "ISS", payload.issue_date, InventoryIssue, "issue_no")
    issue = InventoryIssue(
        issue_no=issue_no,
        entity_id=payload.entity_id,
        warehouse_id=wh.id,
        item_id=it.id,
        inventory_type=inv_type,
        qty=qty,
        issue_date=payload.issue_date,
        reason_type=payload.reason_type,
        status="draft",
        evidence_file_ids=ev_ids,
        note=payload.note.strip(),
        created_by=actor.id,
    )
    db.add(issue)
    db.commit()
    return serialize_inventory_issues(db, [issue])[0]


def confirm_inventory_issue(db: Session, issue_id: int, actor: CurrentUser) -> InventoryIssueOut:
    issue = db.execute(
        select(InventoryIssue)
        .where(InventoryIssue.id == issue_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not issue:
        raise AppError("ISSUE_NOT_FOUND", "出库单不存在", status_code=404)
    if issue.status == "confirmed":
        return serialize_inventory_issues(db, [issue])[0]

    # Lock movements for this (entity, warehouse, item, inventory_type) to prevent concurrent negative stock
    lock_key = f"inv_bal:{issue.entity_id}:{issue.warehouse_id}:{issue.item_id}:{issue.inventory_type}"
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(lock_key, 0))))

    on_hand = Decimal(
        db.execute(
            select(func.coalesce(func.sum(InventoryMovement.qty_delta), 0)).where(
                InventoryMovement.entity_id == issue.entity_id,
                InventoryMovement.warehouse_id == issue.warehouse_id,
                InventoryMovement.item_id == issue.item_id,
                InventoryMovement.inventory_type == issue.inventory_type,
            )
        ).scalar_one()
        or 0
    )
    if on_hand < Decimal(issue.qty):
        raise AppError(
            "INSUFFICIENT_STOCK",
            f"库存不足，禁止负库存出库：当前可用数量 {on_hand}，请求出库 {issue.qty}",
            status_code=409,
        )

    idem_key = f"issue_out:{issue.id}"
    mv = db.execute(
        select(InventoryMovement).where(InventoryMovement.idempotency_key == idem_key)
    ).scalar_one_or_none()
    if not mv:
        mv_no = _next_doc_no(db, "MOV", issue.issue_date, InventoryMovement, "movement_no")
        mv = InventoryMovement(
            movement_no=mv_no,
            entity_id=issue.entity_id,
            warehouse_id=issue.warehouse_id,
            item_id=issue.item_id,
            inventory_type=issue.inventory_type,
            movement_date=issue.issue_date,
            movement_type="outbound",
            qty_delta=-Decimal(issue.qty),
            unit_cost=Decimal("0"),
            total_cost=Decimal("0"),
            shortage_qty=Decimal("0"),
            is_negative_stock=False,
            source_type="inventory_issue",
            source_id=str(issue.id),
            source_line_id=None,
            idempotency_key=idem_key,
            note=f"出库单 {issue.issue_no} ({issue.reason_type}) {issue.note}".strip(),
            created_by=actor.id,
        )
        db.add(mv)
        db.flush()

    issue.status = "confirmed"
    issue.movement_id = mv.id
    issue.confirmed_by = actor.id
    issue.confirmed_at = datetime.now(timezone.utc)

    write_audit_log(
        db,
        actor_user_id=actor.id,
        actor_username=actor.username,
        action="coffee.inventory_issue.confirm",
        resource_type="inventory_issue",
        resource_id=issue.id,
        after_snapshot={"issue_no": issue.issue_no, "qty": str(issue.qty), "movement_id": mv.id},
        ip_address=actor.ip_address,
    )
    db.commit()
    return serialize_inventory_issues(db, [issue])[0]


def serialize_inventory_issues(db: Session, rows: list[InventoryIssue]) -> list[InventoryIssueOut]:
    if not rows:
        return []
    wh_map = {
        w.id: w.name
        for w in db.execute(select(Warehouse).where(Warehouse.id.in_({r.warehouse_id for r in rows}))).scalars().all()
    }
    it_map = {
        i.id: i
        for i in db.execute(select(Item).where(Item.id.in_({r.item_id for r in rows}))).scalars().all()
    }
    uom_map = _uom_map(db)
    out: list[InventoryIssueOut] = []
    for r in rows:
        it = it_map.get(r.item_id)
        ucode = it.uom_code if it else "PCS"
        dp = uom_map.get(ucode, 0)
        out.append(
            InventoryIssueOut(
                id=r.id,
                issue_no=r.issue_no,
                entity_id=r.entity_id,
                warehouse_id=r.warehouse_id,
                warehouse_name=wh_map.get(r.warehouse_id, ""),
                item_id=r.item_id,
                sku_code=it.sku_code if it else "",
                item_name=it.name if it else "",
                inventory_type=r.inventory_type,
                uom_code=ucode,
                qty=str(quantize_qty(r.qty, decimal_places=dp)),
                issue_date=r.issue_date,
                reason_type=r.reason_type,
                status=r.status,
                evidence_file_ids=list(r.evidence_file_ids or []),
                note=r.note,
                movement_id=r.movement_id,
                confirmed_at=r.confirmed_at,
                created_at=r.created_at,
            )
        )
    return out
