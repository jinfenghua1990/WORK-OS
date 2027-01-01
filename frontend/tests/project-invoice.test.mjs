import test from "node:test";
import assert from "node:assert/strict";

import {
  formatCents,
  formatInvoiceSummaryText,
  summarizeProjectInvoices,
  toCents,
} from "../src/modules/projects/projectInvoiceUtils.ts";

test("exact cent arithmetic avoids IEEE-754 float drift", () => {
  assert.equal(toCents("0.1") + toCents("0.2"), 30n);
  assert.equal(formatCents(123456789n), "1,234,567.89");
  assert.equal(formatCents(-105n), "-1.05");
});

test("never mixes input and output invoices into a combined sum", () => {
  const summary = summarizeProjectInvoices([
    { direction: "input", currency_code: "CNY", net: "100.00", tax: "6.00", total: "106.00" },
    { direction: "input", currency_code: "CNY", net: "0.10", tax: "0.20", total: "0.30" },
    { direction: "output", currency_code: "CNY", net: "500.00", tax: "30.00", total: "530.00" },
  ]);
  assert.equal(summary.hasBothDirections, true);
  assert.equal(
    formatInvoiceSummaryText(summary),
    "取得价税合计 106.30 · 开具价税合计 530.00",
  );
});

test("single direction shows net, tax, and total without cross-currency mixing", () => {
  const cnyOnly = summarizeProjectInvoices([
    { direction: "input", currency_code: "CNY", net: "1000.00", tax: "60.00" },
    { direction: "input", currency_code: "CNY", net: "200.50", tax: "12.03", total: "212.53" },
  ]);
  assert.equal(
    formatInvoiceSummaryText(cnyOnly),
    "未税 1,200.50 · 税额 72.03 · 价税合计 1,272.53",
  );

  const multiCcy = summarizeProjectInvoices([
    { direction: "input", currency_code: "CNY", net: "100.00", tax: "6.00", total: "106.00" },
    { direction: "input", currency_code: "USD", net: "50.00", tax: "0.00", total: "50.00" },
  ]);
  assert.equal(
    formatInvoiceSummaryText(multiCcy),
    "CNY 未税 100.00 / 税额 6.00 / 价税合计 106.00；USD 未税 50.00 / 税额 0.00 / 价税合计 50.00",
  );
});
