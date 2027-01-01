import { useEffect, useState } from "react";
import { l1Api, type CapacityLevel, type DatabaseCapacity, type DatabaseCapacityReport, type CapacityTrend, type CapacityTrendReport } from "../../shared/api/l1";

const levels: Record<CapacityLevel, { label: string; pill: string; color: string; rank: number }> = {
  normal: { label: "正常", pill: "pill-success", color: "#16a34a", rank: 0 },
  notice: { label: "容量提醒", pill: "pill-info", color: "#2563eb", rank: 1 },
  warning: { label: "容量预警", pill: "pill-warning", color: "#d97706", rank: 2 },
  critical: { label: "紧急告警", pill: "pill-danger", color: "#dc2626", rank: 4 },
  unknown: { label: "测量失败", pill: "pill-warning", color: "#64748b", rank: 3 },
  not_configured: { label: "尚未配置", pill: "pill-neutral", color: "#64748b", rank: 0 },
};

const mb = (bytes: number | null) => bytes === null ? "—" : `${(bytes / 1_000_000).toFixed(2)} MB`;

function Trend({ trend }: { trend?: CapacityTrend | null }) {
  if (!trend) return null;
  const label = trend.status === "estimated" ? `日均增长约 ${mb(trend.growth_bytes_per_day)} · 预计 ${trend.days_to_budget} 天达到预算` :
    trend.status === "at_capacity" ? "容量记录已达到预算" :
    trend.status === "not_growing" ? "近期未见持续增长，无法估计用尽时间" :
    trend.status === "stale" ? "容量历史记录超过48小时未更新" : "积累至少7天有效容量记录后提供预测";
  return <small style={{ color: "var(--text-muted)" }}>{label} · {trend.samples} 个日样本{trend.last_observed_at ? " · " + new Date(trend.last_observed_at).toLocaleDateString("zh-CN") : ""}</small>;
}

function Gauge({ title, value, raw, trend }: { title: string; value: DatabaseCapacity; raw?: boolean; trend?: CapacityTrend | null }) {
  const status = levels[value.level];
  return (
    <div className="card kpi-card">
      <div className="kpi-top">
        <span>{title}</span><span className={`pill ${status.pill}`}>{status.label}</span>
      </div>
      <div className="kpi-value">{mb(value.used_bytes)} <span style={{ fontSize: 12, fontWeight: 400 }}> / {mb(value.budget_bytes)}</span></div>
      <progress aria-label={`${title}容量使用比例`} value={value.used_pct === null ? 0 : Math.min(100, value.used_pct)} max={100}
        style={{ width: "100%", height: 8, accentColor: status.color }} />
      <div className="kpi-foot">
        <span>使用率 {value.used_pct === null ? "未确认" : `${value.used_pct}%`} · 剩余 {mb(value.remaining_bytes)}</span>
      </div>
      {raw && <small style={{ color: "var(--text-muted)" }}>{value.configured ? (value.enabled ? "双库写入已启用" : "已配置，双库写入未启用") : "原始凭证库尚未连接"}</small>}
      {value.level === "unknown" && <small role="alert">无法读取实际容量，不表示空间充足。</small>}
      <Trend trend={trend} />
    </div>
  );
}

export function DatabaseCapacityPanel({ report, stale }: { report?: DatabaseCapacityReport; stale: boolean }) {
  const [trends, setTrends] = useState<CapacityTrendReport>();
  useEffect(() => {
    let active = true;
    let pending = false;
    const refresh = async () => {
      if (pending || document.visibilityState === "hidden") return;
      pending = true;
      try { const result = await l1Api.capacityTrend(); if (active) setTrends(result); }
      catch { if (active) setTrends(undefined); }
      finally { pending = false; }
    };
    void refresh();
    const timer = window.setInterval(() => void refresh(), 900_000);
    return () => { active = false; window.clearInterval(timer); };
  }, []);
  const dualMode = Boolean(report && (report.raw.configured || report.raw.enabled));
  const hasCapacityAlert = Boolean(
    report && (levels[report.business.level].rank > 0 || (dualMode && levels[report.raw.level].rank > 0)),
  );
  return (
    <div style={{ padding: "12px 16px" }}>
      <div className="section-card-title">{dualMode ? "双数据库容量预警" : "数据库容量预警（单库模式）"}</div>
      {stale ? <p role="alert">容量监控更新失败，以下如有数据仅为上次测量。</p> : null}
      {report ? <>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(260px,100%),1fr))", gap: 12, marginTop: 10 }}>
          <Gauge
            title={dualMode ? "01 · 业务数据库" : "01 · 主数据库（业务与原始解析行）"}
            value={report.business}
            trend={trends?.business}
          />
          {dualMode && <Gauge title="02 · 原始凭证数据库" value={report.raw} raw trend={trends?.raw} />}
        </div>
        <p style={{ margin: "10px 0 0", color: "var(--text-muted)", fontSize: 12 }}>
          测量时间 {new Date(report.checked_at).toLocaleString("zh-CN")} · 70% 提醒 / 80% 预警 / 90% 紧急告警。
          {!dualMode ? " 当前为单库模式，业务表与原始解析行共用主库，原始附件存放于对象存储。" : ""}
          容量为 PostgreSQL 实测估算，预算可配置，不等同供应商计费额度。预测基于过去30天有效日样本，并非保证。
        </p>
        {(!trends || trends.status !== "ok") && <small>容量趋势尚未读取，请确认后台采样任务。</small>}
        {hasCapacityAlert && <div role="status" style={{ marginTop: 8 }}>
          空间不足时：先检查业务库重复字段、索引及可重建缓存；原始数据按批准后的历史批次规划归档或扩容。
          保留原始凭证，不自动删除业务数据。
        </div>}
      </> : <p>容量尚未确认，请刷新监控。</p>}
    </div>
  );
}

// Owner-only shell notice. Poll only during an active browser session; no external messages.
export function DatabaseCapacityNotice({ onNavigate }: { onNavigate: () => void }) {
  const [report, setReport] = useState<DatabaseCapacityReport | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    let timer = 0;
    let inFlight = false;
    const refresh = async () => {
      if (!active || inFlight) return;
      window.clearTimeout(timer);
      if (document.visibilityState === "hidden") {
        timer = window.setTimeout(refresh, 300_000);
        return;
      }
      inFlight = true;
      try {
        const result = await l1Api.databaseCapacity();
        if (active) { setReport(result); setFailed(false); }
      } catch {
        if (active) setFailed(true);
      } finally {
        inFlight = false;
        if (active) timer = window.setTimeout(refresh, 300_000);
      }
    };
    const onVisible = () => { if (document.visibilityState === "visible") void refresh(); };
    timer = window.setTimeout(refresh, 1500);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      active = false;
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);
  if (failed) return <button type="button" className="pill pill-warning" onClick={onNavigate} title="容量数据更新失败">容量未确认</button>;
  if (!report) return null;
  const dualMode = Boolean(report.raw.configured || report.raw.enabled);
  const targets = dualMode ? [report.business, report.raw] : [report.business];
  const alerts = targets.filter(v => levels[v.level].rank > 0);
  if (!alerts.length) return null;
  const highest = alerts.reduce((a, b) => levels[a.level].rank >= levels[b.level].rank ? a : b);
  return <button type="button" className={`pill ${levels[highest.level].pill}`} onClick={onNavigate}
    title={dualMode ? "查看经营驾驶舱双数据库容量" : "查看经营驾驶舱数据库容量"}>
    {levels[highest.level].label}{dualMode ? ` · ${alerts.length} 库` : ""}
  </button>;
}
