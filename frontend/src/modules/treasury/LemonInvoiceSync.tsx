import { useRef, useState } from "react";
import { Alert, Button, Checkbox, DatePicker, Modal, Progress, Radio, Select, Space, Table, Tag } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { apiFetch } from "../../shared/api/client";

type Period = { id: number; year: string | number; month: string | number };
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
type SyncDetailRow = {
  period_id: number;
  period_ym: string;
  direction: string;
  status: string;
  cloud_total?: number;
  imported?: number;
  duplicate?: number;
  mismatch?: number;
  review?: number;
  failed?: number;
  error?: string;
};
type RecentSyncOut = {
  latest_cloud_period_ym?: string | null;
  total_cloud_periods?: number;
  next_after_ym?: string | null;
  periods_checked: number;
  remaining_periods?: number;
  imported_count: number;
  duplicate_count: number;
  mismatch_count: number;
  review_count: number;
  failed_count: number;
  details?: SyncDetailRow[];
};

type SyncMode = "incremental" | "all" | "range" | "single";
type RangeGranularity = "date" | "month";

const base = "/api/v1/tax-integration/cloud-finance";

const SYNC_STATUS_META: Record<string, { color: string; label: string }> = {
  completed: { color: "green", label: "已完成" },
  range_completed: { color: "blue", label: "范围已同步" },
  partial: { color: "orange", label: "部分完成" },
  truncated: { color: "gold", label: "超页待续" },
  manual_required: { color: "volcano", label: "需人工补齐" },
  failed: { color: "red", label: "失败" },
};

