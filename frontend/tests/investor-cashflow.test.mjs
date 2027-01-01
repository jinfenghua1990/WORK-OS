import assert from "node:assert/strict";
import test from "node:test";
import {
  buildInvestorCashflowCsv,
  buildInvestorSummaryCsv,
  filterCashflowEntries,
  formatMoney2,
  formatUnits2,
  summarizeFilteredEntries,
  toUnits4,
} from "../src/modules/projects/investorCashflowUtils.ts";

const sampleEntries = [
  {
    entry_key: "manual-receipt-1",
    funding_id: 1,
    investor_name: "投资人甲",
    investor_party_id: 10,
    investor_party_name: "甲投资公司",
    payout_id: null,
    finance_link_id: null,
    direction: "in",
    category: "manual_receipt",
    category_label: "历史手工到账（非核对）",
    occurred_on: "2026-12-01",
    planned_on: null,
    tx_date: null,
    currency: "CNY",
    inflow_amount: "30000.0000",
    outflow_amount: "0.0000",
    verified_inflow_delta: "0",
    verified_outflow_delta: "0",
    state: "manual_unverified",
    state_label: "手工登记（非核对）",
    counts_in_balance: false,
    bank_tx_id: null,
    bank_reference: null,
    bank_account_name: "手工台账",
    counterparty: "投资人甲",
    accounts: [],
    journal_entry_id: null,
    journal_entry_no: null,
    journal_period_ym: null,
    preview_kind: null,
    preview_target_id: null,
    note: "历史登记",
    investor_running_principal: "0",
    investor_running_net_cash: "0",
    project_running_net_cash: "0",
  },
  {
    entry_key: "inflow-link-1",
    funding_id: 1,
    investor_name: "投资人甲",
    investor_party_id: 10,
    investor_party_name: "甲投资公司",
    payout_id: null,
    finance_link_id: 1,
    direction: "in",
    category: "funding_inflow",
    category_label: "出资到账（银行核对）",
    occurred_on: "2026-12-02",
    planned_on: null,
    tx_date: "2026-12-02",
    currency: "CNY",
    inflow_amount: "100000.0050",
    outflow_amount: "0.0000",
    verified_inflow_delta: "100000.0050",
    verified_outflow_delta: "0",
    state: "verified",
    state_label: "银行已核对",
    counts_in_balance: true,
    bank_tx_id: 101,
    bank_reference: "BNK-01",
    bank_account_name: "招行基本户",
    counterparty: "甲投资公司",
    accounts: [{ code: "2241", name: "其他应付款" }],
    journal_entry_id: 501,
    journal_entry_no: "记-202612-001",
    journal_period_ym: "2026-12",
    preview_kind: "funding",
    preview_target_id: 1,
    note: "=SUM(A1:A2)首期出资",
    investor_running_principal: "100000.0050",
    investor_running_net_cash: "100000.0050",
    project_running_net_cash: "100000.0050",
  },
  {
    entry_key: "payout-1",
    funding_id: 1,
    investor_name: "投资人甲",
    investor_party_id: 10,
    investor_party_name: "甲投资公司",
    payout_id: 21,
    finance_link_id: 2,
    direction: "out",
    category: "principal_return",
    category_label: "投入本金退回",
    occurred_on: "2026-12-10",
    planned_on: "2026-12-09",
    tx_date: "2026-12-10",
    currency: "CNY",
    inflow_amount: "0.0000",
    outflow_amount: "40000.0000",
    verified_inflow_delta: "0",
    verified_outflow_delta: "40000.0000",
    state: "verified",
    state_label: "银行已核对",
    counts_in_balance: true,
    bank_tx_id: 102,
    bank_reference: "BNK-02",
    bank_account_name: "招行基本户",
    counterparty: "甲投资公司",
    accounts: [{ code: "2241", name: "其他应付款" }],
    journal_entry_id: 502,
    journal_entry_no: "记-202612-002",
    journal_period_ym: "2026-12",
    preview_kind: "payout",
    preview_target_id: 21,
    note: "退本金",
    investor_running_principal: "60000.0050",
    investor_running_net_cash: "60000.0050",
    project_running_net_cash: "60000.0050",
  },
  {
    entry_key: "payout-2",
    funding_id: 1,
    investor_name: "投资人甲",
    investor_party_id: 10,
    investor_party_name: "甲投资公司",
    payout_id: 22,
    finance_link_id: null,
    direction: "out",
    category: "profit_distribution",
    category_label: "利润分配支出",
    occurred_on: "2026-12-18",
    planned_on: "2026-12-18",
    tx_date: null,
    currency: "CNY",
    inflow_amount: "0.0000",
    outflow_amount: "12000.0000",
    verified_inflow_delta: "0",
    verified_outflow_delta: "0",
    state: "unmatched",
    state_label: "待核对付款",
    counts_in_balance: false,
    bank_tx_id: null,
    bank_reference: null,
    bank_account_name: null,
    counterparty: "甲投资公司",
    accounts: [],
    journal_entry_id: null,
    journal_entry_no: null,
    journal_period_ym: null,
    preview_kind: null,
    preview_target_id: null,
    note: "待付利润",
    investor_running_principal: "60000.0050",
    investor_running_net_cash: "60000.0050",
    project_running_net_cash: "60000.0050",
  },
  {
    entry_key: "payout-3",
    funding_id: 1,
    investor_name: "投资人甲",
    investor_party_id: 10,
    investor_party_name: "甲投资公司",
    payout_id: 23,
    finance_link_id: null,
    direction: "out",
    category: "principal_return",
    category_label: "投入本金退回",
    occurred_on: "2026-12-15",
    planned_on: "2026-12-15",
    tx_date: null,
    currency: "CNY",
    inflow_amount: "0.0000",
    outflow_amount: "5000.0000",
    verified_inflow_delta: "0",
    verified_outflow_delta: "0",
    state: "cancelled",
    state_label: "已取消",
    counts_in_balance: false,
    bank_tx_id: null,
    bank_reference: null,
    bank_account_name: null,
    counterparty: "甲投资公司",
    accounts: [],
    journal_entry_id: null,
    journal_entry_no: null,
    journal_period_ym: null,
    preview_kind: null,
    preview_target_id: null,
    note: "已取消",
    investor_running_principal: "60000.0050",
    investor_running_net_cash: "60000.0050",
    project_running_net_cash: "60000.0050",
  },
];

