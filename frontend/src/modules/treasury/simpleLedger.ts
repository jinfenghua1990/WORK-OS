export function ledgerStatus(journalId: number | null | undefined, postedHistory: number | undefined, claim: string) {
  if (claim === "pending_approval") return "待审核";
  if (journalId || postedHistory) return "已关联凭证";
  if (claim === "claimed_suspense") return "待补分类";
  if (claim === "claimed_transfer") return "已处理转账";
  if (claim === "claimed_subledger") return "已核对往来";
  return claim === "unclaimed" ? "待处理" : "已分类";
}

export function cashFlowTotals(rows: Array<{direction: "in" | "out"; currency_code: string; total_amount: string}>) {
  const totals = new Map<string, {income: number; expense: number}>();
  for (const row of rows) {
    const value = totals.get(row.currency_code) ?? {income: 0, expense: 0};
    if (row.direction === "in") value.income += Number(row.total_amount);
    else value.expense += Number(row.total_amount);
    totals.set(row.currency_code, value);
  }
  return Array.from(totals, ([currency, value]) => ({
    currency, ...value, net: value.income - value.expense,
  }));
}

export function uniqueHistoricalAccount<T extends {id:number;code:string}>(
  hints: Array<{subjects: Record<string,string>}>,
  accounts: T[]
) {
  const codes = new Set(hints.flatMap(h => Object.keys(h.subjects)));
  const candidates = accounts.filter(a => codes.has(a.code) && !/^(1001|1002|1012)/.test(a.code));
  return candidates.length === 1 ? candidates[0] : undefined;
}
