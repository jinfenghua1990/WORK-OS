type Row = {id:number; archive_readonly?:boolean; is_red:boolean; tax_status:string; journal_entry_id?:number|null};

// Keep off-page decisions and recheck visible rows when their status changes.
export function eligibleInvoiceIds(ids:number[], prior:number[], rows:Row[]) {
  const eligible = new Set(prior);
  for (const row of rows) {
    if (row.tax_status === "void" || (!row.archive_readonly && (row.is_red || row.journal_entry_id))) eligible.delete(row.id);
    else eligible.add(row.id);
  }
  return ids.filter(id => eligible.has(id));
}

export function selectedRows<T extends {id:number}>(ids:number[], previous:T[], page:T[]) {
  const rows=new Map([...previous,...page].map(row=>[row.id,row]));
  return ids.flatMap(id=>rows.get(id) ?? []);
}

function toUnits4(v: string | number | null | undefined): bigint {
  const s = String(v ?? "").trim().replace(/,/g, "");
  if (!s) return 0n;
  const m = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(s);
  if (!m) return BigInt(Math.round(Number(s) * 10000) || 0);
  const neg = m[1] === "-";
  const whole = BigInt(m[2]);
  const frac = m[3] ?? "";
  let units = whole * 10000n + BigInt(frac.padEnd(4, "0").slice(0, 4));
  if (frac.length > 4 && frac[4] >= "5") units += 1n;
  return neg ? -units : units;
}

type AmountRow = {currency_code:string; amount_excl_tax:string; tax_amount:string; total_amount:string};
export function invoiceTotals(rows:AmountRow[]) {
  const sums=new Map<string,[bigint,bigint,bigint]>();
  for(const r of rows){
    const totals=sums.get(r.currency_code) ?? [0n,0n,0n];
    totals[0]+=toUnits4(r.amount_excl_tax);
    totals[1]+=toUnits4(r.tax_amount);
    totals[2]+=toUnits4(r.total_amount);
    sums.set(r.currency_code,totals);
  }
  return Array.from(sums,([currency,values])=>({currency,values:values.map(n=>Number(n)/10000)}));
}
