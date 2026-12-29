export interface WarehouseDTO {
  archive_file_ids?: number[];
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
  logical_warehouse_id?: number | null;
  updated_at?: string;
  archive_fields?: Record<string,string>;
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

export interface InventoryActivityDTO {
  movement_date: string;
  item_id: number;
  in_qty: string;
  out_qty: string;
  packaging_cost: string;
}

export interface InventoryMovementDTO {
  inventory_type?: string | null;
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
  source_id: string | null;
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

import { notifyCoffeeInvoiceLinksChanged, notifyIfSessionExpired, requestJson } from "./client";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const value = await requestJson<T>(url, init, { emptyAsUndefined: true });
  if ((init?.method ?? "GET").toUpperCase() === "POST" &&
      /\/coffee\/purchase-sources\/\d+\/(?:finance-links(?:\/\d+\/release)?|finance-reconciliation\/refresh)(?:\?|$)/.test(url)) {
    notifyCoffeeInvoiceLinksChanged();
  }
  return value;
}

const SALES_ORDERS_PAGE_LIMIT = 1000;

function salesOrdersPage(entityId?: number, dispatchStatus?: string, offset = 0, limit = SALES_ORDERS_PAGE_LIMIT, signal?: AbortSignal) {
  const qs = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (entityId) qs.set("entity_id", String(entityId));
  if (dispatchStatus) qs.set("dispatch_status", dispatchStatus);
  return req<SalesOrderLedgerDTO[]>("/api/v1/coffee/sales-orders?" + qs, { signal });
}

export interface B2BQuote {
  id: number; quote_no: string; entity_id: number; customer_id: number;
  quote_date: string; valid_days: number; status: "draft" | "converted"; sales_order_id: number | null;
  seller_name: string; customer_name: string; seller_contact: string; seller_phone: string;
  receiver: string; phone: string; address: string; notes: string; total: string;
  lines: { item_id: number; boxes: number; units_per_box: number; unit_price: string;
    remark: string; sku_code: string; name: string; uom_code: string; amount: string }[];
}

export const coffeeApi = {
  salesSourceFields: (ids: number[], signal?: AbortSignal) => {
    const query = new URLSearchParams();
    ids.forEach(id => query.append("order_ids", String(id)));
    return req<Record<number, SalesSourceFields>>(`/api/v1/coffee/sales-orders/source-fields?${query}`, { signal });
  },
  b2bQuotes: () => req<{ total: number; items: B2BQuote[] }>("/api/v1/coffee/b2b/quotations?limit=100"),
  saveB2BQuote: (payload: object, id?: number) => req<B2BQuote>(
    "/api/v1/coffee/b2b/quotations" + (id ? "/" + id : ""),
    { method: id ? "PUT" : "POST", body: JSON.stringify(payload) }),
  convertB2BQuote: (id: number) => req<B2BQuote>("/api/v1/coffee/b2b/quotations/" + id + "/convert", { method: "POST" }),
  dispatchB2BQuote: (id: number, warehouse_id: number, dispatch_date: string) => req<{ dispatched_count: number; skipped_count: number }>(
    "/api/v1/coffee/b2b/quotations/" + id + "/dispatch", { method: "POST", body: JSON.stringify({ warehouse_id, dispatch_date }) }),
  readB2BDispatch: (id: number) => req<{ dispatch_no: string; dispatch_date: string }>("/api/v1/coffee/b2b/quotations/" + id + "/dispatch"),
  salesOrdersPage,
  warehouses: (entityId?: number, fresh = false) =>
    req<WarehouseDTO[]>(entityId ? `/api/v1/coffee/warehouses?entity_id=${entityId}${fresh ? "&fresh=true" : ""}` : "/api/v1/coffee/warehouses"),
  createWarehouse: (payload: {
    entity_id: number;
    code: string;
    name: string;
    warehouse_type: WarehouseDTO["warehouse_type"];
    is_sellable: boolean;
    note?: string;
  }) => req<WarehouseDTO>("/api/v1/coffee/warehouses", { method: "POST", body: JSON.stringify(payload) }),
  updateWarehouse: (id: number, payload: {
    name: string; warehouse_type: WarehouseDTO["warehouse_type"]; is_sellable: boolean; is_active: boolean; note: string;
  }) => req<WarehouseDTO>(`/api/v1/coffee/warehouses/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),

  items: (entityId?: number, itemType?: string, fresh = false) => {
    const qs = new URLSearchParams();
    if (entityId) qs.set("entity_id", String(entityId));
    if (itemType) qs.set("item_type", itemType);
    if (fresh) qs.set("fresh", "true");
    const q = qs.toString();
    return req<CoffeeItemDTO[]>(q ? `/api/v1/coffee/items?${q}` : "/api/v1/coffee/items");
  },
  bulkItemWarehouse: (data:object) => req<{items:Array<{id:number;logical_warehouse_id:number;updated_at:string}>}>("/api/v1/coffee/items/warehouse/bulk", {method:"POST",body:JSON.stringify(data)}),
  editItem: (id:number, data:object) => req<CoffeeItemDTO>(`/api/v1/coffee/items/${id}`, {method:"PATCH",body:JSON.stringify(data)}),
  deleteItem: (id: number, entityId: number) => req<{ok:boolean}>(`/api/v1/coffee/items/${id}?entity_id=${entityId}`, {method:"DELETE"}),
  createItem: (payload: {
    logical_warehouse_id?: number;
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

  importItems: async (file: File, entityId: number, itemType: string, uom: string, confirm: boolean) => {
    const fd = new FormData();
    fd.append("file",file); fd.append("entity_id",String(entityId)); fd.append("item_type",itemType);
    fd.append("uom_code",uom); fd.append("confirm",String(confirm));
    const url = "/api/v1/coffee/items/import";
    const res = await fetch(url,{method:"POST",credentials:"include",body:fd});
    notifyIfSessionExpired(res.status,url);
    const result = await res.json().catch(() => ({}));
    if(!res.ok) throw new Error(typeof result.message==="string"?result.message:typeof result.detail==="string"?result.detail:`货品导入失败 (${res.status})`);
    return result as {rows:{row:number;barcode:string;name:string;sku:string;status:string;uom_code:string;reason:string}[];counts:Record<string,number>;imported:number};
  },

  importWarehouses: async (file: File, entityId: number, confirm: boolean) => {
    const fd = new FormData();
    fd.append("file",file); fd.append("entity_id",String(entityId)); fd.append("confirm",String(confirm));
    const url = "/api/v1/coffee/warehouses/import";
    const res = await fetch(url,{method:"POST",credentials:"include",body:fd});
    notifyIfSessionExpired(res.status,url);
    const result = await res.json().catch(() => ({}));
    if(!res.ok) throw new Error(typeof result.message==="string"?result.message:typeof result.detail==="string"?result.detail:`仓库导入失败 (${res.status})`);
    return result as {rows:{row:number;code:string;name:string;warehouse_type:string;is_sellable:boolean;note:string;status:string}[];counts:Record<string,number>;imported:number};
  },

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

  stockSummary: (entityId?: number, asOfDate?: string) => {
    const qs = new URLSearchParams();
    if (entityId !== undefined) qs.set("entity_id", String(entityId));
    if (asOfDate) qs.set("as_of_date", asOfDate);
    const q = qs.toString();
    return req<StockSummaryRowDTO[]>(q ? `/api/v1/coffee/stock-summary?${q}` : "/api/v1/coffee/stock-summary");
  },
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

  salesOrders: async (
    entityId?: number,
    dispatchStatus?: string,
    options: { firstPage?: SalesOrderLedgerDTO[]; signal?: AbortSignal } = {},
  ) => {
    const { firstPage = [], signal } = options;
    const orders = new Map(firstPage.map(order => [order.id, order]));
    // Continue after the rows already rendered; reports and exports keep full coverage.
    for (let offset = firstPage.length; ; offset += SALES_ORDERS_PAGE_LIMIT) {
      const page = await salesOrdersPage(entityId, dispatchStatus, offset, SALES_ORDERS_PAGE_LIMIT, signal);
      const previous = orders.size;
      for (const order of page) orders.set(order.id, order);
      if (page.length < SALES_ORDERS_PAGE_LIMIT) return [...orders.values()];
      if (orders.size === previous) throw new Error("销售单分页未更新，请刷新后重试");
    }
  },
  syncSalesFromImports: (entityId?: number) =>
    req<SalesSyncResultDTO>(
      entityId ? `/api/v1/coffee/sales-orders/sync-from-imports?entity_id=${entityId}` : "/api/v1/coffee/sales-orders/sync-from-imports",
      { method: "POST" },
    ),
  reverseSalesDispatch: (orderId: number, reason: string) =>
    req<{
      sales_order_id: number;
      order_no: string;
      reversed_dispatch_no: string;
      restored_qty: string;
      reversed_cogs_cost: string;
      reversed_journal_entry_id: number | null;
      dispatch_status: string;
    }>(`/api/v1/coffee/sales-orders/${orderId}/reverse-dispatch`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
};

export interface SalesSourceFields {
  order: Record<string, string | number | null>;
  lines: Record<number, Record<string, string | number | null>>;
}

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
  actual_outbound_qty: string;
  fifo_unit_cost: string | null;
  fifo_cost_total: string | null;
  packaging_cost_total?: string | null;
  gross_profit: string | null;
  gross_margin: string | null;
  outbound_details: Array<{date: string; movement_no: string; quantity: string; cost_error: boolean; batches: Array<{lot_id: number; receipt_date: string | null; quantity: string; unit_cost: string; cost: string; packaging_unit_cost?: string; packaging_cost?: string}>}>;
  stock_warehouse_id?: number | null;
  stock_warehouse_name?: string | null;
  available_qty?: string | null;
  sellable_total_qty?: string | null;
  warehouse_stock?: Array<{warehouse_id:number; warehouse_name:string; sellable:boolean;
    purchase_in_qty:string; outbound_qty:string; on_hand_qty:string; available_qty:string}>;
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
  source_fields?: Record<string, string | number | null>;
  dispatch_warehouse_id?: number | null;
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
  total_qty: string;
  sku_count: number;
  actual_outbound_qty: string;
  ship_date?: string | null;
  actual_sales_date: string | null;
  fifo_cost_total: string | null;
  packaging_cost_total?: string | null;
  amount_difference: string | null;
  sales_source: string;
  gross_profit: string | null;
  gross_margin: string | null;
  dispatch_status: "pending" | "partial" | "dispatched" | "skipped_cancelled" | "error";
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


export interface PlatformOptionDTO {
  code: string;
  label: string;
}

export interface PurchaseSourceDTO {
  id: number;
  entity_id: number;
  platform_code: string;
  platform_label: string;
  platform_order_no: string;
  order_date: string | null;
  paid_at: string | null;
  payer_party_id: number | null;
  payer_name: string | null;
  supplier_name: string;
  paid_amount: string | null;
  currency_code: string;
  evidence_file_ids: number[];
  note: string;
  receipt_count: number;
  created_at: string;
}

export interface DirectGoodsReceiptLineDTO {
  id: number;
  line_no: number;
  item_id: number;
  sku_code: string;
  item_name: string;
  inventory_type: "finished" | "consumable";
  uom_code: string;
  qty_received: string;
  unit_cost: string;
  line_cost_total: string;
  note: string;
}

export interface FinanceCheckSummaryDTO {
  personal_advance_status: string;
  expense_status: string;
  invoice_status: string;
  purchase_cost_amount?: string | null;
  invoice_amount?: string | null;
  payment_status: string;
  personal_payment_status?: "paid" | "partial" | "unpaid" | "not_required" | "unknown";
  overall_status: "completed" | "partial" | "incomplete";
  pending_confirm_count: number;
  matched_count: number;
  red_offset_exceeded?: boolean;
  red_offset_over_amount?: string | null;
  payment_diagnosis?:
    | "bank_paid"
    | "personal_reimbursed"
    | "pending_confirm"
    | "missing_bank_statement"
    | "possible_combined_payment"
    | "suspected_personal_advance"
    | "unpaid_or_pending";
  payment_diagnosis_note?: string | null;
}

export interface DirectGoodsReceiptDTO {
  id: number;
  receipt_no: string;
  erp_receipt_no: string | null;
  entity_id: number;
  purchase_source_id: number | null;
  platform_code: string;
  platform_label: string;
  platform_order_no: string;
  supplier_name?: string;
  order_date?: string | null;
  warehouse_id: number;
  warehouse_name: string;
  receipt_date: string;
  status: "draft" | "posted" | "reversed";
  total_qty: string;
  item_summary: string;
  inventory_types: string[];
  evidence_file_ids: number[];
  note: string;
  confirmed_by: number | null;
  confirmed_at: string | null;
  reversed_by: number | null;
  reversed_at: string | null;
  reverse_reason: string;
  finance_summary: FinanceCheckSummaryDTO | null;
  lines: DirectGoodsReceiptLineDTO[];
  created_at: string;
}

export interface DirectGoodsReceiptListDTO {
  items: DirectGoodsReceiptDTO[];
  total: number;
  draft_count: number;
  posted_count: number;
  incomplete_finance_count: number;
  missing_invoice_count?: number;
  missing_personal_payment_count?: number;
  unknown_personal_payment_count?: number;
  page: number;
  page_size: number;
}

export interface InventoryBalanceRowDTO {
  entity_id: number;
  warehouse_id: number;
  warehouse_name: string;
  item_id: number;
  sku_code: string;
  item_name: string;
  inventory_type: "finished" | "consumable";
  uom_code: string;
  in_qty: string;
  out_qty: string;
  on_hand_qty: string;
  safety_stock_qty: string;
  below_safety: boolean;
}

export interface InventoryIssueDTO {
  id: number;
  issue_no: string;
  entity_id: number;
  warehouse_id: number;
  warehouse_name: string;
  item_id: number;
  sku_code: string;
  item_name: string;
  inventory_type: string;
  uom_code: string;
  qty: string;
  issue_date: string;
  reason_type: string;
  status: "draft" | "confirmed" | "reversed";
  evidence_file_ids: number[];
  note: string;
  movement_id: number | null;
  total_cost?: string | null;
  confirmed_at: string | null;
  created_at: string;
}

export interface DirectReceiptPackagingRequirementDTO {
  consumable_item_id: number;
  sku_code: string;
  item_name: string;
  warehouse_id: number | null;
  warehouse_name: string;
  uom_code: string;
  required_qty: string;
  available_on_date: string;
  total_on_hand: string;
  shortage_qty: string;
  date_mismatch: boolean;
  warehouse_unassigned: boolean;
  finished_skus: string[];
}

export interface DirectReceiptPackagingDTO {
  receipt_id: number;
  receipt_no: string;
  receipt_date: string;
  status: string;
  ready_to_confirm: boolean;
  total_packaging_cost?: string;
  requirements: DirectReceiptPackagingRequirementDTO[];
  linked_issues: InventoryIssueDTO[];
}

export interface FinanceLinkRecordDTO {
  id: number;
  link_kind: "personal_advance" | "operating_expense" | "invoice" | "bank_tx";
  target_id: number;
  doc_no: string;
  doc_date: string | null;
  party_name: string;
  amount: string;
  linked_amount: string | null;
  live_status: string;
  live_status_label: string;
  match_mode: string;
  match_basis: string;
  status: "active" | "pending_confirm" | "released";
  extra_info: Record<string, unknown>;
  created_at: string;
}

export interface FinanceReconciliationDetailDTO {
  purchase_source_id: number;
  summary: FinanceCheckSummaryDTO;
  links: FinanceLinkRecordDTO[];
}

export interface FinanceCandidateDTO {
  link_kind: "personal_advance" | "operating_expense" | "invoice" | "bank_tx";
  target_id: number;
  doc_no: string;
  doc_date: string | null;
  party_name: string;
  amount: string;
  live_status: string;
  live_status_label: string;
  memo: string;
}

export type PackagingReceipt = Pick<DirectGoodsReceiptDTO, "id"|"receipt_no"|"erp_receipt_no"|"receipt_date"|"warehouse_name"|"total_qty">;

export const coffeeReceiptApi = {
  packagingReceipts: (entityId:number, page:number, signal:AbortSignal) =>
    req<{total:number;items:PackagingReceipt[]}>(`/api/v1/coffee/packaging-receipts?entity_id=${entityId}&page=${page}`, {signal}),
  platforms: () => req<PlatformOptionDTO[]>("/api/v1/coffee/platforms"),
  purchaseSource: (id: number) => req<PurchaseSourceDTO>(`/api/v1/coffee/purchase-sources/${id}`),
  listDirectReceipts: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") qs.set(k, String(v));
    });
    const q = qs.toString();
    return req<DirectGoodsReceiptListDTO>(q ? `/api/v1/coffee/direct-goods-receipts?${q}` : "/api/v1/coffee/direct-goods-receipts");
  },
  getDirectReceipt: (id: number) => req<DirectGoodsReceiptDTO>(`/api/v1/coffee/direct-goods-receipts/${id}`),
  getDirectReceiptPackaging: (id: number, packagingWarehouseId?: number) => {
    const qs = packagingWarehouseId ? `?packaging_warehouse_id=${packagingWarehouseId}` : "";
    return req<DirectReceiptPackagingDTO>(`/api/v1/coffee/direct-goods-receipts/${id}/packaging${qs}`);
  },
  createDirectReceipt: (payload: unknown) =>
    req<DirectGoodsReceiptDTO>("/api/v1/coffee/direct-goods-receipts", { method: "POST", body: JSON.stringify(payload) }),
  updateDirectReceipt: (id: number, payload: unknown) =>
    req<DirectGoodsReceiptDTO>(`/api/v1/coffee/direct-goods-receipts/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  correctPostedConsumableReceipt: (id: number, payload: unknown) =>
    req<DirectGoodsReceiptDTO>(`/api/v1/coffee/direct-goods-receipts/${id}/correct-consumable`, { method: "POST", body: JSON.stringify(payload) }),
  splitDirectReceipt: (id: number, lines: {line_id: number; qty: string; expected_qty: string}[]) =>
    req<DirectGoodsReceiptDTO[]>(`/api/v1/coffee/direct-goods-receipts/${id}/split`, { method: "POST", body: JSON.stringify({ lines }) }),
  confirmDirectReceipt: (id: number, packagingWarehouseId?: number) =>
    req<DirectGoodsReceiptDTO>(`/api/v1/coffee/direct-goods-receipts/${id}/confirm`, {
      method: "POST", body: JSON.stringify({ packaging_warehouse_id: packagingWarehouseId }),
    }),
  reverseDirectReceipt: (id: number, reason: string) =>
    req<DirectGoodsReceiptDTO>(`/api/v1/coffee/direct-goods-receipts/${id}/reverse`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  returnFinishedReceiptsToDraft: (receiptIds: number[], reason: string) =>
    req<DirectGoodsReceiptDTO[]>("/api/v1/coffee/direct-goods-receipts/return-to-draft-batch", {
      method: "POST", body: JSON.stringify({ receipt_ids: receiptIds, reason }),
    }),
  inventoryBalances: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") qs.set(k, String(v));
    });
    const q = qs.toString();
    return req<InventoryBalanceRowDTO[]>(q ? `/api/v1/coffee/inventory/balances?${q}` : "/api/v1/coffee/inventory/balances");
  },
  inventoryActivity: (entityId: number) =>
    req<InventoryActivityDTO[]>(`/api/v1/coffee/inventory/activity?entity_id=${entityId}`),
  inventoryMovements: (params: Record<string, string | number | undefined>) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") qs.set(k, String(v));
    });
    const q = qs.toString();
    return req<InventoryMovementDTO[]>(q ? `/api/v1/coffee/inventory/movements?${q}` : "/api/v1/coffee/inventory/movements");
  },
  inventoryIssues: (entityId?: number, inventoryType?: string) => {
    const qs = new URLSearchParams();
    if (entityId) qs.set("entity_id", String(entityId));
    if (inventoryType) qs.set("inventory_type", inventoryType);
    const q = qs.toString();
    return req<InventoryIssueDTO[]>(q ? `/api/v1/coffee/inventory/issues?${q}` : "/api/v1/coffee/inventory/issues");
  },
  createInventoryIssue: (payload: unknown) =>
    req<InventoryIssueDTO>("/api/v1/coffee/inventory/issues", { method: "POST", body: JSON.stringify(payload) }),
  confirmInventoryIssue: (id: number) =>
    req<InventoryIssueDTO>(`/api/v1/coffee/inventory/issues/${id}/confirm`, { method: "POST" }),
  correctQuantity: (sourceId: number, receiptId: number, line: DirectGoodsReceiptLineDTO, qty: string) =>
    req<DirectGoodsReceiptDTO>(`/api/v1/coffee/purchase-sources/${sourceId}/correct-quantity`, {
      method: "POST", body: JSON.stringify({ receipt_id: receiptId, line_id: line.id, expected_qty: line.qty_received, expected_amount: line.line_cost_total, qty }),
    }),
  correctPurchaseCost: (
    sourceId: number,
    expectedPurchaseAmount: string,
    expectedInvoiceAmount: string,
    lineOverrides?: { line_id: number; amount: string }[],
  ) =>
    req<FinanceReconciliationDetailDTO>(`/api/v1/coffee/purchase-sources/${sourceId}/correct-cost`, {
      method: "POST",
      body: JSON.stringify({
        expected_purchase_amount: expectedPurchaseAmount,
        expected_invoice_amount: expectedInvoiceAmount,
        ...(lineOverrides ? { line_overrides: lineOverrides } : {}),
      }),
    }),
  getFinanceReconciliation: (sourceId: number) =>
    req<FinanceReconciliationDetailDTO>(`/api/v1/coffee/purchase-sources/${sourceId}/finance-reconciliation`),
  refreshFinanceReconciliation: (sourceId: number) =>
    req<FinanceReconciliationDetailDTO>(`/api/v1/coffee/purchase-sources/${sourceId}/finance-reconciliation/refresh`, {
      method: "POST",
    }),
  searchFinanceCandidates: (sourceId: number, kind: string, keyword: string) => {
    const qs = new URLSearchParams({ kind, keyword });
    return req<FinanceCandidateDTO[]>(`/api/v1/coffee/purchase-sources/${sourceId}/finance-candidates?${qs.toString()}`);
  },
  linkFinanceRecord: (sourceId: number, payload: unknown) =>
    req<FinanceLinkRecordDTO>(`/api/v1/coffee/purchase-sources/${sourceId}/finance-links`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  releaseFinanceLink: (sourceId: number, linkId: number, reason: string) =>
    req<{ ok: boolean }>(`/api/v1/coffee/purchase-sources/${sourceId}/finance-links/${linkId}/release`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
};


export interface ErpReceiptImportPreviewItemDTO {
  erp_receipt_no: string;
  system_receipt_no: string;
  receipt_date: string;
  platform_code: string;
  platform_order_no: string;
  supplier_name: string;
  line_count: number;
  total_qty: string;
  total_amount: string;
  status: "new" | "duplicate";
  receipt_type: string;
}

export interface ErpReceiptImportResultDTO {
  dry_run: boolean;
  total_rows: number;
  receipt_count: number;
  new_count: number;
  duplicate_count: number;
  created: number;
  confirmed: number;
  items: ErpReceiptImportPreviewItemDTO[];
}

const receiptOriginals = new WeakMap<File, Map<string, Promise<number>>>();
export async function importErpGoodsReceipts(params: {
  entity_id: number;
  warehouse_id: number;
  packaging_warehouse_id?: number;
  dry_run: boolean;
  auto_confirm: boolean;
  item_type?: "finished" | "consumable";
  file: File;
}): Promise<ErpReceiptImportResultDTO> {
  const { l1Api } = await import("./l1");
  const kind = params.item_type === "consumable" ? "purchase_inbound_consumable" : "purchase_inbound_finished";
  const key = String(params.entity_id) + ":" + kind;
  let uploads = receiptOriginals.get(params.file);
  if (!uploads) { uploads = new Map(); receiptOriginals.set(params.file, uploads); }
  let upload = uploads.get(key);
  if (!upload) {
    const cache = uploads;
    upload = l1Api.uploadEvidence(params.file, kind, false, true, undefined, params.entity_id)
      .then(result => {
        if (result.file.storage_backend !== "r2") throw new Error("原件未存入 R2");
        return result.file.id;
      }).catch(error => { cache.delete(key); throw error; });
    uploads.set(key, upload);
  }
  const originalId = await upload;
  const fd = new FormData();
  fd.append("entity_id", String(params.entity_id));
  fd.append("warehouse_id", String(params.warehouse_id));
  if (params.packaging_warehouse_id) fd.append("packaging_warehouse_id", String(params.packaging_warehouse_id));
  fd.append("dry_run", String(params.dry_run));
  fd.append("auto_confirm", String(params.auto_confirm));
  const processUrl = "/api/v1/coffee/direct-goods-receipts/process-original/" + originalId;
  const res = await fetch(processUrl, {
    method: "POST", credentials: "include", body: fd,
  });
  notifyIfSessionExpired(res.status, processUrl);
  const result = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(typeof result.message === "string" ? result.message : typeof result.detail === "string" ? result.detail : `采购加工失败 (${res.status})`);
  return result as ErpReceiptImportResultDTO;
}
