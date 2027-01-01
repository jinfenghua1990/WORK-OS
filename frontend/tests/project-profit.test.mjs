import assert from "node:assert/strict";
import test from "node:test";
import {
  buildProjectProfitCsv,
  rowMarginPct,
  summarizeProjectProfits,
} from "../src/modules/overview/projectProfitUtils.ts";

const sampleRows = [
  {
    id: 1,
    project_no: "ZH-20261201",
    name: "=年度学术大会",
    entity_name: "上海主体",
    starts_on: "2026-12-01",
    budget_currency: "CNY",
    accounting_currency: "CNY",
    accounting_line_count: 5,
    accounting_revenue: "100000.0000",
    accounting_expense: "60000.0000",
    accounting_profit: "40000.0000",
  },
  {
    id: 2,
    project_no: "ZH-20261215",
    name: "欧洲分站会",
    entity_name: "欧洲主体",
    starts_on: "2026-12-15",
    budget_currency: "EUR",
    accounting_currency: "EUR",
    accounting_line_count: 3,
    accounting_revenue: "20000.0000",
    accounting_expense: "25000.0000",
    accounting_profit: "-5000.0000",
  },
  {
    id: 3,
    project_no: "ZH-20270110",
    name: "筹备中未入账会议",
    entity_name: "上海主体",
    starts_on: "2027-01-10",
    budget_currency: "CNY",
    accounting_currency: "CNY",
    accounting_line_count: 0,
    accounting_revenue: null,
    accounting_expense: null,
    accounting_profit: null,
  },
];

test("summarizeProjectProfits keeps currencies isolated and excludes unbooked projects", () => {
  const result = summarizeProjectProfits(sampleRows);
  assert.equal(result.totalCount, 3);
  assert.equal(result.bookedCount, 2);
  assert.equal(result.unbookedCount, 1);
  assert.equal(result.byCurrency.length, 2);

  const cny = result.byCurrency.find((g) => g.currency === "CNY");
  const eur = result.byCurrency.find((g) => g.currency === "EUR");
  assert.equal(cny?.revenue, "100,000.00");
  assert.equal(cny?.expense, "60,000.00");
  assert.equal(cny?.profit, "40,000.00");
  assert.equal(cny?.marginPct, "40.00%");

  assert.equal(eur?.revenue, "20,000.00");
  assert.equal(eur?.expense, "25,000.00");
  assert.equal(eur?.profit, "-5,000.00");
  assert.equal(eur?.marginPct, "-25.00%");
});

test("rowMarginPct returns null when unbooked or revenue <= 0", () => {
  assert.equal(rowMarginPct(sampleRows[0]), "40.00%");
  assert.equal(rowMarginPct(sampleRows[1]), "-25.00%");
  assert.equal(rowMarginPct(sampleRows[2]), null);
  assert.equal(
    rowMarginPct({ ...sampleRows[0], accounting_revenue: "0.0000", accounting_profit: "-100.0000" }),
    null,
  );
});

test("buildProjectProfitCsv escapes formulas and marks unbooked rows clearly", () => {
  const csv = buildProjectProfitCsv(sampleRows);
  assert.match(csv, /"'=年度学术大会"/);
  assert.match(csv, /"100000\.00","60000\.00","40000\.00","40\.00%","5"/);
  assert.match(csv, /"未入账","未入账","未入账","—","0"/);
});
