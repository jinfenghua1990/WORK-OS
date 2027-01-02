import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Checkbox, Input, Modal, Popconfirm, Space, Switch, Table, Tag, Tooltip, Typography } from "antd";
import { apiFetch, notifyCoffeeInvoiceLinksChanged } from "../../shared/api/client";
import { BalanceStatusBadge } from "../../shared/components/BalanceStatusBadge";
import { l1Api } from "../../shared/api/l1";
import type { DirectGoodsReceiptDTO } from "../../shared/api/coffee";
import { l3Api, type InvoicePreviewDTO } from "../../shared/api/l3";
import { InvoicePreview } from "../treasury/InvoicePreview";
import { sumCents, toCents } from "../../shared/utils/money";
import {
  allocateProportionalLineCents,
  buildInvoiceClaimPairs,
  centsOf,
  defaultRepriceChecked,
  distributeFullInvoiceBudget,
  distributeInvoiceBudget,
  summarizeClaimBalance,
  validateManualLineOverrides,
} from "./purchaseInvoiceAllocation";

type SupplierInvoice = {
  id: number; invoice_no: string; issue_date: string; counterparty_name: string; item_summary: string;
  total: string; version: number; tax_status: string; is_red: boolean; original_invoice_no?: string;
  allocations: { business_line_id: number }[]; business_line_name?: string; legacy_only: boolean;
  red_offset_status: string; claim_status: string; assignment_status: string;
};

type PoolRow = {
  assignment?: SupplierInvoice;
  disabledReason?: string;
  origin?: string;
  id: number;
  invoice_id: number;
  invoice_no: string;
  issue_date: string;
  counterparty_name: string;
  item_summary: string;
  coffee_allocated_amount?: string;
  coffee_linked_amount?: string;
  coffee_available_amount?: string;
  coffee_purchase_links?: { link_id?: number; source_id: number; order_no?: string; amount: string }[];
};

type OrderLine = {
  id: number;
  receiptId: number;
  receiptNo: string;
  lineNo: number;
  skuCode: string;
  itemName: string;
  qtyReceived: string;
  uomCode: string;
  unitCost: string;
  lineCostTotal: number;
};

/** 一张采购订单（同一采购来源可能对应多张入库单，合并为一行避免重复占用可关联余额）。 */
type PurchaseOrder = {
  sourceId: number;
  orderNo: string;
  supplier: string;
  orderDate: string;
  purchaseCost: number;
  linkedInvoice: number;
  remaining: number;
  statuses: string[];
  lines: OrderLine[];
};

type BatchResponse = {
  ok: boolean;
  claims: {
    link_id: number;
    allocation_id: number;
    invoice_id: number;
    invoice_no: string;
    source_id: number;
    order_no: string;
    amount: string;
  }[];
  repriced: {
    purchase_source_id: number;
    old_purchase_amount: string;
    new_purchase_amount: string;
    adjustment_journal_ids: number[];
    archive_gl_skipped_delta: string;
  }[];
};

type BatchSummary = {
  claims: { orderNo: string; invoiceNo: string; amount: string }[];
  repriced: {
    orderNo: string;
    oldAmount: string;
    newAmount: string;
    journalCount: number;
    archiveSkippedDelta: string;
  }[];
  remainingInvoiceCents: number;
};

const root = "/api/v1/business-bridge/project";
const msg = (e: unknown) => (e instanceof Error ? e.message : "操作失败");
const round2 = (n: number) => Math.round(n * 100) / 100;
const money = (n: number) => n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function buildOrders(receipts: DirectGoodsReceiptDTO[]): PurchaseOrder[] {
  const map = new Map<number, PurchaseOrder & { hasSummaryCost: boolean }>();
  for (const r of receipts) {
    if (!r.purchase_source_id) continue;
    const lineTotalCents = sumCents(r.lines.map((line) => line.line_cost_total));
    const hasSummaryCost = r.finance_summary?.purchase_cost_amount != null;
    const costCents = hasSummaryCost ? toCents(r.finance_summary!.purchase_cost_amount) : lineTotalCents;
    const cost = Number(costCents) / 100;
    const linked = Number(toCents(r.finance_summary?.invoice_amount)) / 100;
    const orderLines: OrderLine[] = r.lines.map((line) => ({
      id: line.id,
      receiptId: r.id,
      receiptNo: r.receipt_no,
      lineNo: line.line_no,
      skuCode: line.sku_code,
      itemName: line.item_name,
      qtyReceived: line.qty_received,
      uomCode: line.uom_code,
      unitCost: line.unit_cost,
      lineCostTotal: Number(toCents(line.line_cost_total)) / 100,
    }));
    const existing = map.get(r.purchase_source_id);
    if (existing) {
      if (hasSummaryCost) {
        existing.purchaseCost = Math.max(existing.hasSummaryCost ? existing.purchaseCost : 0, cost);
        existing.hasSummaryCost = true;
      } else if (!existing.hasSummaryCost) {
        existing.purchaseCost = Number(toCents(existing.purchaseCost) + lineTotalCents) / 100;
      }
      existing.linkedInvoice = Math.max(existing.linkedInvoice, linked);
      existing.remaining = Math.max(0, Number(toCents(existing.purchaseCost) - toCents(existing.linkedInvoice)) / 100);
      if (!existing.supplier) existing.supplier = (r.supplier_name || "").trim();
      if (!existing.orderDate && r.order_date) existing.orderDate = r.order_date;
      if (!existing.statuses.includes(r.status)) existing.statuses.push(r.status);
      for (const ln of orderLines) {
        if (!existing.lines.some((x) => x.id === ln.id)) existing.lines.push(ln);
      }
    } else {
      map.set(r.purchase_source_id, {
        sourceId: r.purchase_source_id,
        orderNo: r.platform_order_no || r.erp_receipt_no || r.receipt_no,
        supplier: (r.supplier_name || "").trim(),
        orderDate: r.order_date || "",
        purchaseCost: cost,
        linkedInvoice: linked,
        remaining: Math.max(0, round2(cost - linked)),
        statuses: [r.status],
        lines: orderLines,
        hasSummaryCost,
      });
    }
  }
  // 自动分配时优先满足最早的采购订单
  return [...map.values()]
    .map(({ hasSummaryCost: _, ...order }) => order)
    .sort(
      (a, b) => (a.orderDate || "9999-12-31").localeCompare(b.orderDate || "9999-12-31") || a.orderNo.localeCompare(b.orderNo),
    );
}

