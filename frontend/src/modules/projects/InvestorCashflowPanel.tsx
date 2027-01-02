import { Alert, Button, Card, Col, Empty, Input, Modal, Popconfirm, Progress, Row, Select, Space, Table, Tabs, Tag } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { JournalVoucherPreviewModal } from "../treasury/JournalVoucherPreviewModal";
import { detailRow, projectBase, ScopedBankPreview, type DetailRow } from "./DetailPreviews";
import { FundingSettlement } from "./FundingSettlement";
import { categoryName, cats } from "./projectMeta";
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
  type CashflowFilter,
  type InvestorCashflowEntry,
  type InvestorCashflowResponse,
  type InvestorSummaryRow,
  type PooledExpenseCategoryRow,
  type PooledExpenseFilter,
  type PooledExpenseItem,
} from "./investorCashflowUtils";

const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));

const ARRIVAL_TAG: Record<string, { label: string; color: string }> = {
  full: { label: "足额到账", color: "green" },
  partial: { label: "部分到账", color: "orange" },
  unmatched: { label: "待核对到账", color: "default" },
  excess: { label: "超认缴到账", color: "purple" },
  needs_review: { label: "来源需复核", color: "red" },
  verified: { label: "银行已核对", color: "green" },
};

const ENTRY_STATE_TAG: Record<string, { label: string; color: string }> = {
  verified: { label: "银行已核对", color: "green" },
  unmatched: { label: "待核对付款", color: "orange" },
  invalid: { label: "来源需复核", color: "red" },
  manual_unverified: { label: "手工登记（非核对）", color: "gold" },
  cancelled: { label: "已取消", color: "default" },
};

const EXPENSE_PAYER_TAG: Record<string, { label: string; color: string }> = {
  project_fund: { label: "项目资金支付", color: "purple" },
  company: { label: "公司支付", color: "blue" },
  employee: { label: "个人垫付", color: "orange" },
  mixed: { label: "混合分摊", color: "cyan" },
  other: { label: "其他", color: "default" },
};

const EXPENSE_FIN_STATE: Record<string, { label: string; color: string }> = {
  verified: { label: "已核对付款", color: "green" },
  reimbursed: { label: "已核销报销", color: "green" },
  partial_payment: { label: "部分付款", color: "orange" },
  partial_settlement: { label: "部分核销", color: "orange" },
  self_paid: { label: "个人承担", color: "default" },
  needs_review: { label: "需复核", color: "red" },
  invalid: { label: "来源失效", color: "red" },
  pending_approval: { label: "待审核", color: "orange" },
  awaiting_payment: { label: "待支付", color: "orange" },
  awaiting_submission: { label: "待提交报销", color: "orange" },
  unmatched: { label: "待核对", color: "default" },
};

