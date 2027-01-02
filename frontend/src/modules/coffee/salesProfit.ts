import type { SalesOrderLedgerDTO, SalesOrderLineDTO } from "../../shared/api/coffee";

export interface SalesProfitRow {
  key: string;
  sku_code: string;
  goods_name: string;
  qty: number;
  outbound_qty: number;
  sales_amount: number;
  fifo_cost: number;
  packaging_cost: number;
  has_cost: boolean;
  gross_profit: number | null;
  gross_margin: number | null;
}

// The API can return a FIFO subtotal for partial dispatches. Only completed
// sales have a gross profit, including zero-profit and loss-making sales.
function complete(row: SalesOrderLedgerDTO | SalesOrderLineDTO) {
  return row.gross_profit != null && row.fifo_cost_total != null && row.packaging_cost_total != null;
}

// Exact string-to-cents parser avoiding binary float drift (e.g. 1.005 * 100 = 100.49999999999999).
function cents(v: string | null | undefined): number {
  const s = String(v ?? "").trim().replace(/,/g, "");
  if (!s) return 0;
  const m = /^([+-]?)(\d+)(?:\.(\d+))?$/.exec(s);
  if (!m) return Math.round(Number(s) * 100) || 0;
  const neg = m[1] === "-";
  const whole = BigInt(m[2]);
  const frac = m[3] ?? "";
  let total = whole * 100n + BigInt(frac.padEnd(2, "0").slice(0, 2));
  if (frac.length > 2 && frac[2] >= "5") total += 1n;
  return Number(neg ? -total : total);
}

export function summarizeSales(orders: SalesOrderLedgerDTO[], search: string) {
  let sales = 0, cost = 0, packaging = 0, profit = 0, incomplete = 0;
  const bySku = new Map<string, SalesProfitRow>();
  for (const order of orders) {
    sales += cents(order.total_sales_amount);
    if (complete(order)) {
      cost += cents(order.fifo_cost_total);
      packaging += cents(order.packaging_cost_total);
      profit += cents(order.gross_profit);
    } else {
      incomplete++;
    }
    for (const line of order.lines) {
      const key = JSON.stringify([line.sku_code, line.goods_name]);
      const row: SalesProfitRow = bySku.get(key) ?? {
        key, sku_code: line.sku_code, goods_name: line.goods_name, qty: 0, outbound_qty: 0,
        sales_amount: 0, fifo_cost: 0, packaging_cost: 0, has_cost: true,
        gross_profit: 0, gross_margin: null,
      };
      row.qty += Number(line.qty);
      row.outbound_qty += Number(line.actual_outbound_qty);
      row.sales_amount += cents(line.line_amount);
      row.has_cost = row.has_cost && complete(line);
      if (row.has_cost) {
        row.fifo_cost += cents(line.fifo_cost_total);
        row.packaging_cost += cents(line.packaging_cost_total);
        row.gross_profit = (row.gross_profit ?? 0) + cents(line.gross_profit);
      } else {
        row.gross_profit = null;
      }
      bySku.set(key, row);
    }
  }
  const kw = search.trim().toLowerCase();
  const rows = Array.from(bySku.values())
    .filter(row => !kw || `${row.sku_code} ${row.goods_name}`.toLowerCase().includes(kw))
    .map(row => ({
      ...row, sales_amount: row.sales_amount / 100, fifo_cost: row.fifo_cost / 100,
      packaging_cost: row.packaging_cost / 100,
      gross_profit: row.gross_profit == null ? null : row.gross_profit / 100,
      gross_margin: row.gross_profit != null && row.sales_amount > 0 ? 100 * row.gross_profit / row.sales_amount : null,
    }))
    .sort((a, b) => b.sales_amount - a.sales_amount);
  const ready = orders.length > 0 && !incomplete;
  return {
    orderCount: orders.length, incomplete, totalSales: sales / 100, rows,
    totalCost: ready ? cost / 100 : null, soldPackagingCost: ready ? packaging / 100 : null,
    allInCost: ready ? (cost + packaging) / 100 : null, allInProfit: ready ? profit / 100 : null,
    allInMargin: ready && sales > 0 ? 100 * profit / sales : null,
  };
}
