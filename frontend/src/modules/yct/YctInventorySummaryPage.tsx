import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Card, Col, Input, Row, Select, Space, Statistic, Table } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type SummaryRow = {
  key: string;
  category: string;
  open_qty: string;
  open_amt: string;
  in_qty: string;
  in_amt: string;
  out_qty: string;
  out_amt: string;
  end_qty: string;
  end_amt: string;
  is_total?: boolean;
};

type SummaryResponse = {
  entity_id: number | null;
  period_ym: string | null;
  kpi: {
    purchase_in_amt: string;
    sales_order_count: number;
    sales_order_amt: string;
    outbound_cost_amt: string;
    ending_inventory_qty: string;
    ending_inventory_amt: string;
  };
  rows: SummaryRow[];
};

export default function YctInventorySummaryPage() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const [data, setData] = useState<SummaryResponse>();
  const reqSeq = useRef(0);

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
    const seq = ++reqSeq.current;
    setLoading(true);
    setError(undefined);
    setData(undefined);
    try {
      const qs = new URLSearchParams();
      if (entityId) qs.set("entity_id", String(entityId));
      if (periodYm.trim()) qs.set("period_ym", periodYm.trim());
      const res = await apiFetch<SummaryResponse>(
        `/api/v1/coffee/inventory-summary${qs.toString() ? `?${qs.toString()}` : ""}`
      );
      if (reqSeq.current === seq) {
        setData(res);
      }
    } catch (e) {
      if (reqSeq.current === seq) {
        setData(undefined);
        setError(e instanceof Error ? e.message : "加载进销存汇总失败");
      }
    } finally {
      if (reqSeq.current === seq) {
        setLoading(false);
      }
    }
  }, [entityId, periodYm]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small" title="进销存汇总表（自动取数，仅展示财务汇总）">
        <Space wrap>
          <Select
            allowClear
            value={entityId}
            placeholder="全部经营主体"
            style={{ minWidth: 220 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={setEntityId}
          />
          <Input
            allowClear
            value={periodYm}
            onChange={(e) => setPeriodYm(e.target.value)}
            placeholder="期间 YYYY-MM（留空查累计）"
            style={{ width: 210 }}
          />
          <Button type="primary" loading={loading} onClick={load}>
            刷新汇总
          </Button>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          <Row gutter={12}>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="本期入库金额（元）" value={data.kpi.purchase_in_amt} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title={`本期销售总额（${data.kpi.sales_order_count} 单）`} value={data.kpi.sales_order_amt} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="本期出库成本（5401 · 元）" value={data.kpi.outbound_cost_amt} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title={`期末库存金额（${data.kpi.ending_inventory_qty} 件）`}
                  value={data.kpi.ending_inventory_amt}
                />
              </Card>
            </Col>
          </Row>

          <Card size="small">
            <Table<SummaryRow>
              size="small"
              rowKey="key"
              pagination={false}
              dataSource={data.rows}
              columns={[
                {
                  title: "存货分类",
                  dataIndex: "category",
                  render: (v: string, r) => (r.is_total ? <strong>{v}</strong> : v),
                },
                {
                  title: "期初结存",
                  children: [
                    { title: "数量", dataIndex: "open_qty", align: "right", width: 100 },
                    { title: "金额（元）", dataIndex: "open_amt", align: "right", width: 130 },
                  ],
                },
                {
                  title: "本期入库",
                  children: [
                    { title: "数量", dataIndex: "in_qty", align: "right", width: 100 },
                    { title: "金额（元）", dataIndex: "in_amt", align: "right", width: 130 },
                  ],
                },
                {
                  title: "本期出库",
                  children: [
                    { title: "数量", dataIndex: "out_qty", align: "right", width: 100 },
                    { title: "成本（元）", dataIndex: "out_amt", align: "right", width: 130 },
                  ],
                },
                {
                  title: "期末结存",
                  children: [
                    {
                      title: "数量",
                      dataIndex: "end_qty",
                      align: "right",
                      width: 100,
                      render: (v: string, r) => (r.is_total ? <strong>{v}</strong> : v),
                    },
                    {
                      title: "金额（元）",
                      dataIndex: "end_amt",
                      align: "right",
                      width: 130,
                      render: (v: string, r) => (r.is_total ? <strong>{v}</strong> : v),
                    },
                  ],
                },
              ]}
            />
          </Card>
        </>
      )}
    </Space>
  );
}
