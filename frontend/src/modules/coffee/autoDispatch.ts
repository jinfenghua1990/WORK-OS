export type AutoDispatchStrategy = "ship_time" | "random";

export interface SalesDispatchShortageSummaryDTO {
  sku_code: string;
  item_name: string;
  skipped_order_count: number;
  needed_qty: string;
  available_qty: string;
  short_qty: string;
  has_date_mismatch: boolean;
}

export interface SalesDispatchBatchResultDTO {
  dispatched_count: number;
  skipped_count: number;
  skipped_insufficient_count?: number;
  skipped_order_ids?: number[];
  shortage_summary?: SalesDispatchShortageSummaryDTO[];
  dispatch_mode?: string;
  random_seed_used?: number | null;
  gl_skipped_closed_orders?: number;
  remaining_pending_count?: number;
  next_cursor_date?: string | null;
  next_cursor_ship_time?: string | null;
  next_cursor_id?: number | null;
}

export const AUTO_DISPATCH_BATCH_SIZE = 200;
export const AUTO_DISPATCH_MAX_BATCHES = 100;

const QTY_SCALE = 10000;

function toScaledQty(value: string | number | null | undefined): number {
  const num = Number(value ?? 0);
  if (!Number.isFinite(num) || num <= 0) return 0;
  return Math.round(num * QTY_SCALE);
}

function formatScaledQty(scaled: number): string {
  const clamped = Math.max(0, Math.round(scaled));
  const fixed = (clamped / QTY_SCALE).toFixed(4);
  return fixed.replace(/\.?0+$/, "") || "0";
}

export function mergeShortageSummaries(
  accumulated: SalesDispatchShortageSummaryDTO[],
  incoming: SalesDispatchShortageSummaryDTO[] | undefined,
): SalesDispatchShortageSummaryDTO[] {
  if (!incoming || incoming.length === 0) return accumulated;
  const map = new Map<
    string,
    {
      sku_code: string;
      item_name: string;
      skipped_order_count: number;
      needed_scaled: number;
      available_scaled: number;
      short_scaled: number;
      has_date_mismatch: boolean;
    }
  >();

  for (const row of accumulated) {
    map.set(row.sku_code, {
      sku_code: row.sku_code,
      item_name: row.item_name,
      skipped_order_count: row.skipped_order_count,
      needed_scaled: toScaledQty(row.needed_qty),
      available_scaled: toScaledQty(row.available_qty),
      short_scaled: toScaledQty(row.short_qty),
      has_date_mismatch: row.has_date_mismatch,
    });
  }

  for (const row of incoming) {
    const nextNeeded = toScaledQty(row.needed_qty);
    const nextAvail = toScaledQty(row.available_qty);
    const nextShort = toScaledQty(row.short_qty);
    const prev = map.get(row.sku_code);
    if (!prev) {
      map.set(row.sku_code, {
        sku_code: row.sku_code,
        item_name: row.item_name,
        skipped_order_count: row.skipped_order_count,
        needed_scaled: nextNeeded,
        available_scaled: nextAvail,
        short_scaled: nextShort,
        has_date_mismatch: row.has_date_mismatch,
      });
      continue;
    }
    const mergedNeeded = prev.needed_scaled + nextNeeded;
    const mergedMismatch = prev.has_date_mismatch || row.has_date_mismatch;
    const mergedShort = mergedMismatch
      ? Math.min(mergedNeeded, prev.short_scaled + nextShort)
      : Math.max(0, mergedNeeded - nextAvail);
    map.set(row.sku_code, {
      sku_code: row.sku_code,
      item_name: prev.item_name || row.item_name,
      skipped_order_count: prev.skipped_order_count + row.skipped_order_count,
      needed_scaled: mergedNeeded,
      available_scaled: nextAvail,
      short_scaled: mergedShort,
      has_date_mismatch: mergedMismatch,
    });
  }

  return Array.from(map.values())
    .sort((a, b) => {
      if (b.short_scaled !== a.short_scaled) return b.short_scaled - a.short_scaled;
      if (b.skipped_order_count !== a.skipped_order_count) return b.skipped_order_count - a.skipped_order_count;
      return a.sku_code.localeCompare(b.sku_code);
    })
    .map((entry) => ({
      sku_code: entry.sku_code,
      item_name: entry.item_name,
      skipped_order_count: entry.skipped_order_count,
      needed_qty: formatScaledQty(entry.needed_scaled),
      available_qty: formatScaledQty(entry.available_scaled),
      short_qty: formatScaledQty(entry.short_scaled),
      has_date_mismatch: entry.has_date_mismatch,
    }));
}

