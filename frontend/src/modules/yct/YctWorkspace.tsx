import { useEffect, useState } from "react";
import { Alert, Card, Descriptions, Select, Space, Tabs, Tag } from "antd";
import { l1Api, type EntityItem, type UserProfile } from "../../shared/api/l1";
import { CockpitPage } from "../overview/OverviewAndPlannedViews";
import { CoffeeCostProfitAnalyticsPage } from "../coffee/CoffeeAnalyticsPages";
import { InvoiceRegisterPage } from "../treasury/InvoiceRegisterPage";
import { FinanceAssignmentPage } from "../business_bridge/BusinessBridgePages";
import { BankTransactionsPage } from "../treasury/BankTransactionsPage";
import { OperatingExpensesPage, PersonalAdvancesPage, TaxReconciliationPage } from "../treasury/TreasuryViews";
import { AccountantPackPage } from "../treasury/AccountantPackPage";
import FinancialReconciliationPage from "../reconciliation/FinancialReconciliationPage";
import { AccountsAndPeriodsPage, ApprovalsAndClosePage, JournalsPage, SubledgerPage } from "../ledger/LedgerViews";
import HistoricalVouchersPage from "../ledger/HistoricalVouchersPage";
import TrialBalancePage from "../finance/TrialBalancePage";
import AccountingBooksPage from "../ledger/AccountingBooksPage";
import AgingAnalysisPanel from "../ledger/AgingAnalysisPanel";
import CloudFinanceRead from "../treasury/CloudFinanceRead";
import LemonFinancePage from "../treasury/LemonFinancePage";
import LemonInvoicePage from "../treasury/LemonInvoicePage";
import VoucherPushPreviewPanel from "../treasury/VoucherPushPreviewPanel";
import InvoiceAnomaliesPanel from "../treasury/InvoiceAnomaliesPanel";

interface YctProps {
  path: string;
  currentUser: UserProfile;
  onNavigate: (target: string) => void;
  onNotify: (msg: string) => void;
}

const FINANCE_READ_ROLES = ["owner", "finance_approver", "finance_clerk", "auditor", "viewer"];

