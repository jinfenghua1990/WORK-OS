import type { ReactNode } from "react";
import {
  AccountBookOutlined,
  AlertOutlined,
  ApartmentOutlined,
  AuditOutlined,
  BankOutlined,
  BarChartOutlined,
  BookOutlined,
  CalendarOutlined,
  CheckCircleOutlined,
  ClusterOutlined,
  CoffeeOutlined,
  CompassOutlined,
  ContainerOutlined,
  DatabaseOutlined,
  FileDoneOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FundProjectionScreenOutlined,
  HomeOutlined,
  InboxOutlined,
  PieChartOutlined,
  ProjectOutlined,
  ReconciliationOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  ShopOutlined,
  ShoppingCartOutlined,
  ShoppingOutlined,
  SplitCellsOutlined,
  SwapOutlined,
  UserSwitchOutlined,
  WalletOutlined,
} from "@ant-design/icons";
import { createElement } from "react";

export interface NavItem {
  path: string;
  label: string;
  subtitle: string;
  icon: ReactNode;
  badge?: number;
  domainKey: string;
  domainLabel: string;
}

export interface NavSection {
  title?: string;
  /** 可点击展开/收起的二级分组（如咖啡项目下的「采购」） */
  collapsible?: boolean;
  items: NavItem[];
}

/**
 * 一级导航的板块分组：用于在顶栏用分隔线把「总览 / 业务项目 / 财务 / 系统」区隔开，
 * 避免业务线入口与财务模块入口挤在一起难以辨认。
 */
export type NavGroup = "overview" | "business" | "finance" | "system";

export interface NavDomain {
  key: string;
  label: string;
  tag: string;
  icon: ReactNode;
  defaultPath: string;
  badge?: number;
  group: NavGroup;
  hiddenInTopBar?: boolean;
  sections: NavSection[];
}

const ic = (Comp: React.ComponentType) => createElement(Comp);

