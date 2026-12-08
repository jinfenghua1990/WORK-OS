import { useQuery } from "@tanstack/react-query";

import { systemApi } from "@/shared/api/client";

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
      <div className="wb-toolbar">
        <div className="wb-toolbar-left">
          <span className="wb-page-title">运行状态</span>
          <span className="wb-code-meta">Core · S0</span>
        </div>
        <button
          type="button"
          className="wb-btn"
          onClick={handleRefresh}
          disabled={healthQuery.isFetching || roadmapQuery.isFetching}
        >
          刷新
        </button>
      </div>

      {healthQuery.isError ? (
        <div className="wb-error-inline">
          {(healthQuery.error as Error).message}
        </div>
      ) : null}

      <div className="wb-stat-strip">
        <div className="wb-stat-cell">
          <span className="wb-stat-label">版本</span>
          <span className="wb-stat-value">{health?.app_version ?? "-"}</span>
        </div>
        <div className="wb-stat-cell">
          <span className="wb-stat-label">数据库</span>
          <span className={`wb-stat-value ${health?.db_ok ? "ok" : "err"}`}>
            {health ? (health.db_ok ? "PG OK" : "ERR") : "-"}
          </span>
        </div>
        <div className="wb-stat-cell">
          <span className="wb-stat-label">基线</span>
          <span className="wb-stat-value">{health?.alembic_revision ?? "-"}</span>
        </div>
        <div className="wb-stat-cell">
          <span className="wb-stat-label">存储</span>
          <span className="wb-stat-value">{health?.storage_backend ?? "-"}</span>
        </div>
        <div className="wb-stat-cell">
          <span className="wb-stat-label">本位币</span>
          <span className="wb-stat-value">{health?.base_currency ?? "-"}</span>
        </div>
        <div className="wb-stat-cell">
          <span className="wb-stat-label">端口</span>
          <span className="wb-stat-value">
            {health ? `:${health.app_port}` : "-"}
          </span>
        </div>
      </div>

      <div className="wb-table-wrap">
        <table className="wb-table">
          <thead>
            <tr>
              <th style={{ width: 64 }}>阶段</th>
              <th style={{ width: 80 }}>层级</th>
              <th style={{ width: 200 }}>模块</th>
              <th>验收</th>
              <th style={{ width: 96 }}>状态</th>
            </tr>
          </thead>
          <tbody>
            {stages.length === 0 ? (
              <tr className="wb-empty-row">
                <td colSpan={5}>
                  {roadmapQuery.isLoading ? "加载中..." : "暂无数据"}
                </td>
              </tr>
            ) : (
              stages.map((row) => (
                <tr key={row.stage}>
                  <td className="wb-mono">S{row.stage}</td>
                  <td className="wb-mono">{row.layer}</td>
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
    </>
  );
}
