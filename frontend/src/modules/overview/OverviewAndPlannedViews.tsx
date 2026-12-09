import {
  ArrowRightOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  DatabaseOutlined,
  FileProtectOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { useEffect, useState } from "react";
import type { NavItem } from "../../app/navigation";
import { l1Api, type HealthResponse, type RoadmapStage, type SummaryCounts } from "../../shared/api/l1";

export function CockpitPage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [summary, setSummary] = useState<SummaryCounts | null>(null);
  const [stages, setStages] = useState<RoadmapStage[]>([]);

  useEffect(() => {
    void Promise.all([l1Api.health(), l1Api.summary(), l1Api.roadmap()]).then(([h, s, r]) => {
      setHealth(h);
      setSummary(s);
      setStages(r.stages);
    });
  }, []);

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">Work-OS 2.0 经营驾驶舱</h1>
            <span className="pill pill-success">
              <span className="pill-dot" />
              阶段 1 (L1 系统底座) 实时运行中 · 干净空库起账
            </span>
          </div>
          <p className="wos-page-subtitle">
            真实 PostgreSQL ({health?.alembic_revision ?? "..."}) · 存储后端 {health?.storage_backend ?? "..."} · 0 条旧库历史表、0 条模拟交易数据
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => onNavigate("/foundation/master-data")}>
            <DatabaseOutlined /> 配置主体与客商
          </button>
          <button className="btn btn-primary" onClick={() => onNavigate("/evidence/imports")}>
            <CloudUploadOutlined /> 进入六段式导入管道
          </button>
        </div>
      </div>

      <div className="kpi-grid-4">
        <div className="card kpi-card clickable" onClick={() => onNavigate("/foundation/master-data")}>
          <div className="kpi-top">
            <span>经营主体 / 往来客商</span>
            <span className="pill pill-info">L1 主数据</span>
          </div>
          <div className="kpi-value">
            {summary ? `${summary.entities} / ${summary.parties}` : "—"}
          </div>
          <div className="kpi-foot">
            <span>业务线 {summary?.business_lines ?? 4} 条 · 点击建档</span>
            <ArrowRightOutlined />
          </div>
        </div>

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

        <div className="card kpi-card clickable" onClick={() => onNavigate("/evidence/imports")}>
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

        <div className="card kpi-card clickable" onClick={() => onNavigate("/foundation/rbac")}>
          <div className="kpi-top">
            <span>不可篡改审计日志</span>
            <span className="pill pill-success">DB 触发器锁</span>
          </div>
          <div className="kpi-value">{summary ? summary.audit_logs : "—"}</div>
          <div className="kpi-foot">
            <span>具名账号 {summary?.users ?? 5} 名 · 严禁删改</span>
            <ArrowRightOutlined />
          </div>
        </div>
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">
            <SafetyCertificateOutlined style={{ color: "#10b981" }} />
            Work-OS 2.0 分阶段实施与验收路线（0～8）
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
              {stages.map((s) => (
                <tr key={s.stage}>
                  <td className="mono cell-primary">Stage {s.stage}</td>
                  <td>
                    <span className="pill pill-neutral">{s.layer}</span>
                  </td>
                  <td className="cell-primary">{s.title}</td>
                  <td style={{ color: "var(--text-secondary)" }}>{s.acceptance}</td>
                  <td>
                    {s.status === "done" ? (
                      <span className="pill pill-success">
                        <CheckCircleOutlined /> 已验收
                      </span>
                    ) : s.status === "active" ? (
                      <span className="pill pill-info">
                        <span className="pill-dot" /> 阶段 1 已建成验收中
                      </span>
                    ) : (
                      <span className="pill pill-neutral">待后续阶段启用</span>
                    )}
                  </td>
                </tr>
              ))}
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
  "/coffee/inventory": "阶段 4（L4 咖啡采购入库与 FIFO 批次）",
  "/coffee/purchase/finished": "阶段 4（L4 采购正品与运费分摊）",
  "/coffee/purchase/consumable": "阶段 4（L4 采购耗材与到货入库）",
  "/coffee/items": "阶段 4（L4 货品档案：成品 / 耗材 / 仓库主档）",
  "/coffee/recipes": "阶段 4（L4 预包装配方：成品入库耗材扣减）",
  "/coffee/sales": "阶段 5（L4 31 列销售明细账与 FIFO 结转）",
  "/projects/exhibitions": "阶段 6（L5 展会预算与执行）",
  "/projects/samples": "阶段 6（L5 展会样品盘点耗用）",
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
          <button className="btn btn-primary" onClick={() => onNavigate("/evidence/imports")}>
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
