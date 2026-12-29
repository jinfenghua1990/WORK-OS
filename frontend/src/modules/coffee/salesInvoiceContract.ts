import type { SalesOrderLedgerDTO } from "../../shared/api/coffee";

const PLATFORM_LABELS: Record<string, string> = {
  TM: "天猫",
  TB: "淘宝",
  JD: "京东",
  DY: "抖音",
  DW: "得物",
  PDD: "拼多多",
};

export function salesInvoiceContract(order: Pick<SalesOrderLedgerDTO, "order_no" | "source_fields">): string {
  return String(order.source_fields?.["网店订单号"] || order.order_no);
}

export function coffeeSalesInvoiceRemark(shop: string, orderNo: string): string {
  const cleanShop = shop.trim();
  const cleanOrderNo = orderNo.trim();
  if (!cleanShop || !cleanOrderNo) return "";

  const prefixedShop = /^([A-Z0-9]+)\s*[-－]\s*(.+)$/i.exec(cleanShop);
  const platform = prefixedShop ? PLATFORM_LABELS[prefixedShop[1].toUpperCase()] || prefixedShop[1] : "";
  const shopName = prefixedShop ? prefixedShop[2].trim() : cleanShop;
  return `${platform ? `${platform}-` : ""}${shopName}-单号：${cleanOrderNo}`;
}
