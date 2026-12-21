import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Input, Popconfirm, Row, Select, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type VoucherLine = {
  code: string;
  debit: string;
  credit: string;
  memo: string;
  business_line_id: number | null;
  business_line_name: string;
  project_id: number | null;
};

type VoucherItem = {
  voucher_key: string;
  rule_key: string;
  entry_date: string;
  description: string;
  total_debit: string;
  total_credit: string;
  source_invoice_ids: number[];
  source_bank_ids: number[];
  lines: VoucherLine[];
};

type ProjectSummaryRow = {
  business_line_id: number | null;
  business_line_name: string;
  revenue: string;
  cost: string;
  expense: string;
  inventory: string;
  turnover_material: string;
  input_vat: string;
  net_profit_impact: string;
};

type ComparisonRow = {
  code: string;
  name: string;
  workos_debit: string;
  workos_credit: string;
  lemon_debit: string;
  lemon_credit: string;
  diff_debit: string;
  diff_credit: string;
  net_diff: string;
  status: "match" | "diff";
};

type PreviewPayload = {
  preview: {
    entity_id: number;
    period_ym: string;
    prior_template_period: string | null;
    voucher_count: number;
    total_debit: string;
    total_credit: string;
    skipped_invoices: { reason: string; invoice_ids: number[]; counterparty: string; amount: string; note: string }[];
    warnings: string[];
    project_summary: ProjectSummaryRow[];
    vouchers: VoucherItem[];
  };
  comparison: {
    has_lemon_mirror: boolean;
    workos_voucher_count: number;
    lemon_voucher_count: number;
    total_accounts: number;
    exact_match_accounts: number;
    match_rate_pct: number;
    rows: ComparisonRow[];
  };
};

type ApplyResult = {
  entity_id: number;
  period_ym: string;
  total_vouchers: number;
  created_journals: number;
  skipped_journals: number;
  updated_draft_dimensions: number;
  created_lines: number;
  linked_invoices: number;
  linked_bank_txns: number;
  total_debit: string;
  total_credit: string;
};

