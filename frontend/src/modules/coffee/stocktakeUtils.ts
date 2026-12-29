export interface StocktakeLineLike {
  id?: number;
  item_id: number;
  sku_code?: string | null;
  item_name?: string | null;
  book_qty: string;
  actual_qty: string;
  diff_qty: string;
  unit_cost: string;
  diff_cost: string;
  reason?: string;
}

export interface StocktakeLike {
  id: number;
  stocktake_no: string;
  entity_id: number;
  warehouse_id: number;
  warehouse_name?: string | null;
  stocktake_date: string;
  status: string;
  journal_entry_id: number | null;
  note: string;
  lines: StocktakeLineLike[];
}

export interface DraftStocktakeLine {
  key: string;
  item_id: number;
  sku_code: string;
  item_name: string;
  item_type: string;
  uom_code: string;
  reference_qty: string;
  actual_qty: string;
  reason: string;
}

export interface StocktakePayload {
  entity_id: number;
  warehouse_id: number;
  stocktake_date: string;
  note: string;
  lines: Array<{ item_id: number; actual_qty: string; reason: string }>;
}

export interface StocktakeQuery {
  entityId?: number;
  warehouseId?: number;
  sku?: string;
  itemType?: "finished" | "consumable";
}

export interface StocktakeSummary {
  lineCount: number;
  gainLineCount: number;
  lossLineCount: number;
  gainQty: number;
  lossQty: number;
  diffCostTotal: number;
  diffSummary: string;
}

export type QtyValidation = { ok: true; value: string } | { ok: false; error: string };

function parseNumber(value: string | number | null | undefined): number | null {
  if (value == null) return null;
  if (typeof value === "number") return Number.isFinite(value) ? value : null;
  const text = String(value).trim();
  if (!text || !/^[+-]?(?:\d+\.?\d*|\.\d+)$/.test(text)) return null;
  const num = Number(text);
  return Number.isFinite(num) ? num : null;
}

function roundQty(value: number, decimals = 6): number {
  if (!Number.isFinite(value)) return 0;
  const factor = 10 ** decimals;
  const sign = value < 0 ? -1 : 1;
  const rounded = (sign * Math.round((Math.abs(value) + Number.EPSILON) * factor)) / factor;
  return Object.is(rounded, -0) ? 0 : rounded;
}

/** 去掉数量末尾多余的 0，并将 -0 归一为 0 */
export function formatQty(value: string | number | null | undefined): string {
  const num = parseNumber(value);
  if (num == null) return "0";
  if (num === 0) return "0";
  const rounded = roundQty(num, 6);
  const text = String(rounded);
  if (!text.includes(".")) return text;
  return text.replace(/\.?0+$/, "") || "0";
}

export function formatSignedQty(value: string | number | null | undefined): string {
  const num = parseNumber(value) ?? 0;
  const text = formatQty(num);
  return num > 0 ? `+${text}` : text;
}

export function formatMoney(value: string | number | null | undefined): string {
  const num = parseNumber(value);
  if (num == null) return "—";
  const rounded = roundQty(num, 2);
  const abs = Math.abs(rounded).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return rounded < 0 ? `-¥${abs}` : `¥${abs}`;
}

export function countDecimalPlaces(value: string): number {
  const text = value.trim();
  const dot = text.indexOf(".");
  if (dot < 0) return 0;
  return text.slice(dot + 1).replace(/0+$/, "").length;
}

/** 实盘数量：非负数字，且不超过货品计量单位小数位 */
export function validateQty(raw: string, decimalPlaces = 4): QtyValidation {
  const text = (raw ?? "").trim();
  if (!text) return { ok: false, error: "请填写实盘数量" };
  if (!/^\d+(?:\.\d+)?$/.test(text)) return { ok: false, error: "实盘数量须为非负数字" };
  const normalized = formatQty(text);
  if (countDecimalPlaces(normalized) > decimalPlaces) {
    return { ok: false, error: decimalPlaces === 0 ? "该货品计量单位为整数，不能填写小数" : `实盘数量最多保留 ${decimalPlaces} 位小数` };
  }
  return { ok: true, value: normalized };
}

