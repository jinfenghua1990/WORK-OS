import { Alert, Button, Card, Col, Row, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { formatDecimalString } from "../../shared/utils/decimal";
import { FundingSettlement } from "./FundingSettlement";

type Settlement = {
  project: { budget_currency?: string };
  figures: { contract_income: string; payments_in: string; receivables: string };
  cooperation?: { funding_count?: number; verified_amount?: string; verified_cooperation_net_cash?: string; remaining_principal?: string };
  expense_followup: { total: string; company_paid: string; company_due: string; personal_reimbursed: string; personal_due: string };
};
type OperatingAccounting = {
  currency: string;
  revenue: string | null;
  expense: string | null;
  profit: string | null;
  line_count: number;
};
type ContractReconRow = {
  id: number;
  contract_no: string;
  name: string;
  direction: string;
  contract_role_label: string;
  status: string;
  gross_amount: string;
  verified_payment: string;
  invoice_gross: string;
  contract_payment_gap: string | null;
  contract_invoice_gap: string | null;
};
type OperatingReportPayload = {
  accounting: OperatingAccounting;
  reconciliation: {
    currency: string;
    contracts: ContractReconRow[];
    issues: Record<string, number>;
  };
};
type Invoice = {
  direction?: string;
  contract_id?: number | null;
  expense_id?: number | null;
  tax_status?: string;
  is_red?: boolean;
  red_offset_status?: string;
};
type Snapshot = {
  projectId: number;
  revision: number;
  summary: Settlement;
  invoices: Invoice[];
  operating: OperatingReportPayload | null;
};
type Item = { key: string; title: string; paid: string; remaining: string; target: "income" | "sessions" };

const decimal = /^-?\d+(\.\d+)?$/;
const nonZero = (value: string) => /[1-9]/.test(value);
const positive = (value: string) => !value.startsWith("-") && nonZero(value);

export function getSettlementQueue(summary: Settlement, invoices: Invoice[]) {
  const f = summary.expense_followup;
  const s = summary.figures;
  const items: Item[] = [
    { key: "income", title: "待收款", paid: s.payments_in, remaining: s.receivables, target: "income" },
    { key: "company", title: "待付款", paid: f.company_paid, remaining: f.company_due, target: "sessions" },
    { key: "employee", title: "待报销", paid: f.personal_reimbursed, remaining: f.personal_due, target: "sessions" },
  ];
  // Never treat missing or invalid balances as zero or as closed.
  const totals = [s.contract_income, s.payments_in, f.total, f.company_paid, f.personal_reimbursed];
  const valid =
    totals.every((value) => typeof value === "string" && decimal.test(value)) &&
    items.every((item) => typeof item.remaining === "string" && decimal.test(item.remaining) && !item.remaining.startsWith("-"));
  if (!valid) return { state: "invalid" as const, open: [], unregistered: 0 };
  const open = items.filter((item) => positive(item.remaining));
  const unregistered = invoices.filter(
    (invoice) =>
      invoice.direction === "input" &&
      invoice.expense_id == null &&
      invoice.contract_id == null &&
      invoice.tax_status !== "void" &&
      !invoice.is_red &&
      invoice.red_offset_status !== "full",
  ).length;
  const state = open.length || unregistered ? "open" : totals.some(nonZero) ? "clear" : "empty";
  return { state, open, unregistered };
}

export function OperatingReport({
  projectId,
  canConfirm = false,
  onConfirmed,
  onNavigate,
}: {
  projectId: number;
  canConfirm?: boolean;
  onConfirmed?: () => void;
  onNavigate?: (tab: string) => void;
}) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setSnapshot(null);
    Promise.all([
      apiFetch<Settlement>("/api/v1/projects/exhibitions/projects/" + projectId + "/settlement", { signal: controller.signal }),
      apiFetch<Invoice[]>("/api/v1/projects/exhibitions/projects/" + projectId + "/invoices", { signal: controller.signal }),
      apiFetch<OperatingReportPayload>("/api/v1/projects/exhibitions/projects/" + projectId + "/operating-report", {
        signal: controller.signal,
      }).catch(() => null),
    ])
      .then(([summary, invoices, operating]) => {
        if (!controller.signal.aborted) setSnapshot({ projectId, revision, summary, invoices, operating });
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [projectId, revision]);

  const current = snapshot?.projectId === projectId && snapshot.revision === revision && !error ? snapshot : null;
  const queue = current && getSettlementQueue(current.summary, current.invoices);
  const budgetCurrency = current?.summary.project.budget_currency ?? "CNY";
  const money = (value: string | null | undefined, ccy = budgetCurrency) =>
    value == null ? "未入账" : `${ccy} ${formatDecimalString(value, 2)}`;
  const accounting = current?.operating?.accounting;
  const reconContracts = current?.operating?.reconciliation.contracts ?? [];
  const fundingCount = Number(current?.summary.cooperation?.funding_count ?? 0);

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card
        size="small"
        title="项目结算与总账损益核对"
        loading={loading}
        extra={
          <Space>
            {onNavigate && (
              <Button onClick={() => onNavigate("fundings")}>
                {fundingCount > 0 ? `查看投资人资金明细（${fundingCount} 位）` : "合作资金（投资人）"}
              </Button>
            )}
            <Button
              disabled={loading}
              onClick={() => {
                setError("");
                setLoading(true);
                setRevision((value) => value + 1);
              }}
            >
              刷新
            </Button>
          </Space>
        }
      >
        {error && <Alert type="error" showIcon message="结算读取失败，状态待核对" description={error} />}

        {/* Authoritative Posted GL Operating Profit Summary */}
        {accounting && (
          <Row gutter={[12, 12]} style={{ marginBottom: 12 }}>
            <Col xs={24} sm={8}>
              <div className="card kpi-card" style={{ borderTopColor: "var(--wos-blue)" }}>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  总账已过账收入（不含投资人出资）
                </div>
                <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-income-text)" }}>
                  {money(accounting.revenue, accounting.currency)}
                </div>
              </div>
            </Col>
            <Col xs={24} sm={8}>
              <div className="card kpi-card" style={{ borderTopColor: "var(--wos-orange)" }}>
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  总账已过账成本费用（不含退本与分红）
                </div>
                <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-cost-text)" }}>
                  {money(accounting.expense, accounting.currency)}
                </div>
              </div>
            </Col>
            <Col xs={24} sm={8}>
              <div
                className="card kpi-card"
                style={{
                  borderTopColor:
                    accounting.profit == null
                      ? "var(--wos-yellow)"
                      : accounting.profit.startsWith("-")
                        ? "var(--wos-red)"
                        : "var(--wos-green)",
                }}
              >
                <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                  已归属总账损益净额（{accounting.line_count} 条分录）
                </div>
                <div
                  className="kpi-value mono-num"
                  style={{
                    marginTop: 4,
                    color:
                      accounting.profit == null
                        ? "var(--wos-review-text)"
                        : accounting.profit.startsWith("-")
                          ? "var(--wos-loss-text)"
                          : "var(--wos-profit-text)",
                  }}
                >
                  {money(accounting.profit, accounting.currency)}
                </div>
              </div>
            </Col>
          </Row>
        )}

        {queue?.state === "invalid" && <Alert type="warning" showIcon message="账款数据不完整，暂不能判断是否有未结事项。" />}
        {queue?.state === "empty" && <Alert type="info" showIcon message="暂无可结算记录" description="还没有录入合同金额、收款或支出。" />}
        {queue?.state === "clear" && <Alert type="success" showIcon message="当前业务收付及报销无未结待办" />}
        {queue?.state === "open" && (
          <>
            {queue.open.length > 0 && (
              <div className="settlement-summary-cards">
                {queue.open.map((item) => (
                  <section className="settlement-summary-card is-pending" key={item.key}>
                    <div className="settlement-card-header">
                      <span>{item.title}</span>
                      <Tag color="orange">待处理</Tag>
                    </div>
                    <strong>{money(item.remaining)}</strong>
                    <div className="settlement-card-detail">
                      <span>已结 {money(item.paid)}</span>
                    </div>
                    {onNavigate && (
                      <Button type="link" onClick={() => onNavigate(item.target)}>
                        查看并处理
                      </Button>
                    )}
                  </section>
                ))}
              </div>
            )}
            {queue.unregistered > 0 && (
              <Alert
                style={{ marginTop: 12 }}
                type="warning"
                showIcon
                message={
                  <span>
                    有 {queue.unregistered} 张已领取取得发票尚未归属合同或登记为费用。
                    {onNavigate && (
                      <Button type="link" onClick={() => onNavigate("sessions")}>
                        查看费用支出
                      </Button>
                    )}
                  </span>
                }
              />
            )}
            <Space style={{ marginTop: 12 }}>
              <strong>业务收付进度</strong>
              <Tag color="orange">尚有待处理项</Tag>
            </Space>
          </>
        )}

        {reconContracts.length > 0 && (
          <div style={{ marginTop: 16 }}>
            <div style={{ fontWeight: 600, marginBottom: 8 }}>合同收付与开票执行核对（已财务核对口径）</div>
            <Table<ContractReconRow>
              size="small"
              rowKey="id"
              pagination={false}
              scroll={{ x: 1080 }}
              dataSource={reconContracts}
              columns={[
                { title: "合同编号", dataIndex: "contract_no", width: 150 },
                { title: "合同名称", dataIndex: "name", ellipsis: true },
                { title: "类型", dataIndex: "contract_role_label", width: 120 },
                { title: "状态", dataIndex: "status", width: 95 },
                { title: "含税合同额", dataIndex: "gross_amount", align: "right", width: 125, render: (v) => <span className="mono-num">{formatDecimalString(v, 2)}</span> },
                { title: "已核对收付", dataIndex: "verified_payment", align: "right", width: 125, render: (v) => <span className="mono-num">{formatDecimalString(v, 2)}</span> },
                { title: "收付差额", dataIndex: "contract_payment_gap", align: "right", width: 120, render: (v) => (v == null ? "—" : <span className="mono-num">{formatDecimalString(v, 2)}</span>) },
                { title: "已归属发票", dataIndex: "invoice_gross", align: "right", width: 125, render: (v) => <span className="mono-num">{formatDecimalString(v, 2)}</span> },
                { title: "开票差额", dataIndex: "contract_invoice_gap", align: "right", width: 120, render: (v) => (v == null ? "—" : <span className="mono-num">{formatDecimalString(v, 2)}</span>) },
              ]}
            />
          </div>
        )}
      </Card>

      {/* Final project closure confirmation (ordinary or cooperation summary) */}
      <FundingSettlement
        key={`settle-${projectId}-${revision}`}
        projectId={projectId}
        title={fundingCount > 0 ? "合作资金与项目最终结清确认" : "项目最终结清确认"}
        showFundingTable={false}
        canConfirm={canConfirm}
        onConfirmed={() => {
          setRevision((n) => n + 1);
          onConfirmed?.();
        }}
      />
    </Space>
  );
}
