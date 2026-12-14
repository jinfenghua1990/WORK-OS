import { useEffect, useState } from "react";
import { Alert, Button, Card, DatePicker, Select, Space, Table, Tag } from "antd";
import dayjs from "dayjs";
import { apiFetch } from "../../shared/api/client";
import { l1Api } from "../../shared/api/l1";

type Totals = {
  sales_order_count: number; sales_amount: string; paid_amount: string;
  outbound_sku_count: number; outbound_qty_total: string;
};
type Outbound = { sku_code: string; goods_name: string; total_qty: string; total_amount: string; cost_provisional: boolean };
type Tax = { tax_rate: string; status: string; taxable_sales_excl_tax: string; net_invoiced_excl_tax: string;
  unbilled_adjustment: string; closing_unbilled_pool: string; blue_output_excl_tax: string; red_output_excl_tax: string };
type Pack = { period: string; summary: Totals; warnings: { code: string; message: string }[];
  outbound_skus: Outbound[]; tax_reconciliation: Tax[] };

export function AccountantPackPage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [entities, setEntities] = useState<{ id: number; name: string }[]>([]);
  const [entity, setEntity] = useState<number>();
  const [month, setMonth] = useState(dayjs().subtract(1, "month").startOf("month"));
  const [pack, setPack] = useState<Pack>();
  const [entitiesError, setEntitiesError] = useState("");
  const [entitiesLoading, setEntitiesLoading] = useState(true);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const params = new URLSearchParams({ entity_id: String(entity), year: String(month.year()), month: String(month.month() + 1) }).toString();

  useEffect(() => {
    let active = true;
    setEntitiesLoading(true);
    setEntitiesError("");
    void l1Api.entities().then((rows) => {
      if (!active) return;
      const available = rows.filter(item => item.is_active);
      setEntities(available);
      setEntity(current => available.length === 1 ? available[0].id : available.some(item => item.id === current) ? current : undefined);
      if (!available.length) setEntitiesError("当前数据库尚未配置有效经营主体，无法生成月度财务资料。请在系统主数据中核实或初始化真实公司。");
    }).catch((err: Error) => {
      if (active) { setEntities([]); setEntity(undefined); setEntitiesError(err.message); }
    }).finally(() => { if (active) setEntitiesLoading(false); });
    return () => { active = false; };
  }, [refresh]);

  useEffect(() => {
    if (entity === undefined) { setPack(undefined); setLoading(false); return; }
    let active = true;
    setPack(undefined);
    setError("");
    setLoading(true);
    void apiFetch<Pack>("/api/v1/accountant-pack/overview?" + params)
      .then((data) => { if (active) setPack(data); })
      .catch((err: Error) => { if (active) setError(err.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [entity, params, refresh]);

  const warnings = pack?.warnings ?? [];
  const display = (key: string, value: string | number) => warnings.some((w) => w.code === key) ? "待核对" : value;
  const followUp: Record<string, [string, string]> = {
    BANK_DATA_UNCONFIRMED: ["查看银行流水", "/treasury/bank"],
    SALES_DATA_UNCONFIRMED: ["查看销售出库", "/coffee/sales"],
    OUTBOUND_DATA_UNCONFIRMED: ["查看销售出库", "/coffee/sales"],
    TAX_RECON_UNCONFIRMED: ["查看税务对账", "/treasury/tax-recon"],
  };
  return <Space direction="vertical" size="middle" style={{ width: "100%" }}>
    <h1 className="wos-page-title">本月处理清单</h1>
    <Space wrap>
      {entities.length > 1 && <Select aria-label="经营主体" placeholder="选择主体" style={{ minWidth: 200 }} value={entity}
        options={entities.map((item) => ({ value: item.id, label: item.name }))} onChange={setEntity} />}
      <DatePicker aria-label="报送月份" picker="month" value={month} allowClear={false}
        onChange={(next) => { if (next) setMonth(next.startOf("month")); }} />
      <Button loading={loading || entitiesLoading} onClick={() => setRefresh((v) => v + 1)}>重新读取</Button>
      <Button disabled={!pack || loading} href={pack && !loading ? "/api/v1/accountant-pack/export?" + params : undefined}>下载月度资料</Button>
    </Space>
    {entitiesError && <Alert showIcon type="warning" message="经营主体待核实" description={entitiesError}
      action={<Button size="small" onClick={() => onNavigate("/foundation/master-data")}>查看主数据</Button>} />}
    {error && !entitiesError && <Alert showIcon type="error" message="读取失败" description={error} />}
    {warnings.map((w) => <Alert key={w.code} showIcon type="warning" message={w.message}
      action={followUp[w.code] && <Button size="small" onClick={() => onNavigate(followUp[w.code][1])}>{followUp[w.code][0]}</Button>} />)}
    {pack && <>
      <Card size="small" title={pack.period + " 销售与出库"}>
        <Space size="large" wrap>
          <span>销售订单：{display("SALES_DATA_UNCONFIRMED", pack.summary.sales_order_count)}</span>
          <span>销售总额：{display("SALES_DATA_UNCONFIRMED", pack.summary.sales_amount)}</span>
          <span>实付总额：{display("SALES_DATA_UNCONFIRMED", pack.summary.paid_amount)}</span>
          <span>实际出库：{display("OUTBOUND_DATA_UNCONFIRMED", pack.summary.outbound_qty_total)}</span>
        </Space>
      </Card>
      <Card size="small" title="实际销售出库 · 按 SKU">
        <Table size="small" rowKey="sku_code" dataSource={pack.outbound_skus} locale={{ emptyText: "没有读到实际销售出库" }}
          columns={[
            { title: "SKU", dataIndex: "sku_code" }, { title: "商品", dataIndex: "goods_name" },
            { title: "实际出库数量", dataIndex: "total_qty", align: "right" },
            { title: "出库成本", dataIndex: "total_amount", align: "right", render: (value, row) => <>{value} {row.cost_provisional && <Tag color="orange">含暂估</Tag>}</> },
          ]} />
      </Card>
      <Card size="small" title="报税核算 · 不含税">
        <Table size="small" rowKey="tax_rate" dataSource={pack.tax_reconciliation} pagination={false} scroll={{ x: 880 }}
          locale={{ emptyText: "本月未读到报税核算记录" }} columns={[
            { title: "税率", dataIndex: "tax_rate", render: (value) => (Number(value) * 100).toFixed(2) + "%" },
            { title: "状态", dataIndex: "status", render: (value) => value === "confirmed" ? "已确认" : "待确认" },
            { title: "应税销售", dataIndex: "taxable_sales_excl_tax", align: "right" },
            { title: "蓝票", dataIndex: "blue_output_excl_tax", align: "right" },
            { title: "红票", dataIndex: "red_output_excl_tax", align: "right" },
            { title: "净开票", dataIndex: "net_invoiced_excl_tax", align: "right" },
            { title: "未开票调整", dataIndex: "unbilled_adjustment", align: "right" },
            { title: "期末未开票余额", dataIndex: "closing_unbilled_pool", align: "right" },
          ]} />
      </Card>
    </>}
  </Space>;
}
