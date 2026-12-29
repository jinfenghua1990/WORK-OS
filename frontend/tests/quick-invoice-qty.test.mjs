import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildQuickInvoiceUrl, formatInvoicePreviewItemName, resolveCoffeeInvoiceLine } from "../src/shared/utils/quickInvoice.ts";

test("咖啡销售单快速开票链接携带数量和金额", () => {
  const url = buildQuickInvoiceUrl({
    contract: "SHOP-1",
    buyer: "卖咖啡的熊旗舰店",
    total: 123.45,
    qty: 3,
    source: "咖啡销售单",
  });
  const qs = new URLSearchParams(url.split("?")[1]);
  assert.equal(url.startsWith("/lemon/invoice/issue?"), true);
  assert.equal(qs.get("total"), "123.45");
  assert.equal(qs.get("qty"), "3");
  assert.equal(qs.get("source"), "咖啡销售单");
});

test("缺失或非法数量不写入链接", () => {
  for (const qty of [undefined, null, "", 0, -2, "abc"]) {
    const url = buildQuickInvoiceUrl({ total: 10, qty });
    assert.equal(new URLSearchParams(url.split("?")[1]).has("qty"), false);
  }
});

test("咖啡销售单首行按数量与金额初始化，缺失数量回退为 1", () => {
  assert.deepEqual(resolveCoffeeInvoiceLine(100, "4"), { qty: 4, inputAmount: 100, unitPrice: 25 });
  assert.deepEqual(resolveCoffeeInvoiceLine(100, ""), { qty: 1, inputAmount: 100, unitPrice: 100 });
  assert.deepEqual(resolveCoffeeInvoiceLine(100, "bad"), { qty: 1, inputAmount: 100, unitPrice: 100 });
  assert.deepEqual(resolveCoffeeInvoiceLine(null, "2"), { qty: 2, inputAmount: null, unitPrice: null });
});

test("销售单快速开票入口传入 total_qty，且开票页对咖啡销售单读取 qty", () => {
  const views = readFileSync(new URL("../src/modules/coffee/CoffeeViews.tsx", import.meta.url), "utf8");
  const page = readFileSync(new URL("../src/modules/treasury/LemonInvoicePage.tsx", import.meta.url), "utf8");
  assert.equal((views.match(/qty: ?order\.total_qty/g) || []).length, 1);
  assert.equal((views.match(/qty: ?selectedOrder\.total_qty/g) || []).length, 1);
  assert.match(page, /qs\.get\("qty"\)/);
  assert.match(page, /qSource === "咖啡销售单" \? resolveCoffeeInvoiceLine\(amount, qQty\)/);
});

test("咖啡销售单默认开票项目使用纯咖啡，预览调用 formatInvoicePreviewItemName", () => {
  const page = readFileSync(new URL("../src/modules/treasury/LemonInvoicePage.tsx", import.meta.url), "utf8");
  assert.match(page, /source\.includes\("咖啡"\)\)\s*\{\s*return \{ itemName: "咖啡", taxRateType: 1 \};/);
  assert.match(page, /formatInvoicePreviewItemName\(c\.itemName,\s*c\.taxClassificationShortName\)/);
});

test("local preview shows only the assigned classification prefix", () => {
  assert.equal(formatInvoicePreviewItemName("*软饮料**饮料*咖啡", "软饮料"), "*软饮料*咖啡");
  assert.equal(formatInvoicePreviewItemName("*软饮料**饮料*咖啡", "*软饮料*"), "*软饮料*咖啡");
  assert.equal(formatInvoicePreviewItemName("咖啡", "软饮料"), "*软饮料*咖啡");
  assert.equal(formatInvoicePreviewItemName("*饮料*咖啡*特调", "软饮料"), "*软饮料*咖啡*特调");
  assert.equal(formatInvoicePreviewItemName("原味咖啡", ""), "原味咖啡");
});
