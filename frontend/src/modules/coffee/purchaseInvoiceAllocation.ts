export type AllocatableOrder = {
  sourceId: number;
  orderNo: string;
  remaining: number;
};

export type AllocatableInvoice = {
  id: number;
  invoice_no: string;
  coffee_available_amount?: string;
};

export type ClaimEntry<O extends AllocatableOrder = AllocatableOrder> = {
  order: O;
  amount: string;
  cents: number;
};

export type ClaimPair<
  O extends AllocatableOrder = AllocatableOrder,
  I extends AllocatableInvoice = AllocatableInvoice,
> = {
  order: O;
  invoice: I;
  cents: number;
  amount: string;
};

export type RepriceableLine = {
  id: number;
  amountCents: number;
};

export function centsOf(n: number): number {
  return Math.round(n * 100);
}

/** 把多张所选发票的可关联余额合计，按采购单顺序逐单封顶“剩余可关联”自动填入。 */
export function distributeInvoiceBudget(
  invoices: AllocatableInvoice[],
  orders: AllocatableOrder[],
): Record<number, string> {
  let left = invoices.reduce((sum, inv) => sum + Math.max(0, centsOf(Number(inv.coffee_available_amount ?? 0))), 0);
  const nextAmounts: Record<number, string> = {};
  for (const order of orders) {
    if (left <= 0) break;
    const remain = Math.max(0, centsOf(order.remaining));
    if (remain <= 0) continue;
    const give = Math.min(remain, left);
    nextAmounts[order.sourceId] = (give / 100).toFixed(2);
    left -= give;
  }
  return nextAmounts;
}

/** 按所选发票可关联余额全额分配（如采购150、发票155，自动将155全额填入使发票余额归零）。 */
export function distributeFullInvoiceBudget(
  invoices: AllocatableInvoice[],
  orders: AllocatableOrder[],
): Record<number, string> {
  const totalBudget = invoices.reduce((sum, inv) => sum + Math.max(0, centsOf(Number(inv.coffee_available_amount ?? 0))), 0);
  if (totalBudget <= 0 || orders.length === 0) return {};
  const nextAmounts = distributeInvoiceBudget(invoices, orders);
  const allocated = Object.values(nextAmounts).reduce((sum, v) => sum + centsOf(Number(v)), 0);
  const leftover = totalBudget - allocated;
  if (leftover > 0) {
    const targetOrder = orders[orders.length - 1];
    const prev = centsOf(Number(nextAmounts[targetOrder.sourceId] ?? 0));
    nextAmounts[targetOrder.sourceId] = ((prev + leftover) / 100).toFixed(2);
  }
  return nextAmounts;
}

/** 按采购单与所选发票顺序执行双指针瀑布分摊，生成精确到分的 (采购单, 发票, 金额) 关联明细。 */
export function buildInvoiceClaimPairs<O extends AllocatableOrder, I extends AllocatableInvoice>(
  entries: ClaimEntry<O>[],
  invoices: I[],
): ClaimPair<O, I>[] {
  const pairs: ClaimPair<O, I>[] = [];
  const invQueue = invoices
    .map((invoice) => ({
      invoice,
      left: Math.max(0, centsOf(Number(invoice.coffee_available_amount ?? 0))),
    }))
    .filter((item) => item.left > 0);

  let invIdx = 0;
  for (const entry of entries) {
    let need = Math.max(0, entry.cents);
    while (need > 0 && invIdx < invQueue.length) {
      const slot = invQueue[invIdx];
      if (slot.left <= 0) {
        invIdx += 1;
        continue;
      }
      const take = Math.min(need, slot.left);
      pairs.push({
        order: entry.order,
        invoice: slot.invoice,
        cents: take,
        amount: (take / 100).toFixed(2),
      });
      need -= take;
      slot.left -= take;
      if (slot.left <= 0) {
        invIdx += 1;
      }
    }
  }
  return pairs;
}

/** 采购成本同步修正默认勾选策略：发票总额 > 原采购额默认勾选；发票总额 < 原采购额默认不勾选（防误把部分到票当降价）。 */
export function defaultRepriceChecked(oldCostCents: number, afterLinkedCents: number): boolean {
  return afterLinkedCents > oldCostCents;
}

