import { YctSidebar, yctWorkspaceTab, isYctShortcut } from "../modules/yct/YctSidebar";
import { Button as GuideButton, Card as GuideCard, Space as GuideSpace, message as antMessage } from "antd";
import { lazy as taxFinanceLazy } from "react";
const TrialBalancePage = taxFinanceLazy(() => import("../modules/finance/TrialBalancePage"));
const FinancialReconciliationPage = taxFinanceLazy(() => import("../modules/reconciliation/FinancialReconciliationPage"));
import { PageLoading } from "../shared/components/RequestActivity";
import InvoiceTasks from "./InvoiceTasks";
import { CheckCircleOutlined, CloseOutlined, DownOutlined, LogoutOutlined, RightOutlined, SearchOutlined } from "@ant-design/icons";
import { Component, Fragment, lazy, type ReactNode, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { TabActivity } from "../shared/components/TabActivity";
import { ALL_NAV_ITEMS, findDomainByPath, findNavItem, NAV_DOMAINS } from "./navigation";
import { LoginView } from "../modules/foundation/LoginView";
import { DatabaseCapacityNotice } from "../modules/overview/DatabaseCapacity";
import { l1Api, type ProjectScope, type UserProfile } from "../shared/api/l1";

const CockpitPage = lazy(() => import("../modules/overview/OverviewAndPlannedViews").then(m => ({ default: m.CockpitPage })));
const PlannedStagePage = lazy(() => import("../modules/overview/OverviewAndPlannedViews").then(m => ({ default: m.PlannedStagePage })));
const DataRebuildPage = lazy(() => import("../modules/foundation/DataRebuildPage"));
const StorageArchitecturePage = lazy(() => import("../modules/foundation/StorageArchitecturePage"));
const DatabaseManagementPage = lazy(() => import("../modules/foundation/DatabaseManagementPage"));
const OriginalsArchitecturePage = lazy(() => import("../modules/foundation/OriginalsArchitecturePage"));
const AuditLogPage = lazy(() => import("../modules/foundation/FoundationViews").then(m => ({ default: m.AuditLogPage })));
const DictionariesPage = lazy(() => import("../modules/foundation/FoundationViews").then(m => ({ default: m.DictionariesPage })));
const MasterDataPage = lazy(() => import("../modules/foundation/FoundationViews").then(m => ({ default: m.MasterDataPage })));
const RbacUsersPage = lazy(() => import("../modules/foundation/FoundationViews").then(m => ({ default: m.RbacUsersPage })));
const AccountsAndPeriodsPage = lazy(() => import("../modules/ledger/LedgerViews").then(m => ({ default: m.AccountsAndPeriodsPage })));
const ApprovalsAndClosePage = lazy(() => import("../modules/ledger/LedgerViews").then(m => ({ default: m.ApprovalsAndClosePage })));
const HistoricalVouchersPage = lazy(() => import("../modules/ledger/HistoricalVouchersPage"));
const JournalsPage = lazy(() => import("../modules/ledger/LedgerViews").then(m => ({ default: m.JournalsPage })));
const SubledgerPage = lazy(() => import("../modules/ledger/LedgerViews").then(m => ({ default: m.SubledgerPage })));
const BankTransactionsPage = lazy(() => import("../modules/treasury/BankTransactionsPage").then(m => ({ default: m.BankTransactionsPage })));
const ReconciliationHubPage = lazy(() => import("../modules/treasury/ReconciliationHubPage"));
const OperatingExpensesPage = lazy(() => import("../modules/treasury/TreasuryViews").then(m => ({ default: m.OperatingExpensesPage })));
const PersonalAdvancesPage = lazy(() => import("../modules/treasury/TreasuryViews").then(m => ({ default: m.PersonalAdvancesPage })));
const TaxReconciliationPage = lazy(() => import("../modules/treasury/TreasuryViews").then(m => ({ default: m.TaxReconciliationPage })));
const ExhibitionWorkspace = lazy(() => import("../modules/projects/ExhibitionWorkspace").then(m => ({ default: m.ExhibitionWorkspace })));
const MeetingCalendar = lazy(() => import("../modules/projects/MeetingCalendar").then(m => ({ default: m.MeetingCalendar })));
const LemonFinancePage = lazy(() => import("../modules/treasury/LemonFinancePage"));
const LemonInvoicePage = lazy(() => import("../modules/treasury/LemonInvoicePage"));
const PayrollOverviewPage = lazy(() => import("../modules/accounting/PayrollAndAssetsPages").then(m => ({ default: m.PayrollOverviewPage })));
const FixedAssetsOverviewPage = lazy(() => import("../modules/accounting/PayrollAndAssetsPages").then(m => ({ default: m.FixedAssetsOverviewPage })));
const AccountingBooksPage = lazy(() => import("../modules/ledger/AccountingBooksPage"));
const YctWorkspace = lazy(() => import("../modules/yct/YctWorkspace"));
const AccountantPackPage = lazy(() => import("../modules/treasury/AccountantPackPage").then(m => ({ default: m.AccountantPackPage })));
const InvoiceRegisterPage = lazy(() => import("../modules/treasury/InvoiceRegisterPage").then(m => ({ default: m.InvoiceRegisterPage })));
const CoffeeItemArchivePage = lazy(() => import("../modules/coffee/CoffeeViews").then(m => ({ default: m.CoffeeItemArchivePage })));
const CoffeeSalesPage = lazy(() => import("../modules/coffee/CoffeeViews").then(m => ({ default: m.CoffeeSalesPage })));
const CoffeeWarehouseArchivePage = lazy(() => import("../modules/coffee/CoffeeViews").then(m => ({ default: m.CoffeeWarehouseArchivePage })));
const CoffeePurchaseReceiptsPage = lazy(() => import("../modules/coffee/DirectProcurementPages").then(m => ({ default: m.CoffeePurchaseReceiptsPage })));
const CoffeeSimpleInventoryPage = lazy(() => import("../modules/coffee/DirectProcurementPages").then(m => ({ default: m.CoffeeSimpleInventoryPage })));
const StocktakePage = lazy(() => import("../modules/coffee/StocktakePage").then(m => ({ default: m.StocktakePage })));
const CoffeeConsumableOutboundPage = lazy(() => import("../modules/coffee/DirectProcurementPages").then(m => ({ default: m.CoffeeConsumableOutboundPage })));
const CoffeeTurnoverAnalyticsPage = lazy(() => import("../modules/coffee/CoffeeAnalyticsPages").then(m => ({ default: m.CoffeeTurnoverAnalyticsPage })));
const ProjectProfitPage = lazy(() => import("../modules/overview/ProjectProfitPage"));
const CoffeeCostProfitAnalyticsPage = lazy(() => import("../modules/coffee/CoffeeAnalyticsPages").then(m => ({ default: m.CoffeeCostProfitAnalyticsPage })));
const CoffeeQuotationPage = lazy(() => import("../modules/coffee/CoffeeQuotationPage").then(m => ({ default: m.CoffeeQuotationPage })));
const FinanceAssignmentPage = lazy(() => import("../modules/business_bridge/BusinessBridgePages").then(m => ({ default: m.FinanceAssignmentPage })));
const ProjectInvoiceInbox = lazy(() => import("../modules/business_bridge/BusinessBridgePages").then(m => ({ default: m.ProjectInvoiceInbox })));
const SharedInvoicePage = lazy(() => import("../modules/business_bridge/BusinessBridgePages").then(m => ({ default: m.SharedInvoicePage })));

// A tab left open across a deployment may reference a retired asset.
export class PageBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: { componentStack?: string | null }) {
    console.error("UI boundary caught error:", error, info.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert">
        页面未能打开。<button className="btn" onClick={() => window.location.reload()}>刷新重试</button>
      </div>
    );
  }
}

