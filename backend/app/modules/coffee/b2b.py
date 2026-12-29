"""B2B quotation snapshots and conversion to the existing sales ledger."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4
from io import BytesIO

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.foundation.models import Entity, Party
from app.modules.coffee.models import B2BQuotation, GoodsReceipt, InventoryLot, Item, SalesDispatch, Warehouse
from app.modules.coffee.schemas import SalesOrderCreateRequest, SalesOrderLineIn, SalesDispatchBatchRequest
from app.modules.coffee import service

router = APIRouter(prefix="/b2b/quotations")
writer = require_roles("owner", "finance_approver", "finance_clerk", "ops_clerk")


class QuoteLine(BaseModel):
    item_id: int
    boxes: int = Field(gt=0, le=1000000)
    units_per_box: int = Field(gt=0, le=1000000)
    unit_price: Decimal = Field(ge=0, max_digits=16, decimal_places=4)
    remark: str = Field(default="", max_length=255)


class QuoteInput(BaseModel):
    entity_id: int
    customer_id: int
    quote_date: date
    valid_days: int = Field(default=5, ge=1, le=365)
    seller_contact: str = Field(default="", max_length=128)
    seller_phone: str = Field(default="", max_length=64)
    receiver: str = Field(default="", max_length=128)
    phone: str = Field(default="", max_length=64)
    address: str = Field(default="", max_length=500)
    notes: str = Field(default="", max_length=2000)
    lines: list[QuoteLine] = Field(min_length=1, max_length=100)


def serialize(q):
    return {"id": q.id, "quote_no": q.quote_no, "entity_id": q.entity_id,
            "customer_id": q.customer_id, "quote_date": q.quote_date.isoformat(),
            "valid_days": q.valid_days, "status": q.status,
            "sales_order_id": q.sales_order_id, **q.snapshot}


def snapshot(db, payload):
    entity = db.get(Entity, payload.entity_id)
    customer = db.get(Party, payload.customer_id)
    if not entity or not entity.is_active or entity.base_currency != "CNY":
        raise AppError("INVALID_ENTITY", "请选择有效的人民币销售主体", status_code=422)
    if not customer or not customer.is_active or "customer" not in customer.party_roles:
        raise AppError("INVALID_CUSTOMER", "请选择有效客户", status_code=422)
    ids = {line.item_id for line in payload.lines}
    items = {i.id: i for i in db.scalars(select(Item).where(
        Item.id.in_(ids), Item.entity_id == entity.id, Item.is_active.is_(True), Item.item_type == "finished"))}
    if len(items) != len(ids):
        raise AppError("INVALID_ITEM", "货品必须属于所选销售主体且为有效正品", status_code=422)
    if len(ids) != len(payload.lines):
        raise AppError("DUPLICATE_ITEM", "报价货品不能重复", status_code=422)
    lines = []
    total = Decimal(0)
    for line in payload.lines:
        item = items[line.item_id]
        amount = (line.unit_price * line.boxes * line.units_per_box).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
        total += amount
        lines.append({**line.model_dump(mode="json"), "sku_code": item.sku_code, "name": item.name,
                      "uom_code": item.uom_code, "amount": str(amount)})
    return {"seller_name": entity.name, "customer_name": customer.name,
            **payload.model_dump(exclude={"entity_id", "customer_id", "quote_date", "valid_days", "lines"}),
            "lines": lines, "total": str(total)}


def get_quote(db, quote_id, lock=False):
    stmt = select(B2BQuotation).where(B2BQuotation.id == quote_id)
    q = db.scalar(stmt.with_for_update() if lock else stmt)
    if not q:
        raise AppError("QUOTE_NOT_FOUND", "报价单不存在", status_code=404)
    return q


@router.get("")
def list_quotes(offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    total = db.scalar(select(func.count()).select_from(B2BQuotation))
    rows = db.scalars(select(B2BQuotation).order_by(B2BQuotation.id.desc()).offset(offset).limit(limit))
    return {"total": total, "items": [serialize(q) for q in rows]}


@router.get("/{quote_id}")
def read_quote(quote_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    return serialize(get_quote(db, quote_id))


@router.get("/{quote_id}/excel")
def export_quote(quote_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    q = get_quote(db, quote_id)
    data = q.snapshot
    book = Workbook()
    ws = book.active
    ws.title = "B2B报价单"
    for row in [
        ["B2B 报价单", q.quote_no], ["报价日期", q.quote_date.isoformat(), "有效天数", q.valid_days],
        ["销售方", data["seller_name"], "客户", data["customer_name"]],
        ["销售联系人", data["seller_contact"], "电话", data["seller_phone"]],
        ["收货人", data["receiver"], "电话", data["phone"]], ["地址", data["address"]],
        ["序号", "SKU", "品名", "箱数", "箱规", "单位数", "单价", "含税金额", "备注"],
    ]:
        ws.append(row)
    for i, line in enumerate(data["lines"], 1):
        ws.append([i, line["sku_code"], line["name"], line["boxes"], line["units_per_box"],
                   line["boxes"] * line["units_per_box"], float(line["unit_price"]),
                   float(line["amount"]), line["remark"]])
    ws.append(["合计", "", "", "", "", "", "", float(data["total"])])
    ws.append(["说明", data["notes"]])
    # Treat user-entered text as text in Excel.
    for row in ws:
        for cell in row:
            if cell.data_type == "f":
                cell.data_type = "s"
    for cell in ws[7]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="B4E8E4")
    for col, width in zip("ABCDEFGHI", [12, 28, 40, 12, 12, 12, 16, 18, 28]):
        ws.column_dimensions[col].width = width
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    buf = BytesIO()
    book.save(buf)
    buf.seek(0)
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{q.quote_no}.xlsx"'})


@router.post("", status_code=201)
def create_quote(payload: QuoteInput, db: Session = Depends(get_db), actor: CurrentUser = Depends(writer)):
    q = B2BQuotation(entity_id=payload.entity_id, customer_id=payload.customer_id,
                     quote_no="B2B-" + uuid4().hex, quote_date=payload.quote_date,
                     valid_days=payload.valid_days, snapshot=snapshot(db, payload),
                     status="draft", created_by=actor.id)
    db.add(q)
    db.commit()
    return serialize(q)


@router.put("/{quote_id}")
def update_quote(quote_id: int, payload: QuoteInput, db: Session = Depends(get_db),
                 _: CurrentUser = Depends(writer)):
    q = get_quote(db, quote_id, True)
    if q.status != "draft":
        raise AppError("QUOTE_LOCKED", "已转订单的报价不能修改", status_code=409)
    q.snapshot = snapshot(db, payload)
    q.entity_id, q.customer_id = payload.entity_id, payload.customer_id
    q.quote_date, q.valid_days = payload.quote_date, payload.valid_days
    db.commit()
    return serialize(q)


def _sellable_warehouse_stock_map(
    db: Session,
    entity_id: int,
    item_ids: set[int],
) -> tuple[list[Warehouse], dict[tuple[int, int], Decimal]]:
    """按单个已启用且可销售仓库统计未冲销批次剩余库存，确保转单后至少有一个可发货仓能整单出库。"""
    sellable_whs = list(
        db.scalars(
            select(Warehouse)
            .where(
                Warehouse.entity_id == entity_id,
                Warehouse.is_active.is_(True),
                Warehouse.is_sellable.is_(True),
            )
            .order_by(Warehouse.id.asc())
        )
    )
    if not sellable_whs or not item_ids:
        return sellable_whs, {}
    wh_ids = [w.id for w in sellable_whs]
    rows = db.execute(
        select(
            InventoryLot.warehouse_id,
            InventoryLot.item_id,
            func.coalesce(func.sum(InventoryLot.remaining_qty), 0),
        )
        .where(
            InventoryLot.entity_id == entity_id,
            InventoryLot.warehouse_id.in_(wh_ids),
            InventoryLot.item_id.in_(item_ids),
            InventoryLot.remaining_qty > 0,
            ~select(GoodsReceipt.id)
            .where(
                InventoryLot.source_type == "goods_receipt",
                GoodsReceipt.id.cast(InventoryLot.source_id.type) == InventoryLot.source_id,
                GoodsReceipt.entity_id == entity_id,
                GoodsReceipt.status == "reversed",
            )
            .exists(),
        )
        .group_by(InventoryLot.warehouse_id, InventoryLot.item_id)
    ).all()
    stock_map = {(int(wid), int(iid)): Decimal(str(qty)) for wid, iid, qty in rows}
    return sellable_whs, stock_map


@router.post("/{quote_id}/convert")
def convert_quote(quote_id: int, db: Session = Depends(get_db), actor: CurrentUser = Depends(writer)):
    q = get_quote(db, quote_id, True)
    if q.sales_order_id:
        return serialize(q)
    data = q.snapshot
    for line in data["lines"]:
        item = db.get(Item, line["item_id"])
        if not item or not item.is_active or item.entity_id != q.entity_id or item.sku_code != line["sku_code"]:
            raise AppError("QUOTE_ITEM_CHANGED", "货品档案已变更，请重新编辑报价后转单", status_code=409)
    needs = [
        (line, Decimal(str(line["boxes"])) * Decimal(str(line["units_per_box"])))
        for line in data["lines"]
    ]
    sellable_whs, stock_map = _sellable_warehouse_stock_map(
        db, q.entity_id, {int(line["item_id"]) for line, _ in needs}
    )
    if not sellable_whs:
        raise AppError("INSUFFICIENT_STOCK", "当前主体暂无已启用的可销售发货仓库，无法转销售订单", status_code=409)
    can_fulfill_in_one_wh = any(
        all(stock_map.get((wh.id, int(line["item_id"])), Decimal("0")) >= need for line, need in needs)
        for wh in sellable_whs
    )
    if not can_fulfill_in_one_wh:
        best_wh = min(
            sellable_whs,
            key=lambda wh: sum(
                (max(Decimal("0"), need - stock_map.get((wh.id, int(line["item_id"])), Decimal("0"))) for line, need in needs),
                Decimal("0"),
            ),
        )
        shortages = []
        for line, need in needs:
            avail = stock_map.get((best_wh.id, int(line["item_id"])), Decimal("0"))
            if need > avail:
                shortages.append(f'{line["sku_code"]} 需 {need}，单仓可用 {avail}（{best_wh.name}）')
        raise AppError("INSUFFICIENT_STOCK", "单仓可售库存不足，无法转销售订单：" + "；".join(shortages), status_code=409)
    lines = [SalesOrderLineIn(sku_code=r["sku_code"], goods_name=r["name"],
                              qty=r["boxes"] * r["units_per_box"],
                              actual_outbound_qty=r["boxes"] * r["units_per_box"],
                              unit_price=r["unit_price"],
                              line_amount=r["amount"]) for r in data["lines"]]
    order = service.create_sales_order_ledger(db, SalesOrderCreateRequest(
        entity_id=q.entity_id, order_no=q.quote_no, platform="B2B", shop_name=data["customer_name"],
        order_status="待出库", order_date=q.quote_date, total_paid_amount="0", lines=lines,
    ), actor, commit=False)
    q.sales_order_id, q.status = order.id, "converted"
    db.commit()
    return serialize(q)


class DispatchInput(BaseModel):
    warehouse_id: int
    dispatch_date: date


@router.get("/{quote_id}/dispatch")
def read_dispatch(quote_id: int, db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)):
    q = get_quote(db, quote_id)
    dispatch = db.scalar(select(SalesDispatch).where(SalesDispatch.sales_order_id == q.sales_order_id)) if q.sales_order_id else None
    if not dispatch:
        raise AppError("DISPATCH_NOT_FOUND", "尚未确认销售出库", status_code=404)
    return {"dispatch_no": dispatch.dispatch_no, "dispatch_date": dispatch.dispatch_date.isoformat()}


@router.post("/{quote_id}/dispatch")
def dispatch_quote(quote_id: int, payload: DispatchInput, db: Session = Depends(get_db),
                   actor: CurrentUser = Depends(writer)):
    q = get_quote(db, quote_id)
    if not q.sales_order_id:
        raise AppError("QUOTE_NOT_CONVERTED", "请先将报价转为销售订单", status_code=409)
    return service.dispatch_sales_orders(db, SalesDispatchBatchRequest(
        entity_id=q.entity_id, warehouse_id=payload.warehouse_id, dispatch_date=payload.dispatch_date,
        sales_order_ids=[q.sales_order_id], allow_negative=False, note="B2B " + q.quote_no,
    ), actor)
