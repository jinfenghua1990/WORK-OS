// Exact 4-decimal BigInt helpers, filtering, summary aggregation, and CSV export
// for conference/exhibition investor funding cashflow details.

export type CashflowAccount = {
  code: string;
  name: string;
};

export type InvestorSummaryRow = {
  funding_id: number;
  investor_name: string;
  investor_party_id: number | null;
  investor_party_name: string | null;
  share_note: string;
  note: string;
  committed_amount: string;
  arrival_status: "unmatched" | "partial" | "full" | "excess" | "needs_review" | string;
  finance_state: string;
  verified_inflow: string;
  verified_outstanding: string;
  manual_receipt_amount: string;
  principal_return_planned: string;
  principal_return_verified: string;
  remaining_principal: string;
  profit_distribution_planned: string;
  profit_distribution_verified: string;
  verified_outflow: string;
  verified_net_cash: string;
  payout_pending_count: number;
  inflow_count: number;
  manual_receipt_count: number;
  outflow_count: number;
  editable: boolean;
  committed_share_pct?: string | null;
  verified_share_pct?: string | null;
  reference_expense_share?: string | null;
  reference_verified_paid_share?: string | null;
  reference_project_fund_expense_share?: string | null;
};

export type PooledExpenseSummary = {
  currency: string;
  expense_count: number;
  expense_total: string;
  project_fund_expense_total: string;
  company_expense_total: string;
  employee_expense_total: string;
  other_expense_total: string;
  verified_cash_paid_total: string;
  project_fund_verified_paid: string;
  self_paid_total: string;
  unpaid_total: string;
  unlinked_outflow_payments: string;
  total_verified_spend: string;
  verified_operating_inflow: string;
  total_pool_verified_inflow: string;
  total_pool_net_cash: string;
  pool_remaining_after_project_fund_expenses: string;
  pool_remaining_after_all_verified_expenses: string;
  project_total_cash_balance: string;
  expense_to_funding_ratio_pct: string | null;
  paid_to_funding_ratio_pct: string | null;
};

export type PooledExpenseCategoryRow = {
  category: string;
  count: number;
  total_amount: string;
  project_fund_amount: string;
  company_amount: string;
  employee_amount: string;
  other_amount: string;
  verified_paid_amount: string;
  self_paid_amount: string;
  unpaid_amount: string;
  share_of_expense_pct: string | null;
  share_of_funding_pct: string | null;
};

export type PooledExpenseItem = {
  expense_id: number;
  incurred_on: string;
  category: string;
  description: string;
  payer_type: string;
  payer_user_name: string | null;
  contract_id: number | null;
  contract_no: string | null;
  contract_name: string | null;
  session_id: number | null;
  amount: string;
  project_fund_amount: string;
  paid_amount: string;
  self_paid_amount: string;
  unpaid_amount: string;
  finance_state: string;
  reference_state: string;
  invoice_nos: string[];
  bank_references: string[];
  note: string;
};

export type InvestorCashflowEntry = {
  entry_key: string;
  funding_id: number;
  investor_name: string;
  investor_party_id: number | null;
  investor_party_name: string | null;
  payout_id: number | null;
  finance_link_id: number | null;
  direction: "in" | "out";
  category: "funding_inflow" | "manual_receipt" | "principal_return" | "profit_distribution" | string;
  category_label: string;
  occurred_on: string | null;
  planned_on: string | null;
  tx_date: string | null;
  currency: string;
  inflow_amount: string;
  outflow_amount: string;
  planned_amount?: string;
  verified_inflow_delta: string;
  verified_outflow_delta: string;
  state: "verified" | "unmatched" | "invalid" | "cancelled" | "manual_unverified" | string;
  state_label: string;
  counts_in_balance: boolean;
  bank_tx_id: number | null;
  bank_reference: string | null;
  bank_account_name: string | null;
  counterparty: string | null;
  accounts: CashflowAccount[];
  journal_entry_id: number | null;
  journal_entry_no: string | null;
  journal_period_ym: string | null;
  preview_kind: "funding" | "payout" | null;
  preview_target_id: number | null;
  note: string;
  investor_running_principal: string;
  investor_running_net_cash: string;
  project_running_net_cash: string;
};

