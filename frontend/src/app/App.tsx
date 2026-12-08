import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { LayoutShell } from "@/app/LayoutShell";
import { StagePlaceholderPage } from "@/modules/system/StagePlaceholderPage";
import { SystemStatusPage } from "@/modules/system/SystemStatusPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export function App() {
  return (
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          borderRadius: 6,
          fontSize: 13,
        },
      }}
    >
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <Routes>
            <Route element={<LayoutShell />}>
              <Route path="/" element={<SystemStatusPage />} />
              <Route
                path="/foundation"
                element={
                  <StagePlaceholderPage
                    layer="L1 系统基础层"
                    stageLabel="阶段 1"
                    title="系统基础与原始凭证中心"
                    description="包含具名登录、RBAC 权限、审计日志、主体/业务线/往来单位/币种/计量单位/税率字典、原件中心与六段式人工确认导入。"
                    boundaries={[
                      "所有外部文件必须先经过 SHA-256 原件归档并留存原始行 JSONB。",
                      "必须经过人工复核确认，禁止上传文件自动生成正式财务/业务记录。",
                      "预留外部 API 接口规范，阶段 1 不实现跨系统 Token。",
                    ]}
                  />
                }
              />
              <Route
                path="/ledger"
                element={
                  <StagePlaceholderPage
                    layer="L2 财务基础引擎"
                    stageLabel="阶段 2"
                    title="财务核算底座"
                    description="包含标准会计科目、双分录凭证引擎、AR/AP 子账、核销与汇兑损益、双人复核工作流与硬关账控制。"
                    boundaries={[
                      "上层模块必须统一调用 L2 服务记账，严禁直接写凭证表或子账表。",
                      "已过账凭证不可删改，只能红冲；双人复核强制数据库级禁止自审。",
                      "不迁移旧库历史表，期初数据作为附原件的规范期初单据审批入账。",
                    ]}
                  />
                }
              />
              <Route
                path="/treasury"
                element={
                  <StagePlaceholderPage
                    layer="L3 财务业务层"
                    stageLabel="阶段 3"
                    title="资金流水、发票、费用与税务对账"
                    description="包含银行账户与六列流水加工、取得/开具发票（多税率与红冲）、公共费用分摊/撤回、个人垫付报销、电商税务未开票 FIFO 滚存。"
                    boundaries={[
                      "三流分离：流水核销 ≠ 收入确认，发票关联 ≠ 已付款 ≠ 已抵扣。",
                      "取得（进项）与开具（销项）发票严格隔离并强制校验方向。",
                      "个人垫付流水严禁混入公司银行流水池。",
                    ]}
                  />
                }
              />
              <Route
                path="/coffee"
                element={
                  <StagePlaceholderPage
                    layer="L4 经营业务层"
                    stageLabel="阶段 4～5"
                    title="咖啡进销存纯 V2"
                    description="包含货品/耗材主档、包装配方、采购与实际到货、可资本化费用分摊、不可变 FIFO 批次、盘点及 31 列《销售单明细账》。"
                    boundaries={[
                      "以 31 列《销售单明细账》为主数据源，《三源合并》只作校验依据。",
                      "销售明细不作为成本来源；V2 成本只认实际采购入库单与真实到货日耗材领用。",
                      "严禁负库存或无成本静默估算，实物退回与差异走 V2 盘点。",
                    ]}
                  />
                }
              />
              <Route
                path="/projects"
                element={
                  <StagePlaceholderPage
                    layer="L5 项目及外部业务"
                    stageLabel="阶段 6～7"
                    title="展会项目与 ALSVID 对接契约"
                    description="阶段 6 建设展会预算与样品 FIFO 追踪；阶段 7 启用外部事件接口对接 ALSVID-OS，HHZ-* 保持独立运行。"
                    boundaries={[
                      "预算执行独立展示，不混入财务损益。",
                      "ALSVID-OS 保持独立数据库，严禁跨库 SQL JOIN。",
                    ]}
                  />
                }
              />
              <Route
                path="/analytics"
                element={
                  <StagePlaceholderPage
                    layer="L6 经营分析层"
                    stageLabel="阶段 8"
                    title="公司总览与财务/库存报表"
                    description="基于 L2 总账、L4 库存与 L5 项目数据提供公司总览、项目利润、试算平衡、资产负债表、直接法现金流与库存分析。"
                    boundaries={[
                      "只读分析，保证报表与总账、应收应付及库存子账逐项核平。",
                    ]}
                  />
                }
              />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Route>
          </Routes>
        </BrowserRouter>
      </QueryClientProvider>
    </ConfigProvider>
  );
}
