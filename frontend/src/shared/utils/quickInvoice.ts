export type QuickInvoiceParams = {
  contract?: string | null;
  buyer?: string | null;
  taxId?: string | null;
  total?: string | number | null;
  qty?: string | number | null;
  source?: string | null;
  receiverName?: string | null;
  email?: string | null;
  phone?: string | null;
  salesOrderId?: number | null;
};

/**
 * Build an internal SPA link straight to 开票管理 -> 立即开票 with optional prefill fields.
 */
export function buildQuickInvoiceUrl(params: QuickInvoiceParams = {}): string {
  const qs = new URLSearchParams();
  if (params.contract && String(params.contract).trim()) qs.set("contract", String(params.contract).trim());
  if (params.buyer && String(params.buyer).trim()) qs.set("buyer", String(params.buyer).trim());
  if (params.taxId && String(params.taxId).trim()) qs.set("taxId", String(params.taxId).trim());
  if (params.receiverName && String(params.receiverName).trim()) qs.set("receiverName", String(params.receiverName).trim());
  if (params.email && String(params.email).trim()) qs.set("email", String(params.email).trim());
  if (params.phone && String(params.phone).trim()) qs.set("phone", String(params.phone).trim());
  if (params.total !== undefined && params.total !== null && String(params.total).trim()) {
    const n = Number(params.total);
    if (Number.isFinite(n) && n > 0) {
      qs.set("total", n.toFixed(2));
    }
  }
  if (params.qty !== undefined && params.qty !== null && String(params.qty).trim()) {
    const n = Number(params.qty);
    if (Number.isFinite(n) && n > 0) {
      qs.set("qty", String(n));
    }
  }
  if (params.source && String(params.source).trim()) qs.set("source", String(params.source).trim());
  if (params.salesOrderId && Number.isInteger(params.salesOrderId) && params.salesOrderId > 0) {
    qs.set("salesOrderId", String(params.salesOrderId));
  }
  const query = qs.toString();
  return query ? `/lemon/invoice/issue?${query}` : "/lemon/invoice/issue";
}

export function resolveCoffeeInvoiceLine(
  amount: number | null,
  rawQty: string | number | null | undefined,
): { qty: number; inputAmount: number | null; unitPrice: number | null } {
  const parsed = Number(String(rawQty ?? "").trim());
  const qty = Number.isFinite(parsed) && parsed > 0 ? parsed : 1;
  return {
    qty,
    inputAmount: amount,
    unitPrice: amount !== null ? amount / qty : null,
  };
}

export function formatInvoicePreviewItemName(itemName: string, classificationShortName: string): string {
  const name = itemName.trim();
  const shortName = classificationShortName.trim().replace(/^\*+|\*+$/g, "");
  if (!shortName) return name;
  let productName = name;
  while (productName.startsWith("*")) {
    const end = productName.indexOf("*", 1);
    if (end < 0) break;
    productName = productName.slice(end + 1).trimStart();
  }
  return productName ? `*${shortName}*${productName}` : `*${shortName}*`;
}

export const LEMON_CLOUD_WEB_URL = "https://www.ningmengyun.com";

/**
 * Copy an original invoice number (if provided) and open LemonCloud web portal
 * so the user can initiate red-letter invoicing / confirmation sheet manually.
 */
export async function copyAndOpenLemonRedRush(
  invoiceNo?: string | null,
  onNotify?: (message: string) => void,
): Promise<void> {
  const clean = (invoiceNo || "").trim();
  if (clean && typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(clean);
    } catch {
      // clipboard permission denied; still open portal
    }
  }
  window.open(LEMON_CLOUD_WEB_URL, "_blank", "noopener,noreferrer");
  if (onNotify) {
    onNotify(
      clean
        ? `已复制原发票号 ${clean}，请在柠檬云云发票「红票管理 / 已开发票 → 红冲」中办理；完成后同步回 WORK-OS 自动对冲。`
        : "已打开柠檬云官网，请进入云发票「红票管理 / 已开发票 → 红冲」办理。",
    );
  }
}
