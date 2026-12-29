import test from "node:test";
import assert from "node:assert/strict";
import {
  defaultSelectedInvoiceLinkIds,
  getReversibleInvoiceLinks,
  getReverseActionAvailability,
  summarizeInvoiceReleaseResults,
} from "../src/modules/coffee/receiptReverseChoice.ts";

const links = [
  { id: 1, link_kind: "invoice", status: "active", doc_no: "INV-001" },
  { id: 2, link_kind: "invoice", status: "pending_confirm", doc_no: "INV-002" },
  { id: 3, link_kind: "invoice", status: "released", doc_no: "INV-003" },
  { id: 4, link_kind: "bank_tx", status: "active", doc_no: "BANK-001" },
  { id: 5, link_kind: "personal_advance", status: "pending_confirm", doc_no: "ADV-001" },
];

test("正常筛选：仅保留未解除的发票关联（含已关联与待确认）", () => {
  const result = getReversibleInvoiceLinks(links);
  assert.deepEqual(result.map((l) => l.id), [1, 2]);
  assert.deepEqual(result.map((l) => l.status), ["active", "pending_confirm"]);
});

test("无发票或空数据：返回空数组", () => {
  assert.deepEqual(getReversibleInvoiceLinks([]), []);
  assert.deepEqual(getReversibleInvoiceLinks(null), []);
  assert.deepEqual(getReversibleInvoiceLinks(undefined), []);
  assert.deepEqual(
    getReversibleInvoiceLinks(links.filter((l) => l.link_kind !== "invoice")),
    [],
  );
  assert.deepEqual(
    getReversibleInvoiceLinks([{ id: 9, link_kind: "invoice", status: "released" }]),
    [],
  );
});

test("多张发票默认全选所有可冲销关联", () => {
  const reversible = getReversibleInvoiceLinks(links);
  assert.deepEqual(defaultSelectedInvoiceLinkIds(reversible), [1, 2]);
  assert.deepEqual(defaultSelectedInvoiceLinkIds([]), []);
});

test("权限边界：仅有财务权限且绑定采购来源时可冲销发票，不可冲销库存", () => {
  const avail = getReverseActionAvailability({
    canWrite: false,
    canFinance: true,
    hasPurchaseSource: true,
    status: "posted",
  });
  assert.equal(avail.showReverse, true);
  assert.equal(avail.canReverseInvoice, true);
  assert.equal(avail.canReverseStock, false);
  assert.equal(avail.invoiceDisabledReason, "");
  assert.equal(avail.stockDisabledReason, "无入库操作权限");
});

test("权限边界：仅有入库权限时可冲销库存，发票项置灰并提示无财务权限", () => {
  const avail = getReverseActionAvailability({
    canWrite: true,
    canFinance: false,
    hasPurchaseSource: true,
    status: "posted",
  });
  assert.equal(avail.showReverse, true);
  assert.equal(avail.canReverseInvoice, false);
  assert.equal(avail.canReverseStock, true);
  assert.equal(avail.invoiceDisabledReason, "无财务操作权限");
});

test("权限边界：财务权限但未绑定采购来源时发票项置灰并提示未绑定", () => {
  const avail = getReverseActionAvailability({
    canWrite: false,
    canFinance: true,
    hasPurchaseSource: false,
    status: "posted",
  });
  assert.equal(avail.showReverse, false);
  assert.equal(avail.canReverseInvoice, false);
  assert.equal(avail.invoiceDisabledReason, "未绑定采购来源");
});

test("权限边界：无任何权限时已入库行不显示冲销入口", () => {
  const avail = getReverseActionAvailability({
    canWrite: false,
    canFinance: false,
    hasPurchaseSource: true,
    status: "posted",
  });
  assert.equal(avail.showReverse, false);
  assert.equal(avail.canReverseInvoice, false);
  assert.equal(avail.canReverseStock, false);
  assert.equal(avail.invoiceDisabledReason, "无财务操作权限");
});

test("已冲销单据仅支持恢复草稿，不提供发票冲销", () => {
  const avail = getReverseActionAvailability({
    canWrite: true,
    canFinance: true,
    hasPurchaseSource: true,
    status: "reversed",
  });
  assert.equal(avail.showReverse, true);
  assert.equal(avail.canReverseInvoice, false);
  assert.equal(avail.canReverseStock, true);
  assert.equal(avail.invoiceDisabledReason, "已冲销单据仅支持恢复草稿");
});

test("草稿单据不显示冲销入口", () => {
  const avail = getReverseActionAvailability({
    canWrite: true,
    canFinance: true,
    hasPurchaseSource: true,
    status: "draft",
  });
  assert.equal(avail.showReverse, false);
  assert.equal(avail.canReverseStock, false);
});

test("结果汇总：全部成功", () => {
  const summary = summarizeInvoiceReleaseResults([
    { linkId: 1, docNo: "INV-001", ok: true },
    { linkId: 2, docNo: "INV-002", ok: true },
  ]);
  assert.equal(summary.successCount, 2);
  assert.equal(summary.failureCount, 0);
  assert.equal(summary.allSucceeded, true);
  assert.equal(summary.partialSuccess, false);
  assert.deepEqual(summary.failures, []);
});

test("结果汇总：部分失败保留失败发票号与后端错误信息", () => {
  const summary = summarizeInvoiceReleaseResults([
    { linkId: 1, docNo: "INV-001", ok: true },
    { linkId: 2, docNo: "INV-002", ok: false, error: "发票已关联过账凭证" },
    { linkId: 3, docNo: "INV-003", ok: false },
  ]);
  assert.equal(summary.successCount, 1);
  assert.equal(summary.failureCount, 2);
  assert.equal(summary.allSucceeded, false);
  assert.equal(summary.partialSuccess, true);
  assert.deepEqual(summary.failures, [
    { linkId: 2, docNo: "INV-002", message: "发票已关联过账凭证" },
    { linkId: 3, docNo: "INV-003", message: "解除关联失败" },
  ]);
});

test("结果汇总：全部失败", () => {
  const summary = summarizeInvoiceReleaseResults([
    { linkId: 1, docNo: "INV-001", ok: false, error: "无权操作" },
  ]);
  assert.equal(summary.successCount, 0);
  assert.equal(summary.failureCount, 1);
  assert.equal(summary.allSucceeded, false);
  assert.equal(summary.partialSuccess, false);
  assert.deepEqual(summary.failures, [{ linkId: 1, docNo: "INV-001", message: "无权操作" }]);
});