test("exact 4-decimal BigInt conversion and 2-decimal formatting", () => {
  assert.equal(toUnits4("100000.0050"), 1000000050n);
  assert.equal(formatUnits2(toUnits4("100000.0050")), "100,000.01");
  assert.equal(formatMoney2("-1234.56", "CNY"), "CNY -1,234.56");
  assert.equal(formatMoney2(null, "CNY"), "—");
});

test("filterCashflowEntries hides cancelled by default and filters by direction, state, date and keyword", () => {
  const active = filterCashflowEntries(sampleEntries, { stateScope: "active" });
  assert.equal(active.length, 4);
  assert.equal(active.some((e) => e.state === "cancelled"), false);

  const verifiedOnly = filterCashflowEntries(sampleEntries, { stateScope: "verified" });
  assert.deepEqual(
    verifiedOnly.map((e) => e.entry_key),
    ["inflow-link-1", "payout-1"],
  );

  const byKeyword = filterCashflowEntries(sampleEntries, { keyword: "记-202612-002" });
  assert.deepEqual(
    byKeyword.map((e) => e.entry_key),
    ["payout-1"],
  );

  const byDate = filterCashflowEntries(sampleEntries, { dateFrom: "2026-12-02", dateTo: "2026-12-10" });
  assert.deepEqual(
    byDate.map((e) => e.entry_key),
    ["inflow-link-1", "payout-1"],
  );
});

test("summarizeFilteredEntries excludes manual receipts, pending payouts and cancelled payouts from verified totals", () => {
  const summary = summarizeFilteredEntries(sampleEntries);
  assert.equal(summary.verifiedCount, 2);
  assert.equal(summary.nonVerifiedCount, 2);
  assert.equal(summary.verifiedIn, "100,000.01");
  assert.equal(summary.verifiedOut, "40,000.00");
  assert.equal(summary.verifiedNet, "60,000.01");
  assert.equal(summary.pendingPlannedOut, "12,000.00");
  assert.equal(summary.manualIn, "30,000.00");
});

test("buildInvestorCashflowCsv escapes formula injection and preserves direction columns", () => {
  const csv = buildInvestorCashflowCsv("ZH-20270101", "学术年会", sampleEntries.slice(1, 3));
  assert.match(csv, /"'=SUM\(A1:A2\)首期出资"/);
  assert.match(csv, /"流入","出资到账（银行核对）","100000\.01","0\.00","是"/);
  assert.match(csv, /"流出","投入本金退回","0\.00","40000\.00","是"/);
});

test("buildInvestorSummaryCsv formats per-investor totals and arrival labels safely", () => {
  const csv = buildInvestorSummaryCsv("ZH-20270101", "学术年会", "CNY", [
    {
      funding_id: 1,
      investor_name: "投资人甲",
      investor_party_id: 10,
      investor_party_name: "甲投资公司",
      share_note: "+按协议优先退本",
      note: "",
      committed_amount: "200000.0000",
      arrival_status: "partial",
      finance_state: "verified",
      verified_inflow: "150000.0000",
      verified_outstanding: "50000.0000",
      manual_receipt_amount: "0",
      principal_return_planned: "60000.0000",
      principal_return_verified: "60000.0000",
      remaining_principal: "90000.0000",
      profit_distribution_planned: "10000.0000",
      profit_distribution_verified: "10000.0000",
      verified_outflow: "70000.0000",
      verified_net_cash: "80000.0000",
      payout_pending_count: 0,
      inflow_count: 1,
      manual_receipt_count: 0,
      outflow_count: 2,
      editable: false,
    },
  ]);
  assert.match(csv, /"部分到账","200000\.00","150000\.00","50000\.00"/);
  assert.match(csv, /"90000\.00","10000\.00","10000\.00","70000\.00","80000\.00"/);
  assert.match(csv, /"'\+按协议优先退本"/);
});
