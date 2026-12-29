import assert from "node:assert/strict";
import test from "node:test";

import {
  buildAutoDispatchPayload,
  formatAutoDispatchEmptyError,
  formatAutoDispatchSummary,
  mergeShortageSummaries,
  normalizeRandomOrderLimit,
} from "../src/modules/coffee/autoDispatch.ts";

test("normalizeRandomOrderLimit accepts positive integers and clears empty/invalid inputs", () => {
  assert.equal(normalizeRandomOrderLimit(50), 50);
  assert.equal(normalizeRandomOrderLimit(12.9), 12);
  assert.equal(normalizeRandomOrderLimit(0), null);
  assert.equal(normalizeRandomOrderLimit(-3), null);
  assert.equal(normalizeRandomOrderLimit(null), null);
  assert.equal(normalizeRandomOrderLimit(undefined), null);
});

test("buildAutoDispatchPayload builds ship_time request with cursor fields", () => {
  const first = buildAutoDispatchPayload({
    entityId: 1,
    warehouseId: 3,
    strategy: "ship_time",
  });
  assert.equal(first.dispatch_mode, "ship_time");
  assert.equal(first.allow_negative, false);
  assert.equal(first.use_order_quantity, true);
  assert.equal(first.max_orders, 200);
  assert.equal("after_ship_time" in first, false);

  const next = buildAutoDispatchPayload({
    entityId: 1,
    warehouseId: 3,
    strategy: "ship_time",
    cursorDate: "2026-08-05",
    cursorShipTime: "2026-08-05T14:30:00",
    cursorId: 42,
  });
  assert.equal(next.after_order_date, "2026-08-05");
  assert.equal(next.after_ship_time, "2026-08-05T14:30:00");
  assert.equal(next.after_order_id, 42);
});

test("buildAutoDispatchPayload builds random request with seed, excludes, and remaining quota", () => {
  const payload = buildAutoDispatchPayload({
    entityId: 2,
    warehouseId: 5,
    strategy: "random",
    randomSeed: 12345,
    excludeOrderIds: [10, 20],
    remainingQuota: 35,
  });
  assert.equal(payload.dispatch_mode, "random");
  assert.equal(payload.random_seed, 12345);
  assert.deepEqual(payload.exclude_order_ids, [10, 20]);
  assert.equal(payload.target_dispatch_count, 35);
  assert.equal(payload.allow_negative, false);

  const unlimited = buildAutoDispatchPayload({
    entityId: 2,
    warehouseId: 5,
    strategy: "random",
    randomSeed: 99,
    remainingQuota: null,
  });
  assert.equal("target_dispatch_count" in unlimited, false);
  assert.equal("exclude_order_ids" in unlimited, false);
});

test("mergeShortageSummaries merges cross-batch SKU shortages accurately and preserves latest available_qty", () => {
  const batch1 = [
    {
      sku_code: "2020240528006",
      item_name: "挂耳咖啡礼盒",
      skipped_order_count: 2,
      needed_qty: "10",
      available_qty: "2",
      short_qty: "8",
      has_date_mismatch: false,
    },
    {
      sku_code: "SKU-LATE",
      item_name: "冷萃浓缩液",
      skipped_order_count: 1,
      needed_qty: "4",
      available_qty: "10",
      short_qty: "4",
      has_date_mismatch: true,
    },
  ];
  const batch2 = [
    {
      sku_code: "2020240528006",
      item_name: "挂耳咖啡礼盒",
      skipped_order_count: 1,
      needed_qty: "4",
      available_qty: "2",
      short_qty: "2",
      has_date_mismatch: false,
    },
    {
      sku_code: "SKU-LATE",
      item_name: "冷萃浓缩液",
      skipped_order_count: 1,
      needed_qty: "3",
      available_qty: "10",
      short_qty: "3",
      has_date_mismatch: false,
    },
  ];

  const merged = mergeShortageSummaries(batch1, batch2);
  assert.equal(merged.length, 2);
  // 2020240528006 has higher short_qty (14 - 2 = 12) so it sorts first
  assert.deepEqual(merged[0], {
    sku_code: "2020240528006",
    item_name: "挂耳咖啡礼盒",
    skipped_order_count: 3,
    needed_qty: "14",
    available_qty: "2",
    short_qty: "12",
    has_date_mismatch: false,
  });
  // SKU-LATE retains has_date_mismatch=true and sums date-aware deficit (4 + 3 = 7)
  assert.deepEqual(merged[1], {
    sku_code: "SKU-LATE",
    item_name: "冷萃浓缩液",
    skipped_order_count: 2,
    needed_qty: "7",
    available_qty: "10",
    short_qty: "7",
    has_date_mismatch: true,
  });
});

test("formatAutoDispatchSummary and formatAutoDispatchEmptyError cover both ship_time and random shortage skips", () => {
  const shipSummary = formatAutoDispatchSummary({
    strategy: "ship_time",
    dispatched: 625,
    skipped: 3,
    skippedInsufficient: 3,
    glSkippedClosed: 0,
    stoppedEarly: false,
    shortageSkuCount: 1,
  });
  assert.equal(
    shipSummary,
    "按系统发货时间自动出库完成：已出库 625 单，跳过 3 单（库存不足/不可出库 3 单），涉及 1 个缺货 SKU",
  );

  const randMsg = formatAutoDispatchSummary({
    strategy: "random",
    dispatched: 18,
    skipped: 7,
    skippedInsufficient: 5,
    glSkippedClosed: 2,
    stoppedEarly: false,
    shortageSkuCount: 2,
  });
  assert.match(randMsg, /随机出库完成：已出库 18 单/);
  assert.match(randMsg, /跳过 7 单（库存不足\/不可出库 5 单，其余状态跳过 2 单）/);
  assert.match(randMsg, /涉及 2 个缺货 SKU/);
  assert.match(randMsg, /2 单归属已关账期间/);

  const shipStopped = formatAutoDispatchSummary({
    strategy: "ship_time",
    dispatched: 200,
    skipped: 1,
    skippedInsufficient: 0,
    glSkippedClosed: 0,
    stoppedEarly: true,
  });
  assert.equal(shipStopped, "已停止后续批次：按系统发货时间已出库 200 单，跳过 1 单");

  const shipEmpty = formatAutoDispatchEmptyError({
    strategy: "ship_time",
    skipped: 12,
    skippedInsufficient: 10,
  });
  assert.match(shipEmpty, /共扫描跳过 12 单（其中库存不足\/入库日期晚于出库日等不可出库 10 单）/);
});
