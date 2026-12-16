import { useEffect, useState } from "react";
import { Alert, Button, Card, Checkbox, Input, Modal, Select, Space, Table, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";

type Entity = { id: number; name: string; is_active: boolean };
const categories = [
  { value: "sales_ledger", label: "销售单及明细" },
  { value: "purchase_finished", label: "正品采购入库及库存" },
  { value: "purchase_consumable", label: "耗材采购入库及库存" },
  { value: "bank", label: "银行流水" },
  { value: "input", label: "取得发票" },
  { value: "output", label: "开具发票" },
];
const names: Record<string, string> = {
  sales_order_ledger: "销售单", sales_order_ledger_lines: "销售单明细",
  purchase_sources: "采购来源", goods_receipts: "采购入库单", goods_receipt_lines: "采购入库明细",
  inventory_lots: "库存批次", inventory_movements: "库存流水",
  bank_transactions: "银行流水", invoices: "发票", invoice_lines: "发票明细",
  evidence_links: "业务附件关联", import_staged_rows: "加工明细",
};
type Source = { id: number; filename: string; period: string | null; active_batches: number };
type SourcePage = { items: Source[]; next_after_id: number | null };
type Plan = {
  entity_id: number; category: string; file_ids: number[]; files: { id: number; filename: string }[];
  raw_rows_retained: number; batches_reset: number; deleted: Record<string, number>;
  purchase_sources_retained: number; can_cleanup: boolean; blockers: string[]; fingerprint: string;
};
const root = "/api/v1/system/data-rebuild/cleanup";
const confirmWord = "确认清理加工数据";

export default function DataCleanupPanel({ entities }: { entities: Entity[] }) {
  const [entity, setEntity] = useState<number>();
  const [category, setCategory] = useState("sales_ledger");
  const [files, setFiles] = useState<Source[]>([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [plan, setPlan] = useState<Plan>();
  const [result, setResult] = useState<Plan>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [open, setOpen] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [reason, setReason] = useState("");
  const [word, setWord] = useState("");

  useEffect(() => { if (entities.length === 1) setEntity(entities[0].id); }, [entities]);
  useEffect(() => {
    if (!entity) return;
    let active = true;
    const controller = new AbortController();
    setLoading(true); setError(""); setFiles([]); setNext(null);
    void apiFetch<SourcePage>(root + "/files?entity_id=" + entity + "&category=" + category, { signal: controller.signal, cache: "no-store" })
      .then(data => { if (active) { setFiles(data.items); setNext(data.next_after_id); } })
      .catch(e => { if (active) setError((e as Error).message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; controller.abort(); };
  }, [entity, category, refresh]);

  function invalidate() { setPlan(undefined); setResult(undefined); setError(""); }
  function changeScope() { setSelected([]); setFiles([]); setNext(null); invalidate(); }
  async function more() {
    if (!entity || next === null) return;
    setLoading(true); setError("");
    try {
      const page = await apiFetch<SourcePage>(root + "/files?entity_id=" + entity + "&category=" + category + "&after_id=" + next, { cache: "no-store" });
      setFiles(old => [...old, ...page.items]); setNext(page.next_after_id);
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }
  async function preview() {
    if (!selected.length || !entity) return;
    invalidate(); setBusy(true);
    try {
      setPlan(await apiFetch<Plan>(root + "/preview", {
        method: "POST", body: JSON.stringify({ entity_id: entity, category, file_ids: selected }),
      }));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function execute() {
    if (!plan?.can_cleanup || !confirmed || !reason.trim() || word !== confirmWord) return;
    setBusy(true); setError("");
    try {
      const out = await apiFetch<Plan>(root + "/execute", {
        method: "POST", body: JSON.stringify({ entity_id: plan.entity_id, category: plan.category,
          file_ids: plan.file_ids, fingerprint: plan.fingerprint, confirmation: word, reason: reason.trim(),
          source_backup_confirmed: confirmed }),
      });
      setOpen(false); setPlan(undefined); setSelected([]); setResult(out); setRefresh(v => v + 1);
    } catch (e) {
      setOpen(false); setPlan(undefined); setError((e as Error).message);
    } finally { setBusy(false); }
  }
  const locked = busy || loading || open;
  return <Card size="small" title="手动清理加工数据">
    <Alert type="info" showIcon message="只清理选中的业务加工数据。R2 原件、Originals 原始行、货品档案、仓库、银行账户、系统配置和审计日志全部保留。"
      description="已出库、耗材扣减、已关联财务或已结账记录会被拦截；非原件导入的人工单据不在此功能范围内。" />
    <Space wrap style={{ margin: "12px 0" }}>
      <Select<number> placeholder="经营主体" style={{ minWidth: 200 }} value={entity} disabled={locked}
        options={entities.map(e => ({ value: e.id, label: e.name }))} onChange={v => { changeScope(); setEntity(v); }} />
      <Select style={{ minWidth: 220 }} value={category} disabled={locked} options={categories}
        onChange={v => { changeScope(); setCategory(v); }} />
      <Button disabled={locked || !entity} onClick={() => { changeScope(); setRefresh(v => v + 1); }}>刷新</Button>
      <Button type="primary" disabled={locked || selected.length === 0 || selected.length > 20 || !entity} loading={busy} onClick={() => void preview()}>检查清理范围</Button>
    </Space>
    <Table<Source> size="small" rowKey="id" dataSource={files} loading={loading}
      pagination={{ pageSize: 8, showSizeChanger: false }} scroll={{ x: 520 }}
      locale={{ emptyText: entity ? "该分类没有原件记录" : "请选择经营主体" }}
      rowSelection={{ selectedRowKeys: selected, preserveSelectedRowKeys: true,
        getCheckboxProps: () => ({ disabled: locked }),
        onChange: keys => { if (keys.length > 20) { setError("单次最多选择 20 份原件"); return; }
          invalidate(); setSelected(keys.map(Number)); } }}
      columns={[
        { title: "原始文件（保留）", dataIndex: "filename" },
        { title: "期间", dataIndex: "period", width: 110, render: v => v || "待核验" },
        { title: "有效加工批次", dataIndex: "active_batches", width: 135 },
      ]} />
    <Space wrap><Typography.Text type="secondary">已选 {selected.length} 份（最多 20 份）</Typography.Text>
      {next !== null && <Button size="small" disabled={locked} onClick={() => void more()}>加载更多原件</Button>}
    </Space>
    {error && <Alert type="error" showIcon style={{ marginTop: 12 }} message={error} />}
    {plan && <Card size="small" style={{ marginTop: 12 }} title="清理影响预览">
      <Typography.Paragraph>保留原件 {plan.files.length} 份 · 原始行 {plan.raw_rows_retained} 条 · 重置加工批次 {plan.batches_reset} 个</Typography.Paragraph>
      <Table size="small" pagination={false} rowKey="key" columns={[
        { title: "待清理内容", dataIndex: "label" }, { title: "行数", dataIndex: "count", align: "right" },
      ]} dataSource={Object.entries(plan.deleted).map(([key, count]) => ({ key, label: names[key] || key, count }))} />
      {plan.purchase_sources_retained > 0 && <Typography.Paragraph type="secondary">另保留 {plan.purchase_sources_retained} 条共享或人工采购来源。</Typography.Paragraph>}
      {plan.blockers.length > 0 ? <Alert style={{ marginTop: 12 }} type="warning" showIcon message="暂不可清理"
        description={<ul>{plan.blockers.map(b => <li key={b}>{b}</li>)}</ul>} /> :
        <Button style={{ marginTop: 12 }} type="primary" danger disabled={locked || !plan.can_cleanup} onClick={() => {
          setConfirmed(false); setWord(""); setReason(""); setOpen(true);
        }}>清理所选加工数据</Button>}
    </Card>}
    {result && <Alert type="success" style={{ marginTop: 12 }} showIcon message="加工数据清理完成"
      description={`已删除 ${Object.values(result.deleted).reduce((a,b) => a+b, 0)} 条加工及关联记录，重置 ${result.batches_reset} 个批次。原件和原始行未删除，可重新导入。`} />}
    <Modal title="确认清理加工数据" open={open} onCancel={() => { if (!busy) setOpen(false); }}
      maskClosable={false} closable={!busy} keyboard={!busy}
      onOk={() => void execute()} confirmLoading={busy} okText="确认清理" cancelText="取消"
      okButtonProps={{ danger: true, disabled: !confirmed || !reason.trim() || word !== confirmWord }}>
      <Space direction="vertical" style={{ width: "100%" }}>
        <Alert type="warning" showIcon message="本操作不能直接撤销。请先备份数据库并确认原件可重新导入；操作不会删除 R2 或 Originals。" />
        <Checkbox checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)}>我已备份数据库，并确认有原始资料可重新导入</Checkbox>
        <Input.TextArea value={reason} maxLength={500} rows={2} placeholder="填写清理原因" disabled={busy} onChange={e => setReason(e.target.value)} />
        <Input value={word} placeholder={"输入 " + confirmWord} disabled={busy} onChange={e => setWord(e.target.value)} />
      </Space>
    </Modal>
  </Card>;
}