export type InvestorCashflowResponse = {
  project: {
    id: number;
    project_no: string;
    name: string;
    entity_id: number;
    status: string;
    currency: string;
  };
  filter_funding_id: number | null;
  totals: {
    investor_count: number;
    committed_amount: string;
    verified_inflow: string;
    verified_outstanding: string;
    manual_receipt_amount: string;
    principal_return_planned: string;
    principal_return_verified: string;
    remaining_principal: string;
    profit_distribution_planned: string;
    profit_distribution_verified: string;
    verified_outflow: string;
    planned_pending_outflow: string;
    verified_net_cash: string;
    accounting_currency: string | null;
    accounting_profit: string | null;
    profit_limit: string | null;
    unallocated_profit_limit: string | null;
    entry_count: number;
    verified_entry_count: number;
    pending_entry_count: number;
    review_entry_count: number;
    manual_entry_count: number;
  };
  issues: string[];
  investors: InvestorSummaryRow[];
  entries: InvestorCashflowEntry[];
  expense_usage?: {
    summary: PooledExpenseSummary;
    by_category: PooledExpenseCategoryRow[];
    items: PooledExpenseItem[];
  };
};

export type CashflowFilter = {
  fundingId?: number | null;
  direction?: "all" | "in" | "out";
  category?: "all" | "funding_inflow" | "principal_return" | "profit_distribution" | "manual_receipt";
  stateScope?: "active" | "verified" | "pending" | "review" | "all";
  dateFrom?: string;
  dateTo?: string;
  keyword?: string;
};

export function toUnits4(value: unknown): bigint {
  const raw = String(value ?? "0").trim();
  if (!raw || !/^-?\d+(\.\d+)?$/.test(raw)) return 0n;
  const negative = raw.startsWith("-");
  const clean = negative ? raw.slice(1) : raw;
  const [whole = "0", frac = ""] = clean.split(".");
  const padded = (frac + "00000").slice(0, 5);
  let units = BigInt(whole || "0") * 10000n + BigInt(padded.slice(0, 4));
  if (Number(padded[4] ?? "0") >= 5) units += 1n;
  return negative ? -units : units;
}