function CommandPalette({
  canViewGuide,
  open,
  onClose,
  onNavigate,
}: {
  canViewGuide: boolean;
  open: boolean;
  onClose: () => void;
  onNavigate: (path: string) => void;
}) {
  const [query, setQuery] = useState("");
  useEffect(() => {
    if (!open) return;
    setQuery("");
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    const items = ALL_NAV_ITEMS.filter(i => canViewGuide || i.domainKey !== "integration_guide");
    if (!q) return items;
    return items.filter(
      (i) =>
        i.label.toLowerCase().includes(q) ||
        i.subtitle.toLowerCase().includes(q) ||
        i.domainLabel.toLowerCase().includes(q),
    );
  }, [query, canViewGuide]);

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
          <button
            type="button"
            className="wos-kbd"
            onClick={onClose}
            style={{ background: "#f1f5f9", color: "#475569", border: "none", cursor: "pointer" }}
          >
            ESC
          </button>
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
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{item.subtitle}</div>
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

declare const __WORKOS_BUILD_VERSION__: string | null;
const appEnv = document.getElementById("root")?.dataset.environment;

function BuildUpdateNotice() {
  const [available, setAvailable] = useState(false);
  useEffect(() => {
    const loaded = __WORKOS_BUILD_VERSION__;
    if (appEnv !== "production" || !loaded || !/^\d{4}\.\d{2}\.\d{2}\.\d{6}$/.test(loaded)) return;
    const controller = new AbortController();
    let checking = false;
    let sessionExpired = false;
    const check = async () => {
      if (checking || sessionExpired || controller.signal.aborted || document.visibilityState !== "visible") return;
      checking = true;
      try {
        const response = await fetch("/api/v1/system/build", { cache: "no-store", signal: controller.signal, credentials: "same-origin" });
        if (response.status === 401 || response.status === 403) { sessionExpired = true; return; }
        if (!response.ok) return;
        const data: { version?: unknown } = await response.json();
        if (!controller.signal.aborted && typeof data.version === "string" &&
            /^\d{4}\.\d{2}\.\d{2}\.\d{6}$/.test(data.version) && data.version > loaded) {
          setAvailable(true);
        }
      } catch { /* transient failures never interrupt work */ }
      finally { checking = false; }
    };
    void check();
    const timer = window.setInterval(() => void check(), 120000);
    window.addEventListener("focus", check);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      window.removeEventListener("focus", check);
    };
  }, []);
  return available ? (
    <button className="wos-search-trigger" style={{background:"#f59e0b",color:"#1f2937",border:"1px solid #fbbf24",fontWeight:700}} onClick={() => window.location.reload()}
      title="请先保存当前工作，再刷新到最新版本">有新版本 · 刷新</button>
  ) : null;
}
const environment = appEnv === "production" ? "正式环境" :
  appEnv === "development" || appEnv === "test" ? "测试环境" : "";

