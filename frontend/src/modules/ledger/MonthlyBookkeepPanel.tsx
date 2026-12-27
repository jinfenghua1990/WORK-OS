import { useCallback, useEffect, useRef, useState } from "react";
import { Checkbox, Modal, Alert, Badge, Button, Card, Col, Input, Popconfirm, Row, Segmented, Select, Space, Statistic, Table, Tabs, Tag, Typography } from "antd";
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
  needs_confirmation?: boolean;
  lines: VoucherLine[];
};

type ReadinessIssue = {
  key: string;
  severity: "blocker" | "confirm" | "info";
  category: string;
  title: string;
  count: number;
  amount?: string | null;
  detail: string;
  target_path: string | null;
  action_label: string;
};

type SkippedInvoice = {
  reason: string;
  direction?: string;
  invoice_ids: number[];
  counterparty: string;
  amount: string;
  note: string;
};

type SkippedBankTxn = {
  reason: string;
  bank_ids: number[];
  counterparty: string;
  amount: string;
  note: string;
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
    version: string;
    entity_id: number;
    period_ym: string;
    prior_template_period: string | null;
    prior_template_source?: "posted_ledger" | "historical_vouchers" | null;
    vat_pending_mode?: "deduct" | "defer";
    readiness_level: "blocked" | "confirm" | "ready";
    blocker_count: number;
    confirm_count: number;
    voucher_count: number;
    total_debit: string;
    total_credit: string;
    skipped_invoices: SkippedInvoice[];
    skipped_bank_txns?: SkippedBankTxn[];
    incomplete?: boolean;
    issues: ReadinessIssue[];
    warnings: string[];
    stats?: {
      input_total: number;
      input_ready: number;
      output_total: number;
      output_ready: number;
      bank_total: number;
      bank_auto: number;
      passenger_eticket_deduct_count: number;
      passenger_eticket_deduct_tax: string;
      pending_special_vat_count: number;
      pending_special_vat_tax: string;
    };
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

type TodoSummary = {
  entity_id: number;
  period_ym: string;
  open_periods: string[];
  readiness_level: "blocked" | "confirm" | "ready";
  blocker_count: number;
  confirm_count: number;
  total_issue_count: number;
  voucher_count: number;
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

const READINESS_META = {
  blocked: {
    type: "error" as const,
    tagColor: "error",
    label: "红灯 · 缺少关键资料",
    desc: "下方有必须补齐的红灯阻塞项（如未分配项目、未识别银行流水或未知明细科目），暂不自动结转损益。请先点“前往处理”补齐后重新体检。",
  },
  confirm: {
    type: "warning" as const,
    tagColor: "warning",
    label: "黄灯 · 可预览并生成草稿（待核对）",
    desc: "点击一键自动做账，逐项核实后可生成草稿。本期暂缓损益结转。",
  },
  ready: {
    type: "success" as const,
    tagColor: "success",
    label: "绿灯 · 资料齐全可预览凭证",
    desc: "本期票据、银行流水与项目维度全部齐备，可预览并确认生成草稿凭证并在“凭证与总分类账”审核过账。",
  },
};

export default function MonthlyBookkeepPanel({ onNavigate }: { onNavigate?: (target: string) => void }) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState("");
  const [openPeriods, setOpenPeriods] = useState<string[]>([]);
  const [vatPendingMode, setVatPendingMode] = useState<"deduct" | "defer">("deduct");
  const [loading, setLoading] = useState(false);
  const [reviewOpen, setReviewOpen] = useState(false);
  const [checked, setChecked] = useState<string[]>([]);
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

  const generation = useRef(0);
  const saving = useRef(false);
  const invalidate = useCallback(() => {
    generation.current++;
    setData(undefined);
    setReviewOpen(false);
    setChecked([]);
    setApplyResult(undefined);
    setError(undefined);
    setLoading(false);
  }, []);

  const loadPreview = useCallback(
    async (eid?: number, py?: string, vatMode?: "deduct" | "defer") => {
      const targetEntity = eid ?? entityId;
      const targetPeriod = (py ?? periodYm).trim();
      const targetVat = vatMode ?? vatPendingMode;
      if (!targetEntity || !targetPeriod) return;
      const request = ++generation.current;
      setData(undefined);
      setReviewOpen(false);
      setChecked([]);
      setLoading(true);
      setError(undefined);
      try {
        const qs = new URLSearchParams({
          entity_id: String(targetEntity),
          period_ym: targetPeriod,
          vat_pending_mode: targetVat,
        });
        const res = await apiFetch<PreviewPayload>(`/api/v1/ledger/monthly-bookkeep/preview?${qs.toString()}`);
        if (request !== generation.current) return;
        setData(res);
        window.dispatchEvent(new Event("workos:bookkeep-todo-refresh"));
      } catch (e) {
        if (request !== generation.current) return;
        setData(undefined);
        setError(e instanceof Error ? e.message : "加载月度智能做账体检失败");
      } finally {
        if (request === generation.current) setLoading(false);
      }
    },
    [entityId, periodYm, vatPendingMode]
  );

  useEffect(() => {
    if (!entityId) return;
    let active = true;
    const initial = generation.current;
    apiFetch<TodoSummary>(`/api/v1/ledger/monthly-bookkeep/todo-summary?entity_id=${entityId}`)
      .then((summary) => {
        if (!active) return;
        setOpenPeriods(summary.open_periods || []);
        if (initial !== generation.current) return;
        const nextPeriod = summary.period_ym || "";
        setPeriodYm(nextPeriod);
        void loadPreview(entityId, nextPeriod, vatPendingMode);
      })
      .catch(() => {
        if (!active) return;
        if (initial === generation.current) setError("未能获取会计期间，请手动输入月份后重新试算。");
      });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entityId]);

  const handleSelectPeriod = (nextPeriod: string) => {
    setPeriodYm(nextPeriod);
    setApplyResult(undefined);
    void loadPreview(entityId, nextPeriod, vatPendingMode);
  };

  const handleVatModeChange = (val: "deduct" | "defer") => {
    invalidate();
    setVatPendingMode(val);
    if (entityId && periodYm.trim()) {
      void loadPreview(entityId, periodYm, val);
    }
  };

  const handleApply = useCallback(
    async (rebuild = false) => {
      if (saving.current || loading || !entityId || !data || !periodYm.trim() ||
          data.preview.entity_id !== entityId || data.preview.period_ym !== periodYm.trim() ||
          data.preview.vat_pending_mode !== vatPendingMode || data.preview.blocker_count ||
          !data.preview.voucher_count || (rebuild && data.preview.incomplete)) return;
      saving.current = true;
      const targetPeriod = periodYm.trim();
      setApplying(true);
      setError(undefined);
      setApplyResult(undefined);
      try {
        const res = await apiFetch<ApplyResult>("/api/v1/ledger/monthly-bookkeep/apply", {
          method: "POST",
          body: JSON.stringify({
            entity_id: entityId,
            period_ym: targetPeriod,
            rebuild_drafts: rebuild,
            preview_version: data?.preview.version,
            confirmed_issues: checked,
            vat_pending_mode: vatPendingMode,
          }),
        });
        setApplyResult(res);
        await loadPreview(entityId, targetPeriod, vatPendingMode);
      } catch (e) {
        setError(e instanceof Error ? e.message : "写入草稿凭证失败");
      } finally {
        saving.current = false;
        setApplying(false);
      }
    },
    [entityId, periodYm, vatPendingMode, loadPreview, data, checked, loading]
  );

  const totalInvRefs = data
    ? data.preview.vouchers.reduce((sum, v) => sum + v.source_invoice_ids.length, 0)
    : 0;
  const totalBankRefs = data
    ? data.preview.vouchers.reduce((sum, v) => sum + v.source_bank_ids.length, 0)
    : 0;
  const issues = data?.preview.issues ?? [];
  const blocked = issues.some(i => i.severity === "blocker");
  const pending = issues.filter(i => i.severity === "confirm");
  const readiness = data ? READINESS_META[data.preview.readiness_level] : null;
  const skippedBankTxns = data?.preview.skipped_bank_txns ?? [];

  const voucherPreview = data && (
    <Table<VoucherItem>
      size="small"
      rowKey="voucher_key"
      pagination={false} scroll={{x:1150}}
      dataSource={data.preview.vouchers}
      columns={[
        { title: "日期", dataIndex: "entry_date", width: 96 },
        {
          title: "规则类型",
          dataIndex: "rule_key",
          width: 145,
          render: (v: string, r: VoucherItem) => (
            <Space size={4} wrap>
              <span>{v}</span>
              {r.needs_confirmation && <Tag color="warning">待核对</Tag>}
            </Space>
          ),
        },
        { title: "摘要", dataIndex: "description", width: 240 },
        {
          title: "借方金额",
          dataIndex: "total_debit",
          width: 100,
          align: "right",
          render: (v: string) => `¥${v}`,
        },
        {
          title: "贷方金额", dataIndex: "total_credit", width: 100, align: "right",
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
                  {ln.business_line_name ? `·${ln.business_line_name}` : ""}{" "}
                  {Number(ln.debit) !== 0 ? `借${ln.debit}` : `贷${ln.credit}`}
                </Tag>
              ))}
            </Space>
          ),
        },
      ]}
    />
  );

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small" styles={{ body: { padding: "12px 16px" } }}>
        <Space direction="vertical" size={8} style={{ width: "100%" }}>
          <Space wrap align="center" style={{ justifyContent: "space-between", width: "100%" }}>
            <Typography.Text strong>每月自助做账 5 步标准流程（内置财务引擎，无需外接财务 API）</Typography.Text>
            <Tag color="blue">小企业会计准则 · 自动科目+项目双维度</Tag>
          </Space>
          <Space wrap size={[6, 6]}>
            <Tag color="processing">1. 导入全月进销项发票 + 完整公户流水</Tag>
            <Tag color="processing">2. 给发票和银行流水做项目/业务线分类</Tag>
            <Tag color="processing">3. 补齐资料后重新体检，核对红灯项</Tag>
            <Tag color="processing">4. 核对黄灯项（社保变动/专票认证/工资）并生成草稿</Tag>
            <Tag color="processing">5. 审核过账并月结（季末核对成本及无票收入差额）</Tag>
          </Space>
        </Space>
      </Card>

      <Card size="small">
        <Space wrap size={[8, 10]}>
          <Select
            value={entityId}
            placeholder="选择经营主体"
            style={{ minWidth: 220 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            disabled={applying}
            onChange={id => { invalidate(); setPeriodYm(""); setOpenPeriods([]); setEntityId(id); }}
          />
          <Space size={4}>
            <Typography.Text type="secondary">会计期间：</Typography.Text>
            <Input
              value={periodYm}
              disabled={applying}
              onChange={(e) => { invalidate(); setPeriodYm(e.target.value); }}
              onPressEnter={() => loadPreview()}
              placeholder="YYYY-MM"
              style={{ width: 112 }}
            />
          </Space>
          {openPeriods.length > 0 && (
            <Space size={4} wrap>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>未结期间：</Typography.Text>
              {openPeriods.slice(0, 6).map((p) => (
                <Button
                  key={p}
                  size="small"
                  type={periodYm === p ? "primary" : "default"}
                  disabled={applying}
                  onClick={() => handleSelectPeriod(p)}
                >
                  {p}
                </Button>
              ))}
            </Space>
          )}
          <Button type="primary" loading={loading} disabled={applying || !entityId || !periodYm.trim()} onClick={() => loadPreview()}>
            重新体检并试算
          </Button>
          <Button type="primary" loading={applying}
            disabled={!data || loading || data.preview.entity_id !== entityId ||
              data.preview.period_ym !== periodYm.trim() || data.preview.vat_pending_mode !== vatPendingMode}
            onClick={() => {
              setError(undefined);
              setChecked([]);
              setReviewOpen(true);
            }}>一键自动做账</Button>
          <Typography.Text type="secondary">先预览，确认后生成草稿</Typography.Text>
          <Modal open={reviewOpen} width={blocked ? 680 : 1220} styles={{body:{maxHeight:"68vh",overflow:"auto"}}} title={blocked ? "资料不足，不能做账" : !data?.preview.voucher_count ? "暂无可生成的凭证" : "凭证预览 · 尚未保存"}
            onCancel={() => setReviewOpen(false)}
            footer={<Space>
              <Button onClick={() => setReviewOpen(false)}>返回</Button>
              {blocked || !data?.preview.voucher_count ?
                <Button type="primary" onClick={() => void loadPreview()}>补齐后重新检查</Button> :
                <Button type="primary" disabled={applying || loading || !pending.every(i => checked.includes(i.key))}
                  onClick={() => { setReviewOpen(false); void handleApply(false); }}>确认并生成草稿</Button>}
            </Space>}>
            <Space direction="vertical" style={{width:"100%"}}>
              <Typography.Text>{periodYm} · {blocked ? "请先补齐以下资料，本次未写入凭证。" : !data?.preview.voucher_count ? "请核查期间和单据。" : pending.length ? "请逐项核实后检查下方凭证。本期暂不自动结转损益。" : "请核对分录。返回不会保存，确认后只生成草稿。"}</Typography.Text>
              {(blocked ? issues.filter(i => i.severity === "blocker") : pending).map(i =>
                <Alert key={i.key} type={blocked ? "error" : "warning"} message={i.title}
                  description={<><div>{i.detail}</div>
                    {!blocked && <Checkbox checked={checked.includes(i.key)} onChange={e =>
                      setChecked(e.target.checked ? [...checked,i.key] : checked.filter(k => k !== i.key))}>
                      {i.key.startsWith("source_") ? "已核实本月无此业务" : "已核实此项，资料齐全"}</Checkbox>}
                    {i.target_path && onNavigate && <Button type="link" onClick={() => {setReviewOpen(false);onNavigate(i.target_path!);}}>{i.action_label}</Button>}
                  </>}/>)}
              {!blocked && data && data.preview.voucher_count > 0 && <>
                <Typography.Text strong>试算 {data.preview.voucher_count} 张　借方 ¥{data.preview.total_debit}　贷方 ¥{data.preview.total_credit}</Typography.Text>
                {voucherPreview}
              </>}
            </Space>
          </Modal>
          <Popconfirm
            title="重建本月全部规则草稿？"
            description={`将删除并重新生成所选主体 ${periodYm.trim()} 的规则草稿，原草稿的人工修改将丢失。存在待补、待确认事项或已过账凭证时禁止重建。`}
            okText="确认重建"
            cancelText="取消"
            onConfirm={() => handleApply(true)}
          >
            <Button
              danger
              loading={applying}
              disabled={
                !entityId ||
                loading ||
                data?.preview.entity_id !== entityId ||
                data.preview.period_ym !== periodYm.trim() ||
                data.preview.vat_pending_mode !== vatPendingMode ||
                data.preview.incomplete ||
                !data.preview.voucher_count
              }
            >
              重建规则草稿
            </Button>
          </Popconfirm>
        </Space>

        <Space wrap size={[12, 8]} style={{ marginTop: 12, width: "100%", justifyContent: "space-between" }}>
          <Space size={8} wrap>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>待认证专票入账口径：</Typography.Text>
            <Segmented
              size="small"
              disabled={applying}
              value={vatPendingMode}
              onChange={(v) => handleVatModeChange(v as "deduct" | "defer")}
              options={[
                { label: "按已认证抵扣 (222100101)", value: "deduct" },
                { label: "暂挂待认证 (2221020)", value: "defer" },
              ]}
            />
          </Space>
          <Space wrap size={6}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>快捷处理：</Typography.Text>
            <Button size="small" onClick={() => onNavigate?.("/yct/accounting?tab=books&book=balance&entry=smart")}>业务生成凭证预检</Button>
            <Button size="small" onClick={() => onNavigate?.("/treasury/invoices-assignment")}>发票项目分配</Button>
            <Button size="small" onClick={() => onNavigate?.("/treasury/invoices-in")}>进项发票科目</Button>
            <Button size="small" onClick={() => onNavigate?.("/treasury/bank")}>银行流水认领与科目</Button>
            <Button size="small" onClick={() => onNavigate?.("/yct/accounting?tab=journals")}>凭证审核与过账</Button>
            <Button size="small" onClick={() => onNavigate?.("/yct/overview?tab=close-readiness")}>关账检查</Button>
          </Space>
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
          description={`扫描凭证 ${applyResult.total_vouchers} 张：新增草稿 ${applyResult.created_journals} 张、跳过已存在 ${applyResult.skipped_journals} 张、回填关联发票 ${applyResult.linked_invoices} 张、回填关联流水 ${applyResult.linked_bank_txns} 笔。`}
        />
      )}

      {data && readiness && (
        <>
          <Alert
            type={readiness.type}
            showIcon
            message={
              <Space wrap>
                <span>{data.preview.period_ym} 数据完整度体检：</span>
                <Tag color={readiness.tagColor}>{readiness.label}</Tag>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  红灯阻塞 {data.preview.blocker_count} 项 · 黄灯待确认 {data.preview.confirm_count} 项
                </Typography.Text>
              </Space>
            }
            description={readiness.desc}
          />

          <Row gutter={[12, 12]}>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="规则生成凭证" value={data.preview.voucher_count} suffix="张" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  上期模板：{data.preview.prior_template_period || "无"}
                  {data.preview.prior_template_source === "posted_ledger"
                    ? "（正式总账）"
                    : data.preview.prior_template_source === "historical_vouchers"
                      ? "（历史镜像）"
                      : ""}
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
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="发票入账覆盖" value={totalInvRefs} suffix="张" />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  进项 {data.preview.stats?.input_ready ?? 0}/{data.preview.stats?.input_total ?? 0} · 销项 {data.preview.stats?.output_ready ?? 0}/{data.preview.stats?.output_total ?? 0}
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={5}>
              <Card size="small">
                <Statistic title="银行流水自动识别" value={data.preview.stats?.bank_auto ?? totalBankRefs} suffix={`/${data.preview.stats?.bank_total ?? totalBankRefs} 笔`} />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  关联制证 {totalBankRefs} 笔 · 对冲跳过 {skippedBankTxns.length} 组
                </Typography.Text>
              </Card>
            </Col>
            <Col xs={12} md={6} lg={4}>
              <Card size="small">
                <Statistic
                  title="客运电子客票抵税"
                  value={data.preview.stats?.passenger_eticket_deduct_tax ?? "0.00"}
                  prefix="¥"
                />
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  已自动拆分 {data.preview.stats?.passenger_eticket_deduct_count ?? 0} 张（9%）
                </Typography.Text>
              </Card>
            </Col>
          </Row>

          <Tabs
            defaultActiveKey={issues.length > 0 ? "issues" : "vouchers"}
            items={[
              {
                key: "issues",
                label: (
                  <Space size={6}>
                    <span>待处理问题清单</span>
                    <Badge
                      count={issues.length}
                      showZero
                      style={{
                        backgroundColor:
                          data.preview.blocker_count > 0 ? "#dc2626" : data.preview.confirm_count > 0 ? "#d97706" : "#16a34a",
                      }}
                    />
                  </Space>
                ),
                children:
                  issues.length === 0 ? (
                    <Alert type="success" showIcon message="本期无待处理问题，全部资料齐全，确认后生成草稿，审核后过账。" />
                  ) : (
                    <Table<ReadinessIssue>
                      size="small"
                      rowKey={(r) => `${r.severity}-${r.key}`}
                      pagination={false}
                      dataSource={issues}
                      columns={[
                        {
                          title: "级别",
                          dataIndex: "severity",
                          width: 96,
                          render: (v: "blocker" | "confirm" | "info") => (
                            <Tag color={v === "blocker" ? "error" : v === "confirm" ? "warning" : "processing"}>
                              {v === "blocker" ? "红灯阻塞" : v === "confirm" ? "黄灯确认" : "提示"}
                            </Tag>
                          ),
                        },
                        { title: "环节", dataIndex: "category", width: 96 },
                        { title: "待处理事项", dataIndex: "title", width: 220 },
                        {
                          title: "数量/金额",
                          width: 120,
                          render: (_: unknown, r: ReadinessIssue) => (
                            <Space direction="vertical" size={0}>
                              <span>{r.count} 项</span>
                              {r.amount && <Typography.Text type="secondary" style={{ fontSize: 12 }}>¥{r.amount}</Typography.Text>}
                            </Space>
                          ),
                        },
                        { title: "说明与处理建议", dataIndex: "detail" },
                        {
                          title: "操作",
                          width: 112,
                          render: (_: unknown, r: ReadinessIssue) =>
                            r.target_path ? (
                              <Button
                                size="small"
                                type={r.severity === "blocker" ? "primary" : "default"}
                                danger={r.severity === "blocker"}
                                onClick={() => onNavigate?.(r.target_path!)}
                              >
                                {r.action_label}
                              </Button>
                            ) : (
                              <Typography.Text type="secondary">—</Typography.Text>
                            ),
                        },
                      ]}
                    />
                  ),
              },
              {
                key: "vouchers",
                label: `规则凭证预览（科目 + 项目）(${data.preview.vouchers.length})`,
                children: voucherPreview,
              },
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
                      { title: "进项税额 (2221)", dataIndex: "input_vat", align: "right", render: (v: string) => `¥${v}` },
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
                key: "skipped",
                label: `自动跳过与对冲 (${data.preview.skipped_invoices.length + skippedBankTxns.length})`,
                children: (
                  <Space direction="vertical" size="middle" style={{ display: "flex" }}>
                    {data.preview.skipped_invoices.length > 0 && (
                      <Table<SkippedInvoice>
                        size="small"
                        rowKey={(r, i) => `${r.reason}-${i}`}
                        pagination={false}
                        dataSource={data.preview.skipped_invoices}
                        columns={[
                          { title: "方向", dataIndex: "direction", width: 70, render: (v?: string) => v || "发票" },
                          { title: "原因", dataIndex: "reason", width: 150 },
                          { title: "对方名称", dataIndex: "counterparty", width: 220 },
                          { title: "金额", dataIndex: "amount", width: 100, align: "right", render: (v: string) => `¥${v}` },
                          { title: "说明", dataIndex: "note" },
                        ]}
                      />
                    )}
                    {skippedBankTxns.length > 0 && (
                      <Table<SkippedBankTxn>
                        size="small"
                        rowKey={(r, i) => `${r.reason}-${i}`}
                        pagination={false}
                        dataSource={skippedBankTxns}
                        columns={[
                          { title: "流水ID", dataIndex: "bank_ids", width: 110, render: (ids: number[]) => ids.map((x) => `#${x}`).join(", ") },
                          { title: "原因", dataIndex: "reason", width: 180 },
                          { title: "对方户名", dataIndex: "counterparty", width: 220 },
                          { title: "金额", dataIndex: "amount", width: 100, align: "right", render: (v: string) => `¥${v}` },
                          { title: "说明", dataIndex: "note" },
                        ]}
                      />
                    )}
                    {data.preview.skipped_invoices.length === 0 && skippedBankTxns.length === 0 && (
                      <Typography.Text type="secondary">本期暂无红冲对冲或小额验证跳过的单据。</Typography.Text>
                    )}
                  </Space>
                ),
              },
              ...(data.comparison.has_lemon_mirror
                ? [
                    {
                      key: "compare",
                      label: `与柠檬云逐科目对照 (${data.comparison.match_rate_pct}%)`,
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
                  ]
                : []),
            ]}
          />
        </>
      )}
    </Space>
  );
}
