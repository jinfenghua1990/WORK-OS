"""Direct Coffee Goods Receipts (platform-source driven), Inventory Balances, Movements & Issues."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.cache import get_or_set
from app.core.errors import AppError
from app.core.precision import parse_decimal, quantize_money, quantize_price, quantize_qty
from app.modules.evidence.models import EvidenceFile
from app.modules.foundation.deps import CurrentUser
from app.modules.foundation.models import Party, Uom
from app.modules.foundation.service import write_audit_log

from . import service as inventory
from .inventory_summary import inbound_activity
from .finance_recon_service import (
    build_reconciliation_detail,
    build_reconciliation_summaries_batch,
    run_conservative_auto_match,
)
from .models import (
    CoffeePurchaseFinanceLink,
    FifoConsumption,
    GoodsReceipt,
    GoodsReceiptLine,
    InventoryIssue,
    InventoryLot,
    InventoryMovement,
    Item,
    PackagingBom,
    PurchaseSource,
    Warehouse,
)
from .schemas import (
    DirectGoodsReceiptCreateRequest,
    DirectGoodsReceiptLineOut,
    DirectGoodsReceiptListOut,
    DirectGoodsReceiptOut,
    DirectGoodsReceiptUpdateRequest,
    DirectGoodsReceiptSplitRequest,
    DirectReceiptPackagingOut,
    DirectReceiptPackagingRequirementOut,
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
        select(col).where(col.op("~")(f"^{head}[0-9]+$")).order_by(func.length(col).desc(), col.desc()).limit(1)
    ).scalar_one_or_none()
    seq = 1
    if last and last.startswith(head):
        tail = last[len(head):]
        if tail.isdigit():
            seq = int(tail) + 1
    return f"{head}{seq:04d}"


REFERENCE_CACHE_TTL_SECONDS = 300.0


def _uom_map(db: Session) -> dict[str, int]:
    # 远程库单次往返约 250ms，计量单位几乎不变，短 TTL 缓存避免每次请求都往返一次。
    def load() -> dict[str, int]:
        return {u.code: u.decimal_places for u in db.execute(select(Uom)).scalars().all()}

    return dict(get_or_set("coffee:uom_decimals", REFERENCE_CACHE_TTL_SECONDS, load))


def _warehouse_names(db: Session) -> dict[int, str]:
    def load() -> dict[int, str]:
        return {w.id: w.name for w in db.execute(select(Warehouse)).scalars().all()}

    return dict(get_or_set("coffee:warehouse_names", REFERENCE_CACHE_TTL_SECONDS, load))


def _check_evidence_ids(db: Session, ids: list[int], entity_id: int) -> list[int]:
    clean: list[int] = []
    seen: set[int] = set()
    for eid in ids:
        if eid in seen:
            continue
        ev = db.get(EvidenceFile, eid)
        if not ev or ev.entity_id not in (None, entity_id):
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


def _lock_erp_number(db, entity_id, number):
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"erp-gr:{entity_id}:{number}", 0))))


def _check_erp_number(db, entity_id, number, exclude=None):
    number = (number or "").strip()
    if not number:
        return None
    _lock_erp_number(db, entity_id, number)
    if db.scalar(select(GoodsReceipt.id).where(
            GoodsReceipt.entity_id == entity_id, GoodsReceipt.status != "reversed",
            GoodsReceipt.erp_receipt_no == number, GoodsReceipt.id != exclude).limit(1)):
        raise AppError("DUPLICATE_RECEIPT", f"入库单号 {number} 已存在，请核对原单", status_code=409)
    return number


def create_direct_goods_receipt(
    db: Session,
    payload: DirectGoodsReceiptCreateRequest,
    actor: CurrentUser,
    *,
    commit: bool = True,
    auto_match: bool = True,
) -> DirectGoodsReceiptOut:
    wh = db.get(Warehouse, payload.warehouse_id)
    if not wh or wh.entity_id != payload.entity_id or not wh.is_active:
        raise AppError("WAREHOUSE_INVALID", "收货仓库不存在、已停用或不属于当前经营主体", status_code=400)

    ev_ids = _check_evidence_ids(db, payload.evidence_file_ids, payload.entity_id)
    uom_map = _uom_map(db)
    checked = _validate_receipt_lines(db, payload.entity_id, payload.lines, uom_map)
    for item, *_ in checked:
        inventory.check_receiving_warehouse(item, wh.id)

    erp_no = _check_erp_number(db, payload.entity_id, payload.erp_receipt_no)
    src, _ = get_or_create_purchase_source(db, entity_id=payload.entity_id, src_in=payload.source, actor=actor)
    receipt_no = _next_doc_no(db, "GR", payload.receipt_date, GoodsReceipt, "receipt_no")

    gr = GoodsReceipt(
        receipt_no=receipt_no,
        erp_receipt_no=erp_no,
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

    if auto_match:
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
    if commit:
        db.commit()
    else:
        db.flush()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def require_direct_receipt(gr):
    if gr.po_id is not None or not gr.purchase_source_id:
        raise AppError("RECEIPT_PATH_MISMATCH", "采购订单入库请通过原采购单办理", status_code=409)


def _correct_order_day(src, day):
    # 下单日期与实际付款日期独立维护。
    src.order_date = day


def update_direct_goods_receipt(
    db: Session,
    receipt_id: int,
    payload: DirectGoodsReceiptUpdateRequest,
    actor: CurrentUser,
    *, commit: bool = True,
) -> DirectGoodsReceiptOut:
    gr = db.execute(
        select(GoodsReceipt).where(GoodsReceipt.id == receipt_id).with_for_update()
    ).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    require_direct_receipt(gr)
    if gr.status in ("posted", "reversed") and payload.model_fields_set <= {"note", "order_date"}:
        src = db.get(PurchaseSource, gr.purchase_source_id) if gr.purchase_source_id else None
        if "order_date" in payload.model_fields_set and src is None:
            raise AppError("SOURCE_NOT_FOUND", "采购来源不存在，无法修改下单日期", status_code=409)
        before = {"note": gr.note, "order_date": src.order_date if src else None, "paid_at": src.paid_at if src else None}
        if "note" in payload.model_fields_set and payload.note is not None:
            gr.note = payload.note.strip()
        if "order_date" in payload.model_fields_set:
            _correct_order_day(src, payload.order_date)
        write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                        action="coffee.goods_receipt.update_metadata", resource_type="goods_receipt",
                        resource_id=gr.id, before_snapshot=before,
                        after_snapshot={"note": gr.note, "order_date": src.order_date if src else None, "paid_at": src.paid_at if src else None},
                        ip_address=actor.ip_address)
        if commit: db.commit()
        else: db.flush()
        return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]
    if gr.status != "draft":
        raise AppError("RECEIPT_NOT_DRAFT", "仅草稿状态入库单允许编辑；已入库单据请使用冲销", status_code=409)

    if payload.warehouse_id is not None:
        wh = db.get(Warehouse, payload.warehouse_id)
        if not wh or wh.entity_id != gr.entity_id or not wh.is_active:
            raise AppError("WAREHOUSE_INVALID", "收货仓库不存在、已停用或不属于当前经营主体", status_code=400)
        if payload.lines is None:
            for item in db.scalars(select(Item).join(GoodsReceiptLine, GoodsReceiptLine.item_id == Item.id)
                                   .where(GoodsReceiptLine.receipt_id == gr.id)):
                inventory.check_receiving_warehouse(item, wh.id)
        gr.warehouse_id = wh.id
    if payload.receipt_date is not None:
        gr.receipt_date = payload.receipt_date
        gr.period_ym = payload.receipt_date.strftime("%Y-%m")
    if "erp_receipt_no" in payload.model_fields_set:
        gr.erp_receipt_no = _check_erp_number(db, gr.entity_id, payload.erp_receipt_no, gr.id)
    if payload.evidence_file_ids is not None:
        ev_ids = _check_evidence_ids(db, payload.evidence_file_ids, gr.entity_id)
        gr.evidence_file_ids = ev_ids
        gr.evidence_file_id = ev_ids[0] if ev_ids else None
    if payload.note is not None:
        gr.note = payload.note.strip()
    if payload.source is not None:
        original_source_id = gr.purchase_source_id
        src, _ = get_or_create_purchase_source(db, entity_id=gr.entity_id, src_in=payload.source, actor=actor)
        if src.id != original_source_id and original_source_id is not None:
            active_linked = Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(CoffeePurchaseFinanceLink.linked_amount), 0)).where(
                        CoffeePurchaseFinanceLink.purchase_source_id == original_source_id,
                        CoffeePurchaseFinanceLink.link_kind == "invoice",
                        CoffeePurchaseFinanceLink.status == "active",
                    )
                ) or 0
            )
            if active_linked > Decimal("0"):
                other_total = Decimal(
                    db.scalar(
                        select(func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0))
                        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
                        .where(
                            GoodsReceipt.purchase_source_id == original_source_id,
                            GoodsReceipt.id != gr.id,
                            GoodsReceipt.entity_id == gr.entity_id,
                            GoodsReceipt.po_id.is_(None),
                            GoodsReceipt.status != "reversed",
                        )
                    ) or 0
                )
                if active_linked > other_total:
                    raise AppError(
                        "LINKED_INVOICE_EXCEEDS_PURCHASE",
                        f"原采购订单已关联发票 ¥{quantize_money(active_linked)}，移出本入库单后剩余采购额 ¥{quantize_money(other_total)} 不足，请先解除或调整发票关联",
                        status_code=409,
                    )
        if src.id == original_source_id and "order_date" in payload.source.model_fields_set:
            previous_order_date = src.order_date
            if previous_order_date != payload.source.order_date:
                _correct_order_day(src, payload.source.order_date)
                write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
                                action="coffee.purchase_source.order_date.correct", resource_type="purchase_source",
                                resource_id=src.id, before_snapshot={"order_date": previous_order_date},
                                after_snapshot={"order_date": src.order_date}, ip_address=actor.ip_address)
        gr.purchase_source_id = src.id
    if payload.lines is not None:
        if not payload.lines:
            raise AppError("EMPTY_LINES", "入库明细不能为空", status_code=400)
        uom_map = _uom_map(db)
        checked = _validate_receipt_lines(db, gr.entity_id, payload.lines, uom_map)
        for item, *_ in checked:
            inventory.check_receiving_warehouse(item, gr.warehouse_id)
        if gr.purchase_source_id is not None:
            active_linked = Decimal(
                db.scalar(
                    select(func.coalesce(func.sum(CoffeePurchaseFinanceLink.linked_amount), 0)).where(
                        CoffeePurchaseFinanceLink.purchase_source_id == gr.purchase_source_id,
                        CoffeePurchaseFinanceLink.link_kind == "invoice",
                        CoffeePurchaseFinanceLink.status == "active",
                    )
                ) or 0
            )
            if active_linked > Decimal("0"):
                other_total = Decimal(
                    db.scalar(
                        select(func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0))
                        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
                        .where(
                            GoodsReceipt.purchase_source_id == gr.purchase_source_id,
                            GoodsReceipt.id != gr.id,
                            GoodsReceipt.entity_id == gr.entity_id,
                            GoodsReceipt.po_id.is_(None),
                            GoodsReceipt.status != "reversed",
                        )
                    ) or 0
                )
                new_receipt_total = sum((line_total for _, _, _, _, line_total, _ in checked), Decimal("0"))
                new_source_total = quantize_money(other_total + new_receipt_total)
                if active_linked > new_source_total:
                    raise AppError(
                        "LINKED_INVOICE_EXCEEDS_PURCHASE",
                        f"该采购订单已关联发票 ¥{quantize_money(active_linked)}，修改后采购总额 ¥{new_source_total} 不足，请先调整或解除发票关联",
                        status_code=409,
                    )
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
    if commit: db.commit()
    else: db.flush()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def split_direct_goods_receipt(db: Session, receipt_id: int, payload: DirectGoodsReceiptSplitRequest, actor: CurrentUser) -> list[DirectGoodsReceiptOut]:
    """Split a draft without posting stock or duplicating its purchase source."""
    gr = db.execute(select(GoodsReceipt).where(GoodsReceipt.id == receipt_id).with_for_update()).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    require_direct_receipt(gr)
    if gr.status != "draft":
        raise AppError("RECEIPT_NOT_DRAFT", "仅草稿入库单可以拆分", status_code=409)
    lines = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).order_by(GoodsReceiptLine.line_no).with_for_update()).all()
    requested = {part.line_id: part.qty for part in payload.lines}
    if len(requested) != len(payload.lines):
        raise AppError("INVALID_SPLIT_LINES", "拆分明细重复", status_code=400)
    if set(requested) != {line.id for line in lines}:
        raise AppError("RECEIPT_CHANGED", "单据明细已变化，请刷新后重新拆分", status_code=409)
    expected = {part.line_id: part.expected_qty for part in payload.lines}
    if any(line.id in expected and expected[line.id] != line.qty_received for line in lines):
        raise AppError("RECEIPT_CHANGED", "单据数量已变化，请刷新后重新拆分", status_code=409)
    units = _uom_map(db)
    plan = []
    for line in lines:
        qty = requested.get(line.id, Decimal("0"))
        precision = units.get(line.uom_code, 0)
        if qty < 0 or qty > line.qty_received or quantize_qty(qty, decimal_places=precision) != qty:
            raise AppError("INVALID_SPLIT_QTY", f"SKU {line.sku_snapshot} 的拆分数量无效或超出原数量", status_code=400)
        if qty:
            plan.append((line, qty))
    if not plan or all(requested.get(line.id, Decimal("0")) == line.qty_received for line in lines):
        raise AppError("INVALID_SPLIT_QTY", "拆分后原单和新单都必须至少保留一项商品", status_code=400)
    new = GoodsReceipt(receipt_no=_next_doc_no(db, "GR", gr.receipt_date, GoodsReceipt, "receipt_no"),
        erp_receipt_no=None, entity_id=gr.entity_id, po_id=None, purchase_source_id=gr.purchase_source_id,
        warehouse_id=gr.warehouse_id, receipt_date=gr.receipt_date, period_ym=gr.period_ym, status="draft",
        evidence_file_id=gr.evidence_file_id, evidence_file_ids=list(gr.evidence_file_ids or []),
        note=gr.note, created_by=actor.id)
    db.add(new); db.flush()
    details = []
    for index, (line, qty) in enumerate(plan, 1):
        old_qty, old_amount = line.qty_received, line.line_cost_total
        split_amount = old_amount if qty == old_qty else quantize_money(old_amount * qty / old_qty, minor_unit=4)
        db.add(GoodsReceiptLine(receipt_id=new.id, line_no=index, po_line_id=None, item_id=line.item_id,
            sku_snapshot=line.sku_snapshot, product_name_snapshot=line.product_name_snapshot,
            inventory_type_snapshot=line.inventory_type_snapshot, uom_code=line.uom_code,
            qty_received=qty, unit_cost=line.unit_cost, line_cost_total=split_amount, note=line.note))
        details.append({"line_id": line.id, "sku": line.sku_snapshot, "original_qty": str(old_qty),
                        "split_qty": str(qty), "original_amount": str(old_amount), "split_amount": str(split_amount)})
        if qty == old_qty:
            db.delete(line)
        else:
            line.qty_received = old_qty - qty
            line.line_cost_total = old_amount - split_amount
    write_audit_log(db, actor_user_id=actor.id, actor_username=actor.username,
        action="coffee.goods_receipt.split_draft", resource_type="goods_receipt", resource_id=gr.id,
        after_snapshot={"original_receipt_no": gr.receipt_no, "new_receipt_no": new.receipt_no,
                        "new_receipt_id": new.id, "lines": details}, ip_address=actor.ip_address)
    db.flush()
    result = serialize_direct_goods_receipts(db, [gr, new], actor=actor)
    db.commit()
    return result


def _build_packaging_requirements(
    db: Session,
    gr: GoodsReceipt,
    lines: list[GoodsReceiptLine],
    items: dict[int, Item],
    uom_map: dict[str, int],
    *,
    packaging_warehouse_id: int | None = None,
    include_same_receipt_consumables: bool = False,
) -> list[DirectReceiptPackagingRequirementOut]:
    finished_ids = [
        ln.item_id for ln in lines
        if ln.item_id in items and items[ln.item_id].item_type == "finished"
    ]
    if not finished_ids:
        return []
    bom_rows = db.execute(
        select(PackagingBom, Item)
        .outerjoin(Item, Item.id == PackagingBom.consumable_item_id)
        .where(PackagingBom.finished_item_id.in_(set(finished_ids)), PackagingBom.is_active.is_(True))
        .order_by(PackagingBom.finished_item_id, PackagingBom.consumable_item_id)
    ).all()
    boms_by_fin: dict[int, list[tuple[PackagingBom, Item | None]]] = {}
    for bom, con in bom_rows:
        boms_by_fin.setdefault(bom.finished_item_id, []).append((bom, con))
    if not boms_by_fin:
        return []

    same_receipt_con_qty: dict[tuple[int, int], Decimal] = {}
    if include_same_receipt_consumables:
        for ln in lines:
            it = items.get(ln.item_id)
            if it and it.item_type == "consumable":
                dp = uom_map.get(it.uom_code, 0)
                q = quantize_qty(ln.qty_received, decimal_places=dp)
                key = (gr.warehouse_id, it.id)
                same_receipt_con_qty[key] = same_receipt_con_qty.get(key, Decimal("0")) + q

    agg: dict[tuple[int | None, int], dict] = {}
    for ln in lines:
        fin = items.get(ln.item_id)
        if not fin or fin.item_type != "finished":
            continue
        for bom, con in boms_by_fin.get(fin.id, []):
            if not con:
                continue
            con_dec = uom_map.get(con.uom_code, 0)
            need = quantize_qty(Decimal(ln.qty_received) * Decimal(bom.qty_per_unit), decimal_places=con_dec)
            if need <= Decimal("0"):
                continue
            wh_id = con.logical_warehouse_id if packaging_warehouse_id is None else packaging_warehouse_id
            key = (wh_id, con.id)
            entry = agg.get(key)
            if entry is None:
                entry = {
                    "con": con,
                    "wh_id": wh_id,
                    "need": Decimal("0"),
                    "finished_skus": [],
                }
                agg[key] = entry
            entry["need"] += need
            if fin.sku_code not in entry["finished_skus"]:
                entry["finished_skus"].append(fin.sku_code)

    wh_ids = sorted({wh_id for wh_id, _ in agg if wh_id is not None})
    con_ids_in_agg = sorted({con_id for wh_id, con_id in agg if wh_id is not None})
    lot_stats: dict[tuple[int, int], tuple[Decimal, Decimal]] = {}
    if wh_ids and con_ids_in_agg:
        for wh_id, item_id, avail_date, total_avail in db.execute(
            select(
                InventoryLot.warehouse_id,
                InventoryLot.item_id,
                func.coalesce(
                    func.sum(
                        case(
                            (InventoryLot.receipt_date <= gr.receipt_date, InventoryLot.remaining_qty),
                            else_=0,
                        )
                    ),
                    0,
                ).label("avail_on_date"),
                func.coalesce(func.sum(InventoryLot.remaining_qty), 0).label("total_avail"),
            )
            .where(
                InventoryLot.entity_id == gr.entity_id,
                InventoryLot.warehouse_id.in_(wh_ids),
                InventoryLot.item_id.in_(con_ids_in_agg),
                InventoryLot.remaining_qty > 0,
            )
            .group_by(InventoryLot.warehouse_id, InventoryLot.item_id)
        ).all():
            lot_stats[(int(wh_id), int(item_id))] = (
                Decimal(avail_date or 0),
                Decimal(total_avail or 0),
            )
    wh_names = _warehouse_names(db) if wh_ids else {}

    out: list[DirectReceiptPackagingRequirementOut] = []
    for (wh_id, con_id), entry in sorted(agg.items(), key=lambda kv: (kv[1]["con"].sku_code, kv[0][0] or 0)):
        con: Item = entry["con"]
        con_dec = uom_map.get(con.uom_code, 0)
        req_qty = quantize_qty(entry["need"], decimal_places=con_dec)
        if wh_id is None:
            out.append(
                DirectReceiptPackagingRequirementOut(
                    consumable_item_id=con.id,
                    sku_code=con.sku_code,
                    item_name=con.name,
                    warehouse_id=None,
                    warehouse_name="",
                    uom_code=con.uom_code,
                    required_qty=str(req_qty),
                    available_on_date=str(quantize_qty(Decimal("0"), decimal_places=con_dec)),
                    total_on_hand=str(quantize_qty(Decimal("0"), decimal_places=con_dec)),
                    shortage_qty=str(req_qty),
                    date_mismatch=False,
                    warehouse_unassigned=True,
                    finished_skus=entry["finished_skus"],
                )
            )
            continue

        base_avail, base_total = lot_stats.get((wh_id, con.id), (Decimal("0"), Decimal("0")))
        same_extra = same_receipt_con_qty.get((wh_id, con.id), Decimal("0"))
        avail_on_date = base_avail + same_extra
        total_avail = base_total + same_extra

        avail_on_date = quantize_qty(avail_on_date, decimal_places=con_dec)
        total_avail = quantize_qty(total_avail, decimal_places=con_dec)
        shortage = quantize_qty(max(Decimal("0"), req_qty - avail_on_date), decimal_places=con_dec)
        date_mismatch = shortage > Decimal("0") and total_avail >= req_qty
        out.append(
            DirectReceiptPackagingRequirementOut(
                consumable_item_id=con.id,
                sku_code=con.sku_code,
                item_name=con.name,
                warehouse_id=wh_id,
                warehouse_name=wh_names.get(wh_id, f"仓库 #{wh_id}"),
                uom_code=con.uom_code,
                required_qty=str(req_qty),
                available_on_date=str(avail_on_date),
                total_on_hand=str(total_avail),
                shortage_qty=str(shortage),
                date_mismatch=date_mismatch,
                warehouse_unassigned=False,
                finished_skus=entry["finished_skus"],
            )
        )
    return out


def get_direct_receipt_packaging(
    db: Session,
    receipt_id: int,
    *,
    packaging_warehouse_id: int | None = None,
) -> DirectReceiptPackagingOut:
    gr = db.get(GoodsReceipt, receipt_id)
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    require_direct_receipt(gr)
    line_rows = db.execute(
        select(GoodsReceiptLine, Item)
        .outerjoin(Item, Item.id == GoodsReceiptLine.item_id)
        .where(GoodsReceiptLine.receipt_id == gr.id)
        .order_by(GoodsReceiptLine.line_no)
    ).all()
    lines = [ln for ln, _ in line_rows]
    items: dict[int, Item] = {}
    for _, item in line_rows:
        if item is not None:
            items[item.id] = item
    uom_map = _uom_map(db)

    reqs = _build_packaging_requirements(
        db, gr, lines, items, uom_map,
        packaging_warehouse_id=packaging_warehouse_id,
        include_same_receipt_consumables=(gr.status == "draft"),
    )
    pkg_mvs = list(
        db.scalars(
            select(InventoryMovement).where(
                InventoryMovement.entity_id == gr.entity_id,
                InventoryMovement.source_type == "goods_receipt",
                InventoryMovement.source_id == str(gr.id),
                InventoryMovement.movement_type == "packaging_use",
            )
        ).all()
    )
    pkg_mv_ids = [mv.id for mv in pkg_mvs]
    reversed_pkg_ids = (
        {
            int(k.split(":", 1)[1])
            for k in db.scalars(
                select(InventoryMovement.idempotency_key).where(
                    InventoryMovement.idempotency_key.in_([f"pkg_rev:{mid}" for mid in pkg_mv_ids])
                )
            ).all()
            if k
        }
        if pkg_mv_ids
        else set()
    )
    active_pkg_cost = sum(
        (Decimal(mv.total_cost or 0) for mv in pkg_mvs if mv.id not in reversed_pkg_ids),
        Decimal("0"),
    )
    linked_issues_rows = (
        list(
            db.scalars(
                select(InventoryIssue)
                .where(InventoryIssue.movement_id.in_(pkg_mv_ids))
                .order_by(InventoryIssue.id)
            ).all()
        )
        if pkg_mv_ids
        else []
    )
    ready = (
        all(Decimal(r.shortage_qty) <= Decimal("0") and not r.warehouse_unassigned for r in reqs)
        if gr.status == "draft"
        else True
    )
    return DirectReceiptPackagingOut(
        receipt_id=gr.id,
        receipt_no=gr.receipt_no,
        receipt_date=gr.receipt_date,
        status=gr.status,
        ready_to_confirm=ready,
        total_packaging_cost=str(quantize_money(active_pkg_cost)),
        requirements=reqs,
        linked_issues=serialize_inventory_issues(db, linked_issues_rows),
    )


def confirm_direct_goods_receipt(db: Session, receipt_id: int, actor: CurrentUser, *, commit: bool = True, packaging_warehouse_id: int | None = None) -> DirectGoodsReceiptOut:
    gr = db.execute(
        select(GoodsReceipt)
        .where(GoodsReceipt.id == receipt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    require_direct_receipt(gr)
    if gr.status == "posted":
        # Idempotent confirm
        return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]
    if gr.status != "draft":
        raise AppError("RECEIPT_NOT_CONFIRMABLE", f"当前状态 ({gr.status}) 不可确认入库", status_code=409)

    inventory._check_inventory_period(db, gr.entity_id, gr.receipt_date)
    packaging_id = packaging_warehouse_id or gr.warehouse_id
    warehouses = {wid: inventory.lock_stock(db, gr.entity_id, wid)
                  for wid in sorted({gr.warehouse_id, packaging_id})}
    wh = warehouses[gr.warehouse_id]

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
        inventory.check_receiving_warehouse(it, gr.warehouse_id)
        if ln.inventory_type_snapshot != it.item_type:
            raise AppError("INVENTORY_TYPE_MISMATCH", f"SKU {it.sku_code} 库存类型与货品档案不一致", status_code=400)
        dp = uom_map.get(it.uom_code, 0)
        qty_rec = quantize_qty(ln.qty_received, decimal_places=dp)
        if qty_rec <= Decimal("0"):
            raise AppError("INVALID_QTY", f"SKU {it.sku_code} 实收数量必须大于 0", status_code=400)

    # Pre-check all required consumables across the entire receipt before mutating inventory
    pkg_reqs = _build_packaging_requirements(
        db, gr, lines, items, uom_map,
        packaging_warehouse_id=packaging_warehouse_id,
        include_same_receipt_consumables=True,
    )
    shortages: list[str] = []
    for req in pkg_reqs:
        if req.warehouse_unassigned:
            shortages.append(f"{req.sku_code} {req.item_name}：未设置所属耗材仓")
        elif Decimal(req.shortage_qty) > Decimal("0"):
            if req.date_mismatch:
                shortages.append(
                    f"{req.sku_code} {req.item_name}：需要 {req.required_qty}，截止 {gr.receipt_date} 可用 {req.available_on_date}（当前总库存 {req.total_on_hand}，部分耗材入库日期晚于成品入库日）"
                )
            else:
                shortages.append(
                    f"{req.sku_code} {req.item_name}：需要 {req.required_qty}，可用库存 {req.available_on_date}，缺 {req.shortage_qty}"
                )
    if shortages:
        raise AppError(
            "CONSUMABLE_STOCK_INSUFFICIENT",
            f"耗材库存不足，无法确认成品入库（共 {len(shortages)} 项缺货，未扣减任何库存）：\n" + "\n".join(shortages[:20]),
            status_code=409,
        )

    latest_reversal_id = db.scalar(select(func.max(InventoryMovement.id)).where(
        InventoryMovement.entity_id == gr.entity_id,
        InventoryMovement.source_type == "goods_receipt_reversal",
        InventoryMovement.source_id == str(gr.id),
        InventoryMovement.movement_type == "reversal",
        InventoryMovement.qty_delta < 0,
    ))
    cycle_suffix = f":r{latest_reversal_id}" if latest_reversal_id else ""

    for ln in lines:
        it = items[ln.item_id]
        dp = uom_map.get(it.uom_code, 0)
        qty_rec = quantize_qty(ln.qty_received, decimal_places=dp)

        idem_key = f"gr_in:{gr.id}:{ln.id}{cycle_suffix}"
        exists_mv = db.execute(
            select(InventoryMovement).where(InventoryMovement.idempotency_key == idem_key)
        ).scalar_one_or_none()
        if exists_mv:
            continue

        unit_cost = quantize_price(ln.unit_cost)
        line_cost = quantize_money(ln.line_cost_total) if ln.line_cost_total is not None else quantize_money(qty_rec * unit_cost)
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

    # All receipt lines are available before BOM deductions, even for mixed receipts.
    packaging = []
    pkg_cost_total = Decimal("0")
    now_utc = datetime.now(timezone.utc)
    for line in lines:
        fin_item = items[line.item_id]
        line_pkg_cost, snapshot = inventory.consume_packaging(
            db, gr, line, fin_item, uom_map, actor, 2,
            packaging_warehouse_id=packaging_warehouse_id, cycle_suffix=cycle_suffix,
        )
        pkg_cost_total += line_pkg_cost
        for snap in snapshot:
            mv_id = snap["movement_id"]
            exists_issue = db.execute(
                select(InventoryIssue).where(InventoryIssue.movement_id == mv_id)
            ).scalar_one_or_none()
            if not exists_issue:
                issue_no = _next_doc_no(db, "ISS", gr.receipt_date, InventoryIssue, "issue_no")
                issue = InventoryIssue(
                    issue_no=issue_no,
                    entity_id=gr.entity_id,
                    warehouse_id=snap["warehouse_id"],
                    item_id=snap["consumable_item_id"],
                    inventory_type="consumable",
                    qty=Decimal(snap["qty_used"]),
                    issue_date=gr.receipt_date,
                    reason_type="internal_use",
                    status="confirmed",
                    evidence_file_ids=list(gr.evidence_file_ids or []),
                    note=f"正品入库 {gr.receipt_no} 自动生成耗材出库（成品 {fin_item.sku_code} × {line.qty_received}）",
                    movement_id=mv_id,
                    created_by=actor.id,
                    confirmed_by=actor.id,
                    confirmed_at=now_utc,
                )
                db.add(issue)
                db.flush()
                snap["issue_no"] = issue_no
            else:
                snap["issue_no"] = exists_issue.issue_no
        packaging.extend(snapshot)

    gr.status = "posted"
    gr.confirmed_by = actor.id
    gr.confirmed_at = now_utc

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
        after_snapshot={
            "receipt_no": gr.receipt_no,
            "status": "posted",
            "packaging_cost_total": str(quantize_money(pkg_cost_total)),
            "packaging": packaging,
        },
        ip_address=actor.ip_address,
    )
    if commit:
        db.commit()
    else:
        db.flush()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def _reverse_direct_goods_receipt_stock(
    db: Session,
    receipt_id: int,
    reason: str,
    actor: CurrentUser,
) -> GoodsReceipt:
    gr = db.execute(
        select(GoodsReceipt)
        .where(GoodsReceipt.id == receipt_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if not gr:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    require_direct_receipt(gr)

    if gr.status != "posted":
        raise AppError("RECEIPT_NOT_POSTED", "仅已入库单据可执行冲销", status_code=409)

    lines = db.execute(
        select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id).order_by(GoodsReceiptLine.line_no)
    ).scalars().all()
    if gr.journal_entry_id or gr.subledger_item_id or gr.packaging_journal_entry_id:
        raise AppError("RECEIPT_POSTED_TO_LEDGER", "入库单已关联会计凭证或应付，请先核对财务冲销", status_code=409)
    # A return removes an erroneous posting from its original stock period.
    # Its audit entry retains the actual time of the operation.
    reverse_day = gr.receipt_date
    inventory._check_inventory_period(db, gr.entity_id, reverse_day)
    previous_reversal_id = db.scalar(select(func.max(InventoryMovement.id)).where(
        InventoryMovement.entity_id == gr.entity_id,
        InventoryMovement.source_type == "goods_receipt_reversal",
        InventoryMovement.source_id == str(gr.id),
        InventoryMovement.movement_type == "reversal",
        InventoryMovement.qty_delta < 0,
    )) or 0
    used = db.scalars(select(InventoryMovement).where(
        InventoryMovement.entity_id == gr.entity_id, InventoryMovement.source_type == "goods_receipt",
        InventoryMovement.source_id == str(gr.id), InventoryMovement.movement_type == "packaging_use",
        InventoryMovement.id > previous_reversal_id)).all()
    for wid in sorted({gr.warehouse_id, *(mv.warehouse_id for mv in used)}):
        inventory.lock_stock(db, gr.entity_id, wid)
    parts_by_movement = {}
    packaging_lots = {}
    if used:
        parts = db.scalars(select(FifoConsumption).where(
            FifoConsumption.movement_id.in_([mv.id for mv in used]))).all()
        for part in parts:
            parts_by_movement.setdefault(part.movement_id, []).append(part)
        packaging_lots = {lot.id: lot for lot in db.scalars(
            select(InventoryLot).where(InventoryLot.id.in_({part.lot_id for part in parts}))).all()}
    for mv in used:
        parts = parts_by_movement.get(mv.id, [])
        if sum((part.qty_consumed for part in parts), Decimal("0")) != -mv.qty_delta:
            raise AppError("PACKAGING_LOT_MISMATCH", "耗材扣减记录不完整，无法冲销", status_code=409)
        for part in parts:
            lot = packaging_lots.get(part.lot_id)
            if (not lot or lot.item_id != mv.item_id or lot.warehouse_id != mv.warehouse_id
                    or lot.entity_id != gr.entity_id or lot.remaining_qty + part.qty_consumed > lot.original_qty):
                raise AppError("PACKAGING_LOT_MISMATCH", "耗材批次不一致，无法冲销", status_code=409)
            lot.remaining_qty += part.qty_consumed
        db.add(InventoryMovement(
            movement_no=inventory._gen_no("MV", reverse_day), movement_date=reverse_day,
            entity_id=gr.entity_id, warehouse_id=mv.warehouse_id, item_id=mv.item_id,
            inventory_type="consumable", movement_type="reversal", qty_delta=-mv.qty_delta,
            unit_cost=mv.unit_cost, total_cost=-mv.total_cost, source_type="goods_receipt_reversal",
            source_id=str(gr.id), source_line_id=mv.source_line_id, idempotency_key=f"pkg_rev:{mv.id}",
            note=f"恢复原入库单耗材 {gr.receipt_no}", created_by=actor.id))
    reversed_issue_nos: list[str] = []
    if used:
        linked_issues = db.scalars(
            select(InventoryIssue).where(InventoryIssue.movement_id.in_([mv.id for mv in used]))
        ).all()
        for iss in linked_issues:
            reversed_issue_nos.append(iss.issue_no)
            # Keep the original issue for receipt history. The reversal movement marks it reversed.
    db.flush()
    lots = db.scalars(select(InventoryLot).where(
        InventoryLot.entity_id == gr.entity_id, InventoryLot.warehouse_id == gr.warehouse_id,
        InventoryLot.source_type == "goods_receipt", InventoryLot.source_id == str(gr.id)
    ).order_by(InventoryLot.id.desc()).limit(len(lines)).with_for_update()).all()
    if not lines or sorted((x.item_id, x.qty_received, x.unit_cost) for x in lines) != sorted(
            (x.item_id, x.original_qty, x.unit_cost) for x in lots):
        raise AppError("RECEIPT_LOT_MISMATCH", "原入库批次与明细不一致，请核对", status_code=409)
    if any(lot.remaining_qty != lot.original_qty for lot in lots):
        raise AppError("RECEIPT_LOT_USED", "原批次已有出库，不能用其他批次库存冲销", status_code=409)
    for lot in lots:
        lot.remaining_qty = Decimal("0")
    in_movements = db.scalars(select(InventoryMovement).where(
        InventoryMovement.entity_id == gr.entity_id,
        InventoryMovement.source_type == "goods_receipt",
        InventoryMovement.source_id == str(gr.id),
        InventoryMovement.movement_type == "purchase_in",
        InventoryMovement.id > previous_reversal_id,
    ).with_for_update()).all()
    current_by_line = {mv.source_line_id: mv for mv in in_movements}
    if len(current_by_line) != len(lines) or len(in_movements) != len(lines):
        raise AppError("RECEIPT_MOVEMENT_MISMATCH", "原入库流水与明细不一致，请核对", status_code=409)
    # Read stock balances and reversal keys once for the whole receipt.
    balances = {(item_id, inventory_type): Decimal(qty) for item_id, inventory_type, qty in db.execute(
        select(InventoryMovement.item_id, InventoryMovement.inventory_type,
               func.coalesce(func.sum(InventoryMovement.qty_delta), 0))
        .where(InventoryMovement.entity_id == gr.entity_id,
               InventoryMovement.warehouse_id == gr.warehouse_id,
               InventoryMovement.item_id.in_({ln.item_id for ln in lines}))
        .group_by(InventoryMovement.item_id, InventoryMovement.inventory_type)).all()}
    reverse_keys = {f"gr_rev:{gr.id}:{ln.id}:m{current_by_line[ln.id].id}"
                    for ln in lines if ln.id in current_by_line}
    existing_keys = set(db.scalars(select(InventoryMovement.idempotency_key).where(
        InventoryMovement.idempotency_key.in_(reverse_keys))).all()) if reverse_keys else set()
    next_number = None
    for ln in lines:
        original = current_by_line.get(ln.id)
        if (not original or original.item_id != ln.item_id or original.warehouse_id != gr.warehouse_id
                or original.qty_delta != ln.qty_received or original.unit_cost != ln.unit_cost
                or original.total_cost != ln.line_cost_total):
            raise AppError("RECEIPT_MOVEMENT_MISMATCH", "原入库流水与明细不一致，请核对", status_code=409)
        balance_key = (ln.item_id, ln.inventory_type_snapshot)
        on_hand = balances.get(balance_key, Decimal("0"))
        if on_hand < Decimal(ln.qty_received):
            raise AppError(
                "INSUFFICIENT_STOCK_FOR_REVERSE",
                f"无法冲销：SKU {ln.sku_snapshot} 当前可用库存 {on_hand} 小于入库数量 {ln.qty_received}",
                status_code=409,
            )

        idem_key = f"gr_rev:{gr.id}:{ln.id}:m{original.id}"
        if idem_key in existing_keys:
            continue
        if next_number is None:
            first_number = _next_doc_no(db, "MOV", reverse_day, InventoryMovement, "movement_no")
            number_head, number_tail = first_number.rsplit("-", 1)
            next_number = int(number_tail)
        mv_no = f"{number_head}-{next_number:04d}"
        next_number += 1
        balances[balance_key] = on_hand - Decimal(ln.qty_received)
        db.add(
            InventoryMovement(
                movement_no=mv_no,
                entity_id=gr.entity_id,
                warehouse_id=gr.warehouse_id,
                item_id=ln.item_id,
                inventory_type=ln.inventory_type_snapshot,
                movement_date=reverse_day,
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
        after_snapshot={"receipt_no": gr.receipt_no, "reason": gr.reverse_reason, "reversed_issue_nos": reversed_issue_nos},
        ip_address=actor.ip_address,
    )
    # The caller must move this intermediate state to draft before committing.
    db.flush()
    return gr


def return_direct_goods_receipt_to_draft(
    db: Session, receipt_id: int, reason: str, actor: CurrentUser, *, commit: bool = True,
) -> DirectGoodsReceiptOut | GoodsReceipt:
    """Reverse the active stock cycle and retain the original receipt and finance links."""
    if not reason.strip():
        raise AppError("REASON_REQUIRED", "请填写退回原因", status_code=400)
    gr = db.get(GoodsReceipt, receipt_id, with_for_update=True, populate_existing=True)
    if gr and gr.status == "reversed":
        require_direct_receipt(gr)
        inventory._check_inventory_period(db, gr.entity_id, gr.receipt_date)
        if gr.journal_entry_id or gr.subledger_item_id or gr.packaging_journal_entry_id:
            raise AppError("RECEIPT_POSTED_TO_LEDGER", "请先核对关联凭证及应付", status_code=409)
    else:
        gr = _reverse_direct_goods_receipt_stock(db, receipt_id, reason, actor)
    if not isinstance(gr, GoodsReceipt) or gr.status != "reversed":
        raise AppError("RECEIPT_NOT_POSTED", "仅已入库单据可退回草稿", status_code=409)
    prior = {"status": gr.status, "reason": gr.reverse_reason, "reversed_by": gr.reversed_by, "reversed_at": str(gr.reversed_at)}
    gr.status = "draft"
    gr.confirmed_by = None
    gr.confirmed_at = None
    gr.reversed_by = None
    gr.reversed_at = None
    gr.reverse_reason = ""
    write_audit_log(
        db, actor_user_id=actor.id, actor_username=actor.username,
        action="coffee.goods_receipt.return_to_draft", resource_type="goods_receipt", before_snapshot=prior,
        resource_id=gr.id,
        after_snapshot={"receipt_no": gr.receipt_no, "reason": reason.strip()},
        ip_address=actor.ip_address,
    )
    db.flush()
    if not commit:
        return gr
    db.commit()
    return serialize_direct_goods_receipts(db, [gr], actor=actor)[0]


def correct_posted_consumable_receipt(db: Session, receipt_id: int, payload: DirectGoodsReceiptUpdateRequest, actor: CurrentUser) -> DirectGoodsReceiptOut:
    """Replace an unused consumable receipt stock cycle in one transaction."""
    gr = db.execute(select(GoodsReceipt).where(GoodsReceipt.id == receipt_id).with_for_update()).scalar_one_or_none()
    if not gr or gr.status != "posted":
        raise AppError("RECEIPT_NOT_POSTED", "仅已入库耗材单可使用此更正", status_code=409)
    lines = db.scalars(select(GoodsReceiptLine).where(GoodsReceiptLine.receipt_id == gr.id)).all()
    if not lines or any(line.inventory_type_snapshot != "consumable" for line in lines):
        raise AppError("NOT_CONSUMABLE_RECEIPT", "仅纯耗材入库单可使用此更正", status_code=409)
    if payload.lines is None or any(line.inventory_type != "consumable" for line in payload.lines):
        raise AppError("NOT_CONSUMABLE_RECEIPT", "更正明细必须全部为耗材", status_code=409)
    src = db.get(PurchaseSource, gr.purchase_source_id) if gr.purchase_source_id else None
    if not src or not payload.source or payload.source.platform_code.strip().lower() != src.platform_code or payload.source.platform_order_no.strip() != src.platform_order_no:
        raise AppError("SOURCE_CHANGE_UNSUPPORTED", "已入库单不能更换采购平台或订单号", status_code=409)
    if payload.receipt_date is None or payload.warehouse_id is None:
        raise AppError("MISSING_RECEIPT_FIELDS", "请填写到货日期和收货仓库", status_code=400)
    # Inventory dates are independent of GL periods. Keep the existing period
    # guard for changes to warehouse, quantities, items or costs.
    date_only = (
        payload.receipt_date != gr.receipt_date
        and payload.warehouse_id == gr.warehouse_id
        and sorted((line.item_id, Decimal(str(line.qty_received)), Decimal(str(line.unit_cost or 0))) for line in payload.lines)
        == sorted((line.item_id, line.qty_received, line.unit_cost) for line in lines)
    )
    if date_only:
        if gr.journal_entry_id or gr.subledger_item_id or gr.packaging_journal_entry_id or db.scalar(
            select(InventoryMovement.id).where(
                InventoryMovement.source_type == "goods_receipt",
                InventoryMovement.source_id == str(gr.id),
                InventoryMovement.journal_entry_id.is_not(None),
            ).limit(1)
        ):
            raise AppError("RECEIPT_POSTED_TO_LEDGER", "入库单或流水已关联凭证或应付，不能直接修改到货日期", status_code=409)
    else:
        from app.modules.ledger.models import AccountingPeriod
        affected_periods = {gr.receipt_date.strftime("%Y-%m"), payload.receipt_date.strftime("%Y-%m")}
        closed = db.scalar(select(AccountingPeriod.id).where(
            AccountingPeriod.entity_id == gr.entity_id, AccountingPeriod.period_ym.in_(affected_periods),
            AccountingPeriod.status != "open"))
        if closed:
            raise AppError("PERIOD_LOCKED", "原日期或更正日期所属会计期间已关闭或正在结账，不能直接更正", status_code=409)
    item_ids = {line.item_id for line in lines} | {line.item_id for line in payload.lines}
    later_outbound_ids = list(db.scalars(select(InventoryMovement.id).where(
        InventoryMovement.entity_id == gr.entity_id,
        InventoryMovement.warehouse_id.in_({gr.warehouse_id, payload.warehouse_id}),
        InventoryMovement.item_id.in_(item_ids), InventoryMovement.inventory_type == "consumable",
        InventoryMovement.movement_date >= min(gr.receipt_date, payload.receipt_date),
        InventoryMovement.qty_delta < 0,
        or_(InventoryMovement.source_type.is_(None), InventoryMovement.source_type != "goods_receipt_reversal",
            InventoryMovement.source_id.is_(None), InventoryMovement.source_id != str(gr.id)),
    )).all())
    if later_outbound_ids:
        rev_keys = [f"pkg_rev:{mid}" for mid in later_outbound_ids] + [f"sd_rev:{mid}" for mid in later_outbound_ids]
        reversed_ids = {
            int(k.split(":", 1)[1])
            for k in db.scalars(
                select(InventoryMovement.idempotency_key).where(
                    InventoryMovement.idempotency_key.in_(rev_keys)
                )
            ).all()
            if k
        }
        later_outbound_ids = [mid for mid in later_outbound_ids if mid not in reversed_ids]
    if later_outbound_ids:
        raise AppError("LATER_CONSUMPTION_EXISTS", "相关耗材在影响期间已有出库，请先核对历史批次和成本后再更正", status_code=409)
    try:
        return_direct_goods_receipt_to_draft(db, receipt_id, "更正已入库耗材采购单", actor, commit=False)
        update_direct_goods_receipt(db, receipt_id, payload, actor, commit=False)
        result = confirm_direct_goods_receipt(db, receipt_id, actor, commit=False)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def return_finished_receipts_to_draft_batch(
    db: Session, receipt_ids: list[int], reason: str, actor: CurrentUser,
) -> list[DirectGoodsReceiptOut]:
    """Return the complete selected set atomically, retaining finance associations."""
    ids = sorted(set(receipt_ids))
    if len(ids) != len(receipt_ids) or not ids:
        raise AppError("INVALID_RECEIPT_SELECTION", "入库单列表无效或包含重复项", status_code=400)
    try:
        receipts = db.scalars(select(GoodsReceipt).where(GoodsReceipt.id.in_(ids))
            .order_by(GoodsReceipt.id).with_for_update().execution_options(populate_existing=True)).all()
        if len(receipts) != len(ids) or len({r.entity_id for r in receipts}) != 1:
            raise AppError("INVALID_RECEIPT_SELECTION", "入库单不存在或不属于同一经营主体", status_code=409)
        kinds = db.execute(select(GoodsReceiptLine.receipt_id, GoodsReceiptLine.inventory_type_snapshot)
            .where(GoodsReceiptLine.receipt_id.in_(ids))).all()
        if set(rid for rid, _ in kinds) != set(ids) or any(kind != "finished" for _, kind in kinds):
            raise AppError("INVALID_RECEIPT_SELECTION", "仅支持仅含正品明细的入库单", status_code=409)
        if any(r.status != "posted" or r.po_id is not None or not r.purchase_source_id for r in receipts):
            raise AppError("INVALID_RECEIPT_SELECTION", "单据状态已变化，请刷新后重试", status_code=409)
        # Acquire receipt and packaging warehouse locks in one order.
        packaging_warehouses = db.scalars(select(InventoryMovement.warehouse_id).where(
            InventoryMovement.entity_id == receipts[0].entity_id,
            InventoryMovement.source_type == "goods_receipt",
            InventoryMovement.source_id.in_([str(rid) for rid in ids]),
            InventoryMovement.movement_type == "packaging_use",
        ).distinct()).all()
        for warehouse_id in sorted({*(r.warehouse_id for r in receipts), *packaging_warehouses}):
            inventory.lock_stock(db, receipts[0].entity_id, warehouse_id)
        for rid in ids:
            return_direct_goods_receipt_to_draft(db, rid, reason, actor, commit=False)
        db.flush()
        result = serialize_direct_goods_receipts(db, list(receipts), actor=actor)
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def serialize_direct_goods_receipts(
    db: Session,
    rows: list[GoodsReceipt],
    *,
    actor: CurrentUser | None = None,
    finance_summaries: dict | None = None,
    sources: dict[int, PurchaseSource] | None = None,
    purchase_costs: dict[int, Decimal] | None = None,
    warehouse_names: dict[int, str] | None = None,
    uom_map: dict[str, int] | None = None,
) -> list[DirectGoodsReceiptOut]:
    if not rows:
        return []
    r_ids = [r.id for r in rows]
    wh_map = warehouse_names if warehouse_names is not None else _warehouse_names(db)
    src_ids = {r.purchase_source_id for r in rows if r.purchase_source_id is not None}

    if sources is not None:
        src_map = sources
    else:
        src_map = (
            {s.id: s for s in db.execute(select(PurchaseSource).where(PurchaseSource.id.in_(src_ids))).scalars().all()}
            if src_ids
            else {}
        )
    # 行项目与货品档案一次联表取回，避免快照缺失时再单独查询一次货品表
    line_rows = db.execute(
        select(GoodsReceiptLine, Item)
        .outerjoin(Item, Item.id == GoodsReceiptLine.item_id)
        .where(GoodsReceiptLine.receipt_id.in_(r_ids))
        .order_by(GoodsReceiptLine.receipt_id, GoodsReceiptLine.line_no)
    ).all()
    uom_map = uom_map if uom_map is not None else _uom_map(db)

    lines_by_r: dict[int, list[DirectGoodsReceiptLineOut]] = {}
    qty_sum_by_r: dict[int, Decimal] = {}
    types_by_r: dict[int, list[str]] = {}
    for ln, it in line_rows:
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

    fin_by_src = finance_summaries
    if fin_by_src is None:
        if len(src_map) > 1:
            src_ids_list = list(src_map.keys())
            links_by_src: dict[int, list[CoffeePurchaseFinanceLink]] = {}
            for link in db.scalars(
                select(CoffeePurchaseFinanceLink)
                .where(
                    CoffeePurchaseFinanceLink.purchase_source_id.in_(src_ids_list),
                    CoffeePurchaseFinanceLink.status != "released",
                )
                .order_by(CoffeePurchaseFinanceLink.id)
            ).all():
                links_by_src.setdefault(link.purchase_source_id, []).append(link)
            costs_by_src = dict(
                db.execute(
                    select(GoodsReceipt.purchase_source_id, func.sum(GoodsReceiptLine.line_cost_total))
                    .join(GoodsReceiptLine, GoodsReceiptLine.receipt_id == GoodsReceipt.id)
                    .where(
                        GoodsReceipt.purchase_source_id.in_(src_ids_list),
                        GoodsReceipt.status != "reversed",
                        GoodsReceipt.po_id.is_(None),
                    )
                    .group_by(GoodsReceipt.purchase_source_id)
                ).all()
            )
            fin_by_src = build_reconciliation_summaries_batch(
                db, list(src_map.values()), links_by_src, costs_by_src
            )
        else:
            fin_by_src = {
                sid: build_reconciliation_detail(
                    db, src, actor=actor, auto_refresh=False, include_links=False,
                    preloaded_purchase_cost=(
                        purchase_costs.get(sid)
                        if purchase_costs is not None else None
                    ),
                ).summary
                for sid, src in src_map.items()
            }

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
                supplier_name=src.supplier_name if src else "",
                order_date=src.order_date if src else None,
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
    filters = [GoodsReceipt.po_id.is_(None), GoodsReceipt.purchase_source_id.is_not(None)]
    if entity_id is not None:
        filters.append(GoodsReceipt.entity_id == entity_id)
    if warehouse_id is not None:
        filters.append(GoodsReceipt.warehouse_id == warehouse_id)
    if status:
        filters.append(GoodsReceipt.status == status)
    else:
        filters.append(GoodsReceipt.status != "reversed")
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
        src_sub = select(PurchaseSource.id).where(or_(
            PurchaseSource.platform_order_no.icontains(kw, autoescape=True),
            PurchaseSource.supplier_name.icontains(kw, autoescape=True),
        ))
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

    # Summaries cover the full filtered result, but only load item lines and
    # other receipt details for the visible page. Finance state is derived, so
    # evaluate it once per matching purchase source before applying that filter.
    groups = db.execute(
        select(GoodsReceipt.purchase_source_id, GoodsReceipt.status, func.count())
        .where(*filters)
        .group_by(GoodsReceipt.purchase_source_id, GoodsReceipt.status)
    ).all()
    source_ids = {source_id for source_id, _, _ in groups}
    if source_ids:
        cost_sq = (
            select(func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0))
            .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
            .where(
                GoodsReceipt.purchase_source_id == PurchaseSource.id,
                GoodsReceipt.status != "reversed",
                GoodsReceipt.po_id.is_(None),
            )
            .correlate(PurchaseSource)
            .scalar_subquery()
        )
        source_rows = db.execute(
            select(PurchaseSource, Party, cost_sq)
            .outerjoin(Party, Party.id == PurchaseSource.payer_party_id)
            .where(PurchaseSource.id.in_(source_ids))
        ).all()
        sources = [src for src, _, _ in source_rows]
        payers_map = {p.id: p for _, p, _ in source_rows if p is not None}
        purchase_costs = {src.id: Decimal(cost or 0) for src, _, cost in source_rows}
    else:
        sources, payers_map, purchase_costs = [], {}, {}
    links_by_source: dict[int, list[CoffeePurchaseFinanceLink]] = {}
    if source_ids:
        links = db.scalars(
            select(CoffeePurchaseFinanceLink)
            .where(
                CoffeePurchaseFinanceLink.purchase_source_id.in_(source_ids),
                CoffeePurchaseFinanceLink.status != "released",
            )
            .order_by(CoffeePurchaseFinanceLink.id)
        ).all()
        for link in links:
            links_by_source.setdefault(link.purchase_source_id, []).append(link)
    finance_summaries = build_reconciliation_summaries_batch(
        db, list(sources), links_by_source, purchase_costs, preloaded_payers=payers_map
    )
    if finance_status:
        matching_source_ids = {
            sid for sid, summary in finance_summaries.items() if summary.overall_status == finance_status
        }
        filters.append(GoodsReceipt.purchase_source_id.in_(matching_source_ids))
        groups = [group for group in groups if group[0] in matching_source_ids]

    total = sum(count for _, _, count in groups)
    draft_count = sum(count for _, state, count in groups if state == "draft")
    posted_count = sum(count for _, state, count in groups if state == "posted")
    incomplete_finance_count = sum(
        count for sid, _, count in groups
        if sid not in finance_summaries or finance_summaries[sid].overall_status != "completed"
    )
    finance_sources = {
        sid: finance_summaries.get(sid) for sid, state, _ in groups if state == "posted"
    }
    missing_invoice_count = sum(
        1 for summary in finance_sources.values() if summary is not None and summary.invoice_status != "linked"
    )
    missing_personal_payment_count = sum(
        1 for summary in finance_sources.values()
        if summary is not None and summary.personal_payment_status in {"unpaid", "partial"}
    )
    unknown_personal_payment_count = sum(
        1 for summary in finance_sources.values() if summary is None or summary.personal_payment_status == "unknown"
    )
    start = (page - 1) * page_size
    rows = db.scalars(
        select(GoodsReceipt).where(*filters)
        .order_by(GoodsReceipt.receipt_date.desc(), GoodsReceipt.id.desc())
        .offset(start).limit(page_size)
    ).all()
    serialized = serialize_direct_goods_receipts(
        db, list(rows), actor=actor, finance_summaries=finance_summaries,
        sources={src.id: src for src in sources},
    )
    return DirectGoodsReceiptListOut(
        items=serialized,
        total=total,
        draft_count=draft_count,
        posted_count=posted_count,
        incomplete_finance_count=incomplete_finance_count,
        missing_invoice_count=missing_invoice_count,
        missing_personal_payment_count=missing_personal_payment_count,
        unknown_personal_payment_count=unknown_personal_payment_count,
        page=page,
        page_size=page_size,
    )


def purchase_source_stats_columns():
    payer_name_sq = (
        select(Party.name)
        .where(Party.id == PurchaseSource.payer_party_id)
        .correlate(PurchaseSource)
        .scalar_subquery()
    )
    receipt_count_sq = (
        select(func.count(GoodsReceipt.id))
        .where(GoodsReceipt.purchase_source_id == PurchaseSource.id)
        .correlate(PurchaseSource)
        .scalar_subquery()
    )
    return payer_name_sq, receipt_count_sq


def purchase_source_out_from_stats(src: PurchaseSource, payer_name, receipt_count) -> PurchaseSourceOut:
    return PurchaseSourceOut(
        id=src.id,
        entity_id=src.entity_id,
        platform_code=src.platform_code,
        platform_label=platform_label(src.platform_code),
        platform_order_no=src.platform_order_no,
        order_date=src.order_date,
        paid_at=src.paid_at,
        payer_party_id=src.payer_party_id,
        payer_name=payer_name,
        supplier_name=src.supplier_name,
        paid_amount=str(quantize_money(src.paid_amount)) if src.paid_amount is not None else None,
        currency_code=src.currency_code,
        evidence_file_ids=list(src.evidence_file_ids or []),
        note=src.note,
        receipt_count=int(receipt_count or 0),
        created_at=src.created_at,
    )


def serialize_purchase_source(db: Session, src: PurchaseSource) -> PurchaseSourceOut:
    pname = None
    if src.payer_party_id:
        p = db.get(Party, src.payer_party_id)
        pname = p.name if p else None
    rcnt = db.execute(
        select(func.count(GoodsReceipt.id)).where(GoodsReceipt.purchase_source_id == src.id)
    ).scalar_one()
    return purchase_source_out_from_stats(src, pname, rcnt)


def get_purchase_source_out(db: Session, source_id: int) -> PurchaseSourceOut | None:
    payer_name_sq, receipt_count_sq = purchase_source_stats_columns()
    row = db.execute(
        select(PurchaseSource, payer_name_sq, receipt_count_sq).where(PurchaseSource.id == source_id)
    ).first()
    if row is None:
        return None
    src, payer_name, receipt_count = row
    return purchase_source_out_from_stats(src, payer_name, receipt_count)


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
                func.sum(case((inbound_activity(), InventoryMovement.qty_delta), else_=0)), 0
            ).label("in_qty"),
            func.coalesce(
                func.sum(case((inbound_activity(), 0), else_=-InventoryMovement.qty_delta)), 0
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
    if qty <= Decimal("0") or qty != payload.qty:
        raise AppError("INVALID_QTY", "出库数量必须大于 0 且符合计量精度", status_code=400)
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

    inventory._check_inventory_period(db, issue.entity_id, issue.issue_date)
    inventory.lock_stock(db, issue.entity_id, issue.warehouse_id)
    item = db.get(Item, issue.item_id)
    if not item or item.item_type != issue.inventory_type:
        raise AppError("INVENTORY_TYPE_MISMATCH", "出库货品类型已变化", status_code=409)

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
        mv, _ = inventory._execute_outbound_fifo(
            db, entity_id=issue.entity_id, warehouse_id=issue.warehouse_id, item=item,
            movement_date=issue.issue_date, qty=issue.qty, movement_type="outbound",
            allow_negative=False, source_type="inventory_issue", source_id=str(issue.id),
            idempotency_key=idem_key, actor=actor, base_minor=2,
            note=f"出库单 {issue.issue_no} ({issue.reason_type}) {issue.note}",
        )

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
    mv_ids = {r.movement_id for r in rows if r.movement_id is not None}
    mv_cost_map = (
        {
            mv.id: str(quantize_money(abs(Decimal(mv.total_cost))))
            for mv in db.execute(select(InventoryMovement).where(InventoryMovement.id.in_(mv_ids))).scalars().all()
        }
        if mv_ids
        else {}
    )
    reversed_keys = set(db.scalars(select(InventoryMovement.idempotency_key).where(
        InventoryMovement.idempotency_key.in_([f"pkg_rev:{mid}" for mid in mv_ids])
    )).all()) if mv_ids else set()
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
                status="reversed" if f"pkg_rev:{r.movement_id}" in reversed_keys else r.status,
                evidence_file_ids=list(r.evidence_file_ids or []),
                note=r.note,
                movement_id=r.movement_id,
                total_cost=mv_cost_map.get(r.movement_id) if r.movement_id else None,
                confirmed_at=r.confirmed_at,
                created_at=r.created_at,
            )
        )
    return out


def _detect_platform(party_name: str, order_no: str) -> str:
    p = (party_name or "").upper()
    if "PDD" in p or "拼多多" in p:
        return "pdd"
    if "淘宝" in p or "天猫" in p:
        return "taobao"
    if "京东" in p or "JD" in p:
        return "jd"
    if order_no:
        return "1688"
    return "other"


def _parse_erp_rows(raw_bytes: bytes, filename: str) -> list[dict[str, str]]:
    import csv
    import io

    lower = (filename or "").lower()
    if lower.endswith(".xlsx"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True)
        ws = wb.active
        all_rows = list(ws.iter_rows(values_only=True))
        if not all_rows:
            return []
        headers = [str(c or "").strip() for c in all_rows[0]]
        out: list[dict[str, str]] = []
        for row in all_rows[1:]:
            if not any(c is not None and str(c).strip() != "" for c in row):
                continue
            d: dict[str, str] = {}
            for idx, h in enumerate(headers):
                if h and idx < len(row):
                    v = row[idx]
                    d[h] = "" if v is None else str(v).strip()
            out.append(d)
        return out

    text = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise AppError("INVALID_ENCODING", "无法识别文件编码，请使用 UTF-8 或 GBK CSV / Excel", status_code=400)
    reader = csv.DictReader(io.StringIO(text))
    return [{(k or "").strip(): (v or "").strip() for k, v in r.items()} for r in reader if any((v or "").strip() for v in r.values())]


def _receipt_order_numbers(erp_no, rows, *, existing=False):
    numbers = list(dict.fromkeys((row.get("1688采购订单") or "").strip() for row in rows))
    if len(numbers) > 1 and not existing:
        raise AppError("AMBIGUOUS_PURCHASE_SOURCE",
                       f"入库单 {erp_no} 含多个采购订单号或部分缺失，请按采购订单拆分入库单号后导入",
                       status_code=400)
    return [number for number in numbers if number]


def _import_line_cost(row, qty):
    """Only the received line amount determines inventory price."""
    raw = next((row[k] for k in ("采购总金额", "入库金额", "总金额", "订单金额")
                if str(row.get(k) or "").strip()), None)
    if raw is None:
        raise ValueError("缺少采购总金额")
    amount = parse_decimal(raw)
    if amount < 0 or qty <= 0:
        raise ValueError("数量或金额无效")
    total = quantize_money(amount)
    return total, quantize_price(total / qty)


def _normalize_procurement_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Accept the confirmed WORK-OS procurement detail workbook as well as ERP exports."""
    order_key = next((key for key in ("平台采购单号", "平台采购订单号", "采购订单号") if rows and key in rows[0]), None)
    if not order_key:
        return rows

    def pick(row: dict[str, str], *keys: str) -> str:
        for key in keys:
            value = (row.get(key) or "").strip()
            if value:
                return value
        return ""

    normalized: list[dict[str, str]] = []
    for row in rows:
        order_no = pick(row, order_key)
        sku = pick(row, "SKU", "货品编号", "耗材编码")
        # The confirmed workbook has no receipt number. Use a stable order-based key so
        # all SKU lines in one purchase order form one receipt and repeat imports dedupe.
        source_receipt_no = pick(row, "系统入库单号", "入库单号")
        receipt_no = source_receipt_no or (f"PUR-{order_no}" if order_no else "")
        normalized.append(
            {
                "申请单号": receipt_no,
                "_系统生成入库单号": "true" if not source_receipt_no else "false",
                "入库类型": "采购入库",
                "审核状态": "已收货",
                "往来单位": pick(row, "供应商／工厂", "供应商/工厂", "供应商", "工厂"),
                # 确认版采购明细可能只填下单时间（入库时间/入库单号留空），
                # 入库日期缺失时以下单时间兜底，避免整份文件因无法解析日期被拒。
                "创建时间": pick(row, "入库时间（北京时间）", "入库时间", "到货时间", "下单时间（北京时间）", "下单时间"),
                "入库日期": pick(row, "入库时间（北京时间）", "入库时间", "到货时间", "下单时间（北京时间）", "下单时间"),
                "货品编号": sku,
                "货品名称": pick(row, "货品名称", "商品名称", "耗材名称"),
                "入库数量": pick(row, "到货数量", "入库数量", "实收数量"),
                "1688采购订单": order_no,
                "采购总金额": pick(row, "入库金额", "采购总金额", "总金额", "订单金额"),
                "采购渠道": pick(row, "采购渠道", "平台"),
                "下单时间": pick(row, "订单日期", "下单时间（北京时间）", "下单时间", "下单日期"),
                "入库仓库": pick(row, "入库仓库", "收货仓库"),
                "币种": pick(row, "币种") or "CNY",
            }
        )
    return normalized