const cachedTabPaths = new Set(["/coffee/purchase/finished", "/coffee/purchase/consumable", "/treasury/bank", "/treasury/invoices-in"]);

function AuthenticatedWorkbench({
  user,
  onLogout,
}: {
  user: UserProfile;
  onLogout: () => void;
}) {
  const location = useLocation();
  const navigate = useNavigate();

  const [cmdOpen, setCmdOpen] = useState(false);
  const [openTabs, setOpenTabs] = useState<string[]>(["/"]);
  const cachedPages = useRef(new Map<string, { location: typeof location; page: ReactNode }>());
  const mainRef = useRef<HTMLElement>(null);
  const tabScroll = useRef(new Map<string, number>());
  const [toast, setToast] = useState<string | null>(null);
  // 可折叠二级分组：key = domain:sectionTitle，缺省为展开
  const [collapsedSections, setCollapsedSections] = useState<Record<string, boolean>>({});

  const showToast = useCallback((msg: string) => setToast(msg), []);

  const [projectScopes, setProjectScopes] = useState<ProjectScope[]>([]);
  useEffect(() => {
    let active = true;
    l1Api.projectScopes()
      .then((scopes) => { if (active) setProjectScopes(scopes); })
      .catch(() => { if (active) setProjectScopes([]); });
    return () => { active = false; };
  }, [user.id]);
  const projectPermissionText = useMemo(
    () => Array.from(new Set(projectScopes.map((s) => s.business_line_name))).join("、"),
    [projectScopes],
  );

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

  // Mirror backend treasury/router.py FINANCE_READ_ROLES so the guide is not
  // hidden from roles that can already read every page it links to.
  const canViewGuide = user.roles.some(role =>
    ["owner", "finance_approver", "finance_clerk", "auditor", "viewer"].includes(role));
  const currentItem = useMemo(() => findNavItem(location.pathname), [location.pathname]);
  const currentDomain = useMemo(() => {
    const domain = findDomainByPath(
      isYctShortcut(location.pathname, location.search)
        ? "/yct/overview"
        : location.pathname
    );
    // The top bar hides the guide domain from roles that cannot view it; the
    // sidebar must agree, otherwise a deep link still lists all of its items.
    return domain.key === "integration_guide" && !canViewGuide
      ? NAV_DOMAINS[0]
      : domain;
  }, [location.pathname, location.search, canViewGuide]);

  const activeTab = yctWorkspaceTab(location.pathname, location.search)?.path ?? currentItem.path;
  useEffect(() => {
    setOpenTabs((prev) =>
      prev.includes(activeTab) ? prev : [...prev, activeTab],
    );
  }, [activeTab]);

  useEffect(() => {
    const keep = new Set([...openTabs, activeTab]);
    for (const path of cachedPages.current.keys()) {
      if (!keep.has(path)) cachedPages.current.delete(path);
    }
    for (const path of tabScroll.current.keys()) {
      if (!keep.has(path)) tabScroll.current.delete(path);
    }
  }, [openTabs, activeTab]);

  useLayoutEffect(() => {
    const main = mainRef.current;
    if (!main) return;
    main.scrollTop = tabScroll.current.get(activeTab) ?? 0;
    return () => { tabScroll.current.set(activeTab, main.scrollTop); };
  }, [activeTab]);

  // 导航到折叠分组内的页面时自动展开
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
    (path: string, state?: unknown) => {
      navigate(path, {state});
    },
    [navigate],
  );

  const closeTab = (path: string) => {
    if (path === "/") return;
    cachedPages.current.delete(path);
    tabScroll.current.delete(path);
    const next = openTabs.filter((p) => p !== path);
    setOpenTabs(next);
    if (activeTab === path) navigate(next[next.length - 1] || "/");
  };

  const renderPage = () => {
    if (location.pathname.replace(/\/$/, "") === "/coffee/inventory") {
      return <Navigate replace to={{ pathname: "/coffee/inventory/finished", search: location.search, hash: location.hash }} />;
    }
    if (location.pathname.replace(/\/$/, "") === "/tax-integration") {
      return <Navigate replace to={{ pathname: "/lemon/finance", search: location.search, hash: location.hash }} />;
    }
    const rawPath = location.pathname.replace(/\/+$/, "") || "/";
    const routePath =
      rawPath === "/treasury/invoices-assignment" || rawPath === "/projects/exhibitions/invoices"
        ? rawPath
        : currentItem.path;
    if (currentItem.domainKey === "integration_guide") {
      if (!canViewGuide)
        return <p role="alert">当前账号无财务访问权限。</p>;
      const destinations: Record<string, string[]> = {
        "/integration-guide/overview": ["/finance-reconciliation/business","/finance-reconciliation/monthly"],
        "/integration-guide/invoice": ["/treasury/invoices-in","/treasury/invoices-out","/treasury/invoices-assignment"],
        "/integration-guide/money": ["/treasury/bank","/treasury/advances","/finance-reconciliation/receivables"],
        "/integration-guide/ledger": ["/ledger/accounts","/ledger/journals","/finance/reports"],
        "/integration-guide/tax": ["/treasury/tax-recon","/treasury/accountant-pack","/finance-reconciliation/monthly"],
        // /tax-integration is no longer a nav item, so findNavItem would fall
        // back to ALL_NAV_ITEMS[0] and label the button 经营驾驶舱. Point at the
        // page the legacy path already redirects to.
        "/integration-guide/skills": ["/lemon/finance"],
      };
      return <GuideCard title={currentItem.label}>
        <p>{currentItem.subtitle}</p>
        {routePath === "/integration-guide/skills" && <>
          <h3>计划接入的 9 项能力 · 本页未验证授权</h3>
          <ul>
            <li>发票管理 · 按月获取与风险分析、查验查重及台账、企业发票核验与征信分析、全场景开票</li>
            <li>财务管理 · 报销整理与查验、银行流水获取与资金分析（仅辅助核对）</li>
            <li>税务管理 · 企业税务风险分析、AI 财税专家咨询</li>
            <li>会计管理 · 财务软件账套连接器（只读）</li>
          </ul>
        </>}
        <GuideSpace wrap>{(destinations[routePath] ?? []).map(path => (
          <GuideButton key={path} onClick={() => goPath(path)}>{findNavItem(path).label}</GuideButton>
        ))}</GuideSpace>
      </GuideCard>;
    }
    switch (routePath) {
      case "/":
      case "/cockpit":
        return <CockpitPage onNavigate={goPath} />;
      case "/foundation/master-data":
        return <MasterDataPage onNotify={showToast} />;
      case "/foundation/dictionaries":
        return <DictionariesPage onNotify={showToast} />;
      case "/foundation/storage-architecture":
        return <StorageArchitecturePage onNavigate={goPath} />;
      case "/foundation/database-center":
        return <DatabaseManagementPage onNavigate={goPath} />;
      case "/foundation/data-rebuild":
        return <DataRebuildPage isOwner={user.roles.includes("owner")} />;
      case "/foundation/audit":
        return <AuditLogPage onNotify={showToast} />;
      case "/foundation/users":
        return <RbacUsersPage onNotify={showToast} />;
      case "/evidence/files":
        return <OriginalsArchitecturePage key={location.pathname + location.search} initialSearch={location.search} legacyPath={location.pathname} onNavigate={goPath} isOwner={user.roles.includes("owner")} roles={user.roles} onNotify={showToast} />;
      case "/ledger/approvals":
        return <ApprovalsAndClosePage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/historical":
        return <HistoricalVouchersPage currentUser={user} onNotify={showToast} />;
      case "/ledger/journals":
        return <JournalsPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/subledger":
        return <SubledgerPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/ledger/accounts":
        return <AccountsAndPeriodsPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/treasury/reconcile-hub":
        return <ReconciliationHubPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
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
      case "/coffee/invoices-in":
        return <ProjectInvoiceInbox key="coffee-input" businessCode="coffee" initialDirection="input" />;
      case "/coffee/invoices-out":
        return <ProjectInvoiceInbox key="coffee-output" businessCode="coffee" initialDirection="output" />;
      case "/projects/exhibitions": {
        const focusId = Number(new URLSearchParams(location.search).get("project"));
        return <ExhibitionWorkspace key={`meetings-${focusId > 0 ? focusId : 0}`} currentUser={user} initialProjectId={focusId > 0 ? focusId : undefined} onNavigate={goPath} />;
      }
      case "/projects/meetings/calendar":
        return <MeetingCalendar currentUser={user} />;
      case "/projects/exhibitions/team":
        return <ExhibitionWorkspace key="team" currentUser={user} team onNavigate={goPath} />;
      case "/projects/exhibitions/invoices":
      case "/projects/exhibitions/invoices-in":
        return <InvoiceRegisterPage key="exhibition-input" direction="input" businessLineCode="exhibition" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/projects/exhibitions/invoices-out":
        return <ProjectInvoiceInbox key="exhibition-output" businessCode="exhibition" initialDirection="output" />;
      case "/projects/alsvid/invoices":
        return <ProjectInvoiceInbox businessCode="alsvid" />;
      case "/coffee/items":
        return <CoffeeItemArchivePage key={location.search} initialImport={new URLSearchParams(location.search).get("import")} currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/warehouses":
        return <CoffeeWarehouseArchivePage key={location.search} initialImport={new URLSearchParams(location.search).get("import")} currentUser={user} onNotify={showToast} />;
      case "/coffee/purchase/finished":
        return <CoffeePurchaseReceiptsPage key="receipts-finished" mode="receipts" inventoryType="finished" currentUser={user} onNotify={showToast} />;
      case "/coffee/purchase/consumable":
        return <CoffeePurchaseReceiptsPage key="receipts-consumable" mode="receipts" inventoryType="consumable" currentUser={user} onNotify={showToast} />;
      case "/coffee/purchase/records":
        return <CoffeePurchaseReceiptsPage key="records" mode="records" currentUser={user} onNotify={showToast} />;
      case "/coffee/inventory/finished":
        return <CoffeeSimpleInventoryPage key="inv-fin" mode="finished" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/inventory/consumable":
        return <CoffeeSimpleInventoryPage key="inv-cons" mode="consumable" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/inventory/consumable-outbounds":
        return <CoffeeConsumableOutboundPage onNotify={showToast} />;
      case "/coffee/inventory/movements":
        return <CoffeeSimpleInventoryPage key="inv-mov" mode="movements" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/inventory/stocktakes":
        return <StocktakePage currentUser={user} onNotify={showToast} />;
      case "/coffee/sales":
        return <CoffeeSalesPage key="sales-orders" currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      case "/coffee/sales/details":
        return <CoffeeSalesPage key="sales-details" currentUser={user} onNotify={showToast} onNavigate={goPath} detailMode />;
      case "/coffee/analytics/turnover":
        return <CoffeeTurnoverAnalyticsPage currentUser={user} onNotify={showToast} />;
      case "/coffee/analytics/profit":
        return <CoffeeCostProfitAnalyticsPage currentUser={user} onNotify={showToast} />;
      case "/coffee/quotation":
        return <CoffeeQuotationPage currentUser={user} onNotify={showToast} />;
      case "/analytics/overview":
        return <AccountingBooksPage defaultBook="statements" />;
      case "/analytics/statements":
        return <Navigate replace to="/yct/accounting?tab=books&book=statements" />;
      case "/analytics/project-profit":
        return <ProjectProfitPage onNavigate={goPath} />;
      case "/analytics/inventory":
        return <CoffeeTurnoverAnalyticsPage currentUser={user} onNotify={showToast} />;
      case "/projects/alsvid":
        return <Navigate replace to="/projects/alsvid/invoices" />;
      case "/external/boundaries":
        return <StorageArchitecturePage onNavigate={goPath} />;
      case "/finance/reports":
        return user.roles.some(r => ["owner", "finance_approver", "finance_clerk", "auditor", "viewer"].includes(r))
          ? <TrialBalancePage /> : <p role="alert">当前账号无财务查看权限。</p>;
      case "/finance-reconciliation":
      case "/finance-reconciliation/bank":
      case "/finance-reconciliation/receivables":
      case "/finance-reconciliation/invoices":
      case "/finance-reconciliation/business":
      case "/finance-reconciliation/monthly":
        return user.roles.some(r => ["owner", "finance_approver", "finance_clerk", "auditor", "viewer"].includes(r))
          ? <FinancialReconciliationPage path={location.pathname} onNavigate={goPath} />
          : <p role="alert">当前账号无财务对账权限。</p>;
      case "/foundation/skill-status":
      case "/yct/inventory-summary":
      case "/yct/overview":
      case "/yct/invoices":
      case "/yct/finance":
      case "/yct/accounting":
      case "/yct/tax":
      case "/yct/connect":
        return <YctWorkspace path={routePath} currentUser={user} onNavigate={goPath} onNotify={showToast} />;
      case "/accounting/fixed-assets":
        return <FixedAssetsOverviewPage onNavigate={goPath} />;
      case "/accounting/payroll":
        return <PayrollOverviewPage onNavigate={goPath} />;
      case "/lemon/finance":
        return <LemonFinancePage onNavigate={goPath} currentUser={user} />;
      case "/lemon/invoice":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="home" standalone />;
      case "/lemon/invoice/issue":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="issue" standalone />;
      case "/lemon/invoice/red":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="red" standalone />;
      case "/lemon/invoice/query":
        return <InvoiceRegisterPage key="output-query" direction="output" currentUser={user} onNotify={showToast} onNavigate={goPath} showRedRushAction />;
      case "/lemon/invoice/customers":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="customers" standalone />;
      case "/lemon/invoice/items":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="items" standalone />;
      case "/lemon/invoice/extras":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="extras" standalone />;
      case "/lemon/invoice/settings":
        return <LemonInvoicePage onNavigate={goPath} currentUser={user} initialSection="connection" standalone />;
      case "/tax-integration":
        return <Navigate replace to="/lemon/finance" />;
      case "/treasury/accountant-pack":
        return <AccountantPackPage onNavigate={goPath} />;
      case "/treasury/tax-recon":
        return <TaxReconciliationPage currentUser={user} onNotify={showToast} onNavigate={goPath} />;
      default:
        return <PlannedStagePage navItem={currentItem} onNavigate={goPath} />;
    }
  };

  if (cachedTabPaths.has(activeTab)) {
    cachedPages.current.set(activeTab, { location, page: renderPage() });
  }
  const renderedTabs = openTabs.includes(activeTab) ? openTabs : [...openTabs, activeTab];

  const handleLogoutClick = async () => {
    try {
      await l1Api.logout();
      navigate("/", { replace: true });
      onLogout();
    } catch {
      void antMessage.error("退出未完成，请检查网络后重试。");
    }
  };

  return (
    <div className="wos-shell" data-domain={currentDomain.key}>
      <header className="wos-topbar">
        <div className="wos-brand-area">
          <div className="wos-brand" onClick={() => goPath("/")}>
            <div className="wos-logo-mark">W</div>
            <div className="wos-brand-text">
              <div className="wos-brand-title">
                Work-OS {environment && <span className="wos-brand-ver">{environment}</span>}
              </div>
            </div>
          </div>

          <nav className="wos-l1-nav" aria-label="一级导航">
            {NAV_DOMAINS.filter(d => d.key !== "integration_guide" || canViewGuide).map((d, i, visibleDomains) => {
              const active = d.key === currentDomain.key;
              const prev = visibleDomains[i - 1];
              const newGroup = prev && prev.group !== d.group;
              return (
                <Fragment key={d.key}>
                  {newGroup && <span className="wos-l1-divider" aria-hidden="true" />}
                  <button
                    className={`wos-l1-item ${active ? "active" : ""}`}
                    data-domain={d.key} aria-current={active ? "page" : undefined}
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
          {user.roles.some(r=>["owner","finance_approver","finance_clerk","ops_clerk"].includes(r))&&<InvoiceTasks key={user.id} finance={user.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r))}/>}
          <BuildUpdateNotice />
          {user.roles.includes("owner") && <DatabaseCapacityNotice onNavigate={() => goPath("/")} />}
          <button className="wos-search-trigger" onClick={() => setCmdOpen(true)}>
            <SearchOutlined />
            <span>搜索</span>
            <span className="wos-kbd">Ctrl K</span>
          </button>

          <span
            className="wos-role-pill"
            title={`账号: ${user.username}；姓名: ${user.display_name || user.username}；角色: ${user.roles.join(", ")}；项目权限: ${projectPermissionText || "未显示"}`}
          >
            <span className="wos-role-dot" />
            {user.display_name || user.username}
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
              {currentDomain.tag && <span className="wos-side-domain-tag">{currentDomain.tag}</span>}
            </div>

            {currentDomain.key === "yct" ? <YctSidebar go={goPath} /> : currentDomain.sections.map((sec, idx) => {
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

        </aside>

        <div className="wos-workspace-col">
          <div className="wos-tabbar">
            <div className="wos-tabs-scroll">
              {openTabs.map((path) => {
                const [page, search = ""] = path.split("?");
                const item = yctWorkspaceTab(page, search) ?? findNavItem(page);
                const active = path === activeTab;
                return (
                  <div
                    key={path}
                    className={`wos-tab-chip ${active ? "active" : ""}`}
                    title={cachedTabPaths.has(path) ? "切换标签时保留当前页面；如需最新数据，请点击页面内的刷新。" : undefined}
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
          </div>

          <main className="wos-main" ref={mainRef}>
            <div className="wos-page-container">
              {renderedTabs.map(path => {
                const saved = cachedPages.current.get(path);
                if (!saved) return null;
                return <TabActivity key={path} active={path === activeTab}>
                  <Suspense fallback={<PageLoading label="正在加载页面…"/>}>
                    <PageBoundary>
                      <Routes location={saved.location}><Route path="*" element={saved.page} /></Routes>
                    </PageBoundary>
                  </Suspense>
                </TabActivity>;
              })}
              {!cachedTabPaths.has(activeTab) && <Suspense fallback={<PageLoading label="正在加载页面…"/>}>
                <PageBoundary key={location.pathname}>{renderPage()}</PageBoundary>
              </Suspense>}
            </div>
          </main>
        </div>
      </div>

      <CommandPalette canViewGuide={canViewGuide} open={cmdOpen} onClose={() => setCmdOpen(false)} onNavigate={goPath} />

      {toast && (
        <div className="wos-toast">
          <CheckCircleOutlined style={{ color: "#34d399", fontSize: 15 }} />
          <span>{toast}</span>
        </div>
      )}
    </div>
  );
}

const activeTab = "workos.active-user";

export default function App({ initialUser }: { initialUser: UserProfile | null }) {
  const [user, setUser] = useState<UserProfile | null>(initialUser);

  useEffect(() => {
    try {
      if (user) sessionStorage.setItem(activeTab, String(user.id));
      else sessionStorage.removeItem(activeTab);
    } catch {
      // When tab storage is unavailable a refresh requires sign-in.
    }
    if (!user) return;
    const resetOnRestore = (event: PageTransitionEvent) => {
      if (event.persisted) setUser(null);
    };
    const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("workos.auth");
    if (channel) channel.onmessage = (event) => {
      if (event.data !== user.id) setUser(null);
    };
    const onSessionExpired = () => {
      setUser(null);
      channel?.postMessage(null);
    };
    window.addEventListener("workos:session-expired", onSessionExpired);
    window.addEventListener("pageshow", resetOnRestore);
    return () => {
      window.removeEventListener("workos:session-expired", onSessionExpired);
      channel?.close();
      window.removeEventListener("pageshow", resetOnRestore);
    };
  }, [user]);

  function changeUser(next: UserProfile | null) {
    if (!next) {
      try { sessionStorage.removeItem("workos.invoice.seller.v1"); } catch { /* storage disabled */ }
      try {
        const prevId = user?.id;
        const keysToRemove: string[] = [
          "workos_lemon_invoice_contacts_v1",
          "workos_lemon_invoice_drafts_v1",
          "workos_lemon_invoice_extras_v1",
        ];
        if (prevId !== undefined) {
          keysToRemove.push(
            `workos_lemon_invoice_contacts_v2:${prevId}`,
            `workos_lemon_invoice_drafts_v2:${prevId}`,
            `workos_lemon_invoice_extras_v2:${prevId}`,
          );
        }
        for (const k of keysToRemove) window.localStorage.removeItem(k);
      } catch {
        // ignore storage errors on logout
      }
    }
    setUser(next);
    if (typeof BroadcastChannel !== "undefined") {
      const channel = new BroadcastChannel("workos.auth");
      channel.postMessage(next?.id ?? null);
      channel.close();
    }
  }

  if (!user) return <LoginView onLoggedIn={changeUser} />;

  return (
    <BrowserRouter>
      <AuthenticatedWorkbench user={user} onLogout={() => changeUser(null)} />
    </BrowserRouter>
  );
}
