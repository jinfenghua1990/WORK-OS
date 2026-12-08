import { useQuery } from "@tanstack/react-query";

import { systemApi } from "@/shared/api/client";
import { RefreshIcon } from "@/shared/components/Icons";

const STATUS_LABEL: Record<string, string> = {
  done: "已验收",
  active: "进行中",
  planned: "待开发",
};

export function SystemStatusPage() {
  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: systemApi.getHealth,
  });

  const roadmapQuery = useQuery({
    queryKey: ["system-roadmap"],
    queryFn: systemApi.getRoadmap,
  });

  const health = healthQuery.data;
  const stages = roadmapQuery.data?.stages ?? [];

  const handleRefresh = () => {
    void healthQuery.refetch();
    void roadmapQuery.refetch();
  };

  return (
    <>
      <div className="wb-page-header">
        <div className="wb-page-header-left">
          <span className="wb-page-title">运行状态</span>
          <span className="wb-code-badge">Core · S0</span>
        </div>
        <button
          type="button"
          className="wb-btn"
          onClick={handleRefresh}
          disabled={healthQuery.isFetching || roadmapQuery.isFetching}
        >
          <RefreshIcon />
          <span>刷新</span>
        </button>
      </div>

      {healthQuery.isError ? (
        <div className="wb-error-inline">
          {(healthQuery.error as Error).message}
        </div>
      ) : null}

      <div className="wb-kpi-grid">
        <div className="wb-kpi-card">
          <span className="wb-kpi-label">数据库</span>
          <div className="wb-kpi-bottom">
            <span className="wb-kpi-value">
              <span className={`wb-dot ${health?.db_ok ? "ok" : "err"}`} />
              {health ? (health.db_ok ? "PostgreSQL" : "异常") : "-"}
            </span>
            <span className="wb-kpi-sub">
              {health?.alembic_revision ? health.alembic_revision.slice(0, 4) + " 基线" : "-"}
            </span>
          </div>
        </div>

        <div className="wb-kpi-card">
          <span className="wb-kpi-label">对象存储</span>
          <div className="wb-kpi-bottom">
            <span className="wb-kpi-value">
              {health?.storage_backend === "r2"
                ? "Cloudflare R2"
                : health?.storage_backend === "local"
                  ? "Local"
                  : "-"}
            </span>
            <span className="wb-kpi-sub">R2 就绪</span>
          </div>
        </div>

        <div className="wb-kpi-card">
          <span className="wb-kpi-label">本位币</span>
          <div className="wb-kpi-bottom">
            <span className="wb-kpi-value">{health?.base_currency ?? "-"}</span>
            <span className="wb-kpi-sub">Decimal</span>
          </div>
        </div>

        <div className="wb-kpi-card">
          <span className="wb-kpi-label">服务端口</span>
          <div className="wb-kpi-bottom">
            <span className="wb-kpi-value">
              {health ? `:${health.app_port}` : "-"}
            </span>
            <span className="wb-kpi-sub">{health?.app_version ?? "-"}</span>
          </div>
        </div>
      </div>

      <div className="wb-panel">
        <div className="wb-table-wrap">
          <table className="wb-table">
            <thead>
              <tr>
                <th style={{ width: 76 }}>阶段</th>
                <th style={{ width: 84 }}>层级</th>
                <th style={{ width: 200 }}>模块</th>
                <th>验收</th>
                <th style={{ width: 108 }}>状态</th>
              </tr>
            </thead>
            <tbody>
              {stages.length === 0 ? (
                <tr className="wb-empty-row">
                  <td colSpan={5} className="wb-empty-cell">
                    {roadmapQuery.isLoading ? "加载中..." : "暂无数据"}
                  </td>
                </tr>
              ) : (
                stages.map((row) => (
                  <tr key={row.stage}>
                    <td>
                      <span className="wb-stage-tag">S{row.stage}</span>
                    </td>
                    <td className="wb-mono-muted">{row.layer}</td>
                    <td>{row.title}</td>
                    <td>{row.acceptance}</td>
                    <td>
                      <span className={`wb-status-pill ${row.status}`}>
                        {STATUS_LABEL[row.status] ?? row.status}
                      </span>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}
