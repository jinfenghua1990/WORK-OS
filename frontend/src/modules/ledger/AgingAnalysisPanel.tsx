import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Row, Select, Space, Statistic, Table, Tabs, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type PartyAgingRow = {
  party_id: number;
  party_name: string;
  item_count: number;
  total_open: string;
  overdue_total: string;
  "0_30": string;
  "31_60": string;
  "61_90": string;
  "90_plus": string;
};

type ItemAgingRow = {
  id: number;
  item_no: string;
  item_type: string;
  party_name: string;
  doc_date: string;
  due_date: string | null;
  status: string;
  base_amount: string;
  settled_base_amount: string;
  open_base_amount: string;
  age_days: number;
  bucket_label: string;
  is_overdue: boolean;
  overdue_days: number;
  memo: string;
};

type AgingResult = {
  entity_id: number | null;
  item_type: string;
  as_of: string;
  summary: {
    item_count: number;
    party_count: number;
    total_open: string;
    overdue_total: string;
    "0_30": string;
    "31_60": string;
    "61_90": string;
    "90_plus": string;
  };
  by_party: PartyAgingRow[];
  items: ItemAgingRow[];
};

const TYPE_OPTIONS = [
  { value: "ar", label: "应收账款 (AR)" },
  { value: "ap", label: "应付账款 (AP)" },
  { value: "employee_ap", label: "员工往来/报销应付" },
  { value: "advance_in", label: "预收款" },
  { value: "advance_out", label: "预付款" },
  { value: "all", label: "全部未结往来" },
];

const TYPE_LABEL: Record<string, string> = {
  ar: "应收",
  ap: "应付",
  employee_ap: "员工应付",
  advance_in: "预收",
  advance_out: "预付",
};

export default function AgingAnalysisPanel() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [itemType, setItemType] = useState<string>("ar");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const [data, setData] = useState<AgingResult>();

  useEffect(() => {
    let active = true;
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        setEntities(rows.filter((e) => e.is_active));
      })
      .catch(() => {
        if (active) setEntities([]);
      });
    return () => {
      active = false;
    };
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      const qs = new URLSearchParams({ item_type: itemType });
      if (entityId) qs.set("entity_id", String(entityId));
      const res = await apiFetch<AgingResult>(`/api/v1/ledger/books/aging?${qs.toString()}`);
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载账龄分析失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, itemType]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small">
        <Space wrap>
          <Select
            allowClear
            value={entityId}
            placeholder="全部经营主体"
            style={{ minWidth: 220 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={setEntityId}
          />
          <Select
            value={itemType}
            style={{ minWidth: 180 }}
            options={TYPE_OPTIONS}
            onChange={setItemType}
          />
          <Button type="primary" loading={loading} onClick={load}>
            刷新账龄
          </Button>
          {data && <Tag>截止日期：{data.as_of}</Tag>}
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          <Row gutter={12}>
            <Col xs={12} sm={4}>
              <Card size="small">
                <Statistic title="未结总额（元）" value={data.summary.total_open} />
              </Card>
            </Col>
            <Col xs={12} sm={4}>
              <Card size="small">
                <Statistic
                  title="已逾期（元）"
                  value={data.summary.overdue_total}
                  valueStyle={Number(data.summary.overdue_total) > 0 ? { color: "#cf1322" } : undefined}
                />
              </Card>
            </Col>
            <Col xs={12} sm={4}>
              <Card size="small">
                <Statistic title="0-30天" value={data.summary["0_30"]} />
              </Card>
            </Col>
            <Col xs={12} sm={4}>
              <Card size="small">
                <Statistic title="31-60天" value={data.summary["31_60"]} />
              </Card>
            </Col>
            <Col xs={12} sm={4}>
              <Card size="small">
                <Statistic title="61-90天" value={data.summary["61_90"]} />
              </Card>
            </Col>
            <Col xs={12} sm={4}>
              <Card size="small">
                <Statistic
                  title="90天以上"
                  value={data.summary["90_plus"]}
                  valueStyle={Number(data.summary["90_plus"]) > 0 ? { color: "#d46b08" } : undefined}
                />
              </Card>
            </Col>
          </Row>

          <Tabs
            defaultActiveKey="party"
            items={[
              {
                key: "party",
                label: `按往来单位汇总（${data.by_party.length}）`,
                children: (
                  <Table<PartyAgingRow>
                    size="small"
                    rowKey="party_id"
                    dataSource={data.by_party}
                    pagination={{ pageSize: 20 }}
                    columns={[
                      { title: "往来单位", dataIndex: "party_name" },
                      { title: "笔数", dataIndex: "item_count", width: 72, align: "right" },
                      { title: "未结总额", dataIndex: "total_open", width: 120, align: "right" },
                      { title: "已逾期", dataIndex: "overdue_total", width: 110, align: "right" },
                      { title: "0-30天", dataIndex: "0_30", width: 110, align: "right" },
                      { title: "31-60天", dataIndex: "31_60", width: 110, align: "right" },
                      { title: "61-90天", dataIndex: "61_90", width: 110, align: "right" },
                      { title: "90天以上", dataIndex: "90_plus", width: 110, align: "right" },
                    ]}
                  />
                ),
              },
              {
                key: "items",
                label: `未结单据明细（${data.items.length}）`,
                children: (
                  <Table<ItemAgingRow>
                    size="small"
                    rowKey="id"
                    dataSource={data.items}
                    pagination={{ pageSize: 20 }}
                    columns={[
                      { title: "单号", dataIndex: "item_no", width: 150 },
                      {
                        title: "类型",
                        dataIndex: "item_type",
                        width: 84,
                        render: (v: string) => <Tag>{TYPE_LABEL[v] ?? v}</Tag>,
                      },
                      { title: "往来单位", dataIndex: "party_name" },
                      { title: "单据日期", dataIndex: "doc_date", width: 105 },
                      { title: "到期日", dataIndex: "due_date", width: 105, render: (v) => v || "-" },
                      { title: "账龄", dataIndex: "age_days", width: 76, align: "right", render: (v) => `${v}天` },
                      {
                        title: "逾期",
                        width: 90,
                        render: (_, r) =>
                          r.is_overdue ? <Tag color="red">逾期{r.overdue_days}天</Tag> : <Tag color="green">正常</Tag>,
                      },
                      { title: "未结金额", dataIndex: "open_base_amount", width: 110, align: "right" },
                      { title: "备注", dataIndex: "memo" },
                    ]}
                  />
                ),
              },
            ]}
          />
        </>
      )}
    </Space>
  );
}