export default function PurchaseInvoiceClaimModal({ receipts, onClose, onSaved, canAssign }: {
  canAssign: boolean;
  receipts: DirectGoodsReceiptDTO[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const entityId = receipts[0]?.entity_id;
  const [orders, setOrders] = useState<PurchaseOrder[]>(() => buildOrders(receipts));
  const [line, setLine] = useState<number>();
  const [rows, setRows] = useState<PoolRow[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  // Per-order reprice checkbox override keyed by `${sourceId}:${dir}` where dir is 'over' | 'under'
  const [repriceToggle, setRepriceToggle] = useState<Record<string, boolean>>({});
  // Per-order manual line allocation toggle and raw line input map
  const [manualSplitOrders, setManualSplitOrders] = useState<Record<number, boolean>>({});
  const [manualLineAmounts, setManualLineAmounts] = useState<Record<number, Record<number, string>>>({});
  const [expandedOrderIds, setExpandedOrderIds] = useState<number[]>([]);
  const [search, setSearch] = useState("");
  const suppliers = useMemo(() => Array.from(new Set(orders.map((o) => o.supplier).filter(Boolean))), [orders]);
  const supplier = suppliers.length === 1 ? suppliers[0] : "";
  const [ruleEnabled, setRuleEnabled] = useState<boolean>();
  const [ruleBusy, setRuleBusy] = useState(false);
  const [ruleError, setRuleError] = useState("");
  useEffect(() => {
    let current = true;
    setRuleEnabled(undefined);
    setRuleError("");
    if (!canAssign || !supplier || !line || !entityId) return;
    const params = new URLSearchParams({entity_id: String(entityId), business_line_id: String(line), supplier});
    apiFetch<{enabled:boolean}>(root + "/coffee-supplier-rule?" + params)
      .then(r => { if (current) setRuleEnabled(r.enabled); })
      .catch(e => { if (current) setRuleError(msg(e)); });
    return () => { current = false; };
  }, [canAssign, supplier, line, entityId]);

  async function toggleRule() {
    if (ruleBusy || ruleEnabled === undefined || !line) return;
    setRuleBusy(true);
    setRuleError("");
    try {
      const result = await apiFetch<{enabled:boolean}>(root + "/coffee-supplier-rule", {
        method: "PUT", body: JSON.stringify({entity_id: entityId, business_line_id: line, supplier, enabled: !ruleEnabled}),
      });
      setRuleEnabled(result.enabled);
    } catch (e) { setRuleError(msg(e)); }
    finally { setRuleBusy(false); }
  }
  const [onlySupplier, setOnlySupplier] = useState<boolean>(Boolean(supplier));
  const [fallbackNotice, setFallbackNotice] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [error, setError] = useState("");
  const [batchSummary, setBatchSummary] = useState<BatchSummary | null>(null);
  const [preview, setPreview] = useState<{ row: PoolRow; data: InvoicePreviewDTO | null; loading: boolean; error: string } | null>(null);
  async function previewInvoice(row: PoolRow) {
    setPreview({ row, data: null, loading: true, error: "" });
    try {
      const data = await l3Api.invoiceFacePreview(row.invoice_id);
      setPreview(current => current?.row.id === row.id ? { row, data, loading: false, error: "" } : current);
    } catch (e) {
      setPreview(current => current?.row.id === row.id ? { row, data: null, loading: false, error: msg(e) } : current);
    }
  }
  const pageSize = 100;

  const fetchRows = useCallback(async (lineId: number, after: number, filterSupplier: string) => {
    const q = new URLSearchParams({
      entity_id: String(entityId),
      business_line_id: String(lineId),
      direction: "input",
      claim: "unclaimed",
      after_id: String(after),
      limit: String(pageSize),
    });
    if (filterSupplier) q.set("counterparty", filterSupplier);
    return apiFetch<PoolRow[]>(root + "/inbox?" + q.toString());
  }, [entityId]);

  const loadPool = useCallback(async (lineId: number, filter: string) => {
    const available = await fetchRows(lineId, 0, filter);
    const cursor = available.length === pageSize ? available[available.length - 1].id : null;
    if (!canAssign || !filter) return { data: available, cursor };
    const extra: PoolRow[] = [];
    for (let page = 1; ; page++) {
      const q = new URLSearchParams({ entity_id: String(entityId), direction: "input", search: filter, page: String(page), page_size: "100" });
      const res = await apiFetch<{items: SupplierInvoice[];total: number}>("/api/v1/business-bridge/finance/invoices/page?" + q);
      for (const i of res.items) {
        if (!i.counterparty_name?.toLowerCase().includes(filter.toLowerCase()) || available.some(x => x.invoice_id === i.id)) continue;
        const coffee = i.allocations.some(a => a.business_line_id === lineId);
        if (coffee && i.claim_status === "available" && cursor) continue;
        const disabledReason = i.tax_status === "void" ? "已作废" : i.is_red ? "红票 · 原票 " + (i.original_invoice_no || "待核对")
          : i.red_offset_status === "full" ? "已全额红冲" : coffee ? "已归属，暂无余额"
          : i.allocations.length > 1 || i.assignment_status === "partial" ? "已分摊，请核对"
          : i.claim_status === "claimed" ? "已领取" : i.red_offset_status === "partial" ? "部分红冲，请核对" : "";
        extra.push({ id: -i.id, invoice_id: i.id, invoice_no: i.invoice_no, issue_date: i.issue_date,
          counterparty_name: i.counterparty_name, item_summary: i.item_summary || "", assignment: i, disabledReason,
          origin: i.business_line_name || (i.legacy_only ? "已有历史归属" : "未分配"), coffee_available_amount: disabledReason ? "0" : i.total });
      }
      if (!res.items.length || page * 100 >= res.total) break;
    }
    return { data: [...available, ...extra], cursor };
  }, [fetchRows, entityId, canAssign]);

  useEffect(() => {
    if (!entityId) return;
    let active = true;
    setLoading(true);
    setError("");
    setFallbackNotice("");
    l1Api.projectScopes().then(async (scopes) => {
      const scope = scopes.find((x) => x.entity_id === entityId && x.business_line_code === "coffee" && x.can_classify);
      if (!scope) throw new Error("当前账号没有该主体咖啡项目的发票领取权限");
      const {data, cursor} = await loadPool(scope.business_line_id, supplier);
      const matchedOnly = Boolean(supplier);
      const notice = supplier && !data.length ? "当前供应商暂无可见发票，可取消供应商筛选查询其他待关联发票。" : "";
      if (active) {
        setLine(scope.business_line_id);
        setOnlySupplier(matchedOnly);
        setFallbackNotice(notice);
        setRows(data);
        setNext(cursor);
      }
    }).catch((e) => { if (active) setError(msg(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [entityId, supplier, loadPool]);

  async function toggleOnlySupplier(checked: boolean) {
    if (!line) return;
    setOnlySupplier(checked);
    setFallbackNotice("");
    setSelectedIds([]);
    setAmounts({});
    setNext(null);
    setLoading(true);
    setError("");
    try {
      const {data, cursor} = await loadPool(line, checked ? supplier : "");
      setRows(data);
      setNext(cursor);
    } catch (e) {
      setError(msg(e));
    } finally {
      setLoading(false);
    }
  }

  async function more() {
    if (!line || next === null) return;
    setLoading(true);
    setError("");
    try {
      const data = await fetchRows(line, next, onlySupplier ? supplier : "");
      setRows((old) => [...old, ...data.filter((r) => !old.some((x) => x.id === r.id))]);
      setNext(data.length === pageSize ? data[data.length - 1].id : null);
    } catch (e) {
      setError(msg(e));
    } finally {
      setLoading(false);
    }
  }

  function applySelectedInvoices(nextIds: number[], pool: PoolRow[] = rows, baseOrders: PurchaseOrder[] = orders) {
    const deduped: number[] = [];
    for (const id of nextIds) {
      if (!deduped.includes(id) && pool.some((r) => r.id === id)) deduped.push(id);
    }
    setSelectedIds(deduped);
    const chosen = deduped.map((id) => pool.find((r) => r.id === id)).filter((r): r is PoolRow => Boolean(r));
    if (!chosen.length) {
      setAmounts({});
      return;
    }
    // If all selected orders already have remaining === 0 (reopening a matched order for top-up),
    // automatically allocate the selected invoice budget so the user can directly confirm or adjust.
    const allZeroRemaining = baseOrders.every((o) => centsOf(o.remaining) <= 0);
    setAmounts(allZeroRemaining ? distributeFullInvoiceBudget(chosen, baseOrders) : distributeInvoiceBudget(chosen, baseOrders));
  }

  function toggleInvoice(invoice: PoolRow) {
    if (saving || invoice.disabledReason) return;
    const exists = selectedIds.includes(invoice.id);
    const nextIds = exists ? selectedIds.filter((id) => id !== invoice.id) : [...selectedIds, invoice.id];
    applySelectedInvoices(nextIds);
  }

  const selectedInvoices = useMemo(
    () => selectedIds.map((id) => rows.find((r) => r.id === id)).filter((r): r is PoolRow => Boolean(r)),
    [selectedIds, rows],
  );
  const availableCents = useMemo(
    () => selectedInvoices.reduce((sum, inv) => sum + Math.max(0, centsOf(Number(inv.coffee_available_amount ?? 0))), 0),
    [selectedInvoices],
  );

  const isRepriceChecked = useCallback(
    (order: PurchaseOrder, afterLinkedCents: number): boolean => {
      const oldCostCents = centsOf(order.purchaseCost);
      if (afterLinkedCents <= 0 || afterLinkedCents === oldCostCents) return false;
      const dir = afterLinkedCents > oldCostCents ? "over" : "under";
      const key = `${order.sourceId}:${dir}`;
      if (key in repriceToggle) return repriceToggle[key];
      return defaultRepriceChecked(oldCostCents, afterLinkedCents);
    },
    [repriceToggle],
  );

  const setOrderRepriceChecked = (order: PurchaseOrder, afterLinkedCents: number, checked: boolean) => {
    const dir = afterLinkedCents > centsOf(order.purchaseCost) ? "over" : "under";
    setRepriceToggle((prev) => ({ ...prev, [`${order.sourceId}:${dir}`]: checked }));
  };

  const canManualSplit = (order: PurchaseOrder): boolean => {
    if (order.lines.length <= 1) return false;
    const linesTotalCents = order.lines.reduce((s, ln) => s + centsOf(ln.lineCostTotal), 0);
    return linesTotalCents === centsOf(order.purchaseCost);
  };

  const enableManualSplit = (order: PurchaseOrder, targetCents: number, enabled: boolean) => {
    setManualSplitOrders((prev) => ({ ...prev, [order.sourceId]: enabled }));
    if (enabled) {
      const prop = allocateProportionalLineCents(
        order.lines.map((ln) => ({ id: ln.id, amountCents: centsOf(ln.lineCostTotal) })),
        targetCents,
      );
      const raw: Record<number, string> = {};
      for (const ln of order.lines) {
        raw[ln.id] = ((prop[ln.id] ?? 0) / 100).toFixed(2);
      }
      setManualLineAmounts((prev) => ({ ...prev, [order.sourceId]: raw }));
      if (!expandedOrderIds.includes(order.sourceId)) {
        setExpandedOrderIds((prev) => [...prev, order.sourceId]);
      }
    }
  };

  const { entries, validationError, totalCents, pairs, repricePlans, balanceSummary } = useMemo(() => {
    const list: { order: PurchaseOrder; amount: string; cents: number }[] = [];
    let firstError = "";
    for (const order of orders) {
      const raw = (amounts[order.sourceId] ?? "").trim();
      if (!raw || /^0+(\.0+)?$/.test(raw)) continue;
      if (!/^\d+(\.\d{1,2})?$/.test(raw)) {
        firstError ||= `采购单 ${order.orderNo} 的关联金额格式不正确，请输入正数并精确到分`;
        continue;
      }
      const cents = centsOf(Number(raw));
      if (cents <= 0) continue;
      list.push({ order, amount: (cents / 100).toFixed(2), cents });
    }
    const total = list.reduce((sum, item) => sum + item.cents, 0);
    if (!firstError && selectedInvoices.length > 0 && total > availableCents) {
      firstError = `本次关联合计 ¥${money(total / 100)} 超过所选 ${selectedInvoices.length} 张发票可关联余额合计 ¥${money(availableCents / 100)}`;
    }

    const plans: {
      order: PurchaseOrder;
      oldCostCents: number;
      afterLinkedCents: number;
      lineOverrides?: { line_id: number; amount: string }[];
    }[] = [];

    for (const item of list) {
      const oldCostCents = centsOf(item.order.purchaseCost);
      const afterLinkedCents = centsOf(item.order.linkedInvoice) + item.cents;
      if (afterLinkedCents !== oldCostCents && isRepriceChecked(item.order, afterLinkedCents)) {
        if (item.order.statuses.length > 1) {
          firstError ||= `采购单 ${item.order.orderNo} 同时包含草稿与已入库单据，暂不支持自动修正金额`;
          continue;
        }
        let lineOverrides: { line_id: number; amount: string }[] | undefined;
        if (manualSplitOrders[item.order.sourceId] && canManualSplit(item.order)) {
          const check = validateManualLineOverrides(
            item.order.lines,
            manualLineAmounts[item.order.sourceId] ?? {},
            afterLinkedCents,
          );
          if (!check.valid) {
            firstError ||= `采购单 ${item.order.orderNo}：${check.error}`;
            continue;
          }
          lineOverrides = check.parsed;
        }
        plans.push({
          order: item.order,
          oldCostCents,
          afterLinkedCents,
          lineOverrides,
        });
      }
    }

    const computedPairs = !firstError && selectedInvoices.length > 0 && list.length > 0
      ? buildInvoiceClaimPairs(list, selectedInvoices)
      : [];
    const allocatedBySource = new Map(list.map((item) => [item.order.sourceId, item.cents]));
    const repricedIds = new Set(plans.map((plan) => plan.order.sourceId));
    const balanceSummary = summarizeClaimBalance(
      orders.map((order) => ({
        purchaseCostCents: centsOf(order.purchaseCost),
        linkedInvoiceCents: centsOf(order.linkedInvoice),
        allocatedCents: allocatedBySource.get(order.sourceId) ?? 0,
        repriced: repricedIds.has(order.sourceId),
      })),
      availableCents,
      total,
    );
    return {
      entries: list,
      validationError: firstError,
      totalCents: total,
      pairs: computedPairs,
      repricePlans: plans,
      balanceSummary,
    };
  }, [orders, amounts, selectedInvoices, availableCents, isRepriceChecked, manualSplitOrders, manualLineAmounts]);

  const remainingInvoiceCents = balanceSummary.remainingInvoiceCents;
  const orderDiffCents = balanceSummary.orderDiffCents;
  const isFullyMatched = balanceSummary.isFullyMatched;

  async function submit() {
    if (!line || !selectedInvoices.length || !pairs.length || validationError || savingRef.current) return;
    const changes = selectedInvoices.filter(i => i.assignment && pairs.some(p => p.invoice.id === i.id));
    if (changes.length) {
      const confirmed = await new Promise<boolean>((resolve) => {
        Modal.confirm({
          title: "确认整票归属咖啡项目并关联采购单",
          width: 560,
          okText: "确认提交",
          cancelText: "取消",
          content: (
            <div>
              <p style={{ marginBottom: 8 }}>
                以下发票将整票归属咖啡项目，本次仅按所填金额关联采购单。历史票只补业务关联，原凭证不变：
              </p>
              <ul style={{ margin: 0, paddingLeft: 18, maxHeight: 220, overflowY: "auto" }}>
                {changes.map((i) => (
                  <li key={i.id} style={{ fontVariantNumeric: "tabular-nums" }}>
                    {i.invoice_no} · {i.origin} → 咖啡项目 ¥{i.assignment?.total}
                  </li>
                ))}
              </ul>
            </div>
          ),
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        });
      });
      if (!confirmed) return;
    }
    savingRef.current = true;
    setSaving(true);
    setError("");
    setBatchSummary(null);
    try {
      const assignedIdsSent = new Set<number>();
      const claimPayload = pairs.map((pair) => {
        const needsAssign = Boolean(pair.invoice.assignment) && !assignedIdsSent.has(pair.invoice.id);
        if (needsAssign) assignedIdsSent.add(pair.invoice.id);
        return {
          assign_invoice_id: needsAssign ? pair.invoice.invoice_id : undefined,
          assignment_version: needsAssign ? pair.invoice.assignment?.version : undefined,
          allocation_id: pair.invoice.assignment ? 0 : pair.invoice.id,
          purchase_source_id: pair.order.sourceId,
          amount: pair.amount,
          reason: "采购入库关联发票：" + pair.order.orderNo,
          amount_mode: "add" as const,
        };
      });
      const repricePayload = repricePlans.map((rp) => ({
        purchase_source_id: rp.order.sourceId,
        expected_purchase_amount: (rp.oldCostCents / 100).toFixed(2),
        expected_invoice_amount: (rp.afterLinkedCents / 100).toFixed(2),
        ...(rp.lineOverrides ? { line_overrides: rp.lineOverrides } : {}),
      }));

      const res = await apiFetch<BatchResponse>(root + "/coffee-purchase-claims/batch", {
        method: "POST",
        body: JSON.stringify({
          entity_id: entityId,
          business_line_id: line,
          claims: claimPayload,
          reprices: repricePayload,
        }),
      });

      const linkedCents = new Map<number, number>();
      for (const p of pairs) {
        linkedCents.set(p.order.sourceId, (linkedCents.get(p.order.sourceId) ?? 0) + p.cents);
      }
      const repricedBySource = new Map(res.repriced.map((r) => [r.purchase_source_id, r]));
      const nextOrders = orders.map((order) => {
        const addedCents = linkedCents.get(order.sourceId) ?? 0;
        const rp = repricedBySource.get(order.sourceId);
        if (!addedCents && !rp) return order;
        const linkedInvoice = round2(order.linkedInvoice + addedCents / 100);
        const purchaseCost = rp ? round2(Number(rp.new_purchase_amount)) : order.purchaseCost;
        const updatedLines = rp
          ? (() => {
              const rpPlan = repricePlans.find((x) => x.order.sourceId === order.sourceId);
              const overrideMap = rpPlan?.lineOverrides
                ? Object.fromEntries(rpPlan.lineOverrides.map((ov) => [ov.line_id, centsOf(Number(ov.amount))]))
                : allocateProportionalLineCents(
                    order.lines.map((ln) => ({ id: ln.id, amountCents: centsOf(ln.lineCostTotal) })),
                    centsOf(purchaseCost),
                  );
              return order.lines.map((ln) => {
                const newCents = overrideMap[ln.id];
                if (newCents === undefined) return ln;
                const qty = Number(ln.qtyReceived);
                return {
                  ...ln,
                  lineCostTotal: round2(newCents / 100),
                  unitCost: qty > 0 ? (newCents / 100 / qty).toFixed(6) : ln.unitCost,
                };
              });
            })()
          : order.lines;
        return {
          ...order,
          purchaseCost,
          linkedInvoice,
          remaining: Math.max(0, round2(purchaseCost - linkedInvoice)),
          lines: updatedLines,
        };
      });

      setOrders(nextOrders);
      setBatchSummary({
        claims: pairs.map((p) => ({ orderNo: p.order.orderNo, invoiceNo: p.invoice.invoice_no, amount: p.amount })),
        repriced: res.repriced.map((r) => {
          const order = orders.find((o) => o.sourceId === r.purchase_source_id);
          return {
            orderNo: order?.orderNo ?? `#${r.purchase_source_id}`,
            oldAmount: r.old_purchase_amount,
            newAmount: r.new_purchase_amount,
            journalCount: r.adjustment_journal_ids.length,
            archiveSkippedDelta: r.archive_gl_skipped_delta,
          };
        }),
        remainingInvoiceCents: Math.max(0, availableCents - totalCents),
      });
      setSelectedIds([]);
      setAmounts({});
      setRepriceToggle({});
      setManualSplitOrders({});
      setManualLineAmounts({});
      notifyCoffeeInvoiceLinksChanged();
      onSaved();
      try {
        const {data, cursor} = await loadPool(line, onlySupplier ? supplier : "");
        setRows(data);
        setNext(cursor);
      } catch (e) {
        setError(msg(e));
      }
    } catch (e) {
      setError(msg(e));
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  const visible = rows.filter((r) => [r.invoice_no, r.counterparty_name, r.item_summary].join(" ").includes(search.trim()));
  const okText = selectedInvoices.length > 0
    ? `确认关联${repricePlans.length ? "并修正成本" : ""}${entries.length ? `（${entries.length} 单 ← ${selectedInvoices.length} 票 · ¥${money(totalCents / 100)}）` : ""}`
    : "请先勾选发票";

  return <><Modal open title="采购入库 · 关联取得发票" width="min(1260px, 96vw)" style={{ top: "2vh" }}
    styles={{ body: { maxHeight: "82vh", overflowY: "auto" } }}
    onCancel={() => { if (!saving) onClose(); }} cancelButtonProps={{ disabled: saving }} closable={!saving} maskClosable={false}
    keyboard={!saving} onOk={() => void submit()} okText={okText} cancelText="关闭" confirmLoading={saving}
    okButtonProps={{ disabled: saving || loading || !line || !selectedInvoices.length || !pairs.length || Boolean(validationError) }}>
    <Space direction="vertical" size={10} style={{ width: "100%" }}>
      <Typography.Text strong>
        已选 {receipts.length} 张采购入库单 · {orders.length} 个采购订单
        {supplier ? ` · 供应商：${supplier}` : suppliers.length > 1 ? ` · 供应商：${suppliers.join("、")}` : ""}
      </Typography.Text>

      {orders.length === 0
        ? <Alert type="warning" showIcon message="所选入库单未绑定采购来源，无法关联发票" />
        : <Table<PurchaseOrder>
            size="small" rowKey="sourceId" pagination={false} dataSource={orders}
            expandable={{
              expandedRowKeys: expandedOrderIds,
              onExpand: (expanded, o) => setExpandedOrderIds((prev) => expanded ? [...prev, o.sourceId] : prev.filter((id) => id !== o.sourceId)),
              rowExpandable: (o) => o.lines.length > 1,
              expandedRowRender: (o) => {
                const rawInput = (amounts[o.sourceId] ?? "").trim();
                const inputCents = /^\d+(\.\d{1,2})?$/.test(rawInput) ? centsOf(Number(rawInput)) : 0;
                const afterLinkedCents = centsOf(o.linkedInvoice) + inputCents;
                const checked = isRepriceChecked(o, afterLinkedCents);
                const targetCents = checked ? afterLinkedCents : centsOf(o.purchaseCost);
                const splitAllowed = canManualSplit(o);
                const isManual = Boolean(manualSplitOrders[o.sourceId]) && splitAllowed && checked;
                const propMap = allocateProportionalLineCents(
                  o.lines.map((ln) => ({ id: ln.id, amountCents: centsOf(ln.lineCostTotal) })),
                  targetCents,
                );
                const rawMap = manualLineAmounts[o.sourceId] ?? {};
                const manualCheck = isManual ? validateManualLineOverrides(o.lines, rawMap, targetCents) : null;
                return (
                  <div style={{ padding: "4px 8px" }}>
                    <Space style={{ marginBottom: 8, width: "100%", justifyContent: "space-between" }} wrap>
                      <Space size={10} wrap>
                        <strong>入库明细成本分摊（共 {o.lines.length} 行 · 目标总额 ¥{money(targetCents / 100)}）</strong>
                        {checked && splitAllowed && (
                          <Space size={6}>
                            <span>手工微调每行金额</span>
                            <Switch
                              size="small"
                              checked={isManual}
                              disabled={saving}
                              onChange={(v) => enableManualSplit(o, targetCents, v)}
                            />
                          </Space>
                        )}
                        {checked && !splitAllowed && (
                          <Tag color="orange">该订单含多张未同时勾选的入库单，将由后端按全部明细原金额比例自动分摊</Tag>
                        )}
                        {!checked && <span className="muted">勾选「按发票修正采购金额」后可查看或微调各行分摊金额</span>}
                      </Space>
                      {isManual && manualCheck && (
                        <BalanceStatusBadge
                          size="compact"
                          isZero={manualCheck.diffCents === 0}
                          label={
                            manualCheck.diffCents === 0
                              ? `明细合计平衡 ¥${money(targetCents / 100)}`
                              : manualCheck.error
                          }
                        />
                      )}
                    </Space>
                    <Table<OrderLine>
                      size="small"
                      rowKey="id"
                      pagination={false}
                      dataSource={o.lines}
                      columns={[
                        { title: "SKU", dataIndex: "skuCode", width: 130, render: (v: string) => <span className="mono">{v}</span> },
                        { title: "商品名称", dataIndex: "itemName", ellipsis: true },
                        { title: "实收数量", dataIndex: "qtyReceived", align: "right", width: 90 },
                        { title: "原金额", align: "right", width: 100, render: (_, ln) => `¥${money(ln.lineCostTotal)}` },
                        {
                          title: checked ? (isManual ? "分摊后金额（手工）" : "分摊后金额（比例）") : "当前金额",
                          width: 150,
                          align: "right",
                          render: (_, ln) => {
                            if (isManual) {
                              return (
                                <Input
                                  size="small"
                                  prefix="¥"
                                  disabled={saving}
                                  value={rawMap[ln.id] ?? ""}
                                  onChange={(e) =>
                                    setManualLineAmounts((prev) => ({
                                      ...prev,
                                      [o.sourceId]: { ...(prev[o.sourceId] ?? {}), [ln.id]: e.target.value },
                                    }))
                                  }
                                />
                              );
                            }
                            const cents = checked ? (propMap[ln.id] ?? 0) : centsOf(ln.lineCostTotal);
                            return <strong className="mono-num">¥{money(cents / 100)}</strong>;
                          },
                        },
                        {
                          title: "折算单价",
                          align: "right",
                          width: 115,
                          render: (_, ln) => {
                            const qty = Number(ln.qtyReceived);
                            const amt = isManual
                              ? Number(rawMap[ln.id] ?? 0)
                              : checked
                                ? (propMap[ln.id] ?? 0) / 100
                                : ln.lineCostTotal;
                            return <span className="mono-num">{qty > 0 && Number.isFinite(amt) ? (amt / qty).toFixed(6) : "—"}</span>;
                          },
                        },
                      ]}
                    />
                  </div>
                );
              },
            }}
            columns={[
              {
                title: "采购单号", dataIndex: "orderNo", width: 270,
                render: (v: string, o) => (
                  <div style={{ display: "inline-flex", alignItems: "center", gap: 4, flexWrap: "nowrap", whiteSpace: "nowrap" }}>
                    <span className="mono" style={{ whiteSpace: "nowrap" }}>{v}</span>
                    {o.statuses.map((st) => (
                      <Tag key={st} color={st === "posted" ? "green" : "default"} style={{ marginInlineEnd: 0, flexShrink: 0 }}>
                        {st === "posted" ? "已入库" : "草稿"}
                      </Tag>
                    ))}
                  </div>
                ),
              },
              { title: "供应商", dataIndex: "supplier", ellipsis: true, render: (v: string) => v || "—" },
              { title: "采购金额", align: "right", width: 100, render: (_, o) => <span className="mono-num">¥{money(o.purchaseCost)}</span> },
              { title: "已关联发票", align: "right", width: 100, render: (_, o) => <span className="mono-num">¥{money(o.linkedInvoice)}</span> },
              {
                title: "采购金额减已关联", align: "right", width: 138,
                render: (_, o) => {
                  const diffCents = centsOf(o.purchaseCost) - centsOf(o.linkedInvoice);
                  if (diffCents === 0) {
                    return <BalanceStatusBadge size="compact" isZero label="¥0.00 已匹配" />;
                  }
                  return (
                    <BalanceStatusBadge
                      size="compact"
                      isZero={false}
                      label={diffCents > 0 ? `差 ¥${money(diffCents / 100)}` : `超 ¥${money(Math.abs(diffCents) / 100)}`}
                    />
                  );
                },
              },
              {
                title: "本次关联金额", width: 138,
                render: (_, o) => (
                  <Input
                    size="small"
                    prefix="¥"
                    value={amounts[o.sourceId] ?? ""}
                    disabled={saving}
                    placeholder="0.00"
                    onChange={(e) => setAmounts((prev) => ({ ...prev, [o.sourceId]: e.target.value }))}
                  />
                ),
              },
              {
                title: "差额修正 / 同步重算", width: 255,
                render: (_, o) => {
                  const raw = (amounts[o.sourceId] ?? "").trim();
                  const inputCents = /^\d+(\.\d{1,2})?$/.test(raw) ? centsOf(Number(raw)) : 0;
                  const afterLinkedCents = centsOf(o.linkedInvoice) + inputCents;
                  const diffCents = afterLinkedCents - centsOf(o.purchaseCost);
                  if (inputCents <= 0) {
                    return <span className="muted">—</span>;
                  }
                  if (diffCents === 0) {
                    return <BalanceStatusBadge size="compact" isZero label="关联后差额 ¥0.00" />;
                  }
                  const checked = isRepriceChecked(o, afterLinkedCents);
                  return (
                    <Space direction="vertical" size={2}>
                      <Checkbox
                        checked={checked}
                        disabled={saving}
                        onChange={(e) => setOrderRepriceChecked(o, afterLinkedCents, e.target.checked)}
                      >
                        <span style={{ fontWeight: checked ? 600 : 400, color: checked ? "var(--wos-profit-text)" : undefined }}>
                          按发票修正为 ¥{money(afterLinkedCents / 100)}
                        </span>
                      </Checkbox>
                      <Space size={4} wrap>
                        <BalanceStatusBadge
                          size="compact"
                          isZero={false}
                          label={diffCents > 0 ? `+¥${money(diffCents / 100)}` : `-¥${money(Math.abs(diffCents) / 100)}`}
                        />
                        {diffCents < 0 && !checked && (
                          <span className="muted" style={{ fontSize: 12 }}>未勾选（防误判部分到票）</span>
                        )}
                        {checked && o.statuses.includes("posted") && (
                          <Tag color="blue" style={{ marginInlineEnd: 0 }}>已入库将重算</Tag>
                        )}
                        {checked && o.lines.length > 1 && canManualSplit(o) && (
                          <Button
                            size="small"
                            type="link"
                            style={{ paddingInline: 0, height: "auto", fontSize: 12 }}
                            onClick={() => {
                              if (!expandedOrderIds.includes(o.sourceId)) {
                                setExpandedOrderIds((prev) => [...prev, o.sourceId]);
                              }
                            }}
                          >
                            明细微调({o.lines.length}行)
                          </Button>
                        )}
                      </Space>
                    </Space>
                  );
                },
              },
            ]}
          />}

      {batchSummary && (
        <Alert
          showIcon
          type={batchSummary.remainingInvoiceCents === 0 ? "success" : "warning"}
          message={
            <Space wrap size={10}>
              <span>已完成 {batchSummary.claims.length} 笔发票关联{batchSummary.repriced.length ? `，并同步修正 ${batchSummary.repriced.length} 笔采购单成本` : ""}</span>
              <BalanceStatusBadge
                size="large"
                isZero={batchSummary.remainingInvoiceCents === 0}
                label={
                  batchSummary.remainingInvoiceCents === 0
                    ? "关联成功 · 发票余额 ¥0.00"
                    : `关联后发票余额 ¥${money(batchSummary.remainingInvoiceCents / 100)}`
                }
              />
            </Space>
          }
          description={
            <div>
              {batchSummary.claims.map((r, index) => (
                <div key={`c-${index}`}>{r.orderNo} ← {r.invoiceNo}：已关联 ¥{r.amount}</div>
              ))}
              {batchSummary.repriced.map((rp, index) => (
                <div key={`r-${index}`} style={{ color: "var(--wos-profit-text)", fontWeight: 500 }}>
                  成本修正 {rp.orderNo}：¥{rp.oldAmount} → ¥{rp.newAmount}
                  {rp.journalCount > 0 ? `（已追加 ${rp.journalCount} 张 5401/1405 差额凭证）` : ""}
                  {Number(rp.archiveSkippedDelta) !== 0 ? `（归档期 <2026-10 仅更新供应链成本，总账归档凭证保持只读，差额 ¥${rp.archiveSkippedDelta} 已记入审计）` : ""}
                </div>
              ))}
            </div>
          }
        />
      )}

      {rows.some(r => r.assignment) && <Alert type="info" showIcon
        message="勾选蓝票后核对分摊金额，点击确认关联时再保存归属。红票可查看原票号码，不单独计入采购金额。" />}
      {canAssign && supplier && ruleEnabled !== undefined && <Space wrap>
        <Tag color={ruleEnabled ? "green" : "default"}>{ruleEnabled ? "自动归属已开启" : "自动归属未开启"}</Tag>
        <span>{supplier} → 咖啡项目</span>
        <Popconfirm title={ruleEnabled ? "停用该供应商的自动归属？" : "后续同名供应商的进项蓝票自动归属咖啡项目？"}
          description="仅对本公司后续新票生效，已有发票不变。采购订单仍需手动选择。"
          onConfirm={toggleRule} okText="确认" cancelText="取消">
          <Button size="small" loading={ruleBusy} disabled={saving}>{ruleEnabled ? "停用自动归属" : "开启自动归属"}</Button>
        </Popconfirm>
      </Space>}
      {ruleError && <Alert type="warning" message={"供应商规则：" + ruleError} />}
      {fallbackNotice && <Alert type="warning" showIcon message={fallbackNotice} />}
      {error && <Alert type="error" showIcon message={error} />}

      <>
        <Space wrap style={{ width: "100%", justifyContent: "space-between", alignItems: "center", padding: "6px 10px", background: "#f8fafc", borderRadius: 6, border: "1px solid #e2e8f0" }}>
          <Space wrap size={12} align="center">
            <span>本次关联合计 <strong className="mono-num">¥{money(totalCents / 100)}</strong></span>
            {selectedInvoices.length > 0
              ? <>
                  <span>已选 <strong>{selectedInvoices.length}</strong> 张发票 · 可关联余额合计 <strong className="mono-num">¥{money(availableCents / 100)}</strong></span>
                  {isFullyMatched ? (
                    <BalanceStatusBadge size="large" isZero label="关联后发票余额 ¥0.00（已全额匹配）" />
                  ) : (
                    <>
                      {orderDiffCents !== 0 && (
                        <BalanceStatusBadge
                          size="large"
                          isZero={false}
                          label={
                            orderDiffCents < 0
                              ? `采购单尚差 ¥${money(Math.abs(orderDiffCents) / 100)} 未对齐，请增选发票或勾选按发票修正`
                              : `采购单超出 ¥${money(orderDiffCents / 100)} 未对齐，请调整关联金额或勾选按发票修正`
                          }
                        />
                      )}
                      {remainingInvoiceCents !== 0 ? (
                        <BalanceStatusBadge
                          size="large"
                          isZero={false}
                          label={
                            remainingInvoiceCents > 0
                              ? `关联后发票余额 ¥${money(remainingInvoiceCents / 100)}`
                              : `超出发票可用余额 ¥${money(Math.abs(remainingInvoiceCents) / 100)}`
                          }
                        />
                      ) : (
                        orderDiffCents !== 0 && <span className="muted">发票余额 ¥0.00</span>
                      )}
                    </>
                  )}
                </>
              : <span className="muted">请在下表勾选一张或多张取得发票，支持手动调整金额（可超过原采购金额并同步修正入库成本）</span>}
          </Space>
          {selectedInvoices.length > 0 && (
            <Space size={4}>
              <Button size="small" type="link" disabled={saving} onClick={() => setAmounts(distributeFullInvoiceBudget(selectedInvoices, orders))}>
                按发票全额分配
              </Button>
              <Button size="small" type="link" disabled={saving} onClick={() => setAmounts(distributeInvoiceBudget(selectedInvoices, orders))}>
                按余额重新分配
              </Button>
              <Button size="small" type="link" disabled={saving} onClick={() => applySelectedInvoices([])}>
                清空已选
              </Button>
            </Space>
          )}
        </Space>

        {repricePlans.length > 0 && !validationError && (
          <Alert
            type="info"
            showIcon
            message={`将按发票价税合计同步修正 ${repricePlans.length} 笔采购单金额并重算库存/出库成本（单事务原子提交）：`}
            description={
              <Space size={[6, 4]} wrap>
                {repricePlans.map((rp) => (
                  <Tag key={rp.order.sourceId} color="green" style={{ marginInlineEnd: 0 }}>
                    {rp.order.orderNo}：¥{money(rp.oldCostCents / 100)} → ¥{money(rp.afterLinkedCents / 100)}
                    {rp.lineOverrides ? "（手工分摊）" : "（按原金额比例）"}
                  </Tag>
                ))}
              </Space>
            }
          />
        )}

        {selectedInvoices.length > 1 && pairs.length > 0 && !validationError && (
          <Alert
            type="info"
            showIcon
            message={`多票自动分摊预览（共 ${pairs.length} 笔关联，单事务提交）：`}
            description={
              <Space size={[6, 4]} wrap>
                {pairs.map((p, idx) => (
                  <Tag key={`${p.order.sourceId}-${p.invoice.id}-${idx}`} color="blue" style={{ marginInlineEnd: 0 }}>
                    {p.order.orderNo} ← {p.invoice.invoice_no}（¥{p.amount}）
                  </Tag>
                ))}
              </Space>
            }
          />
        )}

        {validationError && <Alert type="error" showIcon message={validationError} />}

        <Space style={{ width: "100%", justifyContent: "space-between" }} wrap>
          <Input.Search style={{ minWidth: 320, flex: 1 }} placeholder="筛选已加载发票的号码、供应商、商品" value={search} onChange={(e) => setSearch(e.target.value)} disabled={saving} allowClear />
          <Space>
            {supplier && <Checkbox checked={onlySupplier} disabled={saving || loading} onChange={(e) => void toggleOnlySupplier(e.target.checked)}>
              仅显示当前供应商（{supplier}）
            </Checkbox>}
            <Button size="small" disabled={saving || loading} onClick={() => { if (line) void toggleOnlySupplier(onlySupplier); }}>刷新发票</Button>
          </Space>
        </Space>

        <Table<PoolRow>
          size="small" rowKey="id" loading={loading} dataSource={visible} pagination={{ pageSize: 6, showSizeChanger: false }}
          tableLayout="fixed"
          scroll={{ x: 1280 }}
          rowSelection={{
            type: "checkbox",
            preserveSelectedRowKeys: true,
            selectedRowKeys: selectedIds,
            onChange: (keys) => applySelectedInvoices(keys.map(Number)),
            getCheckboxProps: r => ({ disabled: saving || !!r.disabledReason }),
          }}
          onRow={(row) => ({ onClick: () => toggleInvoice(row), onDoubleClick: () => void previewInvoice(row), style: { cursor: "pointer" } })}
          columns={[
            { title: "发票号码", dataIndex: "invoice_no", width: 215, render: (v: string) => <span className="mono" style={{ whiteSpace: "nowrap" }}>{v}</span> },
            { title: "开票日期", dataIndex: "issue_date", width: 112, render: (v: string) => <span style={{ whiteSpace: "nowrap" }}>{v}</span> },
            { title: "供应商", dataIndex: "counterparty_name", width: 185, ellipsis: true },
            { title: "商品", dataIndex: "item_summary", width: 230, ellipsis: { showTitle: false },
              render: (v: string) => <Tooltip title={v}><span style={{ whiteSpace: "nowrap" }}>{v}</span></Tooltip> },
            { title: "归属 / 状态", width: 168, render: (_, r) => r.disabledReason ?
              <Tooltip title={r.disabledReason}><Tag color="orange">{r.disabledReason.split(" · ")[0]} ¥{money(Number(r.assignment?.total))}</Tag></Tooltip>
              : r.assignment ? <Tag color="blue">{r.origin} → 咖啡</Tag> : "咖啡项目" },
            {
              title: "可关联含税", dataIndex: "coffee_available_amount", width: 126, align: "right",
              render: (v: string) => {
                if (!v) return "—";
                const c = centsOf(Number(v));
                return <BalanceStatusBadge size="compact" isZero={c === 0} label={`¥${money(c / 100)}`} />;
              },
            },
            { title: "预览", width: 82, render: (_, r) => <Button size="small" type="link" style={{ paddingInline: 0, whiteSpace: "nowrap" }} onClick={e => { e.stopPropagation(); void previewInvoice(r); }}>查看发票</Button> },
            {
              title: "已关联采购单", width: 150,
              render: (_, r) => {
                const links = r.coffee_purchase_links ?? [];
                if (!links.length) return <span className="muted">—</span>;
                return <Space size={[2, 2]} wrap>{links.map((link) => (
                  <Tooltip key={link.link_id ?? `${link.source_id}-${link.amount}`} title={`${link.order_no || `#${link.source_id}`} · ¥${link.amount}`}>
                    <Tag color="blue" style={{ marginInlineEnd: 0 }}>{link.order_no || `#${link.source_id}`}</Tag>
                  </Tooltip>
                ))}</Space>;
              },
            },
          ]}
        />
        <Space>
          <span className="muted">单击行勾选/取消，双击发票或点击「查看发票」预览票面。支持跨页勾选多张发票自动分摊，已选 {selectedInvoices.length} 张发票。</span>
          {next !== null && <Button size="small" disabled={saving || loading} onClick={() => void more()}>加载更多发票</Button>}
        </Space>
      </>
    </Space>
  </Modal>
  {preview && <InvoicePreview data={preview.data} loading={preview.loading} error={preview.error}
    close={() => setPreview(null)} project="采购入库核对"
    actions={<Button type="primary" size="small" onClick={() => setPreview(null)}>关闭预览</Button>} />}
  </>;
}
