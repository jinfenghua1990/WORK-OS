import { Alert, Button, Card, Col, Input, Row, Select, Space, Table, Tag } from "antd";
import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import {
  buildProjectProfitCsv,
  formatUnits2,
  rowMarginPct,
  summarizeProjectProfits,
  toUnits4,
  type ProjectProfitRow,
} from "./projectProfitUtils";

export default function ProjectProfitPage({ onNavigate }: { onNavigate?: (path: string) => void }) {
  const [rows, setRows] = useState<ProjectProfitRow[]>([]);
  const [query, setQuery] = useState("");
  const [entityFilter, setEntityFilter] = useState<string | undefined>();
  const [bookingFilter, setBookingFilter] = useState<"all" | "booked" | "unbooked">("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [revision, refresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError("");
    apiFetch<ProjectProfitRow[]>("/api/v1/projects/exhibitions/projects")
      .then((data) => {
        if (current) setRows(data);
      })
      .catch((e) => {
        if (current) {
          setRows([]);
          setError(e instanceof Error ? e.message : "读取项目利润失败");
        }
      })
      .finally(() => {
        if (current) setLoading(false);
      });
    return () => {
      current = false;
    };
  }, [revision]);

  const entities = useMemo(
    () =>
      [...new Set(rows.map((r) => r.entity_name).filter((v): v is string => Boolean(v)))].sort((a, b) =>
        a.localeCompare(b, "zh-CN"),
      ),
    [rows],
  );

  const filtered = useMemo(() => {
    const term = query.trim().toLowerCase();
    return rows.filter((r) => {
      if (term && ![r.name, r.project_no, r.entity_name].some((v) => v?.toLowerCase().includes(term))) {
        return false;
      }
      if (entityFilter && r.entity_name !== entityFilter) return false;
      const booked = r.accounting_line_count > 0 && r.accounting_profit != null;
      if (bookingFilter === "booked" && !booked) return false;
      if (bookingFilter === "unbooked" && booked) return false;
      if (dateFrom || dateTo) {
        const start = r.starts_on ?? "";
        const end = r.ends_on ?? start;
        if (!start) return false;
        if (dateFrom && end < dateFrom) return false;
        if (dateTo && start > dateTo) return false;
      }
      return true;
    });
  }, [rows, query, entityFilter, bookingFilter, dateFrom, dateTo]);

  const summary = useMemo(() => summarizeProjectProfits(filtered), [filtered]);
  const primaryGroup = summary.byCurrency.length === 1 ? summary.byCurrency[0] : null;

  function openProject(projectId: number) {
    if (onNavigate) onNavigate(`/projects/exhibitions?project=${projectId}`);
  }

  function exportCsv() {
    const csv = buildProjectProfitCsv(filtered);
    const blob = new Blob(["\ufeff" + csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "会务项目利润核算.csv";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  const formatCell = (value: string | null, row: ProjectProfitRow, cls?: string) => {
    if (!row.accounting_line_count || value == null) return <span className="muted">未入账</span>;
    const u = toUnits4(value);
    const tone =
      cls === "profit"
        ? u < 0n
          ? "wos-value-negative"
          : u > 0n
            ? "wos-value-positive"
            : ""
        : cls ?? "";
    return <span className={`mono-num ${tone}`.trim()}>{formatUnits2(u)}</span>;
  };

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <div className="wos-page-header" style={{ marginBottom: 0 }}>
        <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
          <Space wrap>
            <h1 className="wos-page-title" style={{ margin: 0 }}>
              会务项目利润核算
            </h1>
            {!loading && !error && (
              <Tag color="blue">
                共 {summary.totalCount} 个项目 · 已过账 {summary.bookedCount} 个 · 未入账 {summary.unbookedCount} 个
              </Tag>
            )}
          </Space>
          <Space wrap>
            <Button className="btn-export" disabled={!filtered.length} onClick={exportCsv}>
              导出 CSV
            </Button>
            <Button loading={loading} onClick={() => refresh((v) => v + 1)}>
              刷新
            </Button>
          </Space>
        </Space>
      </div>

      {/* Currency-isolated GL profit summary KPIs (WORK-OS UI V1.0) */}
      {!error && summary.byCurrency.length > 0 && (
        <Row gutter={[12, 12]}>
          <Col xs={24} sm={12} lg={6}>
            <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-blue)" }}>
              <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                已入账收入合计（已过账 {summary.bookedCount} 个项目）
              </div>
              <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-income-text)" }}>
                {summary.byCurrency.map((g) => `${g.currency} ${g.revenue}`).join(" / ")}
              </div>
            </div>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-orange)" }}>
              <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                已入账成本费用合计
              </div>
              <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-cost-text)" }}>
                {summary.byCurrency.map((g) => `${g.currency} ${g.expense}`).join(" / ")}
              </div>
            </div>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <div
              className="card kpi-card"
              style={{
                height: "100%",
                borderTopColor:
                  primaryGroup && primaryGroup.profitUnits < 0n ? "var(--wos-red)" : "var(--wos-green)",
              }}
            >
              <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                已过账损益净额（收入 − 费用）
              </div>
              <div
                className="kpi-value mono-num"
                style={{
                  marginTop: 4,
                  color:
                    primaryGroup && primaryGroup.profitUnits < 0n
                      ? "var(--wos-loss-text)"
                      : "var(--wos-profit-text)",
                }}
              >
                {summary.byCurrency.map((g) => `${g.currency} ${g.profit}`).join(" / ")}
              </div>
            </div>
          </Col>
          <Col xs={24} sm={12} lg={6}>
            <div className="card kpi-card" style={{ height: "100%", borderTopColor: "var(--wos-purple)" }}>
              <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)" }}>
                整体利润率（单币种口径）
              </div>
              <div className="kpi-value mono-num" style={{ marginTop: 4, color: "var(--wos-domain-ink)" }}>
                {primaryGroup?.marginPct ?? "—"}
              </div>
              <div style={{ fontSize: "var(--wos-size-caption)", color: "var(--text-muted)", marginTop: 4 }}>
                {summary.byCurrency.length > 1 ? "多币种项目不合并计算利润率" : "仅统计已过账损益分录"}
              </div>
            </div>
          </Col>
        </Row>
      )}

      <Card size="small">
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 10 }}
          message="口径说明：按项目累计汇总总账已过账损益分录（不含期初、草稿及投资人出资/退本/分红）；未入账项目不计入合计，多币种分组展示、绝不跨币种相加。双击任意行可直达该项目工作区。"
        />

        <Space className="wos-compact-filters" wrap style={{ marginBottom: 10 }}>
          <Select
            allowClear
            placeholder="全部经营主体"
            style={{ width: 190 }}
            value={entityFilter}
            onChange={setEntityFilter}
            options={entities.map((name) => ({ value: name, label: name }))}
          />
          <Select
            value={bookingFilter}
            onChange={setBookingFilter}
            style={{ width: 150 }}
            options={[
              { value: "all", label: "全部项目" },
              { value: "booked", label: "仅看已入账项目" },
              { value: "unbooked", label: "仅看未入账项目" },
            ]}
          />
          <span>日期范围</span>
          <Input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} style={{ width: 145 }} />
          <span>~</span>
          <Input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} style={{ width: 145 }} />
          <Input.Search
            allowClear
            aria-label="筛选会务项目"
            placeholder="项目名称、编号或主体"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ width: 240 }}
          />
          <Button
            onClick={() => {
              setQuery("");
              setEntityFilter(undefined);
              setBookingFilter("all");
              setDateFrom("");
              setDateTo("");
            }}
          >
            重置
          </Button>
        </Space>

        {error ? (
          <Alert type="error" showIcon message={error} />
        ) : (
          <Table<ProjectProfitRow>
            rowKey="id"
            size="small"
            loading={loading}
            dataSource={filtered}
            pagination={{ defaultPageSize: 25, showSizeChanger: true, showTotal: (t) => `共 ${t} 个项目` }}
            scroll={{ x: 1220 }}
            onRow={(r) => ({
              style: onNavigate ? { cursor: "pointer" } : undefined,
              onDoubleClick: () => openProject(r.id),
            })}
            columns={[
              {
                title: "项目编号",
                dataIndex: "project_no",
                fixed: "left",
                width: 165,
                render: (v: string, r) =>
                  onNavigate ? (
                    <Button type="link" size="small" style={{ padding: 0 }} onClick={() => openProject(r.id)}>
                      {v}
                    </Button>
                  ) : (
                    v
                  ),
              },
              { title: "会务项目", dataIndex: "name", width: 240, ellipsis: true },
              { title: "经营主体", dataIndex: "entity_name", width: 185, ellipsis: true, render: (v) => v || "—" },
              {
                title: "开始日期",
                dataIndex: "starts_on",
                width: 110,
                render: (v: string | null) => <span className="mono-num">{v || "—"}</span>,
              },
              {
                title: "币种",
                dataIndex: "accounting_currency",
                width: 72,
                align: "center",
                render: (v: string | null, r) => (r.accounting_line_count > 0 ? v || r.budget_currency || "CNY" : "—"),
              },
              {
                title: "已入账收入",
                dataIndex: "accounting_revenue",
                width: 140,
                align: "right",
                render: (v, r) => formatCell(v, r, "wos-value-income"),
              },
              {
                title: "已入账费用",
                dataIndex: "accounting_expense",
                width: 140,
                align: "right",
                render: (v, r) => formatCell(v, r, "wos-value-cost"),
              },
              {
                title: "已过账损益",
                dataIndex: "accounting_profit",
                width: 140,
                align: "right",
                render: (v, r) => formatCell(v, r, "profit"),
              },
              {
                title: "利润率",
                width: 95,
                align: "right",
                render: (_, r) => {
                  const pct = rowMarginPct(r);
                  return pct ? <span className="mono-num">{pct}</span> : <span className="muted">—</span>;
                },
              },
              {
                title: "损益分录",
                dataIndex: "accounting_line_count",
                width: 95,
                align: "center",
                render: (n: number) => (n > 0 ? <Tag color="green">{n} 条</Tag> : <span className="muted">暂无分录</span>),
              },
              ...(onNavigate
                ? [
                    {
                      title: "操作",
                      fixed: "right" as const,
                      width: 95,
                      render: (_: unknown, r: ProjectProfitRow) => (
                        <Button size="small" type="link" onClick={() => openProject(r.id)}>
                          打开项目
                        </Button>
                      ),
                    },
                  ]
                : []),
            ]}
            summary={() =>
              filtered.length > 0 ? (
                <Table.Summary fixed>
                  <Table.Summary.Row>
                    <Table.Summary.Cell index={0} colSpan={5}>
                      已过账合计（{summary.bookedCount} / {summary.totalCount} 个项目）
                    </Table.Summary.Cell>
                    <Table.Summary.Cell index={5} align="right">
                      <span className="mono-num wos-value-income">
                        {summary.byCurrency.length
                          ? summary.byCurrency.map((g) => `${g.currency} ${g.revenue}`).join(" / ")
                          : "—"}
                      </span>
                    </Table.Summary.Cell>
                    <Table.Summary.Cell index={6} align="right">
                      <span className="mono-num wos-value-cost">
                        {summary.byCurrency.length
                          ? summary.byCurrency.map((g) => `${g.currency} ${g.expense}`).join(" / ")
                          : "—"}
                      </span>
                    </Table.Summary.Cell>
                    <Table.Summary.Cell index={7} align="right">
                      <span className="mono-num wos-value-positive">
                        {summary.byCurrency.length
                          ? summary.byCurrency.map((g) => `${g.currency} ${g.profit}`).join(" / ")
                          : "—"}
                      </span>
                    </Table.Summary.Cell>
                    <Table.Summary.Cell index={8} align="right">
                      —
                    </Table.Summary.Cell>
                    <Table.Summary.Cell index={9} colSpan={onNavigate ? 2 : 1} />
                  </Table.Summary.Row>
                </Table.Summary>
              ) : null
            }
          />
        )}
      </Card>
    </Space>
  );
}
