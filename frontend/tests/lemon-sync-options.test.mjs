import test from "node:test";
import assert from "node:assert/strict";
import {
  buildLemonSyncQueuePayload,
  DEFAULT_LEMON_SYNC_OPTIONS,
} from "../src/modules/treasury/lemonSyncOptions.ts";

test("一键取票默认使用增量拉取且默认不强制重扫全量历史月份", () => {
  assert.equal(DEFAULT_LEMON_SYNC_OPTIONS.mode, "incremental");
  assert.equal(DEFAULT_LEMON_SYNC_OPTIONS.recheckMonths, 2);
  assert.equal(DEFAULT_LEMON_SYNC_OPTIONS.syncBoth, true);
  assert.equal(DEFAULT_LEMON_SYNC_OPTIONS.forceAll, false);
});

test("默认增量模式生成增量补齐与复查近 2 期请求载荷", () => {
  const payload = buildLemonSyncQueuePayload({
    entityId: 1,
    mode: "incremental",
    direction: "input",
    syncBoth: DEFAULT_LEMON_SYNC_OPTIONS.syncBoth,
    recheckMonths: DEFAULT_LEMON_SYNC_OPTIONS.recheckMonths,
    forceAll: DEFAULT_LEMON_SYNC_OPTIONS.forceAll,
  });
  assert.deepEqual(payload, {
    entity_id: 1,
    mode: "incremental",
    months: 2,
    direction: "both",
    confirmed: true,
  });
});

test("切换全部期间模式时默认走智能补漏，用户显式开启 forceAll 才强制全量重扫", () => {
  const smartBackfill = buildLemonSyncQueuePayload({
    entityId: 1,
    mode: "all",
    direction: "input",
    syncBoth: true,
    recheckMonths: 2,
    forceAll: DEFAULT_LEMON_SYNC_OPTIONS.forceAll,
  });
  assert.deepEqual(smartBackfill, {
    entity_id: 1,
    mode: "all",
    force_all: false,
    direction: "both",
    confirmed: true,
  });

  const explicitFullRescan = buildLemonSyncQueuePayload({
    entityId: 1,
    mode: "all",
    direction: "output",
    syncBoth: false,
    recheckMonths: 2,
    forceAll: true,
  });
  assert.deepEqual(explicitFullRescan, {
    entity_id: 1,
    mode: "all",
    force_all: true,
    direction: "output",
    confirmed: true,
  });
});

test("范围日期与范围月份模式按粒度生成对应请求载荷", () => {
  const byDate = buildLemonSyncQueuePayload({
    entityId: 2,
    mode: "range",
    direction: "input",
    syncBoth: false,
    recheckMonths: 2,
    forceAll: false,
    rangeGranularity: "date",
    startDate: "2026-12-01",
    endDate: "2026-12-28",
  });
  assert.deepEqual(byDate, {
    entity_id: 2,
    mode: "range",
    start_date: "2026-12-01",
    end_date: "2026-12-28",
    direction: "input",
    confirmed: true,
  });

  const byMonth = buildLemonSyncQueuePayload({
    entityId: 2,
    mode: "range",
    direction: "output",
    syncBoth: true,
    recheckMonths: 2,
    forceAll: false,
    rangeGranularity: "month",
    startYm: "2026-10",
    endYm: "2026-12",
  });
  assert.deepEqual(byMonth, {
    entity_id: 2,
    mode: "range",
    start_ym: "2026-10",
    end_ym: "2026-12",
    direction: "both",
    confirmed: true,
  });
});
