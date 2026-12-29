import test from "node:test";
import assert from "node:assert/strict";
import {
  buildStocktakeLink,
  buildStocktakePayload,
  filterStocktakes,
  findDuplicateItemIds,
  formatMoney,
  formatQty,
  formatSignedQty,
  parseStocktakeQuery,
  previewDiff,
  stocktakeConfirmNotice,
  summarizeStocktake,
  todayDate,
  validateDraftLines,
  validateQty,
} from "../src/modules/coffee/stocktakeUtils.ts";

test("formatQty strips trailing zeros and normalizes -0", () => {
  assert.equal(formatQty("3.0000"), "3");
  assert.equal(formatQty("2.5000"), "2.5");
  assert.equal(formatQty("-0.0000"), "0");
  assert.equal(formatQty("-2.2500"), "-2.25");
  assert.equal(formatQty(null), "0");
  assert.equal(formatQty("abc"), "0");
});

test("formatSignedQty and formatMoney", () => {
  assert.equal(formatSignedQty("3.0000"), "+3");
  assert.equal(formatSignedQty("-2.5000"), "-2.5");
  assert.equal(formatSignedQty("0"), "0");
  assert.equal(formatMoney("1234.5"), "¥1,234.50");
  assert.equal(formatMoney("-12.345"), "-¥12.35");
  assert.equal(formatMoney(null), "—");
});

test("validateQty enforces non-negative numbers and uom precision", () => {
  assert.deepEqual(validateQty("3", 0), { ok: true, value: "3" });
  assert.deepEqual(validateQty("3.0", 0), { ok: true, value: "3" });
  assert.equal(validateQty("3.5", 0).ok, false);
  assert.deepEqual(validateQty("1.2500", 4), { ok: true, value: "1.25" });
  assert.equal(validateQty("1.23456", 4).ok, false);
  assert.equal(validateQty("-1", 4).ok, false);
  assert.equal(validateQty("", 4).ok, false);
  assert.equal(validateQty("abc", 4).ok, false);
});

test("previewDiff computes actual minus reference and hides invalid input", () => {
  assert.equal(previewDiff("3", "0", 0), "3");
  assert.equal(previewDiff("2", "5.5", 4), "-3.5");
  assert.equal(previewDiff("5.5", "5.5", 4), "0");
  assert.equal(previewDiff("", "5.5", 4), null);
  assert.equal(previewDiff("1.5", "5", 0), null);
});

test("duplicate SKU and draft line validation", () => {
  const lines = [
    { key: "a", item_id: 1, sku_code: "SKU1", item_name: "豆", item_type: "finished", uom_code: "pc", reference_qty: "0", actual_qty: "3", reason: "" },
    { key: "b", item_id: 1, sku_code: "SKU1", item_name: "豆", item_type: "finished", uom_code: "pc", reference_qty: "0", actual_qty: "4", reason: "" },
    { key: "c", item_id: 2, sku_code: "SKU2", item_name: "盒", item_type: "consumable", uom_code: "kg", reference_qty: "0", actual_qty: "1.23456", reason: "" },
  ];
  assert.deepEqual(findDuplicateItemIds(lines), [1]);
  const errors = validateDraftLines(lines, { 1: 0, 2: 4 });
  assert.ok(errors.some((e) => e.includes("重复")));
  assert.ok(errors.some((e) => e.includes("SKU2") && e.includes("4 位小数")));
  assert.deepEqual(validateDraftLines([], {}), ["请至少添加一个盘点货品"]);
});

test("buildStocktakePayload builds trimmed string payload and rejects invalid input", () => {
  const payload = buildStocktakePayload({
    entityId: 1,
    warehouseId: 2,
    stocktakeDate: "2026-12-29",
    note: "  常州仓复盘  ",
    decimalsByItemId: { 10: 0 },
    lines: [{ item_id: 10, sku_code: "2020240528006", actual_qty: "3.0", reason: "  补差  " }],
  });
  assert.deepEqual(payload, {
    entity_id: 1,
    warehouse_id: 2,
    stocktake_date: "2026-12-29",
    note: "常州仓复盘",
    lines: [{ item_id: 10, actual_qty: "3", reason: "补差" }],
  });
  assert.throws(() => buildStocktakePayload({ entityId: 1, warehouseId: 2, stocktakeDate: "2026-12-29", lines: [] }), /至少添加/);
  assert.throws(() => buildStocktakePayload({
    entityId: 1, warehouseId: 2, stocktakeDate: "2026-12-29",
    lines: [{ item_id: 1, actual_qty: "1" }, { item_id: 1, actual_qty: "2" }],
  }), /只能盘点一次/);
  assert.throws(() => buildStocktakePayload({ entityId: 1, warehouseId: 2, stocktakeDate: "20261229", lines: [{ item_id: 1, actual_qty: "1" }] }), /盘点日期/);
  assert.throws(() => buildStocktakePayload({ entityId: 1, stocktakeDate: "2026-12-29", lines: [{ item_id: 1, actual_qty: "1" }] }), /仓库/);
});

