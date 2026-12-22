import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Row, Select, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type PayrollMonthlyRow = {
  period_ym: string;
  salary_accrued: string;
  salary_paid: string;
  social_unit_accrued: string;
  social_personal_deducted: string;
  social_paid_total: string;
  union_fee_accrued: string;
  net_salary_est: string;
  total_company_cost: string;
  voucher_count: number;
};

type PayrollVoucherLine = {
  code: string;
  account_name: string;
  debit: string;
  credit: string;
  memo: string;
};

type PayrollVoucher = {
  entry_id: number;
  period_ym: string;
  entry_date: string;
  entry_no: string;
  status: string;
  description: string;
  lines: PayrollVoucherLine[];
};

type PayrollOverviewPayload = {
  entity_id: number;
  summary: {
    latest_period: string | null;
    latest_salary_accrued: string;
    latest_social_unit: string;
    latest_social_personal: string;
    latest_net_salary: string;
    balance_2211001: string;
    balance_2211002: string;
    balance_1221005: string;
    missing_open_periods: string[];
    total_months: number;
  };
  monthly: PayrollMonthlyRow[];
  vouchers: PayrollVoucher[];
};

type AssetAcquisitionRow = {
  entry_id: number;
  period_ym: string;
  entry_date: string;
  entry_no: string;
  status: string;
  account_code: string;
  account_name: string;
  amount: string;
  description: string;
};

type AssetMonthlyRow = {
  period_ym: string;
  asset_addition: string;
  depr_charge: string;
};

type FixedAssetsOverviewPayload = {
  entity_id: number;
  summary: {
    original_cost_1601: string;
    accum_depreciation_1602: string;
    net_book_value: string;
    latest_depr_period: string | null;
    latest_monthly_depr: string;
    acquisition_count: number;
    missing_open_periods: string[];
  };
  acquisitions: AssetAcquisitionRow[];
  monthly: AssetMonthlyRow[];
};

function useActiveEntities() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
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
  return { entities, entityId, setEntityId };
}

