/**
 * Exact integer-cent money helpers using BigInt to eliminate IEEE-754 float drift
 * across financial summaries (invoices, bank transactions, reconciliation, tax pools).
 */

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

export function sumCents(values: Iterable<unknown>): bigint {
  let total = 0n;
  for (const value of values) {
    total += toCents(value);
  }
  return total;
}

export function formatCents(cents: bigint, options?: { grouped?: boolean }): string {
  const grouped = options?.grouped ?? true;
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  const rawWhole = (abs / 100n).toString();
  const whole = grouped ? rawWhole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") : rawWhole;
  const frac = (abs % 100n).toString().padStart(2, "0");
  return `${negative ? "-" : ""}${whole}.${frac}`;
}

export function centsToNumber(cents: bigint): number {
  return Number(formatCents(cents, { grouped: false }));
}
