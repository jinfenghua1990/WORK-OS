import { useEffect, useState } from "react";
import { Alert, Button, Card, Tooltip, Checkbox, Input, Modal, Select, Space, Table, Typography } from "antd";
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
type Layer = "business" | "originals" | "r2";
const layerNames: Record<Layer,string> = {business:"Supabase Business（业务数据）",originals:"Supabase Originals（原始数据）",r2:"Cloudflare R2（原始文件）"};
type Plan = {
  layers: Layer[]; raw_rows_to_delete: number; raw_batches_to_delete:number; raw_chunks_to_delete:number; r2_objects_to_delete:number;
  ok?:boolean; layer_status?:Record<Layer,string>; message?:string;
  entity_id: number; category: string; file_ids: number[]; files: { id: number; filename: string }[];
  raw_rows_retained: number; batches_reset: number; deleted: Record<string, number>;
  purchase_sources_retained: number; can_cleanup: boolean; blockers: string[]; fingerprint: string;
};
const root = "/api/v1/system/data-rebuild/cleanup";
const confirmWord = "确认清理所选层";

export default function DataCleanupPanel({ entities, inspect, rebuild }: { entities: Entity[]; inspect:(file?:Source)=>void; rebuild:(entity:number,file?:Source)=>void }) {
  const [entity, setEntity] = useState<number>();
  const [layers, setLayers] = useState<Layer[]>([]);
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
    setLoading(true); setFiles([]); setNext(null);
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
  async function preview(ids = selected) {
    if (!ids.length || !entity || locked) return;
    if (!layers.length) { setError("请先在上方勾选需要清理的存储层"); return; }
    invalidate(); setBusy(true);
    try {
      setPlan(await apiFetch<Plan>(root + "/layers/preview", {
        method: "POST", body: JSON.stringify({ entity_id: entity, category, file_ids: ids, layers }),
      }));
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function execute() {
    if (!plan?.can_cleanup || !confirmed || !reason.trim() || word !== confirmWord) return;
    setBusy(true); setError("");
    try {
      const out = await apiFetch<Plan>(root + "/layers/execute", {
        method: "POST", body: JSON.stringify({ entity_id: plan.entity_id, category: plan.category,
          file_ids: plan.file_ids, layers: plan.layers, fingerprint: plan.fingerprint, confirmation: word, reason: reason.trim(),
          source_backup_confirmed: confirmed }),
      });
      setOpen(false); setPlan(undefined); setSelected([]); setResult(out); setRefresh(v => v + 1);
    } catch (e) {
      setOpen(false); setPlan(undefined); setError((e as Error).message);
    } finally { setBusy(false); }
  }
  const locked = busy || loading || open;
  return <Card size="small" title="三层数据清理">
    <div style={{display:"flex",alignItems:"center",gap:8,flexWrap:"wrap",marginBottom:12}}>
      <Space wrap>
      {(Object.keys(layerNames) as Layer[]).map(layer => <Checkbox key={layer} checked={layers.includes(layer)} disabled={locked} onChange={e => { invalidate(); setLayers(old => e.target.checked ? [...old, layer] : old.filter(x=>x!==layer)); }}>{layerNames[layer]}</Checkbox>)}
      <Button size="small" disabled={locked} onClick={()=>{invalidate();setLayers(["r2","originals","business"]);}}>三层全选</Button>
      <Button size="small" disabled={locked} onClick={()=>{invalidate();setLayers([]);}}>取消</Button>
    </Space>
    <Space wrap>
      <Select<number> placeholder="经营主体" style={{ minWidth: 200 }} value={entity} disabled={locked}
        options={entities.map(e => ({ value: e.id, label: e.name }))} onChange={v => { changeScope(); setEntity(v); }} />
      <Select style={{ minWidth: 220 }} value={category} disabled={locked} options={categories}
        onChange={v => { changeScope(); setCategory(v); }} />
      <Button disabled={locked || !entity} onClick={() => { changeScope(); setRefresh(v => v + 1); }}>刷新</Button>
    </Space>
    <Space wrap style={{marginLeft:"auto"}}>
      <Typography.Text type="secondary">已选 {selected.length} / 20</Typography.Text>
      <Button disabled={locked} onClick={()=>inspect()}>全库一致性检查</Button>
      <Button disabled={locked||!entity} onClick={()=>entity&&rebuild(entity)}>业务重建</Button>
      <Button danger disabled={locked || selected.length === 0 || selected.length > 20 || !entity || !layers.length} loading={busy} onClick={() => void preview()}>批量清理</Button>
    </Space>
    </div>
    <Typography.Paragraph type="secondary">清理原始数据须同时勾选业务数据。仅删除 R2 文件会保留档案引用。三层全选可从零重新上传。</Typography.Paragraph>
    {error && <Alert type="error" showIcon message={error} />}
    <Table<Source> size="small" rowKey="id" dataSource={files} loading={loading}
      pagination={{ pageSize: 8, showSizeChanger: false }} scroll={{ x: 745 }}
      locale={{ emptyText: entity ? "该分类没有原件记录" : "请选择经营主体" }}
      rowSelection={{ selectedRowKeys: selected, preserveSelectedRowKeys: true,
        getCheckboxProps: () => ({ disabled: locked }),
        onChange: keys => { if (keys.length > 20) { setError("单次最多选择 20 份原件"); return; }
          invalidate(); setSelected(keys.map(Number)); } }}
      columns={[
        { title: "原始文件", dataIndex: "filename" },
        { title: "期间", dataIndex: "period", width: 110, render: v => v === "INIT" ? "历史初始化" : v || "待核验" },
        { title: "有效加工批次", dataIndex: "active_batches", width: 135 },
        { title:"操作", fixed:"right", width:210, render:(_,row)=><Space size={2}>
          <Button type="link" size="small" disabled={locked} onClick={()=>inspect(row)}>检查</Button>
          <Button type="link" size="small" disabled={locked||!entity} onClick={()=>entity&&rebuild(entity,row)}>重建</Button>
          <Tooltip title="仅预览本文件所选层的删除范围"><Button danger type="link" size="small" disabled={locked} onClick={()=>void preview([row.id])}>删除</Button></Tooltip>
        </Space> },
      ]} />
    {next !== null && <Button disabled={locked} onClick={()=>void more()}>加载更多原件</Button>}
    {plan && <Modal open={!open} title="清理影响预览" width={800} footer={null} onCancel={()=>setPlan(undefined)}>
      <Typography.Paragraph>{plan.files.map(f=>f.filename).join("、")}</Typography.Paragraph>
      <Typography.Paragraph>所选 {plan.files.length} 份 · {plan.layers.map(x=>layerNames[x]).join(" / ")}</Typography.Paragraph>
      <Typography.Paragraph>R2 待删除对象 {plan.r2_objects_to_delete} 个 · Originals 待删除分块 {plan.raw_chunks_to_delete} 个 / 原始行 {plan.raw_rows_to_delete} 条 / 批次 {plan.raw_batches_to_delete} 个 · Business 重置加工批次 {plan.batches_reset} 个</Typography.Paragraph>
      <Table size="small" pagination={false} rowKey="key" columns={[
        { title: "待清理内容", dataIndex: "label" }, { title: "行数", dataIndex: "count", align: "right" },
      ]} dataSource={Object.entries(plan.deleted).map(([key, count]) => ({ key, label: names[key] || key, count }))} />
      {plan.purchase_sources_retained > 0 && <Typography.Paragraph type="secondary">另保留 {plan.purchase_sources_retained} 条共享或人工采购来源。</Typography.Paragraph>}
      {plan.blockers.length > 0 ? <Alert style={{ marginTop: 12 }} type="warning" showIcon message="暂不可清理"
        description={<ul>{plan.blockers.map(b => <li key={b}>{b}</li>)}</ul>} /> :
        <Button style={{ marginTop: 12 }} type="primary" danger disabled={locked || !plan.can_cleanup} onClick={() => {
          setConfirmed(false); setWord(""); setReason(""); setOpen(true);
        }}>执行清理</Button>}
    </Modal>}
    {result && <Alert type={result.ok ? "success" : "warning"} style={{ marginTop: 12 }} showIcon message={result.message || "清理结果"}
      description={result.layers.map(x => layerNames[x] + "：" + (result.layer_status?.[x] === "done" ? "完成" : result.layer_status?.[x] === "needs_verification" ? "部分执行或待核验" : "未执行")).join("；")} />}
    <Modal title="确认清理所选层" open={open} onCancel={() => { if (!busy) setOpen(false); }}
      maskClosable={false} closable={!busy} keyboard={!busy}
      onOk={() => void execute()} confirmLoading={busy} okText="确认清理" cancelText="取消"
      okButtonProps={{ danger: true, disabled: !confirmed || !reason.trim() || word !== confirmWord }}>
      <Space direction="vertical" style={{ width: "100%" }}>
        <strong>{plan?.files.map(f=>f.filename).join("、")} · {plan?.layers.map(l=>layerNames[l]).join(" / ")}</strong>
        <Alert type="warning" showIcon message="本操作不可直接撤销。三层非同一事务；外部存储失败时将显示部分完成，须重新预览。请先另行备份数据库和原件，并确认备份可恢复。系统不会创建或验证备份。" />
        <Checkbox checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)}>我已备份数据库，并确认有原始资料可重新导入</Checkbox>
        <Input.TextArea value={reason} maxLength={500} rows={2} placeholder="填写清理原因" disabled={busy} onChange={e => setReason(e.target.value)} />
        <Input value={word} placeholder={"输入 " + confirmWord} disabled={busy} onChange={e => setWord(e.target.value)} />
      </Space>
    </Modal>
  </Card>;
}
