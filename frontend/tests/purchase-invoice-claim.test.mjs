import test from "node:test";
import assert from "node:assert/strict";
import {
  buildInvoiceClaimPairs,
  centsOf,
  distributeInvoiceBudget,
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
