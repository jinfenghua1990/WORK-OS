import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Checkbox, Popconfirm, Input, Modal, Space, Table, Tag, Tooltip, Typography } from "antd";
import { apiFetch, notifyCoffeeInvoiceLinksChanged } from "../../shared/api/client";
import { l1Api } from "../../shared/api/l1";
import type { DirectGoodsReceiptDTO } from "../../shared/api/coffee";
import { l3Api, type InvoicePreviewDTO } from "../../shared/api/l3";
import { InvoicePreview } from "../treasury/InvoicePreview";
import { buildInvoiceClaimPairs, centsOf, distributeInvoiceBudget } from "./purchaseInvoiceAllocation";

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

/** 一张采购订单（同一采购来源可能对应多张入库单，合并为一行避免重复占用可关联余额）。 */
type PurchaseOrder = {
  sourceId: number;
  orderNo: string;
  supplier: string;
  orderDate: string;
  purchaseCost: number;
  linkedInvoice: number;
  remaining: number;
};

type Outcome = { sourceId: number; orderNo: string; invoiceNo: string; ok: boolean; message: string };

const root = "/api/v1/business-bridge/project";
const msg = (e: unknown) => (e instanceof Error ? e.message : "操作失败");
const round2 = (n: number) => Math.round(n * 100) / 100;
const money = (n: number) => n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function buildOrders(receipts: DirectGoodsReceiptDTO[]): PurchaseOrder[] {
  const map = new Map<number, PurchaseOrder & { hasSummaryCost: boolean }>();
  for (const r of receipts) {
    if (!r.purchase_source_id) continue;
    const lineTotal = r.lines.reduce((total, line) => total + Number(line.line_cost_total || 0), 0);
    const hasSummaryCost = r.finance_summary?.purchase_cost_amount != null;
    const cost = round2(Number(hasSummaryCost ? r.finance_summary!.purchase_cost_amount : lineTotal));
    const linked = round2(Number(r.finance_summary?.invoice_amount ?? 0));
    const existing = map.get(r.purchase_source_id);
    if (existing) {
      if (hasSummaryCost) {
        existing.purchaseCost = Math.max(existing.hasSummaryCost ? existing.purchaseCost : 0, cost);
        existing.hasSummaryCost = true;
      } else if (!existing.hasSummaryCost) {
        existing.purchaseCost = round2(existing.purchaseCost + lineTotal);
      }
      existing.linkedInvoice = Math.max(existing.linkedInvoice, linked);
      existing.remaining = Math.max(0, round2(existing.purchaseCost - existing.linkedInvoice));
      if (!existing.supplier) existing.supplier = (r.supplier_name || "").trim();
      if (!existing.orderDate && r.order_date) existing.orderDate = r.order_date;
    } else {
      map.set(r.purchase_source_id, {
        sourceId: r.purchase_source_id,
        orderNo: r.platform_order_no || r.erp_receipt_no || r.receipt_no,
        supplier: (r.supplier_name || "").trim(),
        orderDate: r.order_date || "",
        purchaseCost: cost,
        linkedInvoice: linked,
        remaining: Math.max(0, round2(cost - linked)),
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
  const [results, setResults] = useState<Outcome[]>([]);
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
    setAmounts(chosen.length ? distributeInvoiceBudget(chosen, baseOrders) : {});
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

  const { entries, validationError, totalCents, pairs } = useMemo(() => {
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
      if (cents > centsOf(order.remaining)) {
        firstError ||= `采购单 ${order.orderNo} 已关联 ¥${money(order.linkedInvoice)}，本次最多可关联 ¥${money(order.remaining)}`;
        continue;
      }
      list.push({ order, amount: (cents / 100).toFixed(2), cents });
    }
    const total = list.reduce((sum, item) => sum + item.cents, 0);
    if (!firstError && selectedInvoices.length > 0 && total > availableCents) {
      firstError = `本次关联合计 ¥${money(total / 100)} 超过所选 ${selectedInvoices.length} 张发票可关联余额合计 ¥${money(availableCents / 100)}`;
    }
    const computedPairs = !firstError && selectedInvoices.length > 0 && list.length > 0
      ? buildInvoiceClaimPairs(list, selectedInvoices)
      : [];
    return { entries: list, validationError: firstError, totalCents: total, pairs: computedPairs };
  }, [orders, amounts, selectedInvoices, availableCents]);

  async function submit() {
    if (!line || !selectedInvoices.length || !pairs.length || validationError || savingRef.current) return;
    const changes = selectedInvoices.filter(i => i.assignment && pairs.some(p => p.invoice.id === i.id));
    if (changes.length && !window.confirm("以下发票将整票归属咖啡项目，本次仅按所填金额关联采购单。历史票只补业务关联，原凭证不变。\n" +
      changes.map(i => i.invoice_no + " · " + i.origin + " → 咖啡项目 ¥" + i.assignment?.total).join("\n"))) return;
    const assigned = new Map<number, number>();
    savingRef.current = true;
    setSaving(true);
    setError("");
    try {
      // 同一批分摊明细彼此独立；有限并发提交可把多轮远程往返压到约 1/4，
      // 同时避免整页并发占用数据库连接池。结果按下标回填以保持原分摊顺序。
      const outcomes: Outcome[] = new Array(pairs.length);
      const linkedCents = new Map<number, number>();
      let nextIndex = 0;
      const worker = async () => {
        while (nextIndex < pairs.length) {
          const index = nextIndex;
          nextIndex += 1;
          const pair = pairs[index];
          try {
            const pending = pair.invoice.assignment && !assigned.has(pair.invoice.id);
            const result = await apiFetch<{allocation_id:number}>(root + "/coffee-purchase-claims", {
              method: "POST",
              body: JSON.stringify({
                entity_id: entityId,
                business_line_id: line,
                allocation_id: pending ? 0 : assigned.get(pair.invoice.id) ?? pair.invoice.id,
                assign_invoice_id: pending ? pair.invoice.invoice_id : undefined,
                assignment_version: pending ? pair.invoice.assignment?.version : undefined,
                purchase_source_id: pair.order.sourceId,
                amount: pair.amount,
                reason: "采购入库关联发票：" + pair.order.orderNo,
              }),
            });
            if (pending) assigned.set(pair.invoice.id, result.allocation_id);
            linkedCents.set(pair.order.sourceId, (linkedCents.get(pair.order.sourceId) ?? 0) + pair.cents);
            outcomes[index] = {
              sourceId: pair.order.sourceId,
              orderNo: pair.order.orderNo,
              invoiceNo: pair.invoice.invoice_no,
              ok: true,
              message: `已关联 ¥${pair.amount}`,
            };
          } catch (e) {
            outcomes[index] = {
              sourceId: pair.order.sourceId,
              orderNo: pair.order.orderNo,
              invoiceNo: pair.invoice.invoice_no,
              ok: false,
              message: msg(e),
            };
          }
        }
      };
      await Promise.all(Array.from({ length: changes.length ? 1 : Math.min(4, pairs.length) }, () => worker()));
      const nextOrders = orders.map((order) => {
        const cents = linkedCents.get(order.sourceId);
        if (!cents) return order;
        const linkedInvoice = round2(order.linkedInvoice + cents / 100);
        return { ...order, linkedInvoice, remaining: Math.max(0, round2(order.purchaseCost - linkedInvoice)) };
      });
      setOrders(nextOrders);
      setResults(outcomes);
      const anyOk = outcomes.some((o) => o.ok);
      const failedPairs = pairs.filter((_, idx) => !outcomes[idx]?.ok);
      if (failedPairs.length === 0) {
        setSelectedIds([]);
        setAmounts({});
      } else {
        const retryAmounts: Record<number, string> = {};
        const retryInvoiceIds = new Set<number>();
        const failedCentsByOrder = new Map<number, number>();
        for (const p of failedPairs) {
          failedCentsByOrder.set(p.order.sourceId, (failedCentsByOrder.get(p.order.sourceId) ?? 0) + p.cents);
          retryInvoiceIds.add(p.invoice.id);
        }
        for (const [sid, cents] of failedCentsByOrder.entries()) {
          retryAmounts[sid] = (cents / 100).toFixed(2);
        }
        setSelectedIds(selectedIds.filter((id) => retryInvoiceIds.has(id)));
        setAmounts(retryAmounts);
      }
      if (anyOk) {
        notifyCoffeeInvoiceLinksChanged();
        onSaved();
        // 刷新发票池：已关联的发票可关联余额减少，领满后自动移出列表
        try {
          const {data, cursor} = await loadPool(line, onlySupplier ? supplier : "");
          setRows(data);
          setNext(cursor);
        } catch (e) {
          setError(msg(e));
        }
      }
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  }

  const visible = rows.filter((r) => [r.invoice_no, r.counterparty_name, r.item_summary].join(" ").includes(search.trim()));
  const hasRemaining = orders.some(o => centsOf(o.remaining) > 0);
  const okText = selectedInvoices.length > 0
    ? `确认关联${entries.length ? `（${entries.length} 单 ← ${selectedInvoices.length} 票 · ¥${money(totalCents / 100)}）` : ""}`
    : "请先勾选发票";

  return <><Modal open title="采购入库 · 关联取得发票" width="min(1200px, 96vw)" style={{ top: "2vh" }}
    styles={{ body: { maxHeight: "80vh", overflowY: "auto" } }}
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
            columns={[
              { title: "采购单号", dataIndex: "orderNo", width: 180, render: (v: string) => <span className="mono">{v}</span> },
              { title: "供应商", dataIndex: "supplier", ellipsis: true, render: (v: string) => v || "—" },
              { title: "采购金额", align: "right", width: 104, render: (_, o) => `¥${money(o.purchaseCost)}` },
              { title: "已关联发票", align: "right", width: 104, render: (_, o) => `¥${money(o.linkedInvoice)}` },
              { title: "采购金额减已关联", align: "right", width: 108, render: (_, o) => o.remaining > 0 ? `¥${money(o.remaining)}` : <Tag color="orange" style={{ marginInlineEnd: 0 }}>{o.linkedInvoice > o.purchaseCost ? `超出 ¥${money(o.linkedInvoice - o.purchaseCost)}` : "金额已匹配"}</Tag> },
              {
                title: "本次关联金额", width: 140,
                render: (_, o) => <Input size="small" prefix="¥" value={amounts[o.sourceId] ?? ""} disabled={saving || centsOf(o.remaining) <= 0}
                      placeholder={centsOf(o.remaining) <= 0 ? "已匹配" : ""}
                      onChange={(e) => setAmounts((prev) => ({ ...prev, [o.sourceId]: e.target.value }))} />,
              },
            ]}
          />}


      {!hasRemaining && orders.length > 0 && <Alert type="success" showIcon message="所选采购单金额已全部匹配，无需继续关联。" />}
      {results.length > 0 && <Alert showIcon type={results.every((x) => x.ok) ? "success" : "warning"}
        message={`已完成 ${results.filter((x) => x.ok).length} 笔关联，失败 ${results.filter((x) => !x.ok).length} 笔`}
        description={<div>{results.map((r, index) => <div key={index}>{r.orderNo} ← {r.invoiceNo}：{r.message}</div>)}</div>} />}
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
      {hasRemaining && <>
        <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
          <Space wrap size={12}>
            <span>本次关联合计 <strong>¥{money(totalCents / 100)}</strong></span>
            {selectedInvoices.length > 0
              ? <>
                  <span>已选 <strong>{selectedInvoices.length}</strong> 张发票 · 可关联余额合计 <strong>¥{money(availableCents / 100)}</strong></span>
                  <span className="muted">关联后发票余额 ¥{money(Math.max(0, availableCents - totalCents) / 100)}</span>
                </>
              : <span className="muted">请在下表勾选一张或多张取得发票，系统会按勾选顺序自动分摊到各采购单</span>}
          </Space>
          {selectedInvoices.length > 0 && (
            <Space size={4}>
              <Button size="small" type="link" disabled={saving} onClick={() => setAmounts(distributeInvoiceBudget(selectedInvoices, orders))}>按余额重新分配</Button>
              <Button size="small" type="link" disabled={saving} onClick={() => applySelectedInvoices([])}>清空已选</Button>
            </Space>
          )}
        </Space>

        {selectedInvoices.length > 1 && pairs.length > 0 && !validationError && (
          <Alert
            type="info"
            showIcon
            message={`多票自动分摊预览（共 ${pairs.length} 笔关联，一键提交）：`}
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

        {selectedInvoices.length > 0 && entries.map(({ order, cents }) => {
        const difference = round2(order.linkedInvoice + cents / 100 - order.purchaseCost);
        return difference !== 0 ? <Alert key={order.sourceId} type="warning" showIcon
          message={`${order.orderNo} 关联后发票金额与采购金额相差 ¥${money(difference)}，请核对是否全部到票。`} /> : null;
      })}
      {validationError && <Alert type="warning" showIcon message={validationError} />}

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
            { title: "可关联含税", dataIndex: "coffee_available_amount", width: 112, align: "right", render: (v: string) => v ? money(Number(v)) : "—" },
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
      </>}
    </Space>
  </Modal>
  {preview && <InvoicePreview data={preview.data} loading={preview.loading} error={preview.error}
    close={() => setPreview(null)} project="采购入库核对"
    actions={<Button type="primary" size="small" onClick={() => setPreview(null)}>关闭预览</Button>} />}
  </>;
}