export function PayrollOverviewPage({ onNavigate }: { onNavigate?: (path: string) => void }) {
  const { entities, entityId, setEntityId } = useActiveEntities();
  const [data, setData] = useState<PayrollOverviewPayload>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();

  const load = useCallback(async (eid?: number) => {
    const target = eid ?? entityId;
    if (!target) return;
    setLoading(true);
    setError(undefined);
    try {
      const res = await apiFetch<PayrollOverviewPayload>(`/api/v1/ledger/payroll-overview?entity_id=${target}`);
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载薪酬与社保总账数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId]);

  useEffect(() => {
    if (entityId) void load(entityId);
  }, [entityId, load]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small">
        <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
          <Space wrap>
            <Typography.Title level={4} style={{ margin: 0 }}>薪酬与五险一金</Typography.Title>
            <Tag color="success">已接通正式总账</Tag>
            <Select
              value={entityId}
              placeholder="选择经营主体"
              style={{ minWidth: 220 }}
              options={entities.map((e) => ({ value: e.id, label: e.name }))}
              onChange={setEntityId}
            />
            <Button loading={loading} onClick={() => load()}>刷新</Button>
          </Space>
          <Space wrap>
            <Button type="primary" onClick={() => onNavigate?.("/yct/accounting?tab=monthly-bookkeep")}>
              去智能做账核对计提
            </Button>
            <Button onClick={() => onNavigate?.("/yct/accounting?tab=journals&entry=create")}>
              手工新增工资/社保凭证
            </Button>
            <Button onClick={() => onNavigate?.("/yct/finance?tab=bank")}>
              核对银行社保扣款
            </Button>
          </Space>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          {data.summary.missing_open_periods.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`以下未结期间尚未计提工资：${data.summary.missing_open_periods.join("、")}`}
              description="每月可根据上期正式总账模板核对当月工资表和社保基数变化后，在“待处理与智能做账”或“新增凭证”中补录。"
            />
          )}

          <Row gutter={[12, 12]}>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title={`最近计提工资（${data.summary.latest_period ?? "—"}）`} value={data.summary.latest_salary_accrued} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>估算实发 ¥{data.summary.latest_net_salary}</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="最近社保（单位承担）" value={data.summary.latest_social_unit} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>个人代扣 ¥{data.summary.latest_social_personal}</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="应付职工薪酬余额 (2211001)" value={data.summary.balance_2211001} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>应付社保 (2211002)：¥{data.summary.balance_2211002}</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="代扣个人社保往来 (1221005)" value={data.summary.balance_1221005} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>已归档 {data.summary.total_months} 个期间</Typography.Text>
              </Card>
            </Col>
          </Row>

          <Tabs
            items={[
              {
                key: "monthly",
                label: `月度薪酬社保台账 (${data.monthly.length})`,
                children: (
                  <Table<PayrollMonthlyRow>
                    size="small"
                    rowKey="period_ym"
                    loading={loading}
                    pagination={{ pageSize: 12 }}
                    dataSource={data.monthly}
                    columns={[
                      { title: "期间", dataIndex: "period_ym", width: 96 },
                      { title: "计提工资 (5602001)", dataIndex: "salary_accrued", align: "right", render: (v: string) => `¥${v}` },
                      { title: "发放工资 (2211001借)", dataIndex: "salary_paid", align: "right", render: (v: string) => `¥${v}` },
                      { title: "社保-单位 (5602020)", dataIndex: "social_unit_accrued", align: "right", render: (v: string) => `¥${v}` },
                      { title: "社保-个人代扣 (1221005)", dataIndex: "social_personal_deducted", align: "right", render: (v: string) => `¥${v}` },
                      { title: "社保缴纳合计", dataIndex: "social_paid_total", align: "right", render: (v: string) => `¥${v}` },
                      { title: "企业用工成本", dataIndex: "total_company_cost", align: "right", render: (v: string) => <strong>¥{v}</strong> },
                      { title: "凭证数", dataIndex: "voucher_count", width: 76, align: "center" },
                    ]}
                  />
                ),
              },
              {
                key: "vouchers",
                label: `相关凭证与分录明细 (${data.vouchers.length})`,
                children: (
                  <Table<PayrollVoucher>
                    size="small"
                    rowKey="entry_id"
                    loading={loading}
                    pagination={{ pageSize: 10 }}
                    dataSource={data.vouchers}
                    columns={[
                      { title: "期间", dataIndex: "period_ym", width: 88 },
                      { title: "凭证号", dataIndex: "entry_no", width: 136 },
                      {
                        title: "状态",
                        dataIndex: "status",
                        width: 78,
                        render: (s: string) => <Tag color={s === "posted" ? "success" : "warning"}>{s === "posted" ? "已过账" : "草稿"}</Tag>,
                      },
                      { title: "摘要", dataIndex: "description", width: 250 },
                      {
                        title: "分录明细",
                        render: (_: unknown, r: PayrollVoucher) => (
                          <Space size={[4, 4]} wrap>
                            {r.lines.map((ln, idx) => (
                              <Tag key={idx}>
                                {ln.code} {ln.account_name} {Number(ln.debit) > 0 ? `借${ln.debit}` : `贷${ln.credit}`}
                              </Tag>
                            ))}
                          </Space>
                        ),
                      },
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

export function FixedAssetsOverviewPage({ onNavigate }: { onNavigate?: (path: string) => void }) {
  const { entities, entityId, setEntityId } = useActiveEntities();
  const [data, setData] = useState<FixedAssetsOverviewPayload>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();

  const load = useCallback(async (eid?: number) => {
    const target = eid ?? entityId;
    if (!target) return;
    setLoading(true);
    setError(undefined);
    try {
      const res = await apiFetch<FixedAssetsOverviewPayload>(`/api/v1/ledger/fixed-assets-overview?entity_id=${target}`);
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载固定资产与折旧总账数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId]);

  useEffect(() => {
    if (entityId) void load(entityId);
  }, [entityId, load]);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small">
        <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
          <Space wrap>
            <Typography.Title level={4} style={{ margin: 0 }}>固定资产与折旧</Typography.Title>
            <Tag color="success">已接通正式总账</Tag>
            <Select
              value={entityId}
              placeholder="选择经营主体"
              style={{ minWidth: 220 }}
              options={entities.map((e) => ({ value: e.id, label: e.name }))}
              onChange={setEntityId}
            />
            <Button loading={loading} onClick={() => load()}>刷新</Button>
          </Space>
          <Space wrap>
            <Button type="primary" onClick={() => onNavigate?.("/yct/accounting?tab=monthly-bookkeep")}>
              去智能做账核对折旧
            </Button>
            <Button onClick={() => onNavigate?.("/yct/invoices?tab=input")}>
              复核大额设备进项发票
            </Button>
            <Button onClick={() => onNavigate?.("/yct/accounting?tab=journals&entry=create")}>
              手工新增资产/折旧凭证
            </Button>
          </Space>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          {data.summary.missing_open_periods.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`以下未结期间尚未计提折旧：${data.summary.missing_open_periods.join("、")}`}
              description={`上期月度折旧参考额为 ¥${data.summary.latest_monthly_depr}（${data.summary.latest_depr_period ?? "—"}），如当月有新增固定资产（单张 ≥ ¥2,000 设备）请同步调整折旧额。`}
            />
          )}

          <Row gutter={[12, 12]}>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="固定资产原值 (1601)" value={data.summary.original_cost_1601} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>购置记录 {data.summary.acquisition_count} 笔</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="累计折旧 (1602)" value={data.summary.accum_depreciation_1602} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>已过账累计计提</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title="固定资产账面净值" value={data.summary.net_book_value} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>1601 原值 - 1602 累计折旧</Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6}>
              <Card size="small">
                <Statistic title={`最近月度折旧（${data.summary.latest_depr_period ?? "—"}）`} value={data.summary.latest_monthly_depr} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>借 5602007 / 贷 1602</Typography.Text>
              </Card>
            </Col>
          </Row>

          <Tabs
            items={[
              {
                key: "acquisitions",
                label: `固定资产购置台账 (1601) (${data.acquisitions.length})`,
                children: (
                  <Table<AssetAcquisitionRow>
                    size="small"
                    rowKey={(r) => `${r.entry_id}-${r.account_code}-${r.amount}`}
                    loading={loading}
                    pagination={{ pageSize: 12 }}
                    dataSource={data.acquisitions}
                    columns={[
                      { title: "期间", dataIndex: "period_ym", width: 88 },
                      { title: "日期", dataIndex: "entry_date", width: 100 },
                      { title: "凭证号", dataIndex: "entry_no", width: 140 },
                      {
                        title: "状态",
                        dataIndex: "status",
                        width: 78,
                        render: (s: string) => <Tag color={s === "posted" ? "success" : "warning"}>{s === "posted" ? "已过账" : "草稿"}</Tag>,
                      },
                      { title: "科目", width: 140, render: (_: unknown, r: AssetAcquisitionRow) => `${r.account_code} ${r.account_name}` },
                      { title: "原值金额", dataIndex: "amount", align: "right", width: 110, render: (v: string) => `¥${v}` },
                      { title: "摘要/说明", dataIndex: "description" },
                    ]}
                  />
                ),
              },
              {
                key: "monthly",
                label: `月度增加与折旧汇总 (${data.monthly.length})`,
                children: (
                  <Table<AssetMonthlyRow>
                    size="small"
                    rowKey="period_ym"
                    loading={loading}
                    pagination={{ pageSize: 12 }}
                    dataSource={data.monthly}
                    columns={[
                      { title: "期间", dataIndex: "period_ym", width: 110 },
                      { title: "本期新增固定资产 (1601借)", dataIndex: "asset_addition", align: "right", render: (v: string) => `¥${v}` },
                      { title: "本期计提折旧 (1602贷)", dataIndex: "depr_charge", align: "right", render: (v: string) => `¥${v}` },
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
