import { useQuery } from "@tanstack/react-query";
import { Outlet, useLocation, useNavigate } from "react-router-dom";

import { findActiveNavGroup, NAV_GROUPS } from "@/app/navigation";
import { systemApi } from "@/shared/api/client";
import { BrandMarkIcon } from "@/shared/components/Icons";

export function LayoutShell() {
  const location = useLocation();
  const navigate = useNavigate();

  const activeGroup = findActiveNavGroup(location.pathname);

  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: systemApi.getHealth,
    refetchInterval: 30_000,
  });

  const health = healthQuery.data;

  return (
    <div className="wb-shell">
      <header className="wb-topbar">
        <div className="wb-brand" onClick={() => navigate("/")}>
          <BrandMarkIcon />
          <span className="wb-brand-name">Work-OS</span>
          <span className="wb-brand-ver">2.0</span>
        </div>

        <nav className="wb-top-nav" aria-label="一级菜单">
          {NAV_GROUPS.map((group) => (
            <button
              key={group.key}
              type="button"
              className={`wb-top-tab${activeGroup.key === group.key ? " is-active" : ""}`}
              onClick={() => navigate(group.defaultPath)}
            >
              {group.icon}
              <span>{group.label}</span>
            </button>
          ))}
        </nav>

        <div className="wb-top-right">
          <div className="wb-top-status">
            <span className={`wb-dot ${health?.db_ok ? "ok" : "err"}`} />
            <span>
              {health
                ? `PG · ${health.base_currency} · :${health.app_port}`
                : "PG · ..."}
            </span>
          </div>
        </div>
      </header>

      <div className="wb-body">
        <aside className="wb-sidebar" aria-label="二级菜单">
          {activeGroup.sections.map((section, idx) => (
            <div key={section.groupLabel ?? `sec-${idx}`} className="wb-side-group">
              {section.groupLabel ? (
                <div className="wb-side-group-title">{section.groupLabel}</div>
              ) : null}
              {section.items.map((item) => (
                <button
                  key={item.path}
                  type="button"
                  className={`wb-side-item${location.pathname === item.path ? " is-active" : ""}`}
                  onClick={() => navigate(item.path)}
                >
                  {item.icon}
                  <span>{item.label}</span>
                </button>
              ))}
            </div>
          ))}
        </aside>

        <main className="wb-main">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
