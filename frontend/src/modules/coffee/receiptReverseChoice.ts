export type ReceiptReverseMode = "invoice" | "stock";

export interface ReverseLinkLike {
  id: number;
  link_kind: string;
  status: string;
  doc_no?: string;
}

export interface ReverseActionAvailabilityInput {
  canWrite: boolean;
  canFinance: boolean;
  hasPurchaseSource: boolean;
  status: string;
}

export interface ReverseActionAvailability {
  showReverse: boolean;
  canReverseInvoice: boolean;
  canReverseStock: boolean;
  invoiceDisabledReason: string;
  stockDisabledReason: string;
}

export interface InvoiceReleaseOutcome {
  linkId: number;
  docNo: string;
  ok: boolean;
  error?: string;
}

export interface InvoiceReleaseFailure {
  linkId: number;
  docNo: string;
  message: string;
}

export interface InvoiceReleaseSummary {
  successCount: number;
  failureCount: number;
  allSucceeded: boolean;
  partialSuccess: boolean;
  failures: InvoiceReleaseFailure[];
}

/** 仅保留可冲销的发票关联：link_kind 为 invoice 且未被解除（含 active 与 pending_confirm）。 */
export function getReversibleInvoiceLinks<T extends ReverseLinkLike>(links: T[] | null | undefined): T[] {
  return (links ?? []).filter((link) => link.link_kind === "invoice" && link.status !== "released");
}

/** 可冲销发票默认全选。 */
export function defaultSelectedInvoiceLinkIds(links: ReverseLinkLike[] | null | undefined): number[] {
  return (links ?? []).map((link) => link.id);
}

/** 根据权限、采购来源绑定和单据状态决定「冲销」入口及两个子项是否可用。 */
export function getReverseActionAvailability(input: ReverseActionAvailabilityInput): ReverseActionAvailability {
  if (input.status === "reversed") {
    return {
      showReverse: input.canWrite,
      canReverseInvoice: false,
      canReverseStock: input.canWrite,
      invoiceDisabledReason: "已冲销单据仅支持恢复草稿",
      stockDisabledReason: input.canWrite ? "" : "无入库操作权限",
    };
  }
  if (input.status !== "posted") {
    return {
      showReverse: false,
      canReverseInvoice: false,
      canReverseStock: false,
      invoiceDisabledReason: "仅已入库单据可冲销",
      stockDisabledReason: "仅已入库单据可冲销",
    };
  }
  const canReverseInvoice = input.canFinance && input.hasPurchaseSource;
  const canReverseStock = input.canWrite;
  const showReverse = canReverseStock || canReverseInvoice;
  let invoiceDisabledReason = "";
  if (!input.canFinance) invoiceDisabledReason = "无财务操作权限";
  else if (!input.hasPurchaseSource) invoiceDisabledReason = "未绑定采购来源";
  const stockDisabledReason = canReverseStock ? "" : "无入库操作权限";
  return {
    showReverse,
    canReverseInvoice,
    canReverseStock,
    invoiceDisabledReason,
    stockDisabledReason,
  };
}

/** 汇总逐张解除发票关联的结果，用于区分全部成功、部分成功和全部失败。 */
export function summarizeInvoiceReleaseResults(outcomes: InvoiceReleaseOutcome[]): InvoiceReleaseSummary {
  const failures: InvoiceReleaseFailure[] = [];
  let successCount = 0;
  for (const outcome of outcomes) {
    if (outcome.ok) {
      successCount += 1;
    } else {
      failures.push({
        linkId: outcome.linkId,
        docNo: outcome.docNo,
        message: outcome.error || "解除关联失败",
      });
    }
  }
  const failureCount = failures.length;
  return {
    successCount,
    failureCount,
    allSucceeded: failureCount === 0 && successCount > 0,
    partialSuccess: successCount > 0 && failureCount > 0,
    failures,
  };
}