export function normalizeRandomOrderLimit(value: number | null | undefined): number | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  const floored = Math.floor(value);
  return floored >= 1 ? floored : null;
}

export function buildAutoDispatchPayload(params: {
  entityId: number;
  warehouseId: number;
  strategy: AutoDispatchStrategy;
  batchSize?: number;
  cursorDate?: string | null;
  cursorShipTime?: string | null;
  cursorId?: number | null;
  randomSeed?: number;
  excludeOrderIds?: number[];
  remainingQuota?: number | null;
}): Record<string, unknown> {
  const maxOrders = params.batchSize ?? AUTO_DISPATCH_BATCH_SIZE;
  const base: Record<string, unknown> = {
    entity_id: params.entityId,
    warehouse_id: params.warehouseId,
    sales_order_ids: [],
    allow_negative: false,
    use_order_quantity: true,
    dispatch_mode: params.strategy,
    max_orders: maxOrders,
  };
  if (params.strategy === "ship_time") {
    if (params.cursorShipTime && params.cursorId !== undefined && params.cursorId !== null) {
      base.after_ship_time = params.cursorShipTime;
      base.after_order_id = params.cursorId;
      if (params.cursorDate) {
        base.after_order_date = params.cursorDate;
      }
    }
    return base;
  }
  if (params.randomSeed !== undefined) {
    base.random_seed = params.randomSeed;
  }
  if (params.excludeOrderIds && params.excludeOrderIds.length > 0) {
    base.exclude_order_ids = params.excludeOrderIds;
  }
  if (params.remainingQuota !== undefined && params.remainingQuota !== null) {
    base.target_dispatch_count = Math.max(1, Math.floor(params.remainingQuota));
  }
  return base;
}

export function formatAutoDispatchSummary(params: {
  strategy: AutoDispatchStrategy;
  dispatched: number;
  skipped: number;
  skippedInsufficient: number;
  glSkippedClosed: number;
  stoppedEarly: boolean;
  shortageSkuCount?: number;
}): string {
  const closedHint =
    params.glSkippedClosed > 0
      ? `（其中 ${params.glSkippedClosed} 单归属已关账期间，仅扣减库存未自动制证，请在财务模块复核差额）`
      : "";
  const skuHint =
    params.shortageSkuCount && params.shortageSkuCount > 0
      ? `，涉及 ${params.shortageSkuCount} 个缺货 SKU`
      : "";
  const otherSkipped = Math.max(0, params.skipped - params.skippedInsufficient);
  const skipPart =
    params.skipped > 0
      ? params.skippedInsufficient > 0
        ? `，跳过 ${params.skipped} 单（库存不足/不可出库 ${params.skippedInsufficient} 单${otherSkipped > 0 ? `，其余状态跳过 ${otherSkipped} 单` : ""}）`
        : `，跳过 ${params.skipped} 单`
      : "，跳过 0 单";
  if (params.strategy === "random") {
    return params.stoppedEarly
      ? `已停止后续批次：随机出库已完成 ${params.dispatched} 单${skipPart}${skuHint}${closedHint}`
      : `随机出库完成：已出库 ${params.dispatched} 单${skipPart}${skuHint}${closedHint}`;
  }
  return params.stoppedEarly
    ? `已停止后续批次：按系统发货时间已出库 ${params.dispatched} 单${skipPart}${skuHint}${closedHint}`
    : `按系统发货时间自动出库完成：已出库 ${params.dispatched} 单${skipPart}${skuHint}${closedHint}`;
}

export function formatAutoDispatchEmptyError(params: {
  strategy: AutoDispatchStrategy;
  skipped: number;
  skippedInsufficient: number;
}): string {
  if (params.skipped > 0) {
    return `未成功出库任何订单：共扫描跳过 ${params.skipped} 单（其中库存不足/入库日期晚于出库日等不可出库 ${params.skippedInsufficient} 单），已保留原待出库状态。`;
  }
  return params.strategy === "random"
    ? "当前主体没有可出库的待出库订单。"
    : "未扣减库存。请核对订单出库状态、实际出库数量及已有出库记录。";
}
