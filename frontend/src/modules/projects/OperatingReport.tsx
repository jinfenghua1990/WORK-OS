import { Alert, Button, Card, Space, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { formatDecimalString } from "../../shared/utils/decimal";

type Settlement = {
  project: { budget_currency?: string };
  figures: { contract_income: string; payments_in: string; receivables: string };
  expense_followup: { company_paid: string; company_due: string; personal_advance: string; personal_reimbursed: string; personal_due: string };
};
type Invoice = { direction?: string; expense_id?: number | null; tax_status?: string; is_red?: boolean; red_offset_status?: string };
type Item = { key: string; title: string; due: string | null; paid: string | null; remaining: string; target: "income" | "sessions" };

export function OperatingReport({ projectId, onNavigate }: { projectId: number; onNavigate?: (tab: string) => void }) {
  const [settlement, setSettlement] = useState<Settlement | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true); setError("");
    Promise.all([
      apiFetch<Settlement>(`/api/v1/projects/exhibitions/projects/${projectId}/settlement`, {signal: controller.signal}),
      apiFetch<Invoice[]>(`/api/v1/projects/exhibitions/projects/${projectId}/invoices`, {signal: controller.signal}),
    ]).then(([summary, rows]) => { if (!controller.signal.aborted) { setSettlement(summary); setInvoices(rows); } })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : String(err)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [projectId, revision]);
  const money = (value: string | null) => value === null ? "—" : `${settlement?.project.budget_currency ?? "CNY"} ${formatDecimalString(value, 2)}`;
  const f = settlement?.expense_followup;
  const unregistered = invoices.filter(invoice => invoice.direction === "input" && invoice.expense_id == null && invoice.tax_status !== "void" && !invoice.is_red && invoice.red_offset_status !== "full").length;
  const items: Item[] = settlement && f ? [
    {key:"income", title:"合同收入", due:settlement.figures.contract_income, paid:settlement.figures.payments_in, remaining:settlement.figures.receivables, target:"income"},
    {key:"company", title:"公司支出", due:String(Number(f.company_paid) + Number(f.company_due)), paid:f.company_paid, remaining:f.company_due, target:"sessions"},
    {key:"employee", title:"个人垫付报销", due:String(Number(f.personal_reimbursed) + Number(f.personal_due)), paid:f.personal_reimbursed, remaining:f.personal_due, target:"sessions"},
  ] : [];
  const open = items.filter(item => Number(item.remaining) > 0);
  const settled = !!settlement && open.length === 0 && unregistered === 0;
  return <Card title="项目结算汇总" loading={loading} extra={<Button onClick={() => setRevision(value => value + 1)}>刷新</Button>}>
    {error && <Alert type="error" showIcon message={error} style={{marginBottom: 12}} />}
    {settlement && <>
      <div className="settlement-summary-cards">
        {items.map((item, index) => {
          const pending = Number(item.remaining) > 0;
          return <section className={`settlement-summary-card ${pending ? "is-pending" : "is-clear"}`} key={item.key}>
            <div className="settlement-card-header"><span>{["待收款", "待付款", "待报销"][index]}</span><Tag color={pending ? "orange" : "green"}>{pending ? "待处理" : "已结清"}</Tag></div>
            <strong>{money(item.remaining)}</strong>
            <div className="settlement-card-detail"><span>{item.title}</span><span>应结 {money(item.due)}</span><span>已结 {money(item.paid)}</span></div>
            {pending && onNavigate && <Button type="link" onClick={() => onNavigate(item.target)}>查看并处理</Button>}
          </section>;
        })}
      </div>
      {unregistered > 0 && <Alert style={{marginTop: 12}} type="warning" showIcon message={<span>有 {unregistered} 张已领取发票尚未登记为费用，需先处理。{onNavigate && <Button type="link" onClick={() => onNavigate("sessions")}>查看费用支出</Button>}</span>} />}
      <Space style={{marginTop: 16}}><strong>结算进度</strong><Tag color={settled ? "green" : "orange"}>{settled ? "已结清" : "尚未结清"}</Tag></Space>
    </>}
  </Card>;
}
