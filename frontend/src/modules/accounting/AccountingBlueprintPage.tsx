import { Alert, Button, Card, Col, Descriptions, Row, Space, Steps, Tag, Typography } from "antd";

type ModuleStatus = "ready" | "partial" | "planned";

interface ExistingLink {
  label: string;
  path: string;
}

interface AccountingModuleInfo {
  path: string;
  group: string;
  title: string;
  status: ModuleStatus;
  statusLabel: string;
  plainSummary: string;
  whyNeeded: string;
  workflow: string[];
  haveNow: string[];
  missingNow: string[];
  links: ExistingLink[];
}

const STATUS_COLORS: Record<ModuleStatus, string> = {
  ready: "success",
  partial: "processing",
  planned: "default",
};

export const ACCOUNTING_MODULES: AccountingModuleInfo[] = [
  {
    path: "/accounting/setup",
    group: "一、总览与建账",
    title: "建账与科目期初",
    status: "partial",
    statusLabel: "部分具备（缺期初余额）",
    plainSummary: "就像开新账本的第一页：定好会计准则、记账月份、用哪些会计科目，以及上个月/去年底每个科目还剩多少钱。",
    whyNeeded: "没有正确的「期初余额」和科目映射，后面所有报表（资产负债表、科目余额表）都算不平。",
    workflow: ["确认经营主体与会计准则", "导入/对齐会计科目表", "录入或从柠檬云同步期初余额", "期初借贷试算平衡"],
    haveNow: ["经营主体、币种、税率与会计期间管理", "本地科目表及柠檬云 184 个科目只读拉取", "柠檬云科目映射页面"],
    missingNow: ["期初余额录入/从柠檬云余额表一键初始化", "184 个云端科目的人工映射确认"],
    links: [
      { label: "科目体系与期间", path: "/ledger/accounts" },
      { label: "柠檬云科目映射", path: "/lemon/finance" },
    ],
  },
  {
    path: "/accounting/vouchers",
    group: "二、日常凭证",
    title: "凭证录入与审核",
    status: "ready",
    statusLabel: "核心已具备",
    plainSummary: "每一笔业务发生后，翻译成「借方科目 / 贷方科目 / 金额」的记账凭证，是所有账簿和报表的源头。",
    whyNeeded: "保证每一笔钱、货、票、费用都有借必有贷、借贷必相等，且可追溯到原始单据。",
    workflow: ["新增/生成凭证（附原始单据）", "自动校验借贷平衡", "复核审核与过账", "红字冲销/修改留痕"],
    haveNow: ["复式记账凭证引擎（借贷平衡校验、幂等防重）", "双人审批与关账机制", "已导入 572 张柠檬云历史凭证用于参考核对"],
    missingNow: ["更贴近会计操作习惯的凭证列表汇总与批量审核界面"],
    links: [
      { label: "凭证与总分类账", path: "/ledger/journals" },
      { label: "历史凭证台账", path: "/ledger/historical" },
      { label: "双人审批与关账", path: "/ledger/approvals" },
    ],
  },
  {
    path: "/accounting/voucher-templates",
    group: "二、日常凭证",
    title: "智能凭证模板",
    status: "ready",
    statusLabel: "已接通智能做账",
    plainSummary: "把销售单、采购单、发票、银行流水、报销单按规则一键变成会计凭证，不用会计一张张手工录入。",
    whyNeeded: "这就是 WORK-OS 相比柠檬云最大的效率优势——系统把重复记账自动做完，会计只需复核确认。",
    workflow: ["选择月份与业务类型", "按模板规则预览待生成凭证", "检查科目映射与借贷平衡", "批量生成草稿凭证"],
    haveNow: ["月度智能做账引擎（进销项发票/电子客票/银行流水/工资社保折旧模板）", "红/黄/绿三色数据完整度体检与一键直达补齐", "借贷平衡校验、幂等防重与科目+项目双维度"],
    missingNow: ["无阻塞项，日常在「待处理与月度智能做账」直接使用"],
    links: [
      { label: "待处理与智能做账", path: "/yct/accounting?tab=monthly-bookkeep" },
      { label: "咖啡销售单", path: "/coffee/sales" },
      { label: "银行流水认领", path: "/treasury/bank" },
    ],
  },
  {
    path: "/accounting/cashier",
    group: "三、出纳与往来",
    title: "银行与现金日记账",
    status: "ready",
    statusLabel: "核心已具备",
    plainSummary: "管住公司每天真金白银的进出：银行流水导入、认领用途（是谁付的/付给谁/干什么），核对账上余额和银行余额是否一致。",
    whyNeeded: "防止漏记收付款、重复报销，确保账实相符。",
    workflow: ["导入银行对账单流水", "逐笔认领业务归属与往来单位", "与银行月末余额调节对账", "生成收付款凭证"],
    haveNow: ["银行流水导入与去重归档", "流水认领与银行对账页面", "个人垫付报销台账"],
    missingNow: ["现金日记账（若有现金收付）", "银行流水以手动上传 WORK-OS 为准"],
    links: [
      { label: "银行流水认领", path: "/treasury/bank" },
      { label: "银行对账", path: "/finance-reconciliation/bank" },
      { label: "个人垫付报销", path: "/treasury/advances" },
    ],
  },
  {
    path: "/accounting/ar-ap",
    group: "三、出纳与往来",
    title: "应收应付往来",
    status: "partial",
    statusLabel: "部分具备",
    plainSummary: "专门记录「客户还欠我们多少钱（应收）」和「我们还欠供应商多少钱（应付）」，以及核销进度和账龄。",
    whyNeeded: "业务做大了容易搞混哪些订单收完钱、哪些采购还没付尾款。",
    workflow: ["挂账（应收/应付单）", "收付款认领核销", "输出往来余额表与账龄", "与财务总账对账"],
    haveNow: ["应收应付核销模块", "往来对账入口"],
    missingNow: ["按客户/供应商维度的账龄分析表（30/60/90天）", "预收/预付自动提醒"],
    links: [
      { label: "应收应付核销", path: "/ledger/subledger" },
      { label: "往来对账", path: "/finance-reconciliation/receivables" },
    ],
  },
  {
    path: "/accounting/invoices",
    group: "四、发票与税务",
    title: "进销项发票管理",
    status: "ready",
    statusLabel: "核心已具备",
    plainSummary: "管理「收到的发票（进项）」和「开出去的发票（销项）」，包括发票查重、红冲、PDF 原件归档以及和业务单据关联。",
    whyNeeded: "进项发票关系到能抵扣多少税，销项发票关系到要交多少税，必须和账务严丝合缝。",
    workflow: ["导入/采集进销项发票与原件", "按项目/业务线分配归属", "核对红冲、作废与金额差异", "关联销售/采购单与凭证"],
    haveNow: ["进项/销项发票台账与税务双表 Excel 导入", "发票分配与发票对账页面", "柠檬云单张发票只读预览"],
    missingNow: ["进销项批量采票与 PDF 原件自动拉取", "正式数电开票授权接入"],
    links: [
      { label: "进项-取得发票", path: "/treasury/invoices-in" },
      { label: "销项-开具发票", path: "/treasury/invoices-out" },
      { label: "发票分配", path: "/treasury/invoices-assignment" },
    ],
  },
  {
    path: "/accounting/tax",
    group: "四、发票与税务",
    title: "税务申报与计提",
    status: "partial",
    statusLabel: "部分具备",
    plainSummary: "每月/每季把增值税、城建税/教育费附加、印花税、企业所得税算清楚，核对「未开票收入」，并做计提凭证。",
    whyNeeded: "避免漏报税、多交税，或报表收入和报税收入对不上引发税务预警。",
    workflow: ["汇总本期销项/进项与未开票收入", "测算增值税与附加税", "生成月末税费计提凭证", "导出申报底稿核对"],
    haveNow: ["未开票与税务对账表"],
    missingNow: ["增值税/附加税/企业所得税自动测算表", "一键生成计提税费凭证", "纳税申报底稿归档"],
    links: [
      { label: "未开票与税务对账", path: "/treasury/tax-recon" },
    ],
  },
  {
    path: "/accounting/inventory-cost",
    group: "五、成本与资产",
    title: "存货与成本核算",
    status: "ready",
    statusLabel: "核心已具备（特色强项）",
    plainSummary: "管清楚正品、赠品、耗材的「进货单价、结存数量、卖出多少成本」，按先进先出（FIFO）准确算出毛利。",
    whyNeeded: "电商和咖啡贸易最容易虚增利润或算错成本，这一块是 WORK-OS 已经做得最扎实的核心能力。",
    workflow: ["货品档案建档", "采购入库（含耗材 BOM 扣减）", "确认销售出库（禁负库存）", "FIFO 结转主营业务成本"],
    haveNow: ["正品/赠品/耗材全流程库存与 FIFO 批次", "BOM 包材扣减与严禁负库存出库", "入库前预检拦截与三层数据清理"],
    missingNow: ["月末发出商品与财务存货科目余额一键对平表"],
    links: [
      { label: "货品档案", path: "/coffee/items" },
      { label: "正品库存", path: "/coffee/inventory/finished" },
      { label: "成本与利润", path: "/coffee/analytics/profit" },
    ],
  },
  {
    path: "/accounting/fixed-assets",
    group: "五、成本与资产",
    title: "固定资产与折旧",
    status: "ready",
    statusLabel: "已接通总账",
    plainSummary: "记录电脑、咖啡机、办公设备、车辆等长期资产；每个月自动分摊一点费用（叫「折旧」），不用一次性算进当月成本。",
    whyNeeded: "如果公司有大额设备/装修/无形资产，标准财务软件都必须每月自动计提折旧或摊销。",
    workflow: ["登记资产卡片（原值、年限、残值率）", "每月自动计算本月折旧额", "一键生成折旧凭证", "资产清理/报废登记"],
    haveNow: ["暂未建设（可在科目体系里先配置累计折旧科目）"],
    missingNow: ["固定资产卡片台账", "按月自动折旧与无形资产/长期待摊费用摊销"],
    links: [
      { label: "科目体系与期间", path: "/ledger/accounts" },
    ],
  },
  {
    path: "/accounting/payroll",
    group: "五、成本与资产",
    title: "薪酬与五险一金",
    status: "ready",
    statusLabel: "已接通总账",
    plainSummary: "登记员工每月工资、绩效、社保、公积金和个税，自动生成「计提工资 + 发放工资 + 代缴社保个税」凭证。",
    whyNeeded: "工资和社保通常是企业最固定的大额支出，需要准确计入对应部门/项目的费用。",
    workflow: ["导入/录入月度工资表", "区分公司承担与个人代扣部分", "生成计提工资与五险一金凭证", "核对银行代发流水"],
    haveNow: ["暂未建设（目前相关支出通过银行流水和费用记录归集）"],
    missingNow: ["工资表台账与导入", "计提/发放/个税社保自动生成凭证"],
    links: [
      { label: "银行流水认领", path: "/treasury/bank" },
    ],
  },
  {
    path: "/accounting/closing",
    group: "六、期末结账与报表",
    title: "期末结转与结账",
    status: "partial",
    statusLabel: "部分具备",
    plainSummary: "每个月底的「收尾检查」：把收入和费用全部清零结转到「本年利润」，检查借贷、库存、发票、流水全部没问题后「关账锁定」。",
    whyNeeded: "防止下个月误改上个月的历史账务，保证财务数据按月定稿可审计。",
    workflow: ["月结前检查清单（流水/发票/库存）", "自动结转损益（本年利润）", "试算平衡核对", "确认关账锁定期间"],
    haveNow: ["双人审批与期间关账锁定", "月度结账检查与本月处理清单"],
    missingNow: ["一键自动生成「结转损益」凭证", "反结账审批与完整月结健康度评分"],
    links: [
      { label: "本月处理清单", path: "/treasury/accountant-pack" },
      { label: "月度结账", path: "/finance-reconciliation/monthly" },
      { label: "双人审批与关账", path: "/ledger/approvals" },
    ],
  },
  {
    path: "/accounting/reports",
    group: "六、期末结账与报表",
    title: "财务报表中心",
    status: "partial",
    statusLabel: "部分具备（需补齐三大报表）",
    plainSummary: "老板和会计最终要看的成绩单：资产负债表（有多少家底）、利润表（赚了多少钱）、现金流量表（口袋里有多少真钱）。",
    whyNeeded: "既能给老板做经营决策，也是报税和跟柠檬云最终核对账平不平的标准。",
    workflow: ["按期间汇总期初+本期发生+期末", "生成完整科目余额表", "自动取数生成三大报表", "与柠檬云历史报表逐项比对"],
    haveNow: ["科目发生额试算表（仅本期发生额）", "三大报表入口框架"],
    missingNow: ["含期初/期末余额的完整科目余额表", "资产负债表 / 利润表 / 现金流量表自动取数公式", "总账 / 明细账查询导出"],
    links: [
      { label: "科目发生额试算表", path: "/finance/reports" },
      { label: "财务对账总览", path: "/finance-reconciliation" },
    ],
  },
  {
    path: "/accounting/lemon-sync",
    group: "七、交付柠檬云",
    title: "柠檬云同步与交付",
    status: "partial",
    statusLabel: "只读查询（连接状态以实际为准）",
    plainSummary: "WORK-OS 内核对凭证和科目，通过柠檬云财务只读查询对照历史账套。",
    whyNeeded: "保留原始凭证和核对依据，方便会计复核。",
    workflow: ["校验本期科目映射与借贷平衡", "核对凭证及资料", "会计在柠檬云复核入账", "回查云端凭证与开票结果"],
    haveNow: ["柠檬云财务只读查询与历史账套导入", "云财务只读；正式开票尚未接通", "已拆出「柠檬云财务」与「柠檬云开票」独立页面"],
    missingNow: ["一键导出柠檬云标准凭证导入 Excel", "历史与正式账簿核对", "数电开票草稿/正式开票授权接入"],
    links: [
      { label: "柠檬云财务", path: "/lemon/finance" },
      { label: "柠檬云开票", path: "/lemon/invoice" },
    ],
  },
];