/** 实时预览预计差异（实盘 - 当前参考结存），仅作参考，最终以盘点日账面为准 */
export function previewDiff(
  actualRaw: string,
  referenceQty: string | number | null | undefined,
  decimalPlaces = 4,
): string | null {
  const checked = validateQty(actualRaw, decimalPlaces);
  if (!checked.ok) return null;
  const actual = Number(checked.value);
  const reference = parseNumber(referenceQty) ?? 0;
  return formatQty(roundQty(actual - reference, Math.max(decimalPlaces, 6)));
}

export function findDuplicateItemIds(lines: Array<{ item_id: number }>): number[] {
  const seen = new Set<number>();
  const duplicates = new Set<number>();
  for (const line of lines) {
    if (seen.has(line.item_id)) duplicates.add(line.item_id);
    seen.add(line.item_id);
  }
  return [...duplicates];
}

export function validateDraftLines(
  lines: DraftStocktakeLine[],
  decimalsByItemId: Record<number, number> = {},
): string[] {
  const errors: string[] = [];
  if (!lines.length) {
    errors.push("请至少添加一个盘点货品");
    return errors;
  }
  const duplicates = new Set(findDuplicateItemIds(lines));
  const reportedDuplicate = new Set<number>();
  for (const line of lines) {
    const label = line.sku_code || line.item_name || `货品 #${line.item_id}`;
    if (duplicates.has(line.item_id) && !reportedDuplicate.has(line.item_id)) {
      reportedDuplicate.add(line.item_id);
      errors.push(`货品 ${label} 重复添加，同一货品只能盘点一次`);
    }
    const checked = validateQty(line.actual_qty, decimalsByItemId[line.item_id] ?? 4);
    if (!checked.ok) errors.push(`${label}：${checked.error}`);
  }
  return errors;
}

