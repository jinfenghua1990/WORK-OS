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