test("summarizeStocktake aggregates gains, losses and cost", () => {
  const s = summarizeStocktake([
    { item_id: 1, book_qty: "0", actual_qty: "3", diff_qty: "3", unit_cost: "10", diff_cost: "30", reason: "" },
    { item_id: 2, book_qty: "5", actual_qty: "3", diff_qty: "-2", unit_cost: "4.5", diff_cost: "-9", reason: "" },
    { item_id: 3, book_qty: "2", actual_qty: "2", diff_qty: "0", unit_cost: "1", diff_cost: "0", reason: "" },
  ]);
  assert.equal(s.lineCount, 3);
  assert.equal(s.gainLineCount, 1);
  assert.equal(s.lossLineCount, 1);
  assert.equal(s.gainQty, 3);
  assert.equal(s.lossQty, 2);
  assert.equal(s.diffSummary, "+3 / -2");
  assert.equal(s.diffCostTotal, 21);
  assert.equal(formatMoney(s.diffCostTotal), "¥21.00");
});

test("stocktakeConfirmNotice distinguishes gain-only, loss and no-diff", () => {
  const gainOnly = stocktakeConfirmNotice([
    { item_id: 1, book_qty: "0", actual_qty: "3", diff_qty: "3", unit_cost: "0", diff_cost: "0", reason: "" },
  ]);
  assert.match(gainOnly, /仅校正数量（零成本）/);
  assert.match(gainOnly, /不生成总账凭证/);
  const withLoss = stocktakeConfirmNotice([
    { item_id: 1, book_qty: "0", actual_qty: "3", diff_qty: "3", unit_cost: "0", diff_cost: "0", reason: "" },
    { item_id: 2, book_qty: "5", actual_qty: "3", diff_qty: "-2", unit_cost: "4.5", diff_cost: "-9", reason: "" },
  ]);
  assert.match(withLoss, /FIFO/);
  assert.match(withLoss, /盘亏凭证/);
  const noDiff = stocktakeConfirmNotice([
    { item_id: 3, book_qty: "2", actual_qty: "2", diff_qty: "0", unit_cost: "1", diff_cost: "0", reason: "" },
  ]);
  assert.match(noDiff, /不产生库存流水与总账凭证/);
});

test("parseStocktakeQuery and buildStocktakeLink", () => {
  assert.deepEqual(parseStocktakeQuery("?entity_id=2&warehouse_id=1&sku=2020240528006&item_type=finished"), {
    entityId: 2, warehouseId: 1, sku: "2020240528006", itemType: "finished",
  });
  assert.deepEqual(parseStocktakeQuery("warehouse_id=0&sku=%20%20&item_type=other"), {
    entityId: undefined, warehouseId: undefined, sku: undefined, itemType: undefined,
  });
  assert.equal(
    buildStocktakeLink({ entityId: 2, warehouseId: 1, sku: "2020240528006" }),
    "/coffee/inventory/stocktakes?entity_id=2&warehouse_id=1&sku=2020240528006",
  );
  assert.equal(buildStocktakeLink({}), "/coffee/inventory/stocktakes");
});

test("filterStocktakes by entity, status and keyword", () => {
  const list = [
    { id: 1, stocktake_no: "ST20261229001", entity_id: 1, warehouse_id: 1, warehouse_name: "常州仓", stocktake_date: "2026-12-29", status: "draft", journal_entry_id: null, note: "复盘", lines: [{ item_id: 1, sku_code: "2020240528006", item_name: "挂耳", book_qty: "0", actual_qty: "3", diff_qty: "3", unit_cost: "10", diff_cost: "30", reason: "补差" }] },
    { id: 2, stocktake_no: "ST20261228001", entity_id: 1, warehouse_id: 2, warehouse_name: "工厂仓", stocktake_date: "2026-12-28", status: "confirmed", journal_entry_id: 9, note: "", lines: [] },
    { id: 3, stocktake_no: "ST20261227001", entity_id: 2, warehouse_id: 3, warehouse_name: "上海仓", stocktake_date: "2026-12-27", status: "draft", journal_entry_id: null, note: "", lines: [] },
  ];
  assert.equal(filterStocktakes(list, { entityId: 1 }).length, 2);
  assert.equal(filterStocktakes(list, { entityId: 1, status: "draft" }).length, 1);
  assert.equal(filterStocktakes(list, { entityId: 1, keyword: "2020240528006" }).length, 1);
  assert.equal(filterStocktakes(list, { entityId: 1, keyword: "工厂" }).length, 1);
  assert.equal(filterStocktakes(list, { entityId: 1, keyword: "not-found" }).length, 0);
});

test("todayDate formats local calendar date", () => {
  assert.equal(todayDate(new Date(2026, 11, 29)), "2026-12-29");
  assert.equal(todayDate(new Date(2026, 0, 5)), "2026-01-05");
});
