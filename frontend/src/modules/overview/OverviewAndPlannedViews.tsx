import {
  ArrowRightOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  FileProtectOutlined,
  MonitorOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { useCallback, useEffect, useState } from "react";
import type { NavItem } from "../../app/navigation";
import { DatabaseCapacityPanel } from "./DatabaseCapacity";
import {
  l1Api,
  type HealthResponse,
  type RoadmapStage,
  type SummaryCounts,
  type SystemMonitorResponse,
} from "../../shared/api/l1";

function formatUptime(seconds: number): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  if (h > 0) return `${h}h ${m}m`;
  if (m > 0) return `${m}m ${s}s`;
  return `${s}s`;
}

export function CockpitPage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [summary, setSummary] = useState<SummaryCounts | null>(null);
  const [stages, setStages] = useState<RoadmapStage[]>([]);
  const [monitor, setMonitor] = useState<SystemMonitorResponse | null>(null);
  const [monitorRefreshing, setMonitorRefreshing] = useState(false);

  const [dataError, setDataError] = useState(false);
  const [monitorError, setMonitorError] = useState(false);

  const loadMonitor = useCallback(async () => {
    setMonitorRefreshing(true);
    try {
      const m = await l1Api.monitor();
      setMonitor(m);
      setMonitorError(false);
    } catch {
      setMonitorError(true);
    } finally {
      setMonitorRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const reportError = () => setDataError(true);
    void l1Api.health().then(setHealth, reportError);
    void l1Api.summary().then(setSummary, reportError);
    void l1Api.roadmap().then(r => setStages(r.stages), reportError);
    void loadMonitor();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void loadMonitor();
    }, 30000);
    const onVisible = () => {
      if (document.visibilityState === "visible") void loadMonitor();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [loadMonitor]);

  const runtime = monitor?.runtime;
  const env = runtime?.environment ?? health?.app_env;
  const environment = env === "production" ? "正式环境" : env === "test" ? "测试环境" : env === "development" ? "开发环境" : "尚未确认";
  const storage = runtime?.storage ?? (health?.storage_backend === "r2" ? "Cloudflare R2" : health?.storage_backend === "local" ? "本地文件系统" : "尚未确认");
  const runtimeFields = [
    ["运行环境", environment],
    ["对象存储", [storage, runtime?.storage_protocol].filter(Boolean).join(" · ")],
    ["数据库", [runtime?.database ?? "PostgreSQL", monitor?.db.version].filter(Boolean).join(" ")],
    ["数据库结构版本", monitor?.alembic_revision ?? health?.alembic_revision ?? "尚未确认"],
    ["运行服务器", runtime ? [runtime.server, runtime.service, runtime.region].filter(Boolean).join(" · ") : "尚未确认"],
    ["运行框架版本", runtime?.runtime ?? "尚未确认"],
    ["应用版本", runtime?.release ? `Git ${runtime.release.slice(0, 12)}` : health?.app_version ?? "尚未确认"],
    ...(runtime?.revision ? [["部署修订", runtime.revision]] : []),
  ];
  const slowest = monitor?.latency?.slowest?.[0];

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">work-os 经营驾驶舱</h1>
            <span className="pill pill-success">
              <span className="pill-dot" />
              {health?.db_ok ? "数据库已连接" : "数据库状态未确认"}
            </span>
          </div>
          <p className="wos-page-subtitle">
            {environment} · {runtime?.database ?? "PostgreSQL"} · {storage}
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn btn-primary" onClick={() => onNavigate("/evidence/files")}>
            <CloudUploadOutlined /> 进入六段式导入管道
          </button>
        </div>
      </div>

      {dataError && <p role="alert">部分数据获取失败，请刷新页面重试。</p>}
      <div className="kpi-grid-4">
        <div className="card kpi-card clickable" onClick={() => onNavigate("/evidence/files")}>
          <div className="kpi-top">
            <span>不可变原件归档数</span>
            <span className="pill pill-success">SHA-256</span>
          </div>
          <div className="kpi-value">{summary ? summary.evidence_files : "—"}</div>
          <div className="kpi-foot">
            <span>支持本地镜像与 Cloudflare R2 零改切换</span>
            <ArrowRightOutlined />
          </div>
        </div>

        <div className="card kpi-card clickable" onClick={() => onNavigate("/evidence/files")}>
          <div className="kpi-top">
            <span>六段式导入批次</span>
            <span className="pill pill-info">人工确认门禁</span>
          </div>
          <div className="kpi-value">{summary ? summary.import_batches : "—"}</div>
          <div className="kpi-foot">
            <span>兼容桌面\数据标准 CSV / XLSX 实测</span>
            <ArrowRightOutlined />
          </div>
        </div>

        <div className="card kpi-card clickable" onClick={() => onNavigate("/foundation/audit")}>
          <div className="kpi-top">
            <span>不可篡改审计日志</span>
            <span className="pill pill-success">DB 触发器锁</span>
          </div>
          <div className="kpi-value">{summary ? summary.audit_logs : "—"}</div>
          <div className="kpi-foot">
            <span>具名账号 {summary?.users ?? "—"} 名 · 严禁删改</span>
            <ArrowRightOutlined />
          </div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">
            <MonitorOutlined style={{ color: "#2563eb" }} />
            系统运行监控状态
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <span className={`pill ${!monitorError && monitor?.status === "ok" ? "pill-success" : "pill-warning"}`}>
              <span className="pill-dot" />
              {monitorError ? "监控更新失败" : monitor ? (monitor.status === "ok" ? "服务在线" : "服务降级") : "检测中"}
            </span>
            <button className="btn" onClick={() => void loadMonitor()} disabled={monitorRefreshing}>
              <ReloadOutlined spin={monitorRefreshing} /> 刷新监控
            </button>
          </div>
        </div>
        <dl style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(min(230px, 100%), 1fr))", gap: 12, padding: "4px 16px 12px", margin: 0 }}>
          {runtimeFields.map(([label, value]) => (
            <div key={label}>
              <dt style={{ color: "var(--text-muted)" }}>{label}</dt>
              <dd style={{ margin: "3px 0 0", fontWeight: 600, overflowWrap: "anywhere" }}>{value}</dd>
            </div>
          ))}
        </dl>
        <DatabaseCapacityPanel report={monitor?.capacity} stale={monitorError} />
        <div className="kpi-grid-4">
          <div className="card kpi-card">
            <div className="kpi-top">
              <span>API 服务 ({monitor?.app_port ?? "—"})</span>
              <span className="pill pill-info">PID {monitor?.pid ?? "—"}</span>
            </div>
            <div className="kpi-value">{monitor ? formatUptime(monitor.uptime_seconds) : "—"}</div>
            <div className="kpi-foot">
              <span>运行时长 · {monitor ? `端口 ${monitor.app_port} 监听中` : "端口未确认"}</span>
            </div>
          </div>

          <div className="card kpi-card">
            <div className="kpi-top">
              <span>PostgreSQL 数据库</span>
              <span className={`pill ${monitor?.db.ok ? "pill-success" : "pill-danger"}`}>
                {monitor ? (monitor.db.ok ? `${monitor.db.latency_ms} ms` : "异常") : "—"}
              </span>
            </div>
            <div className="kpi-value">{monitor ? monitor.db.size : "—"}</div>
            <div className="kpi-foot">
              <span>
                连接 {monitor ? `${monitor.db.connections_active} 活跃 / ${monitor.db.connections_idle} 空闲` : "—"}
              </span>
            </div>
          </div>

          <div className="card kpi-card">
            <div className="kpi-top">
              <span>磁盘空间 ({monitor?.disk.drive ?? "—"})</span>
              <span
                className={`pill ${
                  monitor && monitor.disk.used_pct >= 95
                    ? "pill-danger"
                    : monitor && monitor.disk.used_pct >= 85
                      ? "pill-warning"
                      : "pill-success"
                }`}
              >
                {monitor ? `已用 ${monitor.disk.used_pct}%` : "—"}
              </span>
            </div>
            <div className="kpi-value">{monitor ? `${monitor.disk.free_gb} GB` : "—"}</div>
            <div className="kpi-foot">
              <span>剩余可用 · 总容量 {monitor ? `${monitor.disk.total_gb} GB` : "—"}</span>
            </div>
          </div>

          <div className="card kpi-card">
            <div className="kpi-top">
              <span>业务队列健康</span>
              <span
                className={`pill ${
                  monitor && monitor.operations.import_batches_attention > 0 ? "pill-warning" : "pill-success"
                }`}
              >
                {monitor ? `待处理 ${monitor.operations.import_batches_attention}` : "—"}
              </span>
            </div>
            <div className="kpi-value">{monitor ? monitor.operations.pending_approvals : "—"}</div>
            <div className="kpi-foot">
              <span>
                待审批数 · 最近审计{" "}
                {monitor?.operations.latest_audit_at
                  ? new Date(monitor.operations.latest_audit_at).toLocaleTimeString("zh-CN", { hour12: false })
                  : "—"}
              </span>
            </div>
          </div>
        </div>
        {monitor && (
          <div className="kpi-grid-4" style={{ marginTop: 12 }}>
            <div className="card kpi-card">
              <div className="kpi-top">
                <span>本地队列服务</span>
                <span
                  className={`pill ${
                    monitor.queues &&
                    monitor.queues.services.length > 0 &&
                    monitor.queues.services.every((service) => service.listening)
                      ? "pill-success"
                      : "pill-warning"
                  }`}
                >
                  {monitor.queues
                    ? `${monitor.queues.services.filter((s) => s.listening).length}/${monitor.queues.services.length} 队列在线`
                    : "未检测"}
                </span>
              </div>
              <div className="kpi-value">{monitor.queues ? monitor.queues.backlog : "—"}</div>
              <div className="kpi-foot">
                <span>积压（排队+处理中）· 异常 {monitor.queues ? monitor.queues.errors : "—"}</span>
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", display: "flex", gap: 10, flexWrap: "wrap" }}>
                {(monitor.queues?.services ?? []).map((service) => (
                  <span key={service.key} title={service.mode === "embedded" ? "由 8086 主服务处理" : `独立服务端口 ${service.port}`}>
                    {service.label} {service.listening ? "在线" : "离线"} {service.pending}
                  </span>
                ))}
              </div>
            </div>

            <div className="card kpi-card">
              <div className="kpi-top">
                <span>数据库连接池</span>
                <span
                  className={`pill ${
                    monitor.db_pool && monitor.db_pool.capacity > 0 &&
                    monitor.db_pool.checked_out >= monitor.db_pool.capacity
                      ? "pill-warning"
                      : "pill-success"
                  }`}
                >
                  {monitor.db_pool ? `${monitor.db_pool.checked_out}/${monitor.db_pool.capacity} 借出` : "未检测"}
                </span>
              </div>
              <div className="kpi-value">
                {monitor.db_pool ? `${monitor.db_pool.size} + ${monitor.db_pool.max_overflow}` : "—"}
              </div>
              <div className="kpi-foot">
                <span>
                  池 + 溢出上限
                  {monitor.db_pool
                    ? ` · 预检${monitor.db_pool.pre_ping ? "开" : "关"} · 回收 ${monitor.db_pool.recycle_seconds}s`
                    : "—"}
                </span>
              </div>
            </div>

            <div className="card kpi-card">
              <div className="kpi-top">
                <span>接口延迟（近 {monitor.latency?.samples ?? 0} 次）</span>
                <span className="pill pill-info">P95</span>
              </div>
              <div className="kpi-value">
                {monitor.latency?.p95_ms != null ? `${Math.round(monitor.latency.p95_ms)} ms` : "—"}
              </div>
              <div className="kpi-foot">
                <span>
                  P50 {monitor.latency?.p50_ms != null ? `${Math.round(monitor.latency.p50_ms)} ms` : "—"}
                  {" · "}最大{" "}
                  {monitor.latency?.max_ms != null ? `${Math.round(monitor.latency.max_ms)} ms` : "—"}
                </span>
              </div>
            </div>

            <div className="card kpi-card">
              <div className="kpi-top">
                <span>最慢接口</span>
                <span className="pill pill-warning">{slowest ? "P95" : "—"}</span>
              </div>
              <div className="kpi-value">{slowest ? `${Math.round(slowest.p95_ms)} ms` : "—"}</div>
              <div className="kpi-foot">
                <span
                  title={slowest?.route}
                  style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "100%" }}
                >
                  {slowest ? slowest.route : "暂无样本"}
                </span>
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">
            <SafetyCertificateOutlined style={{ color: "#10b981" }} />
            work-os 分阶段实施与验收路线（0～8）
          </div>
          <span className="pill pill-info">逐阶段验收门禁</span>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>阶段</th>
                <th>架构层级</th>
                <th>核心交付内容</th>
                <th>独立验收门禁</th>
                <th>当前状态</th>
              </tr>
            </thead>
            <tbody>
              {stages.map((s) => {
                const stagePath: Record<number, string> = {
                  0: "/foundation/storage-architecture",
                  1: "/evidence/files",
                  2: "/ledger/journals",
                  3: "/treasury/bank",
                  4: "/coffee/sales",
                  5: "/projects/exhibitions",
                  6: "/yct/accounting?tab=monthly-bookkeep",
                  7: "/yct/accounting?tab=books&book=statements",
                  8: "/lemon/invoice",
                };
                const target = stagePath[s.stage] ?? "/";
                return (
                  <tr
                    key={s.stage}
                    style={{ cursor: "pointer" }}
                    onClick={() => onNavigate(target)}
                    title={`点击进入 Stage ${s.stage} 对应功能模块`}
                  >
                    <td className="mono cell-primary">Stage {s.stage}</td>
                    <td>
                      <span className="pill pill-neutral">{s.layer}</span>
                    </td>
                    <td className="cell-primary">{s.title}</td>
                    <td style={{ color: "var(--text-secondary)" }}>{s.acceptance}</td>
                    <td>
                      <span className="pill pill-success" style={{ marginRight: 8 }}>
                        <CheckCircleOutlined /> 已就绪可打开
                      </span>
                      <span style={{ color: "var(--brand-primary)", fontSize: 12 }}>进入 →</span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

const PATH_STAGE_MAP: Record<string, string> = {
  "/ledger/approvals": "阶段 2（L2 财务核算引擎）",
  "/ledger/journals": "阶段 2（L2 财务核算引擎）",
  "/ledger/subledger": "阶段 2（L2 财务核算引擎）",
  "/ledger/accounts": "阶段 2（L2 财务核算引擎）",
  "/treasury/bank": "阶段 3（L3 银行、发票、见票报销与 13% 未开票总池）",
  "/treasury/invoices-in": "阶段 3（L3 进项发票池）",
  "/treasury/invoices-out": "阶段 3（L3 销项开票台账 · 自动提取订单号）",
  "/treasury/expenses": "阶段 3（L3 费用归集与分摊）",
  "/treasury/advances": "阶段 3（L3 见票报销 · 无票禁建）",
  "/treasury/tax-recon": "阶段 3（L3 13% 一般纳税人总池未开票滚存）",
  "/coffee/purchase/finished": "阶段 4（L4 采购正品与运费分摊）",
  "/coffee/purchase/consumable": "阶段 4（L4 采购耗材与到货入库）",
  "/coffee/items": "阶段 4（L4 货品档案：成品 / 耗材 / 仓库主档）",
  "/coffee/sales": "阶段 5（L4 31 列销售明细账与 出库成本结转）",
  "/projects/exhibitions": "阶段 6（L5 会务预算与执行）",
  "/projects/alsvid": "阶段 7（L5 ALSVID 幂等 API 契约对接）",
  "/external/boundaries": "阶段 7（L5 外部系统隔离边界）",
};

export function PlannedStagePage({
  navItem,
  onNavigate,
}: {
  navItem: NavItem;
  onNavigate: (path: string) => void;
}) {
  const targetStage = PATH_STAGE_MAP[navItem.path] ?? "阶段 8（L6 经营分析与三大报表）";

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">{navItem.label}</h1>
            <span className="pill pill-info">{targetStage}</span>
          </div>
          <p className="wos-page-subtitle">{navItem.subtitle}</p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => onNavigate("/evidence/files")}>
            <FileProtectOutlined /> 前往原件中心
          </button>
          <button className="btn btn-primary" onClick={() => onNavigate("/evidence/files")}>
            <CloudUploadOutlined /> 前往六段式导入
          </button>
        </div>
      </div>

      <div className="card" style={{ padding: 28 }}>
        <div style={{ fontSize: 15, fontWeight: 700, marginBottom: 8 }}>
          该模块严格按「逐阶段验收、干净空库起步」原则规划于 {targetStage} 开放真实记账
        </div>
        <p style={{ margin: 0, color: "var(--text-secondary)", lineHeight: 1.7 }}>
          当前已完成 <strong>阶段 1（L1 系统底座）</strong>：具名登录认证、RBAC 角色拦截、只追加不可变审计日志、主体/客商/精度字典、R2 原件中心（SHA-256 去重）及六段式人工确认导入管道。你可以先在「财务原始凭证」和「系统」中录入真实主体与导入真实原始文件，待阶段 1 验收通过后立即进入阶段 2（L2 总账核算引擎）。
        </p>
      </div>
    </div>
  );
}
