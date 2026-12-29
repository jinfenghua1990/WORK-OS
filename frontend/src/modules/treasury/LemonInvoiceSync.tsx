import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, DatePicker, Modal, Radio, Select, Space, Table, Tag } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";
import {
  clearRememberedSyncEntity,
  loadRememberedSyncEntity,
  resolveLemonSyncEntity,
  saveRememberedSyncEntity,
  type SyncEntityOption,
} from "./lemonSyncEntity";
import {
  buildLemonSyncQueuePayload,
  DEFAULT_LEMON_SYNC_OPTIONS,
  type LemonRangeGranularity,
  type LemonSyncMode,
} from "./lemonSyncOptions";

type Period = { id: number; year: string | number; month: string | number; virtual?: boolean };
type Item = {
  invoice_no: string;
  issue_date: string;
  counterparty_name: string;
  cloud_total: string;
  classification: string;
  reason: string;
  digest: string | null;
};
type Preview = { items: Item[]; truncated: boolean; summary: Record<string, number> };
type SyncHistoryRow = { id: number; period_ym: string; direction: string; status: string; created_at: string | null };
type AttentionItem = {
  direction: string;
  period_ym: string;
  invoice_no: string;
  issue_date: string;
  counterparty_name: string;
  cloud_total: string;
  cloud_status: string;
  classification: string;
  reason: string;
  existing_id?: number | null;
};
type SyncLatestReport = {
  audit_id: number;
  synced_at: string | null;
  trigger: string;
  imported_count: number;
  duplicate_count: number;
  mismatch_count: number;
  review_count: number;
  failed_count: number;
  failed_periods: number;
  latest_cloud_period_ym: string | null;
  latest_cloud_issue_date: string | null;
  latest_cloud_entry_date: string | null;
  late_entry_backfill_yms: string[];
  late_entry_truncated?: boolean;
  late_entry_truncated_directions?: string[];
  needs_review_periods?: number;
  uncredited_input_count: number | null;
  attention_total: number;
  attention_truncated: boolean;
  attention_items: AttentionItem[];
};
type QueueSyncOut = { job_id: number; deduplicated: boolean; name: string };

type SyncMode = LemonSyncMode;
type RangeGranularity = LemonRangeGranularity;

const base = "/api/v1/tax-integration/cloud-finance";

const SYNC_STATUS_META: Record<string, { color: string; label: string }> = {
  completed: { color: "green", label: "已完成" },
  needs_review: { color: "orange", label: "待核对（持续复查）" },
  range_completed: { color: "blue", label: "范围已同步" },
  partial: { color: "orange", label: "部分完成" },
  truncated: { color: "gold", label: "超页待续" },
  manual_required: { color: "volcano", label: "需人工补齐" },
  failed: { color: "red", label: "失败" },
};

function getBrowserStorage() {
  try {
    return typeof window !== "undefined" ? window.localStorage : null;
  } catch {
    return null;
  }
}

