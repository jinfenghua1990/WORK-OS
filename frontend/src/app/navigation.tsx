import type { ReactNode } from "react";
import {
  AccountBookOutlined,
  AuditOutlined,
  BankOutlined,
  BarChartOutlined,
  CoffeeOutlined,
  DashboardOutlined,
  FileDoneOutlined,
  FileSearchOutlined,
  FolderOpenOutlined,
  FundProjectionScreenOutlined,
  ImportOutlined,
  InteractionOutlined,
  LineChartOutlined,
  ProjectOutlined,
  ReconciliationOutlined,
  SafetyCertificateOutlined,
  SettingOutlined,
  ShopOutlined,
  ShoppingCartOutlined,
  SolutionOutlined,
  SwapOutlined,
  TeamOutlined,
  WalletOutlined,
} from "@ant-design/icons";

export interface NavLeafItem {
  path: string;
  label: string;
  icon: ReactNode;
  layer: string;
  stageLabel: string;
  title: string;
  description: string;
  boundaries: string[];
  isSystemHome?: boolean;
}

export interface NavSection {
  groupLabel?: string;
  items: NavLeafItem[];
}

export interface NavGroup {
  key: string;
  label: string;
  icon: ReactNode;
  defaultPath: string;
  sections: NavSection[];
}