export function buildStocktakePayload(input: {
  entityId?: number | null;
  warehouseId?: number | null;
  stocktakeDate?: string;
  note?: string;
  lines: Array<{ item_id: number; sku_code?: string; actual_qty: string; reason?: string }>;
  decimalsByItemId?: Record<number, number>;
}): StocktakePayload {
  if (!input.entityId) throw new Error("请选择经营主体");
  if (!input.warehouseId) throw new Error("请选择盘点仓库");
  const date = (input.stocktakeDate ?? "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error("请选择正确的盘点日期");
  if (!input.lines.length) throw new Error("请至少添加一个盘点货品");
  if (findDuplicateItemIds(input.lines).length > 0) throw new Error("同一货品只能盘点一次");

  const decimalsByItemId = input.decimalsByItemId ?? {};
  const lines = input.lines.map((line) => {
    const label = line.sku_code || `货品 #${line.item_id}`;
    const checked = validateQty(line.actual_qty, decimalsByItemId[line.item_id] ?? 4);
    if (!checked.ok) throw new Error(`${label}：${checked.error}`);
    return {
      item_id: line.item_id,
      actual_qty: checked.value,
      reason: (line.reason ?? "").trim(),
    };
  });

  return {
    entity_id: input.entityId,
    warehouse_id: input.warehouseId,
    stocktake_date: date,
    note: (input.note ?? "").trim(),
    lines,
  };
}

export function summarizeStocktake(lines: StocktakeLineLike[]): StocktakeSummary {
  let gainLineCount = 0;
  let lossLineCount = 0;
  let gainQty = 0;
  let lossQty = 0;
  let diffCostTotal = 0;
  for (const line of lines) {
    const diff = parseNumber(line.diff_qty) ?? 0;
    if (diff > 0) {
      gainLineCount++;
      gainQty += diff;
    } else if (diff < 0) {
      lossLineCount++;
      lossQty += Math.abs(diff);
    }
    diffCostTotal += parseNumber(line.diff_cost) ?? 0;
  }
  gainQty = roundQty(gainQty, 6);
  lossQty = roundQty(lossQty, 6);
  diffCostTotal = roundQty(diffCostTotal, 4);
  return {
    lineCount: lines.length,
    gainLineCount,
    lossLineCount,
    gainQty,
    lossQty,
    diffCostTotal,
    diffSummary: `+${formatQty(gainQty)} / -${formatQty(lossQty)}`,
  };
}

export const STOCKTAKE_GAIN_LOSS_RULE =
  "盘盈仅校正库存数量（零成本入账、不动库存商品科目、不生成总账凭证）；盘亏按 FIFO 核减库存并生成盘亏凭证。";

/** 确认过账弹窗的提示文案：按明细是否含盘亏/盘盈动态生成 */
export function stocktakeConfirmNotice(lines: StocktakeLineLike[]): string {
  const summary = summarizeStocktake(lines);
  const parts: string[] = [];
  if (summary.gainLineCount > 0) {
    parts.push("本次盘盈仅校正数量（零成本），确认后增加库存批次与盘盈流水，不生成总账凭证");
  }
  if (summary.lossLineCount > 0) {
    parts.push("本次盘亏将按 FIFO 扣减库存、生成盘亏流水并生成盘亏凭证（库存科目 1405/1403 ↔ 管理费用 5602）");
  }
  if (!parts.length) {
    return "本次无盘盈盘亏差异，确认后仅将盘点单标记为已确认，不产生库存流水与总账凭证。";
  }
  return `${parts.join("；")}。系统会校验会计期间未关账且盘点后账面库存未发生变动。`;
}

function positiveInt(raw: string | null): number | undefined {
  if (!raw) return undefined;
  const n = Number(raw);
  return Number.isInteger(n) && n > 0 ? n : undefined;
}

/** 解析盘点页 URL query（如 ?warehouse_id=1&sku=2020240528006） */
export function parseStocktakeQuery(search: string): StocktakeQuery {
  const qs = new URLSearchParams((search ?? "").replace(/^\?/, ""));
  const itemTypeRaw = qs.get("item_type") || qs.get("type");
  return {
    entityId: positiveInt(qs.get("entity_id")),
    warehouseId: positiveInt(qs.get("warehouse_id")),
    sku: (qs.get("sku") || "").trim() || undefined,
    itemType: itemTypeRaw === "finished" || itemTypeRaw === "consumable" ? itemTypeRaw : undefined,
  };
}

export function buildStocktakeLink(params: {
  entityId?: number | null;
  warehouseId?: number | null;
  sku?: string;
  itemType?: string;
}): string {
  const qs = new URLSearchParams();
  if (params.entityId) qs.set("entity_id", String(params.entityId));
  if (params.warehouseId) qs.set("warehouse_id", String(params.warehouseId));
  if (params.sku) qs.set("sku", params.sku);
  if (params.itemType) qs.set("item_type", params.itemType);
  const query = qs.toString();
  return query ? `/coffee/inventory/stocktakes?${query}` : "/coffee/inventory/stocktakes";
}

export function todayDate(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

export function filterStocktakes<T extends StocktakeLike>(
  list: T[],
  filters: { entityId?: number; status?: string; keyword?: string },
): T[] {
  const keyword = (filters.keyword ?? "").trim().toLowerCase();
  return list.filter((st) => {
    if (filters.entityId && st.entity_id !== filters.entityId) return false;
    if (filters.status && filters.status !== "all" && st.status !== filters.status) return false;
    if (!keyword) return true;
    const haystack = [
      st.stocktake_no,
      st.note,
      st.warehouse_name ?? "",
      ...st.lines.flatMap((line) => [line.sku_code ?? "", line.item_name ?? "", line.reason ?? ""]),
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(keyword);
  });
}