export function LemonInvoiceSync({
  entity,
  entities: propEntities,
  userId,
  direction,
  onDone,
  onNotify,
}: {
  entity?: number;
  entities?: EntityItem[];
  userId?: number;
  direction: "input" | "output";
  onDone: () => void;
  onNotify: (s: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [availableEntities, setAvailableEntities] = useState<SyncEntityOption[]>([]);
  const [entitiesLoading, setEntitiesLoading] = useState(false);
  const [entitiesError, setEntitiesError] = useState("");
  const [targetEntityId, setTargetEntityId] = useState<number>();
  const [mode, setMode] = useState<SyncMode>(DEFAULT_LEMON_SYNC_OPTIONS.mode);
  const [recheckMonths, setRecheckMonths] = useState<number>(DEFAULT_LEMON_SYNC_OPTIONS.recheckMonths);
  const [rangeGranularity, setRangeGranularity] = useState<RangeGranularity>(
    DEFAULT_LEMON_SYNC_OPTIONS.rangeGranularity,
  );
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null]>([
    dayjs().startOf("month"),
    dayjs(),
  ]);
  const [monthRange, setMonthRange] = useState<[Dayjs | null, Dayjs | null]>([
    dayjs().subtract(2, "month").startOf("month"),
    dayjs().startOf("month"),
  ]);
  const [syncBoth, setSyncBoth] = useState(DEFAULT_LEMON_SYNC_OPTIONS.syncBoth);
  const [forceAll, setForceAll] = useState(DEFAULT_LEMON_SYNC_OPTIONS.forceAll);

  const [history, setHistory] = useState<SyncHistoryRow[]>([]);
  const [latestReport, setLatestReport] = useState<SyncLatestReport | null>(null);
  const [showAttention, setShowAttention] = useState(false);

  const [periods, setPeriods] = useState<Period[]>([]);
  const [periodsEntityId, setPeriodsEntityId] = useState<number>();
  const [periodsLoading, setPeriodsLoading] = useState(false);
  const [period, setPeriod] = useState<number>();
  const [preview, setPreview] = useState<Preview>();
  const [selected, setSelected] = useState<string[]>([]);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const historySeqRef = useRef(0);
  const periodsSeqRef = useRef(0);

  const dirLabel = direction === "input" ? "进项" : "销项";

  useEffect(() => {
    if (!entity || !propEntities?.length) return;
    if (propEntities.some((item) => item.is_active && item.id === entity)) {
      saveRememberedSyncEntity(getBrowserStorage(), userId, entity);
    }
  }, [entity, propEntities, userId]);

  function loadHistory(targetEntity: number) {
    const seq = ++historySeqRef.current;
    setHistory([]);
    setLatestReport(null);
    setShowAttention(false);
    void apiFetch<SyncHistoryRow[]>(base + "/invoice-sync-history?entity_id=" + targetEntity + "&limit=5")
      .then((hist) => {
        if (historySeqRef.current === seq) setHistory(hist);
      })
      .catch(() => {
        if (historySeqRef.current === seq) setHistory([]);
      });
    void apiFetch<SyncLatestReport | null>(base + "/invoice-sync-latest-report?entity_id=" + targetEntity)
      .then((rep) => {
        if (historySeqRef.current === seq) setLatestReport(rep ?? null);
      })
      .catch(() => {
        if (historySeqRef.current === seq) setLatestReport(null);
      });
  }

  async function loadPeriodsIfNeeded(targetEntity: number) {
    if (
      (periodsEntityId === targetEntity && periods.length > 0) ||
      (periodsLoading && periodsEntityId === targetEntity)
    ) {
      return;
    }
    const seq = ++periodsSeqRef.current;
    setPeriodsEntityId(targetEntity);
    setPeriodsLoading(true);
    setError("");
    try {
      const ps = await apiFetch<Period[]>(
        base + "/periods?entity_id=" + targetEntity + "&include_unopened_invoice_months=true",
      );
      if (periodsSeqRef.current !== seq) return;
      setPeriods(ps);
      setPeriod(ps.length > 0 ? ps[ps.length - 1].id : undefined);
    } catch (e) {
      if (periodsSeqRef.current !== seq) return;
      setPeriods([]);
      setPeriod(undefined);
      setError(e instanceof Error ? e.message : "读取云端期间失败");
    } finally {
      if (periodsSeqRef.current === seq) setPeriodsLoading(false);
    }
  }

  async function start() {
    if (entitiesLoading) return;
    let rawEntities: SyncEntityOption[] = propEntities && propEntities.length > 0 ? propEntities : [];
    let loadErr = "";
    if (rawEntities.length === 0) {
      setEntitiesLoading(true);
      try {
        rawEntities = await l1Api.entities();
      } catch (e) {
        loadErr = e instanceof Error ? e.message : "读取经营主体列表失败，请稍后重试";
      } finally {
        setEntitiesLoading(false);
      }
    }

    const storage = getBrowserStorage();
    const remembered = loadRememberedSyncEntity(storage, userId);
    const resolved = resolveLemonSyncEntity({
      entities: rawEntities,
      currentEntityId: entity,
      rememberedEntityId: remembered,
    });

    if (resolved.entityId !== undefined) {
      saveRememberedSyncEntity(storage, userId, resolved.entityId);
    } else if (resolved.staleRemembered) {
      clearRememberedSyncEntity(storage, userId);
    }

    historySeqRef.current += 1;
    periodsSeqRef.current += 1;
    setAvailableEntities(resolved.activeEntities);
    setEntitiesError(loadErr);
    setTargetEntityId(resolved.entityId);
    setOpen(true);
    setMode(DEFAULT_LEMON_SYNC_OPTIONS.mode);
    setRecheckMonths(DEFAULT_LEMON_SYNC_OPTIONS.recheckMonths);
    setPeriods([]);
    setPeriodsEntityId(undefined);
    setPeriodsLoading(false);
    setPeriod(undefined);
    setPreview(undefined);
    setSelected([]);
    setError("");
    setRangeGranularity(DEFAULT_LEMON_SYNC_OPTIONS.rangeGranularity);
    setDateRange([dayjs().startOf("month"), dayjs()]);
    setMonthRange([dayjs().subtract(2, "month").startOf("month"), dayjs().startOf("month")]);
    setSyncBoth(DEFAULT_LEMON_SYNC_OPTIONS.syncBoth);
    setForceAll(DEFAULT_LEMON_SYNC_OPTIONS.forceAll);

    if (resolved.entityId !== undefined) {
      loadHistory(resolved.entityId);
    } else {
      setHistory([]);
      setLatestReport(null);
      setShowAttention(false);
    }
  }

  function handleTargetEntityChange(nextEntityId: number) {
    saveRememberedSyncEntity(getBrowserStorage(), userId, nextEntityId);
    periodsSeqRef.current += 1;
    setTargetEntityId(nextEntityId);
    setPeriods([]);
    setPeriodsEntityId(undefined);
    setPeriodsLoading(false);
    setPeriod(undefined);
    setPreview(undefined);
    setSelected([]);
    setError("");
    loadHistory(nextEntityId);
    if (mode === "single") {
      void loadPeriodsIfNeeded(nextEntityId);
    }
  }

  function handleModeChange(next: SyncMode) {
    setMode(next);
    if (next !== "all") {
      setForceAll(false);
    }
    setError("");
    if (next === "single" && targetEntityId !== undefined) {
      void loadPeriodsIfNeeded(targetEntityId);
    }
  }

  const rangeValid =
    mode !== "range" ||
    (rangeGranularity === "date"
      ? Boolean(dateRange[0] || dateRange[1])
      : Boolean(monthRange[0] || monthRange[1]));

  async function submitBackgroundSync() {
    if (!targetEntityId) {
      setError("请先选择需要取票的主体");
      return;
    }
    if (mode === "range") {
      if (rangeGranularity === "date") {
        if (!dateRange[0] && !dateRange[1]) {
          setError("请选择开票起始或结束日期");
          return;
        }
        if (dateRange[0] && dateRange[1] && dateRange[0].isAfter(dateRange[1], "day")) {
          setError("起始日期不能晚于结束日期");
          return;
        }
      } else {
        if (!monthRange[0] && !monthRange[1]) {
          setError("请选择起始或截止会计月份");
          return;
        }
        if (monthRange[0] && monthRange[1] && monthRange[0].isAfter(monthRange[1], "month")) {
          setError("起始月份不能晚于截止月份");
          return;
        }
      }
    }

    setBusy(true);
    setError("");
    if (mode === "single") {
      setBusy(false);
      return;
    }
    const body = buildLemonSyncQueuePayload({
      entityId: targetEntityId,
      mode,
      direction,
      syncBoth,
      recheckMonths,
      forceAll,
      rangeGranularity,
      startDate: dateRange[0] ? dateRange[0].format("YYYY-MM-DD") : undefined,
      endDate: dateRange[1] ? dateRange[1].format("YYYY-MM-DD") : undefined,
      startYm: monthRange[0] ? monthRange[0].format("YYYY-MM") : undefined,
      endYm: monthRange[1] ? monthRange[1].format("YYYY-MM") : undefined,
    });

    try {
      const queued = await apiFetch<QueueSyncOut>(base + "/invoice-sync-queue", {
        method: "POST",
        body: JSON.stringify(body),
      });
      setOpen(false);
      window.dispatchEvent(new Event("invoice:refresh"));
      onNotify(
        queued.deduplicated
          ? "当前主体已有柠檬云取票任务正在后台处理中，可点击页面右上角「导入」查看实时进度"
          : `已转入后台执行（${queued.name}），可点击右上角「导入」查看实时进度，完成后发票列表自动刷新`,
      );
      // Fire-and-forget worker trigger so serverless runtimes keep CPU active without blocking UI.
      void apiFetch(base + "/invoice-sync-drain/" + queued.job_id, { method: "POST" })
        .catch(() => {})
        .finally(() => {
          window.dispatchEvent(new Event("invoice:refresh"));
          onDone();
        });
    } catch (e) {
      setError(e instanceof Error ? e.message : "提交后台拉取任务失败，请稍后重试");
    } finally {
      setBusy(false);
    }
  }

  async function readSingle() {
    if (!targetEntityId || period === undefined) return;
    setBusy(true);
    setError("");
    setPreview(undefined);
    try {
      const q = new URLSearchParams({ entity_id: String(targetEntityId), period_id: String(period), direction });
      const data = await apiFetch<Preview>(base + "/invoice-sync-preview?" + q);
      setPreview(data);
      setSelected(data.items.filter((x) => x.classification === "new" && x.digest).map((x) => x.invoice_no));
    } catch (e) {
      setError(e instanceof Error ? e.message : "取票失败");
    } finally {
      setBusy(false);
    }
  }

  async function confirmSingle() {
    if (!targetEntityId || period === undefined || !preview) return;
    const items = preview.items.filter((x) => selected.includes(x.invoice_no) && x.classification === "new" && x.digest);
    if (!items.length) return;
    setBusy(true);
    setError("");
    let added = 0;
    let skipped = 0;
    let failed = 0;
    try {
      for (let i = 0; i < items.length; i += 200) {
        const r = await apiFetch<{ imported_count: number; skipped_duplicate_count: number; failed_count: number }>(
          base + "/invoice-sync-confirm",
          {
            method: "POST",
            body: JSON.stringify({
              entity_id: targetEntityId,
              period_id: period,
              direction,
              confirmed: true,
              items: items.slice(i, i + 200).map((x) => ({ number: x.invoice_no, digest: x.digest })),
            }),
          },
        );
        added += r.imported_count;
        skipped += r.skipped_duplicate_count;
        failed += r.failed_count;
      }
      onNotify(`取票完成，新增 ${added} 张，重复 ${skipped} 张，失败 ${failed} 张`);
      setOpen(false);
    } catch (e) {
      setError((e instanceof Error ? e.message : "同步失败") + `，已新增 ${added} 张，请重新预检`);
    } finally {
      setBusy(false);
      onDone();
    }
  }

  const labels: Record<string, string> = { new: "可新增", duplicate: "重复", mismatch: "金额差异", review: "需核对" };
  const lastSync = history[0];
  const lastSyncLabel = lastSync ? (SYNC_STATUS_META[lastSync.status]?.label ?? lastSync.status) : "";
  const lastSyncTime = latestReport?.synced_at
    ? dayjs(latestReport.synced_at).format("YYYY-MM-DD HH:mm")
    : lastSync?.created_at
      ? dayjs(lastSync.created_at).format("YYYY-MM-DD HH:mm")
      : "—";
  const cloudDateHints = [
    latestReport?.latest_cloud_issue_date ? `云财务最新开票 ${latestReport.latest_cloud_issue_date}` : "",
    latestReport?.latest_cloud_entry_date ? `最新录入 ${latestReport.latest_cloud_entry_date}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  const uncreditedCount =
    typeof latestReport?.uncredited_input_count === "number" ? latestReport.uncredited_input_count : 0;
  const attentionTotal = latestReport?.attention_total ?? 0;
  const attentionItems = latestReport?.attention_items ?? [];

  const primaryButton =
    mode === "single" ? (
      <Button
        type="primary"
        loading={busy}
        disabled={!targetEntityId || !selected.length || !preview}
        onClick={() => void confirmSingle()}
      >
        确认同步 {selected.length} 张
      </Button>
    ) : (
      <Button
        type="primary"
        loading={busy}
        disabled={!targetEntityId || !rangeValid}
        onClick={() => void submitBackgroundSync()}
      >
        {mode === "incremental"
          ? `后台增量拉取${syncBoth ? "进销项" : dirLabel}`
          : mode === "all"
            ? forceAll
              ? `后台强制全量拉取${syncBoth ? "进销项" : dirLabel}`
              : `后台全部期间补漏${syncBoth ? "进销项" : dirLabel}`
            : `后台按范围拉取${syncBoth ? "进销项" : dirLabel}`}
      </Button>
    );

  return (
    <>
      <Button loading={entitiesLoading} onClick={() => void start()}>
        柠檬云一键取票
      </Button>
      <Modal
        open={open}
        title={direction === "input" ? "柠檬云进项取票" : "柠檬云销项取票"}
        width={900}
        onCancel={() => !busy && setOpen(false)}
        footer={
          <Space>
            <Button disabled={busy} onClick={() => setOpen(false)}>
              取消
            </Button>
            {primaryButton}
          </Space>
        }
      >
        {entitiesError ? (
          <Alert type="error" showIcon style={{ marginBottom: 12 }} message={entitiesError} />
        ) : availableEntities.length === 0 ? (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message="当前没有可用的启用经营主体，请先在基础档案中启用主体。"
          />
        ) : (
          <>
            {availableEntities.length > 1 && targetEntityId === undefined && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12 }}
                message="当前存在多个启用主体，请先选择需要取票的主体；选择后系统将自动记住。"
              />
            )}
            <Space wrap align="center" style={{ marginBottom: 12 }}>
              <span>取票主体：</span>
              <Select
                style={{ minWidth: 260 }}
                disabled={busy}
                status={availableEntities.length > 1 && targetEntityId === undefined ? "warning" : undefined}
                placeholder="请选择需要取票的主体"
                value={targetEntityId}
                options={availableEntities.map((item) => ({ value: item.id, label: item.name }))}
                onChange={handleTargetEntityChange}
              />
            </Space>
          </>
        )}

        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={
            lastSync || latestReport
              ? `系统每日例行自动增量同步（GitHub Actions 调度，通常在清晨至上午完成，受平台队列影响不保证精确到点），同步时自动复查近 2 个自然月并按近 30 天录入日期补扫跨期发票。上次同步：${lastSyncTime}${lastSync ? ` · ${lastSync.period_ym}（${lastSyncLabel}）` : ""}${cloudDateHints ? ` · ${cloudDateHints}` : ""}`
              : "支持后台增量拉取（含近 30 天录入日期跨期补扫）、后台一键全部拉取、按日期/月份范围拉取及单月逐张核对（点击即转入右上角「导入」后台执行）。"
          }
          description="数据源边界：一键取票仅只读同步柠檬云「云财务」已采集入池的发票，不直接读取电子税务局或独立云发票；若在电子税务局或独立云发票看到更新票据，请先在柠檬云云财务完成采票。"
        />

        {uncreditedCount > 0 && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message={`柠檬云云财务「进项暂不入账」池当前有 ${uncreditedCount} 张发票未纳入常规进项同步，请前往柠檬云核查是否需要转入正常进项。`}
          />
        )}

        {latestReport?.late_entry_truncated && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message="上次近 30 天录入日期跨期补扫超出分页上限，可能存在未扫描到的跨期补录发票，建议使用「范围日期拉取」或勾选「强制重扫全部历史月份」补查。"
          />
        )}

        {attentionTotal > 0 && (
          <Alert
            type="warning"
            showIcon
            style={{ marginBottom: 12 }}
            message={
              <Space wrap size={8}>
                <span>
                  上次同步检出 {attentionTotal} 张待核对/差异发票（未自动入库）
                  {latestReport?.attention_truncated ? "，以下仅展示前 200 条" : ""}
                </span>
                {attentionItems.length > 0 ? (
                  <Button size="small" type="link" style={{ paddingInline: 0 }} onClick={() => setShowAttention((v) => !v)}>
                    {showAttention ? "收起明细" : `查看明细（${attentionItems.length} 张）`}
                  </Button>
                ) : (
                  <span className="muted">（旧记录无明细，重新同步一次后可在此直接展开明细）</span>
                )}
              </Space>
            }
            description={
              showAttention && attentionItems.length > 0 ? (
                <Table<AttentionItem>
                  size="small"
                  style={{ marginTop: 8 }}
                  rowKey={(r) => `${r.direction}-${r.period_ym}-${r.invoice_no}`}
                  dataSource={attentionItems}
                  pagination={{ pageSize: 6 }}
                  scroll={{ x: 760 }}
                  columns={[
                    {
                      title: "方向",
                      dataIndex: "direction",
                      width: 64,
                      render: (v: string) => (v === "input" ? "进项" : "销项"),
                    },
                    { title: "期间", dataIndex: "period_ym", width: 82 },
                    { title: "发票号码", dataIndex: "invoice_no", width: 170 },
                    { title: "开票日期", dataIndex: "issue_date", width: 98 },
                    { title: "往来单位", dataIndex: "counterparty_name", ellipsis: true },
                    { title: "价税合计", dataIndex: "cloud_total", width: 92 },
                    {
                      title: "类型",
                      width: 82,
                      render: (_, r) => (
                        <Tag color={r.classification === "mismatch" ? "red" : "orange"}>
                          {labels[r.classification] || r.classification}
                        </Tag>
                      ),
                    },
                    { title: "原因", dataIndex: "reason", ellipsis: true },
                  ]}
                />
              ) : undefined
            }
          />
        )}

        <div style={{ marginBottom: 12 }}>
          <Radio.Group
            optionType="button"
            buttonStyle="solid"
            disabled={busy}
            value={mode}
            onChange={(e) => handleModeChange(e.target.value as SyncMode)}
            options={[
              { value: "incremental", label: "增量拉取（推荐）" },
              { value: "all", label: "一键全部拉取" },
              { value: "range", label: "范围日期拉取" },
              { value: "single", label: "单月逐张核对" },
            ]}
          />
        </div>

        {mode === "incremental" && (
          <Space direction="vertical" size={8} style={{ width: "100%", marginBottom: 12 }}>
            <Space wrap>
              <span>自动补齐全部未同步历史月份（含未开账自然月），并复查最新</span>
              <Select
                style={{ width: 135 }}
                disabled={busy}
                value={recheckMonths}
                onChange={setRecheckMonths}
                options={[
                  { value: 1, label: "最新 1 个月" },
                  { value: 2, label: "最新 2 个月" },
                  { value: 3, label: "最新 3 个月" },
                  { value: 6, label: "最新 6 个月" },
                ]}
              />
              <Checkbox disabled={busy} checked={syncBoth} onChange={(e) => setSyncBoth(e.target.checked)}>
                同时拉取进项与销项
              </Checkbox>
            </Space>
            <div className="muted" style={{ fontSize: 12 }}>
              说明：点击后立即关闭窗口并在后台快速批量拉取（进度显示在页面右上角「导入」任务栏），自动补齐漏拉月份与尚未开账的当月新票，完成后自动刷新列表。
            </div>
          </Space>
        )}

        {mode === "all" && (
          <Space direction="vertical" size={8} style={{ width: "100%", marginBottom: 12 }}>
            <Space wrap>
              <Checkbox disabled={busy} checked={syncBoth} onChange={(e) => setSyncBoth(e.target.checked)}>
                同时拉取进项与销项
              </Checkbox>
              <Checkbox
                disabled={busy}
                checked={forceAll}
                onChange={(e) => setForceAll(e.target.checked)}
              >
                强制重扫全部历史月份（不跳过已同步月份，耗时较长）
              </Checkbox>
            </Space>
            <div className="muted" style={{ fontSize: 12 }}>
              {forceAll
                ? "说明：已开启全量强制重扫，将在后台从柠檬云最早年份至今（含未开账的当前自然月）逐期重扫全部历史月份，历史月份较多时耗时可能数分钟，所有已入库发票严格自动去重。"
                : "说明：默认跳过已完整同步过的历史月份，快速补齐未同步月份、近 2 个月及近 30 天跨期补录发票；如需强制重扫全部历史月份，请勾选上方选项，所有已入库发票严格自动去重。"}
            </div>
          </Space>
        )}

        {mode === "range" && (
          <Space direction="vertical" size={8} style={{ width: "100%", marginBottom: 12 }}>
            <Space wrap>
              <Radio.Group
                size="small"
                disabled={busy}
                value={rangeGranularity}
                onChange={(e) => {
                  setRangeGranularity(e.target.value as RangeGranularity);
                  setError("");
                }}
                options={[
                  { value: "date", label: "按开票日期范围" },
                  { value: "month", label: "按会计月份范围" },
                ]}
              />
              {rangeGranularity === "date" ? (
                <DatePicker.RangePicker
                  allowEmpty={[true, true]}
                  disabled={busy}
                  value={dateRange}
                  onChange={(vals) => setDateRange(vals ? [vals[0], vals[1]] : [null, null])}
                  placeholder={["起始开票日期", "结束开票日期"]}
                  presets={[
                    { label: "本月", value: [dayjs().startOf("month"), dayjs()] },
                    {
                      label: "上月",
                      value: [
                        dayjs().subtract(1, "month").startOf("month"),
                        dayjs().subtract(1, "month").endOf("month"),
                      ],
                    },
                    { label: "近 30 天", value: [dayjs().subtract(29, "day"), dayjs()] },
                    { label: "近 90 天", value: [dayjs().subtract(89, "day"), dayjs()] },
                    { label: "本年至今", value: [dayjs().startOf("year"), dayjs()] },
                  ]}
                />
              ) : (
                <DatePicker.RangePicker
                  picker="month"
                  allowEmpty={[true, true]}
                  disabled={busy}
                  value={monthRange}
                  onChange={(vals) => setMonthRange(vals ? [vals[0], vals[1]] : [null, null])}
                  placeholder={["起始月份（可留空）", "截止月份（可留空）"]}
                />
              )}
              <Checkbox disabled={busy} checked={syncBoth} onChange={(e) => setSyncBoth(e.target.checked)}>
                同时拉取进项与销项
              </Checkbox>
            </Space>
            <div className="muted" style={{ fontSize: 12 }}>
              {rangeGranularity === "date"
                ? "说明：后台精确筛选所选开票日期区间内的发票入库（可单边留空）。若所选日期未覆盖整月，该月记为「范围已同步」，不影响后续增量拉取补齐该月其余日期。"
                : "说明：后台按所选起止月份区间一次性批量拉取整月发票，自动跳过重复发票，完成后列表自动刷新。"}
            </div>
          </Space>
        )}

        {mode === "single" && (
          <Space wrap style={{ marginBottom: 12 }}>
            <Select
              style={{ width: 220 }}
              loading={periodsLoading}
              disabled={busy || periodsLoading}
              placeholder={periodsLoading ? "正在读取云端期间..." : "选择云端月份"}
              value={period}
              onChange={(v) => {
                setPeriod(v);
                setPreview(undefined);
                setSelected([]);
              }}
              options={[...periods]
                .reverse()
                .map((p) => {
                  const ym = p.year + "-" + String(p.month).padStart(2, "0");
                  return { value: p.id, label: p.virtual ? `${ym}（未开账自然月）` : ym };
                })}
            />
            <Button
              loading={busy}
              disabled={!targetEntityId || period === undefined || periodsLoading}
              onClick={() => void readSingle()}
            >
              读取并查重
            </Button>
          </Space>
        )}

        {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 10 }} />}

        {mode === "single" && preview && (
          <>
            <Alert type="info" showIcon style={{ marginBottom: 8 }} message="仅同步选中的新增发票，重复和差异记录保留供核对。" />
            {preview.truncated && <Alert type="warning" style={{ marginBottom: 8 }} message="云端结果超过读取上限，本次结果可能不完整。" />}
            <Table
              size="small"
              rowKey="invoice_no"
              dataSource={preview.items}
              pagination={{ pageSize: 10 }}
              rowSelection={{
                selectedRowKeys: selected,
                onChange: (k) => setSelected(k.map(String)),
                getCheckboxProps: (r) => ({ disabled: r.classification !== "new" || !r.digest }),
              }}
              columns={[
                { title: "发票号码", dataIndex: "invoice_no" },
                { title: "日期", dataIndex: "issue_date" },
                { title: "往来单位", dataIndex: "counterparty_name" },
                { title: "价税合计", dataIndex: "cloud_total" },
                {
                  title: "状态",
                  render: (_, r) => <Tag color={r.classification === "new" ? "green" : "default"}>{labels[r.classification] || r.classification}</Tag>,
                },
              ]}
            />
          </>
        )}
      </Modal>
    </>
  );
}