export function formatUnits2(units: bigint): string {
  const negative = units < 0n;
  const abs = negative ? -units : units;
  const cents = (abs + 50n) / 100n;
  const whole = (cents / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const dec = (cents % 100n).toString().padStart(2, "0");
  return `${negative ? "-" : ""}${whole}.${dec}`;
}

export function formatMoney2(value: unknown, currency?: string): string {
  if (value === null || value === undefined || value === "") return "—";
  const formatted = formatUnits2(toUnits4(value));
  return currency ? `${currency} ${formatted}` : formatted;
}

export function filterCashflowEntries(
  entries: InvestorCashflowEntry[],
  filter: CashflowFilter,
): InvestorCashflowEntry[] {
  const q = (filter.keyword ?? "").trim().toLowerCase();
  const stateScope = filter.stateScope ?? "active";
  return entries.filter((entry) => {
    if (filter.fundingId != null && entry.funding_id !== filter.fundingId) return false;
    if (filter.direction && filter.direction !== "all" && entry.direction !== filter.direction) return false;
    if (filter.category && filter.category !== "all" && entry.category !== filter.category) return false;

    if (stateScope === "active" && entry.state === "cancelled") return false;
    if (stateScope === "verified" && entry.state !== "verified") return false;
    if (stateScope === "pending" && entry.state !== "unmatched") return false;
    if (stateScope === "review" && entry.state !== "invalid") return false;

    const d = entry.occurred_on ?? "";
    if (filter.dateFrom && (!d || d < filter.dateFrom)) return false;
    if (filter.dateTo && (!d || d > filter.dateTo)) return false;

    if (q) {
      const accountText = (entry.accounts ?? []).map((a) => `${a.code} ${a.name}`).join(" ");
      const haystack = [
        entry.investor_name,
        entry.investor_party_name ?? "",
        entry.category_label,
        entry.state_label,
        entry.bank_reference ?? "",
        entry.bank_account_name ?? "",
        entry.counterparty ?? "",
        entry.journal_entry_no ?? "",
        accountText,
        entry.note ?? "",
      ]
        .join(" ")
        .toLowerCase();
      if (!haystack.includes(q)) return false;
    }
    return true;
  });
}

export function summarizeFilteredEntries(entries: InvestorCashflowEntry[]) {
  let verifiedIn = 0n;
  let verifiedOut = 0n;
  let pendingPlannedOut = 0n;
  let manualIn = 0n;
  let verifiedCount = 0;
  let nonVerifiedCount = 0;

  for (const e of entries) {
    if (e.counts_in_balance && e.state === "verified") {
      verifiedIn += toUnits4(e.verified_inflow_delta);
      verifiedOut += toUnits4(e.verified_outflow_delta);
      verifiedCount += 1;
    } else {
      if (e.state !== "cancelled") nonVerifiedCount += 1;
      if (e.state === "unmatched" && e.direction === "out") {
        pendingPlannedOut += toUnits4(e.outflow_amount);
      } else if (e.state === "manual_unverified" && e.direction === "in") {
        manualIn += toUnits4(e.inflow_amount);
      }
    }
  }

  return {
    verifiedInUnits: verifiedIn,
    verifiedOutUnits: verifiedOut,
    verifiedNetUnits: verifiedIn - verifiedOut,
    pendingPlannedOutUnits: pendingPlannedOut,
    manualInUnits: manualIn,
    verifiedIn: formatUnits2(verifiedIn),
    verifiedOut: formatUnits2(verifiedOut),
    verifiedNet: formatUnits2(verifiedIn - verifiedOut),
    pendingPlannedOut: formatUnits2(pendingPlannedOut),
    manualIn: formatUnits2(manualIn),
    verifiedCount,
    nonVerifiedCount,
  };
}

function escapeCsvCell(value: unknown): string {
  const raw = String(value ?? "");
  const safe = /^[\s]*[=+\-@]/.test(raw) ? `'${raw}` : raw;
  return `"${safe.replace(/"/g, '""')}"`;
}

export function buildInvestorCashflowCsv(
  projectNo: string,
  projectName: string,
  entries: InvestorCashflowEntry[],
): string {
  const header = [
    "项目编号",
    "项目名称",
    "日期",
    "投资人",
    "绑定往来单位",
    "收支方向",
    "款项性质",
    "流入金额",
    "流出金额",
    "计入已核对余额",
    "该投资人未退本金余额",
    "该投资人净留存资金",
    "项目合作净留存余额",
    "核对状态",
    "收付银行账户",
    "银行流水号",
    "对方户名",
    "入账会计科目",
    "记账凭证号",
    "协议依据 / 备注",
  ];
  const rows = entries.map((e) => [
    projectNo,
    projectName,
    e.occurred_on ?? "",
    e.investor_name,
    e.investor_party_name ?? "",
    e.direction === "in" ? "流入" : "流出",
    e.category_label,
    e.direction === "in" ? formatUnits2(toUnits4(e.inflow_amount)).replace(/,/g, "") : "0.00",
    e.direction === "out" ? formatUnits2(toUnits4(e.outflow_amount)).replace(/,/g, "") : "0.00",
    e.counts_in_balance ? "是" : "否",
    formatUnits2(toUnits4(e.investor_running_principal)).replace(/,/g, ""),
    formatUnits2(toUnits4(e.investor_running_net_cash)).replace(/,/g, ""),
    formatUnits2(toUnits4(e.project_running_net_cash)).replace(/,/g, ""),
    e.state_label,
    e.bank_account_name ?? "",
    e.bank_reference ?? "",
    e.counterparty ?? "",
    (e.accounts ?? []).map((a) => `${a.code} ${a.name}`).join(" / "),
    e.journal_entry_no ?? "",
    e.note ?? "",
  ]);
  return [header, ...rows].map((r) => r.map(escapeCsvCell).join(",")).join("\r\n");
}

const ARRIVAL_LABELS: Record<string, string> = {
  full: "足额到账",
  partial: "部分到账",
  unmatched: "待核对到账",
  excess: "超认缴到账",
  needs_review: "来源需复核",
  verified: "银行已核对",
};

export function buildInvestorSummaryCsv(
  projectNo: string,
  projectName: string,
  currency: string,
  investors: InvestorSummaryRow[],
): string {
  const header = [
    "项目编号",
    "项目名称",
    "币种",
    "投资人",
    "绑定往来单位",
    "到账状态",
    "认缴金额",
    "银行已核对流入",
    "实到出资占比(%)",
    "按占比参考对应费用(仅参考)",
    "未到账认缴",
    "历史手工到账（非核对）",
    "计划退回本金",
    "已核对退回本金",
    "尚未退回本金余额",
    "约定利润分配",
    "已核对利润分配",
    "已核对总流出",
    "净留存资金",
    "待核对付款计划数",
    "协议及分配约定",
    "备注",
  ];
  const plain = (v: unknown) => formatUnits2(toUnits4(v)).replace(/,/g, "");
  const rows = investors.map((r) => [
    projectNo,
    projectName,
    currency,
    r.investor_name,
    r.investor_party_name ?? "",
    ARRIVAL_LABELS[r.arrival_status] ?? r.arrival_status,
    plain(r.committed_amount),
    plain(r.verified_inflow),
    r.verified_share_pct ?? "",
    r.reference_expense_share != null ? plain(r.reference_expense_share) : "",
    plain(r.verified_outstanding),
    plain(r.manual_receipt_amount),
    plain(r.principal_return_planned),
    plain(r.principal_return_verified),
    plain(r.remaining_principal),
    plain(r.profit_distribution_planned),
    plain(r.profit_distribution_verified),
    plain(r.verified_outflow),
    plain(r.verified_net_cash),
    r.payout_pending_count,
    r.share_note ?? "",
    r.note ?? "",
  ]);
  return [header, ...rows].map((r) => r.map(escapeCsvCell).join(",")).join("\r\n");
}

export type PooledExpenseFilter = {
  payerType?: "all" | "project_fund" | "company" | "employee" | "mixed" | "other";
  category?: string | null;
  dateFrom?: string;
  dateTo?: string;
  keyword?: string;
};

export function filterPooledExpenses(
  items: PooledExpenseItem[],
  filter: PooledExpenseFilter,
): PooledExpenseItem[] {
  const q = (filter.keyword ?? "").trim().toLowerCase();
  return items.filter((item) => {
    if (filter.payerType && filter.payerType !== "all") {
      if (filter.payerType === "project_fund") {
        if (item.payer_type !== "project_fund" && toUnits4(item.project_fund_amount) <= 0n) return false;
      } else if (item.payer_type !== filter.payerType) {
        return false;
      }
    }
    if (filter.category && item.category !== filter.category) return false;
    if (filter.dateFrom && (!item.incurred_on || item.incurred_on < filter.dateFrom)) return false;
    if (filter.dateTo && (!item.incurred_on || item.incurred_on > filter.dateTo)) return false;
    if (q) {
      const hay = [
        item.description,
        item.category,
        item.contract_no ?? "",
        item.contract_name ?? "",
        item.payer_user_name ?? "",
        item.note ?? "",
        ...(item.invoice_nos ?? []),
        ...(item.bank_references ?? []),
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

const PAYER_TYPE_LABELS: Record<string, string> = {
  project_fund: "项目资金支付",
  company: "公司支付",
  employee: "个人垫付",
  mixed: "混合分摊",
  other: "其他",
};

export function buildPooledExpenseCsv(
  projectNo: string,
  projectName: string,
  currency: string,
  items: PooledExpenseItem[],
  categoryLabelOf: (code: string) => string,
): string {
  const header = [
    "项目编号",
    "项目名称",
    "币种",
    "发生日期",
    "费用类别",
    "费用用途说明",
    "资金来源",
    "垫付人",
    "关联合同",
    "登记费用总额",
    "其中项目资金承担",
    "已核对支付/报销",
    "个人承担(不报销)",
    "待付/待报销",
    "关联发票号",
    "银行/报销流水号",
    "备注",
  ];
  const plain = (v: unknown) => formatUnits2(toUnits4(v)).replace(/,/g, "");
  const rows = items.map((item) => [
    projectNo,
    projectName,
    currency,
    item.incurred_on,
    categoryLabelOf(item.category),
    item.description,
    PAYER_TYPE_LABELS[item.payer_type] ?? item.payer_type,
    item.payer_user_name ?? "",
    item.contract_no ?? "",
    plain(item.amount),
    plain(item.project_fund_amount),
    plain(item.paid_amount),
    plain(item.self_paid_amount),
    plain(item.unpaid_amount),
    (item.invoice_nos ?? []).join(" / "),
    (item.bank_references ?? []).join(" / "),
    item.note ?? "",
  ]);
  return [header, ...rows].map((r) => r.map(escapeCsvCell).join(",")).join("\r\n");
}
