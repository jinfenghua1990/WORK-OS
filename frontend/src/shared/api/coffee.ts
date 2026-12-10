export interface WarehouseDTO {
  id: number;
  entity_id: number;
  code: string;
  name: string;
  warehouse_type: "owned" | "factory" | "consignment" | "b2c";
  is_sellable: boolean;
  is_active: boolean;
  note: string;
  created_at: string;
}

export interface CoffeeItemDTO {
  id: number;
  entity_id: number;
  sku_code: string;
  name: string;
  item_type: "finished" | "consumable";
  category: string;
  uom_code: string;
  barcode: string;
  packaging_mode: "bom" | "none";
  latest_purchase_unit_cost: string;
  safety_stock_qty: string;
  is_active: boolean;
  note: string;
  created_at: string;
}

export interface PackagingBomDTO {
  id: number;
  entity_id: number;
  finished_item_id: number;
  finished_sku_code: string | null;
  finished_name: string | null;
  consumable_item_id: number;
  consumable_sku_code: string | null;
  consumable_name: string | null;
  qty_per_unit: string;
  is_active: boolean;
  note: string;
}

export interface PurchaseOrderLineDTO {
  id: number;
  line_no: number;
  item_id: number;
  sku_code: string | null;
  item_name: string | null;
  item_type: string | null;
  qty_ordered: string;
  qty_received: string;
  unit_price_excl_tax: string;
  tax_rate: string;
  allocated_extra_cost: string;
  effective_unit_cost: string;
  line_amount_excl_tax: string;
}

export interface PurchaseOrderDTO {
  id: number;
  po_no: string;
  entity_id: number;
  supplier_party_id: number;
  supplier_name: string | null;
  order_date: string;
  expected_date: string | null;
  currency_code: string;
  exchange_rate: string;
  total_goods_amount: string;
  total_extra_cost: string;
  status: string;
  note: string;
  lines: PurchaseOrderLineDTO[];
  created_at: string;
}

export interface GoodsReceiptDTO {
  id: number;
  receipt_no: string;
  entity_id: number;
  po_id: number;
  po_no: string | null;
  warehouse_id: number;
  warehouse_name: string | null;
  receipt_date: string;
  period_ym: string;
  status: string;
  subledger_item_id: number | null;
  journal_entry_id: number | null;
  packaging_journal_entry_id: number | null;
  packaging_warehouse_id?: number | null;
  packaging_warehouse_name?: string | null;
  note: string;
  lines: Array<{
    id: number;
    line_no: number;
    po_line_id: number;
    item_id: number;
    sku_code: string | null;
    item_name: string | null;
    qty_received: string;
    unit_cost: string;
    line_cost_total: string;
  }>;
  created_at: string;
}

export interface StockSummaryRowDTO {
  entity_id: number;
  warehouse_id: number;
  warehouse_name: string;
  item_id: number;
  sku_code: string;
  item_name: string;
  item_type: "finished" | "consumable";
  uom_code: string;
  on_hand_qty: string;
  latest_purchase_unit_cost: string;
  safety_stock_qty: string;
  is_negative: boolean;
  below_safety: boolean;
}

export interface InventoryLotDTO {
  id: number;
  lot_no: string;
  entity_id: number;
  warehouse_id: number;
  warehouse_name: string | null;
  item_id: number;
  sku_code: string | null;
  item_name: string | null;
  item_type: string | null;
  receipt_date: string;
  source_type: string;
  unit_cost: string;
  original_qty: string;
  remaining_qty: string;
  created_at: string;
}

export interface InventoryMovementDTO {
  id: number;
  movement_no: string;
  entity_id: number;
  warehouse_id: number;
  warehouse_name: string | null;
  item_id: number;
  sku_code: string | null;
  item_name: string | null;
  movement_date: string;
  movement_type: string;
  qty_delta: string;
  unit_cost: string;
  total_cost: string;
  shortage_qty: string;
  is_negative_stock: boolean;
  source_type: string | null;
  journal_entry_id: number | null;
  note: string;
  created_at: string;
}

