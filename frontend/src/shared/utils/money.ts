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

function parseScaled(value: unknown, scaleDigits: number): bigint {
  if (value === null || value === undefined || value === "") return 0n;
  const raw = String(value).trim().replace(/,/g, "");
  if (!raw) return 0n;
  const match = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(raw);
  if (!match) return 0n;
  const sign = match[1] === "-" ? -1n : 1n;
  const whole = BigInt(match[2]);
  const fracRaw = match[3] ?? "";
  const padded = fracRaw.padEnd(scaleDigits + 1, "0");
  const frac = BigInt(padded.slice(0, scaleDigits) || "0");
  const roundDigit = Number(padded[scaleDigits] ?? "0");
  const extra = roundDigit >= 5 ? 1n : 0n;
  return sign * (whole * 10n ** BigInt(scaleDigits) + frac + extra);
}

/**
 * Convert an original-currency amount into base-currency cents using an exact
 * 6-decimal scaled exchange rate (defaults to 1 when empty/non-positive).
 */
export function lineBaseCents(amount: unknown, exchangeRate: unknown = "1"): bigint {
  const amtCents = toCents(amount);
  if (amtCents === 0n) return 0n;
  const rateScaled = parseScaled(exchangeRate, 6);
  const effectiveRate = rateScaled > 0n ? rateScaled : 1_000_000n;
  const prod = amtCents * effectiveRate;
  const sign = prod < 0n ? -1n : 1n;
  const absProd = prod < 0n ? -prod : prod;
  return sign * ((absProd + 500_000n) / 1_000_000n);
}

/**
 * Convert base-currency cents back to original-currency cents via exchange rate.
 */
export function baseCentsToOrigCents(baseCents: bigint, exchangeRate: unknown = "1"): bigint {
  if (baseCents === 0n) return 0n;
  const rateScaled = parseScaled(exchangeRate, 6);
  const effectiveRate = rateScaled > 0n ? rateScaled : 1_000_000n;
  const num = baseCents * 1_000_000n;
  const sign = num < 0n ? -1n : 1n;
  const absNum = num < 0n ? -num : num;
  return sign * ((absNum + effectiveRate / 2n) / effectiveRate);
}
