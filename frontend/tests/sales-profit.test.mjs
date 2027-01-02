import test from "node:test";
import assert from "node:assert/strict";
import { summarizeSales } from "../src/modules/coffee/salesProfit.ts";

function order(sku, gross, fifo = "8.50") {
  const costs = { gross_profit: gross, fifo_cost_total: fifo, packaging_cost_total: "1.50" };
  return { ...costs, total_sales_amount: "10.00", lines: [
    { ...costs, sku_code: sku, goods_name: "咖啡", qty: "2", actual_outbound_qty: gross == null ? "1" : "2", line_amount: "10.00" },
  ] };
}

test("partial dispatch with FIFO cost never inflates order or SKU profit", () => {
  const orders = [order("A", null, "4.25"), order("A", "0.00"), order("B", "-1.00", "9.50")];
  for (const list of [orders, [...orders].reverse()]) {
    const s = summarizeSales(list, "");
    assert.equal(s.incomplete, 1);
    assert.equal(s.totalSales, 30);
    assert.equal(s.allInProfit, null);
    assert.equal(s.allInCost, null);
    assert.equal(s.rows[0].gross_profit, null);
    assert.equal(s.rows[0].has_cost, false);
    assert.equal(s.rows[1].gross_profit, -1);
  }
});

test("pending, zero-profit and loss-making sales remain distinct", () => {
  assert.equal(summarizeSales([order("A", null, null)], "").allInMargin, null);
  const s = summarizeSales([order("A", "0.00"), order("B", "-1.00", "9.50")], "A");
  assert.equal(s.incomplete, 0);
  assert.equal(s.allInCost, 21);
  assert.equal(s.allInProfit, -1);
  assert.equal(s.allInMargin, -5);
  assert.equal(s.rows.length, 1);
  assert.equal(s.rows[0].gross_profit, 0);
});

test("summarizeSales avoids binary float rounding drift on half-cent strings", () => {
  const o = {
    total_sales_amount: "1.005",
    fifo_cost_total: "0.335",
    packaging_cost_total: "0.17",
    gross_profit: "0.50",
    lines: [{
      sku_code: "HALF", goods_name: "半厘测试", qty: "1", actual_outbound_qty: "1",
      line_amount: "1.005", fifo_cost_total: "0.335", packaging_cost_total: "0.17", gross_profit: "0.50",
    }],
  };
  const s = summarizeSales([o], "");
  assert.equal(s.totalSales, 1.01);
  assert.equal(s.allInCost, 0.51);
  assert.equal(s.allInProfit, 0.5);
});
