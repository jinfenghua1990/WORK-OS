import { Alert, Button, Input, Modal, Space, Table, Tag } from "antd";
import { useEffect, useMemo, useState } from "react";
import { coffeeReceiptApi, type FinanceReconciliationDetailDTO } from "../../shared/api/coffee";
import type { InvoiceDTO } from "../../shared/api/l3";

type OrderLink = NonNullable<InvoiceDTO["coffee_order_links"]>[number];
type Trace = { sourceId: number; detail?: FinanceReconciliationDetailDTO; error?: string };

const paymentStatus: Record<string, string> = {
  paid: "付款已核对", partial: "部分付款已核对", unpaid: "付款待核实", unlinked: "未关联付款",
};
const linkKind: Record<string, string> = { bank_tx: "银行流水", personal_advance: "个人垫付", operating_expense: "费用 / 报销" };
const platform: Record<string, string> = { taobao: "淘宝", pdd: "拼多多", "1688": "1688", jd: "京东", other: "其他" };

export function CoffeeInvoiceOrderLinks({ invoice, onClose, canRelease, onReleased }: { invoice: InvoiceDTO | null; onClose: () => void; canRelease: boolean; onReleased: () => void }) {
  const orders = invoice?.coffee_order_links ?? [];
  const sourceKey = useMemo(() => [...new Set(orders.map(order => order.source_id))].sort((a,b)=>a-b).join(","), [orders]);
  const [rows, setRows] = useState<Trace[]>([]);
  const [loading, setLoading] = useState(false);
  const [releaseOrder, setReleaseOrder] = useState<OrderLink | null>(null);
  const [reason, setReason] = useState("");
  const [releasing, setReleasing] = useState(false);
  const [releaseError, setReleaseError] = useState("");
  const release = async () => {
    if (!releaseOrder || !reason.trim() || releasing) return;
    setReleasing(true); setReleaseError("");
    try {
      await coffeeReceiptApi.releaseFinanceLink(releaseOrder.source_id, releaseOrder.link_id, reason.trim());
      setReleaseOrder(null); setReason(""); onReleased(); onClose();
    } catch (error) { setReleaseError(error instanceof Error ? error.message : "取消关联失败"); }
    finally { setReleasing(false); }
  };

  useEffect(() => {
    if (!invoice || !sourceKey) { setRows([]); return; }
    let active = true;
    const sourceIds = sourceKey.split(",").map(Number);
    setRows([]); setLoading(true);
    Promise.all(sourceIds.map(async sourceId => {
      try { return { sourceId, detail: await coffeeReceiptApi.getFinanceReconciliation(sourceId) }; }
      catch (error) { return { sourceId, error: error instanceof Error ? error.message : "读取失败" }; }
    })).then(result => { if (active) setRows(result); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [invoice?.id, sourceKey]);

  return <Modal open={!!invoice} title={`订单与付款关联 · ${invoice?.invoice_no ?? ""}`} onCancel={onClose} footer={null} width={920}>
    <Alert type="info" showIcon message="付款信息按采购订单展示；一张发票可关联多张订单，订单付款金额不等同于本票已付金额。" style={{ marginBottom: 12 }} />
    <Table<OrderLink> size="small" rowKey="link_id" pagination={false} dataSource={orders} scroll={{ x: 700 }} columns={[
      { title: "平台订单号", dataIndex: "order_no", width: 200 },
      { title: "平台", dataIndex: "platform_code", width: 90, render: (v: string) => platform[v] ?? v },
      { title: "供应商", dataIndex: "supplier_name", ellipsis: true, render: (v: string) => v || "—" },
      { title: "本票关联金额", dataIndex: "amount", align: "right", width: 130, render: (v: string | null) => v === null ? "待核实" : `¥${Number(v).toFixed(2)}` },
      { title: "关联状态", dataIndex: "status", width: 100, render: (v: string) => <Tag color={v === "active" ? "green" : "orange"}>{v === "active" ? "已关联" : "待确认"}</Tag> },
      ...(canRelease ? [{ title: "操作", width: 100, render: (_: unknown, row: OrderLink) => <Button type="link" danger size="small" onClick={() => { setReleaseOrder(row); setReason(""); setReleaseError(""); }}>取消关联</Button> }] : []),
    ]} />
    <Modal open={!!releaseOrder} title="取消发票与采购订单关联" onCancel={() => !releasing && setReleaseOrder(null)} onOk={() => void release()} confirmLoading={releasing} okText="确认取消关联" cancelText="返回" okButtonProps={{ danger: true, disabled: !reason.trim() }}>
      <p>仅解除此发票与所选订单的关联，保留发票原件。已关联过账凭证的发票须先按财务流程处理。</p>
      {releaseError && <Alert type="error" showIcon message={releaseError} />}
      <Input.TextArea rows={3} value={reason} onChange={e => setReason(e.target.value)} placeholder="填写取消原因（记录审计日志）" />
    </Modal>
    {orders.length > 0 && <div style={{ marginTop: 14 }}>
      <strong>订单付款及垫付记录</strong>
      {loading && <p>正在读取付款关联…</p>}
      {rows.map(row => {
        const order = orders.find(item => item.source_id === row.sourceId);
        const payments = row.detail?.links.filter(link => ["bank_tx", "personal_advance", "operating_expense"].includes(link.link_kind) && link.status !== "released") ?? [];
        return <div key={row.sourceId} style={{ marginTop: 10 }}>
          <Space wrap><strong>{order?.order_no ?? `采购来源 #${row.sourceId}`}</strong>
            {row.detail && <Tag>{paymentStatus[row.detail.summary.payment_status] ?? "付款状态待核实"}</Tag>}
          </Space>
          {row.error ? <Alert type="warning" showIcon message={`付款关联读取失败：${row.error}`} /> :
            payments.length ? <Table size="small" rowKey="id" pagination={false} dataSource={payments} scroll={{ x: 650 }} columns={[
              { title: "类型", dataIndex: "link_kind", width: 100, render: (v: string) => linkKind[v] ?? v },
              { title: "记录", dataIndex: "doc_no", width: 130 },
              { title: "日期", dataIndex: "doc_date", width: 110, render: (v: string | null) => v || "—" },
              { title: "对方", dataIndex: "party_name", ellipsis: true, render: (v: string) => v || "—" },
              { title: "关联金额", dataIndex: "linked_amount", width: 110, align: "right", render: (v: string | null) => v === null ? "待核实" : `¥${Number(v).toFixed(2)}` },
              { title: "记录状态", dataIndex: "live_status_label", width: 110 },
              { title: "关联", dataIndex: "status", width: 90, render: (v: string) => v === "active" ? "已关联" : "待确认" },
            ]} /> : <p>未找到关联的银行流水或垫付记录。</p>}
        </div>;
      })}
    </div>}
  </Modal>;
}
