import test from "node:test";
import assert from "node:assert/strict";
import {
  allocateProportionalLineCents,
  balanceVisualState,
  buildInvoiceClaimPairs,
  centsOf,
  defaultRepriceChecked,
  distributeFullInvoiceBudget,
  distributeInvoiceBudget,
  summarizeClaimBalance,
  validateManualLineOverrides,
} from "../src/modules/coffee/purchaseInvoiceAllocation.ts";

test("多采购单对多张发票（金额相等）按顺序跨单自动分摊精确到分", () => {
  const orders = [
    { sourceId: 101, orderNo: "PO-1", remaining: 1200 },
    { sourceId: 102, orderNo: "PO-2", remaining: 1800 },
  ];
  const invoices = [
    { id: 1, invoice_no: "INV-A", coffee_available_amount: "1500.00" },
    { id: 2, invoice_no: "INV-B", coffee_available_amount: "1500.00" },
  ];

  const amounts = distributeInvoiceBudget(invoices, orders);
  assert.deepEqual(amounts, { 101: "1200.00", 102: "1800.00" });

  const entries = orders.map((order) => ({
    order,
    amount: amounts[order.sourceId],
    cents: centsOf(Number(amounts[order.sourceId])),
  }));
  const pairs = buildInvoiceClaimPairs(entries, invoices);
  assert.deepEqual(
    pairs.map((p) => [p.order.orderNo, p.invoice.invoice_no, p.amount]),
    [
      ["PO-1", "INV-A", "1200.00"],
      ["PO-2", "INV-A", "300.00"],
      ["PO-2", "INV-B", "1500.00"],
    ],
  );
});

test("多张发票合计超出采购总额时封顶采购余额并保留末张发票余量", () => {
  const orders = [
    { sourceId: 101, orderNo: "PO-1", remaining: 1200 },
    { sourceId: 102, orderNo: "PO-2", remaining: 1800 },
  ];
  const invoices = [
    { id: 1, invoice_no: "INV-A", coffee_available_amount: "2000.00" },
    { id: 2, invoice_no: "INV-B", coffee_available_amount: "1500.00" },
  ];

  const amounts = distributeInvoiceBudget(invoices, orders);
  assert.deepEqual(amounts, { 101: "1200.00", 102: "1800.00" });

  const entries = orders.map((order) => ({
    order,
    amount: amounts[order.sourceId],
    cents: centsOf(Number(amounts[order.sourceId])),
  }));
  const pairs = buildInvoiceClaimPairs(entries, invoices);
  assert.deepEqual(
    pairs.map((p) => [p.order.orderNo, p.invoice.invoice_no, p.amount]),
    [
      ["PO-1", "INV-A", "1200.00"],
      ["PO-2", "INV-A", "800.00"],
      ["PO-2", "INV-B", "1000.00"],
    ],
  );
});

test("多张发票合计小于采购总额时优先填满最早采购单并保留分精度", () => {
  const orders = [
    { sourceId: 201, orderNo: "PO-1", remaining: 1200.33 },
    { sourceId: 202, orderNo: "PO-2", remaining: 1800.67 },
  ];
  const invoices = [
    { id: 11, invoice_no: "INV-1", coffee_available_amount: "1000.11" },
    { id: 12, invoice_no: "INV-2", coffee_available_amount: "1000.22" },
  ];

  const amounts = distributeInvoiceBudget(invoices, orders);
  assert.deepEqual(amounts, { 201: "1200.33", 202: "800.00" });

  const entries = orders.map((order) => ({
    order,
    amount: amounts[order.sourceId],
    cents: centsOf(Number(amounts[order.sourceId])),
  }));
  const pairs = buildInvoiceClaimPairs(entries, invoices);
  assert.deepEqual(
    pairs.map((p) => [p.order.orderNo, p.invoice.invoice_no, p.amount]),
    [
      ["PO-1", "INV-1", "1000.11"],
      ["PO-1", "INV-2", "200.22"],
      ["PO-2", "INV-2", "800.00"],
    ],
  );
});

test("按发票全额分配支持超原采购额（如采购150、发票155）直接清零发票余额", () => {
  const orders = [{ sourceId: 301, orderNo: "PO-150", remaining: 150 }];
  const invoices = [{ id: 31, invoice_no: "INV-155", coffee_available_amount: "155.00" }];

  const amounts = distributeFullInvoiceBudget(invoices, orders);
  assert.deepEqual(amounts, { 301: "155.00" });

  // Reopening an already-matched order (remaining=0) with a 5.00 invoice residual
  const matchedOrders = [{ sourceId: 301, orderNo: "PO-150", remaining: 0 }];
  const residualInvoices = [{ id: 31, invoice_no: "INV-155", coffee_available_amount: "5.00" }];
  assert.deepEqual(distributeFullInvoiceBudget(residualInvoices, matchedOrders), { 301: "5.00" });
});

test("成本同步修正默认勾选规则：发票大于采购默认勾选，小于采购默认不勾选", () => {
  assert.equal(defaultRepriceChecked(15000, 15500), true);
  assert.equal(defaultRepriceChecked(15500, 15000), false);
  assert.equal(defaultRepriceChecked(15000, 15000), false);
});