const GROUP_ORDER = [
  "一、总览与建账",
  "二、日常凭证",
  "三、出纳与往来",
  "四、发票与税务",
  "五、成本与资产",
  "六、期末结账与报表",
  "七、交付柠檬云",
];

export default function AccountingBlueprintPage({
  path,
  onNavigate,
}: {
  path: string;
  onNavigate: (target: string) => void;
}) {
  const cleanPath = path.replace(/\/+$/, "") || "/accounting/overview";
  const current = ACCOUNTING_MODULES.find((m) => m.path === cleanPath);

  if (!current || cleanPath === "/accounting/overview") {
    const readyCount = ACCOUNTING_MODULES.filter((m) => m.status === "ready").length;
    const partialCount = ACCOUNTING_MODULES.filter((m) => m.status === "partial").length;
    const plannedCount = ACCOUNTING_MODULES.filter((m) => m.status === "planned").length;

    return (
      <Space direction="vertical" size="middle" style={{ display: "flex" }}>
        <Card size="small" title="标准财会软件全景框架">
          <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
            这一整个一级菜单是专门按中国标准财会软件（如柠檬云 / 金蝶 / 用友）拆出来的清晰框架，方便你一眼看懂做账到底包含哪 7 大块、每一块干什么、我们现在已经有什么、还缺什么。原来的业务和财务菜单完全不动。
          </Typography.Paragraph>
          <Space wrap style={{ marginBottom: 12 }}>
            <Tag color="success">核心已具备：{readyCount} 项</Tag>
            <Tag color="processing">部分具备：{partialCount} 项</Tag>
            <Tag color="default">待补齐框架：{plannedCount} 项</Tag>
          </Space>
          <Steps
            size="small"
            current={1}
            items={[
              { title: "建账与期初" },
              { title: "凭证与模板" },
              { title: "出纳 / 往来 / 发票" },
              { title: "成本 / 资产 / 薪酬" },
              { title: "结账与报表" },
              { title: "推柠檬云 / 导出" },
            ]}
          />
        </Card>

        {GROUP_ORDER.map((group) => {
          const items = ACCOUNTING_MODULES.filter((m) => m.group === group);
          return (
            <Card key={group} size="small" title={group}>
              <Row gutter={[12, 12]}>
                {items.map((item) => (
                  <Col key={item.path} xs={24} md={12}>
                    <Card
                      size="small"
                      type="inner"
                      title={item.title}
                      extra={<Tag color={STATUS_COLORS[item.status]}>{item.statusLabel}</Tag>}
                    >
                      <Typography.Paragraph style={{ marginBottom: 8 }}>
                        {item.plainSummary}
                      </Typography.Paragraph>
                      <Space wrap>
                        <Button size="small" type="primary" ghost onClick={() => onNavigate(item.path)}>
                          查看说明与缺口
                        </Button>
                        {item.links.slice(0, 2).map((lnk) => (
                          <Button key={lnk.path} size="small" onClick={() => onNavigate(lnk.path)}>
                            进入：{lnk.label}
                          </Button>
                        ))}
                      </Space>
                    </Card>
                  </Col>
                ))}
              </Row>
            </Card>
          );
        })}
      </Space>
    );
  }

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card
        size="small"
        title={`${current.group} · ${current.title}`}
        extra={
          <Space>
            <Tag color={STATUS_COLORS[current.status]}>{current.statusLabel}</Tag>
            <Button size="small" onClick={() => onNavigate("/accounting/overview")}>
              返回全景框架
            </Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="这一块是干什么的（大白话版）"
          description={current.plainSummary}
        />
        <Descriptions size="small" bordered column={1}>
          <Descriptions.Item label="为什么需要">{current.whyNeeded}</Descriptions.Item>
          <Descriptions.Item label="标准做账步骤">
            <Steps
              size="small"
              current={-1}
              items={current.workflow.map((w) => ({ title: w }))}
              style={{ marginTop: 4 }}
            />
          </Descriptions.Item>
          <Descriptions.Item label="我们系统目前已有">
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {current.haveNow.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </Descriptions.Item>
          <Descriptions.Item label="下一步需要补齐">
            <ul style={{ margin: 0, paddingLeft: 18 }}>
              {current.missingNow.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </Descriptions.Item>
        </Descriptions>
      </Card>

      {current.links.length > 0 && (
        <Card size="small" title="快速进入现有相关功能">
          <Space wrap>
            {current.links.map((lnk) => (
              <Button key={lnk.path} type="primary" onClick={() => onNavigate(lnk.path)}>
                {lnk.label}
              </Button>
            ))}
          </Space>
        </Card>
      )}
    </Space>
  );
}
