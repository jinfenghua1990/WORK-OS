import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Input, Popconfirm, Row, Select, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type CategoryRow = {
  key: string;
  module: string;
  label: string;
  voucher_count: number;
  line_count: number;
  total_amount: string;
  workos_status: "已覆盖" | "部分覆盖" | "功能缺失";
  workos_existing_note: string;
  gap_note: string;
};

type FeatureGapRow = {
  priority: string;
  title: string;
  module: string;
  status: string;
  voucher_count: number;
  amount: string;
  impact: string;
  recommendation: string;
};

type MissingSubjectRow = {
  code: string;
  name: string;
  line_count: number;
  total_debit: string;
  total_credit: string;
};

type PeriodRow = {
  period_ym: string;
  voucher_count: number;
  total_debit: string;
  category_counts: Record<string, number>;
};

type VoucherRow = {
  id: number;
  period_ym: string;
  voucher_date: string;
  voucher_no: string;
  debit: string;
  credit: string;
  category_key: string;
  category_label: string;
  module: string;
  summary: string;
  subjects: string[];
};

type BackfillReport = {
  summary: {
    entity_id: number;
    before_period: string;
    period_from: string | null;
    period_to: string | null;
    period_count: number;
    voucher_count: number;
    total_debit: string;
    total_credit: string;
    distinct_subject_count: number;
    accounts_present_count: number;
    accounts_missing_count: number;
    workos_existing_counts: Record<string, number>;
  };
  categories: CategoryRow[];
  feature_gaps: FeatureGapRow[];
  missing_subjects: MissingSubjectRow[];
  periods: PeriodRow[];
  vouchers: VoucherRow[];
  total_filtered: number;
};

const STATUS_COLOR: Record<string, string> = {
  已覆盖: "success",
  部分覆盖: "warning",
  功能缺失: "error",
};

const PRIORITY_COLOR: Record<string, string> = {
  P0: "red",
  P1: "orange",
  P2: "blue",
};

const EXISTING_LABEL: Record<string, string> = {
  invoices: "发票",
  bank_transactions: "银行流水",
  sales_order_ledger: "销售订单",
  goods_receipts: "采购入库",
  journal_entries: "记账凭证",
  operating_expenses: "经营费用",
  personal_advances: "个人垫付",
  historical_trial_balances: "历史余额表",
};

