import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Checkbox, Input, Modal, Space, Table, Tag, Tooltip, Typography } from "antd";
import { apiFetch, notifyCoffeeInvoiceLinksChanged } from "../../shared/api/client";
import { l1Api } from "../../shared/api/l1";
import type { DirectGoodsReceiptDTO } from "../../shared/api/coffee";
import { l3Api, type InvoicePreviewDTO } from "../../shared/api/l3";
import { InvoicePreview } from "../treasury/InvoicePreview";

type PoolRow = {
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
const centsOf = (n: number) => Math.round(n * 100);
const money = (n: number) => n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function buildOrders(receipts: DirectGoodsReceiptDTO[]): PurchaseOrder[] {
  const map = new Map<number, PurchaseOrder>();
  for (const r of receipts) {
    if (!r.purchase_source_id) continue;
    const lineTotal = r.lines.reduce((total, line) => total + Number(line.line_cost_total || 0), 0);
    const cost = round2(Number(r.finance_summary?.purchase_cost_amount ?? lineTotal));
    const linked = round2(Number(r.finance_summary?.invoice_amount ?? 0));
    const existing = map.get(r.purchase_source_id);
    if (existing) {
      existing.purchaseCost = Math.max(existing.purchaseCost, cost);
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
      });
    }
  }
  // 自动分配时优先满足最早的采购订单
  return [...map.values()].sort(
    (a, b) => (a.orderDate || "9999-12-31").localeCompare(b.orderDate || "9999-12-31") || a.orderNo.localeCompare(b.orderNo),
  );
}

