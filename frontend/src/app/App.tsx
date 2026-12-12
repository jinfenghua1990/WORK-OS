import { CheckCircleOutlined, CloseOutlined, DownOutlined, LogoutOutlined, RightOutlined, SearchOutlined } from "@ant-design/icons";
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { BrowserRouter, Navigate, useLocation, useNavigate } from "react-router-dom";
import { ALL_NAV_ITEMS, findDomainByPath, findNavItem, NAV_DOMAINS } from "./navigation";
import { SixStageImportPage } from "../modules/evidence/EvidenceViews";
import { OriginalArchive } from "../modules/evidence/OriginalArchive";
import { AuditLogPage, DictionariesPage, MasterDataPage, RbacUsersPage } from "../modules/foundation/FoundationViews";
import { LoginView } from "../modules/foundation/LoginView";
import {
  AccountsAndPeriodsPage,
  ApprovalsAndClosePage,
  JournalsPage,
  SubledgerPage,
} from "../modules/ledger/LedgerViews";
import {
  BankTransactionsPage,
} from "../modules/treasury/BankTransactionsPage";
import {
  OperatingExpensesPage,
  PersonalAdvancesPage,
  TaxReconciliationPage,
} from "../modules/treasury/TreasuryViews";
import { ExhibitionWorkspace } from "../modules/projects/ExhibitionWorkspace";
import { MeetingCalendar } from "../modules/projects/MeetingCalendar";
import { AccountantPackPage } from "../modules/treasury/AccountantPackPage";
import { InvoiceRegisterPage } from "../modules/treasury/InvoiceRegisterPage";
import { CoffeeInventoryPage, CoffeeItemArchivePage, CoffeePackagingRecipePage, CoffeeSalesPage, CoffeeWarehouseArchivePage } from "../modules/coffee/CoffeeViews";
import { CoffeePurchaseReceiptsPage, CoffeeSimpleInventoryPage } from "../modules/coffee/DirectProcurementPages";
import { FinanceAssignmentPage, ProjectInvoiceInbox, SharedInvoicePage } from "../modules/business_bridge/BusinessBridgePages";
import { CockpitPage, PlannedStagePage } from "../modules/overview/OverviewAndPlannedViews";
import { WorkbenchPage } from "../modules/overview/WorkbenchPage";
import { l1Api, type HealthResponse, type UserProfile } from "../shared/api/l1";

