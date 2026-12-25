import { useEffect, useState } from "react";
import { Alert, Button, Card, Col, Input, Row, Select, Space, Statistic, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type ComparisonRow = {
  key: string;
  item: string;
  workos_value: string;
  lemon_value: string | null;
  diff: string | null;
  status: "match" | "diff" | "pending_lemon" | "local_only";
  note: string;
};

type ParallelTestResult = {
  entity_id: number;
  entity_name: string;
  period_ym: string;
  accounting_standard: string;
  lemon: {
    status: string;
    message?: string;
    voucher_count?: number;
  };
  invoice_draft_check: {
    checked_count: number;
    mismatch_count: number;
    all_balanced: boolean;
    formal_issue_executed: boolean;
    note: string;
  };
  comparisons: ComparisonRow[];
};

const STATUS_META: Record<ComparisonRow["status"], { label: string; color: string }> = {
  match: { label: "一致", color: "success" },
  diff: { label: "有差异", color: "error" },
  pending_lemon: { label: "待云端对照", color: "default" },
  local_only: { label: "本地口径", color: "processing" },
};

export default function ParallelTestPanel() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState<string>("2026-09");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const [data, setData] = useState<ParallelTestResult>();

  useEffect(() => {
    let active = true;
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        const activeRows = rows.filter((e) => e.is_active);
        setEntities(activeRows);
        setEntityId((prev) => prev ?? activeRows[0]?.id);
      })
      .catch(() => {
        if (active) setEntities([]);
      });
    return () => {
      active = false;
    };
  }, []);

  async function runTest() {
    if (!entityId) return;
    setLoading(true);
    setError(undefined);
    try {
      const qs = new URLSearchParams({
        entity_id: String(entityId),
        period_ym: periodYm.trim(),
      });
      const res = await apiFetch<ParallelTestResult>(
        `/api/v1/tax-integration/cloud-finance/parallel-test?${qs.toString()}`
      );
      setData(res);
    } catch (e) {
      setData(undefined);
      setError(e instanceof Error ? e.message : "运行平行测试失败");
    } finally {
      setLoading(false);
    }
  }

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Alert
        type="info"
        showIcon
        message="自动化测试与对账（WORK-OS vs 柠檬云 · 只读平行测试）"
        description="默认以 2026-09 为首轮对照期间（柠檬云已实测读到 14 张凭证）。本页仅做只读测算与差异对比，不执行正式开票，不修改任何正式账套。"
      />

      <Card size="small">
        <Space wrap>
          <Select
            value={entityId}
            placeholder="选择经营主体"
            style={{ minWidth: 240 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={setEntityId}
          />
          <Input
            value={periodYm}
            onChange={(e) => setPeriodYm(e.target.value)}
            placeholder="YYYY-MM"
            style={{ width: 130 }}
          />
          <Button type="primary" loading={loading} disabled={!entityId} onClick={runTest}>
            一键模拟运行与对比
          </Button>
          <Tag color="blue">准则：小企业会计准则</Tag>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          {data.lemon.status !== "ok" && (
            <Alert
              type="warning"
              showIcon
              message="柠檬云实时对照数据暂未获取（不伪造对照值）"
              description={data.lemon.message || "当前环境未登录柠檬云只读连接，仅展示 WORK-OS 自动核算结果。部署到正式站后可自动拉取柠檬云对照。"}
            />
          )}

          <Row gutter={12}>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="开票草稿校验发票数" value={data.invoice_draft_check.checked_count} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="价税合计计算差异"
                  value={data.invoice_draft_check.mismatch_count}
                  valueStyle={data.invoice_draft_check.mismatch_count > 0 ? { color: "#cf1322" } : { color: "#389e0d" }}
                />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="正式数电开票" value="暂不执行" valueStyle={{ fontSize: 16 }} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="柠檬云对照状态"
                  value={data.lemon.status === "ok" ? "已拉取" : "待云端对照"}
                  valueStyle={{ fontSize: 16 }}
                />
              </Card>
            </Col>
          </Row>

          <Card size="small" title={`WORK-OS 自动核算 vs 柠檬云实际结果（${data.period_ym}）`}>
            <Table<ComparisonRow>
              size="small"
              rowKey="key"
              pagination={false}
              dataSource={data.comparisons}
              columns={[
                { title: "对比项目", dataIndex: "item", width: 260 },
                { title: "WORK-OS 自动核算", dataIndex: "workos_value", align: "right", width: 160 },
                {
                  title: "柠檬云实际结果",
                  dataIndex: "lemon_value",
                  align: "right",
                  width: 160,
                  render: (v: string | null) => v ?? "-",
                },
                {
                  title: "差异",
                  dataIndex: "diff",
                  align: "right",
                  width: 120,
                  render: (v: string | null) => v ?? "-",
                },
                {
                  title: "状态",
                  dataIndex: "status",
                  width: 110,
                  render: (v: ComparisonRow["status"]) => (
                    <Tag color={STATUS_META[v].color}>{STATUS_META[v].label}</Tag>
                  ),
                },
                { title: "说明", dataIndex: "note" },
              ]}
            />
          </Card>

          <Alert type="info" showIcon message={data.invoice_draft_check.note} />
        </>
      )}
    </Space>
  );
}