export function InvestorCashflowPanel({
  projectId,
  entityId,
  revision,
  canEditFunding,
  canEditExpense = false,
  canFinance,
  onCreateFunding,
  onCreateProjectFundExpense,
  onOpenExpenseDetail,
  onEditFunding,
  onOpenFundingDetail,
  onMutated,
}: {
  projectId: number;
  entityId: number;
  revision: number;
  canEditFunding: boolean;
  canEditExpense?: boolean;
  canFinance: boolean;
  onCreateFunding: () => void;
  onCreateProjectFundExpense?: () => void;
  onOpenExpenseDetail?: (expenseId: number) => void;
  onEditFunding: (funding: DetailRow) => void;
  onOpenFundingDetail: (funding: DetailRow) => void;
  onMutated: () => void;
}) {
  const [data, setData] = useState<InvestorCashflowResponse | null>(null);
  const [fundingsRaw, setFundingsRaw] = useState<DetailRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [localRev, setLocalRev] = useState(0);

  // Filters
  const [selectedInvestorId, setSelectedInvestorId] = useState<number | null>(null);
  const [direction, setDirection] = useState< NonNullable<CashflowFilter["direction"]> >("all");
  const [category, setCategory] = useState< NonNullable<CashflowFilter["category"]> >("all");
  const [stateScope, setStateScope] = useState< NonNullable<CashflowFilter["stateScope"]> >("active");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [keyword, setKeyword] = useState("");

  // Previews
  const [bankPreviewPath, setBankPreviewPath] = useState<string | null>(null);
  const [voucherPreview, setVoucherPreview] = useState<{ id: number; period: string | null } | null>(null);

  // Pooled expense usage filters
  const [expenseViewTab, setExpenseViewTab] = useState<"by-category" | "items">("by-category");
  const [expensePayerFilter, setExpensePayerFilter] = useState<NonNullable<PooledExpenseFilter["payerType"]>>("all");
  const [expenseCategoryFilter, setExpenseCategoryFilter] = useState<string | null>(null);
  const [expenseDateFrom, setExpenseDateFrom] = useState("");
  const [expenseDateTo, setExpenseDateTo] = useState("");
  const [expenseKeyword, setExpenseKeyword] = useState("");

  const load = useCallback(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    Promise.all([
      apiFetch<InvestorCashflowResponse>(`${projectBase}/projects/${projectId}/funding-cashflow`, {
        signal: controller.signal,
      }),
      apiFetch<DetailRow[]>(`${projectBase}/projects/${projectId}/fundings`, {
        signal: controller.signal,
      }),
    ])
      .then(([cashflowRes, fundingList]) => {
        if (controller.signal.aborted) return;
        setData(cashflowRes);
        setFundingsRaw(fundingList);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(msg(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [projectId, revision, localRev]);

  useEffect(() => {
    return load();
  }, [load]);

  const currency = data?.project.currency ?? "CNY";
  const fundingMap = useMemo(() => {
    const map = new Map<number, DetailRow>();
    for (const row of fundingsRaw) {
      map.set(Number(row.id), row);
    }
    return map;
  }, [fundingsRaw]);

  const filteredEntries = useMemo(
    () =>
      filterCashflowEntries(data?.entries ?? [], {
        fundingId: selectedInvestorId,
        direction,
        category,
        stateScope,
        dateFrom,
        dateTo,
        keyword,
      }),
    [data?.entries, selectedInvestorId, direction, category, stateScope, dateFrom, dateTo, keyword],
  );

  const entrySummary = useMemo(() => summarizeFilteredEntries(filteredEntries), [filteredEntries]);

  const expenseUsage = data?.expense_usage;
  const filteredExpenses = useMemo(
    () =>
      filterPooledExpenses(expenseUsage?.items ?? [], {
        payerType: expensePayerFilter,
        category: expenseCategoryFilter,
        dateFrom: expenseDateFrom,
        dateTo: expenseDateTo,
        keyword: expenseKeyword,
      }),
    [expenseUsage?.items, expensePayerFilter, expenseCategoryFilter, expenseDateFrom, expenseDateTo, expenseKeyword],
  );

  const filteredExpenseSums = useMemo(() => {
    const sum = (field: keyof PooledExpenseItem) =>
      formatUnits2(filteredExpenses.reduce((acc, row) => acc + toUnits4(row[field]), 0n));
    return {
      amount: sum("amount"),
      projectFund: sum("project_fund_amount"),
      paid: sum("paid_amount"),
      unpaid: sum("unpaid_amount"),
    };
  }, [filteredExpenses]);

  const investorSums = useMemo(() => {
    const list = data?.investors ?? [];
    const sum = (field: keyof InvestorSummaryRow) =>
      formatUnits2(list.reduce((acc, row) => acc + toUnits4(row[field]), 0n));
    return {
      committed: sum("committed_amount"),
      verifiedIn: sum("verified_inflow"),
      outstanding: sum("verified_outstanding"),
      prVerified: sum("principal_return_verified"),
      remainingPrincipal: sum("remaining_principal"),
      pdVerified: sum("profit_distribution_verified"),
      verifiedOut: sum("verified_outflow"),
      netCash: sum("verified_net_cash"),
      refExpense: list.some((r) => r.reference_expense_share != null)
        ? sum("reference_expense_share")
        : "—",
      pendingCount: list.reduce((acc, row) => acc + Number(row.payout_pending_count ?? 0), 0),
    };
  }, [data?.investors]);

  function openFundingModal(fundingId: number) {
    const found = fundingMap.get(fundingId);
    if (found) onOpenFundingDetail(found);
  }

  async function removeFunding(fundingId: number) {
    try {
      setError("");
      await apiFetch(`${projectBase}/fundings/${fundingId}`, { method: "DELETE" });
      if (selectedInvestorId === fundingId) setSelectedInvestorId(null);
      setLocalRev((n) => n + 1);
      onMutated();
    } catch (e) {
      setError(msg(e));
    }
  }

  function exportStatement() {
    if (!data) return;
    const html = buildInvestorStatementHtml({
      data,
      selectedInvestorId,
      categoryLabelOf: (code) => categoryName(code),
    });
    const suffix = selectedInvestorId
      ? `-${data.investors.find((i) => i.funding_id === selectedInvestorId)?.investor_name ?? selectedInvestorId}`
      : "";
    const win = window.open("", "_blank");
    if (win) {
      win.document.open();
      win.document.write(html);
      win.document.close();
      return;
    }
    // Fallback if browser blocks popups: download as standalone offline HTML statement.
    const blob = new Blob([html], { type: "text/html;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${data.project.project_no}-投资人对账单${suffix}.html`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportSummaryCsv() {
    if (!data) return;
    const csv = buildInvestorSummaryCsv(data.project.project_no, data.project.name, currency, data.investors);
    const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${data.project.project_no}-投资人资金汇总.csv`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportExpenseCsv() {
    if (!data) return;
    const csv = buildPooledExpenseCsv(
      data.project.project_no,
      data.project.name,
      currency,
      filteredExpenses,
      (code) => categoryName(code),
    );
    const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${data.project.project_no}-投资资金投入费用明细.csv`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportCsv() {
    if (!data) return;
    const csv = buildInvestorCashflowCsv(data.project.project_no, data.project.name, filteredEntries);
    const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    const suffix = selectedInvestorId
      ? `-${data.investors.find((i) => i.funding_id === selectedInvestorId)?.investor_name ?? selectedInvestorId}`
      : "";
    a.download = `${data.project.project_no}-投资人资金收支明细${suffix}.csv`;
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const totals = data?.totals;
  const hasManual = totals ? toUnits4(totals.manual_receipt_amount) > 0n : false;
  const hasPendingOut = totals ? toUnits4(totals.planned_pending_outflow) > 0n : false;
  const netCashUnits = totals ? toUnits4(totals.verified_net_cash) : 0n;
  const remainingPrincipalUnits = totals ? toUnits4(totals.remaining_principal) : 0n;

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      {error && <Alert type="error" showIcon closable onClose={() => setError("")} message={error} />}

      {/* Top KPI Cards — WORK-OS UI V1.0 (24px bold tabular-nums + semantic colors) */}
      <Row gutter={[12, 12]}>
        <Col xs={24} sm={12} lg={5}>
          <div className="card kpi-card" style={{ height: "100%" }}>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
              认缴出资总额（{totals?.investor_count ?? 0} 位投资人）
            </div>
            <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-ink)" }}>
              {totals ? formatMoney2(totals.committed_amount, currency) : "—"}
            </div>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
              未到账认缴：{totals ? formatMoney2(totals.verified_outstanding, currency) : "—"}
            </div>
          </div>
        </Col>
        <Col xs={24} sm={12} lg={5}>
          <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-blue)" }}>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
              已核对资金总流入（银行到账）
            </div>
            <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-income-text)" }}>
              {totals ? formatMoney2(totals.verified_inflow, currency) : "—"}
            </div>
            <div style={{ fontSize: "var(--wos-size-caption)", color: hasManual ? "var(--wos-review-text)" : "var(--text-muted)", marginTop: 4 }}>
              {hasManual
                ? `另有手工登记 ${formatMoney2(totals?.manual_receipt_amount, currency)} 未计入`
                : "仅统计财务已过账负债/权益来款"}
            </div>
          </div>
        </Col>
        <Col xs={24} sm={12} lg={5}>
          <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-orange)" }}>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
              已核对资金总流出（退本 + 分红）
            </div>
            <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-cost-text)" }}>
              {totals ? formatMoney2(totals.verified_outflow, currency) : "—"}
            </div>
            <div style={{ fontSize: "var(--wos-size-caption)", color: hasPendingOut ? "var(--wos-review-text)" : "var(--text-muted)", marginTop: 4 }}>
              退本 {totals ? formatUnits2(toUnits4(totals.principal_return_verified)) : "0.00"} · 分红{" "}
              {totals ? formatUnits2(toUnits4(totals.profit_distribution_verified)) : "0.00"}
              {hasPendingOut ? `（待付 ${formatUnits2(toUnits4(totals?.planned_pending_outflow))}）` : ""}
            </div>
          </div>
        </Col>
        <Col xs={24} sm={12} lg={4}>
          <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-purple)" }}>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>尚未退回本金余额</div>
            <div
              className="kpi-value mono-num"
              style={{
                marginTop: 4,
                color: remainingPrincipalUnits === 0n ? "var(--wos-profit-text)" : "var(--wos-domain-ink)",
              }}
            >
              {totals ? formatMoney2(totals.remaining_principal, currency) : "—"}
            </div>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
              计划退本：{totals ? formatMoney2(totals.principal_return_planned, currency) : "—"}
            </div>
          </div>
        </Col>
        <Col xs={24} sm={24} lg={5}>
          <div
            className="card kpi-card"
            style={{
              height: "100%",
              borderTopColor: netCashUnits < 0n ? "var(--wos-red)" : "var(--wos-green)",
            }}
          >
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
              合作资金净留存余额（流入 − 流出）
            </div>
            <div
              className="kpi-value mono-num"
              style={{
                marginTop: 4,
                color: netCashUnits < 0n ? "var(--wos-loss-text)" : "var(--wos-profit-text)",
              }}
            >
              {totals ? formatMoney2(totals.verified_net_cash, currency) : "—"}
            </div>
            <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
              总账账面损益：
              {totals?.accounting_profit != null
                ? formatMoney2(totals.accounting_profit, totals.accounting_currency ?? currency)
                : "未入账"}
            </div>
          </div>
        </Col>
      </Row>

      {/* Section 1: Per-Investor Summary Table */}
      <Card
        size="small"
        title={
          <Space size={8}>
            <span>投资人资金收支总览</span>
            {selectedInvestorId !== null && (
              <Tag color="blue" closable onClose={() => setSelectedInvestorId(null)}>
                已筛选：{data?.investors.find((i) => i.funding_id === selectedInvestorId)?.investor_name}
              </Tag>
            )}
          </Space>
        }
        extra={
          <Space wrap>
            <Button
              onClick={() => {
                setLocalRev((n) => n + 1);
                onMutated();
              }}
            >
              刷新
            </Button>
            <Button
              className="btn-export"
              disabled={!data?.investors.length}
              onClick={exportSummaryCsv}
            >
              导出投资人汇总 CSV
            </Button>
            <Button
              disabled={!data?.investors.length}
              onClick={exportStatement}
            >
              {selectedInvestorId !== null ? "打印该投资人对账单" : "打印多投资人对账单"}
            </Button>
            {canEditFunding && (
              <Button type="primary" onClick={onCreateFunding}>
                登记投资人认缴
              </Button>
            )}
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 10 }}
          message="投资人出资、退回本金与利润分配均通过负债/权益科目与经营收支严格隔离，不计入项目营业收入或费用、不开具销售发票。单击投资人行可联动筛选下方收支流水，双击可匹配银行流水或登记退回/分配计划。"
        />
        <Table<InvestorSummaryRow>
          size="small"
          rowKey="funding_id"
          loading={loading}
          dataSource={data?.investors ?? []}
          pagination={false}
          scroll={{ x: 1740 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本项目暂无投资人合作资金记录" /> }}
          rowClassName={(r) => (r.funding_id === selectedInvestorId ? "ant-table-row-selected" : "")}
          onRow={(r) => ({
            ...detailRow(() => openFundingModal(r.funding_id)),
            onClick: (e) => {
              if (
                e.target instanceof Element &&
                e.target.closest("button,a,input,select,textarea,[role=button],.ant-popover")
              ) {
                return;
              }
              setSelectedInvestorId((prev) => (prev === r.funding_id ? null : r.funding_id));
            },
          })}
          columns={[
            {
              title: "投资人 / 合作方",
              dataIndex: "investor_name",
              fixed: "left",
              width: 150,
              render: (v: string, r) => (
                <Space direction="vertical" size={0}>
                  <strong>{v}</strong>
                  {r.share_note && (
                    <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }} title={r.share_note}>
                      {r.share_note.length > 16 ? `${r.share_note.slice(0, 16)}…` : r.share_note}
                    </span>
                  )}
                </Space>
              ),
            },
            {
              title: "绑定往来单位",
              dataIndex: "investor_party_name",
              width: 160,
              ellipsis: true,
              render: (v: string | null) =>
                v ? <span title={v}>{v}</span> : <Tag color="orange">未绑定往来单位</Tag>,
            },
            {
              title: "到账状态",
              dataIndex: "arrival_status",
              width: 115,
              render: (v: string, r) => {
                const meta = ARRIVAL_TAG[v] ?? { label: v, color: "default" };
                return (
                  <Space direction="vertical" size={2}>
                    <Tag color={meta.color}>{meta.label}</Tag>
                    {toUnits4(r.manual_receipt_amount) > 0n && (
                      <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--wos-review-text)" }}>
                        手工 {formatUnits2(toUnits4(r.manual_receipt_amount))}
                      </span>
                    )}
                  </Space>
                );
              },
            },
            {
              title: "认缴金额",
              dataIndex: "committed_amount",
              width: 120,
              align: "right",
              render: (v: string) => <span className="mono-num">{formatUnits2(toUnits4(v))}</span>,
            },
            {
              title: "已核对流入（到账）",
              dataIndex: "verified_inflow",
              width: 140,
              align: "right",
              render: (v: string) => (
                <span className="mono-num wos-value-income">{formatUnits2(toUnits4(v))}</span>
              ),
            },
            {
              title: "实到出资占比",
              dataIndex: "verified_share_pct",
              width: 110,
              align: "right",
              render: (v: string | null | undefined) =>
                v != null ? <Tag color="purple" className="mono-num">{v}%</Tag> : <span className="muted">—</span>,
            },
            {
              title: "按占比参考投入费用",
              dataIndex: "reference_expense_share",
              width: 145,
              align: "right",
              render: (v: string | null | undefined, r) =>
                v != null ? (
                  <span
                    className="mono-num wos-value-cost"
                    title={`按实到出资占比 ${r.verified_share_pct ?? "0"}% 测算的参考已发生费用（已付参考：${formatUnits2(toUnits4(r.reference_verified_paid_share ?? "0"))}），仅作对账参考，不构成自动分配依据`}
                  >
                    {formatUnits2(toUnits4(v))}
                  </span>
                ) : (
                  <span className="muted">—</span>
                ),
            },
            {
              title: "未到账认缴",
              dataIndex: "verified_outstanding",
              width: 120,
              align: "right",
              render: (v: string) => {
                const u = toUnits4(v);
                return (
                  <span className={u > 0n ? "mono-num wos-value-review" : "mono-num"}>
                    {formatUnits2(u)}
                  </span>
                );
              },
            },
            {
              title: "已核对退回本金",
              dataIndex: "principal_return_verified",
              width: 130,
              align: "right",
              render: (v: string) => <span className="mono-num">{formatUnits2(toUnits4(v))}</span>,
            },
            {
              title: "未退本金余额",
              dataIndex: "remaining_principal",
              width: 130,
              align: "right",
              render: (v: string) => (
                <strong className="mono-num">{formatUnits2(toUnits4(v))}</strong>
              ),
            },
            {
              title: "已核对利润分配",
              dataIndex: "profit_distribution_verified",
              width: 130,
              align: "right",
              render: (v: string) => <span className="mono-num">{formatUnits2(toUnits4(v))}</span>,
            },
            {
              title: "已核对总流出",
              dataIndex: "verified_outflow",
              width: 125,
              align: "right",
              render: (v: string) => (
                <span className="mono-num wos-value-cost">{formatUnits2(toUnits4(v))}</span>
              ),
            },
            {
              title: "净留存资金",
              dataIndex: "verified_net_cash",
              width: 130,
              align: "right",
              render: (v: string) => {
                const u = toUnits4(v);
                return (
                  <span className={u < 0n ? "mono-num wos-value-negative" : "mono-num wos-value-positive"}>
                    {formatUnits2(u)}
                  </span>
                );
              },
            },
            {
              title: "待核对计划",
              dataIndex: "payout_pending_count",
              width: 100,
              align: "center",
              render: (v: number) => (v > 0 ? <Tag color="orange">{v} 笔待付</Tag> : <span className="muted">0</span>),
            },
            {
              title: "操作",
              fixed: "right",
              width: 210,
              render: (_, r) => {
                const raw = fundingMap.get(r.funding_id);
                return (
                  <Space size={4} wrap>
                    <Button
                      size="small"
                      type={selectedInvestorId === r.funding_id ? "primary" : "default"}
                      ghost={selectedInvestorId === r.funding_id}
                      onClick={() =>
                        setSelectedInvestorId((prev) => (prev === r.funding_id ? null : r.funding_id))
                      }
                    >
                      {selectedInvestorId === r.funding_id ? "显示全部" : "看明细"}
                    </Button>
                    <Button size="small" onClick={() => openFundingModal(r.funding_id)}>
                      核对 / 分配
                    </Button>
                    {canEditFunding && r.editable && raw && (
                      <>
                        <Button size="small" type="link" onClick={() => onEditFunding(raw)}>
                          编辑
                        </Button>
                        <Popconfirm
                          title="确认删除该未发生资金关联的认缴记录？"
                          okText="删除"
                          cancelText="取消"
                          okButtonProps={{ danger: true }}
                          onConfirm={() => void removeFunding(r.funding_id)}
                        >
                          <Button size="small" type="link" danger>
                            删除
                          </Button>
                        </Popconfirm>
                      </>
                    )}
                  </Space>
                );
              },
            },
          ]}
          summary={() =>
            (data?.investors.length ?? 0) > 0 ? (
              <Table.Summary fixed>
                <Table.Summary.Row>
                  <Table.Summary.Cell index={0} colSpan={3}>
                    合计（{data?.investors.length ?? 0} 位投资人 · {currency}）
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={3} align="right">
                    <span className="mono-num">{investorSums.committed}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={4} align="right">
                    <span className="mono-num wos-value-income">{investorSums.verifiedIn}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={5} align="right">
                    <span className="mono-num">
                      {toUnits4(totals?.verified_inflow ?? "0") > 0n ? "100.00%" : "—"}
                    </span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={6} align="right">
                    <span className="mono-num wos-value-cost">{investorSums.refExpense}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={7} align="right">
                    <span className="mono-num">{investorSums.outstanding}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={8} align="right">
                    <span className="mono-num">{investorSums.prVerified}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={9} align="right">
                    <span className="mono-num">{investorSums.remainingPrincipal}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={10} align="right">
                    <span className="mono-num">{investorSums.pdVerified}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={11} align="right">
                    <span className="mono-num wos-value-cost">{investorSums.verifiedOut}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={12} align="right">
                    <span className="mono-num wos-value-positive">{investorSums.netCash}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={13} align="center">
                    {investorSums.pendingCount > 0 ? `${investorSums.pendingCount} 笔` : "0"}
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={14} />
                </Table.Summary.Row>
              </Table.Summary>
            ) : null
          }
        />
      </Card>

      {/* Section 1.5: Multi-Investor Pooled Funds — Exhibition Expense Spending & Breakdown */}
      {expenseUsage && (
        <Card
          size="small"
          title={
            <Space size={8} wrap>
              <span>多投资人资金池 · 投入费用使用情况</span>
              <Tag color="purple">
                项目资金承担 {formatMoney2(expenseUsage.summary.project_fund_expense_total, currency)}
              </Tag>
              {expenseUsage.summary.expense_to_funding_ratio_pct != null && (
                <Tag color={Number(expenseUsage.summary.expense_to_funding_ratio_pct) > 100 ? "red" : "blue"}>
                  已登记费用占总投入 {expenseUsage.summary.expense_to_funding_ratio_pct}%
                </Tag>
              )}
            </Space>
          }
          extra={
            <Space wrap>
              {canEditExpense && onCreateProjectFundExpense && (
                <Button type="primary" onClick={onCreateProjectFundExpense}>
                  登记项目资金支出
                </Button>
              )}
              <Button
                className="btn-export"
                disabled={!filteredExpenses.length}
                onClick={exportExpenseCsv}
              >
                导出投入费用 CSV
              </Button>
            </Space>
          }
        >
          <Row gutter={[12, 12]} style={{ marginBottom: 12 }}>
            <Col xs={24} sm={12} lg={6}>
              <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-orange)" }}>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  项目已登记投入费用总额（{expenseUsage.summary.expense_count} 笔）
                </div>
                <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-cost-text)" }}>
                  {formatMoney2(expenseUsage.summary.expense_total, currency)}
                </div>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
                  项目资金 {formatUnits2(toUnits4(expenseUsage.summary.project_fund_expense_total))} · 公司{" "}
                  {formatUnits2(toUnits4(expenseUsage.summary.company_expense_total))} · 个人垫付{" "}
                  {formatUnits2(toUnits4(expenseUsage.summary.employee_expense_total))}
                </div>
              </div>
            </Col>
            <Col xs={24} sm={12} lg={6}>
              <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-cyan)" }}>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  已核对实际费用支出（银行付款 + 已报销）
                </div>
                <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-stock-text)" }}>
                  {formatMoney2(expenseUsage.summary.total_verified_spend, currency)}
                </div>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
                  尚待付/待报销 {formatMoney2(expenseUsage.summary.unpaid_total, currency)}
                  {toUnits4(expenseUsage.summary.unlinked_outflow_payments) > 0n
                    ? `（含未挂费用单付款 ${formatUnits2(toUnits4(expenseUsage.summary.unlinked_outflow_payments))}）`
                    : ""}
                </div>
              </div>
            </Col>
            <Col xs={24} sm={12} lg={6}>
              <div
                className="card kpi-card"
                style={{
                  height: "100%",
                  borderTopColor:
                    toUnits4(expenseUsage.summary.pool_remaining_after_all_verified_expenses) < 0n
                      ? "var(--wos-red)"
                      : "var(--wos-green)",
                }}
              >
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  投资资金池扣已付费用后结余（不含客户回款）
                </div>
                <div
                  className="kpi-value mono-num"
                  style={{
                    marginTop: 4,
                    color:
                      toUnits4(expenseUsage.summary.pool_remaining_after_all_verified_expenses) < 0n
                        ? "var(--wos-loss-text)"
                        : "var(--wos-profit-text)",
                  }}
                >
                  {formatMoney2(expenseUsage.summary.pool_remaining_after_all_verified_expenses, currency)}
                </div>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
                  仅扣「项目资金」已付余量：
                  {formatMoney2(expenseUsage.summary.pool_remaining_after_project_fund_expenses, currency)}
                </div>
              </div>
            </Col>
            <Col xs={24} sm={12} lg={6}>
              <div
                className="card kpi-card"
                style={{
                  height: "100%",
                  borderTopColor:
                    toUnits4(expenseUsage.summary.project_total_cash_balance) < 0n
                      ? "var(--wos-red)"
                      : "var(--wos-blue)",
                }}
              >
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  全项目实时现金结余（资金池 + 客户回款 − 已付支出）
                </div>
                <div
                  className="kpi-value mono-num"
                  style={{
                    marginTop: 4,
                    color:
                      toUnits4(expenseUsage.summary.project_total_cash_balance) < 0n
                        ? "var(--wos-loss-text)"
                        : "var(--wos-income-text)",
                  }}
                >
                  {formatMoney2(expenseUsage.summary.project_total_cash_balance, currency)}
                </div>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
                  客户已核验收款：{formatMoney2(expenseUsage.summary.verified_operating_inflow, currency)}
                </div>
              </div>
            </Col>
          </Row>

          {expenseUsage.summary.expense_to_funding_ratio_pct != null && (
            <div style={{ marginBottom: 12 }}>
              <Space style={{ width: "100%", justifyContent: "space-between", marginBottom: 4 }}>
                <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  投入费用消耗进度（已登记费用 {expenseUsage.summary.expense_to_funding_ratio_pct}% / 已核对实付{" "}
                  {expenseUsage.summary.paid_to_funding_ratio_pct ?? "0.00"}%）
                </span>
                <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  资金池实到总额 {formatMoney2(expenseUsage.summary.total_pool_verified_inflow, currency)}
                </span>
              </Space>
              <Progress
                percent={Math.min(Number(expenseUsage.summary.expense_to_funding_ratio_pct), 100)}
                success={{
                  percent: Math.min(Number(expenseUsage.summary.paid_to_funding_ratio_pct ?? 0), 100),
                }}
                status={Number(expenseUsage.summary.expense_to_funding_ratio_pct) > 100 ? "exception" : "active"}
                showInfo={false}
                size="small"
              />
            </div>
          )}

          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 10 }}
            message="本区只读汇总本项目全部已发生费用与财务已核对支出，便于多位投资人共同透明核查投入资金花在了哪些费用科目与明细上；按实到出资占比显示的参考费用不替代合作协议约定的最终结算与分红。"
          />

          <Tabs
            size="small"
            activeKey={expenseViewTab}
            onChange={(key) => setExpenseViewTab(key as "by-category" | "items")}
            items={[
              {
                key: "by-category",
                label: `按费用类别汇总（${expenseUsage.by_category.length} 类）`,
                children: (
                  <Table<PooledExpenseCategoryRow>
                    size="small"
                    rowKey="category"
                    pagination={false}
                    loading={loading}
                    scroll={{ x: 1180 }}
                    dataSource={expenseUsage.by_category}
                    locale={{
                      emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本项目暂无投入费用支出记录" />,
                    }}
                    onRow={(r) => ({
                      style: { cursor: "pointer" },
                      onClick: () => {
                        setExpenseCategoryFilter(r.category);
                        setExpenseViewTab("items");
                      },
                    })}
                    columns={[
                      {
                        title: "费用类别",
                        dataIndex: "category",
                        fixed: "left",
                        width: 170,
                        render: (v: string) => <strong>{categoryName(v)}</strong>,
                      },
                      { title: "笔数", dataIndex: "count", width: 70, align: "center" },
                      {
                        title: `费用总额 (${currency})`,
                        dataIndex: "total_amount",
                        width: 135,
                        align: "right",
                        render: (v: string) => <strong className="mono-num wos-value-cost">{formatUnits2(toUnits4(v))}</strong>,
                      },
                      {
                        title: "项目资金承担",
                        dataIndex: "project_fund_amount",
                        width: 130,
                        align: "right",
                        render: (v: string) => <span className="mono-num">{formatUnits2(toUnits4(v))}</span>,
                      },
                      {
                        title: "公司支付",
                        dataIndex: "company_amount",
                        width: 120,
                        align: "right",
                        render: (v: string) => <span className="mono-num">{formatUnits2(toUnits4(v))}</span>,
                      },
                      {
                        title: "个人垫付",
                        dataIndex: "employee_amount",
                        width: 120,
                        align: "right",
                        render: (v: string) => <span className="mono-num">{formatUnits2(toUnits4(v))}</span>,
                      },
                      {
                        title: "已核对付款/报销",
                        dataIndex: "verified_paid_amount",
                        width: 140,
                        align: "right",
                        render: (v: string) => <span className="mono-num wos-value-positive">{formatUnits2(toUnits4(v))}</span>,
                      },
                      {
                        title: "尚待付/待报销",
                        dataIndex: "unpaid_amount",
                        width: 130,
                        align: "right",
                        render: (v: string) => {
                          const u = toUnits4(v);
                          return (
                            <span className={u > 0n ? "mono-num wos-value-review" : "mono-num"}>
                              {formatUnits2(u)}
                            </span>
                          );
                        },
                      },
                      {
                        title: "占总费用",
                        dataIndex: "share_of_expense_pct",
                        width: 95,
                        align: "right",
                        render: (v: string | null) => (v != null ? <span className="mono-num">{v}%</span> : "—"),
                      },
                      {
                        title: "占投资池",
                        dataIndex: "share_of_funding_pct",
                        width: 95,
                        align: "right",
                        render: (v: string | null) => (v != null ? <span className="mono-num">{v}%</span> : "—"),
                      },
                      {
                        title: "操作",
                        fixed: "right",
                        width: 95,
                        render: (_, r) => (
                          <Button
                            size="small"
                            type="link"
                            onClick={(e) => {
                              e.stopPropagation();
                              setExpenseCategoryFilter(r.category);
                              setExpenseViewTab("items");
                            }}
                          >
                            看明细
                          </Button>
                        ),
                      },
                    ]}
                    summary={() =>
                      expenseUsage.by_category.length > 0 ? (
                        <Table.Summary fixed>
                          <Table.Summary.Row>
                            <Table.Summary.Cell index={0}>合计</Table.Summary.Cell>
                            <Table.Summary.Cell index={1} align="center">
                              {expenseUsage.summary.expense_count}
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={2} align="right">
                              <span className="mono-num wos-value-cost">
                                {formatUnits2(toUnits4(expenseUsage.summary.expense_total))}
                              </span>
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={3} align="right">
                              <span className="mono-num">
                                {formatUnits2(toUnits4(expenseUsage.summary.project_fund_expense_total))}
                              </span>
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={4} align="right">
                              <span className="mono-num">
                                {formatUnits2(toUnits4(expenseUsage.summary.company_expense_total))}
                              </span>
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={5} align="right">
                              <span className="mono-num">
                                {formatUnits2(toUnits4(expenseUsage.summary.employee_expense_total))}
                              </span>
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={6} align="right">
                              <span className="mono-num wos-value-positive">
                                {formatUnits2(toUnits4(expenseUsage.summary.verified_cash_paid_total))}
                              </span>
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={7} align="right">
                              <span className="mono-num">
                                {formatUnits2(toUnits4(expenseUsage.summary.unpaid_total))}
                              </span>
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={8} align="right">
                              100.00%
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={9} align="right">
                              {expenseUsage.summary.expense_to_funding_ratio_pct != null
                                ? `${expenseUsage.summary.expense_to_funding_ratio_pct}%`
                                : "—"}
                            </Table.Summary.Cell>
                            <Table.Summary.Cell index={10} />
                          </Table.Summary.Row>
                        </Table.Summary>
                      ) : null
                    }
                  />
                ),
              },
              {
                key: "items",
                label: `投入费用逐笔明细（${filteredExpenses.length} / ${expenseUsage.summary.expense_count}）`,
                children: (
                  <>
                    <Space className="wos-compact-filters" wrap style={{ marginBottom: 10 }}>
                      <Select
                        value={expensePayerFilter}
                        onChange={setExpensePayerFilter}
                        style={{ width: 165 }}
                        options={[
                          { value: "all", label: "全部资金来源" },
                          { value: "project_fund", label: "仅项目资金支付" },
                          { value: "company", label: "公司支付" },
                          { value: "employee", label: "个人垫付" },
                          { value: "mixed", label: "混合分摊" },
                          { value: "other", label: "其他" },
                        ]}
                      />
                      <Select
                        allowClear
                        placeholder="全部费用类别"
                        style={{ width: 175 }}
                        value={expenseCategoryFilter ?? undefined}
                        onChange={(v) => setExpenseCategoryFilter(v ?? null)}
                        options={cats}
                      />
                      <span>日期</span>
                      <Input
                        type="date"
                        value={expenseDateFrom}
                        onChange={(e) => setExpenseDateFrom(e.target.value)}
                        style={{ width: 142 }}
                      />
                      <span>~</span>
                      <Input
                        type="date"
                        value={expenseDateTo}
                        onChange={(e) => setExpenseDateTo(e.target.value)}
                        style={{ width: 142 }}
                      />
                      <Input.Search
                        allowClear
                        value={expenseKeyword}
                        onChange={(e) => setExpenseKeyword(e.target.value)}
                        placeholder="费用用途 / 合同 / 发票号 / 银行流水号"
                        style={{ width: 250 }}
                      />
                      <Button
                        onClick={() => {
                          setExpensePayerFilter("all");
                          setExpenseCategoryFilter(null);
                          setExpenseDateFrom("");
                          setExpenseDateTo("");
                          setExpenseKeyword("");
                        }}
                      >
                        重置筛选
                      </Button>
                    </Space>
                    <Table<PooledExpenseItem>
                      size="small"
                      rowKey="expense_id"
                      loading={loading}
                      dataSource={filteredExpenses}
                      pagination={{ pageSize: 15, showSizeChanger: true, showTotal: (t) => `共 ${t} 笔费用` }}
                      scroll={{ x: 1540 }}
                      locale={{
                        emptyText: (
                          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选条件下暂无费用支出明细" />
                        ),
                      }}
                      onRow={(item) =>
                        onOpenExpenseDetail ? detailRow(() => onOpenExpenseDetail(item.expense_id)) : {}
                      }
                      columns={[
                        {
                          title: "发生日期",
                          dataIndex: "incurred_on",
                          fixed: "left",
                          width: 110,
                          render: (v: string) => <span className="mono-num">{v || "—"}</span>,
                        },
                        {
                          title: "费用类别",
                          dataIndex: "category",
                          fixed: "left",
                          width: 140,
                          render: (v: string) => categoryName(v),
                        },
                        {
                          title: "费用用途说明",
                          dataIndex: "description",
                          width: 240,
                          ellipsis: true,
                          render: (v: string) => <span title={v}>{v || "—"}</span>,
                        },
                        {
                          title: "资金来源",
                          dataIndex: "payer_type",
                          width: 135,
                          render: (v: string, item) => {
                            const meta = EXPENSE_PAYER_TAG[v] ?? { label: v, color: "default" };
                            return (
                              <Space size={4} wrap>
                                <Tag color={meta.color}>{meta.label}</Tag>
                                {item.payer_user_name && (
                                  <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                                    {item.payer_user_name}
                                  </span>
                                )}
                              </Space>
                            );
                          },
                        },
                        {
                          title: `费用金额 (${currency})`,
                          dataIndex: "amount",
                          width: 125,
                          align: "right",
                          render: (v: string) => <strong className="mono-num wos-value-cost">{formatUnits2(toUnits4(v))}</strong>,
                        },
                        {
                          title: "项目资金承担",
                          dataIndex: "project_fund_amount",
                          width: 125,
                          align: "right",
                          render: (v: string) => {
                            const u = toUnits4(v);
                            return u > 0n ? (
                              <span className="mono-num" style={{ color: "var(--wos-domain-ink)" }}>
                                {formatUnits2(u)}
                              </span>
                            ) : (
                              <span className="muted">—</span>
                            );
                          },
                        },
                        {
                          title: "已核对付款/报销",
                          dataIndex: "paid_amount",
                          width: 135,
                          align: "right",
                          render: (v: string) => <span className="mono-num wos-value-positive">{formatUnits2(toUnits4(v))}</span>,
                        },
                        {
                          title: "待付/待报销",
                          dataIndex: "unpaid_amount",
                          width: 120,
                          align: "right",
                          render: (v: string) => {
                            const u = toUnits4(v);
                            return (
                              <span className={u > 0n ? "mono-num wos-value-review" : "mono-num"}>
                                {formatUnits2(u)}
                              </span>
                            );
                          },
                        },
                        {
                          title: "核对状态",
                          dataIndex: "finance_state",
                          width: 115,
                          render: (v: string) => {
                            const meta = EXPENSE_FIN_STATE[v] ?? { label: v, color: "default" };
                            return <Tag color={meta.color}>{meta.label}</Tag>;
                          },
                        },
                        {
                          title: "关联合同 / 发票 / 流水",
                          width: 220,
                          ellipsis: true,
                          render: (_, item) => {
                            const parts = [
                              item.contract_no ? `合同 ${item.contract_no}` : "",
                              item.invoice_nos?.length ? `发票 ${item.invoice_nos.join("、")}` : "",
                              item.bank_references?.length ? `流水 ${item.bank_references.join("、")}` : "",
                            ].filter(Boolean);
                            return parts.length ? <span title={parts.join(" | ")}>{parts.join(" · ")}</span> : <span className="muted">待补充凭据</span>;
                          },
                        },
                        {
                          title: "操作",
                          fixed: "right",
                          width: 95,
                          render: (_, item) =>
                            onOpenExpenseDetail ? (
                              <Button size="small" type="link" onClick={() => onOpenExpenseDetail(item.expense_id)}>
                                详情 / 凭据
                              </Button>
                            ) : (
                              "—"
                            ),
                        },
                      ]}
                      summary={() =>
                        filteredExpenses.length > 0 ? (
                          <Table.Summary fixed>
                            <Table.Summary.Row>
                              <Table.Summary.Cell index={0} colSpan={4}>
                                筛选合计（{filteredExpenses.length} 笔 · {currency}）
                              </Table.Summary.Cell>
                              <Table.Summary.Cell index={4} align="right">
                                <span className="mono-num wos-value-cost">{filteredExpenseSums.amount}</span>
                              </Table.Summary.Cell>
                              <Table.Summary.Cell index={5} align="right">
                                <span className="mono-num">{filteredExpenseSums.projectFund}</span>
                              </Table.Summary.Cell>
                              <Table.Summary.Cell index={6} align="right">
                                <span className="mono-num wos-value-positive">{filteredExpenseSums.paid}</span>
                              </Table.Summary.Cell>
                              <Table.Summary.Cell index={7} align="right">
                                <span className="mono-num">{filteredExpenseSums.unpaid}</span>
                              </Table.Summary.Cell>
                              <Table.Summary.Cell index={8} colSpan={3} />
                            </Table.Summary.Row>
                          </Table.Summary>
                        ) : null
                      }
                    />
                  </>
                ),
              },
            ]}
          />
        </Card>
      )}

      {/* Section 2: Chronological Investor Funding Cashflow Detail Ledger */}
      <Card
        size="small"
        title={`投资人资金收支明细台账（共 ${filteredEntries.length} 笔）`}
        extra={
          <Button
            className="btn-export"
            disabled={!filteredEntries.length}
            onClick={exportCsv}
          >
            导出收支明细 CSV
          </Button>
        }
      >
        <Space className="wos-compact-filters" wrap style={{ marginBottom: 10 }}>
          <Select
            allowClear
            placeholder="全部投资人"
            style={{ width: 170 }}
            value={selectedInvestorId ?? undefined}
            onChange={(v) => setSelectedInvestorId(v ?? null)}
            options={(data?.investors ?? []).map((inv) => ({
              value: inv.funding_id,
              label: inv.investor_name,
            }))}
          />
          <Select
            value={direction}
            onChange={setDirection}
            style={{ width: 130 }}
            options={[
              { value: "all", label: "全部收支方向" },
              { value: "in", label: "资金流入 (+)" },
              { value: "out", label: "资金流出 (−)" },
            ]}
          />
          <Select
            value={category}
            onChange={setCategory}
            style={{ width: 165 }}
            options={[
              { value: "all", label: "全部款项性质" },
              { value: "funding_inflow", label: "出资到账（银行核对）" },
              { value: "principal_return", label: "投入本金退回" },
              { value: "profit_distribution", label: "利润分配支出" },
              { value: "manual_receipt", label: "历史手工到账（非核对）" },
            ]}
          />
          <Select
            value={stateScope}
            onChange={setStateScope}
            style={{ width: 185 }}
            options={[
              { value: "active", label: "有效记录（不含已取消）" },
              { value: "verified", label: "仅银行已核对" },
              { value: "pending", label: "待核对付款计划" },
              { value: "review", label: "来源需复核" },
              { value: "all", label: "全部记录（含已取消）" },
            ]}
          />
          <span>日期</span>
          <Input
            type="date"
            value={dateFrom}
            onChange={(e) => setDateFrom(e.target.value)}
            style={{ width: 142 }}
          />
          <span>~</span>
          <Input
            type="date"
            value={dateTo}
            onChange={(e) => setDateTo(e.target.value)}
            style={{ width: 142 }}
          />
          <Input.Search
            allowClear
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="投资人 / 流水号 / 凭证号 / 科目 / 备注"
            style={{ width: 250 }}
          />
          <Button
            onClick={() => {
              setSelectedInvestorId(null);
              setDirection("all");
              setCategory("all");
              setStateScope("active");
              setDateFrom("");
              setDateTo("");
              setKeyword("");
            }}
          >
            重置筛选
          </Button>
        </Space>

        <Table<InvestorCashflowEntry>
          size="small"
          rowKey="entry_key"
          loading={loading}
          dataSource={filteredEntries}
          pagination={{ pageSize: 20, showSizeChanger: true, showTotal: (t) => `共 ${t} 笔明细` }}
          scroll={{ x: 1680 }}
          locale={{
            emptyText: (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="当前筛选条件下暂无投资人资金收支明细"
              />
            ),
          }}
          onRow={(e) =>
            e.bank_tx_id && e.preview_kind && e.preview_target_id
              ? detailRow(() =>
                  setBankPreviewPath(
                    `${projectBase}/details/${e.preview_kind}/${e.preview_target_id}/bank-preview/${e.bank_tx_id}`,
                  ),
                )
              : detailRow(() => openFundingModal(e.funding_id))
          }
          columns={[
            {
              title: "发生 / 计划日期",
              dataIndex: "occurred_on",
              fixed: "left",
              width: 135,
              render: (v: string | null, e) => (
                <Space size={4}>
                  <span className="mono-num">{v || "—"}</span>
                  {!e.tx_date && e.planned_on && e.state !== "cancelled" && <Tag>计划</Tag>}
                </Space>
              ),
            },
            {
              title: "投资人",
              dataIndex: "investor_name",
              fixed: "left",
              width: 130,
              ellipsis: true,
              render: (v: string, e) => (
                <span title={e.investor_party_name ? `${v}（${e.investor_party_name}）` : v}>
                  <strong>{v}</strong>
                </span>
              ),
            },
            {
              title: "方向",
              dataIndex: "direction",
              width: 76,
              align: "center",
              render: (v: "in" | "out") =>
                v === "in" ? <Tag color="blue">流入</Tag> : <Tag color="orange">流出</Tag>,
            },
            {
              title: "款项性质",
              dataIndex: "category_label",
              width: 155,
              render: (v: string, e) => (
                <span style={e.state === "cancelled" ? { textDecoration: "line-through", color: "var(--text-muted)" } : undefined}>
                  {v}
                </span>
              ),
            },
            {
              title: `流入金额 (${currency})`,
              dataIndex: "inflow_amount",
              width: 135,
              align: "right",
              render: (v: string, e) => {
                if (e.direction !== "in") return <span className="muted">—</span>;
                const formatted = formatUnits2(toUnits4(v));
                if (e.state === "verified") {
                  return <span className="mono-num wos-value-income">+{formatted}</span>;
                }
                return (
                  <span className="mono-num wos-value-review" title="非银行已核对金额，不计入有效余额">
                    +{formatted}
                  </span>
                );
              },
            },
            {
              title: `流出金额 (${currency})`,
              dataIndex: "outflow_amount",
              width: 135,
              align: "right",
              render: (v: string, e) => {
                if (e.direction !== "out") return <span className="muted">—</span>;
                const formatted = formatUnits2(toUnits4(v));
                if (e.state === "cancelled") {
                  return (
                    <span className="mono-num" style={{ textDecoration: "line-through", color: "var(--text-muted)" }}>
                      −{formatted}
                    </span>
                  );
                }
                if (e.state === "verified") {
                  return <span className="mono-num wos-value-cost">−{formatted}</span>;
                }
                return (
                  <span className="mono-num wos-value-review" title="计划尚未核对银行付款，暂未扣减实际余额">
                    −{formatted}
                  </span>
                );
              },
            },
            {
              title: "该投资人未退本金",
              dataIndex: "investor_running_principal",
              width: 140,
              align: "right",
              render: (v: string, e) => (
                <span className="mono-num" style={!e.counts_in_balance ? { color: "var(--text-muted)" } : undefined}>
                  {formatUnits2(toUnits4(v))}
                </span>
              ),
            },
            {
              title: "项目合作净留存",
              dataIndex: "project_running_net_cash",
              width: 140,
              align: "right",
              render: (v: string, e) => (
                <span
                  className={
                    !e.counts_in_balance
                      ? "mono-num"
                      : toUnits4(v) < 0n
                        ? "mono-num wos-value-negative"
                        : "mono-num wos-value-positive"
                  }
                  style={!e.counts_in_balance ? { color: "var(--text-muted)" } : undefined}
                >
                  {formatUnits2(toUnits4(v))}
                </span>
              ),
            },
            {
              title: "核对状态",
              dataIndex: "state",
              width: 135,
              render: (v: string, e) => {
                const meta = ENTRY_STATE_TAG[v] ?? { label: e.state_label || v, color: "default" };
                return <Tag color={meta.color}>{meta.label}</Tag>;
              },
            },
            {
              title: "收付银行账户 / 流水号",
              width: 210,
              ellipsis: true,
              render: (_, e) => {
                if (!e.bank_reference && !e.bank_account_name) {
                  return e.state === "unmatched" ? (
                    <Button size="small" type="link" onClick={() => openFundingModal(e.funding_id)}>
                      去匹配银行流水
                    </Button>
                  ) : (
                    <span className="muted">—</span>
                  );
                }
                const text = [e.bank_account_name, e.bank_reference].filter(Boolean).join(" · ");
                if (e.bank_tx_id && e.preview_kind && e.preview_target_id) {
                  return (
                    <Button
                      size="small"
                      type="link"
                      style={{ padding: 0, height: "auto" }}
                      title={`双击或点击查看原始银行流水：${text}`}
                      onClick={() =>
                        setBankPreviewPath(
                          `${projectBase}/details/${e.preview_kind}/${e.preview_target_id}/bank-preview/${e.bank_tx_id}`,
                        )
                      }
                    >
                      {text}
                    </Button>
                  );
                }
                return <span title={text}>{text}</span>;
              },
            },
            {
              title: "入账科目 / 记账凭证",
              width: 220,
              ellipsis: true,
              render: (_, e) => {
                const acctText = (e.accounts ?? []).map((a) => `${a.code} ${a.name}`).join(" / ");
                if (!acctText && !e.journal_entry_no) return <span className="muted">—</span>;
                return (
                  <Space direction="vertical" size={0}>
                    {acctText && <span title={acctText}>{acctText}</span>}
                    {e.journal_entry_id && e.journal_entry_no && (
                      canFinance ? (
                        <Button
                          size="small"
                          type="link"
                          style={{ padding: 0, height: "auto", fontSize: "var(--wos-size-caption)" }}
                          onClick={() =>
                            setVoucherPreview({
                              id: e.journal_entry_id!,
                              period: e.journal_period_ym,
                            })
                          }
                        >
                          凭证 {e.journal_entry_no}
                        </Button>
                      ) : (
                        <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                          凭证 {e.journal_entry_no}
                        </span>
                      )
                    )}
                  </Space>
                );
              },
            },
            {
              title: "协议依据 / 备注",
              dataIndex: "note",
              ellipsis: true,
              render: (v: string) => (v ? <span title={v}>{v}</span> : <span className="muted">—</span>),
            },
            {
              title: "操作",
              fixed: "right",
              width: 115,
              render: (_, e) => (
                <Space size={4}>
                  {e.bank_tx_id && e.preview_kind && e.preview_target_id ? (
                    <Button
                      size="small"
                      type="link"
                      onClick={() =>
                        setBankPreviewPath(
                          `${projectBase}/details/${e.preview_kind}/${e.preview_target_id}/bank-preview/${e.bank_tx_id}`,
                        )
                      }
                    >
                      看流水
                    </Button>
                  ) : null}
                  {e.state === "unmatched" || e.state === "invalid" ? (
                    <Button size="small" type="link" onClick={() => openFundingModal(e.funding_id)}>
                      去处理
                    </Button>
                  ) : (
                    <Button size="small" type="link" onClick={() => openFundingModal(e.funding_id)}>
                      详情
                    </Button>
                  )}
                </Space>
              ),
            },
          ]}
          summary={() =>
            filteredEntries.length > 0 ? (
              <Table.Summary fixed>
                <Table.Summary.Row>
                  <Table.Summary.Cell index={0} colSpan={4}>
                    筛选已核对合计（已核对 {entrySummary.verifiedCount} 笔
                    {entrySummary.nonVerifiedCount > 0
                      ? `；另有 ${entrySummary.nonVerifiedCount} 笔待核对/手工记录不计入已核对净额`
                      : ""}
                    ）
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={4} align="right">
                    <span className="mono-num wos-value-income">+{entrySummary.verifiedIn}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={5} align="right">
                    <span className="mono-num wos-value-cost">−{entrySummary.verifiedOut}</span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={6} colSpan={2} align="right">
                    <span
                      className={
                        entrySummary.verifiedNetUnits < 0n
                          ? "mono-num wos-value-negative"
                          : "mono-num wos-value-positive"
                      }
                    >
                      净额 {currency} {entrySummary.verifiedNet}
                    </span>
                  </Table.Summary.Cell>
                  <Table.Summary.Cell index={8} colSpan={5}>
                    {entrySummary.pendingPlannedOutUnits > 0n && (
                      <Tag color="orange">待核对付款计划 {currency} {entrySummary.pendingPlannedOut}</Tag>
                    )}
                    {entrySummary.manualInUnits > 0n && (
                      <Tag color="gold">历史手工登记 {currency} {entrySummary.manualIn}</Tag>
                    )}
                  </Table.Summary.Cell>
                </Table.Summary.Row>
              </Table.Summary>
            ) : null
          }
        />
      </Card>

      {/* Section 3: Final Cooperation Funding Settlement Confirmation */}
      <FundingSettlement
        key={`${projectId}-${revision}-${localRev}`}
        projectId={projectId}
        title="合作资金最终结算核对与结清确认"
        showFundingTable={false}
        canConfirm={canFinance && canEditFunding}
        onConfirmed={() => {
          setLocalRev((n) => n + 1);
          onMutated();
        }}
      />

      {bankPreviewPath && (
        <ScopedBankPreview path={bankPreviewPath} close={() => setBankPreviewPath(null)} />
      )}
      {voucherPreview && (
        <Modal
          open
          width={860}
          centered
          title="关联记账凭证（只读核查）"
          footer={<Button onClick={() => setVoucherPreview(null)}>关闭</Button>}
          onCancel={() => setVoucherPreview(null)}
          destroyOnClose
        >
          <JournalVoucherPreviewModal
            embedded
            entryId={voucherPreview.id}
            entityId={entityId}
            period={voucherPreview.period}
          />
        </Modal>
      )}
    </Space>
  );
}
