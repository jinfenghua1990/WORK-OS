import test from "node:test";
import assert from "node:assert/strict";
import { mergeSelectedOrderIds, parsePastedOrderNumbers } from "../src/modules/coffee/salesBillingPaste.ts";

test("Excel 单列多行粘贴：忽略表头、空行与前后空格", () => {
  const raw = "订单号\r\n\r\n  2026010100000000001  \n2026010100000000002\n";
  assert.deepEqual(parsePastedOrderNumbers(raw), {
    numbers: ["2026010100000000001", "2026010100000000002"],
    duplicateCount: 0,
    skippedHeaders: 1,
  });
});

test("Excel 多列复制粘贴：制表符分隔只取首列订单号并跳过表头", () => {
  const raw = [
    "网店订单号\t商家名称\t金额",
    "2026010100000000001\t某某旗舰店\t99.00",
    "2026010100000000002\t另一家店\t12.30",
    "ERP-0003\t\t",
  ].join("\r\n");
  assert.deepEqual(parsePastedOrderNumbers(raw), {
    numbers: ["2026010100000000001", "2026010100000000002", "ERP-0003"],
    duplicateCount: 0,
    skippedHeaders: 1,
  });
});

test("逗号、中文逗号、分号、空格混排与重复单号去重", () => {
  const raw = "ERP-1, ERP-2，ERP-3;ERP-1 ERP-4、ERP-2；ERP-5";
  assert.deepEqual(parsePastedOrderNumbers(raw), {
    numbers: ["ERP-1", "ERP-2", "ERP-3", "ERP-4", "ERP-5"],
    duplicateCount: 2,
    skippedHeaders: 0,
  });
});

test("常见表头与引号清理", () => {
  const raw = "ERP单号\n“ERP-1”\n'ERP-2'\n\"ERP-3\"\nOrder_No\nplatform_order_no";
  assert.deepEqual(parsePastedOrderNumbers(raw), {
    numbers: ["ERP-1", "ERP-2", "ERP-3"],
    duplicateCount: 0,
    skippedHeaders: 3,
  });
});

test("mergeSelectedOrderIds 合并新增与已有勾选计数", () => {
  assert.deepEqual(mergeSelectedOrderIds([1, 2], [2, 3, 4]), {
    nextIds: [1, 2, 3, 4],
    addedCount: 2,
    alreadySelectedCount: 1,
  });
  assert.deepEqual(mergeSelectedOrderIds([], []), {
    nextIds: [],
    addedCount: 0,
    alreadySelectedCount: 0,
  });
  assert.deepEqual(mergeSelectedOrderIds([3], [3, 3, 1]), {
    nextIds: [3, 1],
    addedCount: 1,
    alreadySelectedCount: 2,
  });
});
