import assert from "node:assert/strict";
import test from "node:test";
import {
  buildInvestorCashflowCsv,
  buildInvestorStatementHtml,
  buildInvestorSummaryCsv,
  buildPooledExpenseCsv,
  filterCashflowEntries,
  filterPooledExpenses,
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
  assert.match(csv, /"部分到账","200000\.00","150000\.00","","","50000\.00"/);
  assert.match(csv, /"90000\.00","10000\.00","10000\.00","70000\.00","80000\.00"/);
  assert.match(csv, /"'\+按协议优先退本"/);
});

test("filterPooledExpenses matches pure and mixed project_fund expenses and exports safe CSV", () => {
  const expenses = [
    {
      expense_id: 1,
      incurred_on: "2027-04-10",
      category: "booth",
      description: "=特装展位搭建",
      payer_type: "project_fund",
      payer_user_name: null,
      contract_id: 10,
      contract_no: "EXP-001",
      contract_name: "搭建合同",
      session_id: null,
      amount: "80000.0000",
      project_fund_amount: "80000.0000",
      paid_amount: "60000.0000",
      self_paid_amount: "0",
      unpaid_amount: "20000.0000",
      finance_state: "partial_payment",
      reference_state: "pending",
      invoice_nos: ["INV-8001"],
      bank_references: ["BNK-801"],
      note: "",
    },
    {
      expense_id: 2,
      incurred_on: "2027-04-12",
      category: "venue",
      description: "展馆场地费",
      payer_type: "mixed",
      payer_user_name: null,
      contract_id: null,
      contract_no: null,
      contract_name: null,
      session_id: null,
      amount: "20000.0000",
      project_fund_amount: "15000.0000",
      paid_amount: "15000.0000",
      self_paid_amount: "0",
      unpaid_amount: "5000.0000",
      finance_state: "partial_payment",
      reference_state: "pending",
      invoice_nos: [],
      bank_references: [],
      note: "",
    },
    {
      expense_id: 3,
      incurred_on: "2027-04-15",
      category: "travel",
      description: "差旅机票",
      payer_type: "employee",
      payer_user_name: "张三",
      contract_id: null,
      contract_no: null,
      contract_name: null,
      session_id: null,
      amount: "3000.0000",
      project_fund_amount: "0",
      paid_amount: "0",
      self_paid_amount: "0",
      unpaid_amount: "3000.0000",
      finance_state: "awaiting_submission",
      reference_state: "pending",
      invoice_nos: [],
      bank_references: [],
      note: "",
    },
  ];

  const pfOnly = filterPooledExpenses(expenses, { payerType: "project_fund" });
  assert.deepEqual(
    pfOnly.map((item) => item.expense_id),
    [1, 2],
  );

  const byInvoice = filterPooledExpenses(expenses, { keyword: "INV-8001" });
  assert.deepEqual(
    byInvoice.map((item) => item.expense_id),
    [1],
  );

  const csv = buildPooledExpenseCsv("ZH-20270501", "国际咖啡展", "CNY", pfOnly, (c) => c);
  assert.match(csv, /"'=特装展位搭建"/);
  assert.match(csv, /"80000\.00","80000\.00","60000\.00","0\.00","20000\.00"/);
  assert.match(csv, /"20000\.00","15000\.00","15000\.00","0\.00","5000\.00"/);
});

