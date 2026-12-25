import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Input, Progress, Row, Select, Space, Statistic, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type CheckItem = {
  key: string;
  category: string;
  title: string;
  count: number;
  status: "ok" | "warning" | "error";
  detail: string;
  target_path: string;
};

type ReadinessResult = {
  entity_id: number;
  period_ym: string;
  ready_to_close: boolean;
  score: number;
  summary: {
    total: number;
    ok: number;
    warning: number;
    error: number;
  };
  checks: CheckItem[];
};

function currentYm() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

const STATUS_META = {
  ok: { label: "已通过", color: "success" },
  warning: { label: "待处理", color: "warning" },
  error: { label: "阻断项", color: "error" },
};

export default function CloseReadinessPanel({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState<string>(currentYm());
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const [data, setData] = useState<ReadinessResult>();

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

  const load = useCallback(async () => {
    if (!entityId) return;
    setLoading(true);
    setError(undefined);
    try {
      const qs = new URLSearchParams({
        entity_id: String(entityId),
        period_ym: periodYm.trim(),
      });
      const res = await apiFetch<ReadinessResult>(`/api/v1/ledger/books/close-readiness?${qs.toString()}`);
      setData(res);
    } catch (e) {
      setData(undefined);
      setError(e instanceof Error ? e.message : "加载关账检查失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, periodYm]);

  useEffect(() => {
    if (entityId) load();
  }, [entityId, load]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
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
          <Button type="primary" loading={loading} disabled={!entityId} onClick={load}>
            执行关账检查
          </Button>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          <Row gutter={12}>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="关账准备度"
                  value={data.score}
                  suffix="%"
                  valueStyle={data.ready_to_close ? { color: "#389e0d" } : { color: "#d46b08" }}
                />
                <Progress percent={data.score} showInfo={false} size="small" status={data.ready_to_close ? "success" : "active"} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="已通过项" value={data.summary.ok} valueStyle={{ color: "#389e0d" }} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="待处理提醒"
                  value={data.summary.warning}
                  valueStyle={data.summary.warning > 0 ? { color: "#d46b08" } : undefined}
                />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="阻断错误"
                  value={data.summary.error}
                  valueStyle={data.summary.error > 0 ? { color: "#cf1322" } : undefined}
                />
              </Card>
            </Col>
          </Row>

          <Table<CheckItem>
            size="small"
            rowKey="key"
            pagination={false}
            dataSource={data.checks}
            columns={[
              { title: "模块", dataIndex: "category", width: 100 },
              { title: "检查项", dataIndex: "title", width: 200 },
              {
                title: "状态",
                dataIndex: "status",
                width: 96,
                render: (v: CheckItem["status"]) => (
                  <Tag color={STATUS_META[v].color}>{STATUS_META[v].label}</Tag>
                ),
              },
              { title: "数量", dataIndex: "count", width: 72, align: "right" },
              { title: "检查说明", dataIndex: "detail" },
              {
                title: "处理",
                width: 100,
                render: (_, r) => (
                  <Button size="small" type="link" onClick={() => onNavigate(r.target_path)}>
                    前往处理
                  </Button>
                ),
              },
            ]}
          />
        </>
      )}
    </Space>
  );
}