export const NAV_DOMAINS: NavDomain[] = [
  {
    key: "overview",
    label: "经营总览",
    tag: "",
    icon: ic(CompassOutlined),
    defaultPath: "/",
    group: "overview",
    sections: [
      {
        title: "常用功能",
        items: [
          {
            path: "/",
            label: "经营驾驶舱",
            subtitle: "集团实时营收、资金池余额、今日待办直达与月结就绪度",
            icon: ic(FundProjectionScreenOutlined),
            domainKey: "overview",
            domainLabel: "经营总览",
          },
          {
            path: "/analytics/overview",
            label: "多业务损益总览",
            subtitle: "咖啡项目、自行车项目与会务项目收入、毛利及费用核对",
            icon: ic(PieChartOutlined),
            domainKey: "overview",
            domainLabel: "经营总览",
          },
          {
            path: "/analytics/project-profit",
            label: "项目利润核算",
            subtitle: "单会议/单专项收入、直接成本与分摊费用净利",
            icon: ic(BarChartOutlined),
            domainKey: "overview",
            domainLabel: "经营总览",
          },
          {
            path: "/analytics/inventory",
            label: "库存周转分析",
            subtitle: "各仓生豆/烘焙豆/包材批次余量、库龄结构与可售覆盖天数",
            icon: ic(InboxOutlined),
            domainKey: "overview",
            domainLabel: "经营总览",
          },
        ],
      },
    ],
  },
  {
    key: "coffee",
    label: "B2C 咖啡项目",
    tag: "L4 供应链",
    icon: ic(CoffeeOutlined),
    defaultPath: "/coffee/items",
    group: "business",
    sections: [
      {
        title: "基础档案",
        collapsible: true,
        items: [
          {
            path: "/coffee/items",
            label: "货品档案",
            subtitle: "咖啡成品、包材耗材与 SKU",
            icon: ic(CoffeeOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/warehouses",
            label: "仓库档案",
            subtitle: "自有成品仓、工厂耗材仓等仓库的建档与查看",
            icon: ic(InboxOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
      {
        title: "采购管理",
        collapsible: true,
        items: [
          {
            path: "/coffee/purchase/receipts",
            label: "采购入库",
            subtitle: "商品到仓后按平台订单号与实收数量建单入库，自动核对公共财务",
            icon: ic(ShoppingCartOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/purchase/records",
            label: "入库记录",
            subtitle: "已入库、草稿与冲销单据台账及财务核对追溯",
            icon: ic(ShoppingOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
      {
        title: "库存管理",
        collapsible: true,
        items: [
          {
            path: "/coffee/inventory/finished",
            label: "正品库存",
            subtitle: "咖啡正品按仓库 × SKU 实时结存与简单出库",
            icon: ic(CoffeeOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/inventory/gift",
            label: "赠品库存",
            subtitle: "咖啡赠品按仓库 × SKU 实时结存与简单出库",
            icon: ic(InboxOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/inventory/consumable",
            label: "耗材库存",
            subtitle: "包材耗材按仓库 × SKU 实时结存与简单出库",
            icon: ic(InboxOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/inventory/movements",
            label: "库存流水",
            subtitle: "所有入库、出库、调整与冲销流水明细追溯",
            icon: ic(ContainerOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
      {
        title: "销售管理",
        collapsible: true,
        items: [
          {
            path: "/coffee/sales",
            label: "销售单",
            subtitle: "按ERP销售单汇总，点击查看商品明细、实际出库及FIFO成本",
            icon: ic(ShopOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/sales/details",
            label: "销售单明细",
            subtitle: "同一销售数据的全部商品明细，按日期、店铺及订单筛选和导出",
            icon: ic(FileTextOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
      {
        title: "发票收件箱",
        collapsible: true,
        items: [
          {
            path: "/coffee/invoices-in",
            label: "取得发票（采购进项）",
            subtitle: "接收会计发票池分配给咖啡业务的取得发票，领取后用于采购核对",
            icon: ic(FileDoneOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/invoices-out",
            label: "开具发票（销售销项）",
            subtitle: "接收会计发票池分配给咖啡业务的开具发票；不与销售出库单强制关联",
            icon: ic(FileTextOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
      {
        title: "经营分析",
        collapsible: true,
        items: [
          {
            path: "/coffee/analytics/turnover",
            label: "库存周转",
            subtitle: "正品与耗材消耗速度、库存周转及预计可用天数",
            icon: ic(BarChartOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
          {
            path: "/coffee/analytics/profit",
            label: "成本与利润",
            subtitle: "采购金额分析、SKU 自动成本核算与销售毛利汇总",
            icon: ic(PieChartOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
      {
        title: "B2B 业务",
        collapsible: true,
        items: [
          {
            path: "/coffee/quotation",
            label: "B2B 报价单",
            subtitle: "客户报价单样板，支持打印及导出 PDF",
            icon: ic(FileTextOutlined),
            domainKey: "coffee",
            domainLabel: "B2C 咖啡项目",
          },
        ],
      },
    ],
  },
  {
    key: "projects",
    label: "会务项目",
    tag: "L5 会务",
    icon: ic(ProjectOutlined),
    defaultPath: "/projects/meetings/calendar",
    group: "business",
    sections: [
      {
        title: "项目工作区",
        items: [
          {
            path: "/projects/meetings/calendar",
            label: "会议日历",
            subtitle: "按月查看会务档期，自动汇总会议关联的合同、预算、费用、发票、任务与参与人",
            icon: ic(CalendarOutlined),
            domainKey: "projects",
            domainLabel: "会务项目",
          },
          {
            path: "/projects/exhibitions",
            label: "会务清单",
            subtitle: "会务项目统一入口；双击项目进入独立工作区，合同、发票、收付款和费用在项目内归集",
            icon: ic(ProjectOutlined),
            domainKey: "projects",
            domainLabel: "会务项目",
          },
          {
            path: "/projects/exhibitions/invoices-in",
            label: "取得发票",
            subtitle: "会务发票池 · 进项：查看已归属到会务业务的待领取取得发票，并领取到项目",
            icon: ic(FileDoneOutlined),
            domainKey: "projects",
            domainLabel: "会务项目",
          },
          {
            path: "/projects/exhibitions/invoices-out",
            label: "开具发票",
            subtitle: "会务发票池 · 销项：查看已归属到会务业务的待领取开具发票，并领取到项目",
            icon: ic(FileTextOutlined),
            domainKey: "projects",
            domainLabel: "会务项目",
          },
          {
            path: "/projects/exhibitions/team",
            label: "团队与个人费用",
            subtitle: "管理不属于具体项目合同的团队公共费用与个人报销",
            icon: ic(UserSwitchOutlined),
            domainKey: "projects",
            domainLabel: "会务项目",
          },
        ],
      },
    ],
  },
  {
    key: "bike",
    label: "自行车项目",
    tag: "L5 ALSVID",
    icon: ic(ClusterOutlined),
    defaultPath: "/projects/alsvid",
    group: "business",
    sections: [
      {
        title: "ALSVID 业务与财务对接",
        items: [
          {
            path: "/projects/alsvid",
            label: "ALSVID 业务对接",
            subtitle: "通过标准幂等接口接收 ALSVID-OS 收入成本事件并入账核对",
            icon: ic(ClusterOutlined),
            domainKey: "bike",
            domainLabel: "自行车项目",
          },
          {
            path: "/external/boundaries",
            label: "独立系统边界台账",
            subtitle: "ALSVID-OS 与 HHZ 系列独立运行边界声明（严禁跨库直连）",
            icon: ic(SwapOutlined),
            domainKey: "bike",
            domainLabel: "自行车项目",
          },
          {
            path: "/projects/alsvid/invoices",
            label: "ALSVID 发票收件箱",
            subtitle: "自行车业务线专属发票收件箱：成本与费用票据直接归属本项目",
            icon: ic(InboxOutlined),
            domainKey: "bike",
            domainLabel: "自行车项目",
          },
        ],
      },
    ],
  },
  {
    key: "shared",
    label: "公共分摊",
    tag: "L3 公共费用",
    icon: ic(SplitCellsOutlined),
    defaultPath: "/shared/invoices",
    group: "business",
    sections: [
      {
        title: "公共费用与共同成本",
        items: [
          {
            path: "/shared/invoices",
            label: "公共分摊发票",
            subtitle: "房租、物流、推广等共同费用发票统一归到公共分摊，不进入项目领取池",
            icon: ic(ApartmentOutlined),
            domainKey: "shared",
            domainLabel: "公共分摊",
          },
          {
            path: "/treasury/expenses",
            label: "费用归集与分摊",
            subtitle: "公共房租、物流、推广费按规则分摊至咖啡/会务/自行车各项目",
            icon: ic(WalletOutlined),
            domainKey: "shared",
            domainLabel: "公共分摊",
          },
        ],
      },
    ],
  },
  {
    key: "yct",
    label: "业财税票",
    tag: "新",
    icon: ic(ReconciliationOutlined),
    defaultPath: "/yct/overview",
    group: "finance",
    sections: [
      {
        title: "一体化工作台",
        items: [
          {
            path: "/yct/overview",
            label: "业务总览",
            subtitle: "经营汇总、咖啡成本利润与月度异常（复用实时数据）",
            icon: ic(CompassOutlined),
            domainKey: "yct",
            domainLabel: "业财税票",
          },
          {
            path: "/yct/invoices",
            label: "发票中心",
            subtitle: "统一发票池：进销项台账、分配认领与发票对账",
            icon: ic(FileDoneOutlined),
            domainKey: "yct",
            domainLabel: "业财税票",
          },
          {
            path: "/yct/finance",
            label: "财务中心",
            subtitle: "银行流水、个人垫付、经营费用及三方对账",
            icon: ic(BankOutlined),
            domainKey: "yct",
            domainLabel: "业财税票",
          },
          {
            path: "/yct/accounting",
            label: "会计中心",
            subtitle: "凭证总账、历史凭证、试算表、往来核销与关账",
            icon: ic(BookOutlined),
            domainKey: "yct",
            domainLabel: "业财税票",
          },
          {
            path: "/yct/tax",
            label: "税务中心",
            subtitle: "未开票收入与税务对账、月度处理清单与底稿",
            icon: ic(AuditOutlined),
            domainKey: "yct",
            domainLabel: "业财税票",
          },
          {
            path: "/yct/connect",
            label: "财税对接",
            subtitle: "柠檬云财务、云开票及 Skill 实测能力状态",
            icon: ic(SwapOutlined),
            domainKey: "yct",
            domainLabel: "业财税票",
          },
        ],
      },
    ],
  },
  {
    key: "tax",
    label: "发票",
    tag: "L3 票据流",
    icon: ic(FileDoneOutlined),
    defaultPath: "/treasury/invoices-in",
    group: "finance",
    sections: [
      {
        title: "进销项发票与税务调节",
        items: [
          {
            path: "/treasury/invoices-in",
            label: "进项-取得发票",
            subtitle: "全集团取得发票统一收口：认证勾选、项目归属、三单匹配与进项税转出",
            icon: ic(FileDoneOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/treasury/invoices-out",
            label: "销项-开具发票",
            subtitle: "全集团开具发票统一收口：B端/电商开票登记、红冲追踪与价税分离",
            icon: ic(FileTextOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/treasury/invoices-assignment",
            label: "发票分配",
            subtitle: "分配发票至业务线并查看归属状态",
            icon: ic(SwapOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
        ],
      },
      {
        title: "云发票（开票系统）",
        items: [
          {
            path: "/lemon/invoice",
            label: "首页",
            subtitle: "云发票概览、蓝/红字开票汇总与近 12 个月开票趋势",
            icon: ic(HomeOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/issue",
            label: "开票管理",
            subtitle: "立即开票（数电普通发票 / 增值税专用发票开具与预览）",
            icon: ic(FileDoneOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/red",
            label: "红票管理",
            subtitle: "销项红字发票查询与红蓝对冲核销入口",
            icon: ic(AlertOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/query",
            label: "发票查询",
            subtitle: "已开发票查询（复用销项-开具发票台账）",
            icon: ic(FileSearchOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/customers",
            label: "客户信息",
            subtitle: "购方客户检索（柠檬云客户库）与主数据跳转",
            icon: ic(UserSwitchOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/items",
            label: "项目信息",
            subtitle: "开票商品/服务税收分类编码预设与赋码验证",
            icon: ic(ProjectOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/extras",
            label: "附加信息",
            subtitle: "常用开票备注与附加信息模板管理",
            icon: ic(ContainerOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
          {
            path: "/lemon/invoice/settings",
            label: "设置",
            subtitle: "正式开票通道开关、认证状态与绑定销方诊断",
            icon: ic(SettingOutlined),
            domainKey: "tax",
            domainLabel: "发票",
          },
        ],
      },
    ],
  },
  {
    key: "financial_reconciliation",
    label: "财务对账",
    tag: "",
    icon: ic(ReconciliationOutlined),
    defaultPath: "/finance-reconciliation",
    group: "finance",
    sections: [{
      title: "财务对账中心",
      items: [
        { path: "/finance-reconciliation", label: "对账总览", subtitle: "按主体与月份查看核对情况", icon: ic(ReconciliationOutlined), domainKey: "financial_reconciliation", domainLabel: "财务对账" },
        { path: "/finance-reconciliation/bank", label: "银行对账", subtitle: "核对银行对账单与流水", icon: ic(BankOutlined), domainKey: "financial_reconciliation", domainLabel: "财务对账" },
        { path: "/finance-reconciliation/receivables", label: "往来对账", subtitle: "核对应收应付余额", icon: ic(SwapOutlined), domainKey: "financial_reconciliation", domainLabel: "财务对账" },
        { path: "/finance-reconciliation/invoices", label: "发票对账", subtitle: "核对进销项发票", icon: ic(FileDoneOutlined), domainKey: "financial_reconciliation", domainLabel: "财务对账" },
        { path: "/finance-reconciliation/business", label: "业务对账", subtitle: "进入业务核对", icon: ic(ProjectOutlined), domainKey: "financial_reconciliation", domainLabel: "财务对账" },
        { path: "/finance-reconciliation/monthly", label: "月度结账", subtitle: "查看月结检查", icon: ic(CalendarOutlined), domainKey: "financial_reconciliation", domainLabel: "财务对账" },
      ],
    }],
  },
  {
    key: "treasury",
    label: "财务中心",
    tag: "",
    icon: ic(BankOutlined),
    defaultPath: "/treasury/bank",
    group: "finance",
    badge: 3,
    sections: [
      {
        title: "公户资金、费用与垫付",
        items: [
          {
            path: "/treasury/bank",
            label: "银行流水分配",
            subtitle: "公户流水统一收口：智能匹配核销应收应付，不直接确认收入/费用",
            icon: ic(BankOutlined),
            badge: 3,
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
          {
            path: "/treasury/advances",
            label: "个人垫付报销",
            subtitle: "强内控「见票报销」：必须从进项-取得发票勾选已到位发票建单，无票禁建",
            icon: ic(UserSwitchOutlined),
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
        ],
      },
      {
        title: "复核审批、总账与关账",
        items: [
          {
            path: "/ledger/approvals",
            label: "双人审批与关账",
            subtitle: "制单/复核岗位强制分离审批队列及会计期间月结硬阻断清单",
            icon: ic(AuditOutlined),
            badge: 2,
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
          {
            path: "/ledger/historical",
            label: "历史凭证台账",
            subtitle: "查询历史凭证及分录，保留来源与红字金额",
            icon: ic(BookOutlined),
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
          {
            path: "/ledger/journals",
            label: "凭证与总分类账",
            subtitle: "刚性借贷平衡校验、红字冲销留痕与业务单据穿透联查",
            icon: ic(BookOutlined),
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
          {
            path: "/ledger/subledger",
            label: "应收应付核销",
            subtitle: "客户 AR 与供应商 AP 独立子账、账龄分布与部分核销明细",
            icon: ic(SwapOutlined),
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
          {
            path: "/finance/reports",
            label: "科目发生额试算表",
            subtitle: "按主体与期间查看已过账凭证发生额",
            icon: ic(AccountBookOutlined),
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
          {
            path: "/ledger/accounts",
            label: "科目体系与期间",
            subtitle: "多层级会计科目表、辅助核算维度（项目/部门/往来）与账期锁",
            icon: ic(ApartmentOutlined),
            domainKey: "treasury",
            domainLabel: "财务中心",
          },
        ],
      },
    ],
  },
  {
    key: "monthly_finance",
    label: "每月财务数据",
    tag: "",
    icon: ic(CalendarOutlined),
    defaultPath: "/treasury/accountant-pack",
    group: "finance",
    sections: [{
      title: "月度财务",
      items: [
        {
          path: "/treasury/accountant-pack",
          label: "本月处理清单",
          subtitle: "月度报税、实际出库和缺资料提醒",
          icon: ic(ReconciliationOutlined),
          domainKey: "monthly_finance",
          domainLabel: "每月财务数据",
        },
        {
          path: "/analytics/statements",
          label: "三大财务报表",
          subtitle: "科目余额表、资产负债表与利润表",
          icon: ic(AccountBookOutlined),
          domainKey: "monthly_finance",
          domainLabel: "每月财务数据",
        },
        {
          path: "/treasury/tax-recon",
          label: "未开票与税务对账",
          subtitle: "申报期应税收入、已开票净额与跨期未开票收入动态调节表",
          icon: ic(ReconciliationOutlined),
          domainKey: "monthly_finance",
          domainLabel: "每月财务数据",
        },
      ],
    }],
  },
  {
    key: "accounting_suite",
    label: "标准会计",
    tag: "框架",
    icon: ic(BookOutlined),
    defaultPath: "/accounting/overview",
    group: "finance",
    hiddenInTopBar: true,
    sections: [
      {
        title: "一、总览与建账",
        items: [
          {
            path: "/accounting/overview",
            label: "会计模块全景图",
            subtitle: "一张图看懂标准财会软件 7 大模块、已有能力与缺口",
            icon: ic(CompassOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/setup",
            label: "建账与科目期初",
            subtitle: "会计准则、科目表、期初余额与柠檬云科目对齐",
            icon: ic(ClusterOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
      {
        title: "二、日常凭证",
        collapsible: true,
        items: [
          {
            path: "/accounting/vouchers",
            label: "凭证录入与审核",
            subtitle: "复式记账凭证、借贷平衡校验、审核与过账",
            icon: ic(BookOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/voucher-templates",
            label: "智能凭证模板",
            subtitle: "业务单据/发票/流水一键自动生成模拟凭证（待补齐）",
            icon: ic(SplitCellsOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
      {
        title: "三、出纳与往来",
        collapsible: true,
        items: [
          {
            path: "/accounting/cashier",
            label: "银行与现金日记账",
            subtitle: "银行流水分配、现金收付与月末余额调节",
            icon: ic(BankOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/ar-ap",
            label: "应收应付往来",
            subtitle: "客户欠款、供应商欠款、核销与账龄分析",
            icon: ic(WalletOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
      {
        title: "四、发票与税务",
        collapsible: true,
        items: [
          {
            path: "/accounting/invoices",
            label: "进销项发票管理",
            subtitle: "取得/开具发票、查重、红冲与原件归档",
            icon: ic(FileTextOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/tax",
            label: "税务申报与计提",
            subtitle: "增值税、附加税、所得税测算与未开票核对",
            icon: ic(AuditOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
      {
        title: "五、成本与资产",
        collapsible: true,
        items: [
          {
            path: "/accounting/inventory-cost",
            label: "存货与成本核算",
            subtitle: "采购入库、FIFO 出库成本、BOM 耗材与毛利",
            icon: ic(ContainerOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/fixed-assets",
            label: "固定资产与折旧",
            subtitle: "资产卡片台账、每月自动计提折旧与摊销（待补齐）",
            icon: ic(ApartmentOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/payroll",
            label: "薪酬与五险一金",
            subtitle: "工资表、社保公积金、个税计提与发放（待补齐）",
            icon: ic(UserSwitchOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
      {
        title: "六、期末结账与报表",
        collapsible: true,
        items: [
          {
            path: "/accounting/closing",
            label: "期末结转与结账",
            subtitle: "月结检查、结转损益（本年利润）与关账锁定",
            icon: ic(CalendarOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
          {
            path: "/accounting/reports",
            label: "财务报表中心",
            subtitle: "科目余额表、资产负债表、利润表与现金流量表",
            icon: ic(BarChartOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
      {
        title: "七、交付柠檬云",
        collapsible: true,
        items: [
          {
            path: "/accounting/lemon-sync",
            label: "柠檬云同步与交付",
            subtitle: "历史凭证核对、资料导出与数电开票衔接",
            icon: ic(SwapOutlined),
            domainKey: "accounting_suite",
            domainLabel: "标准会计",
          },
        ],
      },
    ],
  },
  {
    key: "tax_integration",
    label: "财税对接",
    tag: "",
    icon: ic(SwapOutlined),
    defaultPath: "/lemon/finance",
    group: "finance",
    sections: [{
      title: "柠檬云",
      items: [
        {
          path: "/lemon/finance",
          label: "柠檬云财务",
          subtitle: "历史账套只读查询、科目映射与本地凭证核对",
          icon: ic(AccountBookOutlined),
          domainKey: "tax_integration",
          domainLabel: "财税对接",
        },
      ],
    }],
  },
  {
    key: "system",
    label: "系统",
    tag: "L1 底座",
    icon: ic(DatabaseOutlined),
    defaultPath: "/foundation/storage-architecture",
    group: "system",
    sections: [
      {
        title: "系统架构",
        items: [
          {
            path: "/foundation/storage-architecture",
            label: "系统架构",
            subtitle: "Cloud Run 运行拓扑、Supabase 双库、R2 数据流向、开发备份及容量预警规划",
            icon: ic(ApartmentOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
        ],
      },
      {
        title: "原始凭证",
        collapsible: true,
        items: [
          {
            path: "/evidence/files",
            label: "原始凭证中心",
            subtitle: "按月查看归档情况、导入文件和核对原件",
            icon: ic(FileSearchOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/foundation/data-rebuild",
            label: "数据清理与重建",
            subtitle: "按原件分类手动清理加工数据，保留原始凭证与基础档案",
            icon: ic(SwapOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
        ],
      },
      {
        title: "主数据与权限内控",
        items: [
          {
            path: "/foundation/master-data",
            label: "客商与仓库主数据",
            subtitle: "法人主体、客户、供应商、仓库及银行账户统一编码档案",
            icon: ic(DatabaseOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/foundation/dictionaries",
            label: "币种税率与精度",
            subtitle: "金额NUMERIC(20,4)、单价6位、汇率8位及单位精度(整件0位/称重4位)",
            icon: ic(CheckCircleOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/foundation/audit",
            label: "不可变审计流",
            subtitle: "敏感操作全链路具名留痕，DB 触发器禁止删改审计日志",
            icon: ic(AuditOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/foundation/users",
            label: "账户与权限",
            subtitle: "账号、RBAC 角色与项目范围授权统一配置，制单与复核岗位隔离",
            icon: ic(SafetyCertificateOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
        ],
      },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV_DOMAINS.flatMap((d) =>
  d.sections.flatMap((s) => s.items),
);

export function canonicalPath(pathname: string): string {
  const path = pathname.split("?")[0];
  switch (path) {
    case "/foundation/originals-architecture":
    case "/evidence/bank":
    case "/evidence/input":
    case "/evidence/output":
    case "/evidence/other":
    case "/evidence/upload":
    case "/evidence/imports":
    case "/evidence/review":
    case "/evidence/history":
      return "/evidence/files";
    case "/cockpit":
    case "/workbench":
      return "/";
    case "/coffee/inventory":
    case "/coffee/inventory/":
      return "/coffee/inventory/finished";
    case "/coffee/procurement":
    case "/coffee/purchase/finished":
    case "/coffee/purchase/consumable":
      return "/coffee/purchase/receipts";
    default:
      return path;
  }
}

export function findNavItem(pathname: string): NavItem {
  const clean = canonicalPath(pathname);
  return ALL_NAV_ITEMS.find((item) => item.path === clean) ?? ALL_NAV_ITEMS[0];
}

export function findDomainByPath(pathname: string): NavDomain {
  const clean = canonicalPath(pathname);
  return (
    NAV_DOMAINS.find((d) =>
      d.sections.some((s) => s.items.some((i) => i.path === clean)),
    ) ?? NAV_DOMAINS[0]
  );
}

export { AlertOutlined };

