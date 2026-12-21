export const accountingTabs = [
  { key: "journals", label: "凭证与总分类账" },
  { key: "monthly-bookkeep", label: "月度规则做账（科目+项目）" },
  { key: "historical", label: "历史凭证核对" },
  { key: "books", label: "完整科目余额表与明细账" },
  { key: "trial", label: "科目发生额试算表" },
  { key: "subledger", label: "应收应付核销" },
  { key: "accounts", label: "科目体系与期间" },
  { key: "approvals", label: "双人审批与关账" },
] as const;

export function accountingTab(search: string) {
  const key = new URLSearchParams(search).get("tab");
  return accountingTabs.find(tab => tab.key === key)?.key ?? "journals";
}

export function accountingPath(key: string) {
  return "/yct/accounting?tab=" + encodeURIComponent(key);
}
