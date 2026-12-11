import { Alert, Button, Card, Space, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { formatDecimalString } from "../../shared/utils/decimal";

type Settlement = {
  project: { budget_currency?: string };
  figures: { contract_income: string; payments_in: string; receivables: string };
  expense_followup: { total: string; company_paid: string; company_due: string; personal_reimbursed: string; personal_due: string };
};
type Invoice = { direction?: string; expense_id?: number | null; tax_status?: string; is_red?: boolean; red_offset_status?: string };
type Snapshot = { projectId: number; revision: number; summary: Settlement; invoices: Invoice[] };
type Item = { key: string; title: string; paid: string; remaining: string; target: "income" | "sessions" };

const decimal = /^-?\d+(\.\d+)?$/;
const nonZero = (value: string) => /[1-9]/.test(value);
const positive = (value: string) => !value.startsWith("-") && nonZero(value);

export function getSettlementQueue(summary: Settlement, invoices: Invoice[]) {
  const f = summary.expense_followup;
  const s = summary.figures;
  const items: Item[] = [
    {key:"income", title:"待收款", paid:s.payments_in, remaining:s.receivables, target:"income"},
    {key:"company", title:"待付款", paid:f.company_paid, remaining:f.company_due, target:"sessions"},
    {key:"employee", title:"待报销", paid:f.personal_reimbursed, remaining:f.personal_due, target:"sessions"},
  ];
  // Never treat missing or invalid balances as zero or as closed.
  const totals = [s.contract_income, s.payments_in, f.total, f.company_paid, f.personal_reimbursed];
  const valid = totals.every(value => typeof value === "string" && decimal.test(value)) &&
    items.every(item => typeof item.remaining === "string" && decimal.test(item.remaining) && !item.remaining.startsWith("-"));
  if (!valid) return { state: "invalid" as const, open: [], unregistered: 0 };
  const open = items.filter(item => positive(item.remaining));
  const unregistered = invoices.filter(invoice => invoice.direction === "input" && invoice.expense_id == null && invoice.tax_status !== "void" && !invoice.is_red && invoice.red_offset_status !== "full").length;
  const state = open.length || unregistered ? "open" : totals.some(nonZero) ? "clear" : "empty";
  return { state, open, unregistered };
}

export function OperatingReport({ projectId, onNavigate }: { projectId: number; onNavigate?: (tab: string) => void }) {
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
      apiFetch<Settlement>("/api/v1/projects/exhibitions/projects/" + projectId + "/settlement", {signal: controller.signal}),
      apiFetch<Invoice[]>("/api/v1/projects/exhibitions/projects/" + projectId + "/invoices", {signal: controller.signal}),
    ]).then(([summary, invoices]) => {
      if (!controller.signal.aborted) setSnapshot({ projectId, revision, summary, invoices });
    }).catch(err => {
      if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [projectId, revision]);
  const current = snapshot?.projectId === projectId && snapshot.revision === revision && !error ? snapshot : null;
  const queue = current && getSettlementQueue(current.summary,current.invoices);
  const money = (value: string) => (current?.summary.project.budget_currency ?? "CNY") + " " + formatDecimalString(value, 2);
  return <Card title="项目结算汇总" loading={loading}
      extra={<Button disabled={loading} onClick={() => { setError(""); setLoading(true); setRevision(value => value + 1); }}>刷新</Button>}>
    {error && <Alert type="error" showIcon message="结算读取失败，状态待核对" description={error} />}
    {queue?.state === "invalid" && <Alert type="warning" showIcon message="账款数据不完整，暂不能判断是否有未结事项。" />}
    {queue?.state === "empty" && <Alert type="info" showIcon message="暂无可结算记录" description="还没有录入合同金额、收款或支出。" />}
    {queue?.state === "clear" && <Alert type="success" showIcon message="当前无未结事项" />}
    {queue?.state === "open" && <>
      {queue.open.length > 0 && <div className="settlement-summary-cards">
        {queue.open.map(item => <section className="settlement-summary-card is-pending" key={item.key}>
          <div className="settlement-card-header"><span>{item.title}</span><Tag color="orange">待处理</Tag></div>
          <strong>{money(item.remaining)}</strong>
          <div className="settlement-card-detail"><span>已结 {money(item.paid)}</span></div>
          {onNavigate && <Button type="link" onClick={() => onNavigate(item.target)}>查看并处理</Button>}
        </section>)}
      </div>}
      {queue.unregistered > 0 && <Alert style={{marginTop: 12}} type="warning" showIcon
        message={<span>有 {queue.unregistered} 张已领取发票尚未登记为费用。{onNavigate && <Button type="link" onClick={() => onNavigate("sessions")}>查看费用支出</Button>}</span>} />}
      <Space style={{marginTop: 16}}><strong>结算进度</strong><Tag color="orange">尚未结清</Tag></Space>
    </>}
  </Card>;
}