test("多明细行比例分摊精确到分并保留零成本行，且支持手工微调校验", () => {
  const lines = [
    { id: 1, amountCents: 10000 },
    { id: 2, amountCents: 5000 },
    { id: 3, amountCents: 0 },
  ];
  const prop = allocateProportionalLineCents(lines, 15500);
  assert.deepEqual(prop, { 1: 10333, 2: 5167, 3: 0 });
  assert.equal(prop[1] + prop[2] + prop[3], 15500);

  const ok = validateManualLineOverrides(lines, { 1: "100.00", 2: "55.00", 3: "0.00" }, 15500);
  assert.equal(ok.valid, true);
  assert.equal(ok.diffCents, 0);
  assert.deepEqual(ok.parsed, [
    { line_id: 1, amount: "100.00" },
    { line_id: 2, amount: "55.00" },
    { line_id: 3, amount: "0.00" },
  ]);

  const short = validateManualLineOverrides(lines, { 1: "100.00", 2: "54.00", 3: "0.00" }, 15500);
  assert.equal(short.valid, false);
  assert.equal(short.diffCents, 100);

  const over = validateManualLineOverrides(lines, { 1: "100.00", 2: "56.00", 3: "0.00" }, 15500);
  assert.equal(over.valid, false);
  assert.equal(over.diffCents, -100);
});

test("余额视觉标识规则：等于 0 为 zero（大绿），不等于 0 为 nonzero（标红）", () => {
  assert.equal(balanceVisualState(0), "zero");
  assert.equal(balanceVisualState(500), "nonzero");
  assert.equal(balanceVisualState(-500), "nonzero");
});

test("汇总栏状态：发票少于采购且未勾选按发票修正时必须标红", () => {
  // 采购 1200 + 1800 = 3000，发票 2970，PO2 未勾选修正（差 -30.00）
  const summary = summarizeClaimBalance(
    [
      { purchaseCostCents: 120000, linkedInvoiceCents: 0, allocatedCents: 120000, repriced: false },
      { purchaseCostCents: 180000, linkedInvoiceCents: 0, allocatedCents: 177000, repriced: false },
    ],
    297000,
    297000,
  );
  assert.equal(summary.remainingInvoiceCents, 0);
  assert.equal(summary.orderDiffCents, -3000);
  assert.equal(summary.isFullyMatched, false);
});

test("汇总栏状态：发票少于采购但已勾选按发票修正时可显示大绿已全额匹配", () => {
  const summary = summarizeClaimBalance(
    [
      { purchaseCostCents: 120000, linkedInvoiceCents: 0, allocatedCents: 120000, repriced: false },
      { purchaseCostCents: 180000, linkedInvoiceCents: 0, allocatedCents: 177000, repriced: true },
    ],
    297000,
    297000,
  );
  assert.equal(summary.remainingInvoiceCents, 0);
  assert.equal(summary.orderDiffCents, 0);
  assert.equal(summary.isFullyMatched, true);
});

test("汇总栏状态：发票等于采购时显示大绿已全额匹配", () => {
  const summary = summarizeClaimBalance(
    [
      { purchaseCostCents: 120000, linkedInvoiceCents: 0, allocatedCents: 120000, repriced: false },
      { purchaseCostCents: 180000, linkedInvoiceCents: 0, allocatedCents: 180000, repriced: false },
    ],
    300000,
    300000,
  );
  assert.equal(summary.remainingInvoiceCents, 0);
  assert.equal(summary.orderDiffCents, 0);
  assert.equal(summary.isFullyMatched, true);
});

test("汇总栏状态：发票大于采购且未分完时必须标红", () => {
  const summary = summarizeClaimBalance(
    [
      { purchaseCostCents: 120000, linkedInvoiceCents: 0, allocatedCents: 120000, repriced: false },
      { purchaseCostCents: 180000, linkedInvoiceCents: 0, allocatedCents: 180000, repriced: false },
    ],
    350000,
    300000,
  );
  assert.equal(summary.remainingInvoiceCents, 50000);
  assert.equal(summary.orderDiffCents, 0);
  assert.equal(summary.isFullyMatched, false);
});

test("混合正负订单差额不可互相抵消为全额匹配", () => {
  const summary = summarizeClaimBalance(
    [
      { purchaseCostCents: 10000, linkedInvoiceCents: 0, allocatedCents: 13000, repriced: false },
      { purchaseCostCents: 10000, linkedInvoiceCents: 0, allocatedCents: 7000, repriced: false },
    ],
    20000,
    20000,
  );
  assert.equal(summary.orderDiffCents, 0);
  assert.equal(summary.isFullyMatched, false);
});

test("混合差额含部分修正订单时只忽略已修正订单", () => {
  const summary = summarizeClaimBalance(
    [
      { purchaseCostCents: 10000, linkedInvoiceCents: 0, allocatedCents: 13000, repriced: false },
      { purchaseCostCents: 10000, linkedInvoiceCents: 0, allocatedCents: 7000, repriced: true },
    ],
    20000,
    20000,
  );
  assert.equal(summary.orderDiffCents, 3000);
  assert.equal(summary.isFullyMatched, false);
});