export default function MonthlyBookkeepPanel({ onNavigate }: { onNavigate?: (target: string) => void }) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState("2026-07");
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string>();
  const [applyResult, setApplyResult] = useState<ApplyResult>();
  const [data, setData] = useState<PreviewPayload>();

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

  const loadPreview = useCallback(
    async (eid?: number, py?: string) => {
      const targetEntity = eid ?? entityId;
      const targetPeriod = (py ?? periodYm).trim() || "2026-07";
      if (!targetEntity) return;
      setLoading(true);
      setError(undefined);
      try {
        const qs = new URLSearchParams({
          entity_id: String(targetEntity),
          period_ym: targetPeriod,
        });
        const res = await apiFetch<PreviewPayload>(`/api/v1/ledger/monthly-bookkeep/preview?${qs.toString()}`);
        setData(res);
      } catch (e) {
        setData(undefined);
        setError(e instanceof Error ? e.message : "加载月度规则做账预览失败");
      } finally {
        setLoading(false);
      }
    },
    [entityId, periodYm]
  );

  useEffect(() => {
    if (entityId) {
      void loadPreview(entityId, periodYm);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entityId]);

  const handleApply = useCallback(async (rebuild = false) => {
    if (!entityId) return;
    const targetPeriod = periodYm.trim() || "2026-07";
    setApplying(true);
    setError(undefined);
    setApplyResult(undefined);
    try {
      const res = await apiFetch<ApplyResult>("/api/v1/ledger/monthly-bookkeep/apply", {
        method: "POST",
        body: JSON.stringify({ entity_id: entityId, period_ym: targetPeriod, rebuild_drafts: rebuild }),
      });
      setApplyResult(res);
      await loadPreview(entityId, targetPeriod);
    } catch (e) {
      setError(e instanceof Error ? e.message : "写入草稿凭证失败");
    } finally {
      setApplying(false);
    }
  }, [entityId, periodYm, loadPreview]);

  const totalInvRefs = data
    ? data.preview.vouchers.reduce((sum, v) => sum + v.source_invoice_ids.length, 0)
    : 0;
  const totalBankRefs = data
    ? data.preview.vouchers.reduce((sum, v) => sum + v.source_bank_ids.length, 0)
    : 0;

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Alert
        type="info"
        showIcon
        message="月度规则做账（科目 + 项目双维度联动）"
        description="按《小企业会计准则》将已分配业务线/项目的发票（票根）与银行流水自动汇总生成草稿凭证，并将 business_line_id / project_id 写入 journal_lines，同时回填发票与流水的 journal_entry_id 防止重复制证。"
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
          <Space size={4}>
            <Typography.Text type="secondary">会计期间：</Typography.Text>
            <Input
              value={periodYm}
              onChange={(e) => setPeriodYm(e.target.value)}
              placeholder="YYYY-MM"
              style={{ width: 120 }}
            />
          </Space>
          <Button type="primary" loading={loading} disabled={!entityId} onClick={() => loadPreview()}>
            预览规则做账
          </Button>
          <Popconfirm
            title="确认生成草稿并关联票据流水？"
            description={`将 ${periodYm.trim() || "2026-07"} 规则凭证写入草稿（含项目/业务线辅助维度），并回填未关联发票与流水的 journal_entry_id。`}
            okText="确认写入"
            cancelText="取消"
            onConfirm={()=>handleApply(false)}
          >
            <Button danger loading={applying} disabled={!entityId || loading || data?.preview.entity_id!==entityId || data.preview.period_ym!==periodYm.trim()}>
              一键写入草稿并关联票据流水（幂等）
            </Button>
          </Popconfirm>
          <Popconfirm title="重建本月全部规则草稿？"
            description={`将删除并重新生成所选主体 ${periodYm.trim()} 的规则草稿，原草稿的人工修改将丢失。已过账期间或含已过账规则凭证时禁止重建。`}
            okText="确认重建" cancelText="取消" onConfirm={()=>handleApply(true)}>
            <Button danger loading={applying} disabled={!entityId || loading || data?.preview.entity_id!==entityId ||
              data.preview.period_ym!==periodYm.trim() || !data.preview.voucher_count}>重建规则草稿</Button>
          </Popconfirm>
          <Tag color="blue">准则：小企业会计准则</Tag>
        </Space>
        <Space wrap style={{ marginTop: 10 }}>
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>快速入口：</Typography.Text>
          <Button size="small" onClick={() => onNavigate?.("/yct/invoices?tab=input")}>
            去分配进项发票（票根）
          </Button>
          <Button size="small" onClick={() => onNavigate?.("/yct/invoices?tab=assign")}>
            去发票分配与拆分
          </Button>
          <Button size="small" onClick={() => onNavigate?.("/yct/finance?tab=bank")}>
            去认领银行流水
          </Button>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {applyResult && (
        <Alert
          type="success"
          showIcon
          closable
          onClose={() => setApplyResult(undefined)}
          message={`规则做账写入完成（${applyResult.period_ym}）`}
          description={`扫描凭证 ${applyResult.total_vouchers} 张：新增草稿 ${applyResult.created_journals} 张、跳过已存在 ${applyResult.skipped_journals} 张、升级项目维度草稿 ${applyResult.updated_draft_dimensions} 张、回填关联发票 ${applyResult.linked_invoices} 张、回填关联流水 ${applyResult.linked_bank_txns} 笔。`}
        />
      )}

      {data && (
        <>
          <Row gutter={[12, 12]}>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="规则生成凭证" value={data.preview.voucher_count} suffix="张" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  上期模板：{data.preview.prior_template_period || "无"}
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="借贷发生总额" value={data.preview.total_debit} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  贷方 ¥{data.preview.total_credit}
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={4}>
              <Card size="small">
                <Statistic title="关联发票数" value={totalInvRefs} suffix="张" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  跳过红冲/对冲 {data.preview.skipped_invoices.length} 组
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="关联银行流水" value={totalBankRefs} suffix="笔" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  自动回填 journal_entry_id
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic
                  title="柠檬云科目匹配率"
                  value={data.comparison.has_lemon_mirror ? data.comparison.match_rate_pct : "—"}
                  suffix={data.comparison.has_lemon_mirror ? "%" : undefined}
                />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {data.comparison.has_lemon_mirror
                    ? `一致 ${data.comparison.exact_match_accounts} / ${data.comparison.total_accounts} 科目`
                    : "当期暂无柠檬云镜像"}
                </Typography.Text>
              </Card>
            </Col>
          </Row>

          {data.preview.warnings.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`规则预警（${data.preview.warnings.length} 项）`}
              description={
                <ul style={{ margin: 0, paddingLeft: 18 }}>
                  {data.preview.warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              }
            />
          )}

          <Tabs
            items={[
              {
                key: "projects",
                label: `分项目/业务线财务汇总 (${data.preview.project_summary.length})`,
                children: (
                  <Table<ProjectSummaryRow>
                    size="small"
                    rowKey={(r) => String(r.business_line_id ?? "shared")}
                    pagination={false}
                    dataSource={data.preview.project_summary}
                    columns={[
                      { title: "业务线 / 项目", dataIndex: "business_line_name", width: 160 },
                      { title: "收入 (5001)", dataIndex: "revenue", align: "right", render: (v: string) => `¥${v}` },
                      { title: "成本/税金 (5401/5403)", dataIndex: "cost", align: "right", render: (v: string) => `¥${v}` },
                      { title: "费用 (5602)", dataIndex: "expense", align: "right", render: (v: string) => `¥${v}` },
                      { title: "库存商品 (1405)", dataIndex: "inventory", align: "right", render: (v: string) => `¥${v}` },
                      { title: "周转材料 (1411)", dataIndex: "turnover_material", align: "right", render: (v: string) => `¥${v}` },
                      { title: "进项税额 (222100101)", dataIndex: "input_vat", align: "right", render: (v: string) => `¥${v}` },
                      {
                        title: "损益影响",
                        dataIndex: "net_profit_impact",
                        align: "right",
                        render: (v: string) => (
                          <Typography.Text type={Number(v) >= 0 ? "success" : "danger"}>¥{v}</Typography.Text>
                        ),
                      },
                    ]}
                  />
                ),
              },
              {
                key: "vouchers",
                label: `规则凭证预览（科目 + 项目）(${data.preview.vouchers.length})`,
                children: (
                  <Table<VoucherItem>
                    size="small"
                    rowKey="voucher_key"
                    pagination={false}
                    dataSource={data.preview.vouchers}
                    columns={[
                      { title: "日期", dataIndex: "entry_date", width: 96 },
                      { title: "规则类型", dataIndex: "rule_key", width: 140 },
                      { title: "摘要", dataIndex: "description", width: 240 },
                      {
                        title: "借方金额",
                        dataIndex: "total_debit",
                        width: 100,
                        align: "right",
                        render: (v: string) => `¥${v}`,
                      },
                      {
                        title: "关联单据",
                        width: 110,
                        render: (_: unknown, r: VoucherItem) => (
                          <Space size={4} wrap>
                            {r.source_invoice_ids.length > 0 && <Tag color="blue">票 {r.source_invoice_ids.length}</Tag>}
                            {r.source_bank_ids.length > 0 && <Tag color="green">流 {r.source_bank_ids.length}</Tag>}
                          </Space>
                        ),
                      },
                      {
                        title: "分录明细（科目 | 项目 | 借/贷）",
                        render: (_: unknown, r: VoucherItem) => (
                          <Space size={[4, 4]} wrap>
                            {r.lines.map((ln, idx) => (
                              <Tag key={idx}>
                                {ln.code}
                                {ln.business_line_name ? `·${ln.business_line_name}` : ""}
                                {" "}
                                {Number(ln.debit) > 0 ? `借${ln.debit}` : `贷${ln.credit}`}
                              </Tag>
                            ))}
                          </Space>
                        ),
                      },
                    ]}
                  />
                ),
              },
              {
                key: "compare",
                label: `与柠檬云逐科目对照 (${data.comparison.rows.length})`,
                children: (
                  <Table<ComparisonRow>
                    size="small"
                    rowKey="code"
                    pagination={false}
                    dataSource={data.comparison.rows}
                    columns={[
                      {
                        title: "状态",
                        dataIndex: "status",
                        width: 80,
                        render: (v: string) => (
                          <Tag color={v === "match" ? "success" : "warning"}>{v === "match" ? "一致" : "差异"}</Tag>
                        ),
                      },
                      { title: "科目编码", dataIndex: "code", width: 110 },
                      { title: "科目名称", dataIndex: "name", width: 210 },
                      { title: "WORK-OS 借", dataIndex: "workos_debit", align: "right" },
                      { title: "WORK-OS 贷", dataIndex: "workos_credit", align: "right" },
                      { title: "柠檬云 借", dataIndex: "lemon_debit", align: "right" },
                      { title: "柠檬云 贷", dataIndex: "lemon_credit", align: "right" },
                      {
                        title: "净额差",
                        dataIndex: "net_diff",
                        align: "right",
                        render: (v: string) => (
                          <Typography.Text type={v === "0.00" ? "secondary" : "danger"}>{v}</Typography.Text>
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
