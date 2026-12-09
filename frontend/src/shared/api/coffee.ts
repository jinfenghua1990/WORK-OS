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
  note: string;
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
    note?: string;
    lines: Array<{ po_line_id: number; qty_received: string }>;
  }) => req<GoodsReceiptDTO>("/api/v1/coffee/goods-receipts", { method: "POST", body: JSON.stringify(payload) }),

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
};