export interface StocktakeDTO {
  id: number;
  stocktake_no: string;
  entity_id: number;
  warehouse_id: number;
  warehouse_name: string | null;
  stocktake_date: string;
  status: "draft" | "confirmed";
  journal_entry_id: number | null;
  note: string;
  lines: Array<{
    id: number;
    item_id: number;
    sku_code: string | null;
    item_name: string | null;
    book_qty: string;
    actual_qty: string;
    diff_qty: string;
    unit_cost: string;
    diff_cost: string;
    reason: string;
  }>;
  created_at: string;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: "include",
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.message || err.detail || msg;
    } catch {
      // ignore non-json
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export const coffeeApi = {
  warehouses: (entityId?: number) =>
    req<WarehouseDTO[]>(entityId ? `/api/v1/coffee/warehouses?entity_id=${entityId}` : "/api/v1/coffee/warehouses"),
  createWarehouse: (payload: {
    entity_id: number;
    code: string;
    name: string;
    warehouse_type: WarehouseDTO["warehouse_type"];
    is_sellable: boolean;
    note?: string;
  }) => req<WarehouseDTO>("/api/v1/coffee/warehouses", { method: "POST", body: JSON.stringify(payload) }),

  items: (entityId?: number, itemType?: string) => {
    const qs = new URLSearchParams();
    if (entityId) qs.set("entity_id", String(entityId));
    if (itemType) qs.set("item_type", itemType);
    const q = qs.toString();
    return req<CoffeeItemDTO[]>(q ? `/api/v1/coffee/items?${q}` : "/api/v1/coffee/items");
  },
  createItem: (payload: {
    entity_id: number;
    sku_code: string;
    name: string;
    item_type: "finished" | "consumable";
    category?: string;
    uom_code: string;
    packaging_mode: "bom" | "none";
    latest_purchase_unit_cost: string;
    safety_stock_qty: string;
  }) => req<CoffeeItemDTO>("/api/v1/coffee/items", { method: "POST", body: JSON.stringify(payload) }),

  boms: (entityId?: number) =>
    req<PackagingBomDTO[]>(entityId ? `/api/v1/coffee/packaging-boms?entity_id=${entityId}` : "/api/v1/coffee/packaging-boms"),
  createBom: (payload: {
    entity_id: number;
    finished_item_id: number;
    consumable_item_id: number;
    qty_per_unit: string;
  }) => req<PackagingBomDTO>("/api/v1/coffee/packaging-boms", { method: "POST", body: JSON.stringify(payload) }),

  purchaseOrders: (entityId?: number) =>
    req<PurchaseOrderDTO[]>(entityId ? `/api/v1/coffee/purchase-orders?entity_id=${entityId}` : "/api/v1/coffee/purchase-orders"),
  createPurchaseOrder: (payload: {
    entity_id: number;
    supplier_party_id: number;
    order_date: string;
    currency_code: string;
    note?: string;
    lines: Array<{ item_id: number; qty_ordered: string; unit_price_excl_tax: string; tax_rate: string }>;
  }) => req<PurchaseOrderDTO>("/api/v1/coffee/purchase-orders", { method: "POST", body: JSON.stringify(payload) }),
  allocatePurchaseCost: (
    poId: number,
    payload: { cost_type: string; amount: string; allocation_method: "by_amount" | "by_qty"; note?: string },
  ) => req<PurchaseOrderDTO>(`/api/v1/coffee/purchase-orders/${poId}/allocate-cost`, { method: "POST", body: JSON.stringify(payload) }),

  goodsReceipts: (entityId?: number) =>
    req<GoodsReceiptDTO[]>(entityId ? `/api/v1/coffee/goods-receipts?entity_id=${entityId}` : "/api/v1/coffee/goods-receipts"),
  createGoodsReceipt: (payload: {
    entity_id: number;
    po_id: number;
    warehouse_id: number;
    receipt_date: string;
    request_id: string;
    note?: string;
    lines: Array<{ po_line_id: number; qty_received: string }>;
  }) => req<GoodsReceiptDTO>("/api/v1/coffee/goods-receipts", { method: "POST", body: JSON.stringify(payload) }),
  confirmGoodsReceipt: (id: number, packagingWarehouseId?: number) =>
    req<GoodsReceiptDTO>(`/api/v1/coffee/goods-receipts/${id}/confirm`, {
      method: "POST",
      body: JSON.stringify({ packaging_warehouse_id: packagingWarehouseId }),
    }),

  stockSummary: (entityId?: number) =>
    req<StockSummaryRowDTO[]>(entityId ? `/api/v1/coffee/stock-summary?entity_id=${entityId}` : "/api/v1/coffee/stock-summary"),
  lots: (entityId?: number) =>
    req<InventoryLotDTO[]>(entityId ? `/api/v1/coffee/lots?entity_id=${entityId}` : "/api/v1/coffee/lots"),
  movements: (entityId?: number) =>
    req<InventoryMovementDTO[]>(entityId ? `/api/v1/coffee/movements?entity_id=${entityId}` : "/api/v1/coffee/movements"),
  outbound: (payload: {
    entity_id: number;
    warehouse_id: number;
    item_id: number;
    movement_date: string;
    qty: string;
    allow_negative: boolean;
    post_gl_cogs: boolean;
    note?: string;
  }) => req<InventoryMovementDTO>("/api/v1/coffee/outbound", { method: "POST", body: JSON.stringify(payload) }),

  stocktakes: (entityId?: number) =>
    req<StocktakeDTO[]>(entityId ? `/api/v1/coffee/stocktakes?entity_id=${entityId}` : "/api/v1/coffee/stocktakes"),
  createStocktake: (payload: {
    entity_id: number;
    warehouse_id: number;
    stocktake_date: string;
    note?: string;
    lines: Array<{ item_id: number; actual_qty: string; reason?: string }>;
  }) => req<StocktakeDTO>("/api/v1/coffee/stocktakes", { method: "POST", body: JSON.stringify(payload) }),
  confirmStocktake: (id: number) =>
    req<StocktakeDTO>(`/api/v1/coffee/stocktakes/${id}/confirm`, { method: "POST" }),

  salesOrders: (entityId?: number, dispatchStatus?: string) => {
    const qs = new URLSearchParams();
    if (entityId) qs.set("entity_id", String(entityId));
    if (dispatchStatus) qs.set("dispatch_status", dispatchStatus);
    const q = qs.toString();
    return req<SalesOrderLedgerDTO[]>(q ? `/api/v1/coffee/sales-orders?${q}` : "/api/v1/coffee/sales-orders");
  },
  createSalesOrder: (payload: {
    entity_id: number;
    order_no: string;
    platform?: string;
    shop_name?: string;
    order_status: string;
    order_date: string;
    lines: Array<{ sku_code: string; goods_name?: string; qty: string; unit_price: string; line_amount: string }>;
  }) => req<SalesOrderLedgerDTO>("/api/v1/coffee/sales-orders", { method: "POST", body: JSON.stringify(payload) }),
  syncSalesFromImports: (entityId?: number) =>
    req<SalesSyncResultDTO>(
      entityId ? `/api/v1/coffee/sales-orders/sync-from-imports?entity_id=${entityId}` : "/api/v1/coffee/sales-orders/sync-from-imports",
      { method: "POST" },
    ),
  dispatchSalesOrders: (payload: {
    entity_id: number;
    warehouse_id: number;
    sales_order_ids?: number[];
    allow_negative: boolean;
    note?: string;
  }) => req<SalesDispatchBatchResultDTO>("/api/v1/coffee/sales-orders/dispatch", { method: "POST", body: JSON.stringify(payload) }),
  salesDispatches: (entityId?: number) =>
    req<SalesDispatchDTO[]>(entityId ? `/api/v1/coffee/sales-dispatches?entity_id=${entityId}` : "/api/v1/coffee/sales-dispatches"),
};

export interface SalesOrderLineDTO {
  id: number;
  line_no: number;
  sku_code: string;
  goods_name: string;
  item_id: number | null;
  matched_sku_code: string | null;
  qty: string;
  unit_price: string;
  line_amount: string;
}

export interface SalesDispatchDTO {
  id: number;
  dispatch_no: string;
  entity_id: number;
  sales_order_id: number;
  order_no: string | null;
  warehouse_id: number;
  warehouse_name: string | null;
  dispatch_date: string;
  total_qty: string;
  total_cogs_cost: string;
  has_negative_stock: boolean;
  journal_entry_id: number | null;
  note: string;
  created_at: string;
}

export interface SalesOrderLedgerDTO {
  id: number;
  entity_id: number;
  order_no: string;
  platform: string;
  shop_name: string;
  order_status: string;
  order_date: string;
  currency_code: string;
  total_sales_amount: string;
  total_paid_amount: string;
  dispatch_status: "pending" | "dispatched" | "skipped_cancelled" | "error";
  import_batch_id: number | null;
  dispatch: SalesDispatchDTO | null;
  lines: SalesOrderLineDTO[];
  created_at: string;
}

export interface SalesSyncResultDTO {
  batches_scanned: number;
  orders_created: number;
  orders_skipped_duplicate: number;
  orders_skipped_cancelled: number;
  lines_created: number;
  unmatched_skus: string[];
}

export interface SalesDispatchBatchResultDTO {
  dispatched_count: number;
  skipped_count: number;
  total_cogs_cost: string;
  negative_stock_orders: number;
  dispatches: SalesDispatchDTO[];
}