export default function PurchaseInvoiceClaimModal({ receipts, onClose, onSaved }: {
  receipts: DirectGoodsReceiptDTO[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const entityId = receipts[0]?.entity_id;
  const [orders, setOrders] = useState<PurchaseOrder[]>(() => buildOrders(receipts));
  const [line, setLine] = useState<number>();
  const [rows, setRows] = useState<PoolRow[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [amounts, setAmounts] = useState<Record<number, string>>({});
  const [search, setSearch] = useState("");
  const suppliers = useMemo(() => Array.from(new Set(orders.map((o) => o.supplier).filter(Boolean))), [orders]);
  const supplier = suppliers.length === 1 ? suppliers[0] : "";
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

  useEffect(() => {
    if (!entityId) return;
    let active = true;
    setLoading(true);
    setError("");
    setFallbackNotice("");
    l1Api.projectScopes().then(async (scopes) => {
      const scope = scopes.find((x) => x.entity_id === entityId && x.business_line_code === "coffee" && x.can_classify);
      if (!scope) throw new Error("当前账号没有该主体咖啡项目的发票领取权限");
      let data = await fetchRows(scope.business_line_id, 0, supplier);
      let matchedOnly = Boolean(supplier);
      let notice = "";
      if (supplier && data.length === 0) {
        data = await fetchRows(scope.business_line_id, 0, "");
        matchedOnly = false;
        notice = `未按供应商「${supplier}」匹配到待关联发票（常见于平台店铺名与开票抬头不一致），已自动展开全部待关联发票。`;
      }
      if (active) {
        setLine(scope.business_line_id);
        setOnlySupplier(matchedOnly);
        setFallbackNotice(notice);
        setRows(data);
        setNext(data.length === pageSize ? data[data.length - 1].id : null);
      }
    }).catch((e) => { if (active) setError(msg(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [entityId, supplier, fetchRows]);

  async function toggleOnlySupplier(checked: boolean) {
    if (!line) return;
    setOnlySupplier(checked);
    setFallbackNotice("");
    setSelectedId(null);
    setAmounts({});
    setNext(null);
    setLoading(true);
    setError("");
    try {
      const data = await fetchRows(line, 0, checked ? supplier : "");
      setRows(data);
      setNext(data.length === pageSize ? data[data.length - 1].id : null);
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

  /** 把所选发票的可关联余额按最早采购单优先拆分，逐单封顶“剩余可关联”。 */
  function distribute(invoice: PoolRow, base: PurchaseOrder[]): Record<number, string> {
    let left = centsOf(Number(invoice.coffee_available_amount ?? 0));
    const nextAmounts: Record<number, string> = {};
    for (const order of base) {
      if (left <= 0) break;
      const remain = centsOf(order.remaining);
      if (remain <= 0) continue;
      const give = Math.min(remain, left);
      nextAmounts[order.sourceId] = (give / 100).toFixed(2);
      left -= give;
    }
    return nextAmounts;
  }

  function pickInvoice(invoice: PoolRow) {
    if (saving || invoice.id === selectedId) return;
    setSelectedId(invoice.id);
    setAmounts(distribute(invoice, orders));
  }

  const selectedInvoice = rows.find((r) => r.id === selectedId) ?? null;
  const availableCents = selectedInvoice ? centsOf(Number(selectedInvoice.coffee_available_amount ?? 0)) : 0;

  const { entries, validationError, totalCents } = useMemo(() => {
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
    if (!firstError && selectedInvoice && total > availableCents) {
      firstError = `本次关联合计 ¥${money(total / 100)} 超过所选发票可关联余额 ¥${money(availableCents / 100)}`;
    }
    return { entries: list, validationError: firstError, totalCents: total };
  }, [orders, amounts, selectedInvoice, availableCents]);

  async function submit() {
    if (!line || !selectedInvoice || !entries.length || validationError || savingRef.current) return;
    savingRef.current = true;
    setSaving(true);
    setError("");
    const invoice = selectedInvoice;
    const outcomes: Outcome[] = [];
    for (const entry of entries) {
      try {
        await apiFetch(root + "/coffee-purchase-claims", {
          method: "POST",
          body: JSON.stringify({
            entity_id: entityId,
            business_line_id: line,
            allocation_id: invoice.id,
            purchase_source_id: entry.order.sourceId,
            amount: entry.amount,
            reason: "采购入库关联发票：" + entry.order.orderNo,
          }),
        });
        outcomes.push({ sourceId: entry.order.sourceId, orderNo: entry.order.orderNo, invoiceNo: invoice.invoice_no, ok: true, message: `已关联 ¥${entry.amount}` });
      } catch (e) {
        outcomes.push({ sourceId: entry.order.sourceId, orderNo: entry.order.orderNo, invoiceNo: invoice.invoice_no, ok: false, message: msg(e) });
      }
    }
    const linkedCents = new Map<number, number>();
    for (const outcome of outcomes) {
      if (!outcome.ok) continue;
      const entry = entries.find((item) => item.order.sourceId === outcome.sourceId);
      if (entry) linkedCents.set(outcome.sourceId, entry.cents);
    }
    const nextOrders = orders.map((order) => {
      const cents = linkedCents.get(order.sourceId);
      if (!cents) return order;
      const linkedInvoice = round2(order.linkedInvoice + cents / 100);
      return { ...order, linkedInvoice, remaining: Math.max(0, round2(order.purchaseCost - linkedInvoice)) };
    });
    setOrders(nextOrders);
    setResults(outcomes);
    setSelectedId(null);
    setAmounts({});
    const anyOk = outcomes.some((o) => o.ok);
    if (anyOk) {
      notifyCoffeeInvoiceLinksChanged();
      onSaved();
    }
    if (anyOk) {
      // 刷新发票池：已关联的发票可关联余额减少，领满后自动移出列表
      try {
        const data = await fetchRows(line, 0, onlySupplier ? supplier : "");
        setRows(data);
        setNext(data.length === pageSize ? data[data.length - 1].id : null);
      } catch (e) {
        setError(msg(e));
      }
    }
    savingRef.current = false;
    setSaving(false);
  }

  const visible = rows.filter((r) => [r.invoice_no, r.counterparty_name, r.item_summary].join(" ").includes(search.trim()));
  const hasRemaining = orders.some(o => centsOf(o.remaining) > 0);
  const okText = selectedInvoice
    ? `确认关联${entries.length ? `（${entries.length} 张采购单 · ¥${money(totalCents / 100)}）` : ""}`
    : "请先选择发票";

  return <><Modal open title="采购入库 · 关联取得发票" width="min(1200px, 96vw)" style={{ top: "2vh" }}
    styles={{ body: { maxHeight: "80vh", overflowY: "auto" } }}
    onCancel={() => { if (!saving) onClose(); }} cancelButtonProps={{ disabled: saving }} closable={!saving} maskClosable={false}
    keyboard={!saving} onOk={() => void submit()} okText={okText} cancelText="关闭" confirmLoading={saving}
    okButtonProps={{ disabled: saving || loading || !line || !selectedInvoice || !entries.length || Boolean(validationError) }}>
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
      {hasRemaining && <>
        <Space wrap style={{ width: "100%", justifyContent: "space-between" }}>
          <Space wrap size={12}>
            <span>本次关联合计 <strong>¥{money(totalCents / 100)}</strong></span>
            {selectedInvoice
              ? <>
                  <span>所选发票可关联余额 <strong>¥{money(availableCents / 100)}</strong></span>
                  <span className="muted">关联后发票余额 ¥{money(Math.max(0, availableCents - totalCents) / 100)}</span>
                </>
              : <span className="muted">请在下表选择一张取得发票，系统会按余额自动填入各采购单</span>}
          </Space>
          {selectedInvoice && <Button size="small" type="link" disabled={saving} onClick={() => setAmounts(distribute(selectedInvoice, orders))}>按余额重新分配</Button>}
        </Space>

        {fallbackNotice && <Alert type="warning" showIcon message={fallbackNotice} />}
        {error && <Alert type="error" showIcon message={error} />}
        {selectedInvoice && entries.map(({ order, cents }) => {
        const difference = round2(order.linkedInvoice + cents / 100 - order.purchaseCost);
        return difference !== 0 ? <Alert key={order.sourceId} type="warning" showIcon
          message={`${order.orderNo} 关联后发票金额与采购金额相差 ¥${money(difference)}，请核对是否全部到票。`} /> : null;
      })}
      {validationError && <Alert type="warning" showIcon message={validationError} />}
        {results.length > 0 && <Alert showIcon type={results.every((x) => x.ok) ? "success" : "warning"}
          message={`已关联 ${results.filter((x) => x.ok).length} 张采购单，未完成 ${results.filter((x) => !x.ok).length} 张`}
          description={<div>{results.map((r, index) => <div key={index}>{r.orderNo} ← {r.invoiceNo}：{r.message}</div>)}</div>} />}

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
          scroll={{ x: 1060 }}
          rowSelection={{
            type: "radio",
            selectedRowKeys: selectedId ? [selectedId] : [],
            onChange: (keys) => {
              const id = Number(keys[0]);
              const row = rows.find((r) => r.id === id);
              if (row) pickInvoice(row);
            },
            getCheckboxProps: () => ({ disabled: saving }),
          }}
          onRow={(row) => ({ onClick: () => pickInvoice(row), onDoubleClick: () => void previewInvoice(row), style: { cursor: "pointer" } })}
          columns={[
            { title: "发票号码", dataIndex: "invoice_no", width: 215, render: (v: string) => <span className="mono" style={{ whiteSpace: "nowrap" }}>{v}</span> },
            { title: "开票日期", dataIndex: "issue_date", width: 112, render: (v: string) => <span style={{ whiteSpace: "nowrap" }}>{v}</span> },
            { title: "供应商", dataIndex: "counterparty_name", width: 185, ellipsis: true },
            { title: "商品", dataIndex: "item_summary", width: 230, ellipsis: { showTitle: false },
              render: (v: string) => <Tooltip title={v}><span style={{ whiteSpace: "nowrap" }}>{v}</span></Tooltip> },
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
          <span className="muted">双击发票或点击「查看发票」预览票面。仅显示咖啡项目尚有可关联余额的取得发票。已选 {selectedId ? 1 : 0} 张发票。</span>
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
