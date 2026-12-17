import { useEffect, useState } from "react";
import { Alert, Button, Card, Modal, Descriptions, Input, Select, Space, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";
import DataCleanupPanel from "./DataCleanupPanel";

type Entity = { id: number; code: string; name: string; is_active: boolean };
type Batch = { file_id: number; batch_id: number; batch_code: string; label: string; filename: string; source_rows: number };
type Mode = "replace" | "preserve";
type Plan = {
  mode: Mode; preserved_ids: number; changed_rows: number;
  changes: { table: string; id: number; fields: string[] }[];
  entity_id: number; batch_id: number; label: string; filename: string;
  raw_rows: number; current_records: number; current_lines: number;
  source_records: number; affected_from: string | null;
  blockers: string[]; can_rebuild: boolean; fingerprint: string;
};
type Result = { mode: Mode; preserved_ids?: number; changed_rows?: number; removed: number; rebuilt: number; duplicates_preserved: number; original_preserved: boolean };
const root = "/api/v1/system/data-rebuild";

type AuditItem = { batch_id: number; batch_type: string; file_id: number; status: "verified" | "inconsistent" | "not_verified"; issues: string[]; raw_rows: number | null; archived_rows: number | null };
type AuditPage = { items: AuditItem[]; next_after_id: number | null };
type ChunkPage = { scanned_chunks: number; candidates: { batch_id: number; sha256: string }[]; next_after_sha: string | null };
const issueLabels: Record<string, string> = {
  FILE_RECORD_MISSING: "缺少原件记录", FILE_ENTITY_MISMATCH: "原件主体不一致",
  RAW_ROWS_MISSING: "缺少原始行", MIXED_RAW_STORAGE: "原始行归档状态混合",
  RAW_COUNT_MISMATCH: "原始行数不一致", STAGED_ROW_REFERENCE_MISMATCH: "加工行引用不一致",
  SOURCE_LINK_MISSING: "缺少批次原件关联", AUDIT_LIMIT_EXCEEDED: "超出单次检查范围",
  BATCH_CHANGED_DURING_CHECK: "检查期间批次发生变化", RAW_ROW_SEQUENCE_MISMATCH: "原始行号不连续",
  RAW_BATCH_TOKEN_MISMATCH: "跨库批次标识不一致", FILE_SIZE_MISMATCH: "原件大小不一致",
  FILE_UNAVAILABLE_OR_CORRUPT: "原件无法读取或校验失败", ORIGINAL_PARSE_FAILED: "原件无法解析",
  RAW_FILE_CONTENT_MISMATCH: "原始行与原件内容不一致", RAW_DATABASE_UNAVAILABLE_OR_CORRUPT: "原始库不可用或校验失败",
};

function OriginalConsistencyPanel({ fileId }: { fileId?: number }) {
  const [items, setItems] = useState<AuditItem[]>([]);
  const [next, setNext] = useState<number | null>(0);
  const [chunks, setChunks] = useState<ChunkPage>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  async function scan(reset = false) {
    setLoading(true); setError("");
    try {
      const out = await apiFetch<AuditPage>("/api/v1/evidence/consistency/batches?limit=3&after_id=" + (reset ? 0 : next ?? 0) + (fileId ? "&file_id=" + fileId : ""), { cache: "no-store" });
      setItems(old => reset ? out.items : [...old, ...out.items]);
      setNext(out.next_after_id);
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }
  async function scanChunks(reset = false) {
    setLoading(true); setError("");
    try {
      setChunks(await apiFetch<ChunkPage>("/api/v1/evidence/consistency/unreferenced-chunks?after_sha=" +
        encodeURIComponent(reset ? "" : chunks?.next_after_sha ?? ""), { cache: "no-store" }));
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }
  useEffect(()=>{if(fileId)void scan(true)},[fileId]);
  return <Card size="small" title="原始凭证一致性检查">
    <Typography.Paragraph type="secondary">逐批校验原始文件、原始行、跨库引用和加工关联。只读检查，不改变业务、库存或财务记录。</Typography.Paragraph>
    <Space wrap>
      <Button disabled={loading || next === null} onClick={() => void scan()} loading={loading}>{items.length ? "检查下一批" : "开始检查"}</Button>
      <Button disabled={loading} onClick={() => void scan(true)}>重新检查</Button>
      {!fileId && <Button disabled={loading || chunks?.next_after_sha === null} onClick={() => void scanChunks()}>{chunks ? "下一页未引用分块" : "检查未引用分块"}</Button>}
      {chunks && <Button disabled={loading} onClick={() => void scanChunks(true)}>重新检查分块</Button>}
    </Space>
    {error && <Alert style={{ marginTop: 12 }} type="warning" showIcon message={error} />}
    {(items.length > 0 || next === null) && <div style={{ marginTop: 12 }}>
      <Typography.Paragraph>已检查 {items.length} 个批次 · 通过 {items.filter(x => x.status === "verified").length} · 异常 {items.filter(x => x.status === "inconsistent").length} · 未确认 {items.filter(x => x.status === "not_verified").length} · {next === null ? "已到末页" : "还有未检查批次"}</Typography.Paragraph>
      <div style={{ overflow: "auto", maxHeight: 320 }}>
        <table style={{ width: "100%", textAlign: "left" }}><thead><tr><th>批次</th><th>类型</th><th>原始行/跨库行</th><th>结果</th></tr></thead><tbody>
          {items.map(row => <tr key={row.batch_id}><td>#{row.batch_id}</td><td>{row.batch_type}</td><td>{row.raw_rows ?? "—"} / {row.archived_rows ?? "—"}</td>
            <td>{row.status === "verified" ? "通过" : row.status === "inconsistent" ? "异常" : "未确认"}{row.issues.length > 0 && " · " + row.issues.map(x => issueLabels[x] ?? x).join("、")}</td></tr>)}
        </tbody></table>
      </div>
    </div>}
    {chunks && <Alert style={{ marginTop: 12 }} type={chunks.candidates.length ? "warning" : "info"} showIcon
      message={`本页扫描 ${chunks.scanned_chunks} 个分块，发现 ${chunks.candidates.length} 个未引用候选`}
      description={<><p>跨库不是原子快照，正在导入的分块也可能暂未建立引用；候选不可直接删除。{chunks.next_after_sha !== null ? "还有下一页。" : "已到末页。"}</p>
        {chunks.candidates.length > 0 && <ul style={{ maxHeight: 160, overflow: "auto" }}>{chunks.candidates.map(x => <li key={x.sha256}>批次 #{x.batch_id} · {x.sha256}</li>)}</ul>}</>} />}
  </Card>;
}

export default function DataRebuildPage({ isOwner }: { isOwner: boolean }) {
  const [audit,setAudit]=useState<{id?:number;filename?:string}>();
  const [rebuilding,setRebuilding]=useState(false);
  const [entities, setEntities] = useState<Entity[]>([]);
  const [entity, setEntity] = useState<number>();
  const [batches, setBatches] = useState<Batch[]>([]);
  const [batch, setBatch] = useState<number>();
  const [file, setFile] = useState<number>();
  const sourceFiles = Array.from(new Map(batches.map(row => [row.file_id, row.filename])));
  const fileBatches = batches.filter(row => row.file_id === file);
  const [mode, setMode] = useState<Mode>("preserve");
  const [plan, setPlan] = useState<Plan>();
  const [confirmation, setConfirmation] = useState("");
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [listing, setListing] = useState(false);

  useEffect(() => {
    if (!isOwner) return;
    let active = true;
    void apiFetch<Entity[]>("/api/v1/foundation/entities").then(rows => {
      if (active) setEntities(rows.filter(row => row.is_active));
    }).catch((e: Error) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [isOwner]);

  useEffect(() => {
    if (!entity || !isOwner || !rebuilding) return;
    let active = true;
    setListing(true);
    void apiFetch<Batch[]>(root + "/batches?entity_id=" + entity).then(rows => {
      if (active) setBatches(rows);
    }).catch((e: Error) => { if (active) setError(e.message); })
      .finally(() => { if (active) setListing(false); });
    return () => { active = false; };
  }, [entity, isOwner,rebuilding]);

  function resetPreview() {
    setPlan(undefined); setConfirmation(""); setResult(undefined); setError("");
  }

  async function preview() {
    if (!entity || !file || !batch || !fileBatches.some(row => row.batch_id === batch)) return;
    resetPreview();
    setLoading(true);
    try {
      setPlan(await apiFetch<Plan>(root + "/preview", { method: "POST", body: JSON.stringify({ entity_id: entity, batch_id: batch, file_id: file, mode }) }));
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }

  async function execute() {
    if (!plan?.can_rebuild || confirmation !== "确认重建") return;
    setLoading(true);
    setError("");
    setPlan(undefined);
    setConfirmation("");
    try {
      setResult(await apiFetch<Result>(root + "/execute", {
        method: "POST", body: JSON.stringify({
          entity_id: plan.entity_id, batch_id: plan.batch_id, file_id: file,
          fingerprint: plan.fingerprint, confirmation, mode: plan.mode,
        }),
      }));
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }

  if (!isOwner) return <Alert type="warning" showIcon message="仅系统所有者有权执行数据重建" />;

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      {!rebuilding && error && <Alert type="error" message={error}/>}
      <DataCleanupPanel entities={entities} inspect={row=>setAudit(row??{})} rebuild={(id,row)=>{
        resetPreview();setMode("preserve");setBatches([]);setEntity(id);setFile(row?.id);setBatch(undefined);setRebuilding(true);
      }}/>
      {audit&&<Modal open width={900} footer={null} title={audit.filename??"全库检查"} onCancel={()=>setAudit(undefined)}>
        <OriginalConsistencyPanel fileId={audit.id}/>
      </Modal>}
      <Modal open={rebuilding} width={1000} footer={null} title="重建原件关联业务" onCancel={()=>{if(!loading){resetPreview();setRebuilding(false)}}} closable={!loading} maskClosable={false}>
      {file&&!listing&&!fileBatches.length&&<Alert type="warning" message="该原件暂无可重建批次"/>}
      <Card size="small" title="业务数据重建">
        <Typography.Paragraph type="secondary">
          选择原始导入批次，重新生成业务记录。不清除原始文件、原始行、商品档案或审计日志。
        </Typography.Paragraph>
        <Alert type="info" showIcon message="保留关联重建：发票仅恢复核对一致的原始描述；已出库销售核对实发量、实际出库成本和原凭证后重建订单金额及出库汇总。历史库存和已记账凭证不被重写。" />
        <Space wrap style={{ marginTop: 16 }}>
          <Select<number> placeholder="选择经营主体" style={{ minWidth: 220 }} value={entity} disabled={loading}
            options={entities.map(row => ({ value: row.id, label: row.name }))}
            onChange={value => { setEntity(value); setFile(undefined); setBatch(undefined); setBatches([]); resetPreview(); }} />
          <Select<number> placeholder="先选择原件" showSearch optionFilterProp="label"
            style={{ minWidth: 280 }} value={file} loading={listing} disabled={!entity || loading}
            options={sourceFiles.map(([id, name]) => ({ value: id, label: name + " · 原件 #" + id }))}
            onChange={value => { setFile(value); setBatch(undefined); resetPreview(); }} />
          <Select<number> placeholder="选择该原件的批次" showSearch optionFilterProp="label"
            style={{ minWidth: 360, maxWidth: 560 }} value={batch} loading={listing} disabled={!file || loading}
            options={fileBatches.map(row => ({ value: row.batch_id, label: row.label + " · " + row.filename + " · " + row.batch_code }))}
            onChange={value => { setBatch(value); resetPreview(); }} />
          <Select<Mode> style={{ minWidth: 180 }} value={mode} disabled={loading}
            options={[{ value: "preserve", label: "保留关联重建（推荐）" }, { value: "replace", label: "独立批次重建" }]}
            onChange={value => { setMode(value); resetPreview(); }} />
          <Button type="primary" onClick={() => void preview()} loading={loading} disabled={!batch || !entity}>检查影响范围</Button>
        </Space>
      </Card>
      {error && <Alert type="error" showIcon message={error} description="请核对资料后重新检查。执行失败不会提交部分数据。" />}
      {plan && <Card size="small" title="重建影响检查">
        <Descriptions size="small" bordered column={2} items={[
          { key: "kind", label: "业务类型", children: plan.label },
          { key: "file", label: "原始文件", children: plan.filename },
          { key: "raw", label: "原始行数（保留）", children: plan.raw_rows },
          { key: "current", label: "当前业务记录", children: plan.current_records },
          { key: "lines", label: "当前业务明细", children: plan.current_lines },
          { key: "source", label: "原始有效单据数", children: plan.source_records },
          { key: "from", label: "影响起始月份", children: plan.affected_from || "未知" },
          { key: "safe", label: "检查结果", children: plan.can_rebuild ? "可执行重建" : "禁止执行" },
          ...(plan.mode === "preserve" ? [
            { key: "ids", label: "保留单据 ID", children: plan.preserved_ids },
            { key: "changes", label: "待修复记录数（含明细）", children: plan.changed_rows },
          ] : []),
        ]} />
        {plan.mode === "preserve" && plan.changes.length > 0 && <Typography.Paragraph style={{ marginTop: 12 }}>
          <strong>拟更新字段（最多显示 20 条）：</strong>
          <ul>{plan.changes.slice(0, 20).map(row => <li key={row.table + ":" + row.id}>{row.table} #{row.id}: {row.fields.join("、")}</li>)}</ul>
        </Typography.Paragraph>}
        {plan.blockers.length > 0 ? <Alert style={{ marginTop: 12 }} type="warning" showIcon message="存在以下关联或异常"
          description={<ul>{plan.blockers.map((item, i) => <li key={i}>{item}</li>)}</ul>} /> :
          <Space direction="vertical" style={{ marginTop: 12, width: "100%" }}>
            <Alert type="warning" showIcon message={plan.mode === "preserve" ? "保留记录 ID、库存流水、库存批次及历史凭证。不改变出库量或已关联税务金额；不一致则阻止执行。" : "仅重建本批次的未关联业务记录；记录 ID 将重新生成。执行失败整体回滚。"} />
            <Space wrap>
              <Input value={confirmation} onChange={e => setConfirmation(e.target.value)} placeholder="输入 确认重建" disabled={loading} />
              <Button type="primary" danger disabled={confirmation !== "确认重建" || loading} onClick={() => void execute()}>执行重建</Button>
            </Space>
          </Space>}
      </Card>}
      {result && <Alert type="success" showIcon message="业务数据重建完成"
        description={result.mode === "preserve" ? `已核对 ${result.rebuilt} 条业务单据，保留 ${result.preserved_ids} 个单据 ID，修复 ${result.changed_rows} 条记录（含明细）。未删除原始凭证、库存或财务流水。` : `原记录 ${result.removed} 条，重新生成 ${result.rebuilt} 条，保留其他批次重复单据 ${result.duplicates_preserved} 条。原始凭证已保留。`} />}
    </Modal>
    </Space>
  );
}