export function LemonInvoiceSync({
  entity,
  direction,
  onDone,
  onNotify,
}: {
  entity?: number;
  direction: "input" | "output";
  onDone: () => void;
  onNotify: (s: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<SyncMode>("incremental");
  const [recheckMonths, setRecheckMonths] = useState<number>(2);
  const [rangeGranularity, setRangeGranularity] = useState<RangeGranularity>("date");
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null]>([
    dayjs().startOf("month"),
    dayjs(),
  ]);
  const [monthRange, setMonthRange] = useState<[Dayjs | null, Dayjs | null]>([
    dayjs().subtract(2, "month").startOf("month"),
    dayjs().startOf("month"),
  ]);
  const [syncBoth, setSyncBoth] = useState(false);
  const [forceAll, setForceAll] = useState(true);

  const [history, setHistory] = useState<SyncHistoryRow[]>([]);
  const [syncResult, setSyncResult] = useState<RecentSyncOut | null>(null);
  const [progressText, setProgressText] = useState("");
  const [progressPct, setProgressPct] = useState(0);
  const stopRef = useRef(false);

  const [periods, setPeriods] = useState<Period[]>([]);
  const [periodsLoading, setPeriodsLoading] = useState(false);
  const [period, setPeriod] = useState<number>();
  const [preview, setPreview] = useState<Preview>();
  const [selected, setSelected] = useState<string[]>([]);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const dirLabel = direction === "input" ? "进项" : "销项";

  async function loadPeriodsIfNeeded(targetEntity: number) {
    if (periods.length > 0 || periodsLoading) return;
    setPeriodsLoading(true);
    setError("");
    try {
      const ps = await apiFetch<Period[]>(base + "/periods?entity_id=" + targetEntity);
      setPeriods(ps);
      if (ps.length > 0) {
        setPeriod(ps[ps.length - 1].id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取云端期间失败");
    } finally {
      setPeriodsLoading(false);
    }
  }

  function start() {
    if (!entity) {
      onNotify("请先选择需要取票的主体");
      return;
    }
    stopRef.current = false;
    setOpen(true);
    setMode("incremental");
    setSyncResult(null);
    setProgressText("");
    setProgressPct(0);
    setPreview(undefined);
    setSelected([]);
    setError("");
    setRangeGranularity("date");
    setDateRange([dayjs().startOf("month"), dayjs()]);
    setMonthRange([dayjs().subtract(2, "month").startOf("month"), dayjs().startOf("month")]);
    setSyncBoth(false);
    setForceAll(true);
    void apiFetch<SyncHistoryRow[]>(base + "/invoice-sync-history?entity_id=" + entity + "&limit=5")
      .then((hist) => setHistory(hist))
      .catch(() => setHistory([]));
  }

  function handleModeChange(next: SyncMode) {
    setMode(next);
    setError("");
    setSyncResult(null);
    setProgressText("");
    setProgressPct(0);
    if (next === "single" && entity) {
      void loadPeriodsIfNeeded(entity);
    }
  }

  const rangeValid =
    mode !== "range" ||
    (rangeGranularity === "date"
      ? Boolean(dateRange[0] || dateRange[1])
      : Boolean(monthRange[0] || monthRange[1]));

  function buildRangeScopeLabel(): string {
    if (rangeGranularity === "date") {
      const s = dateRange[0]?.format("YYYY-MM-DD") ?? "最早";
      const e = dateRange[1]?.format("YYYY-MM-DD") ?? "最新";
      return `${s} ~ ${e}`;
    }
    const s = monthRange[0]?.format("YYYY-MM") ?? "最早";
    const e = monthRange[1]?.format("YYYY-MM") ?? "最新";
    return `${s} ~ ${e}`;
  }

  async function runBatchSync() {
    if (!entity) return;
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

    stopRef.current = false;
    setBusy(true);
    setError("");
    setSyncResult(null);
    setProgressPct(5);
    setProgressText("正在连接柠檬云并拉取首批期间...");

    const reqDir = syncBoth ? "both" : direction;
    const accumulated: RecentSyncOut = {
      latest_cloud_period_ym: null,
      total_cloud_periods: 0,
      next_after_ym: null,
      periods_checked: 0,
      remaining_periods: 0,
      imported_count: 0,
      duplicate_count: 0,
      mismatch_count: 0,
      review_count: 0,
      failed_count: 0,
      details: [],
    };

    try {
      let afterYm: string | undefined = undefined;
      let batchNo = 0;
      const maxBatches = 40; // 最多 40 批 × 4 期 = 160 期（13+ 年），防止死循环且不超时
      let totalPlanned = 0;

      while (!stopRef.current && batchNo < maxBatches) {
        batchNo += 1;
        let body: Record<string, unknown>;
        if (mode === "incremental") {
          body = {
            entity_id: entity,
            mode: "incremental",
            months: recheckMonths,
            after_ym: afterYm,
            batch_size: 4,
            direction: reqDir,
            confirmed: true,
          };
        } else if (mode === "all") {
          body = {
            entity_id: entity,
            mode: "all",
            after_ym: afterYm,
            batch_size: 4,
            force_all: forceAll,
            direction: reqDir,
            confirmed: true,
          };
        } else {
          body =
            rangeGranularity === "date"
              ? {
                  entity_id: entity,
                  mode: "range",
                  start_date: dateRange[0] ? dateRange[0].format("YYYY-MM-DD") : undefined,
                  end_date: dateRange[1] ? dateRange[1].format("YYYY-MM-DD") : undefined,
                  after_ym: afterYm,
                  batch_size: 4,
                  direction: reqDir,
                  confirmed: true,
                }
              : {
                  entity_id: entity,
                  mode: "range",
                  start_ym: monthRange[0] ? monthRange[0].format("YYYY-MM") : undefined,
                  end_ym: monthRange[1] ? monthRange[1].format("YYYY-MM") : undefined,
                  after_ym: afterYm,
                  batch_size: 4,
                  direction: reqDir,
                  confirmed: true,
                };
        }

        const r: RecentSyncOut = await apiFetch<RecentSyncOut>(base + "/invoice-sync-recent", {
          method: "POST",
          body: JSON.stringify(body),
        });

        accumulated.latest_cloud_period_ym = r.latest_cloud_period_ym ?? accumulated.latest_cloud_period_ym;
        accumulated.total_cloud_periods = r.total_cloud_periods ?? accumulated.total_cloud_periods;
        accumulated.periods_checked += r.periods_checked;
        accumulated.remaining_periods = r.remaining_periods ?? 0;
        accumulated.imported_count += r.imported_count;
        accumulated.duplicate_count += r.duplicate_count;
        accumulated.mismatch_count += r.mismatch_count;
        accumulated.review_count += r.review_count;
        accumulated.failed_count += r.failed_count;
        accumulated.details = [...(accumulated.details ?? []), ...(r.details ?? [])];

        if (batchNo === 1) {
          totalPlanned = r.periods_checked + (r.remaining_periods ?? 0);
        }
        const pct =
          totalPlanned > 0
            ? Math.min(100, Math.round((accumulated.periods_checked / totalPlanned) * 100))
            : 100;
        setProgressPct(pct);
        setSyncResult({ ...accumulated });

        const rem = r.remaining_periods ?? 0;
        if (rem <= 0 || !r.next_after_ym || r.next_after_ym === afterYm) {
          break;
        }
        afterYm = r.next_after_ym;
        setProgressText(
          `已完成 ${accumulated.periods_checked}/${totalPlanned} 个期间（进度至 ${afterYm}），继续拉取剩余 ${rem} 个期间...`,
        );
      }

      const stoppedEarly = stopRef.current && (accumulated.remaining_periods ?? 0) > 0;
      setProgressText(
        stoppedEarly
          ? `已手动停止：已拉取 ${accumulated.periods_checked} 个期间，剩余 ${accumulated.remaining_periods} 个期间可稍后继续`
          : "",
      );
      if (!stoppedEarly) {
        setProgressPct(100);
      }
      const scopeText =
        mode === "incremental"
          ? `增量补齐 + 近 ${recheckMonths} 期复查`
          : mode === "all"
            ? forceAll
              ? "全部历史期间全量拉取"
              : "全部期间智能补齐"
            : `范围 ${buildRangeScopeLabel()}`;
      const dirText = syncBoth ? "进销项" : dirLabel;
      onNotify(
        `柠檬云${dirText}取票${stoppedEarly ? "已停止" : "完成"}（${scopeText}）：新增 ${accumulated.imported_count} 张，重复跳过 ${accumulated.duplicate_count} 张，待核对 ${accumulated.mismatch_count + accumulated.review_count} 张`,
      );
      onDone();
      void apiFetch<SyncHistoryRow[]>(base + "/invoice-sync-history?entity_id=" + entity + "&limit=5")
        .then((hist) => setHistory(hist))
        .catch(() => {});
    } catch (e) {
      setError(e instanceof Error ? e.message : "同步失败，请稍后重试");
      if (accumulated.periods_checked > 0) {
        setSyncResult({ ...accumulated });
        onDone();
      }
    } finally {
      setBusy(false);
    }
  }

  async function readSingle() {
    if (!entity || period === undefined) return;
    setBusy(true);
    setError("");
    setPreview(undefined);
    try {
      const q = new URLSearchParams({ entity_id: String(entity), period_id: String(period), direction });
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
    if (!entity || period === undefined || !preview) return;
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
              entity_id: entity,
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

  const primaryButton =
    mode === "single" ? (
      <Button type="primary" loading={busy} disabled={!selected.length || !preview} onClick={() => void confirmSingle()}>
        确认同步 {selected.length} 张
      </Button>
    ) : (
      <Button type="primary" loading={busy} disabled={!rangeValid} onClick={() => void runBatchSync()}>
        {mode === "incremental"
          ? `增量拉取${syncBoth ? "进销项" : dirLabel}`
          : mode === "all"
            ? `一键全部拉取${syncBoth ? "进销项" : dirLabel}`
            : `按所选范围拉取${syncBoth ? "进销项" : dirLabel}`}
      </Button>
    );

  return (
    <>
      <Button onClick={start}>柠檬云一键取票</Button>
      <Modal
        open={open}
        title={direction === "input" ? "柠檬云进项取票" : "柠檬云销项取票"}
        width={920}
        onCancel={() => !busy && setOpen(false)}
        footer={
          <Space>
            {busy && mode !== "single" && (
              <Button danger onClick={() => { stopRef.current = true; }}>
                停止后续批次
              </Button>
            )}
            <Button disabled={busy} onClick={() => setOpen(false)}>
              {syncResult ? "完成关闭" : "取消"}
            </Button>
            {primaryButton}
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={
            lastSync
              ? `系统每日 06:00 自动增量拉取最新进销项发票（严格只读柠檬云，自动去重）。上次同步：${lastSync.created_at?.slice(0, 16).replace("T", " ") ?? "—"} · ${lastSync.period_ym}（${lastSyncLabel}）`
              : "支持增量拉取、一键全部拉取、按日期/月份范围拉取及单月逐张核对（严格只读柠檬云，所有已入库发票自动去重）。"
          }
        />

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
              <span>自动补齐未同步历史期间，并复查最新</span>
              <Select
                style={{ width: 135 }}
                disabled={busy}
                value={recheckMonths}
                onChange={setRecheckMonths}
                options={[
                  { value: 1, label: "最新 1 个期间" },
                  { value: 2, label: "最新 2 个期间" },
                  { value: 3, label: "最新 3 个期间" },
                  { value: 6, label: "最新 6 个期间" },
                ]}
              />
              <Checkbox disabled={busy} checked={syncBoth} onChange={(e) => setSyncBoth(e.target.checked)}>
                同时拉取进项与销项
              </Checkbox>
            </Space>
            <div className="muted" style={{ fontSize: 12 }}>
              说明：自动跳过已完成整月同步的历史期间，补齐所有未同步/仅部分日期同步的期间，并重新核查最新 {recheckMonths} 期新票；每批 4 个期间分段执行，不超时、自动去重。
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
                checked={!forceAll}
                onChange={(e) => setForceAll(!e.target.checked)}
              >
                跳过已完整同步过的历史月份（加速补漏）
              </Checkbox>
            </Space>
            <div className="muted" style={{ fontSize: 12 }}>
              说明：从云端最早会计期间到最新期间，按每批 4 个期间自动连续拉取全部发票，不会超时，随时可点「停止后续批次」。默认全量逐月核对并入库新票，已存在发票严格自动去重。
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
                ? "说明：精确筛选所选开票日期区间内的发票入库（可单边留空表示不限起止）。若所选日期未覆盖整月，该月记为「范围已同步」，不影响后续增量拉取补齐该月其余日期。"
                : "说明：按所选起止会计月份分段拉取整月发票（每批 4 个期间，可跨多年连续拉取不超时），自动跳过重复发票。"}
            </div>
          </Space>
        )}

        {mode === "single" && (
          <Space wrap style={{ marginBottom: 12 }}>
            <Select
              style={{ width: 200 }}
              loading={periodsLoading}
              disabled={busy || periodsLoading}
              placeholder={periodsLoading ? "正在读取云端期间..." : "选择云端会计期间"}
              value={period}
              onChange={(v) => {
                setPeriod(v);
                setPreview(undefined);
                setSelected([]);
              }}
              options={[...periods]
                .reverse()
                .map((p) => ({ value: p.id, label: p.year + "-" + String(p.month).padStart(2, "0") }))}
            />
            <Button loading={busy} disabled={period === undefined || periodsLoading} onClick={() => void readSingle()}>
              读取并查重
            </Button>
          </Space>
        )}

        {busy && mode !== "single" && (
          <div style={{ marginBottom: 10 }}>
            <Progress percent={progressPct} status="active" size="small" />
            {progressText && <div className="muted" style={{ fontSize: 12 }}>{progressText}</div>}
          </div>
        )}

        {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 10 }} />}

        {syncResult && mode !== "single" && (
          <div style={{ marginTop: 8 }}>
            <Alert
              type={syncResult.failed_count > 0 ? "warning" : "success"}
              showIcon
              style={{ marginBottom: 8 }}
              message={`同步进度（云端共 ${syncResult.total_cloud_periods ?? "—"} 期，最新期间：${syncResult.latest_cloud_period_ym ?? "—"}）：已检查 ${syncResult.periods_checked} 个期间，新增 ${syncResult.imported_count} 张，重复跳过 ${syncResult.duplicate_count} 张，待人工核对 ${syncResult.mismatch_count + syncResult.review_count} 张，失败 ${syncResult.failed_count} 张${syncResult.remaining_periods ? `（尚余 ${syncResult.remaining_periods} 期）` : ""}`}
            />
            {syncResult.details && syncResult.details.length > 0 && (
              <Table<SyncDetailRow>
                size="small"
                rowKey={(r, i) => `${r.period_id}-${r.direction}-${i}`}
                pagination={{ pageSize: 8, hideOnSinglePage: true }}
                dataSource={[...syncResult.details].reverse()}
                columns={[
                  { title: "期间", dataIndex: "period_ym", width: 95 },
                  { title: "方向", width: 70, render: (_, r) => (r.direction === "input" ? "进项" : "销项") },
                  { title: "范围内票数", dataIndex: "cloud_total", align: "right", width: 95 },
                  { title: "新增", dataIndex: "imported", align: "right", width: 75 },
                  { title: "重复跳过", dataIndex: "duplicate", align: "right", width: 85 },
                  {
                    title: "待核对",
                    align: "right",
                    width: 80,
                    render: (_, r) => (r.mismatch ?? 0) + (r.review ?? 0),
                  },
                  {
                    title: "状态",
                    render: (_, r) => {
                      if (r.error) {
                        return <Tag color="red">{r.error}</Tag>;
                      }
                      const meta = SYNC_STATUS_META[r.status];
                      return <Tag color={meta?.color ?? "orange"}>{meta?.label ?? r.status}</Tag>;
                    },
                  },
                ]}
              />
            )}
          </div>
        )}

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
