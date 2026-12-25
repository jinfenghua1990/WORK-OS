import { Navigate, useLocation } from "react-router-dom";
import { accountingTab } from "./accountingTabs";
import { useEffect, useState } from "react";
import { Card, Select, Space, Table, Tabs, Tag } from "antd";
import { l1Api, type EntityItem, type UserProfile } from "../../shared/api/l1";
import { TaxReconciliationPage } from "../treasury/TreasuryViews";
import { AccountantPackPage } from "../treasury/AccountantPackPage";
import FinancialReconciliationPage from "../reconciliation/FinancialReconciliationPage";
import { AccountsAndPeriodsPage, ApprovalsAndClosePage, JournalsPage, SubledgerPage } from "../ledger/LedgerViews";
import TrialBalancePage from "../finance/TrialBalancePage";
import AccountingBooksPage from "../ledger/AccountingBooksPage";
import MonthlyBookkeepPanel from "../ledger/MonthlyBookkeepPanel";
import AgingAnalysisPanel from "../ledger/AgingAnalysisPanel";
import CloudFinanceRead from "../treasury/CloudFinanceRead";
import LemonFinancePage from "../treasury/LemonFinancePage";
import VoucherPushPreviewPanel from "../treasury/VoucherPushPreviewPanel";
import InvoiceAnomaliesPanel from "../treasury/InvoiceAnomaliesPanel";
import VatSummaryPanel from "../treasury/VatSummaryPanel";
import CloseReadinessPanel from "../ledger/CloseReadinessPanel";
import ParallelTestPanel from "../treasury/ParallelTestPanel";
import HistoricalBackfillPanel from "../treasury/HistoricalBackfillPanel";
import YctInventorySummaryPage from "./YctInventorySummaryPage";

interface YctProps {
  path: string;
  currentUser: UserProfile;
  onNavigate: (target: string) => void;
  onNotify: (msg: string) => void;
}

const FINANCE_READ_ROLES = ["owner", "finance_approver", "finance_clerk", "auditor", "viewer"];