/** 多明细行按原金额比例精确分摊至分（零成本行保持 0，合计严格等于 targetCents）。 */
export function allocateProportionalLineCents(
  lines: RepriceableLine[],
  targetCents: number,
): Record<number, number> {
  const out: Record<number, number> = {};
  if (lines.length === 0 || targetCents <= 0) return out;
  const total = lines.reduce((sum, ln) => sum + Math.max(0, ln.amountCents), 0);
  if (total <= 0) {
    // Fallback if all lines are 0: assign to first line so user can still adjust manually.
    lines.forEach((ln, idx) => {
      out[ln.id] = idx === 0 ? targetCents : 0;
    });
    return out;
  }
  let cumulative = 0;
  let previous = 0;
  for (const ln of lines) {
    cumulative += Math.max(0, ln.amountCents);
    const allocated = Math.round((targetCents * cumulative) / total);
    out[ln.id] = allocated - previous;
    previous = allocated;
  }
  return out;
}

/** 校验多明细行手工分摊金额：每行非负且精确到分，合计必须精确等于 targetCents。 */
export function validateManualLineOverrides(
  lines: { id: number }[],
  rawMap: Record<number, string>,
  targetCents: number,
): { valid: boolean; sumCents: number; diffCents: number; error: string; parsed: { line_id: number; amount: string }[] } {
  const parsed: { line_id: number; amount: string }[] = [];
  let sumCents = 0;
  for (const ln of lines) {
    const raw = (rawMap[ln.id] ?? "").trim();
    if (!raw || !/^\d+(\.\d{1,2})?$/.test(raw)) {
      return { valid: false, sumCents, diffCents: targetCents - sumCents, error: "每行分摊金额须为非负数并精确到分", parsed: [] };
    }
    const cents = centsOf(Number(raw));
    sumCents += cents;
    parsed.push({ line_id: ln.id, amount: (cents / 100).toFixed(2) });
  }
  const diffCents = targetCents - sumCents;
  if (diffCents !== 0) {
    const absText = (Math.abs(diffCents) / 100).toFixed(2);
    return {
      valid: false,
      sumCents,
      diffCents,
      error: diffCents > 0 ? `明细手工分摊合计尚差 ¥${absText}` : `明细手工分摊合计超出 ¥${absText}`,
      parsed: [],
    };
  }
  return { valid: true, sumCents, diffCents: 0, error: "", parsed };
}

/** 统一余额视觉状态判断：等于 0 返回 "zero"（大绿），不等于 0 返回 "nonzero"（标红）。 */
export function balanceVisualState(balanceCents: number): "zero" | "nonzero" {
  return balanceCents === 0 ? "zero" : "nonzero";
}

export type ClaimBalanceOrder = {
  purchaseCostCents: number;
  linkedInvoiceCents: number;
  allocatedCents: number;
  repriced: boolean;
};

export type ClaimBalanceSummary = {
  remainingInvoiceCents: number;
  /** 所有采购单关联后差额合计（已勾选按发票修正的单据差额视为 0）。 */
  orderDiffCents: number;
  /** 仅当发票余额为 0 且所有采购单关联后差额均为 0 时，才允许显示大绿“已全额匹配”。 */
  isFullyMatched: boolean;
};

/** 汇总本次关联后的发票余额与采购单未对齐差额，避免仅凭发票余额为 0 误报“已全额匹配”。 */
export function summarizeClaimBalance(
  orders: ClaimBalanceOrder[],
  availableCents: number,
  totalCents: number,
): ClaimBalanceSummary {
  const remainingInvoiceCents = availableCents - totalCents;
  let orderDiffCents = 0;
  let hasUnmatchedOrder = false;
  for (const order of orders) {
    if (order.repriced) continue;
    const orderDiff = order.linkedInvoiceCents + order.allocatedCents - order.purchaseCostCents;
    orderDiffCents += orderDiff;
    if (orderDiff !== 0) hasUnmatchedOrder = true;
  }
  return {
    remainingInvoiceCents,
    orderDiffCents,
    isFullyMatched: remainingInvoiceCents === 0 && !hasUnmatchedOrder && totalCents > 0,
  };
}
