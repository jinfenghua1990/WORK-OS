import { useCallback, useEffect, useState } from "react";
import {
  AccountBookOutlined,
  CopyOutlined,
  FileDoneOutlined,
  FileTextOutlined,
  ReconciliationOutlined,
  RollbackOutlined,
  SyncOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";
import { Alert, Button, Card, Col, DatePicker, Radio, Row, Space, Spin, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";
import { apiFetch } from "../../shared/api/client";

type BucketSummary = {
  count: number;
  net: string;
  tax: string;
  gross: string;
};

type SummaryRow = {
  invoice_type: string;
  blue: BucketSummary;
  red: BucketSummary;
};

type TrendPoint = {
  period_ym: string;
  count: number;
  net: string;
  tax: string;
  gross: string;
};

type DashboardSummaryPayload = {
  entity_id: number;
  scope: "month" | "quarter" | "year";
  date_from: string;
  date_to: string;
  overview: {
    invoice_count: number;
    net_total: string;
    tax_total: string;
    gross_total: string;
  };
  summary_rows: SummaryRow[];
  trend: TrendPoint[];
};

function fmtMoney(value: string | number): string {
  const n = Number(value || 0);
  if (!Number.isFinite(n)) return "¥ 0.00";
  return `¥ ${n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function SvgLineChart({
  data,
  series,
  height = 200,
  unit = "",
}: {
  data: TrendPoint[];
  series: { key: "gross" | "tax" | "count"; label: string; color: string; fill?: string }[];
  height?: number;
  unit?: string;
}) {
  if (!data.length) {
    return <Typography.Text type="secondary">暂无趋势数据</Typography.Text>;
  }
  const width = 560;
  const padL = 56;
  const padR = 16;
  const padT = 18;
  const padB = 34;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const allValues = series.flatMap((s) => data.map((d) => Math.max(0, Number(d[s.key] || 0))));
  const rawMax = Math.max(...allValues, 0);
  const maxVal = rawMax > 0 ? rawMax * 1.15 : 10;

  const xOf = (idx: number) =>
    data.length <= 1 ? padL + plotW / 2 : padL + (idx / (data.length - 1)) * plotW;
  const yOf = (val: number) => padT + plotH - (Math.max(0, val) / maxVal) * plotH;

  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((r) => r * maxVal);

  return (
    <div>
      <Space size="middle" wrap style={{ marginBottom: 8 }}>
        {series.map((s) => {
          const total = data.reduce((acc, d) => acc + Number(d[s.key] || 0), 0);
          const display = s.key === "count" ? `${total}${unit}` : fmtMoney(total);
          return (
            <span key={s.key} style={{ fontSize: 12, color: "#4b5563" }}>
              <span
                style={{
                  display: "inline-block",
                  width: 8,
                  height: 8,
                  borderRadius: "50%",
                  border: `2px solid ${s.color}`,
                  marginRight: 6,
                }}
              />
              {s.label}：<strong>{display}</strong>
            </span>
          );
        })}
      </Space>
      <svg viewBox={`0 0 ${width} ${height}`} style={{ width: "100%", height, display: "block" }}>
        {yTicks.map((tick, i) => {
          const y = yOf(tick);
          return (
            <g key={i}>
              <line x1={padL} y1={y} x2={width - padR} y2={y} stroke="#eef1f6" strokeWidth={1} />
              <text x={padL - 8} y={y + 4} textAnchor="end" fontSize={10} fill="#8c95a6">
                {tick >= 10000 ? `${(tick / 10000).toFixed(1)}万` : Math.round(tick)}
              </text>
            </g>
          );
        })}
        {series.map((s) => {
          const pts = data.map((d, i) => `${xOf(i).toFixed(1)},${yOf(Number(d[s.key] || 0)).toFixed(1)}`);
          const linePath = `M ${pts.join(" L ")}`;
          const areaPath =
            s.fill && data.length > 1
              ? `${linePath} L ${xOf(data.length - 1).toFixed(1)},${(padT + plotH).toFixed(1)} L ${xOf(0).toFixed(1)},${(padT + plotH).toFixed(1)} Z`
              : "";
          return (
            <g key={s.key}>
              {areaPath && <path d={areaPath} fill={s.fill} />}
              <path d={linePath} fill="none" stroke={s.color} strokeWidth={2} />
              {data.map((d, i) => (
                <circle
                  key={`${s.key}-${d.period_ym}`}
                  cx={xOf(i)}
                  cy={yOf(Number(d[s.key] || 0))}
                  r={2.8}
                  fill="#ffffff"
                  stroke={s.color}
                  strokeWidth={1.6}
                >
                  <title>{`${d.period_ym} ${s.label}: ${s.key === "count" ? d.count : fmtMoney(d[s.key])}`}</title>
                </circle>
              ))}
            </g>
          );
        })}
        {data.map((d, i) => {
          const monthLabel = `${Number(d.period_ym.slice(5, 7))}月`;
          const showYear = i === 0 || d.period_ym.endsWith("-01");
          return (
            <text
              key={d.period_ym}
              x={xOf(i)}
              y={height - 14}
              textAnchor="middle"
              fontSize={10}
              fill="#6b7280"
            >
              {showYear ? `${d.period_ym.slice(0, 4)}/${monthLabel}` : monthLabel}
            </text>
          );
        })}
      </svg>
    </div>
  );
}

export function LemonInvoiceDashboard({
  entityId,
  liveReady,
  onOpenIssue,
  onOpenDrafts,
  onNavigate,
}: {
  entityId: number;
  liveReady: boolean;
  onOpenIssue: (invoiceType: 0 | 1) => void;
  onOpenDrafts: () => void;
  onNavigate: (path: string) => void;
}) {
  const [scope, setScope] = useState<"month" | "quarter" | "year">("month");
  const [customRange, setCustomRange] = useState<[string, string] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [summary, setSummary] = useState<DashboardSummaryPayload | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams({
        entity_id: String(entityId),
        scope,
      });
      if (customRange) {
        params.set("date_from", customRange[0]);
        params.set("date_to", customRange[1]);
      }
      const res = await apiFetch<DashboardSummaryPayload>(
        `/api/v1/tax-integration/cloud-invoice/dashboard-summary?${params.toString()}`,
      );
      setSummary(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取开票概览失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, scope, customRange]);

  useEffect(() => {
    void load();
  }, [load]);

  const shortcuts = [
    {
      key: "normal",
      label: "开具普票",
      bg: "#22c55e",
      icon: <FileDoneOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onOpenIssue(0),
    },
    {
      key: "special",
      label: "开具专票",
      bg: "#f59e0b",
      icon: <FileTextOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onOpenIssue(1),
    },
    {
      key: "copy",
      label: "复制开票",
      bg: "#3b82f6",
      icon: <CopyOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: onOpenDrafts,
    },
    {
      key: "quick",
      label: "快速开票",
      bg: "#f97316",
      icon: <ThunderboltOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onOpenIssue(0),
    },
    {
      key: "records",
      label: "开票记录",
      bg: "#eab308",
      icon: <FileTextOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onNavigate("/treasury/invoices-out"),
    },
    {
      key: "red",
      label: "红票管理",
      bg: "#ef4444",
      icon: <RollbackOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onNavigate("/treasury/invoices-out"),
    },
    {
      key: "recon",
      label: "未开票对账",
      bg: "#6366f1",
      icon: <ReconciliationOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onNavigate("/treasury/tax-recon"),
    },
    {
      key: "finance",
      label: "云财务对接",
      bg: "#0ea5e9",
      icon: <AccountBookOutlined style={{ fontSize: 22, color: "#fff" }} />,
      onClick: () => onNavigate("/lemon/finance"),
    },
  ];

  const columns: ColumnsType<SummaryRow> = [
    {
      title: "发票类型",
      dataIndex: "invoice_type",
      width: 110,
      render: (val: string) => {
        if (val === "普票") {
          return (
            <span>
              <span style={{ display: "inline-block", width: 7, height: 7, borderRadius: "50%", background: "#3b82f6", marginRight: 6 }} />
              {val}
            </span>
          );
        }
        if (val === "专票") {
          return (
            <span>
              <span style={{ display: "inline-block", width: 7, height: 7, borderRadius: "50%", background: "#22c55e", marginRight: 6 }} />
              {val}
            </span>
          );
        }
        return <strong>{val}</strong>;
      },
    },
    {
      title: "蓝字发票",
      children: [
        {
          title: "数量（张）",
          align: "right",
          render: (_, r) => (r.invoice_type === "合计" ? <strong>{r.blue.count}</strong> : r.blue.count),
        },
        {
          title: "金额（元）",
          align: "right",
          render: (_, r) => (r.invoice_type === "合计" ? <strong>{r.blue.net}</strong> : r.blue.net),
        },
        {
          title: "税额（元）",
          align: "right",
          render: (_, r) => (r.invoice_type === "合计" ? <strong>{r.blue.tax}</strong> : r.blue.tax),
        },
        {
          title: "价税合计（元）",
          align: "right",
          render: (_, r) => (r.invoice_type === "合计" ? <strong>{r.blue.gross}</strong> : r.blue.gross),
        },
      ],
    },
    {
      title: "红字发票",
      children: [
        {
          title: "数量（张）",
          align: "right",
          render: (_, r) => (
            <span style={{ color: r.red.count > 0 ? "#cf1322" : undefined, fontWeight: r.invoice_type === "合计" ? 600 : 400 }}>
              {r.red.count}
            </span>
          ),
        },
        {
          title: "金额（元）",
          align: "right",
          render: (_, r) => (
            <span style={{ color: Number(r.red.net) > 0 ? "#cf1322" : undefined, fontWeight: r.invoice_type === "合计" ? 600 : 400 }}>
              {r.red.net}
            </span>
          ),
        },
        {
          title: "税额（元）",
          align: "right",
          render: (_, r) => (
            <span style={{ color: Number(r.red.tax) > 0 ? "#cf1322" : undefined, fontWeight: r.invoice_type === "合计" ? 600 : 400 }}>
              {r.red.tax}
            </span>
          ),
        },
        {
          title: "价税合计（元）",
          align: "right",
          render: (_, r) => (
            <span style={{ color: Number(r.red.gross) > 0 ? "#cf1322" : undefined, fontWeight: r.invoice_type === "合计" ? 600 : 400 }}>
              {r.red.gross}
            </span>
          ),
        },
      ],
    },
  ];

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small" title="常用功能">
        <Row gutter={[12, 12]}>
          {shortcuts.map((item) => (
            <Col key={item.key} xs={12} sm={6} md={3}>
              <button
                type="button"
                onClick={item.onClick}
                style={{
                  width: "100%",
                  border: "none",
                  background: "transparent",
                  cursor: "pointer",
                  padding: "10px 4px",
                  display: "flex",
                  flexDirection: "column",
                  alignItems: "center",
                  gap: 8,
                  borderRadius: 6,
                }}
              >
                <div
                  style={{
                    width: 44,
                    height: 44,
                    borderRadius: 10,
                    background: item.bg,
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    boxShadow: "0 2px 6px rgba(15, 23, 42, 0.12)",
                  }}
                >
                  {item.icon}
                </div>
                <span style={{ fontSize: 13, color: "#1f2937" }}>{item.label}</span>
              </button>
            </Col>
          ))}
        </Row>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      <Spin spinning={loading}>
        <Card
          size="small"
          title="开票概览"
          extra={
            <Space wrap size="small">
              <Radio.Group
                size="small"
                value={customRange ? "" : scope}
                onChange={(e) => {
                  setCustomRange(null);
                  setScope(e.target.value);
                }}
                optionType="button"
              >
                <Radio.Button value="month">本月</Radio.Button>
                <Radio.Button value="quarter">本季度</Radio.Button>
                <Radio.Button value="year">本年</Radio.Button>
              </Radio.Group>
              <DatePicker.RangePicker
                size="small"
                onChange={(_, strs) => {
                  if (strs[0] && strs[1]) setCustomRange([strs[0], strs[1]]);
                  else setCustomRange(null);
                }}
              />
              <Button size="small" icon={<SyncOutlined />} onClick={() => void load()} />
            </Space>
          }
        >
          <Row gutter={[16, 16]} style={{ marginBottom: 18 }}>
            <Col xs={12} md={6}>
              <div style={{ color: "#6b7280", fontSize: 12 }}>开票金额（不含税）</div>
              <div style={{ fontSize: 22, fontWeight: 700, marginTop: 4 }}>
                {fmtMoney(summary?.overview.net_total ?? 0)}
              </div>
              <div style={{ color: "#9ca3af", fontSize: 11 }}>
                {summary ? `${summary.date_from} ~ ${summary.date_to}` : "统计当前账套销项台账"}
              </div>
            </Col>
            <Col xs={12} md={6}>
              <div style={{ color: "#6b7280", fontSize: 12 }}>税额</div>
              <div style={{ fontSize: 22, fontWeight: 700, marginTop: 4 }}>
                {fmtMoney(summary?.overview.tax_total ?? 0)}
              </div>
              <div style={{ color: "#9ca3af", fontSize: 11 }}>按开票日期实时汇总</div>
            </Col>
            <Col xs={12} md={6}>
              <div style={{ color: "#6b7280", fontSize: 12 }}>价税合计</div>
              <div style={{ fontSize: 22, fontWeight: 700, marginTop: 4 }}>
                {fmtMoney(summary?.overview.gross_total ?? 0)}
              </div>
              <div style={{ color: "#9ca3af", fontSize: 11 }}>含蓝字与红字净额</div>
            </Col>
            <Col xs={12} md={6}>
              <div style={{ color: "#6b7280", fontSize: 12 }}>本期开票 / 通道状态</div>
              <div style={{ fontSize: 22, fontWeight: 700, marginTop: 4 }}>
                {summary?.overview.invoice_count ?? 0} 张
              </div>
              <div style={{ marginTop: 2 }}>
                {liveReady ? (
                  <Tag color="success">正式开票通道已就绪</Tag>
                ) : (
                  <Tag color="warning">可用额度待接通后同步</Tag>
                )}
              </div>
            </Col>
          </Row>

          <Typography.Title level={5} style={{ marginTop: 4, marginBottom: 10 }}>
            开票信息汇总
          </Typography.Title>
          <Table<SummaryRow>
            rowKey="invoice_type"
            size="small"
            bordered
            pagination={false}
            dataSource={summary?.summary_rows ?? []}
            columns={columns}
            scroll={{ x: 820 }}
          />
        </Card>
      </Spin>

      <Card size="small" title="趋势分析（近 12 个月）">
        <Row gutter={[24, 16]}>
          <Col xs={24} lg={12}>
            <SvgLineChart
              data={summary?.trend ?? []}
              series={[
                { key: "gross", label: "开票金额（含税）", color: "#2563eb" },
                { key: "tax", label: "开票税额", color: "#22c55e" },
              ]}
            />
          </Col>
          <Col xs={24} lg={12}>
            <SvgLineChart
              data={summary?.trend ?? []}
              unit="张"
              series={[
                {
                  key: "count",
                  label: "开票数量",
                  color: "#2563eb",
                  fill: "rgba(37, 99, 235, 0.12)",
                },
              ]}
            />
          </Col>
        </Row>
      </Card>
    </Space>
  );
}
