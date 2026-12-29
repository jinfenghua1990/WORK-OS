from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session

from app.core.cache import get_or_set, invalidate as invalidate_cache
from app.core.database import get_db
from app.core.errors import AppError
from app.modules.coffee import cost_correction, finance_recon_service, receipt_service, service
from app.modules.coffee.models import (
    GoodsReceipt,
    GoodsReceiptLine,
    InventoryIssue,
    InventoryLot,
    InventoryMovement,
    Item,
    ItemExternalMapping,
    PackagingBom,
    PurchaseOrder,
    PurchaseSource,
    SalesDispatch,
    SalesOrderLedger,
    Stocktake,
    Warehouse,
)
from app.modules.coffee.schemas import (
    PurchaseCostCorrectionRequest, ReceiptQuantityCorrection,
    DirectGoodsReceiptCreateRequest,
    DirectGoodsReceiptListOut,
    DirectGoodsReceiptOut,
    DirectGoodsReceiptReverseRequest,
    DirectGoodsReceiptReturnBatchRequest,
    DirectGoodsReceiptUpdateRequest,
    DirectGoodsReceiptSplitRequest,
    DirectReceiptPackagingOut,
    FinanceCandidateOut,
    FinanceLinkCreateRequest,
    FinanceLinkRecordOut,
    FinanceLinkReleaseRequest,
    FinanceReconciliationDetailOut,
    GoodsReceiptConfirmRequest,
    GoodsReceiptCreateRequest,
    GoodsReceiptOut,
    InventoryBalanceRowOut,
    InventoryIssueCreateRequest,
    InventoryIssueOut,
    InventoryLotOut,
    InventoryMovementOut,
    InventoryOutboundRequest,
    ItemCreateRequest, ItemEditRequest, BulkItemWarehouseRequest,
    ItemExternalMappingCreateRequest,
    ItemExternalMappingOut,
    ItemOut,
    PackagingBomCreateRequest,
    PackagingBomOut,
    PurchaseCostAllocateRequest,
    PurchaseOrderCreateRequest,
    PurchaseOrderOut,
    PurchaseSourceOut,
    SalesDispatchBatchRequest,
    SalesDispatchBatchResultOut,
    SalesDispatchOut,
    SalesDispatchReverseRequest,
    SalesDispatchReverseResultOut,
    SalesOrderCreateRequest,
    SalesOrderLedgerOut,
    SalesSyncResultOut,
    StockSummaryRowOut,
    StocktakeCreateRequest,
    StocktakeOut,
    WarehouseCreateRequest,
    WarehouseUpdateRequest,
    WarehouseOut,
)
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles
from app.modules.evidence.models import EvidenceLink

router = APIRouter(prefix="/api/v1/coffee", tags=["coffee"])
from app.modules.coffee.b2b import router as b2b_router
router.include_router(b2b_router)

OPS_WRITE_ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")
REFERENCE_CACHE_TTL_SECONDS = 15.0


@router.get("/status")
def coffee_status(_: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, object]:
    return {
        "module": "coffee",
        "layer": "L4",
        "stage": 4,
        "status": "active",
        "summary": "咖啡货品/耗材、仓库、采购成本与费用分摊、到货入库与先进先出计价、负库存出库与盘点",
        "counts": {
            "warehouses": db.execute(select(func.count(Warehouse.id))).scalar_one(),
            "items": db.execute(select(func.count(Item.id))).scalar_one(),
            "purchase_orders": db.execute(select(func.count(PurchaseOrder.id))).scalar_one(),
            "goods_receipts": db.execute(select(func.count(GoodsReceipt.id))).scalar_one(),
            "inventory_lots": db.execute(select(func.count(InventoryLot.id))).scalar_one(),
            "inventory_movements": db.execute(select(func.count(InventoryMovement.id))).scalar_one(),
            "stocktakes": db.execute(select(func.count(Stocktake.id))).scalar_one(),
        },
    }


# ---------------------------------------------------------------------------
# Warehouses, Items, External Mappings & Packaging BOMs
# ---------------------------------------------------------------------------

@router.get("/warehouses", response_model=list[WarehouseOut])
def list_warehouses(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
    fresh: bool = False,
) -> list[WarehouseOut]:
    def load() -> list[WarehouseOut]:
        file_ids = select(func.array_agg(EvidenceLink.evidence_file_id)).where(
            EvidenceLink.target_type == "coffee_warehouse",
            EvidenceLink.target_id == cast(Warehouse.id, String),
            EvidenceLink.relation_role == "warehouse_archive_source",
        ).correlate(Warehouse).scalar_subquery()
        stmt = select(Warehouse, file_ids).order_by(Warehouse.entity_id, Warehouse.code)
        if entity_id is not None:
            stmt = stmt.where(Warehouse.entity_id == entity_id)
        return [WarehouseOut.model_validate(row).model_copy(update={"archive_file_ids": ids or []})
                for row, ids in db.execute(stmt)]

    if fresh:
        invalidate_cache("coffee:warehouses")
    return get_or_set(
        f"coffee:warehouses:{entity_id if entity_id is not None else 'all'}",
        REFERENCE_CACHE_TTL_SECONDS, load,
    )


