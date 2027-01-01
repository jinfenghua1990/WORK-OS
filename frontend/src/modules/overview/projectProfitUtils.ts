// Exact BigInt currency-grouped aggregation and safe CSV export for ProjectProfitPage.
// Strictly preserves per-currency isolation and excludes unbooked projects from GL sums.

export type ProjectProfitRow = {
  id: number;
  name: string;
  project_no: string;
  status?: string;
  entity_id?: number;
  entity_name: string | null;
  starts_on: string | null;
  ends_on?: string | null;
  budget_currency?: string;
  contract_income?: string | null;
  actual_expense?: string | null;
  accounting_currency: string | null;
  accounting_line_count: number;
  accounting_revenue: string | null;
  accounting_expense: string | null;
  accounting_profit: string | null;
};

export type CurrencyProfitSummary = {
  currency: string;
  bookedCount: number;
  revenueUnits: bigint;
  expenseUnits: bigint;
  profitUnits: bigint;
  revenue: string;
  expense: string;
  profit: string;
  marginPct: string | null;
};

export function toUnits4(value: string | null | undefined): bigint {
  const raw = String(value ?? "").trim();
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

export function computeMarginPct(profitUnits: bigint, revenueUnits: bigint): string | null {
  if (revenueUnits <= 0n) return null;
  // Scaled by 10000 for 2 decimal places (basis points) with half-up rounding
  const negative = profitUnits < 0n;
  const absProfit = negative ? -profitUnits : profitUnits;
  const scaled = (absProfit * 10000n + revenueUnits / 2n) / revenueUnits;
  const whole = scaled / 100n;
  const dec = (scaled % 100n).toString().padStart(2, "0");
  return `${negative && scaled > 0n ? "-" : ""}${whole}.${dec}%`;
}

export function rowMarginPct(row: ProjectProfitRow): string | null {
  if (!row.accounting_line_count || row.accounting_revenue == null || row.accounting_profit == null) {
    return null;
  }
  return computeMarginPct(toUnits4(row.accounting_profit), toUnits4(row.accounting_revenue));
}

export function summarizeProjectProfits(rows: ProjectProfitRow[]): {
  totalCount: number;
  bookedCount: number;
  unbookedCount: number;
  byCurrency: CurrencyProfitSummary[];
} {
  const map = new Map<
    string,
    { bookedCount: number; revenueUnits: bigint; expenseUnits: bigint; profitUnits: bigint }
  >();
  let bookedCount = 0;

  for (const row of rows) {
    if (!row.accounting_line_count || row.accounting_profit == null) continue;
    bookedCount += 1;
    const currency = row.accounting_currency || row.budget_currency || "CNY";
    const acc = map.get(currency) ?? {
      bookedCount: 0,
      revenueUnits: 0n,
      expenseUnits: 0n,
      profitUnits: 0n,
    };
    acc.bookedCount += 1;
    acc.revenueUnits += toUnits4(row.accounting_revenue);
    acc.expenseUnits += toUnits4(row.accounting_expense);
    acc.profitUnits += toUnits4(row.accounting_profit);
    map.set(currency, acc);
  }

  const byCurrency = [...map.entries()]
    .sort(([a], [b]) => a.localeCompare(b, "zh-CN"))
    .map(([currency, acc]) => ({
      currency,
      bookedCount: acc.bookedCount,
      revenueUnits: acc.revenueUnits,
      expenseUnits: acc.expenseUnits,
      profitUnits: acc.profitUnits,
      revenue: formatUnits2(acc.revenueUnits),
      expense: formatUnits2(acc.expenseUnits),
      profit: formatUnits2(acc.profitUnits),
      marginPct: computeMarginPct(acc.profitUnits, acc.revenueUnits),
    }));

  return {
    totalCount: rows.length,
    bookedCount,
    unbookedCount: rows.length - bookedCount,
    byCurrency,
  };
}

function escapeCsvCell(value: unknown): string {
  const raw = String(value ?? "");
  const safe = /^[\s]*[=+\-@]/.test(raw) ? `'${raw}` : raw;
  return `"${safe.replace(/"/g, '""')}"`;
}

export function buildProjectProfitCsv(rows: ProjectProfitRow[]): string {
  const header = [
    "项目编号",
    "会务项目",
    "经营主体",
    "开始日期",
    "总账币种",
    "已入账收入",
    "已入账费用",
    "已过账损益",
    "利润率",
    "损益分录数",
  ];
  const plain = (value: string | null, booked: boolean) =>
    booked && value != null ? formatUnits2(toUnits4(value)).replace(/,/g, "") : "未入账";

  const lines = rows.map((row) => {
    const booked = row.accounting_line_count > 0 && row.accounting_profit != null;
    return [
      row.project_no,
      row.name,
      row.entity_name ?? "",
      row.starts_on ?? "",
      booked ? row.accounting_currency ?? row.budget_currency ?? "CNY" : "",
      plain(row.accounting_revenue, booked),
      plain(row.accounting_expense, booked),
      plain(row.accounting_profit, booked),
      rowMarginPct(row) ?? "—",
      row.accounting_line_count,
    ];
  });
  return [header, ...lines].map((r) => r.map(escapeCsvCell).join(",")).join("\r\n");
}
