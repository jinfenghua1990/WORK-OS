import { Alert, Card, Col, Row, Statistic, Table } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { categoryName, money } from "./projectMeta";
import type { OverviewDetail } from "./ProjectOverviewPanel";

type Row = Record<string, unknown>;
const base = "/api/v1/projects/exhibitions";
const num = (value: unknown) => (value === null || value === undefined || value === "" ? 0 : Number(value));

export function ProjectCostPanel({ detail, revision }: { detail: OverviewDetail; revision: number }) {
  const [budgets, setBudgets] = useState<Row[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    apiFetch<Row[]>(base + "/projects/" + detail.id + "/budgets", { signal: controller.signal })
      .then((rows) => {
        if (!controller.signal.aborted) setBudgets(rows);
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
  const booked = Number(detail.accounting_line_count ?? 0) > 0;
  const actualTotal = budgets.reduce((sum, row) => sum + num(row.actual_amount), 0);
  const budgetTotal = budgets.reduce((sum, row) => sum + num(row.budget_total), 0);

  return (
    <Card size="small" title="费用情况（实时汇总）" loading={loading}>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 8 }} />}
      <Row gutter={[8, 8]}>
        {[
          ["预算总额", money(budgetTotal || detail.budget_total, currency)],
          ["实际发生", money(detail.actual_expense, currency)],
          ["已入账收入", booked ? money(detail.accounting_revenue, detail.accounting_currency ?? undefined) : "未入账"],
          ["已过账损益", booked ? money(detail.accounting_profit, detail.accounting_currency ?? undefined) : "未入账"],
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
  );
}