@router.post("/warehouses", response_model=WarehouseOut)
def create_warehouse(
    payload: WarehouseCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> WarehouseOut:
    created = service.create_warehouse(db, payload, actor)
    invalidate_cache("coffee:warehouses", "coffee:warehouse_names")
    return WarehouseOut.model_validate(created)


@router.get("/warehouses/export")
def export_warehouses(entity_id: int, db: Session = Depends(get_db),
                      _: CurrentUser = Depends(get_current_user)):
    from app.modules.coffee.warehouse_import import warehouse_workbook
    return Response(warehouse_workbook(db, entity_id),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="warehouse-archive.xlsx"'})


@router.patch("/warehouses/{warehouse_id}", response_model=WarehouseOut)
def update_warehouse(warehouse_id: int, payload: WarehouseUpdateRequest,
                     db: Session = Depends(get_db),
                     actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES))):
    wh = db.scalar(select(Warehouse).where(Warehouse.id == warehouse_id).with_for_update())
    if not wh:
        raise AppError("WAREHOUSE_NOT_FOUND", "仓库不存在", status_code=404)
    if not payload.name.strip():
        raise AppError("WAREHOUSE_NAME_REQUIRED", "仓库名称不能为空", status_code=422)
    before = {"name": wh.name, "warehouse_type": wh.warehouse_type,
              "is_sellable": wh.is_sellable, "is_active": wh.is_active, "note": wh.note}
    # Warehouse identity and entity remain immutable after creation.
    wh.name = payload.name.strip()
    wh.warehouse_type = payload.warehouse_type
    wh.is_sellable = payload.is_sellable
    wh.is_active = payload.is_active
    wh.note = payload.note
    service.write_audit_log(
        db, actor_user_id=actor.id, actor_username=actor.username,
        action="coffee.warehouse.update", resource_type="warehouse", resource_id=wh.id,
        before_snapshot=before,
        after_snapshot={"name": wh.name, "warehouse_type": wh.warehouse_type,
                        "is_sellable": wh.is_sellable, "is_active": wh.is_active, "note": wh.note},
        ip_address=actor.ip_address,
    )
    db.commit()
    db.refresh(wh)
    invalidate_cache("coffee:warehouses", "coffee:warehouse_names")
    return WarehouseOut.model_validate(wh)


@router.post("/warehouses/import")
async def import_warehouses(
    file: UploadFile = File(...),
    entity_id: int = Form(...),
    confirm: bool = Form(False),
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> dict:
    from app.modules.coffee.warehouse_import import import_archive
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise AppError("WAREHOUSE_IMPORT_TOO_LARGE", "仓库档案文件不能超过 10 MB", status_code=422)
    result = import_archive(db, actor, data, file.filename or "", entity_id, confirm)
    if confirm:
        invalidate_cache("coffee:warehouses", "coffee:warehouse_names")
    return result


@router.get("/items", response_model=list[ItemOut])
def list_items(
    entity_id: int | None = None,
    item_type: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
    fresh: bool = False,
) -> list[ItemOut]:
    def load() -> list[ItemOut]:
        stmt = select(Item).where(Item.is_active.is_(True)).order_by(Item.entity_id, Item.item_type, Item.sku_code)
        if entity_id is not None:
            stmt = stmt.where(Item.entity_id == entity_id)
        if item_type:
            stmt = stmt.where(Item.item_type == item_type)
        return service.serialize_items(db, list(db.execute(stmt).scalars().all()))

    if fresh:
        invalidate_cache("coffee:items")
    return get_or_set(
        f"coffee:items:{entity_id if entity_id is not None else 'all'}:{item_type or 'all'}",
        REFERENCE_CACHE_TTL_SECONDS, load,
    )


@router.post("/items", response_model=ItemOut)
def create_item(
    payload: ItemCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> ItemOut:
    it = service.create_item(db, payload, actor)
    invalidate_cache("coffee:items")
    return service.serialize_items(db, [it])[0]


@router.post("/items/warehouse/bulk")
def bulk_item_warehouse(payload: BulkItemWarehouseRequest, db: Session = Depends(get_db),
                       actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES))):
    result = service.bulk_item_warehouse(db, payload, actor)
    invalidate_cache("coffee:items")
    return result


@router.patch("/items/{item_id}", response_model=ItemOut)
def edit_item(item_id: int, payload: ItemEditRequest, db: Session = Depends(get_db),
              actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES))):
    updated = service.edit_item(db, item_id, payload, actor)
    invalidate_cache("coffee:items")
    return updated


@router.delete("/items/{item_id}")
def delete_item(item_id: int, entity_id: int, db: Session = Depends(get_db),
                actor: CurrentUser = Depends(require_roles("owner"))):
    service.delete_item(db, entity_id, item_id, actor)
    invalidate_cache("coffee:items")
    return {"ok": True}