test("buildInvestorStatementHtml escapes HTML, scopes single investor, and includes expense usage", () => {
  const payload = {
    project: { id: 1, project_no: "ZH-20270601", name: "精品咖啡展<A&B>", currency: "CNY", status: "executing" },
    totals: {
      investor_count: 2,
      committed_amount: "200000.0000",
      verified_inflow: "200000.0000",
      verified_outstanding: "0",
      manual_receipt_amount: "0",
      principal_return_planned: "0",
      principal_return_verified: "0",
      remaining_principal: "200000.0000",
      profit_distribution_planned: "0",
      profit_distribution_verified: "0",
      verified_outflow: "0",
      planned_pending_outflow: "0",
      verified_net_cash: "200000.0000",
      inflow_count: 2,
      outflow_count: 0,
      pending_payout_count: 0,
    },
    investors: [
      {
        funding_id: 11,
        investor_name: "甲投资<script>alert(1)</script>",
        investor_party_id: 1,
        investor_party_name: "甲公司",
        share_note: "60%",
        note: "",
        committed_amount: "120000.0000",
        arrival_status: "full",
        finance_state: "verified",
        verified_inflow: "120000.0000",
        verified_share_pct: "60.00",
        reference_expense_share: "48000.0000",
        verified_outstanding: "0",
        manual_receipt_amount: "0",
        principal_return_planned: "0",
        principal_return_verified: "0",
        remaining_principal: "120000.0000",
        profit_distribution_planned: "0",
        profit_distribution_verified: "0",
        verified_outflow: "0",
        verified_net_cash: "120000.0000",
        payout_pending_count: 0,
        inflow_count: 1,
        manual_receipt_count: 0,
        outflow_count: 0,
        editable: true,
      },
      {
        funding_id: 12,
        investor_name: "乙投资",
        investor_party_id: 2,
        investor_party_name: "乙公司",
        share_note: "40%",
        note: "",
        committed_amount: "80000.0000",
        arrival_status: "full",
        finance_state: "verified",
        verified_inflow: "80000.0000",
        verified_share_pct: "40.00",
        reference_expense_share: "32000.0000",
        verified_outstanding: "0",
        manual_receipt_amount: "0",
        principal_return_planned: "0",
        principal_return_verified: "0",
        remaining_principal: "80000.0000",
        profit_distribution_planned: "0",
        profit_distribution_verified: "0",
        verified_outflow: "0",
        verified_net_cash: "80000.0000",
        payout_pending_count: 0,
        inflow_count: 1,
        manual_receipt_count: 0,
        outflow_count: 0,
        editable: true,
      },
    ],
    entries: [
      {
        entry_key: "in-1",
        funding_id: 11,
        investor_name: "甲投资<script>alert(1)</script>",
        investor_party_name: "甲公司",
        occurred_on: "2027-06-01",
        direction: "in",
        category: "inflow_verified",
        category_label: "实缴到账",
        inflow_amount: "120000.0000",
        outflow_amount: "0",
        signed_amount: "120000.0000",
        counts_in_balance: true,
        state: "verified",
        state_label: "银行已核对",
        bank_tx_id: 1,
        bank_account_name: "招行基本户",
        bank_reference: "BNK-001",
        counterparty: "甲公司",
        accounts: [],
        journal_entry_id: 10,
        journal_entry_no: "记-202706-001",
        journal_period_ym: "2027-06",
        note: "首笔出资",
        investor_running_principal: "120000.0000",
        investor_running_net_cash: "120000.0000",
        project_running_net_cash: "120000.0000",
      },
    ],
    expense_usage: {
      summary: {
        expense_count: 1,
        expense_total: "80000.0000",
        project_fund_expense_total: "80000.0000",
        company_expense_total: "0",
        employee_expense_total: "0",
        other_expense_total: "0",
        verified_cash_paid_total: "60000.0000",
        project_fund_verified_paid: "60000.0000",
        self_paid_total: "0",
        unpaid_total: "20000.0000",
        unlinked_outflow_payments: "0",
        total_verified_spend: "60000.0000",
        verified_operating_inflow: "0",
        pool_remaining_after_project_fund_expenses: "140000.0000",
        pool_remaining_after_all_verified_expenses: "140000.0000",
        project_total_cash_balance: "140000.0000",
        expense_to_funding_ratio_pct: "40.00",
        paid_to_funding_ratio_pct: "30.00",
      },
      by_category: [
        {
          category: "booth",
          count: 1,
          total_amount: "80000.0000",
          project_fund_amount: "80000.0000",
          company_amount: "0",
          employee_amount: "0",
          other_amount: "0",
          verified_paid_amount: "60000.0000",
          self_paid_amount: "0",
          unpaid_amount: "20000.0000",
          share_of_expense_pct: "100.00",
          share_of_funding_pct: "40.00",
        },
      ],
      items: [
        {
          expense_id: 1,
          incurred_on: "2027-06-05",
          category: "booth",
          description: "展位特装",
          payer_type: "project_fund",
          payer_user_name: null,
          contract_id: null,
          contract_no: null,
          contract_name: null,
          session_id: null,
          amount: "80000.0000",
          project_fund_amount: "80000.0000",
          paid_amount: "60000.0000",
          self_paid_amount: "0",
          unpaid_amount: "20000.0000",
          finance_state: "partial_payment",
          reference_state: "pending",
          invoice_nos: ["INV-1"],
          bank_references: ["BNK-OUT-1"],
          note: "",
        },
      ],
    },
  };

  const fullHtml = buildInvestorStatementHtml({
    data: payload,
    selectedInvestorId: null,
    categoryLabelOf: (c) => (c === "booth" ? "展位搭建" : c),
    generatedAt: "2027-01-02 15:45:00",
  });
  assert.doesNotMatch(fullHtml, /<script>alert\(1\)<\/script>/);
  assert.match(fullHtml, /&lt;script&gt;alert\(1\)&lt;\/script&gt;/);
  assert.match(fullHtml, /精品咖啡展&lt;A&amp;B&gt;/);
  assert.match(fullHtml, /展位搭建/);
  assert.match(fullHtml, /140,000\.00/);
  assert.match(fullHtml, /乙投资/);

  const singleHtml = buildInvestorStatementHtml({
    data: payload,
    selectedInvestorId: 11,
    categoryLabelOf: (c) => c,
    generatedAt: "2027-01-02 15:45:00",
  });
  assert.match(singleHtml, /单个投资人/);
  assert.doesNotMatch(singleHtml, /<td>乙投资/);
});