export default function HistoricalBackfillPanel() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [beforePeriod, setBeforePeriod] = useState("2026-06");
  const [filterPeriod, setFilterPeriod] = useState<string>();
  const [filterCategory, setFilterCategory] = useState<string>();
  const [loading, setLoading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [writePreview, setWritePreview] = useState<{entity_id:number;before_period:string;vouchers:number;
    existing:number;new_drafts:number;red_lines:number;account_issues:string[];unbalanced:{period:string;voucher_no:string}[];
    existing_conflicts:{period:string;voucher_no:string}[];ready:boolean}>();
  const [applyResult, setApplyResult] = useState<{
    entity_id: number;
    before_period: string;
    total_vouchers: number;
    created_journals: number;
    skipped_journals: number;
    created_lines: number;
    flipped_red_lines: number;
    created_expenses: number;
    skipped_expenses: number;
  }>();
  const [error, setError] = useState<string>();
  const [data, setData] = useState<BackfillReport>();
  const previewCurrent = !!writePreview?.ready && writePreview.entity_id === entityId &&
    writePreview.before_period === beforePeriod.trim() && writePreview.new_drafts > 0;
  async function previewWrite(){
    if(!entityId)return;
    setPreviewLoading(true);setWritePreview(undefined);setError(undefined);
    try{
      const q=new URLSearchParams({entity_id:String(entityId),before_period:beforePeriod.trim()});
      setWritePreview(await apiFetch("/api/v1/tax-integration/historical-backfill/preview?"+q));
    }catch(e){setError(e instanceof Error?e.message:"预览失败")}
    finally{setPreviewLoading(false)}
  }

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

  const loadReport = useCallback(
    async (opts?: { period?: string; category?: string; eid?: number; bp?: string }) => {
      const eid = opts?.eid ?? entityId;
      if (!eid) return;
      const bp = (opts?.bp ?? beforePeriod).trim() || "2026-06";
      const pFilter = opts && "period" in opts ? opts.period : filterPeriod;
      const cFilter = opts && "category" in opts ? opts.category : filterCategory;

      setLoading(true);
      setError(undefined);
      try {
        const qs = new URLSearchParams({
          entity_id: String(eid),
          before_period: bp,
        });
        if (pFilter) qs.set("period_ym", pFilter);
        if (cFilter) qs.set("category", cFilter);
        const res = await apiFetch<BackfillReport>(
          `/api/v1/tax-integration/historical-backfill/summary?${qs.toString()}`
        );
        setData(res);
      } catch (e) {
        setData(undefined);
        setError(e instanceof Error ? e.message : "加载历史反推分析失败");
      } finally {
        setLoading(false);
      }
    },
    [entityId, beforePeriod, filterPeriod, filterCategory]
  );

  const handleApply = useCallback(async () => {
    if (!entityId) return;
    const bp = beforePeriod.trim() || "2026-06";
    setApplying(true);
    setError(undefined);
    setApplyResult(undefined);
    try {
      const res = await apiFetch<{
        entity_id: number;
        before_period: string;
        total_vouchers: number;
        created_journals: number;
        skipped_journals: number;
        created_lines: number;
        flipped_red_lines: number;
        created_expenses: number;
        skipped_expenses: number;
      }>("/api/v1/tax-integration/historical-backfill/apply", {
        method: "POST",
        body: JSON.stringify({ entity_id: entityId, before_period: bp }),
      });
      setApplyResult(res);
      await loadReport({ eid: entityId, bp });
    } catch (e) {
      setError(e instanceof Error ? e.message : "反推写入草稿失败");
    } finally {
      setApplying(false);
    }
  }, [entityId, beforePeriod, loadReport]);

  useEffect(() => {
    if (entityId) {
      void loadReport({ eid: entityId });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entityId]);

  const gapCount = data
    ? data.feature_gaps.filter((g) => g.status === "功能缺失" || g.status === "部分覆盖").length
    : 0;
  const coveragePct =
    data && data.summary.distinct_subject_count > 0
      ? ((data.summary.accounts_present_count / data.summary.distinct_subject_count) * 100).toFixed(1)
      : "0.0";

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Alert
        type="info"
        showIcon
        message="柠檬云历史凭证反推与功能缺口分析（只读）"
        description="基于已镜像的柠檬云历史凭证（historical_vouchers），将截止期间之前的所有凭证 100% 分类反推至「业财税票」各模块，并与 WORK-OS 现有业务表、科目体系做只读交叉核对，不写入或修改任何正式账套数据。"
      />

      <Card size="small">
        <Space wrap>
          <Select
            value={entityId}
            placeholder="选择经营主体"
            style={{ minWidth: 240 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={(v) => setEntityId(v)}
          />
          <Space size={4}>
            <Typography.Text type="secondary">截止期间（不含）：</Typography.Text>
            <Input
              value={beforePeriod}
              onChange={(e) => setBeforePeriod(e.target.value)}
              placeholder="YYYY-MM"
              style={{ width: 120 }}
            />
          </Space>
          <Button type="primary" loading={loading} disabled={!entityId} onClick={() => loadReport()}>
            执行反推分析
          </Button>
          <Button loading={previewLoading} disabled={!entityId} onClick={()=>void previewWrite()}>预检写入范围</Button>
          <Popconfirm
            title="确认将历史凭证幂等写入为草稿？"
            description={`将 < ${beforePeriod.trim() || "2026-06"} 的历史凭证写入凭证草稿，重复执行自动跳过。经营费用需凭原始业务资料单独确认。`}
            okText="确认写入"
            cancelText="取消"
            onConfirm={handleApply}
          >
            <Button danger loading={applying} disabled={!previewCurrent || loading}>
              一键反推写入草稿（幂等）
            </Button>
          </Popconfirm>
          <Tag color="blue">准则：小企业会计准则</Tag>
        </Space>
      </Card>

      {writePreview&&writePreview.entity_id===entityId&&writePreview.before_period===beforePeriod.trim()&&
        <Alert type={writePreview.ready?"info":"warning"} showIcon
          message={`预检 ${writePreview.vouchers} 张，待建草稿 ${writePreview.new_drafts} 张，已存在 ${writePreview.existing} 张`}
          description={`红字分录 ${writePreview.red_lines} 行，科目异常 ${writePreview.account_issues.join("、")||"无"}，借贷异常 ${writePreview.unbalanced.length} 张，已有凭证差异 ${writePreview.existing_conflicts.length} 张。`}/>}

      {applyResult && (
        <Alert
          type="success"
          showIcon
          closable
          onClose={() => setApplyResult(undefined)}
          message={`幂等反推写入完成（< ${applyResult.before_period}）`}
          description={`扫描历史凭证 ${applyResult.total_vouchers} 张：新增草稿凭证 ${applyResult.created_journals} 张、跳过已存在 ${applyResult.skipped_journals} 张、写入分录 ${applyResult.created_lines} 行（红字转正 ${applyResult.flipped_red_lines} 行）、新增经营费用 ${applyResult.created_expenses} 笔。`}
        />
      )}

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          <Row gutter={[12, 12]}>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic
                  title="反推期间范围"
                  value={data.summary.period_count}
                  suffix="期"
                />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  {data.summary.period_from || "—"} ~ {data.summary.period_to || "—"}
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={4}>
              <Card size="small">
                <Statistic title="历史凭证总数" value={data.summary.voucher_count} suffix="张" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  100% 已分类归属
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="借贷发生总额" value={data.summary.total_debit} prefix="¥" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  贷方 ¥{data.summary.total_credit}
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="科目覆盖率" value={coveragePct} suffix="%" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  已建 {data.summary.accounts_present_count} / 缺 {data.summary.accounts_missing_count}（共 {data.summary.distinct_subject_count}）
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="待补功能缺口" value={gapCount} suffix="项" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  含 P0 缺失与 P1/P2 部分覆盖
                </Typography.Text>
              </Card>
            </Col>
          </Row>

          <Card size="small" title={`WORK-OS 同期现有数据基线（< ${data.summary.before_period}）`}>
            <Space wrap size={[12, 8]}>
              {Object.entries(data.summary.workos_existing_counts).map(([k, v]) => (
                <Tag key={k} color={v > 0 ? "blue" : "default"}>
                  {EXISTING_LABEL[k] || k}：{v} 条
                </Tag>
              ))}
            </Space>
          </Card>

          <Tabs
            items={[
              {
                key: "categories",
                label: `「业财税票」分类反推总表 (${data.categories.length})`,
                children: (
                  <Table<CategoryRow>
                    size="small"
                    rowKey="key"
                    pagination={false}
                    dataSource={data.categories}
                    columns={[
                      { title: "目标模块", dataIndex: "module", width: 96 },
                      { title: "业务分类", dataIndex: "label", width: 190 },
                      { title: "凭证数", dataIndex: "voucher_count", width: 80, align: "right" },
                      { title: "分录行", dataIndex: "line_count", width: 80, align: "right" },
                      {
                        title: "借方金额汇总",
                        dataIndex: "total_amount",
                        width: 130,
                        align: "right",
                        render: (v: string) => `¥${v}`,
                      },
                      {
                        title: "WORK-OS 覆盖度",
                        dataIndex: "workos_status",
                        width: 110,
                        render: (v: string) => <Tag color={STATUS_COLOR[v] || "default"}>{v}</Tag>,
                      },
                      { title: "现有能力与缺口说明", dataIndex: "gap_note" },
                    ]}
                  />
                ),
              },
              {
                key: "gaps",
                label: `功能缺口清单 (${data.feature_gaps.length})`,
                children: (
                  <Table<FeatureGapRow>
                    size="small"
                    rowKey="title"
                    pagination={false}
                    dataSource={data.feature_gaps}
                    columns={[
                      {
                        title: "优先级",
                        dataIndex: "priority",
                        width: 72,
                        render: (v: string) => <Tag color={PRIORITY_COLOR[v] || "default"}>{v}</Tag>,
                      },
                      { title: "模块", dataIndex: "module", width: 90 },
                      { title: "缺口项", dataIndex: "title", width: 220 },
                      {
                        title: "状态",
                        dataIndex: "status",
                        width: 96,
                        render: (v: string) => <Tag color={STATUS_COLOR[v] || "default"}>{v}</Tag>,
                      },
                      { title: "凭证数", dataIndex: "voucher_count", width: 76, align: "right" },
                      {
                        title: "涉及金额",
                        dataIndex: "amount",
                        width: 120,
                        align: "right",
                        render: (v: string) => `¥${v}`,
                      },
                      { title: "影响分析", dataIndex: "impact" },
                      { title: "建议方案", dataIndex: "recommendation" },
                    ]}
                  />
                ),
              },
              {
                key: "missing-subjects",
                label: `缺失科目清单 (${data.missing_subjects.length})`,
                children: (
                  <Table<MissingSubjectRow>
                    size="small"
                    rowKey="code"
                    pagination={{ pageSize: 20, showSizeChanger: false }}
                    dataSource={data.missing_subjects}
                    columns={[
                      { title: "科目编码", dataIndex: "code", width: 120 },
                      { title: "柠檬云科目名称", dataIndex: "name" },
                      { title: "分录行数", dataIndex: "line_count", width: 90, align: "right" },
                      {
                        title: "借方合计",
                        dataIndex: "total_debit",
                        width: 130,
                        align: "right",
                        render: (v: string) => `¥${v}`,
                      },
                      {
                        title: "贷方合计",
                        dataIndex: "total_credit",
                        width: 130,
                        align: "right",
                        render: (v: string) => `¥${v}`,
                      },
                    ]}
                  />
                ),
              },
              {
                key: "vouchers",
                label: `凭证反推明细 (${data.total_filtered})`,
                children: (
                  <Space direction="vertical" size="small" style={{ display: "flex" }}>
                    <Space wrap>
                      <Select
                        allowClear
                        placeholder="按期间筛选"
                        value={filterPeriod}
                        style={{ width: 140 }}
                        options={data.periods.map((p) => ({
                          value: p.period_ym,
                          label: `${p.period_ym} (${p.voucher_count}张)`,
                        }))}
                        onChange={(v) => {
                          setFilterPeriod(v);
                          void loadReport({ period: v });
                        }}
                      />
                      <Select
                        allowClear
                        placeholder="按分类筛选"
                        value={filterCategory}
                        style={{ width: 240 }}
                        options={data.categories.map((c) => ({
                          value: c.key,
                          label: `${c.module} · ${c.label} (${c.voucher_count})`,
                        }))}
                        onChange={(v) => {
                          setFilterCategory(v);
                          void loadReport({ category: v });
                        }}
                      />
                      {data.total_filtered > data.vouchers.length && (
                        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                          共 {data.total_filtered} 张，当前展示前 {data.vouchers.length} 张
                        </Typography.Text>
                      )}
                    </Space>
                    <Table<VoucherRow>
                      size="small"
                      rowKey="id"
                      pagination={{ pageSize: 20, showSizeChanger: false }}
                      dataSource={data.vouchers}
                      columns={[
                        { title: "期间", dataIndex: "period_ym", width: 86 },
                        { title: "日期", dataIndex: "voucher_date", width: 100 },
                        { title: "凭证号", dataIndex: "voucher_no", width: 80 },
                        { title: "反推模块", dataIndex: "module", width: 88 },
                        { title: "业务分类", dataIndex: "category_label", width: 170 },
                        {
                          title: "借方金额",
                          dataIndex: "debit",
                          width: 110,
                          align: "right",
                          render: (v: string) => `¥${v}`,
                        },
                        { title: "摘要", dataIndex: "summary", ellipsis: true },
                      ]}
                    />
                  </Space>
                ),
              },
            ]}
          />
        </>
      )}
    </Space>
  );
}