@router.post("/items/import")
async def import_items(
    file: UploadFile = File(...),
    entity_id: int = Form(...),
    item_type: str = Form("finished"),
    uom_code: str = Form("pcs"),
    confirm: bool = Form(False),
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> dict:
    from app.modules.coffee.item_import import import_archive
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise AppError("ITEM_IMPORT_TOO_LARGE", "货品档案文件不能超过 10 MB", status_code=422)
    result = import_archive(db, actor, data, file.filename or "", entity_id, item_type, uom_code, confirm)
    if confirm:
        invalidate_cache("coffee:items")
    return result


@router.get("/item-mappings", response_model=list[ItemExternalMappingOut])
def list_item_mappings(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[ItemExternalMappingOut]:
    stmt = select(ItemExternalMapping).order_by(ItemExternalMapping.id.desc())
    if entity_id is not None:
        stmt = stmt.where(ItemExternalMapping.entity_id == entity_id)
    rows = db.execute(stmt).scalars().all()
    items = {it.id: it for it in db.execute(select(Item)).scalars().all()}
    return [
        ItemExternalMappingOut(
            id=r.id,
            entity_id=r.entity_id,
            item_id=r.item_id,
            sku_code=items[r.item_id].sku_code if r.item_id in items else None,
            item_name=items[r.item_id].name if r.item_id in items else None,
            external_system=r.external_system,
            external_sku=r.external_sku,
            external_name=r.external_name,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/item-mappings", response_model=ItemExternalMappingOut)
def create_item_mapping(
    payload: ItemExternalMappingCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> ItemExternalMappingOut:
    r = service.create_item_external_mapping(db, payload, actor)
    it = db.execute(select(Item).where(Item.id == r.item_id)).scalar_one_or_none()
    return ItemExternalMappingOut(
        id=r.id,
        entity_id=r.entity_id,
        item_id=r.item_id,
        sku_code=it.sku_code if it else None,
        item_name=it.name if it else None,
        external_system=r.external_system,
        external_sku=r.external_sku,
        external_name=r.external_name,
        created_at=r.created_at,
    )


@router.get("/packaging-boms", response_model=list[PackagingBomOut])
def list_packaging_boms(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[PackagingBomOut]:
    stmt = select(PackagingBom).order_by(PackagingBom.id.desc())
    if entity_id is not None:
        stmt = stmt.where(PackagingBom.entity_id == entity_id)
    return service.serialize_packaging_boms(db, list(db.execute(stmt).scalars().all()))


@router.post("/packaging-boms", response_model=PackagingBomOut)
def create_packaging_bom(
    payload: PackagingBomCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> PackagingBomOut:
    b = service.create_packaging_bom(db, payload, actor)
    return service.serialize_packaging_boms(db, [b])[0]


# ---------------------------------------------------------------------------
# Purchase Orders, Cost Allocations & Goods Receipts
# ---------------------------------------------------------------------------

@router.get("/purchase-orders", response_model=list[PurchaseOrderOut])
def list_purchase_orders(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[PurchaseOrderOut]:
    stmt = select(PurchaseOrder).order_by(PurchaseOrder.order_date.desc(), PurchaseOrder.id.desc())
    if entity_id is not None:
        stmt = stmt.where(PurchaseOrder.entity_id == entity_id)
    return service.serialize_purchase_orders(db, list(db.execute(stmt).scalars().all()))


@router.post("/purchase-orders", response_model=PurchaseOrderOut)
def create_purchase_order(
    payload: PurchaseOrderCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> PurchaseOrderOut:
    po = service.create_purchase_order(db, payload, actor)
    return service.serialize_purchase_orders(db, [po])[0]


@router.post("/purchase-orders/{po_id}/allocate-cost", response_model=PurchaseOrderOut)
def allocate_purchase_cost(
    po_id: int,
    payload: PurchaseCostAllocateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> PurchaseOrderOut:
    po = service.allocate_purchase_cost(db, po_id, payload, actor)
    return service.serialize_purchase_orders(db, [po])[0]


@router.get("/goods-receipts", response_model=list[GoodsReceiptOut])
def list_goods_receipts(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[GoodsReceiptOut]:
    stmt = select(GoodsReceipt).where(GoodsReceipt.po_id.is_not(None)).order_by(GoodsReceipt.receipt_date.desc(), GoodsReceipt.id.desc())
    if entity_id is not None:
        stmt = stmt.where(GoodsReceipt.entity_id == entity_id)
    return service.serialize_goods_receipts(db, list(db.execute(stmt).scalars().all()))


@router.post("/goods-receipts", response_model=GoodsReceiptOut)
def create_goods_receipt(
    payload: GoodsReceiptCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> GoodsReceiptOut:
    gr = service.create_goods_receipt(db, payload, actor)
    return service.serialize_goods_receipts(db, [gr])[0]


@router.post("/goods-receipts/{receipt_id}/confirm", response_model=GoodsReceiptOut)
def confirm_goods_receipt(
    receipt_id: int,
    payload: GoodsReceiptConfirmRequest | None = None,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> GoodsReceiptOut:
    gr = service.confirm_goods_receipt(
        db, receipt_id, actor, packaging_warehouse_id=payload.packaging_warehouse_id if payload else None
    )
    return service.serialize_goods_receipts(db, [gr])[0]


# ---------------------------------------------------------------------------
# FIFO Lots, Outbound (Negative Stock Allowed) & Stocktakes
# ---------------------------------------------------------------------------

@router.get("/stock-summary", response_model=list[StockSummaryRowOut])
def stock_summary(
    entity_id: int | None = None,
    as_of_date: date | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[StockSummaryRowOut]:
    return service.get_stock_summary(db, entity_id=entity_id, as_of_date=as_of_date)


@router.get("/lots", response_model=list[InventoryLotOut])
def list_lots(
    entity_id: int | None = None,
    only_remaining: bool = False,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[InventoryLotOut]:
    stmt = select(InventoryLot).order_by(InventoryLot.receipt_date.asc(), InventoryLot.id.asc())
    if entity_id is not None:
        stmt = stmt.where(InventoryLot.entity_id == entity_id)
    if only_remaining:
        stmt = stmt.where(InventoryLot.remaining_qty > 0)
    return service.serialize_lots(db, list(db.execute(stmt).scalars().all()))


@router.get("/movements", response_model=list[InventoryMovementOut])
def list_movements(
    entity_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[InventoryMovementOut]:
    stmt = select(InventoryMovement).order_by(InventoryMovement.movement_date.desc(), InventoryMovement.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(InventoryMovement.entity_id == entity_id)
    return service.serialize_movements(db, list(db.execute(stmt).scalars().all()))


@router.post("/outbound", response_model=InventoryMovementOut)
def outbound_inventory(
    payload: InventoryOutboundRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> InventoryMovementOut:
    mv = service.outbound_inventory(db, payload, actor)
    return service.serialize_movements(db, [mv])[0]


@router.get("/stocktakes", response_model=list[StocktakeOut])
def list_stocktakes(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[StocktakeOut]:
    stmt = select(Stocktake).order_by(Stocktake.stocktake_date.desc(), Stocktake.id.desc())
    if entity_id is not None:
        stmt = stmt.where(Stocktake.entity_id == entity_id)
    return service.serialize_stocktakes(db, list(db.execute(stmt).scalars().all()))


@router.post("/stocktakes", response_model=StocktakeOut)
def create_stocktake(
    payload: StocktakeCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> StocktakeOut:
    st = service.create_stocktake(db, payload, actor)
    return service.serialize_stocktakes(db, [st])[0]


@router.post("/stocktakes/{stocktake_id}/confirm", response_model=StocktakeOut)
def confirm_stocktake(
    stocktake_id: int,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> StocktakeOut:
    st = service.confirm_stocktake(db, stocktake_id, actor)
    return service.serialize_stocktakes(db, [st])[0]


# ---------------------------------------------------------------------------
# Stage 5: 31-Column Sales Order Ledger & FIFO Dispatches
# ---------------------------------------------------------------------------

@router.get("/sales-orders/source-fields")
def sales_order_source_fields(
    order_ids: list[int] = Query(default=[]),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> dict:
    if len(order_ids) > 200:
        raise AppError("TOO_MANY_ORDERS", "每次最多读取 200 个订单的原始字段", status_code=422)
    return service.sales_order_source_fields(db, order_ids)

class BillingSelection(BaseModel):
    entity_id: int = Field(gt=0)
    ids: list[int] = Field(default_factory=list, max_length=1000)
    numbers: list[str] = Field(default_factory=list, max_length=1000)
    extra: str = Field(default="", max_length=200)
    separate: bool = False


@router.post("/sales-orders/invoice-plan")
def sales_invoice_plan(payload: BillingSelection, db: Session = Depends(get_db),
                       _: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES))):
    from . import billing
    rows = billing.resolve(db, payload.entity_id, payload.ids, payload.numbers)
    return billing.preview(db, payload.entity_id, rows, payload.extra, payload.separate)


@router.post("/sales-orders/invoice-match")
def sales_invoice_match(payload: BillingSelection, db: Session = Depends(get_db),
                        _: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES))):
    from . import billing
    return billing.match_numbers(db, payload.entity_id, payload.numbers)


@router.post("/sales-orders/invoice-links")
def sales_invoice_links(payload: BillingSelection, db: Session = Depends(get_db),
                        _: CurrentUser = Depends(get_current_user)):
    from . import billing
    return billing.links_with_invoices(db, payload.entity_id, payload.ids)


@router.get("/sales-orders/by-invoice")
def orders_by_invoice(entity_id: int, code: str = Query(min_length=1), db: Session = Depends(get_db),
                      _: CurrentUser = Depends(get_current_user)):
    from app.modules.foundation.models import AuditLog
    return list(db.scalars(select(AuditLog.after_snapshot).where(
        AuditLog.action == "sales_invoice_link",
        AuditLog.resource_id.like(f"{entity_id}:%"),
        AuditLog.after_snapshot["code"].astext == code,
        AuditLog.after_snapshot["state"].astext == "issued")))


@router.get("/sales-orders/page")
def sales_orders_page(
    entity_id: int, dispatch_status: str = "", search: str = "",
    date_from: date | None = None, date_to: date | None = None,
    platform: str = "", shop: str = "", sort_by: str = "date_desc",
    offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=1000),
    selection: bool = False, db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> dict:
    from app.modules.coffee.sales_page import sales_page
    return sales_page(db, entity_id, dispatch_status, search, date_from, date_to,
                      platform, shop, sort_by, offset, limit, selection)


@router.get("/sales-orders", response_model=list[SalesOrderLedgerOut])
def list_sales_orders(
    entity_id: int | None = None,
    dispatch_status: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[SalesOrderLedgerOut]:
    stmt = (
        select(SalesOrderLedger)
        .order_by(SalesOrderLedger.order_date.desc(), SalesOrderLedger.id.desc())
        .limit(limit).offset(offset)
    )
    if entity_id is not None:
        stmt = stmt.where(SalesOrderLedger.entity_id == entity_id)
    if not dispatch_status:
        return service.serialize_sales_orders(db, list(db.scalars(stmt)))
    # Status depends on line quantities and FIFO coverage. Filter before paginating.
    matches = []
    page = 0
    while len(matches) < offset + limit:
        batch = list(db.scalars(stmt.limit(200).offset(page)))
        if not batch:
            break
        matches.extend(row for row in service.serialize_sales_orders(db, batch)
                       if row.dispatch_status == dispatch_status)
        page += len(batch)
        if len(batch) < 200:
            break
    return matches[offset:offset + limit]


@router.post("/sales-orders", response_model=SalesOrderLedgerOut)
def create_sales_order(
    payload: SalesOrderCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesOrderLedgerOut:
    row = service.create_sales_order_ledger(db, payload, actor)
    return service.serialize_sales_orders(db, [row])[0]


@router.post("/sales-orders/dispatch", response_model=SalesDispatchBatchResultOut)
def dispatch_sales(
    payload: SalesDispatchBatchRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesDispatchBatchResultOut:
    return service.dispatch_sales_orders(db, payload, actor)


@router.post("/sales-orders/{order_id}/reverse-dispatch", response_model=SalesDispatchReverseResultOut)
def reverse_sales_dispatch(
    order_id: int,
    payload: SalesDispatchReverseRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesDispatchReverseResultOut:
    return service.reverse_sales_dispatch(db, order_id, payload.reason, actor)


@router.post("/sales-orders/sync-from-imports", response_model=SalesSyncResultOut)
def sync_sales_orders_from_imports(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesSyncResultOut:
    return service.sync_sales_ledger_from_imports(db, entity_id=entity_id, actor=actor)


@router.get("/sales-dispatches", response_model=list[SalesDispatchOut])
def list_sales_dispatches(
    entity_id: int | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[SalesDispatchOut]:
    stmt = select(SalesDispatch).order_by(SalesDispatch.dispatch_date.desc(), SalesDispatch.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(SalesDispatch.entity_id == entity_id)
    return service.serialize_sales_dispatches(db, list(db.execute(stmt).scalars().all()))



# ---------------------------------------------------------------------------
# Direct Platform Purchase Sources, Goods Receipts, Inventory & Finance Recon
# ---------------------------------------------------------------------------

@router.get("/platforms")
def list_platforms(_: CurrentUser = Depends(get_current_user)) -> list[dict[str, str]]:
    return [{"code": k, "label": v} for k, v in receipt_service.PLATFORM_LABELS.items()]


@router.get("/purchase-sources", response_model=list[PurchaseSourceOut])
def list_purchase_sources(
    entity_id: int | None = None,
    platform_code: str | None = None,
    search: str = "",
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[PurchaseSourceOut]:
    stats = receipt_service.purchase_source_stats_columns()
    stmt = select(PurchaseSource, *stats).order_by(PurchaseSource.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(PurchaseSource.entity_id == entity_id)
    if platform_code:
        stmt = stmt.where(PurchaseSource.platform_code == platform_code.strip().lower())
    if search.strip():
        kw = search.strip()
        stmt = stmt.where(PurchaseSource.platform_order_no.contains(kw, autoescape=True))
    rows = db.execute(stmt).all()
    return [
        receipt_service.purchase_source_out_from_stats(src, payer_name, rcnt)
        for src, payer_name, rcnt in rows
    ]


@router.get("/purchase-sources/{source_id}", response_model=PurchaseSourceOut)
def get_purchase_source(
    source_id: int,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> PurchaseSourceOut:
    src = receipt_service.get_purchase_source_out(db, source_id)
    if not src:
        raise AppError("SOURCE_NOT_FOUND", "采购来源记录不存在", status_code=404)
    return src


@router.get("/packaging-receipts")
def packaging_receipts(
    entity_id: int,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> dict:
    """Match finished lines before pagination. No finance or invoice lookups."""
    from sqlalchemy import or_, true
    from app.modules.foundation.models import Uom

    has_bom = select(PackagingBom.id).where(
        PackagingBom.entity_id == entity_id, PackagingBom.is_active.is_(True),
        PackagingBom.finished_item_id == GoodsReceiptLine.item_id,
    ).exists()
    matched = (
        select(GoodsReceipt.id, GoodsReceipt.receipt_date)
        .where(GoodsReceipt.entity_id == entity_id, GoodsReceipt.status == "posted",
               GoodsReceipt.po_id.is_(None), GoodsReceipt.purchase_source_id.is_not(None),
               select(GoodsReceiptLine.id).join(Item, Item.id == GoodsReceiptLine.item_id).where(
                   GoodsReceiptLine.receipt_id == GoodsReceipt.id,
                   GoodsReceiptLine.inventory_type_snapshot == "finished",
                   Item.entity_id == entity_id,
                   or_(has_bom, Item.is_active.is_(True) & (Item.item_type == "finished")
                       & (Item.packaging_mode == "bom")),
               ).exists())
        .cte("matched_receipts")
    )
    visible = (select(matched.c.id).order_by(matched.c.receipt_date.desc(), matched.c.id.desc())
               .limit(page_size).offset((page - 1) * page_size).subquery())
    qty = (select(func.sum(func.round(GoodsReceiptLine.qty_received, func.coalesce(Uom.decimal_places, 0))))
           .outerjoin(Uom, Uom.code == GoodsReceiptLine.uom_code)
           .where(GoodsReceiptLine.receipt_id == GoodsReceipt.id).scalar_subquery())
    totals = select(func.count().label("total")).select_from(matched).subquery()
    stmt = (select(totals.c.total, GoodsReceipt.id, GoodsReceipt.receipt_no, GoodsReceipt.erp_receipt_no,
                   GoodsReceipt.receipt_date, Warehouse.name.label("warehouse_name"), qty.label("total_qty"))
            .select_from(totals).outerjoin(visible, true())
            .outerjoin(GoodsReceipt, GoodsReceipt.id == visible.c.id)
            .outerjoin(Warehouse, Warehouse.id == GoodsReceipt.warehouse_id)
            .order_by(GoodsReceipt.receipt_date.desc(), GoodsReceipt.id.desc()))
    rows = db.execute(stmt).mappings().all()
    return {"total": rows[0]["total"], "items": [
        {**{k: v for k, v in row.items() if k != "total"}, "total_qty": str(row["total_qty"])}
        for row in rows if row["id"] is not None
    ]}


@router.get("/direct-goods-receipts", response_model=DirectGoodsReceiptListOut)
def list_direct_goods_receipts(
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
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> DirectGoodsReceiptListOut:
    return receipt_service.list_direct_goods_receipts(
        db,
        entity_id=entity_id,
        platform_code=platform_code,
        platform_order_no=platform_order_no,
        receipt_no=receipt_no,
        erp_receipt_no=erp_receipt_no,
        warehouse_id=warehouse_id,
        inventory_type=inventory_type,
        status=status,
        finance_status=finance_status,
        date_from=date_from,
        date_to=date_to,
        search=search,
        page=page,
        page_size=page_size,
        actor=actor,
    )


@router.post("/direct-goods-receipts", response_model=DirectGoodsReceiptOut)
def create_direct_goods_receipt(
    payload: DirectGoodsReceiptCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> DirectGoodsReceiptOut:
    return receipt_service.create_direct_goods_receipt(db, payload, actor)


@router.get("/direct-goods-receipts/{receipt_id}", response_model=DirectGoodsReceiptOut)
def get_direct_goods_receipt(
    receipt_id: int,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> DirectGoodsReceiptOut:
    cost_sq = (
        select(func.coalesce(func.sum(GoodsReceiptLine.line_cost_total), 0))
        .join(GoodsReceipt, GoodsReceipt.id == GoodsReceiptLine.receipt_id)
        .where(
            GoodsReceipt.purchase_source_id == PurchaseSource.id,
            GoodsReceipt.status != "reversed",
            GoodsReceipt.entity_id == PurchaseSource.entity_id,
            GoodsReceipt.po_id.is_(None),
        )
        .correlate(PurchaseSource)
        .scalar_subquery()
    )
    row = db.execute(
        select(GoodsReceipt, PurchaseSource, cost_sq)
        .outerjoin(PurchaseSource, PurchaseSource.id == GoodsReceipt.purchase_source_id)
        .where(GoodsReceipt.id == receipt_id)
    ).first()
    if not row:
        raise AppError("RECEIPT_NOT_FOUND", "入库单不存在", status_code=404)
    gr, src, cost = row
    receipt_service.require_direct_receipt(gr)
    return receipt_service.serialize_direct_goods_receipts(
        db,
        [gr],
        actor=actor,
        sources={src.id: src} if src else {},
        purchase_costs={src.id: Decimal(cost or 0)} if src else {},
    )[0]


@router.get("/direct-goods-receipts/{receipt_id}/packaging", response_model=DirectReceiptPackagingOut)
def get_direct_goods_receipt_packaging(
    receipt_id: int,
    packaging_warehouse_id: int | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> DirectReceiptPackagingOut:
    return receipt_service.get_direct_receipt_packaging(
        db, receipt_id, packaging_warehouse_id=packaging_warehouse_id
    )


@router.patch("/direct-goods-receipts/{receipt_id}", response_model=DirectGoodsReceiptOut)
def update_direct_goods_receipt(
    receipt_id: int,
    payload: DirectGoodsReceiptUpdateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> DirectGoodsReceiptOut:
    return receipt_service.update_direct_goods_receipt(db, receipt_id, payload, actor)


@router.post("/direct-goods-receipts/{receipt_id}/correct-consumable", response_model=DirectGoodsReceiptOut)
def correct_posted_consumable_receipt(
    receipt_id: int, payload: DirectGoodsReceiptUpdateRequest,
    db: Session = Depends(get_db), actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> DirectGoodsReceiptOut:
    return receipt_service.correct_posted_consumable_receipt(db, receipt_id, payload, actor)


@router.post("/direct-goods-receipts/{receipt_id}/split", response_model=list[DirectGoodsReceiptOut])
def split_direct_goods_receipt(
    receipt_id: int, payload: DirectGoodsReceiptSplitRequest,
    db: Session = Depends(get_db), actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> list[DirectGoodsReceiptOut]:
    return receipt_service.split_direct_goods_receipt(db, receipt_id, payload, actor)


@router.post("/direct-goods-receipts/{receipt_id}/confirm", response_model=DirectGoodsReceiptOut)
def confirm_direct_goods_receipt(
    receipt_id: int,
    payload: GoodsReceiptConfirmRequest | None = None,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> DirectGoodsReceiptOut:
    return receipt_service.confirm_direct_goods_receipt(
        db, receipt_id, actor, packaging_warehouse_id=payload.packaging_warehouse_id if payload else None)


@router.post("/direct-goods-receipts/{receipt_id}/reverse", response_model=DirectGoodsReceiptOut)
def reverse_direct_goods_receipt(
    receipt_id: int,
    payload: DirectGoodsReceiptReverseRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> DirectGoodsReceiptOut:
    return receipt_service.return_direct_goods_receipt_to_draft(db, receipt_id, payload.reason, actor)


@router.post("/direct-goods-receipts/{receipt_id}/return-to-draft", response_model=DirectGoodsReceiptOut)
def return_direct_goods_receipt_to_draft(
    receipt_id: int,
    payload: DirectGoodsReceiptReverseRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> DirectGoodsReceiptOut:
    return receipt_service.return_direct_goods_receipt_to_draft(db, receipt_id, payload.reason, actor)


@router.post("/direct-goods-receipts/return-to-draft-batch", response_model=list[DirectGoodsReceiptOut])
def return_finished_receipts_to_draft_batch(
    payload: DirectGoodsReceiptReturnBatchRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles("owner")),
) -> list[DirectGoodsReceiptOut]:
    return receipt_service.return_finished_receipts_to_draft_batch(db, payload.receipt_ids, payload.reason, actor)


@router.get("/inventory/balances", response_model=list[InventoryBalanceRowOut])
def list_inventory_balances(
    entity_id: int | None = None,
    warehouse_id: int | None = None,
    inventory_type: str | None = None,
    search: str = "",
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[InventoryBalanceRowOut]:
    return receipt_service.get_inventory_balances(
        db,
        entity_id=entity_id,
        warehouse_id=warehouse_id,
        inventory_type=inventory_type,
        search=search,
    )


@router.get("/inventory/activity")
def list_inventory_activity(
    entity_id: int,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[dict]:
    from .inventory_summary import inventory_activity
    return inventory_activity(db, entity_id)


@router.get("/inventory/movements", response_model=list[InventoryMovementOut])
def list_inventory_movements_v2(
    entity_id: int | None = None,
    warehouse_id: int | None = None,
    item_id: int | None = None,
    inventory_type: str | None = None,
    movement_type: str | None = None,
    receipt_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[InventoryMovementOut]:
    stmt = select(InventoryMovement).order_by(InventoryMovement.movement_date.desc(), InventoryMovement.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(InventoryMovement.entity_id == entity_id)
    if warehouse_id is not None:
        stmt = stmt.where(InventoryMovement.warehouse_id == warehouse_id)
    if item_id is not None:
        stmt = stmt.where(InventoryMovement.item_id == item_id)
    if inventory_type:
        stmt = stmt.where(InventoryMovement.inventory_type == inventory_type)
    if movement_type:
        stmt = stmt.where(InventoryMovement.movement_type == movement_type)
    if receipt_id is not None:
        stmt = stmt.where(
            InventoryMovement.source_id == str(receipt_id),
            InventoryMovement.source_type.in_(("goods_receipt", "goods_receipt_reversal", "goods_receipt_packaging")),
        )
    return service.serialize_movements(db, list(db.execute(stmt).scalars().all()))


@router.get("/inventory/issues", response_model=list[InventoryIssueOut])
def list_inventory_issues(
    entity_id: int | None = None,
    inventory_type: str | None = None,
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[InventoryIssueOut]:
    stmt = select(InventoryIssue).order_by(InventoryIssue.issue_date.desc(), InventoryIssue.id.desc()).limit(limit)
    if entity_id is not None:
        stmt = stmt.where(InventoryIssue.entity_id == entity_id)
    if inventory_type:
        stmt = stmt.where(InventoryIssue.inventory_type == inventory_type)
    return receipt_service.serialize_inventory_issues(db, list(db.execute(stmt).scalars().all()))


@router.post("/inventory/issues", response_model=InventoryIssueOut)
def create_inventory_issue(
    payload: InventoryIssueCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> InventoryIssueOut:
    return receipt_service.create_inventory_issue(db, payload, actor)


@router.post("/inventory/issues/{issue_id}/confirm", response_model=InventoryIssueOut)
def confirm_inventory_issue(
    issue_id: int,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> InventoryIssueOut:
    return receipt_service.confirm_inventory_issue(db, issue_id, actor)


@router.post("/purchase-sources/{source_id}/correct-cost", response_model=FinanceReconciliationDetailOut)
def correct_purchase_cost(
    source_id: int,
    payload: PurchaseCostCorrectionRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> FinanceReconciliationDetailOut:
    return cost_correction.correct_purchase_cost(db, source_id, payload, actor)


@router.get("/purchase-sources/{source_id}/finance-reconciliation", response_model=FinanceReconciliationDetailOut)
def get_finance_reconciliation(
    source_id: int,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> FinanceReconciliationDetailOut:
    src = db.get(PurchaseSource, source_id)
    if not src:
        raise AppError("SOURCE_NOT_FOUND", "采购来源记录不存在", status_code=404)
    return finance_recon_service.build_reconciliation_detail(db, src, actor=actor)


@router.post("/purchase-sources/{source_id}/finance-reconciliation/refresh", response_model=FinanceReconciliationDetailOut)
def refresh_finance_reconciliation(
    source_id: int,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> FinanceReconciliationDetailOut:
    src = db.get(PurchaseSource, source_id)
    if not src:
        raise AppError("SOURCE_NOT_FOUND", "采购来源记录不存在", status_code=404)
    detail = finance_recon_service.build_reconciliation_detail(db, src, actor=actor, auto_refresh=True)
    db.commit()
    return detail


@router.get("/purchase-sources/{source_id}/finance-candidates", response_model=list[FinanceCandidateOut])
def get_finance_candidates(
    source_id: int,
    kind: str = Query(pattern="^(personal_advance|operating_expense|invoice|bank_tx)$"),
    keyword: str = "",
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> list[FinanceCandidateOut]:
    src = db.get(PurchaseSource, source_id)
    if not src:
        raise AppError("SOURCE_NOT_FOUND", "采购来源记录不存在", status_code=404)
    return finance_recon_service.search_finance_candidates(db, src, kind, keyword, actor)


@router.post("/purchase-sources/{source_id}/finance-links", response_model=FinanceLinkRecordOut)
def link_purchase_finance(
    source_id: int,
    payload: FinanceLinkCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> FinanceLinkRecordOut:
    src = db.get(PurchaseSource, source_id)
    if not src:
        raise AppError("SOURCE_NOT_FOUND", "采购来源记录不存在", status_code=404)
    return finance_recon_service.create_manual_finance_link(db, src, payload, actor)


@router.post("/purchase-sources/{source_id}/finance-links/{link_id}/release")
def release_purchase_finance_link(
    source_id: int,
    link_id: int,
    payload: FinanceLinkReleaseRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(get_current_user),
) -> dict[str, bool]:
    src = db.get(PurchaseSource, source_id)
    if not src:
        raise AppError("SOURCE_NOT_FOUND", "采购来源记录不存在", status_code=404)
    finance_recon_service.release_finance_link(db, src, link_id, payload.reason, actor)
    return {"ok": True}


@router.post("/direct-goods-receipts/import")
async def import_erp_goods_receipts_endpoint(
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
):
    raise AppError("ORIGINAL_REQUIRED", "请先在原始凭证中心上传采购原件，再从原件发起加工", status_code=409)


@router.post("/direct-goods-receipts/process-original/{file_id}")
def process_receipt_original(
    file_id: int, entity_id: int = Form(...), warehouse_id: int = Form(...),
    packaging_warehouse_id: int | None = Form(None), dry_run: bool = Form(True),
    auto_confirm: bool = Form(True), db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
):
    from app.core.config import get_settings
    from app.core.storage import get_storage_backend
    from app.modules.evidence.service import download_evidence_bytes
    storage = get_storage_backend(get_settings())
    ef, data = download_evidence_bytes(db, storage, file_id)
    kind = {"purchase_inbound_finished": "finished", "purchase_inbound_consumable": "consumable"}.get(ef.file_category)
    from app.modules.foundation.models import Entity
    from sqlalchemy import select
    active = db.scalars(select(Entity.id).where(Entity.is_active.is_(True)).limit(2)).all()
    owner_id = ef.entity_id if ef.entity_id is not None else (active[0] if len(active) == 1 else None)
    if storage.backend_name != "r2" or ef.storage_backend != "r2" or not kind or owner_id != entity_id:
        raise AppError("INVALID_ORIGINAL", "请选择本主体已存入 R2 的正品或耗材采购原件", status_code=409)
    return receipt_service.import_erp_goods_receipts(
        db, entity_id=entity_id, warehouse_id=warehouse_id,
        packaging_warehouse_id=packaging_warehouse_id, item_type=kind,
        raw_bytes=data, filename=ef.original_filename, dry_run=dry_run,
        auto_confirm=auto_confirm, actor=actor, storage=storage,
    )


@router.get("/inventory-summary")
def inventory_summary(
    entity_id: int | None = None,
    period_ym: str | None = Query(default=None, max_length=7),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> dict:
    from app.modules.coffee.inventory_summary import get_inventory_summary
    return get_inventory_summary(db, entity_id=entity_id, period_ym=period_ym)


@router.post("/purchase-sources/{source_id}/correct-quantity", response_model=DirectGoodsReceiptOut)
def correct_purchase_quantity(source_id: int, payload: ReceiptQuantityCorrection,
        db: Session = Depends(get_db), actor: CurrentUser = Depends(require_roles("owner"))):
    return cost_correction.correct_purchase_cost(db, source_id, payload, actor)
