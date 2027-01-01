export interface InvoiceSummaryInput {
  direction?: unknown;
  currency_code?: unknown;
  net?: unknown;
  tax?: unknown;
  total?: unknown;
}

export interface InvoiceCurrencyTotal {
  currency: string;
  count: number;
  netCents: bigint;
  taxCents: bigint;
  totalCents: bigint;
}

export interface ProjectInvoiceSummary {
  input: InvoiceCurrencyTotal[];
  output: InvoiceCurrencyTotal[];
  allCurrencies: string[];
  hasBothDirections: boolean;
}

export function toCents(value: unknown): bigint {
  if (value === null || value === undefined || value === "") return 0n;
  const raw = String(value).trim().replace(/,/g, "");
  if (!raw) return 0n;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(raw);
  if (!match) return 0n;
  const sign = match[1] === "-" ? -1n : 1n;
  const whole = BigInt(match[2]);
  const fracRaw = match[3] ?? "";
  const padded = fracRaw.padEnd(3, "0");
  const cents = BigInt(padded.slice(0, 2));
  const roundDigit = Number(padded[2] ?? "0");
  const extra = roundDigit >= 5 ? 1n : 0n;
  return sign * (whole * 100n + cents + extra);
}

export function formatCents(cents: bigint): string {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  const whole = (abs / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const frac = (abs % 100n).toString().padStart(2, "0");
  return `${negative ? "-" : ""}${whole}.${frac}`;
}

function summarizeBucket(rows: InvoiceSummaryInput[]): InvoiceCurrencyTotal[] {
  const map = new Map<string, InvoiceCurrencyTotal>();
  for (const row of rows) {
    const currency = String(row.currency_code || "CNY").trim().toUpperCase() || "CNY";
    const netCents = toCents(row.net);
    const taxCents = toCents(row.tax);
    const totalCents =
      row.total !== null && row.total !== undefined && String(row.total).trim() !== ""
        ? toCents(row.total)
        : netCents + taxCents;
    const current = map.get(currency) ?? {
      currency,
      count: 0,
      netCents: 0n,
      taxCents: 0n,
      totalCents: 0n,
    };
    current.count += 1;
    current.netCents += netCents;
    current.taxCents += taxCents;
    current.totalCents += totalCents;
    map.set(currency, current);
  }
  return Array.from(map.values()).sort((a, b) => a.currency.localeCompare(b.currency));
}

/**
 * Summarize project invoices with exact integer-cent math, keeping input/output
 * directions and currencies strictly separated.
 */
export function summarizeProjectInvoices(rows: InvoiceSummaryInput[]): ProjectInvoiceSummary {
  const inputRows = rows.filter((r) => String(r.direction) !== "output");
  const outputRows = rows.filter((r) => String(r.direction) === "output");
  const input = summarizeBucket(inputRows);
  const output = summarizeBucket(outputRows);
  const allCurrencies = Array.from(
    new Set([...input.map((x) => x.currency), ...output.map((x) => x.currency)]),
  ).sort();
  return {
    input,
    output,
    allCurrencies,
    hasBothDirections: input.length > 0 && output.length > 0,
  };
}

export function formatInvoiceSummaryText(summary: ProjectInvoiceSummary): string {
  const singleCurrency = summary.allCurrencies.length <= 1;
  const prefix = (ccy: string) => (singleCurrency ? "" : `${ccy} `);

  if (summary.hasBothDirections) {
    const inText = summary.input
      .map((b) => `${prefix(b.currency)}${formatCents(b.totalCents)}`)
      .join(" / ");
    const outText = summary.output
      .map((b) => `${prefix(b.currency)}${formatCents(b.totalCents)}`)
      .join(" / ");
    return `取得价税合计 ${inText} · 开具价税合计 ${outText}`;
  }

  const active = summary.output.length > 0 ? summary.output : summary.input;
  if (!active.length) {
    return "未税 0.00 · 税额 0.00 · 价税合计 0.00";
  }
  if (active.length === 1) {
    const b = active[0];
    return `未税 ${formatCents(b.netCents)} · 税额 ${formatCents(b.taxCents)} · 价税合计 ${formatCents(b.totalCents)}`;
  }
  return active
    .map(
      (b) =>
        `${b.currency} 未税 ${formatCents(b.netCents)} / 税额 ${formatCents(b.taxCents)} / 价税合计 ${formatCents(b.totalCents)}`,
    )
    .join("；");
}
