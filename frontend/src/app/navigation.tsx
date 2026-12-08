import type { ReactNode } from "react";

import {
  BankIcon,
  BookIcon,
  BoxIcon,
  ChartBarIcon,
  CheckShieldIcon,
  CoffeeIcon,
  FileTextIcon,
  FinanceIcon,
  LayersIcon,
  LinkIcon,
  OverviewIcon,
  ProjectIcon,
  PulseIcon,
  ReceiptIcon,
  SystemIcon,
  TruckIcon,
  UploadIcon,
  UserIcon,
  WalletIcon,
} from "@/shared/components/Icons";

export interface NavLeafItem {
  path: string;
  label: string;
  icon: ReactNode;
  layer: string;
  stageCode: string;
  columns: string[];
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
    label: "总览",
    icon: <OverviewIcon />,
    defaultPath: "/",
    sections: [
      {
        items: [
          {
            path: "/",
            label: "运行状态",
            icon: <PulseIcon />,
            layer: "Core",
            stageCode: "S0",
            columns: [],
            isSystemHome: true,
          },
          {
            path: "/analytics/overview",
            label: "公司总览",
            icon: <ChartBarIcon />,
            layer: "L6",
            stageCode: "S8",
            columns: ["主体", "业务线", "本期收入", "本期成本", "毛利", "费用", "经营利润"],
          },
          {
            path: "/analytics/project-profit",
            label: "项目利润",
            icon: <ProjectIcon />,
            layer: "L6",
            stageCode: "S8",
            columns: ["项目编码", "项目名称", "收入", "直接成本", "直接费用", "分摊费用", "利润"],
          },
          {
            path: "/analytics/statements",
            label: "财务报表",
            icon: <FileTextIcon />,
            layer: "L6",
            stageCode: "S8",
            columns: ["科目编码", "科目名称", "期初余额", "本期借方", "本期贷方", "期末余额", "子账核对"],
          },
          {
            path: "/analytics/inventory",
            label: "库存分析",
            icon: <BoxIcon />,
            layer: "L6",
            stageCode: "S8",
            columns: ["仓库", "货品编码", "名称", "结存数量", "批次成本", "30天出库", "覆盖天数"],
          },
        ],
      },
    ],
  },
  {
    key: "finance",
    label: "财务",
    icon: <FinanceIcon />,
    defaultPath: "/ledger/accounts",
    sections: [
      {
        groupLabel: "核算",
        items: [
          {
            path: "/ledger/accounts",
            label: "科目期间",
            icon: <LayersIcon />,
            layer: "L2",
            stageCode: "S2",
            columns: ["编码", "科目名称", "类别", "方向", "辅助维度", "状态"],
          },
          {
            path: "/ledger/journals",
            label: "凭证总账",
            icon: <BookIcon />,
            layer: "L2",
            stageCode: "S2",
            columns: ["凭证号", "日期", "期间", "来源", "借方合计", "贷方合计", "状态"],
          },
          {
            path: "/ledger/subledger",
            label: "往来核销",
            icon: <LinkIcon />,
            layer: "L2",
            stageCode: "S2",
            columns: ["类型", "往来单位", "币种", "原币金额", "本位币", "已核销", "未结余额"],
          },
          {
            path: "/ledger/approvals",
            label: "审批关账",
            icon: <CheckShieldIcon />,
            layer: "L2",
            stageCode: "S2",
            columns: ["单号", "类型", "期间", "提交人", "审批人", "状态", "时间"],
          },
        ],
      },
      {
        groupLabel: "业务",
        items: [
          {
            path: "/treasury/bank",
            label: "银行流水",
            icon: <BankIcon />,
            layer: "L3",
            stageCode: "S3",
            columns: ["交易日期", "银行账户", "对方户名", "收支", "金额", "币种", "业务线", "核销状态"],
          },
          {
            path: "/treasury/invoices-in",
            label: "进项发票",
            icon: <ReceiptIcon />,
            layer: "L3",
            stageCode: "S3",
            columns: ["开票日期", "发票号码", "销售方", "未税额", "税额", "价税合计", "认证状态"],
          },
          {
            path: "/treasury/invoices-out",
            label: "销项发票",
            icon: <FileTextIcon />,
            layer: "L3",
            stageCode: "S3",
            columns: ["开票日期", "发票号码", "购买方", "类型", "未税额", "税额", "价税合计"],
          },
          {
            path: "/treasury/expenses",
            label: "费用分摊",
            icon: <WalletIcon />,
            layer: "L3",
            stageCode: "S3",
            columns: ["发生日期", "主体", "费用类别", "金额", "归属项目", "已分摊", "状态"],
          },
          {
            path: "/treasury/advances",
            label: "个人垫付",
            icon: <UserIcon />,
            layer: "L3",
            stageCode: "S3",
            columns: ["付款日期", "垫付人", "实际商家", "金额", "关联应付", "报销状态"],
          },
          {
            path: "/treasury/tax-recon",
            label: "税务对账",
            icon: <ChartBarIcon />,
            layer: "L3",
            stageCode: "S3",
            columns: ["所属期", "纳税主体", "税率", "应税未税额", "开票净额", "当期调整", "未开票余额"],
          },
        ],
      },
    ],
  },
  {
    key: "coffee",
    label: "咖啡",
    icon: <CoffeeIcon />,
    defaultPath: "/coffee/items",
    sections: [
      {
        items: [
          {
            path: "/coffee/items",
            label: "货品档案",
            icon: <CoffeeIcon />,
            layer: "L4",
            stageCode: "S4",
            columns: ["货品编码", "名称", "类型", "单位", "包装配方", "外部SKU数", "状态"],
          },
          {
            path: "/coffee/procurement",
            label: "采购到货",
            icon: <TruckIcon />,
            layer: "L4",
            stageCode: "S4",
            columns: ["单号", "到货日期", "供应商", "仓库", "数量", "入库单价", "金额", "过账状态"],
          },
          {
            path: "/coffee/inventory",
            label: "库存盘点",
            icon: <BoxIcon />,
            layer: "L4",
            stageCode: "S4",
            columns: ["批次号", "入库日期", "仓库", "货品", "初始数量", "剩余数量", "批次单价"],
          },
          {
            path: "/coffee/sales",
            label: "销售明细",
            icon: <FileTextIcon />,
            layer: "L4",
            stageCode: "S5",
            columns: ["订单编号", "渠道", "发货时间", "货品编码", "数量", "实付金额", "订单状态", "出库结转"],
          },
        ],
      },
    ],
  },
  {
    key: "projects",
    label: "项目",
    icon: <ProjectIcon />,
    defaultPath: "/projects/exhibitions",
    sections: [
      {
        items: [
          {
            path: "/projects/exhibitions",
            label: "展会预算",
            icon: <ProjectIcon />,
            layer: "L5",
            stageCode: "S6",
            columns: ["项目编码", "展会名称", "期间", "预算总额", "已发生费用", "执行率", "状态"],
          },
          {
            path: "/projects/samples",
            label: "样品追踪",
            icon: <BoxIcon />,
            layer: "L5",
            stageCode: "S6",
            columns: ["单号", "项目", "货品", "发出数量", "已归还", "实际耗用", "FIFO成本"],
          },
          {
            path: "/projects/alsvid",
            label: "ALSVID",
            icon: <LinkIcon />,
            layer: "L5",
            stageCode: "S7",
            columns: ["事件ID", "类型", "业务单号", "币种", "原币金额", "财务状态", "同步时间"],
          },
        ],
      },
    ],
  },
  {
    key: "foundation",
    label: "系统",
    icon: <SystemIcon />,
    defaultPath: "/evidence/files",
    sections: [
      {
        items: [
          {
            path: "/evidence/files",
            label: "原件中心",
            icon: <FileTextIcon />,
            layer: "L1",
            stageCode: "S1",
            columns: ["文件名", "类别", "SHA-256", "大小", "存储", "上传时间"],
          },
          {
            path: "/evidence/imports",
            label: "数据导入",
            icon: <UploadIcon />,
            layer: "L1",
            stageCode: "S1",
            columns: ["批次号", "模块", "原件", "总行数", "有效行", "异常行", "确认状态"],
          },
          {
            path: "/foundation/master-data",
            label: "主数据",
            icon: <LayersIcon />,
            layer: "L1",
            stageCode: "S1",
            columns: ["编码", "名称", "类型", "税号", "业务线", "状态"],
          },
          {
            path: "/foundation/dictionaries",
            label: "基础字典",
            icon: <BookIcon />,
            layer: "L1",
            stageCode: "S1",
            columns: ["字典类型", "编码", "名称", "小数精度", "税率/汇率", "状态"],
          },
          {
            path: "/foundation/rbac",
            label: "账号权限",
            icon: <CheckShieldIcon />,
            layer: "L1",
            stageCode: "S1",
            columns: ["账号", "姓名", "角色", "状态", "最近活动"],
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