def import_erp_goods_receipts(
    db: Session,
    *,
    entity_id: int,
    warehouse_id: int,
    raw_bytes: bytes,
    filename: str,
    dry_run: bool,
    auto_confirm: bool,
    actor: CurrentUser,
    packaging_warehouse_id: int | None = None,
    item_type: str = "finished",
    storage=None,
) -> dict[str, object]:
    if item_type not in ("finished", "consumable"):
        raise AppError("ITEM_TYPE_INVALID", "商品类型无效", status_code=400)
    wh = db.get(Warehouse, warehouse_id)
    if not wh or wh.entity_id != entity_id or not wh.is_active:
        raise AppError("WAREHOUSE_INVALID", "请选择有效的收货仓库", status_code=400)

    source_rows = _parse_erp_rows(raw_bytes, filename)
    raw_rows = _normalize_procurement_rows(source_rows)
    if not raw_rows:
        raise AppError("EMPTY_FILE", "导入文件中没有数据行", status_code=400)

    # Group by 申请单号 (ERP receipt no)
    grouped: dict[str, list[dict[str, str]]] = {}
    dates = {}
    order_dates = {}
    uoms = _uom_map(db)
    item_uoms = dict(db.execute(select(Item.sku_code, Item.uom_code).where(Item.entity_id == entity_id)).all())
    # Load existing items once per import to avoid a cloud round trip per row.
    import_skus = sorted({r.get("货品编号", "").strip() for r in raw_rows} - {""})
    items_by_sku = {}
    for start in range(0, len(import_skus), 1000):
        item_query = select(Item).where(
            Item.entity_id == entity_id, Item.sku_code.in_(import_skus[start:start + 1000])
        )
        if not dry_run:
            item_query = item_query.with_for_update()
        items_by_sku.update({item.sku_code: item for item in db.scalars(item_query)})
    for idx, r in enumerate(raw_rows, 2):
        if (r.get("币种") or r.get("currency") or "CNY").strip().upper() not in ("CNY", "人民币"):
            raise AppError("CNY_REQUIRED", f"第 {idx} 行非人民币", status_code=400)
        erp_no = r.get("申请单号", "").strip()
        sku = r.get("货品编号", "").strip()
        qty_str = r.get("入库数量", "").strip()
        if not erp_no or not sku or not qty_str:
            raise AppError("INVALID_ROW", f"第 {idx} 行缺少 申请单号 / 货品编号 / 入库数量", status_code=400)
        if len(erp_no) > 64 or len(sku) > 64:
            raise AppError("INVALID_ROW", f"第 {idx} 行单号或货品编号超过 64 位", status_code=400)
        try:
            qty = parse_decimal(qty_str)
            cost, _ = _import_line_cost(r, qty)
            r = {**r, "采购总金额": str(cost)}
            dp = uoms.get(item_uoms.get(sku, "pcs"), 0)
            if qty <= 0 or qty != quantize_qty(qty, decimal_places=dp) or cost < 0:
                raise ValueError
        except (ValueError, ArithmeticError):
            raise AppError("INVALID_ROW", f"第 {idx} 行数量或总金额缺失或无效，请填写每行总金额，单价由系统反算", status_code=400)
        day = inventory._parse_iso_date(r.get("入库日期") or r.get("入库时间") or r.get("创建时间"))
        if not day or dates.setdefault(erp_no, day) != day:
            raise AppError("INVALID_RECEIPT_DATE", f"第 {idx} 行入库日期缺失、无效或同单冲突", status_code=400)
        order_day_text = next(((r.get(k) or "").strip() for k in ("订单日期", "下单时间（北京时间）", "下单时间", "下单日期") if (r.get(k) or "").strip()), "")
        if order_day_text:
            order_day = inventory._parse_iso_date(order_day_text)
            if not order_day or order_dates.setdefault(erp_no, order_day) != order_day:
                raise AppError("INVALID_ORDER_DATE", f"第 {idx} 行下单日期无效或同单冲突", status_code=400)
        input_warehouse = r.get("入库仓库", "").strip()
        if input_warehouse and input_warehouse != wh.name:
            raise AppError("WAREHOUSE_MISMATCH", f"第 {idx} 行仓库为「{input_warehouse}」，请在导入窗口选择同名收货仓", status_code=400)
        grouped.setdefault(erp_no, []).append(r)

    if not dry_run:
        for number in sorted(grouped):
            _lock_erp_number(db, entity_id, number)

    existing_erp = set(
        db.execute(
            select(GoodsReceipt.erp_receipt_no).where(
                GoodsReceipt.entity_id == entity_id,
                GoodsReceipt.erp_receipt_no.in_(list(grouped.keys())),
                GoodsReceipt.status != "reversed",
            )
        ).scalars().all()
    )

    sku_codes = {r.get("货品编号", "").strip() for r in raw_rows if r.get("货品编号", "").strip()}
    for item in items_by_sku.values():
        # An unassigned item takes the warehouse selected for this import.
        # Existing assignments remain protected from silent reassignment.
        if item.logical_warehouse_id is not None:
            inventory.check_receiving_warehouse(item, wh.id)
    existing_item_types = dict(
        db.execute(
            select(Item.sku_code, Item.item_type).where(
                Item.entity_id == entity_id,
                Item.sku_code.in_(sku_codes),
            )
        ).all()
    )
    type_conflicts = [sku for sku, existing_type in existing_item_types.items() if existing_type != item_type]
    if type_conflicts:
        raise AppError(
            "ITEM_TYPE_MISMATCH",
            f"以下 SKU 已建档为其他商品类型，不能并入「{item_type}」采购：{', '.join(sorted(type_conflicts)[:8])}。请先核对货品档案。",
            status_code=409,
        )

    preview_items: list[dict[str, object]] = []
    new_count = 0
    dup_count = 0

    for erp_no, rows in grouped.items():
        first = rows[0]
        is_dup = erp_no in existing_erp
        if is_dup:
            dup_count += 1
        else:
            new_count += 1
        rec_date = dates[erp_no]
        order_nos = _receipt_order_numbers(erp_no, rows, existing=is_dup)
        primary_order = order_nos[0] if order_nos else f"ERP-{erp_no}"
        party_name = first.get("往来单位", "").strip()
        plat = _detect_platform(party_name, order_nos[0] if order_nos else "")
        source_channel = (first.get("采购渠道") or "").strip().lower()
        if source_channel in ("taobao", "淘宝", "天猫"):
            plat = "taobao"
        elif source_channel in ("1688", "alibaba"):
            plat = "1688"
        total_qty = sum((Decimal(r.get("入库数量", "0") or "0") for r in rows), Decimal("0"))
        total_amt = sum((Decimal(r.get("采购总金额", "0") or "0") for r in rows), Decimal("0"))
        source_no_taken = db.execute(select(GoodsReceipt.id).where(GoodsReceipt.receipt_no == erp_no)).first() is not None
        system_number_required = first.get("_系统生成入库单号") == "true" or source_no_taken
        preview_items.append(
            {
                "erp_receipt_no": erp_no if first.get("_系统生成入库单号") != "true" else "系统自动编号",
                "system_receipt_no": "提交后生成" if system_number_required else erp_no,
                "receipt_date": rec_date.isoformat(),
                "platform_code": plat,
                "platform_order_no": primary_order,
                "supplier_name": party_name,
                "line_count": len(rows),
                "total_qty": str(total_qty),
                "total_amount": str(quantize_money(total_amt)),
                "status": "duplicate" if is_dup else "new",
                "receipt_type": first.get("入库类型", ""),
            }
        )

    if dry_run:
        return {
            "dry_run": True,
            "total_rows": len(raw_rows),
            "receipt_count": len(grouped),
            "new_count": new_count,
            "duplicate_count": dup_count,
            "created": 0,
            "confirmed": 0,
            "items": preview_items,
        }

    # Persist the exact file and immutable parsed rows before creating derived receipts.
    # Keep DB01 writes in the same transaction as inventory; do not release ERP locks.
    from app.core.config import get_settings
    from app.core.storage import get_storage_backend
    from app.modules.evidence.service import archive_evidence_file
    from app.modules.evidence.models import EvidenceLink, ImportBatch, ImportRawRow
    from app.modules.evidence.raw_payloads import prepare_payloads
    from app.modules.evidence.original_view import summarize_raw
    import secrets

    storage = storage or get_storage_backend(get_settings())
    mime = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            if filename.lower().endswith(".xlsx") else "text/csv")
    from app.modules.evidence.periods import inferred_code
    receipt_dates = list(dates.values())
    period_meta = (
        {
            "period_start": min(receipt_dates),
            "period_end": max(receipt_dates),
            "period_rows": len(raw_rows),
            "period_code": inferred_code(min(receipt_dates), max(receipt_dates)),
            "period_source": "validated_upload",
        }
        if receipt_dates
        else None
    )
    ev_category = "purchase_inbound_consumable" if item_type == "consumable" else "purchase_inbound_finished"
    from hashlib import sha256
    from app.modules.evidence.models import EvidenceFile
    if storage.backend_name == "r2":
        ev = db.scalar(select(EvidenceFile).where(EvidenceFile.sha256 == sha256(raw_bytes).hexdigest()))
        if ev is None or ev.storage_backend != "r2" or ev.file_category != ev_category:
            raise AppError("ORIGINAL_REQUIRED", "请先将对应分类的采购原件上传至 R2", status_code=409)
    else:
        ev, _ = archive_evidence_file(db, storage, data=raw_bytes, filename=filename,
                                      content_type=mime, file_category=ev_category,
                                      entity_id=entity_id, period_metadata=period_meta, actor=actor, commit=False)
    if ev.entity_id not in (None, entity_id):
        raise AppError("EVIDENCE_INVALID", "原件已归属其他经营主体，禁止跨主体引用", status_code=409)
    ev_id = ev.id
    batch = db.scalar(select(ImportBatch).where(
        ImportBatch.entity_id == entity_id, ImportBatch.evidence_file_id == ev_id,
        ImportBatch.batch_type == "erp_goods_receipt", ImportBatch.status != "rejected"
    ).order_by(ImportBatch.id.desc()).limit(1))
    if batch is None:
        now = datetime.now(timezone.utc)
        batch = ImportBatch(batch_code=f"GRI-{secrets.token_hex(16)}", entity_id=entity_id,
                            batch_type="erp_goods_receipt", evidence_file_id=ev_id,
                            status="posted", total_rows=len(raw_rows), valid_rows=len(raw_rows), error_rows=0,
                            summary_json={"headers": list(source_rows[0]), "dedicated_workflow": True,
                                          "uploaded_filename": filename,
                                          "original_summary": summarize_raw(source_rows, "erp_goods_receipt")},
                            created_by=actor.id, confirmed_by=actor.id, confirmed_at=now,
                            posted_by=actor.id, posted_at=now)
        db.add(batch)
        db.flush()
        db.add(EvidenceLink(evidence_file_id=ev_id, target_type="import_batch",
                            target_id=str(batch.id), relation_role="source_file", created_by=actor.id))
        for idx, (inline, ref) in enumerate(prepare_payloads(batch.id, source_rows, storage,
                batch_code=batch.batch_code, file_sha256=ev.sha256), 1):
            db.add(ImportRawRow(batch_id=batch.id, row_number=idx, raw_data=inline, raw_archive_ref=ref))

    uom_map = _uom_map(db)
    created_cnt = 0
    confirmed_cnt = 0

    for erp_no, rows in grouped.items():
        if erp_no in existing_erp:
            continue
        first = rows[0]
        rec_date = dates[erp_no]
        order_nos = _receipt_order_numbers(erp_no, rows)
        primary_order = order_nos[0] if order_nos else f"ERP-{erp_no}"
        party_name = first.get("往来单位", "").strip()
        plat = _detect_platform(party_name, order_nos[0] if order_nos else "")
        source_channel = (first.get("采购渠道") or "").strip().lower()
        if source_channel in ("taobao", "淘宝", "天猫"):
            plat = "taobao"
        elif source_channel in ("1688", "alibaba"):
            plat = "1688"
        src, _ = get_or_create_purchase_source(
            db,
            entity_id=entity_id,
            src_in=PurchaseSourceIn(
                platform_code=plat,
                platform_order_no=primary_order,
                order_date=order_dates.get(erp_no),
                supplier_name=party_name,
                evidence_file_ids=[ev_id] if ev_id else [],
                note=f"ERP导入 {erp_no}; 订单号: {', '.join(order_nos)}" if len(order_nos) > 1 else f"ERP导入 {erp_no}",
            ),
            actor=actor,
        )

        needs_system_number = first.get("_系统生成入库单号") == "true"
        taken_no = db.execute(select(GoodsReceipt.id).where(GoodsReceipt.receipt_no == erp_no)).first()
        receipt_no = _next_doc_no(db, "GR", rec_date, GoodsReceipt, "receipt_no") if needs_system_number or taken_no else erp_no
        gr = GoodsReceipt(
            receipt_no=receipt_no,
            erp_receipt_no=erp_no,
            entity_id=entity_id,
            po_id=None,
            purchase_source_id=src.id,
            warehouse_id=wh.id,
            receipt_date=rec_date,
            period_ym=rec_date.strftime("%Y-%m"),
            status="draft",
            evidence_file_id=ev_id,
            evidence_file_ids=[ev_id] if ev_id else [],
            note=f"{first.get('入库类型', '采购入库')} | {party_name} | 订单 {', '.join(order_nos)}".strip(" |"),
            created_by=actor.id,
        )
        db.add(gr)
        db.flush()
        db.add(EvidenceLink(evidence_file_id=ev_id, target_type="goods_receipt",
                            target_id=str(gr.id), relation_role="source_file", created_by=actor.id))

        for idx, r in enumerate(rows, 1):
            sku = r.get("货品编号", "").strip()
            qty_raw = Decimal(r.get("入库数量", "0") or "0")
            line_total, unit_cost = _import_line_cost(r, qty_raw)

            it = items_by_sku.get(sku)
            if it and it.item_type != item_type:
                raise AppError(
                    "ITEM_TYPE_MISMATCH",
                    f"SKU {sku} 已建档为「{it.item_type}」，本次选择「{item_type}」。请先核对货品档案类型，系统不会跨类型合并。",
                    status_code=409,
                )
            if not it:
                # 导入文件里的品名仅作参考、不写入档案；品名一律以货品档案维护的为准。
                # 自动建档先用 SKU 占位，正式品名请在货品档案中维护。
                it = Item(
                    entity_id=entity_id,
                    sku_code=sku, logical_warehouse_id=wh.id,
                    name=sku,
                    item_type=item_type,
                    uom_code="pcs",
                    packaging_mode="none",
                    latest_purchase_unit_cost=unit_cost,
                    safety_stock_qty=Decimal("0"),
                    is_active=True,
                    note="ERP采购入库导入自动建档（品名待货品档案维护）",
                    created_by=actor.id,
                )
                db.add(it)
                db.flush()
                items_by_sku[sku] = it

            if it.logical_warehouse_id is None:
                it.logical_warehouse_id = wh.id
            inventory.check_receiving_warehouse(it, wh.id)
            dp = uom_map.get(it.uom_code, 0)
            qty = quantize_qty(qty_raw, decimal_places=dp)
            if qty <= Decimal("0"):
                raise AppError("INVALID_QTY", f"{erp_no} SKU {sku} 入库数量必须大于 0", status_code=400)

            db.add(
                GoodsReceiptLine(
                    receipt_id=gr.id,
                    line_no=idx,
                    po_line_id=None,
                    item_id=it.id,
                    sku_snapshot=it.sku_code,
                    product_name_snapshot=it.name,
                    inventory_type_snapshot=it.item_type,
                    uom_code=it.uom_code,
                    qty_received=qty,
                    unit_cost=unit_cost,
                    line_cost_total=line_total,
                    note=f"ERP订单:{r.get('1688采购订单', '').strip()}" if r.get("1688采购订单", "").strip() else "",
                )
            )

        db.flush()
        created_cnt += 1
        if auto_confirm:
            confirm_direct_goods_receipt(db, gr.id, actor, commit=False, packaging_warehouse_id=packaging_warehouse_id)
            confirmed_cnt += 1
        else:
            run_conservative_auto_match(db, src, actor.id)

    db.commit()
    return {
        "dry_run": False,
        "evidence_file_id": ev_id,
        "import_batch_id": batch.id,
        "total_rows": len(raw_rows),
        "receipt_count": len(grouped),
        "new_count": new_count,
        "duplicate_count": dup_count,
        "created": created_cnt,
        "confirmed": confirmed_cnt,
        "items": preview_items,
    }


