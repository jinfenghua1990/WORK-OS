import { Alert, Button, Card, Col, Empty, List, Row, Space, Table, Tag, Timeline } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { issueLabel, type MeetingIssue } from "./MeetingDashboard";
import { money, projectTypeLabel, statuses } from "./projectMeta";

type Row = Record<string, unknown>;
export type SessionItem = {
  id: number;
  session_on: string;
  start_time?: string | null;
  end_time?: string | null;
  meeting_mode?: string | null;
  city?: string | null;
  venue?: string | null;
  note?: string | null;
};
export type OverviewDetail = {
  id: number;
  project_no: string;
  name: string;
  project_type: string;
  meeting_mode?: string | null;
  contract_amount?: string | null;
  city: string;
  venue: string;
  starts_on: string | null;
  ends_on: string | null;
  start_time?: string | null;
  end_time?: string | null;
  customer_name?: string | null;
  association_name?: string | null;
  session_count?: number;
  sessions?: SessionItem[];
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
const weekdays = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
const weekdayOf = (value?: string | null) => {
  if (!value) return "";
  const day = new Date(String(value).slice(0, 10) + "T00:00:00");
  return Number.isNaN(day.getTime()) ? "" : weekdays[day.getDay()];
};
const timeOf = (value?: string | null) => (value ? String(value).slice(0, 5) : "");
const placeText = (...values: (string | null | undefined)[]) => [...new Set(values.map((value) => String(value ?? "").trim()).filter(Boolean))].join(" · ");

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
  const [contracts, setContracts] = useState<Row[]>([]);
  const [issues, setIssues] = useState<MeetingIssue[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    Promise.all([
      apiFetch<Row[]>(base + "/projects/" + detail.id + "/contracts", { signal: controller.signal }),
      apiFetch<Dashboard>(base + "/projects/" + detail.id + "/dashboard", { signal: controller.signal }),
    ])
      .then(([contractRows, dashboard]) => {
        if (controller.signal.aborted) return;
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

  const sessions = detail.sessions ?? [];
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
      <Col xs={24} lg={7}>
        <Card size="small" title="项目基础信息" loading={loading}>
          <table className="wos-kv-table" style={{ width: "100%" }}>
            <tbody>
              {[
                ["会议编号", detail.project_no],
                ["会议名称", detail.name],
                ["客户名称", detail.customer_name || "—"],
                ["协会名称", detail.association_name || "—"],
                ["会议形式", projectTypeLabel(detail.project_type, detail.meeting_mode)],
                ["日期", detail.starts_on ? detail.starts_on + "（" + weekdayOf(detail.starts_on) + "）" + (detail.ends_on && detail.ends_on !== detail.starts_on ? " ~ " + detail.ends_on : "") : "—"],
                ["时间", detail.start_time || detail.end_time ? [timeOf(detail.start_time), timeOf(detail.end_time)].filter(Boolean).join(" - ") : "—"],
                ["地点 / 线上平台", placeText(detail.city, detail.venue) || "—"],
                ["经营主体", detail.entity_name ?? "—"],
                ["负责人", detail.owner_name ?? "待指定"],
                ["项目状态", statuses[detail.status] ?? detail.status],
                ["合同金额", Number(detail.contract_amount ?? 0) > 0 ? money(detail.contract_amount, detail.budget_currency ?? "CNY") : "—"],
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
      <Col xs={24} lg={10}>
        <Card
          size="small"
          title={`场次（${sessions.length}）`}
          loading={loading}
          extra={<Button size="small" type="link" onClick={() => onTab("sessions")}>管理场次</Button>}
        >
          {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 8 }} />}
          <Table<SessionItem>
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={sessions}
            locale={{ emptyText: "本会议暂无场次，可在「场次」页签新增" }}
            columns={[
              { title: "日期", dataIndex: "session_on", width: 110, render: (value: string) => value || "—" },
              { title: "星期", width: 64, render: (_: unknown, row: SessionItem) => weekdayOf(row.session_on) || "—" },
              {
                title: "时间",
                width: 120,
                render: (_: unknown, row: SessionItem) =>
                  row.start_time || row.end_time ? [timeOf(row.start_time), timeOf(row.end_time)].filter(Boolean).join(" - ") : "—",
              },
              {
                title: "会议形式",
                width: 90,
                render: (_: unknown, row: SessionItem) =>
                  row.meeting_mode === "online" ? "线上" : row.meeting_mode === "offline" ? "线下" : "—",
              },
              { title: "城市", dataIndex: "city", width: 100, render: (value: unknown) => String(value || "—") },
              { title: "地点 / 线上平台", dataIndex: "venue", render: (value: unknown) => String(value || "—") },
              { title: "备注", dataIndex: "note", render: (value: unknown) => String(value || "—") },
            ]}
          />
        </Card>
      </Col>
      <Col xs={24} lg={7}>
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