export default function YctWorkspace({ path, currentUser, onNavigate, onNotify }: YctProps) {
  const { search } = useLocation();
  const tab = new URLSearchParams(search).get("tab");
  const switchTab = (key: string) => onNavigate(path.split("?")[0] + "?tab=" + key);
  const canViewFinance = currentUser.roles.some((r) => FINANCE_READ_ROLES.includes(r));
  const canImportInvoice = currentUser.roles.some((r) => ["owner", "finance_approver", "finance_clerk"].includes(r));
  const clean = path.replace(/\/+$/, "") || "/yct/overview";
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();

  useEffect(() => {
    if (clean !== "/yct/invoices" || !canViewFinance) return;
    let active = true;
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        const activeEnts = rows.filter((e) => e.is_active);
        setEntities(activeEnts);
        setEntityId((prev) => prev ?? activeEnts[0]?.id);
      })
      .catch(() => {
        if (active) setEntities([]);
      });
    return () => {
      active = false;
    };
  }, [clean, canViewFinance]);

  if (!canViewFinance) {
    return <p role="alert">当前账号无业财税票访问权限。</p>;
  }

  if (clean === "/foundation/skill-status") return (
            <Card size="small" title="柠檬云 5 大 Skill 接入与实测总表">
              <Table<{ id: number; name: string; status: string; color: string; details: string[] }>
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={[
                  {
                    id: 1,
                    name: "云财务 Skill（acc · 152 动作）",
                    status: "已接入 / 只读实测通过",
                    color: "success",
                    details: [
                      "会计期间读取：2026-12-19 实测返回 58 个期间（2022-01 ~ 2026-10）",
                      "科目余额表：2026-10 返回 51 行（50 个科目 + 合计行，借贷平衡 239,531.63）",
                      "已有进/销项发票读取：2026-10 进项 3 张、销项 10 张，与本地核对一致",
                      "凭证列表查询：2026-09 返回 14 张；2026-10 返回 0 张",
                      "凭证草稿写入（voucher-draft-create / save / submit）：Skill 支持，未启用",
                      "银行日记账查询：此前返回 403，目前以手动上传银行流水为主",
                    ],
                  },
                  {
                    id: 2,
                    name: "云发票 Skill（invoice · 14 动作）",
                    status: "已查验清单 / 本地预览",
                    color: "warning",
                    details: [
                      "正式数电开票（invoice-save-draft / invoice-issue）：本地预览，未接通",
                      "主动向税局采票：acc 与 invoice 均无主动采票指令，需通过云财务同步已有票或手工导入",
                    ],
                  },
                  {
                    id: 3,
                    name: "发票查验 / 查重与发票风险 Skill",
                    status: "待接入 / 未实测",
                    color: "default",
                    details: ["计划用于发票真伪查验、重复检查与企业发票风险识别；目前由本地统一发票池查重与红冲核销台兜底"],
                  },
                  {
                    id: 4,
                    name: "税务风险 / 报税辅助 Skill",
                    status: "待接入 / 未实测",
                    color: "default",
                    details: ["计划用于企业税务风险检查与申报前校验；目前未开通或未完成实测"],
                  },
                  {
                    id: 5,
                    name: "报销整理 / 财税咨询 Skill",
                    status: "待接入 / 未实测",
                    color: "default",
                    details: ["计划用于报销凭证整理与财税辅助分析；目前由 WORK-OS 本地个人垫付报销与费用管理模块承担"],
                  },
                ]}
                columns={[
                  { title: "序号", dataIndex: "id", width: 60, align: "center" },
                  { title: "Skill 名称", dataIndex: "name", width: 260 },
                  {
                    title: "接入状态",
                    dataIndex: "status",
                    width: 170,
                    render: (v: string, r: { color: string }) => <Tag color={r.color}>{v}</Tag>,
                  },
                  {
                    title: "能力范围与实测明细",
                    dataIndex: "details",
                    render: (items: string[]) => (
                      <ul style={{ margin: 0, paddingLeft: 18 }}>
                        {items.map((line, i) => (
                          <li key={i}>{line}</li>
                        ))}
                      </ul>
                    ),
                  },
                ]}
              />
            </Card>
  );

  if (clean === "/yct/inventory-summary") {
    return <YctInventorySummaryPage />;
  }

  if (clean === "/yct/overview") {
    if (tab === "coffee-profit") {
      return <Navigate replace to="/coffee/analytics/profit" />;
    }
    const activeOverviewTab = tab === "close-readiness" ? "close-readiness" : "monthly";
    return (
      <Space direction="vertical" size="middle" style={{ display: "flex" }}>
        <Tabs
          activeKey={activeOverviewTab} onChange={switchTab}
          items={[
            {
              key: "monthly",
              label: "月度结算与异常",
              children: <FinancialReconciliationPage path="/finance-reconciliation/monthly" onNavigate={onNavigate} embedded />,
            },
            {
              key: "close-readiness",
              label: "关账检查与预警",
              children: <CloseReadinessPanel onNavigate={onNavigate} />,
            },
          ]}
        />
      </Space>
    );
  }

  if (clean === "/yct/invoices") {
    if (tab === "input") return <Navigate replace to="/treasury/invoices-in" />;
    if (tab === "output") return <Navigate replace to="/treasury/invoices-out" />;
    if (tab === "assign") return <Navigate replace to="/treasury/invoices-assignment" />;
    const activeInvTab = tab === "lemon-sync" ? "lemon-sync" : "anomalies";
    return (
      <Space direction="vertical" size="middle" style={{ display: "flex" }}>
        <Tabs
          activeKey={activeInvTab} onChange={switchTab}
          items={[
            {
              key: "anomalies",
              label: "红冲与跨期核销",
              children: <InvoiceAnomaliesPanel canWrite={canImportInvoice} />,
            },
            {
              key: "lemon-sync",
              label: "柠檬云发票核对（只读）",
              children: (
                <Space direction="vertical" size="small" style={{ display: "flex" }}>
                  <Select
                    value={entityId}
                    placeholder="选择经营主体"
                    style={{ minWidth: 240 }}
                    options={entities.map((e) => ({ value: e.id, label: e.name }))}
                    onChange={setEntityId}
                  />
                  <CloudFinanceRead
                    key={entityId}
                    entity={entityId}
                    canWrite={canImportInvoice}
                    onNavigate={onNavigate}
                  />
                </Space>
              ),
            },
          ]}
        />
      </Space>
    );
  }

  if (clean === "/yct/finance") {
    if (tab === "bank") return <Navigate replace to="/treasury/bank" />;
    if (tab === "expenses") return <Navigate replace to="/treasury/expenses" />;
    if (tab === "advances") return <Navigate replace to="/treasury/advances" />;
    const activeFinTab = tab === "aging" || tab === "recon-biz" ? tab : "recon-ar";
    return (
      <Tabs
        activeKey={activeFinTab} onChange={switchTab}
        items={[
          {
            key: "recon-ar",
            label: "往来对账",
            children: <FinancialReconciliationPage path="/finance-reconciliation/receivables" onNavigate={onNavigate} embedded />,
          },
          {
            key: "aging",
            label: "应收应付账龄分析",
            children: <AgingAnalysisPanel />,
          },
          {
            key: "recon-biz",
            label: "业务对账",
            children: <FinancialReconciliationPage path="/finance-reconciliation/business" onNavigate={onNavigate} embedded />,
          },
        ]}
      />
    );
  }

  if (clean === "/yct/accounting") {
    const pages = {
      journals: <JournalsPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
      "monthly-bookkeep": <MonthlyBookkeepPanel onNavigate={onNavigate} />,
      books: <AccountingBooksPage />,
      trial: <TrialBalancePage />,
      subledger: <SubledgerPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
      accounts: <AccountsAndPeriodsPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
      approvals: <ApprovalsAndClosePage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
    };
    return pages[accountingTab(search)];
  }

  if (clean === "/yct/tax") {
    const activeTaxTab = tab === "vat-summary" || tab === "pack" ? tab : "tax-recon";
    return (
      <Tabs
        activeKey={activeTaxTab} onChange={switchTab}
        items={[
          {
            key: "vat-summary",
            label: "增值税与附加税底稿",
            children: <VatSummaryPanel />,
          },
          {
            key: "tax-recon",
            label: "未开票与税务对账",
            children: <TaxReconciliationPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "pack",
            label: "本月处理清单与底稿",
            children: <AccountantPackPage onNavigate={onNavigate} />,
          },
        ]}
      />
    );
  }

  const activeConnectTab =
    tab === "voucher-push-preview" || tab === "parallel-test" || tab === "historical-backfill"
      ? tab
      : "lemon-finance";
  return (
    <Tabs
      activeKey={activeConnectTab} onChange={switchTab}
      items={[
        {
          key: "lemon-finance",
          label: "柠檬云云财务",
          children: <LemonFinancePage onNavigate={onNavigate} currentUser={currentUser} />,
        },
        {
          key: "voucher-push-preview",
          label: "凭证推送预检（只读）",
          children: <VoucherPushPreviewPanel />,
        },
        {
          key: "parallel-test",
          label: "自动化测试与对账",
          children: <ParallelTestPanel />,
        },
        {
          key: "historical-backfill",
          label: "历史反推与缺口分析",
          children: <HistoricalBackfillPanel />,
        },
      ]}
    />
  );
}
