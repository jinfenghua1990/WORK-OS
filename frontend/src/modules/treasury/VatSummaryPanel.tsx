import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Checkbox, Col, Descriptions, Input, InputNumber, Row, Select, Space, Statistic, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type RateBucket = {
  rate: string;
  count: number;
  excl_tax: string;
  tax: string;
  total: string;
};

type VatSummaryResult = {
  entity_id: number;
  period_ym: string;
  output: {
    count: number;
    red_count: number;
    blue_excl_tax: string;
    blue_tax: string;
    blue_total: string;
    red_excl_tax: string;
    red_tax: string;
    red_total: string;
    net_excl_tax: string;
    net_tax: string;
    net_total: string;
    by_rate: RateBucket[];
  };
  input: {
    deductible_count: number;
    deductible_excl_tax: string;
    deductible_tax: string;
    deductible_total: string;
    cross_period_deductible_count: number;
    pending_count: number;
    pending_tax: string;
    pending_total: string;
    non_deductible_count: number;
    non_deductible_tax: string;
    non_deductible_total: string;
  };
  vat: {
    payable_vat: string;
    credit_carryforward: string;
    total_tax_and_surcharges: string;
  };
  surcharges: {
    urban_tax_rate: string;
    edu_rate: string;
    local_edu_rate: string;
    half_relief: boolean;
    urban_tax: string;
    edu_surcharge: string;
    local_edu_surcharge: string;
    total_surcharges: string;
  };
  sales_reference: {
    coffee_order_count: number;
    coffee_sales_total: string;
    unbilled_reference: string;
  };
  note: string;
};

function currentYm() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export default function VatSummaryPanel() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState<string>(currentYm());
  const [urbanRate, setUrbanRate] = useState<number>(7);
  const [eduRate, setEduRate] = useState<number>(3);
  const [localEduRate, setLocalEduRate] = useState<number>(2);
  const [halfRelief, setHalfRelief] = useState<boolean>(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const [data, setData] = useState<VatSummaryResult>();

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
        urban_tax_rate: String((urbanRate || 0) / 100),
        edu_rate: String((eduRate || 0) / 100),
        local_edu_rate: String((localEduRate || 0) / 100),
        surcharge_half_relief: String(halfRelief),
      });
      const res = await apiFetch<VatSummaryResult>(`/api/v1/treasury/vat-summary?${qs.toString()}`);
      setData(res);
    } catch (e) {
      setData(undefined);
      setError(e instanceof Error ? e.message : "加载增值税底稿失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, periodYm, urbanRate, eduRate, localEduRate, halfRelief]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Alert
        type="info"
        showIcon
        message="增值税与附加税底稿测算（只读参考）"
        description="按销项发票（含红冲净额）与当期已认证可抵扣进项自动汇总；城建税及教育费附加税率可按主体实际适用情况调整，正式申报以电子税务局为准。"
      />

      <Card size="small">
        <Space wrap align="center">
          <Select
            value={entityId}
            placeholder="选择经营主体"
            style={{ minWidth: 220 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={setEntityId}
          />
          <Input
            value={periodYm}
            onChange={(e) => setPeriodYm(e.target.value)}
            placeholder="YYYY-MM"
            style={{ width: 120 }}
          />
          <span>城建税%</span>
          <InputNumber min={0} max={20} step={1} value={urbanRate} onChange={(v) => setUrbanRate(v ?? 0)} style={{ width: 70 }} />
          <span>教育附加%</span>
          <InputNumber min={0} max={20} step={0.5} value={eduRate} onChange={(v) => setEduRate(v ?? 0)} style={{ width: 70 }} />
          <span>地方教育%</span>
          <InputNumber min={0} max={20} step={0.5} value={localEduRate} onChange={(v) => setLocalEduRate(v ?? 0)} style={{ width: 70 }} />
          <Checkbox checked={halfRelief} onChange={(e) => setHalfRelief(e.target.checked)}>
            六税两费减半
          </Checkbox>
          <Button type="primary" loading={loading} disabled={!entityId} onClick={load}>
            生成测算底稿
          </Button>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          <Row gutter={12}>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="销项税额净额（元）" value={data.output.net_tax} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="可抵扣进项税额（元）" value={data.input.deductible_tax} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="预计应纳增值税（元）"
                  value={data.vat.payable_vat}
                  valueStyle={Number(data.vat.payable_vat) > 0 ? { color: "#cf1322" } : { color: "#389e0d" }}
                />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="预计留抵税额（元）" value={data.vat.credit_carryforward} />
              </Card>
            </Col>
          </Row>

          <Row gutter={12}>
            <Col xs={24} lg={12}>
              <Card size="small" title="销项发票汇总（含红字冲销）">
                <Descriptions size="small" bordered column={1}>
                  <Descriptions.Item label="蓝字销项（不含税 / 税额 / 价税合计）">
                    {data.output.blue_excl_tax} / {data.output.blue_tax} / {data.output.blue_total}
                  </Descriptions.Item>
                  <Descriptions.Item label={`红字销项（${data.output.red_count} 张）`}>
                    {data.output.red_excl_tax} / {data.output.red_tax} / {data.output.red_total}
                  </Descriptions.Item>
                  <Descriptions.Item label={`销项净额（共 ${data.output.count} 张）`}>
                    <strong>
                      {data.output.net_excl_tax} / {data.output.net_tax} / {data.output.net_total}
                    </strong>
                  </Descriptions.Item>
                  <Descriptions.Item label="咖啡销售单参考（未取消）">
                    {data.sales_reference.coffee_order_count} 单，合计 {data.sales_reference.coffee_sales_total} 元
                    （差额参考：{data.sales_reference.unbilled_reference} 元）
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            </Col>

            <Col xs={24} lg={12}>
              <Card size="small" title="进项抵扣与附加税测算">
                <Descriptions size="small" bordered column={1}>
                  <Descriptions.Item label={`当期可抵扣进项（${data.input.deductible_count} 张）`}>
                    不含税 {data.input.deductible_excl_tax} / 税额 {data.input.deductible_tax}
                    {data.input.cross_period_deductible_count > 0 && (
                      <Tag color="orange" style={{ marginLeft: 8 }}>
                        含跨期 {data.input.cross_period_deductible_count} 张
                      </Tag>
                    )}
                  </Descriptions.Item>
                  <Descriptions.Item label={`待认证进项（${data.input.pending_count} 张）`}>
                    税额 {data.input.pending_tax} / 价税合计 {data.input.pending_total}
                  </Descriptions.Item>
                  <Descriptions.Item label="城建税 / 教育附加 / 地方教育">
                    {data.surcharges.urban_tax} / {data.surcharges.edu_surcharge} / {data.surcharges.local_edu_surcharge}
                    {data.surcharges.half_relief && <Tag color="green" style={{ marginLeft: 8 }}>已减半</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="增值税 + 附加税合计">
                    <strong>{data.vat.total_tax_and_surcharges} 元</strong>
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            </Col>
          </Row>

          <Card size="small" title="销项按税率分布明细">
            <Table<RateBucket>
              size="small"
              rowKey="rate"
              pagination={false}
              dataSource={data.output.by_rate}
              columns={[
                { title: "适用税率（测算）", dataIndex: "rate" },
                { title: "张数", dataIndex: "count", align: "right" },
                { title: "不含税销售额", dataIndex: "excl_tax", align: "right" },
                { title: "销项税额", dataIndex: "tax", align: "right" },
                { title: "价税合计", dataIndex: "total", align: "right" },
              ]}
            />
          </Card>

          <Alert type="warning" showIcon message={data.note} />
        </>
      )}
    </Space>
  );
}
