from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.coffee import service
from app.modules.coffee.models import (
    GoodsReceipt,
    InventoryLot,
    InventoryMovement,
    Item,
    ItemExternalMapping,
    PackagingBom,
    PurchaseOrder,
    SalesDispatch,
    SalesOrderLedger,
    Stocktake,
    Warehouse,
)
from app.modules.coffee.schemas import (
    GoodsReceiptConfirmRequest,
    GoodsReceiptCreateRequest,
    GoodsReceiptOut,
    InventoryLotOut,
    InventoryMovementOut,
    InventoryOutboundRequest,
    ItemCreateRequest,
    ItemExternalMappingCreateRequest,
    ItemExternalMappingOut,
    ItemOut,
    PackagingBomCreateRequest,
    PackagingBomOut,
    PurchaseCostAllocateRequest,
    PurchaseOrderCreateRequest,
    PurchaseOrderOut,
    SalesDispatchBatchRequest,
    SalesDispatchBatchResultOut,
    SalesDispatchOut,
    SalesOrderCreateRequest,
    SalesOrderLedgerOut,
    SalesSyncResultOut,
    StockSummaryRowOut,
    StocktakeCreateRequest,
    StocktakeOut,
    WarehouseCreateRequest,
    WarehouseOut,
)
from app.modules.foundation.deps import CurrentUser, get_current_user, require_roles

router = APIRouter(prefix="/api/v1/coffee", tags=["coffee"])

OPS_WRITE_ROLES = ("owner", "finance_approver", "finance_clerk", "ops_clerk")


@router.get("/status")
def coffee_status(db: Session = Depends(get_db)) -> dict[str, object]:
    return {
        "module": "coffee",
        "layer": "L4",
        "stage": 4,
        "status": "active",
        "summary": "咖啡货品/耗材、仓库、采购成本与费用分摊、到货入库 FIFO、负库存出库与盘点",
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
) -> list[WarehouseOut]:
    stmt = select(Warehouse).order_by(Warehouse.entity_id, Warehouse.code)
    if entity_id is not None:
        stmt = stmt.where(Warehouse.entity_id == entity_id)
    return [WarehouseOut.model_validate(r) for r in db.execute(stmt).scalars().all()]


@router.post("/warehouses", response_model=WarehouseOut)
def create_warehouse(
    payload: WarehouseCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> WarehouseOut:
    return WarehouseOut.model_validate(service.create_warehouse(db, payload, actor))


@router.get("/items", response_model=list[ItemOut])
def list_items(
    entity_id: int | None = None,
    item_type: str | None = None,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[ItemOut]:
    stmt = select(Item).order_by(Item.entity_id, Item.item_type, Item.sku_code)
    if entity_id is not None:
        stmt = stmt.where(Item.entity_id == entity_id)
    if item_type:
        stmt = stmt.where(Item.item_type == item_type)
    return service.serialize_items(db, list(db.execute(stmt).scalars().all()))


@router.post("/items", response_model=ItemOut)
def create_item(
    payload: ItemCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> ItemOut:
    it = service.create_item(db, payload, actor)
    return service.serialize_items(db, [it])[0]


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
    stmt = select(GoodsReceipt).order_by(GoodsReceipt.receipt_date.desc(), GoodsReceipt.id.desc())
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
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[StockSummaryRowOut]:
    return service.get_stock_summary(db, entity_id=entity_id)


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

@router.get("/sales-orders", response_model=list[SalesOrderLedgerOut])
def list_sales_orders(
    entity_id: int | None = None,
    dispatch_status: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
) -> list[SalesOrderLedgerOut]:
    stmt = (
        select(SalesOrderLedger)
        .order_by(SalesOrderLedger.order_date.desc(), SalesOrderLedger.id.desc())
        .limit(limit)
    )
    if entity_id is not None:
        stmt = stmt.where(SalesOrderLedger.entity_id == entity_id)
    if dispatch_status:
        stmt = stmt.where(SalesOrderLedger.dispatch_status == dispatch_status)
    return service.serialize_sales_orders(db, list(db.execute(stmt).scalars().all()))


@router.post("/sales-orders", response_model=SalesOrderLedgerOut)
def create_sales_order(
    payload: SalesOrderCreateRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesOrderLedgerOut:
    so = service.create_sales_order_ledger(db, payload, actor)
    return service.serialize_sales_orders(db, [so])[0]


@router.post("/sales-orders/sync-from-imports", response_model=SalesSyncResultOut)
def sync_sales_orders_from_imports(
    entity_id: int | None = None,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesSyncResultOut:
    return service.sync_sales_ledger_from_imports(db, entity_id=entity_id, actor=actor)


@router.post("/sales-orders/dispatch", response_model=SalesDispatchBatchResultOut)
def dispatch_sales_orders(
    payload: SalesDispatchBatchRequest,
    db: Session = Depends(get_db),
    actor: CurrentUser = Depends(require_roles(*OPS_WRITE_ROLES)),
) -> SalesDispatchBatchResultOut:
    return service.dispatch_sales_orders(db, payload, actor)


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
