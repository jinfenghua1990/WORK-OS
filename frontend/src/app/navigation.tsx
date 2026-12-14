import type { ReactNode } from "react";
import {
  AccountBookOutlined,
  AlertOutlined,
  ApartmentOutlined,
  AppstoreOutlined,
  AuditOutlined,
  BankOutlined,
  BarChartOutlined,
  BookOutlined,
  CalendarOutlined,
  CheckCircleOutlined,
  ClusterOutlined,
  CoffeeOutlined,
  CloudUploadOutlined,
  CompassOutlined,
  ContainerOutlined,
  DatabaseOutlined,
  FileDoneOutlined,
  FileProtectOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FundProjectionScreenOutlined,
  InboxOutlined,
  PieChartOutlined,
  ProjectOutlined,
  ReconciliationOutlined,
  SafetyCertificateOutlined,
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
            label: "经营工作台",
            subtitle: "按业务工作簿组织的日常入口：原始凭证、资金、发票、账簿与常用收藏",
            icon: ic(AppstoreOutlined),
            domainKey: "overview",
            domainLabel: "经营总览",
          },
          {
            path: "/cockpit",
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
            path: "/analytics/statements",
            label: "三大财务报表",
            subtitle: "科目余额表、资产负债表与利润表（总账与子账实时核平）",
            icon: ic(AccountBookOutlined),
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
    label: "咖啡项目",
    tag: "L4 供应链",
    icon: ic(CoffeeOutlined),
    defaultPath: "/coffee/items",
    group: "business",
    sections: [
      {
        title: "档案",
        collapsible: true,
        items: [
          {
            path: "/coffee/items",
            label: "货品档案",
            subtitle: "咖啡成品、包材耗材与 SKU",
            icon: ic(CoffeeOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/warehouses",
            label: "仓库档案",
            subtitle: "自有成品仓、工厂耗材仓等仓库的建档与查看",
            icon: ic(InboxOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/recipes",
            label: "预包装配方",
            subtitle: "成品 × 耗材 × 单件用量，成品入库时据此自动扣减包材",
            icon: ic(ContainerOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
        ],
      },
      {
        title: "采购",
        collapsible: true,
        items: [
          {
            path: "/coffee/purchase/receipts",
            label: "采购入库",
            subtitle: "商品到仓后按平台订单号与实收数量建单入库，自动核对公共财务",
            icon: ic(ShoppingCartOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/purchase/records",
            label: "入库记录",
            subtitle: "已入库、草稿与冲销单据台账及财务核对追溯",
            icon: ic(ShoppingOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
        ],
      },
      {
        title: "库存",
        collapsible: true,
        items: [
          {
            path: "/coffee/inventory/finished",
            label: "正品库存",
            subtitle: "咖啡正品按仓库 × SKU 实时结存与简单出库",
            icon: ic(CoffeeOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/inventory/gift",
            label: "赠品库存",
            subtitle: "咖啡赠品按仓库 × SKU 实时结存与简单出库",
            icon: ic(InboxOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/inventory/consumable",
            label: "耗材库存",
            subtitle: "包材耗材按仓库 × SKU 实时结存与简单出库",
            icon: ic(InboxOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/inventory/movements",
            label: "库存流水",
            subtitle: "所有入库、出库、调整与冲销流水明细追溯",
            icon: ic(ContainerOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
        ],
      },
      {
        title: "销售",
        items: [
          {
            path: "/coffee/sales",
            label: "销售单",
            subtitle: "按ERP销售单汇总，点击查看商品明细、实际出库及FIFO成本",
            icon: ic(ShopOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/sales/details",
            label: "销售单明细",
            subtitle: "同一销售数据的全部商品明细，按日期、店铺及订单筛选和导出",
            icon: ic(FileTextOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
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
            domainLabel: "咖啡项目",
          },
          {
            path: "/coffee/invoices-out",
            label: "开具发票（销售销项）",
            subtitle: "接收会计发票池分配给咖啡业务的开具发票；不与销售出库单强制关联",
            icon: ic(FileTextOutlined),
            domainKey: "coffee",
            domainLabel: "咖啡项目",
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
    key: "treasury",
    label: "资金费用",
    tag: "L3 资金流",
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
            label: "银行流水认领",
            subtitle: "公户流水统一收口：智能匹配核销应收应付，不直接确认收入/费用",
            icon: ic(BankOutlined),
            badge: 3,
            domainKey: "treasury",
            domainLabel: "资金费用",
          },
          {
            path: "/treasury/advances",
            label: "个人垫付报销",
            subtitle: "强内控「见票报销」：必须从进项-取得发票勾选已到位发票建单，无票禁建",
            icon: ic(UserSwitchOutlined),
            domainKey: "treasury",
            domainLabel: "资金费用",
          },
        ],
      },
    ],
  },
  {
    key: "tax",
    label: "发票税务",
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
            domainLabel: "发票税务",
          },
          {
            path: "/treasury/invoices-out",
            label: "销项-开具发票",
            subtitle: "全集团开具发票统一收口：B端/电商开票登记、红冲追踪与价税分离",
            icon: ic(FileTextOutlined),
            domainKey: "tax",
            domainLabel: "发票税务",
          },
          {
            path: "/treasury/accountant-pack",
            label: "本月处理清单",
            subtitle: "月度报税、实际出库和缺资料提醒",
            icon: ic(ReconciliationOutlined),
            domainKey: "tax",
            domainLabel: "发票税务",
          },
          {
            path: "/treasury/tax-recon",
            label: "未开票与税务对账",
            subtitle: "申报期应税收入、已开票净额与跨期未开票收入动态调节表",
            icon: ic(ReconciliationOutlined),
            domainKey: "tax",
            domainLabel: "发票税务",
          },
        ],
      },
    ],
  },
  {
    key: "ledger",
    label: "总账核算",
    tag: "L2 账务引擎",
    icon: ic(AuditOutlined),
    defaultPath: "/ledger/approvals",
    group: "finance",
    badge: 2,
    sections: [
      {
        title: "复核审批、总账与关账",
        items: [
          {
            path: "/ledger/approvals",
            label: "双人审批与关账",
            subtitle: "制单/复核岗位强制分离审批队列及会计期间月结硬阻断清单",
            icon: ic(AuditOutlined),
            badge: 2,
            domainKey: "ledger",
            domainLabel: "总账核算",
          },
          {
            path: "/ledger/journals",
            label: "凭证与总分类账",
            subtitle: "刚性借贷平衡校验、红字冲销留痕与业务单据穿透联查",
            icon: ic(BookOutlined),
            domainKey: "ledger",
            domainLabel: "总账核算",
          },
          {
            path: "/ledger/subledger",
            label: "应收应付核销",
            subtitle: "客户 AR 与供应商 AP 独立子账、账龄分布与部分核销明细",
            icon: ic(SwapOutlined),
            domainKey: "ledger",
            domainLabel: "总账核算",
          },
          {
            path: "/ledger/accounts",
            label: "科目体系与期间",
            subtitle: "多层级会计科目表、辅助核算维度（项目/部门/往来）与账期锁",
            icon: ic(ApartmentOutlined),
            domainKey: "ledger",
            domainLabel: "总账核算",
          },
        ],
      },
    ],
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
          {
            path: "/foundation/originals-architecture",
            label: "原始凭证架构",
            subtitle: "原件归档、原始行、业务加工及入账链路追踪",
            icon: ic(FileProtectOutlined),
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
            label: "原始凭证总览",
            subtitle: "统一收件留档（SHA-256 防篡改），表格类原件自动解析、校验与跨文件自动去重",
            icon: ic(FileSearchOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/evidence/bank",
            label: "银行流水原件",
            subtitle: "按导入批次查看完整原始凭证",
            icon: ic(FileSearchOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/evidence/input",
            label: "取得发票（进项）",
            subtitle: "按导入批次查看完整原始凭证",
            icon: ic(FileSearchOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/evidence/output",
            label: "开具发票（销项）",
            subtitle: "按导入批次查看完整原始凭证",
            icon: ic(FileSearchOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/evidence/other",
            label: "其他原始凭证",
            subtitle: "按导入批次查看完整原始凭证",
            icon: ic(FileSearchOutlined),
            domainKey: "system",
            domainLabel: "系统",
          },
          {
            path: "/evidence/imports",
            label: "自动加工与入账复核",
            subtitle: "基于原始凭证自动映射与去重，全量重复自动归档跳过，异常高亮后一键确认入库",
            icon: ic(CloudUploadOutlined),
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
            path: "/foundation/data-rebuild",
            label: "业务数据重建",
            subtitle: "保留原始凭证，先检查影响，再按导入批次事务化重建",
            icon: ic(SwapOutlined),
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
    case "/workbench":
      return "/";
    case "/coffee/inventory":
    case "/coffee/inventory/":
      return "/coffee/inventory/finished";
    case "/coffee/invoices":
      return "/coffee/invoices-in";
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
