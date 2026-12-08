/**
 * Pure string-based decimal formatting helpers.
 * Never convert financial values with Number()/parseFloat() for arithmetic.
 */
export function formatDecimalString(
  raw: string | null | undefined,
  decimals = 2,
): string {
  if (raw === null || raw === undefined || raw.trim() === "") {
    return "0." + "0".repeat(decimals);
  }
  const trimmed = raw.trim();
  const negative = trimmed.startsWith("-");
  const unsigned = negative ? trimmed.slice(1) : trimmed;
  const [intPartRaw, fracPartRaw = ""] = unsigned.split(".");
  const intPart = (intPartRaw || "0").replace(/\B(?=(\d{3})+(?!\d))/g, ",");

  if (decimals <= 0) {
    return `${negative ? "-" : ""}${intPart}`;
  }
  const paddedFrac = fracPartRaw.padEnd(decimals, "0").slice(0, decimals);
  return `${negative ? "-" : ""}${intPart}.${paddedFrac}`;
}

export function formatMoney(
  raw: string | null | undefined,
  currency = "CNY",
  minorUnit = 2,
): string {
  return `${currency} ${formatDecimalString(raw, minorUnit)}`;
}
