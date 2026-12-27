import { Alert, Input, Modal, Table } from "antd";
import { useState } from "react";
import { coffeeReceiptApi } from "../../shared/api/coffee";
import type { InvoiceDTO } from "../../shared/api/l3";

export function BulkInvoiceOrderRelease({ invoices, onClose, onDone }: { invoices: InvoiceDTO[]; onClose: () => void; onDone: () => void }) {
  const links = invoices.flatMap(invoice => (invoice.coffee_order_links ?? []).map(link => ({ ...link, invoiceNo: invoice.invoice_no })));
  const [ids, setIds] = useState<number[]>(() => links.map(link => link.link_id));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState(0);
  const [results, setResults] = useState<Record<number, string>>({});
  const [finished, setFinished] = useState(false);
  const submit = async () => {
    if (busy || !reason.trim() || !ids.length) return;
    const targets = links.filter(link => ids.includes(link.link_id));
    setBusy(true); setProgress(0);
    const outcome: Record<number, string> = {};
    for (const [index, link] of targets.entries()) {
      try { await coffeeReceiptApi.releaseFinanceLink(link.source_id, link.link_id, reason.trim()); outcome[link.link_id] = "已取消"; }
      catch (error) { outcome[link.link_id] = error instanceof Error ? error.message : "取消失败"; }
      setProgress(index + 1); setResults({ ...outcome });
    }
    setBusy(false); setFinished(true); onDone();
  };
  return <Modal open title="批量取消发票与采购订单关联" width={900} onCancel={() => !busy && onClose()} onOk={() => void submit()} confirmLoading={busy} okText="确认取消所选关联" cancelText={finished ? "关闭" : "返回"} okButtonProps={{ danger: true, disabled: finished || !ids.length || !reason.trim() }}>
    <Alert type="warning" showIcon message="请核对发票和订单。取消仅解除关联，保留原件；已关联过账凭证的记录将被拦截。" style={{ marginBottom: 12 }} />
    <Table rowKey="link_id" size="small" dataSource={links} pagination={{ pageSize: 8 }} scroll={{ x: 650 }} rowSelection={{ selectedRowKeys: ids, onChange: keys => setIds(keys.map(Number)), getCheckboxProps: () => ({ disabled: busy || finished }) }} columns={[
      { title: "发票号码", dataIndex: "invoiceNo" }, { title: "采购订单", dataIndex: "order_no" },
      { title: "关联金额", dataIndex: "amount" }, { title: "结果", render: (_, link) => results[link.link_id] ?? "—" },
    ]} />
    {(busy || finished) && <p>已处理 {progress} 条，成功 {Object.values(results).filter(v => v === "已取消").length} 条。失败原因见上表。</p>}
    <Input.TextArea rows={3} value={reason} disabled={busy || finished} onChange={e => setReason(e.target.value)} placeholder="填写批量取消原因（记录审计日志）" style={{ marginTop: 12 }} />
  </Modal>;
}