export default function YctWorkspace({ path, currentUser, onNavigate, onNotify }: YctProps) {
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

  if (clean === "/yct/overview") {
    return (
      <Space direction="vertical" size="middle" style={{ display: "flex" }}>
        <Alert
          type="info"
          showIcon
          message="业财税票 · 业务总览（实时汇总，复用现有数据底座）"
          description="以下数据直接读取现有业务与财务接口，不重复录单；原有 13 个一级菜单全部保留。"
        />
        <Tabs
          defaultActiveKey="cockpit"
          items={[
            { key: "cockpit", label: "经营总览", children: <CockpitPage onNavigate={onNavigate} /> },
            {
              key: "coffee-profit",
              label: "咖啡成本与利润",
              children: <CoffeeCostProfitAnalyticsPage currentUser={currentUser} onNotify={onNotify} />,
            },
            {
              key: "monthly",
              label: "月度结算与异常",
              children: <FinancialReconciliationPage path="/finance-reconciliation/monthly" onNavigate={onNavigate} />,
            },
          ]}
        />
      </Space>
    );
  }

  if (clean === "/yct/invoices") {
    return (
      <Space direction="vertical" size="middle" style={{ display: "flex" }}>
        <Alert
          type="info"
          showIcon
          message="统一发票池（手工导入与柠檬云核对共用同一套发票账）"
          description="柠檬云 Skill 已实测支持读取云财务已有进/销项发票与核对金额一致；主动向税局采票目前不在 Skill 动作清单内。"
        />
        <Tabs
          defaultActiveKey="input"
          items={[
            {
              key: "input",
              label: "进项发票（取得）",
              children: (
                <InvoiceRegisterPage
                  key="yct-input"
                  direction="input"
                  currentUser={currentUser}
                  onNotify={onNotify}
                  onNavigate={onNavigate}
                />
              ),
            },
            {
              key: "output",
              label: "销项发票（开具）",
              children: (
                <InvoiceRegisterPage
                  key="yct-output"
                  direction="output"
                  currentUser={currentUser}
                  onNotify={onNotify}
                  onNavigate={onNavigate}
                />
              ),
            },
            {
              key: "assign",
              label: "发票分配与认领",
              children: <FinanceAssignmentPage currentUser={currentUser} />,
            },
            {
              key: "recon",
              label: "发票对账",
              children: <FinancialReconciliationPage path="/finance-reconciliation/invoices" onNavigate={onNavigate} />,
            },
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
    return (
      <Tabs
        defaultActiveKey="bank"
        items={[
          {
            key: "bank",
            label: "银行流水与认领",
            children: <BankTransactionsPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "advances",
            label: "个人垫付报销",
            children: <PersonalAdvancesPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "expenses",
            label: "经营费用管理",
            children: <OperatingExpensesPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "recon-bank",
            label: "银行对账",
            children: <FinancialReconciliationPage path="/finance-reconciliation/bank" onNavigate={onNavigate} />,
          },
          {
            key: "recon-ar",
            label: "往来对账",
            children: <FinancialReconciliationPage path="/finance-reconciliation/receivables" onNavigate={onNavigate} />,
          },
          {
            key: "aging",
            label: "应收应付账龄分析",
            children: <AgingAnalysisPanel />,
          },
          {
            key: "recon-biz",
            label: "业务对账",
            children: <FinancialReconciliationPage path="/finance-reconciliation/business" onNavigate={onNavigate} />,
          },
        ]}
      />
    );
  }

  if (clean === "/yct/accounting") {
    return (
      <Tabs
        defaultActiveKey="journals"
        items={[
          {
            key: "journals",
            label: "凭证与总分类账",
            children: <JournalsPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "historical",
            label: "历史凭证核对",
            children: <HistoricalVouchersPage currentUser={currentUser} onNotify={onNotify} />,
          },
          {
            key: "books",
            label: "完整科目余额表与明细账",
            children: <AccountingBooksPage />,
          },
          {
            key: "trial",
            label: "科目发生额试算表",
            children: <TrialBalancePage />,
          },
          {
            key: "subledger",
            label: "应收应付核销",
            children: <SubledgerPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "accounts",
            label: "科目体系与期间",
            children: <AccountsAndPeriodsPage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
          {
            key: "approvals",
            label: "双人审批与关账",
            children: <ApprovalsAndClosePage currentUser={currentUser} onNotify={onNotify} onNavigate={onNavigate} />,
          },
        ]}
      />
    );
  }

  if (clean === "/yct/tax") {
    return (
      <Tabs
        defaultActiveKey="tax-recon"
        items={[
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

  return (
    <Tabs
      defaultActiveKey="lemon-finance"
      items={[
        {
          key: "lemon-finance",
          label: "柠檬云云财务",
          children: <LemonFinancePage onNavigate={onNavigate} currentUser={currentUser} />,
        },
        {
          key: "lemon-invoice",
          label: "柠檬云云发票",
          children: <LemonInvoicePage onNavigate={onNavigate} currentUser={currentUser} />,
        },
        {
          key: "voucher-push-preview",
          label: "凭证推送预检（只读）",
          children: <VoucherPushPreviewPanel />,
        },
        {
          key: "skill-matrix",
          label: "Skill 实测状态（P0）",
          children: (
            <Card size="small" title="柠檬云 Skill 实测能力与接入边界">
              <Descriptions size="small" bordered column={1}>
                <Descriptions.Item label="云财务 · 会计期间读取">
                  <Tag color="success">正式站实测通过</Tag> 2026-12-19 返回 58 个期间（2022-01 ~ 2026-10）
                </Descriptions.Item>
                <Descriptions.Item label="云财务 · 科目余额表">
                  <Tag color="success">正式站实测通过</Tag> 2026-10 返回 51 行（50 个科目 + 合计行，借贷平衡 <code>239,531.63</code>）
                </Descriptions.Item>
                <Descriptions.Item label="云财务 · 已有进/销项发票读取">
                  <Tag color="success">正式站实测通过</Tag> 2026-10 进项 3 张、销项 10 张，全部与本地核对一致
                </Descriptions.Item>
                <Descriptions.Item label="云财务 · 凭证列表查询">
                  <Tag color="success">正式站实测通过</Tag> 2026-09 返回 14 张凭证；2026-10 返回 0 张（与本期发生 0.00 一致）
                </Descriptions.Item>
                <Descriptions.Item label="主动向税局采票">
                  <Tag color="default">Skill 清单不支持</Tag> <code>acc</code> 与 <code>invoice</code> 均无主动采票指令，需通过云财务同步已有票或手工导入
                </Descriptions.Item>
                <Descriptions.Item label="云财务 · 凭证草稿写入">
                  <Tag color="processing">Skill 支持 / 未启用</Tag> 含 <code>voucher-draft-create</code> / <code>save</code> / <code>submit</code>，需完成科目映射与授权后启用
                </Descriptions.Item>
                <Descriptions.Item label="云发票 · 正式数电开票">
                  <Tag color="warning">本地预览 / 未接通</Tag> 含 <code>invoice-save-draft</code>、<code>invoice-issue</code>（需独立开票授权与幂等确认）
                </Descriptions.Item>
                <Descriptions.Item label="银行日记账查询">
                  <Tag color="default">待确认授权</Tag> 此前返回 403，目前以手动上传银行流水为主
                </Descriptions.Item>
              </Descriptions>
            </Card>
          ),
        },
      ]}
    />
  );
}
