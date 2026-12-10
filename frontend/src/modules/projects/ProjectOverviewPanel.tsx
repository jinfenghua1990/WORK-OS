import { Alert, Card, Col, Empty, List, Row, Space, Statistic, Table, Tag, Timeline } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { issueLabel, type MeetingIssue } from "./MeetingDashboard";
import { categoryName, money, projectTypeName, statuses } from "./projectMeta";

type Row = Record<string, unknown>;
export type OverviewDetail = {
  id: number;
  project_no: string;
  name: string;
  project_type: string;
  city: string;
  venue: string;
  starts_on: string | null;
  ends_on: string | null;
  status: string;
  created_at?: string;
  entity_name?: string | null;
  owner_name?: string | null;
  budget_currency?: string;
  budget_total?: string;
  actual_expense?: string;
  contract_income?: string;
  accounting_currency?: string | null;
  accounting_revenue?: string | null;
  accounting_profit?: string | null;
  accounting_line_count?: number;
};
type Dashboard = { issue_details: MeetingIssue[] };
const base = "/api/v1/projects/exhibitions";
const num = (value: unknown) => (value === null || value === undefined || value === "" ? 0 : Number(value));

export function ProjectOverviewPanel({
  detail,
  revision,
  onOpen,
  onTab,
}: {
  detail: OverviewDetail;
  revision: number;
  onOpen: (issue: MeetingIssue) => void;
  onTab: (tab: string) => void;
}) {
  const [budgets, setBudgets] = useState<Row[]>([]);
  const [contracts, setContracts] = useState<Row[]>([]);
  const [issues, setIssues] = useState<MeetingIssue[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    Promise.all([
      apiFetch<Row[]>(base + "/projects/" + detail.id + "/budgets", { signal: controller.signal }),
      apiFetch<Row[]>(base + "/projects/" + detail.id + "/contracts", { signal: controller.signal }),
      apiFetch<Dashboard>(base + "/projects/" + detail.id + "/dashboard", { signal: controller.signal }),
    ])
      .then(([budgetRows, contractRows, dashboard]) => {
        if (controller.signal.aborted) return;
        setBudgets(budgetRows);
        setContracts(contractRows);
        setIssues(dashboard.issue_details ?? []);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(e instanceof Error ? e.message : String(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [detail.id, revision]);

  const currency = detail.budget_currency ?? "CNY";
  const booked = Number(detail.accounting_line_count??0)>0;
  const actualTotal = budgets.reduce((sum, row) => sum + num(row.actual_amount), 0);
  const budgetTotal = budgets.reduce((sum, row) => sum + num(row.budget_total), 0);
  const signed = contracts.filter((row) => ["signed", "performing", "completed"].includes(String(row.status)));
  const signedOn = signed.map((row) => String(row.signed_on ?? "")).filter(Boolean).sort().pop();

  const progress = [
    { label: "项目立项", date: detail.created_at ? String(detail.created_at).slice(0, 10) : "", state: "done" },
    { label: "合同签订", date: signedOn ?? "", state: signed.length ? "done" : "todo" },
    {
      label: "项目执行",
      date: [detail.starts_on, detail.ends_on].filter(Boolean).join(" ~ "),
      state: ["settled", "archived"].includes(detail.status) ? "done" : ["executing", "closing"].includes(detail.status) ? "doing" : "todo",
    },
    {
      label: "项目结算",
      date: "",
      state: ["settled", "archived"].includes(detail.status) ? "done" : detail.status === "closing" ? "doing" : "todo",
    },
    { label: "项目决算", date: "", state: detail.status === "archived" ? "done" : "todo" },
  ];
  const stateText: Record<string, string> = { done: "已完成", doing: "进行中", todo: "待定" };

  return (
    <Row gutter={[12, 12]}>
      <Col xs={24} lg={5}>
        <Card size="small" title="项目基本信息" loading={loading}>
          <table className="wos-kv-table" style={{ width: "100%" }}>
            <tbody>
              {[
                ["项目编号", detail.project_no],
                ["项目名称", detail.name],
                ["项目类型", projectTypeName(detail.project_type)],
                ["举办地点", [detail.city, detail.venue].filter(Boolean).join(" · ") || "—"],
                ["举办时间", [detail.starts_on, detail.ends_on].filter(Boolean).join(" ~ ") || "—"],
                ["经营主体", detail.entity_name ?? "—"],
                ["项目负责人", detail.owner_name ?? "待指定"],
                ["项目状态", statuses[detail.status] ?? detail.status],
              ].map(([label, value]) => (
                <tr key={label}>
                  <th style={{ textAlign: "left", fontWeight: 400, color: "var(--text-muted, inherit)", width: 92, verticalAlign: "top" }}>{label}</th>
                  <td>{value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      </Col>
      <Col xs={24} lg={13}>
        <Card size="small" title="项目核心数据（实时汇总）" loading={loading}>
          {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 8 }} />}
          <Row gutter={[8, 8]}>
            {[
              ["预算总额", money(budgetTotal || detail.budget_total, currency)],
              ["实际发生", money(detail.actual_expense, currency)],
              ["已入账收入", booked?money(detail.accounting_revenue, detail.accounting_currency??undefined):"未入账"],
              ["已过账损益", booked?money(detail.accounting_profit, detail.accounting_currency??undefined):"未入账"],
            ].map(([title, value]) => (
              <Col key={title} xs={12} sm={6}>
                <Card size="small">
                  <Statistic title={title} value={value} valueStyle={{ fontSize: 18 }} />
                </Card>
              </Col>
            ))}
          </Row>
          <Alert
            type="info"
            showIcon
            style={{ margin: "10px 0" }}
            message="预算及登记费用为业务口径；收入和损益仅依据已过账总账，与会务清单一致。"
          />
          <h4 style={{ margin: "4px 0 8px" }}>收支构成（按科目）</h4>
          <Table
            size="small"
            rowKey="category"
            pagination={false}
            dataSource={budgets}
            locale={{ emptyText: "尚未设置分类预算" }}
            columns={[
              { title: "科目类别", dataIndex: "category", render: (value: unknown) => categoryName(value) },
              { title: "预算金额", dataIndex: "budget_total", align: "right", render: (value: unknown) => money(value) },
              { title: "实际发生", dataIndex: "actual_amount", align: "right", render: (value: unknown) => money(value) },
              {
                title: "占比",
                align: "right",
                width: 90,
                render: (_: unknown, row: Row) =>
                  actualTotal > 0 ? ((num(row.actual_amount) / actualTotal) * 100).toFixed(1) + "%" : "—",
              },
            ]}
            summary={() => (
              <Table.Summary.Row>
                <Table.Summary.Cell index={0}>合计</Table.Summary.Cell>
                <Table.Summary.Cell index={1} align="right">{money(budgetTotal)}</Table.Summary.Cell>
                <Table.Summary.Cell index={2} align="right">{money(actualTotal)}</Table.Summary.Cell>
                <Table.Summary.Cell index={3} align="right">{actualTotal > 0 ? "100.0%" : "—"}</Table.Summary.Cell>
              </Table.Summary.Row>
            )}
          />
        </Card>
      </Col>
      <Col xs={24} lg={6}>
        <Card size="small" title="项目进度" loading={loading}>
          <Timeline
            items={progress.map((node) => ({
              color: node.state === "done" ? "green" : node.state === "doing" ? "blue" : "gray",
              children: (
                <div>
                  <div>
                    <strong>{node.label}</strong>{" "}
                    <Tag color={node.state === "done" ? "green" : node.state === "doing" ? "blue" : "default"}>{stateText[node.state]}</Tag>
                  </div>
                  {node.date && <div style={{ color: "var(--text-muted, inherit)" }}>{node.date}</div>}
                </div>
              ),
            }))}
          />
        </Card>
        <Card size="small" title={`待办事项（${issues.length}）`} style={{ marginTop: 12 }} loading={loading}>
          {issues.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无待办" />
          ) : (
            <List
              size="small"
              dataSource={issues.slice(0, 5)}
              renderItem={(issue) => (
                <List.Item
                  style={{ cursor: "pointer" }}
                  onClick={() => onOpen(issue)}
                  actions={[<Tag key="state" color="orange">待处理</Tag>]}
                >
                  <List.Item.Meta
                    title={issueLabel(issue)}
                    description={
                      <Space size={6}>
                        <span>{issue.reference}</span>
                        {issue.amount != null && <span>{money(issue.amount, issue.currency)}</span>}
                      </Space>
                    }
                  />
                </List.Item>
              )}
            />
          )}
          <a onClick={() => onTab("tasks")}>查看全部待办 →</a>
        </Card>
      </Col>
    </Row>
  );
}
