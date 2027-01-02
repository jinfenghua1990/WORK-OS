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

function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Build a self-contained, XSS-safe, offline A4 printable HTML statement for
 * multi-investor (or single-investor) funding & pooled expense reconciliation.
 * Reference expense shares are explicitly labeled informational only.
 */
export function buildInvestorStatementHtml(params: {
  data: InvestorCashflowResponse;
  selectedInvestorId: number | null;
  categoryLabelOf: (code: string) => string;
  generatedAt?: string;
}): string {
  const { data, selectedInvestorId, categoryLabelOf } = params;
  const generatedAt = params.generatedAt ?? new Date().toLocaleString("zh-CN", { hour12: false });
  const currency = data.project.currency || "CNY";
  const scopedInvestor =
    selectedInvestorId !== null
      ? data.investors.find((i) => i.funding_id === selectedInvestorId) ?? null
      : null;
  const investors = scopedInvestor ? [scopedInvestor] : data.investors;
  const entries = scopedInvestor
    ? data.entries.filter((e) => e.funding_id === scopedInvestor.funding_id && e.state !== "cancelled")
    : data.entries.filter((e) => e.state !== "cancelled");
  const usage = data.expense_usage;
  const title = scopedInvestor
    ? `${data.project.project_no} ${data.project.name} · 投资人资金与投入费用对账单（${scopedInvestor.investor_name}）`
    : `${data.project.project_no} ${data.project.name} · 多投资人合作资金与投入费用对账单`;

  const money = (v: unknown) => escapeHtml(formatMoney2(v, currency));
  const num2 = (v: unknown) => escapeHtml(formatUnits2(toUnits4(v)));

  const investorRowsHtml = investors
    .map(
      (r) => `<tr>
        <td>${escapeHtml(r.investor_name)}${r.investor_party_name ? `<div class="sub">${escapeHtml(r.investor_party_name)}</div>` : ""}</td>
        <td>${escapeHtml(ARRIVAL_LABELS[r.arrival_status] ?? r.arrival_status)}</td>
        <td class="num">${num2(r.committed_amount)}</td>
        <td class="num pos">${num2(r.verified_inflow)}</td>
        <td class="num">${r.verified_share_pct ? `${escapeHtml(r.verified_share_pct)}%` : "—"}</td>
        <td class="num">${r.reference_expense_share != null ? num2(r.reference_expense_share) : "—"}</td>
        <td class="num">${num2(r.principal_return_verified)}</td>
        <td class="num">${num2(r.profit_distribution_verified)}</td>
        <td class="num">${num2(r.remaining_principal)}</td>
        <td class="num strong">${num2(r.verified_net_cash)}</td>
      </tr>`,
    )
    .join("\n");

  const categoryRowsHtml = (usage?.by_category ?? [])
    .map(
      (c) => `<tr>
        <td>${escapeHtml(categoryLabelOf(c.category))}</td>
        <td class="num">${c.count}</td>
        <td class="num">${num2(c.total_amount)}</td>
        <td class="num">${num2(c.project_fund_amount)}</td>
        <td class="num">${num2(c.verified_paid_amount)}</td>
        <td class="num">${num2(c.unpaid_amount)}</td>
        <td class="num">${c.share_of_expense_pct ? `${escapeHtml(c.share_of_expense_pct)}%` : "—"}</td>
        <td class="num">${c.share_of_funding_pct ? `${escapeHtml(c.share_of_funding_pct)}%` : "—"}</td>
      </tr>`,
    )
    .join("\n");

  const expenseRowsHtml = (usage?.items ?? [])
    .map(
      (item) => `<tr>
        <td>${escapeHtml(item.incurred_on)}</td>
        <td>${escapeHtml(categoryLabelOf(item.category))}</td>
        <td>${escapeHtml(item.description)}${item.note ? `<div class="sub">${escapeHtml(item.note)}</div>` : ""}</td>
        <td>${escapeHtml(PAYER_TYPE_LABELS[item.payer_type] ?? item.payer_type)}${item.payer_user_name ? ` · ${escapeHtml(item.payer_user_name)}` : ""}</td>
        <td class="num">${num2(item.amount)}</td>
        <td class="num">${num2(item.project_fund_amount)}</td>
        <td class="num">${num2(item.paid_amount)}</td>
        <td class="num">${num2(item.unpaid_amount)}</td>
        <td>${escapeHtml((item.invoice_nos ?? []).join(" / ") || "—")}</td>
      </tr>`,
    )
    .join("\n");

  const entryRowsHtml = entries
    .map(
      (e) => `<tr>
        <td>${escapeHtml(e.occurred_on ?? "—")}</td>
        <td>${escapeHtml(e.investor_name)}</td>
        <td>${e.direction === "in" ? "流入" : "流出"} · ${escapeHtml(e.category_label)}</td>
        <td class="num ${e.direction === "in" ? "pos" : "neg"}">${e.direction === "in" ? `+${num2(e.inflow_amount)}` : `-${num2(e.outflow_amount)}`}</td>
        <td>${escapeHtml(e.state_label)}${e.counts_in_balance ? "" : "（未计余额）"}</td>
        <td>${escapeHtml([e.bank_account_name, e.bank_reference].filter(Boolean).join(" / ") || "—")}</td>
        <td>${escapeHtml(e.journal_entry_no ?? "—")}</td>
        <td>${escapeHtml(e.note ?? "")}</td>
      </tr>`,
    )
    .join("\n");

  const summary = usage?.summary;
  const kpiCards = [
    ["认缴出资总额", money(scopedInvestor ? scopedInvestor.committed_amount : data.totals.committed_amount)],
    ["银行已核对实缴", money(scopedInvestor ? scopedInvestor.verified_inflow : data.totals.verified_inflow)],
    ["项目登记费用总额", money(summary?.expense_total ?? "0")],
    ["其中项目资金池承担", money(summary?.project_fund_expense_total ?? "0")],
    ["项目资金池已付费用", money(summary?.project_fund_verified_paid ?? "0")],
    ["资金池扣除实付后余款", money(summary?.pool_remaining_after_project_fund_expenses ?? data.totals.verified_net_cash)],
  ];

  return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <title>${escapeHtml(title)}</title>
  <style>
    @page { size: A4; margin: 14mm; }
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 20px; color: #0f172a; background: #fff;
      font-family: "PingFang SC", "Microsoft YaHei", "Helvetica Neue", Arial, sans-serif;
      font-size: 12px; line-height: 1.5;
    }
    .toolbar { display: flex; justify-content: flex-end; gap: 8px; margin-bottom: 14px; }
    .toolbar button {
      padding: 6px 14px; border: 1px solid #cbd5e1; border-radius: 6px;
      background: #1d4ed8; color: #fff; font-size: 12px; cursor: pointer;
    }
    .toolbar button.secondary { background: #fff; color: #334155; }
    h1 { font-size: 18px; margin: 0 0 6px; }
    h2 { font-size: 14px; margin: 18px 0 8px; padding-left: 8px; border-left: 3px solid #1d4ed8; }
    .meta { color: #475569; font-size: 12px; margin-bottom: 12px; display: flex; flex-wrap: wrap; gap: 14px; }
    .notice {
      background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px;
      padding: 8px 12px; color: #334155; font-size: 11px; margin-bottom: 14px;
    }
    .kpis { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin-bottom: 14px; }
    .kpi { border: 1px solid #e2e8f0; border-radius: 6px; padding: 8px 10px; }
    .kpi-label { font-size: 11px; color: #64748b; }
    .kpi-val { font-size: 15px; font-weight: 700; margin-top: 2px; font-variant-numeric: tabular-nums; }
    table { width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 11px; }
    th, td { border: 1px solid #cbd5e1; padding: 5px 7px; text-align: left; vertical-align: top; }
    th { background: #f1f5f9; font-weight: 600; color: #1e293b; }
    .num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
    .pos { color: #047857; }
    .neg { color: #b91c1c; }
    .strong { font-weight: 700; }
    .sub { color: #64748b; font-size: 10px; margin-top: 2px; }
    .empty { color: #64748b; text-align: center; padding: 12px; }
    .sign { display: grid; grid-template-columns: repeat(3, 1fr); gap: 20px; margin-top: 26px; page-break-inside: avoid; }
    .sign-box { border-top: 1px solid #64748b; padding-top: 6px; font-size: 11px; color: #334155; }
    @media print {
      body { padding: 0; }
      .no-print { display: none !important; }
    }
  </style>
</head>
<body>
  <div class="toolbar no-print">
    <button onclick="window.print()">打印 / 另存为 PDF</button>
    <button class="secondary" onclick="window.close()">关闭</button>
  </div>
  <h1>${escapeHtml(title)}</h1>
  <div class="meta">
    <span>项目编号：${escapeHtml(data.project.project_no)}</span>
    <span>项目名称：${escapeHtml(data.project.name)}</span>
    <span>对账范围：${scopedInvestor ? `单个投资人（${escapeHtml(scopedInvestor.investor_name)}）` : `全部投资人（${data.investors.length} 位）`}</span>
    <span>币种：${escapeHtml(currency)}</span>
    <span>生成时间：${escapeHtml(generatedAt)}</span>
  </div>
  <div class="notice">
    口径说明：投资人出资、退本与分红均与项目经营收入/费用严格隔离；「按实缴占比参考对应费用」仅按实缴出资比例辅助测算，不构成自动分配或法定结算依据，最终结算以双方书面确认及财务入账凭证为准。
  </div>
  <div class="kpis">
    ${kpiCards.map(([label, val]) => `<div class="kpi"><div class="kpi-label">${escapeHtml(label)}</div><div class="kpi-val">${val}</div></div>`).join("")}
  </div>

  <h2>一、投资人资金收支与出资占比汇总</h2>
  <table>
    <thead>
      <tr>
        <th>投资人 / 合作方</th>
        <th>到账状态</th>
        <th class="num">认缴金额</th>
        <th class="num">已核对实缴</th>
        <th class="num">实缴占比</th>
        <th class="num">参考对应费用(仅参考)</th>
        <th class="num">已退本金</th>
        <th class="num">已分红</th>
        <th class="num">未退本金</th>
        <th class="num">净留存资金</th>
      </tr>
    </thead>
    <tbody>
      ${investorRowsHtml || `<tr><td colspan="10" class="empty">暂无投资人合作资金记录</td></tr>`}
    </tbody>
  </table>

  <h2>二、项目投入费用分类汇总</h2>
  <table>
    <thead>
      <tr>
        <th>费用类别</th>
        <th class="num">笔数</th>
        <th class="num">登记总额</th>
        <th class="num">项目资金承担</th>
        <th class="num">已核对支付</th>
        <th class="num">待付/待报销</th>
        <th class="num">占费用比</th>
        <th class="num">占实缴资金比</th>
      </tr>
    </thead>
    <tbody>
      ${categoryRowsHtml || `<tr><td colspan="8" class="empty">本项目暂无已登记费用</td></tr>`}
    </tbody>
  </table>

  <h2>三、项目投入费用逐笔明细</h2>
  <table>
    <thead>
      <tr>
        <th>发生日期</th>
        <th>类别</th>
        <th>用途说明</th>
        <th>资金来源</th>
        <th class="num">费用总额</th>
        <th class="num">项目资金承担</th>
        <th class="num">已核对支付</th>
        <th class="num">待付余额</th>
        <th>关联发票</th>
      </tr>
    </thead>
    <tbody>
      ${expenseRowsHtml || `<tr><td colspan="9" class="empty">本项目暂无费用明细</td></tr>`}
    </tbody>
  </table>

  <h2>四、投资人资金收支核验流水明细</h2>
  <table>
    <thead>
      <tr>
        <th>日期</th>
        <th>投资人</th>
        <th>方向与性质</th>
        <th class="num">金额</th>
        <th>核对状态</th>
        <th>银行账户 / 流水号</th>
        <th>记账凭证号</th>
        <th>备注</th>
      </tr>
    </thead>
    <tbody>
      ${entryRowsHtml || `<tr><td colspan="8" class="empty">暂无资金收支明细</td></tr>`}
    </tbody>
  </table>

  <div class="sign">
    <div class="sign-box">项目负责人签字 / 日期：</div>
    <div class="sign-box">财务核对签字 / 日期：</div>
    <div class="sign-box">投资人确认签章 / 日期：</div>
  </div>
</body>
</html>`;
}