function CommandPalette({
  open,
  onClose,
  onNavigate,
}: {
  open: boolean;
  onClose: () => void;
  onNavigate: (path: string) => void;
}) {
  const [query, setQuery] = useState("");
  useEffect(() => {
    if (open) setQuery("");
  }, [open]);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return ALL_NAV_ITEMS;
    return ALL_NAV_ITEMS.filter(
      (i) =>
        i.label.toLowerCase().includes(q) ||
        i.subtitle.toLowerCase().includes(q) ||
        i.domainLabel.toLowerCase().includes(q),
    );
  }, [query]);

  if (!open) return null;
  return (
    <div className="cmd-backdrop" onClick={onClose}>
      <div className="cmd-modal" onClick={(e) => e.stopPropagation()}>
        <div className="cmd-input-wrap">
          <SearchOutlined style={{ color: "var(--text-muted)", fontSize: 16 }} />
          <input
            autoFocus
            className="cmd-input"
            placeholder="快速跳转模块（原件、六段式导入、主数据、审计、币种税率...）"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "Enter" && matches[0]) {
                onNavigate(matches[0].path);
                onClose();
              }
            }}
          />
          <span className="wos-kbd" style={{ background: "#f1f5f9", color: "#475569" }}>
            ESC
          </span>
        </div>
        <div className="cmd-list">
          {matches.map((item) => (
            <button
              key={item.path}
              className="cmd-item"
              onClick={() => {
                onNavigate(item.path);
                onClose();
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <span style={{ fontSize: 15, opacity: 0.85 }}>{item.icon}</span>
                <div>
                  <div style={{ fontWeight: 600 }}>{item.label}</div>
                  <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>{item.subtitle}</div>
                </div>
              </div>
              <span className="pill pill-neutral">{item.domainLabel}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

function AuthenticatedWorkbench({
  user,
  onLogout,
}: {
  user: UserProfile;
  onLogout: () => void;
}) {
  const location = useLocation();
  const navigate = useNavigate();

  const [health, setHealth] = useState<HealthResponse | null>(null);
  useEffect(() => {
    let active = true;
    l1Api.health().then(data => { if (active) setHealth(data); }).catch(() => {
      if (active) setHealth(null);
    });
    return () => { active = false; };
  }, []);
  const environment = health?.app_env === "production" ? "正式环境" :
    health?.app_env === "development" || health?.app_env === "test" ? "测试环境" : "环境未确认";
  const [cmdOpen, setCmdOpen] = useState(false);
  const [openTabs, setOpenTabs] = useState<string[]>(["/"]);
  const [toast, setToast] = useState<string | null>(null);
  // 可折叠二级分组：key = domain:sectionTitle，缺省为展开
  const [collapsedSections, setCollapsedSections] = useState<Record<string, boolean>>({});

  const showToast = useCallback((msg: string) => setToast(msg), []);

  useEffect(() => {
    if (!toast) return;
    const t = window.setTimeout(() => setToast(null), 3600);
    return () => window.clearTimeout(t);
  }, [toast]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const currentItem = useMemo(() => findNavItem(location.pathname), [location.pathname]);
  const currentDomain = useMemo(() => findDomainByPath(location.pathname), [location.pathname]);

  useEffect(() => {
    setOpenTabs((prev) =>
      prev.includes(currentItem.path) ? prev : [...prev, currentItem.path].slice(-8),
    );
  }, [currentItem.path]);

  // 导航到折叠分组内的页面时自动展开（如标签页/搜索直达采购正品）
  useEffect(() => {
    const domain = NAV_DOMAINS.find((d) => d.sections.some((s) => s.items.some((i) => i.path === currentItem.path)));
    if (!domain) return;
    const idx = domain.sections.findIndex((s) => s.items.some((i) => i.path === currentItem.path));
    const sec = domain.sections[idx];
    if (!sec?.collapsible) return;
    const key = `${domain.key}:${sec.title ?? idx}`;
    setCollapsedSections((prev) => (prev[key] ? { ...prev, [key]: false } : prev));
  }, [currentItem.path]);

  const goPath = useCallback(
    (path: string) => {
      const cleanPath = path.split("?")[0];
      setOpenTabs((prev) => (prev.includes(cleanPath) ? prev : [...prev, cleanPath].slice(-8)));
      navigate(path);
    },
    [navigate],
  );

  useEffect(() => {
    if (location.pathname === "/coffee/procurement") {
      navigate("/coffee/purchase/finished", { replace: true });
    }
  }, [location.pathname, navigate]);

  const closeTab = (path: string) => {
    if (path === "/") return;
    setOpenTabs((prev) => {
      const next = prev.filter((p) => p !== path);
      if (location.pathname === path) {
        navigate(next[next.length - 1] || "/");
      }
      return next.length > 0 ? next : ["/"];
    });
  };

  const renderPage = () => {
    switch (currentItem.path) {
      case "/":
        return <CockpitPage onNavigate={goPath} />;
      case "/workbench":
        return <WorkbenchPage onNavigate={goPath} openTabs={openTabs} />;
      case "/foundation/master-data":
        return <MasterDataPage onNotify={showToast} />;
      case "/foundation/dictionaries":
        return <DictionariesPage onNotify={showToast} />;
      case "/foundation/rbac":
        return <Navigate to="/foundation/audit" replace />;
      case "/foundation/audit":
        return <AuditLogPage onNotify={showToast} />;
      case "/foundation/users":
        return <RbacUsersPage onNotify={showToast} />;
      case "/foundation/business-scope":
        return <Navigate to="/foundation/users" replace />;
      case "/evidence/files":
        return <OriginalArchive key="all" onNotify={showToast} onNavigate={goPath} />;
      case "/evidence/bank":
        return <OriginalArchive key="bank" category="bank" onNotify={showToast} onNavigate={goPath} />;
      case "/evidence/input":
        return <OriginalArchive key="input" category="input" onNotify={showToast} onNavigate={goPath} />;
      case "/evidence/output":
        return <OriginalArchive key="output" category="output" onNotify={showToast} onNavigate={goPath} />;
      case "/evidence/other":
        return <OriginalArchive key="other" category="other" onNotify={showToast} onNavigate={goPath} />;

      case "/evidence/imports":
        return <SixStageImportPage onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/approvals":
        return <ApprovalsAndClosePage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/journals":
        return <JournalsPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/subledger":
        return <SubledgerPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/accounts":
        return <AccountsAndPeriodsPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/bank":
        return <BankTransactionsPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/expenses":
        return <OperatingExpensesPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/advances":
        return <PersonalAdvancesPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/invoices-in":
        return <InvoiceRegisterPage key="input" direction="input" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/invoices-out":
        return <InvoiceRegisterPage key="output" direction="output" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/invoices-assignment":
        return <FinanceAssignmentPage currentUser={user} />;
      case "/shared/invoices":
        return <SharedInvoicePage currentUser={user} onNavigate={goPath} />;
      case "/coffee/invoices":
        return <ProjectInvoiceInbox businessCode="coffee" />;
      case "/projects/exhibitions": {
        const focusId = Number(new URLSearchParams(location.search).get("project"));
        return <ExhibitionWorkspace key={`meetings-${focusId > 0 ? focusId : 0}`} currentUser={user} initialProjectId={focusId > 0 ? focusId : undefined} />;
      }
      case "/projects/meetings/calendar":
        return <MeetingCalendar currentUser={user} />;
      case "/projects/exhibitions/team":
        return <ExhibitionWorkspace key="team" currentUser={user} team />;
      case "/projects/exhibitions/invoices":
        return <ProjectInvoiceInbox businessCode="exhibition" initialDirection="input" />;
      case "/projects/exhibitions/invoices-in":
        return <ProjectInvoiceInbox key="exhibition-input" businessCode="exhibition" initialDirection="input" />;
      case "/projects/exhibitions/invoices-out":
        return <ProjectInvoiceInbox key="exhibition-output" businessCode="exhibition" initialDirection="output" />;
      case "/projects/alsvid/invoices":
        return <ProjectInvoiceInbox businessCode="alsvid" />;
      case "/coffee/items":
        return <CoffeeItemArchivePage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/warehouses":
        return <CoffeeWarehouseArchivePage currentUser={user} onNotify={showToast} />;
      case "/coffee/recipes":
        return <CoffeePackagingRecipePage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/purchase/receipts":
      case "/coffee/purchase/finished":
      case "/coffee/purchase/consumable":
        return <CoffeePurchaseReceiptsPage key="receipts" mode="receipts" currentUser={user} onNotify={showToast} />;
      case "/coffee/purchase/records":
        return <CoffeePurchaseReceiptsPage key="records" mode="records" currentUser={user} onNotify={showToast} />;
      case "/coffee/inventory":
        return <CoffeeInventoryPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/inventory/finished":
        return <CoffeeSimpleInventoryPage key="inv-fin" mode="finished" currentUser={user} onNotify={showToast} />;
      case "/coffee/inventory/gift":
        return <CoffeeSimpleInventoryPage key="inv-gift" mode="gift" currentUser={user} onNotify={showToast} />;
      case "/coffee/inventory/consumable":
        return <CoffeeSimpleInventoryPage key="inv-cons" mode="consumable" currentUser={user} onNotify={showToast} />;
      case "/coffee/inventory/movements":
        return <CoffeeSimpleInventoryPage key="inv-mov" mode="movements" currentUser={user} onNotify={showToast} />;
      case "/coffee/sales":
        return <CoffeeSalesPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/accountant-pack":
        return <AccountantPackPage onNavigate={goPath} />;
      case "/treasury/tax-recon":
        return <TaxReconciliationPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      default:
        return <PlannedStagePage navItem={currentItem} onNavigate={goPath} />;
    }
  };

  const handleLogoutClick = async () => {
    try {
      await l1Api.logout();
    } finally {
      onLogout();
    }
  };

  return (
    <div className="wos-shell">
      <header className="wos-topbar">
        <div className="wos-brand-area">
          <div className="wos-brand" onClick={() => goPath("/")}>
            <div className="wos-logo-mark">W</div>
            <div className="wos-brand-text">
              <div className="wos-brand-title">
                Work-OS <span className="wos-brand-ver">2.0</span>
              </div>
              <div className="wos-brand-sub">阶段 5 · L4 咖啡销售与出库运行中</div>
            </div>
          </div>

          <nav className="wos-l1-nav" aria-label="一级导航">
            {NAV_DOMAINS.map((d, i) => {
              const active = d.key === currentDomain.key;
              const prev = NAV_DOMAINS[i - 1];
              const newGroup = prev && prev.group !== d.group;
              return (
                <Fragment key={d.key}>
                  {newGroup && <span className="wos-l1-divider" aria-hidden="true" />}
                  <button
                    className={`wos-l1-item ${active ? "active" : ""}`}
                    onClick={() => goPath(d.defaultPath)}
                  >
                    {d.icon}
                    <span>{d.label}</span>
                  </button>
                </Fragment>
              );
            })}
          </nav>
        </div>

        <div className="wos-top-controls">
          <button className="wos-search-trigger" onClick={() => setCmdOpen(true)}>
            <SearchOutlined />
            <span>搜索</span>
            <span className="wos-kbd">Ctrl K</span>
          </button>

          <span className="wos-role-pill" title={`角色: ${user.roles.join(", ")}`}>
            <span className="wos-role-dot" />
            {user.display_name} · {user.roles[0] ?? "user"}
          </span>

          <button
            className="wos-search-trigger"
            onClick={() => void handleLogoutClick()}
            title="退出当前具名会话"
          >
            <LogoutOutlined />
            <span>退出</span>
          </button>
        </div>
      </header>

      <div className="wos-body">
        <aside className="wos-sidebar">
          <div>
            <div className="wos-side-group-header">
              <div className="wos-side-domain-title">
                {currentDomain.icon}
                <span>{currentDomain.label}</span>
              </div>
              <span className="wos-side-domain-tag">{currentDomain.tag}</span>
            </div>

            {currentDomain.sections.map((sec, idx) => {
              const secKey = `${currentDomain.key}:${sec.title ?? idx}`;
              const collapsible = Boolean(sec.collapsible && sec.title);
              const collapsed = collapsible && Boolean(collapsedSections[secKey]);
              return (
                <div key={sec.title || idx} className="wos-side-section">
                  {sec.title &&
                    (collapsible ? (
                      <button
                        type="button"
                        className="wos-side-section-label wos-side-section-toggle"
                        aria-expanded={!collapsed}
                        title={collapsed ? `展开「${sec.title}」` : `收起「${sec.title}」`}
                        onClick={() => setCollapsedSections((prev) => ({ ...prev, [secKey]: !prev[secKey] }))}
                      >
                        <span>{sec.title}</span>
                        {collapsed ? <RightOutlined /> : <DownOutlined />}
                      </button>
                    ) : (
                      <div className="wos-side-section-label">{sec.title}</div>
                    ))}
                  {!collapsed &&
                    sec.items.map((item) => {
                      const active = item.path === currentItem.path;
                      return (
                        <button
                          key={item.path}
                          className={`wos-l2-item ${active ? "active" : ""}`}
                          onClick={() => goPath(item.path)}
                        >
                          <span className="wos-l2-left">
                            <span className="wos-l2-icon">{item.icon}</span>
                            <span>{item.label}</span>
                          </span>
                        </button>
                      );
                    })}
                </div>
              );
            })}
          </div>

          <div className="wos-sidebar-footer">
            <div className="wos-sidebar-footer-row">
              <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>运行环境</span>
              <span className="mono" style={{ fontWeight: 700, color: "var(--brand-primary)" }}>
                {environment}
              </span>
            </div>
            <div className="wos-sidebar-footer-row">
              <span>对象存储</span>
              <span className="mono" style={{ color: "#059669", fontWeight: 600 }}>
                {health?.storage_backend === "r2" ? "Cloudflare R2" : health?.storage_backend === "local" ? "本地" : "未确认"}
              </span>
            </div>
          </div>
        </aside>

        <div className="wos-workspace-col">
          <div className="wos-tabbar">
            <div className="wos-tabs-scroll">
              {openTabs.map((path) => {
                const item = findNavItem(path);
                const active = path === currentItem.path;
                return (
                  <div
                    key={path}
                    className={`wos-tab-chip ${active ? "active" : ""}`}
                    onClick={() => navigate(path)}
                  >
                    <span>{item.label}</span>
                    {path !== "/" && (
                      <span
                        className="wos-tab-close"
                        onClick={(e) => {
                          e.stopPropagation();
                          closeTab(path);
                        }}
                      >
                        <CloseOutlined />
                      </span>
                    )}
                  </div>
                );
              })}
            </div>
            <div className="wos-preview-notice">
              <span>{health?.app_name ?? "WORK-OS"} · {environment}</span>
            </div>
          </div>

          <main className="wos-main">
            <div className="wos-page-container">{renderPage()}</div>
          </main>
        </div>
      </div>

      <CommandPalette open={cmdOpen} onClose={() => setCmdOpen(false)} onNavigate={goPath} />

      {toast && (
        <div className="wos-toast">
          <CheckCircleOutlined style={{ color: "#34d399", fontSize: 15 }} />
          <span>{toast}</span>
        </div>
      )}
    </div>
  );
}

const SESSION_HINT_KEY = "workos_v2_session_hint";

function readSessionHint(): boolean {
  try {
    return window.localStorage.getItem(SESSION_HINT_KEY) === "1";
  } catch {
    return true;
  }
}

function writeSessionHint(hasSession: boolean): void {
  try {
    if (hasSession) window.localStorage.setItem(SESSION_HINT_KEY, "1");
    else window.localStorage.removeItem(SESSION_HINT_KEY);
  } catch {
    // Session validation remains authoritative when local storage is unavailable.
  }
}

export default function App() {
  const [user, setUser] = useState<UserProfile | null>(null);
  const [checking, setChecking] = useState(readSessionHint);

  useEffect(() => {
    if (!checking) return;
    let active = true;
    l1Api
      .me()
      .then((u) => { if (active) setUser(u); })
      .catch(() => {
        writeSessionHint(false);
        if (active) setUser(null);
      })
      .finally(() => { if (active) setChecking(false); });
    return () => { active = false; };
  }, [checking]);

  if (checking) {
    return (
      <div style={{ display: "flex", height: "100vh", alignItems: "center", justifyContent: "center", color: "#64748b" }}>
        正在校验 work-os 服务端会话...
      </div>
    );
  }

  if (!user) {
    return <LoginView onLoggedIn={(u) => {
      writeSessionHint(true);
      setUser(u);
    }} />;
  }

  return (
    <BrowserRouter>
      <AuthenticatedWorkbench user={user} onLogout={() => {
        writeSessionHint(false);
        setUser(null);
      }} />
    </BrowserRouter>
  );
}
