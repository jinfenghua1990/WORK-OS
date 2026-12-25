type Draft = Record<number, { debit: string; credit: string }>;

function cents(raw = "") {
  if (!raw) return 0n;
  if (!/^\d{1,16}(?:\.\d{1,2})?$/.test(raw)) return null;
  const [whole, fraction = ""] = raw.split(".");
  return BigInt(whole + fraction.padEnd(2, "0"));
}

function money(n: bigint) {
  return String(n / 100n) + "." + String(n % 100n).padStart(2, "0");
}

export function openingTrial(accounts: { id: number; code: string }[], draft: Draft) {
  let dr = 0n, cr = 0n, problem = "";
  const lines = [];
  for (const a of accounts) {
    const d = cents(draft[a.id]?.debit), c = cents(draft[a.id]?.credit);
    if (d === null || c === null || (d && c)) {
      problem ||= a.code + " 请只填写借方或贷方，金额须为非负数，最多两位小数";
      continue;
    }
    if (!d && !c) continue;
    dr += d;
    cr += c;
    lines.push({ account_id: a.id, debit: money(d), credit: money(c) });
  }
  return { lines, problem, debit: money(dr), credit: money(cr), balanced: !problem && lines.length >= 2 && dr === cr };
}

export function bookCsv(rows: string[][]) {
  return "\uFEFF" + rows.map(row => row.map(value => {
    const s = String(value ?? "");
    const unsafe = /^[\s\u0000-\u001f]*[=+@-]/.test(s) && !/^-\d+(\.\d+)?$/.test(s);
    return '"' + (unsafe ? "'" : "") + s.replaceAll('"', '""') + '"';
  }).join(",")).join("\r\n");
}

export function downloadBook(entity: string, period: string, label: string, rows: string[][]) {
  const csv = bookCsv([[entity, period, label], ...rows]);
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = [entity, period, label].join("-") + ".csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
