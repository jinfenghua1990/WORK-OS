import test from "node:test";
import assert from "node:assert/strict";
import { coffeeSalesInvoiceRemark, salesInvoiceContract } from "../src/modules/coffee/salesInvoiceContract.ts";

test("prefers platform order number for quick invoice contract", () => {
  assert.equal(salesInvoiceContract({ order_no: "ERP-1", source_fields: { "网店订单号": "SHOP-1" } }), "SHOP-1");
});

test("falls back to ERP order number when platform order number is missing", () => {
  assert.equal(salesInvoiceContract({ order_no: "ERP-2", source_fields: {} }), "ERP-2");
});

test("formats coffee quick invoice remark with platform, shop, and order number", () => {
  assert.equal(coffeeSalesInvoiceRemark("TM-卖咖啡的熊旗舰店", "5127225015224073732"), "天猫-卖咖啡的熊旗舰店-单号：5127225015224073732");
});