export const NAV_GROUPS: NavGroup[] = [
  {
    key: "overview",
    label: "经营总览",
    icon: <DashboardOutlined />,
    defaultPath: "/",
    sections: [
      {
        items: [
          {
            path: "/",
            label: "系统状态与路线",
            icon: <DashboardOutlined />,
            layer: "Core",
            stageLabel: "阶段 0",
            title: "系统状态与实施路线",
            description: "阶段 0 运行底座体检与 0～8 阶段验收总览。",
            boundaries: [],
            isSystemHome: true,
          },
          {
            path: "/analytics/overview",
            label: "公司总览",
            icon: <BarChartOutlined />,
            layer: "L6 经营分析层",
            stageLabel: "阶段 8",
            title: "公司经营总览",
            description: "按经营主体与业务线汇总收入、毛利、费用与资金情况。",
            boundaries: [
              "所有财务数字严格取自 L2 已过账凭证，禁止直接绕过总账拼数。",
              "预估期间与已关账期间明确标识区分。",
            ],
          },
          {
            path: "/analytics/project-profit",
            label: "项目利润",
            icon: <FundProjectionScreenOutlined />,
            layer: "L6 经营分析层",
            stageLabel: "阶段 8",
            title: "展会与项目利润分析",
            description: "按项目展示已过账收入、成本、归集费用、分摊公共费用与利润。",
            boundaries: [
              "预算执行余额单独展示，绝不充当项目利润。",
              "公共费用分摊不改变公司合并费用总额。",
            ],
          },
          {
            path: "/analytics/statements",
            label: "财务报表",
            icon: <LineChartOutlined />,
            layer: "L6 经营分析层",
            stageLabel: "阶段 8",
            title: "试算平衡、资产负债与现金流",
            description: "提供试算平衡表、资产负债表（含子账核平校验）及直接法现金流量表。",
            boundaries: [
              "资产负债表强制比对总账控制科目与 AR/AP/库存子账余额。",
              "内部资金划转单独列示，不计入经营净现金流。",
            ],
          },
          {
            path: "/analytics/inventory",
            label: "库存分析",
            icon: <AuditOutlined />,
            layer: "L6 经营分析层",
            stageLabel: "阶段 8",
            title: "库存周转与单品分析",
            description: "按仓库与 SKU 统计可追溯批次余额成本、30天出库、安全库存与覆盖天数。",
            boundaries: [
              "业务成本严格按采购批次核算，不混同财务总账资产。",
              "不同币种库存分别列示，禁止直接相加。",
            ],
          },
        ],
      },
    ],
  },
  {
    key: "finance",
    label: "财务中心",
    icon: <AccountBookOutlined />,
    defaultPath: "/ledger/accounts",
    sections: [
      {
        groupLabel: "L2 财务基础引擎",
        items: [
          {
            path: "/ledger/accounts",
            label: "会计科目与期间",
            icon: <SettingOutlined />,
            layer: "L2 财务基础引擎",
            stageLabel: "阶段 2",
            title: "标准会计科目与会计期间",
            description: "管理标准会计科目体系及按主体划分的会计期间状态（open / closed）。",
            boundaries: [
              "所有上层模块统一引用标准科目表，禁止自行造科目。",
              "已关账期间只读，任何写操作在服务层硬性阻断。",
            ],
          },
          {
            path: "/ledger/journals",
            label: "凭证与总账",
            icon: <FileDoneOutlined />,
            layer: "L2 财务基础引擎",
            stageLabel: "阶段 2",
            title: "双分录凭证中心",
            description: "管理自动过账凭证、手工调整凭证及规范期初单据，强制借贷平衡与幂等键。",
            boundaries: [
              "已过账凭证不可修改或物理删除，只能生成反向红冲凭证。",
              "货币金额按币种 minor_unit 精度严格校验借贷相等。",
            ],
          },
          {
            path: "/ledger/subledger",
            label: "应收应付核销",
            icon: <ReconciliationOutlined />,
            layer: "L2 财务基础引擎",
            stageLabel: "阶段 2",
            title: "AR/AP 子账与核销引擎",
            description: "统一维护应收、应付、预收、预付及个人垫付应付余额，精确核算已实现汇兑损益。",
            boundaries: [
              "L3/L4/L5 必须通过 L2 SubledgerService 生成与核销往来，禁止直写子账表。",
              "多币种核销必须记录经复核的汇率、日期与来源。",
            ],
          },
          {
            path: "/ledger/approvals",
            label: "双人审批与关账",
            icon: <SafetyCertificateOutlined />,
            layer: "L2 财务基础引擎",
            stageLabel: "阶段 2",
            title: "高风险操作审批与月结关账",
            description: "统一审批银行核销、调整凭证、发票认证、个人垫付、期初单据与期间锁账。",
            boundaries: [
              "数据库级强制 CHECK (approved_by IS NULL OR approved_by <> requested_by)，禁止自审。",
              "存在未过账单据、借贷不平或阻断异常时，拒绝关账。",
            ],
          },
        ],
      },
      {
        groupLabel: "L3 财务业务",
        items: [
          {
            path: "/treasury/bank",
            label: "银行流水",
            icon: <BankOutlined />,
            layer: "L3 财务业务层",
            stageLabel: "阶段 3",
            title: "银行账户与六列标准流水",
            description: "管理企业银行账户、月度对账单余额核对及六列银行流水财务加工与认领核销。",
            boundaries: [
              "原始流水字段不可篡改；财务加工字段在关账后只读。",
              "认领流水只核销往来或暂挂待分类，不直接确认收入费用。",
            ],
          },
          {
            path: "/treasury/invoices-in",
            label: "取得发票(进项)",
            icon: <ImportOutlined />,
            layer: "L3 财务业务层",
            stageLabel: "阶段 3",
            title: "取得发票（进项）台账",
            description: "独立管理进项发票原件归档、六段式批量导入、多税率明细、认证状态与红冲关联。",
            boundaries: [
              "进项与销项入口、原件及方向强校验完全隔离，混入销项票直接拒绝。",
              "发票关联业务应付 ≠ 已付款 ≠ 税局已认证抵扣。",
            ],
          },
          {
            path: "/treasury/invoices-out",
            label: "开具发票(销项)",
            icon: <FileSearchOutlined />,
            layer: "L3 财务业务层",
            stageLabel: "阶段 3",
            title: "开具发票（销项）台账",
            description: "独立管理销项蓝字与红字发票、购买方归集、多税率拆分与业务应收关联。",
            boundaries: [
              "红字发票必须关联原蓝票，禁止超额红冲。",
              "开票月份不等同于业务收入确认月份或收款日期。",
            ],
          },
          {
            path: "/treasury/expenses",
            label: "经营费用与分摊",
            icon: <WalletOutlined />,
            layer: "L3 财务业务层",
            stageLabel: "阶段 3",
            title: "经营费用与公共费用分摊",
            description: "登记人民币经营费用并支持公共费用按同主体项目分批分摊及未关账撤回。",
            boundaries: [
              "费用分摊与撤回调用 L2 生成维度重分类凭证，公司合并总额不变。",
              "已归属项目的费用不可再次作为公共费用分摊。",
            ],
          },
          {
            path: "/treasury/advances",
            label: "个人垫付报销",
            icon: <SolutionOutlined />,
            layer: "L3 财务业务层",
            stageLabel: "阶段 3",
            title: "个人垫付与公账报销",
            description: "管理员工代付新费用或代付供应商应付，报销状态完全由公账银行核销金额驱动。",
            boundaries: [
              "个人银行卡流水绝不混入公司银行流水池。",
              "代付已有供应商应付时仅转移债权，不重复记成本或费用。",
            ],
          },
          {
            path: "/treasury/tax-recon",
            label: "电商税务对账",
            icon: <ReconciliationOutlined />,
            layer: "L3 财务业务层",
            stageLabel: "阶段 3",
            title: "电商税务对账与未开票余额",
            description: "核对平台月度经营数据、应税销售额与开票净额，维护已申报未开票余额 FIFO 滚存。",
            boundaries: [
              "未开票余额仅在申报原件归档并确认后滚动，负数超额强制阻断。",
              "已确认月度税务快照不可覆盖。",
            ],
          },
        ],
      },
    ],
  },
  {
    key: "coffee",
    label: "咖啡业务",
    icon: <CoffeeOutlined />,
    defaultPath: "/coffee/items",
    sections: [
      {
        items: [
          {
            path: "/coffee/items",
            label: "货品与耗材档案",
            icon: <CoffeeOutlined />,
            layer: "L4 经营业务层",
            stageLabel: "阶段 4",
            title: "货品、耗材主档与包装配方",
            description: "维护咖啡成品/耗材档案、外部平台 SKU 映射与成品包装消耗配方。",
            boundaries: [
              "含包装成品需显式标记 mode=none，防止重复扣减耗材。",
              "货品单价精度支持 6 位小数，数量按 UOM 小数位校验。",
            ],
          },
          {
            path: "/coffee/procurement",
            label: "采购与实际到货",
            icon: <ShoppingCartOutlined />,
            layer: "L4 经营业务层",
            stageLabel: "阶段 4",
            title: "咖啡采购订单与实际到货入库",
            description: "管理采购承诺单、实际到货入库单（唯一成本来源）及可资本化运费分摊。",
            boundaries: [
              "采购订单不增加库存、不生成应付；只有实际到货单才入库并驱动 L2 应付。",
              "成品入库按真实入库日触发耗材 FIFO 领用并计入包装费用。",
            ],
          },
          {
            path: "/coffee/inventory",
            label: "FIFO 库存与盘点",
            icon: <ShopOutlined />,
            layer: "L4 经营业务层",
            stageLabel: "阶段 4",
            title: "不可变 FIFO 批次与库存盘点",
            description: "追踪采购入库批次余额、不可变库存流水及盘盈/盘亏（含实物退回）调整。",
            boundaries: [
              "严禁负库存或无成本批次静默估算。",
              "盘点差异经复核后调用 L2 生成存货损益凭证。",
            ],
          },
          {
            path: "/coffee/sales",
            label: "销售单明细账",
            icon: <FileDoneOutlined />,
            layer: "L4 经营业务层",
            stageLabel: "阶段 5",
            title: "31 列《销售单明细账》与出库结转",
            description: "通过六段式确认导入 31 列销售明细账，过滤有效订单扣减 FIFO 并结转销售成本。",
            boundaries: [
              "以《销售单明细账》为主数据源，《三源合并》只作校验依据。",
              "销售表自带成本绝不进入 V2 库存或成本核算；仅已完成与发货在途出库。",
            ],
          },
        ],
      },
    ],
  },
  {
    key: "projects",
    label: "展会与外部",
    icon: <ProjectOutlined />,
    defaultPath: "/projects/exhibitions",
    sections: [
      {
        items: [
          {
            path: "/projects/exhibitions",
            label: "展会项目与预算",
            icon: <ProjectOutlined />,
            layer: "L5 项目及外部业务",
            stageLabel: "阶段 6",
            title: "展会项目档案与分类预算",
            description: "维护展会项目主档、分类预算上限，并汇总项目直接费用与公共分摊费用。",
            boundaries: [
              "预算执行对比独立展示，预算余额不计入实际损益。",
            ],
          },
          {
            path: "/projects/samples",
            label: "展会样品追踪",
            icon: <InteractionOutlined />,
            layer: "L5 项目及外部业务",
            stageLabel: "阶段 6",
            title: "样品 FIFO 发出与归还",
            description: "记录展会样品按 FIFO 批次发出、完好归还冲回成本及实际耗用处置。",
            boundaries: [
              "归还样品必须按原 FIFO 批次成本恢复库存并冲回项目样品费用。",
            ],
          },
          {
            path: "/projects/alsvid",
            label: "ALSVID 财务对接",
            icon: <SwapOutlined />,
            layer: "L5 项目及外部业务",
            stageLabel: "阶段 7",
            title: "ALSVID-OS 外部事件与财务核销联动",
            description: "阶段 7 启用：通过幂等 API 接收 ALSVID 业务事件并回传银行/发票核销状态。",
            boundaries: [
              "与 ALSVID-OS 保持双库独立，严禁跨库 SQL JOIN。",
              "阶段 1～6 仅保留接口契约，财务底座验收通过后再正式对接。",
            ],
          },
        ],
      },
    ],
  },
  {
    key: "foundation",
    label: "系统与原件",
    icon: <SettingOutlined />,
    defaultPath: "/evidence/files",
    sections: [
      {
        items: [
          {
            path: "/evidence/files",
            label: "原始凭证中心",
            icon: <FolderOpenOutlined />,
            layer: "L1 系统基础层",
            stageLabel: "阶段 1",
            title: "SHA-256 不可变原件中心",
            description: "集中管理所有上传原始文件（本地存储 / Cloudflare R2），校验 SHA-256 去重与完整性。",
            boundaries: [
              "所有业务与财务单据必须关联真实原件记录。",
              "原件一经归档不可覆盖或静默删除。",
            ],
          },
          {
            path: "/evidence/imports",
            label: "六段式导入管道",
            icon: <ImportOutlined />,
            layer: "L1 系统基础层",
            stageLabel: "阶段 1",
            title: "原始数据标准化与人工确认管道",
            description: "执行「原始文件 → 原始行 → 字段映射 → 标准草稿 → 人工确认 → 正式入库」闭环。",
            boundaries: [
              "必须经过人工复核并签核确认，禁止上传 Excel 后直接写入正式账表。",
              "原始行 JSONB 永久保留，支持重新映射生成草稿。",
            ],
          },
          {
            path: "/foundation/master-data",
            label: "主体·业务线·往来",
            icon: <TeamOutlined />,
            layer: "L1 系统基础层",
            stageLabel: "阶段 1",
            title: "经营主体、业务线与往来单位",
            description: "维护法人主体、业务线（咖啡/ALSVID/展会/公共）及客户/供应商/员工主档。",
            boundaries: [
              "往来单位统一按归一化税号校验防重。",
              "主体与业务线作为全系统数据隔离与核算维度。",
            ],
          },
          {
            path: "/foundation/dictionaries",
            label: "币种·单位·税率",
            icon: <SettingOutlined />,
            layer: "L1 系统基础层",
            stageLabel: "阶段 1",
            title: "币种、计量单位与税率字典",
            description: "配置 ISO 币种及辅币小数位、计量单位小数位与带税务依据的税率版本。",
            boundaries: [
              "货币精度与数量精度由字典驱动，禁止硬编码或 float 运算。",
            ],
          },
          {
            path: "/foundation/rbac",
            label: "账号·权限·审计",
            icon: <SafetyCertificateOutlined />,
            layer: "L1 系统基础层",
            stageLabel: "阶段 1",
            title: "具名登录、RBAC 权限与操作审计",
            description: "管理内部具名用户、角色授权及不可篡改的操作前后审计日志。",
            boundaries: [
              "所有审批人与操作人必须从服务端会话派生，禁止接口自填冒名。",
              "阶段 1 仅做内部认证，外部 API Token 留待阶段 7。",
            ],
          },
        ],
      },
    ],
  },
];

export const ALL_NAV_ITEMS: NavLeafItem[] = NAV_GROUPS.flatMap((group) =>
  group.sections.flatMap((section) => section.items),
);

export function findActiveNavGroup(pathname: string): NavGroup {
  return (
    NAV_GROUPS.find((group) =>
      group.sections.some((section) =>
        section.items.some((item) => item.path === pathname),
      ),
    ) ?? NAV_GROUPS[0]
  );
}
