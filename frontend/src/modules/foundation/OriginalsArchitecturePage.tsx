import { useEffect, useState, type ChangeEvent } from "react";
import { Alert, Button, Card, Col, Input, Modal, Row, Select, Space, Table, Tag, Typography } from "antd";
import { ArrowRightOutlined, CloudUploadOutlined, ReloadOutlined, FileTextOutlined, CloudOutlined, DatabaseOutlined, ApartmentOutlined, DesktopOutlined, CheckCircleFilled, ClockCircleOutlined, ExclamationCircleFilled } from "@ant-design/icons";
import { l1Api, type ArchiveBatchItem, type EvidenceFileItem, type EvidenceRemovalPlan } from "../../shared/api/l1";
import { OriginalFileModal } from "../evidence/OriginalArchive";
import "./storage-architecture.css";

const { Text, Title } = Typography;
const categories = [
  { value: "bank", label: "银行流水" },
  { value: "input", label: "取得发票" },
  { value: "output", label: "开具发票" },
  { value: "other", label: "其他原始凭证（含销售明细）" },
];
const flow = [
  ["r2", "Cloudflare R2", "原件及附件归档"],
  ["originals", "Supabase Originals", "原始数据留存"],
  ["business", "Supabase Business", "映射、校验、去重及核算"],
  ["run", "WORK-OS", "业务使用与追溯"],
];
const uploadTypes = [
  { value: "bank_statement", label: "银行流水", category: "bank" },
  { value: "invoice_input", label: "取得发票", category: "input" },
  { value: "invoice_output", label: "开具发票", category: "output" },
  { value: "sales_ledger", label: "销售单明细账", category: "other" },
  { value: "bank_receipt", label: "银行回单", category: "other" },
  { value: "tax_return", label: "税务回执", category: "other" },
  { value: "general", label: "其他原始凭证", category: "other" },
];
const traceKey = (r: ArchiveBatchItem) => r.batch ? "b" + r.batch.id : "f" + r.file.id;
const labels: Record<string, [string, string]> = {
  uploaded: ["default", "已归档"], mapped: ["blue", "已映射"], validated: ["orange", "待复核"],
  confirmed: ["blue", "待入库"], posted: ["green", "已入库"], dedup_archived: ["cyan", "全量去重归档"],
  rejected: ["red", "已驳回"],
};
const fmt = (value: string) => {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "未获取" : d.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
};
const pageSize = 50;
const currentYear = Number(new Intl.DateTimeFormat("en", {year:"numeric", timeZone:"Asia/Shanghai"}).format(new Date()));
const yearOptions = Array.from({length: Math.max(2027, currentYear + 1) - 2020 + 1}, (_, i) => ({value:Math.max(2027,currentYear+1)-i,label:String(Math.max(2027,currentYear+1)-i)+" 年"}));
const monthOptions = (year: number) => Array.from({length:12}, (_, i) => i+1).filter(m => year > 2026 || (year === 2026 && m >= 11)).map(m => ({value:year+"-"+String(m).padStart(2,"0"),label:m+" 月"}));
const automaticPeriodTypes = new Set(["bank_statement","invoice_input","invoice_output","sales_ledger"]);
type PeriodPreview = {period_code:string; period_source:string; period_start:string; period_end:string; period_rows:number};
const periodLabel = (file: EvidenceFileItem) => file.period_code === "INIT" ? "历史初始化" : file.period_code === "MIXED" ? "跨期间 · 待核对" : file.period_code ?? "待核验";
const rangeLabel = (file?: EvidenceFileItem | null) => file?.period_start && file.period_end ? file.period_start + " ～ " + file.period_end : "未核实";
const stageIcons = [CloudOutlined, DatabaseOutlined, ApartmentOutlined, DesktopOutlined];
const stageLabels = ["原件归档", "原始数据", "业务加工", "业务应用"];
const numberText = (value: unknown) => typeof value === "number" && Number.isFinite(value)
  ? value.toLocaleString("zh-CN") : typeof value === "string" && /^\d+$/.test(value) ? value : "—";
function Metric({ label, value }: { label: string; value: unknown }) {
  return <div className="evidence-stage-metric"><span>{label}</span><strong>{numberText(value)}</strong></div>;
}
export default function OriginalsArchitecturePage({ onNavigate, isOwner }: { onNavigate: (path: string) => void; isOwner: boolean }) {
  const [category, setCategory] = useState("records");
  const [year, setYear] = useState(currentYear);
  const [period, setPeriod] = useState("all");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [uploadPeriod, setUploadPeriod] = useState<string | undefined>();
  const [uploadYear, setUploadYear] = useState(currentYear);
  const filters = {year, period, search, status};
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [rows, setRows] = useState<ArchiveBatchItem[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<Record<string, number> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<EvidenceFileItem | null>(null);
  const [traceId, setTraceId] = useState<string | null>(null);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadType, setUploadType] = useState("bank_statement");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [periodPreview, setPeriodPreview] = useState<PeriodPreview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState("");
  const autoPeriod = automaticPeriodTypes.has(uploadType);
  useEffect(() => {
    let active = true;
    setPeriodPreview(null); setPreviewError(""); setPreviewBusy(false);
    if (uploadOpen && uploadFile && autoPeriod) {
      setPreviewBusy(true);
      l1Api.previewEvidencePeriod(uploadFile, uploadType)
        .then(result => { if (active) setPeriodPreview(result); })
        .catch(e => { if (active) setPreviewError(e instanceof Error ? e.message : "无法识别业务期间"); })
        .finally(() => { if (active) setPreviewBusy(false); });
    }
    return () => { active = false; };
  }, [uploadOpen, uploadFile, uploadType, autoPeriod]);
  const [notice, setNotice] = useState("");
  const [uploaded, setUploaded] = useState<EvidenceFileItem | null>(null);
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [removeOpen, setRemoveOpen] = useState(false);
  const [removePlan, setRemovePlan] = useState<EvidenceRemovalPlan | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const [removeError, setRemoveError] = useState("");
  const [removeReason, setRemoveReason] = useState("");
  const [removeConfirm, setRemoveConfirm] = useState("");
  const selectedFileIds = [...new Set(rows.filter(r => selectedKeys.includes(traceKey(r))).map(r => r.file.id))];
  useEffect(() => { setSelectedKeys([]); }, [category, page, refresh, year, period, search, status]);
  const previewRemove = async () => {
    if (!isOwner || !selectedFileIds.length) return;
    setRemoveOpen(true); setRemovePlan(null); setRemoveError(""); setRemoveReason(""); setRemoveConfirm(""); setRemoveBusy(true);
    try { setRemovePlan(await l1Api.previewEvidenceRemoval(selectedFileIds)); }
    catch (e) { setRemoveError(e instanceof Error ? e.message : "预览失败"); }
    finally { setRemoveBusy(false); }
  };
  const confirmRemove = async () => {
    if (!removePlan?.can_remove || removeConfirm !== "确认撤销导入" || !removeReason.trim() || removeBusy) return;
    setRemoveBusy(true); setRemoveError("");
    try {
      const result = await l1Api.executeEvidenceRemoval(removePlan, removeReason.trim(), removeConfirm);
      setNotice("已撤销 " + result.removed_files + " 份文件及 " + result.removed_batches + " 个未入库批次；原件备份仍保留。");
      setRemoveOpen(false); setRemovePlan(null); setSelectedKeys([]); setTraceId(null); setUploaded(null); setSelected(null); setPage(1); setRefresh(v => v + 1);
    } catch (e) { setRemoveError(e instanceof Error ? e.message : "撤销失败"); setRemovePlan(null); }
    finally { setRemoveBusy(false); }
  };
  useEffect(() => {
    let ignore = false;
    setCounts(null);
    l1Api.archiveBatches("all", 0, 1, filters).then(r => { if (!ignore) setCounts(r.category_counts ?? null); })
      .catch(() => { if (!ignore) setCounts(null); });
    return () => { ignore = true; };
  }, [refresh, year, period, search, status]);
  useEffect(() => {
    let ignore = false;
    setBusy(true); setError(""); setRows([]); setTotal(0);
    l1Api.archiveBatches(category, (page - 1) * pageSize, pageSize, filters).then(r => {
      if (!ignore) { setRows(r.items); setTotal(r.total); }
    }).catch(e => { if (!ignore) setError(e instanceof Error ? e.message : "读取归档批次失败"); })
      .finally(() => { if (!ignore) setBusy(false); });
    return () => { ignore = true; };
  }, [category, page, refresh, year, period, search, status]);
  const resetTrace = () => { setPage(1); setTraceId(null); setUploaded(null); setSelectedKeys([]); };
  const choose = (value: string) => { setCategory(value); resetTrace(); };
  const changeYear = (value: number) => { setYear(value); setPeriod("all"); resetTrace(); };
  const trace = rows.find(r => traceKey(r) === traceId) ?? (uploaded ? rows.find(r => r.file.id === uploaded.id) : rows[0]);
  const activeFile = trace?.file ?? uploaded;
  const activeBatch = trace?.batch;
  const archived = activeFile?.storage_backend === "r2";
  const rawCount = trace?.original_summary?.record_count;
  const rawKnown = rawCount !== undefined && rawCount > 0;
  const batchState = activeBatch ? labels[activeBatch.status] : null;
  const posted = activeBatch?.status === "posted";
  const dedup = activeBatch?.status === "dedup_archived";
  const processed = !!activeBatch && ["mapped", "validated", "confirmed", "posted", "dedup_archived"].includes(activeBatch.status);
  const duplicateCount = activeBatch?.summary_json.dedup_skipped_rows ?? activeBatch?.summary_json.duplicates;
  const dateRange = trace?.original_summary?.date_start && trace?.original_summary?.date_end
    ? trace.original_summary.date_start + " ～ " + trace.original_summary.date_end : rangeLabel(activeFile);
  const hasErrors = !!activeBatch && (activeBatch.error_rows > 0 || activeBatch.status === "rejected");
  const progress = [
    { label: "R2 归档记录", done: archived, failed: false },
    { label: "原始行记录", done: rawKnown, failed: false },
    { label: "加工与校验", done: processed && !hasErrors, failed: hasErrors },
    { label: "入库 / 去重归档", done: posted || dedup, failed: false },
  ];
  const stageCount = progress.filter(step => step.done).length;
  const openUpload = () => {
    setUploadType(category === "input" ? "invoice_input" : category === "output" ? "invoice_output" : category === "other" ? "sales_ledger" : "bank_statement");
    setUploadYear(Math.max(2026, year));
    setUploadPeriod(period === "INIT" || /^\d{4}-\d{2}$/.test(period) ? period : undefined);
    setUploadFile(null); setUploadError(""); setPeriodPreview(null); setPreviewError(""); setUploadOpen(true);
  };
  const selectFile = (e: ChangeEvent<HTMLInputElement>) => { setUploadFile(e.target.files?.[0] ?? null); setUploadError(""); setPeriodPreview(null); setPreviewError(""); };
  const changeUploadType = (value: string) => { setUploadType(value); setPeriodPreview(null); setPreviewError(""); setUploadError(""); };
  const importFile = async () => {
    if (!uploadFile || uploading) return;
    const chosenPeriod = autoPeriod ? periodPreview?.period_code : uploadPeriod;
    if (previewBusy || !chosenPeriod) { setUploadError(autoPeriod ? "请先完成文件日期识别" : "请选择历史初始化或自然月"); return; }
    if (uploadFile.size === 0) { setUploadError("不能导入空文件"); return; }
    if (uploadType === "sales_ledger" && !/\.xlsx$/i.test(uploadFile.name)) { setUploadError("销售单明细账仅接收规定的 XLSX 原始文件；业务导入仍需专用格式校验。"); return; }
    setUploading(true); setUploadError(""); setNotice("");
    try {
      const result = await l1Api.uploadEvidence(uploadFile, uploadType, false, true, chosenPeriod);
      const original = result.file;
      const actual = uploadTypes.find(t => t.value === original.file_category.replace(/^import_/, ""));
      const actualPeriod = original.period_code ?? chosenPeriod;
      setCategory(actual?.category ?? "other"); setYear(actualPeriod === "INIT" ? 2026 : Number(actualPeriod.slice(0,4))); setPeriod(actualPeriod); setSearch(""); setStatus("all"); setPage(1); setTraceId(null); setUploaded(original);
      setRefresh(v => v + 1);
      setNotice(original.storage_backend !== "r2"
        ? "发现历史重复原件记录，其归档位置仍为 " + original.storage_backend + "，需核实迁移，未标为 R2 已归档。"
        : (result.deduplicated ? "复用已归档原件 #" : "已归档到 R2，原件 #") + original.id + "；本次只归档，不自动入账。后续加工使用原件，不需再次上传。");
      setUploadOpen(false); setUploadFile(null);
    } catch (e) { setUploadError(e instanceof Error ? e.message : "R2 导入失败"); }
    finally { setUploading(false); }
  };
  return <Space className="wos-architecture" direction="vertical" size={12} style={{ width: "100%" }}>
    <Card className="arch-overview" size="small">
      <Row align="middle" justify="space-between" gutter={[12, 8]}>
        <Col><Title level={4} style={{ margin: 0 }}>原始凭证架构</Title><Text type="secondary">原件归档 · 原始数据 · 加工状态 · 业务追溯</Text></Col>
        <Col><Space wrap><Button onClick={() => onNavigate("/evidence/files")}>原始凭证总览</Button><Button icon={<ReloadOutlined />} loading={busy} onClick={() => setRefresh(v => v + 1)}>刷新</Button></Space></Col>
      </Row>
    </Card>
    <Card className="arch-panel" size="small" title="业务年度与归档期间">
      <Space wrap size={10}>
        <Text strong>年度</Text><Select value={year} options={yearOptions} onChange={changeYear} style={{width:116}} />
        <Text strong>期间</Text><Select value={period} style={{width:200}} onChange={v => {setPeriod(v);resetTrace();}} options={[
          {value:"all",label:"全部期间"}, ...(year===2026 ? [{value:"INIT",label:"历史初始化（截至10月31日）"}] : []),
          ...monthOptions(year), {value:"UNVERIFIED",label:"日期 / 期间待核验"}]} />
        <Select value={status} style={{width:126}} onChange={v=>{setStatus(v);resetTrace();}} options={[{value:"all",label:"全部加工状态"},{value:"unprocessed",label:"仅归档"}, ...Object.entries(labels).map(([value,label])=>({value,label:label[1]}))]} />
        <Input.Search allowClear placeholder="搜索原始文件名" maxLength={160} onSearch={v=>{setSearch(v);resetTrace();}} style={{width:200}} />
      </Space>
      <Alert showIcon type="info" style={{marginTop:10}} message="历史初始化截至 2026-10-31；2026-11 起按自然月归档。旧文件跨期或日期无法识别时保留原件并提示核验，不能直接重复导入。日期范围并不等于资料完整。" />
    </Card>
    <Card className="arch-panel arch-topology" size="small" title="原始凭证数据流向" extra={<Text type="secondary">点击下方任意批次，追踪同一原件</Text>}>
      {notice && <Alert type="info" showIcon closable onClose={() => setNotice("")} message={notice} style={{ marginBottom: 12 }} />}
      <div className="evidence-trace-banner">
        <div className="evidence-file-icon"><FileTextOutlined /></div>
        <div className="evidence-file-info">
          <Text type="secondary">当前追踪的原始文件</Text>
          <div className="evidence-file-name">{activeFile?.original_filename ?? (busy ? "正在读取记录" : "请选择下方原始文件")}</div>
          <Space size={[6, 4]} wrap>{activeFile && <><Tag>文件 #{activeFile.id}</Tag><Tag color={activeFile.period_code==="MIXED" || !activeFile.period_code ? "orange":"blue"}>{periodLabel(activeFile)}</Tag></>}{activeBatch && <Tag>{activeBatch.batch_code}</Tag>}<Text type="secondary">数据范围：{dateRange}</Text></Space>
        </div>
        <div className="evidence-file-progress"><strong>{activeFile ? stageCount + "/4" : "—"}</strong><span>当前记录阶段</span></div>
      </div>
      <div className="evidence-flow-grid evidence-flow-polished">
        {flow.map(([key, name, desc], i) => {
          const Icon = stageIcons[i];
          return <div className="evidence-flow-unit" key={key}>
            <Card className={"arch-service evidence-flow-node arch-" + key} size="small">
              <div className="evidence-node-top">
                <div className="evidence-node-icon"><Icon /></div>
                <span className="evidence-flow-step">STAGE 0{i + 1}</span>
              </div>
              <div className="evidence-node-title">{stageLabels[i]}</div>
              <Text strong className="evidence-provider">{name}</Text>
              <Text type="secondary" className="evidence-node-description">{desc}</Text>
              <div className="evidence-node-metrics">
                {key === "r2" ? <>
                  <Metric label="所选原件" value={activeFile ? 1 : null} />
                  <div className="evidence-stage-metric"><span>文件大小</span><strong>{activeFile ? (activeFile.byte_size / 1024).toFixed(1) : "—"}{activeFile && <small> KB</small>}</strong></div>
                </> : key === "originals" ? <>
                  <Metric label="当前库原始行" value={rawCount} />
                  <Metric label="批次总行数" value={activeBatch?.total_rows} />
                </> : key === "business" ? <>
                  <Metric label="校验有效行" value={activeBatch?.valid_rows} />
                  <Metric label="重复行" value={duplicateCount} />
                  <div className={hasErrors ? "evidence-metric-error" : ""}><Metric label="异常行" value={activeBatch?.error_rows} /></div>
                </> : <>
                  <div className="evidence-stage-metric evidence-stage-wide"><span>当前批次结果</span><strong className="evidence-result-word">{posted ? "已入库" : dedup ? "去重归档" : activeBatch ? batchState?.[1] ?? activeBatch.status : "未核实"}</strong></div>
                  <div className="evidence-stage-metric evidence-stage-wide"><span>实际业务引用</span><strong className="evidence-result-word">未核实</strong></div>
                </>}
              </div>
              <div className="evidence-node-meta">
                {key === "r2" ? <><Tag color={archived ? "green" : "default"}>{uploading ? "正在上传" : activeFile ? archived ? "R2 归档记录" : "非 R2 归档记录" : "未选择原件"}</Tag><span>{activeFile ? "归档 " + fmt(activeFile.created_at) : "唯一文件导入节点"}</span></>
                : key === "originals" ? <><Tag>独立落库未验证</Tag><span>当前库记录不代表 Originals 已接通</span></>
                : key === "business" ? <><Tag color={hasErrors ? "red" : batchState?.[0] ?? "default"}>{batchState?.[1] ?? "未加工"}</Tag><span>目标业务库尚未验证</span></>
                : <><Tag>业务引用未验证</Tag><span>{activeBatch?.posted_at ? "入库 " + fmt(activeBatch.posted_at) : "等待实际引用证据"}</span></>}
              </div>
              <div className="evidence-flow-actions">
                {key === "r2" ? <Space wrap size={6}><Button type="primary" icon={<CloudUploadOutlined />} onClick={openUpload} disabled={uploading}>导入文件</Button>{activeFile && <Button onClick={() => setSelected(activeFile)}>原件</Button>}</Space>
                : key === "originals" && activeFile ? <Button onClick={() => setSelected(activeFile)}>查看原表</Button>
                : key === "business" && activeBatch && !activeBatch.batch_type.startsWith("invoice_register_") ? <Button onClick={() => onNavigate("/evidence/imports?batch=" + activeBatch.id)}>查看加工</Button>
                : <Text type="secondary">{key === "run" ? "以业务引用记录为准" : "按原件编号追溯"}</Text>}
              </div>
            </Card>
            {i < flow.length - 1 && <div className="evidence-flow-connector" aria-label="目标链路尚未验证"><div className="evidence-flow-dash" /><ArrowRightOutlined /><span>待验证</span></div>}
          </div>;
        })}
      </div>
      <div className="evidence-actual-flow">
        <div className="evidence-actual-header"><Text strong>实际处理轨迹</Text><Text type="secondary">依据当前应用的记录，非双库迁移进度</Text></div>
        <div className="evidence-actual-track">
          {progress.map((step, i) => <div key={step.label} className={"evidence-track-item" + (step.failed ? " is-failed" : step.done ? " is-done" : "")}>
            <div className="evidence-track-mark">{step.failed ? <ExclamationCircleFilled /> : step.done ? <CheckCircleFilled /> : <ClockCircleOutlined />}</div>
            <div className="evidence-track-text"><strong>{step.label}</strong><span>{step.failed ? "有异常" : step.done ? "已有记录" : "待核实"}</span></div>
            {i < progress.length - 1 && <div className={"evidence-track-line" + (step.done && progress[i + 1].done ? " is-linked" : "")}><ArrowRightOutlined /></div>}
          </div>)}
        </div>
      </div>
      <div className="evidence-flow-legend"><span><i className="legend-line is-linked" />已有相邻阶段记录</span><span><i className="legend-line" />链路待验证</span><span><i className="legend-error" />异常需处理</span><Text type="secondary">R2 归档不等于双库落库或业务已引用。</Text></div>
    </Card>
    <Card className="arch-panel" size="small" title="原始凭证分类">
      <Row gutter={[12, 8]}>
        {categories.map(c => <Col xs={12} md={6} key={c.value}>
          <Button type={category === c.value ? "primary" : "default"} block style={{ height: "auto", padding: 12, textAlign: "left" }} onClick={() => choose(c.value)}>
            <div>{c.label}</div><div style={{ fontSize: 22, fontWeight: 600 }}>{counts?.[c.value] ?? "—"}</div><div style={{ fontSize: 12 }}>归档记录</div>
          </Button>
        </Col>)}
      </Row>
    </Card>
    <Card className="arch-panel arch-runtime" size="small" title="原始文件清单 · 单击追踪，双击查看原件" extra={<Space wrap>
      <Select value={category} options={[{value:"records",label:"全部凭证"},...categories]} onChange={choose} style={{ width: 220 }} />
      <Button size="small" onClick={() => onNavigate(category === "records" ? "/evidence/files" : "/evidence/" + category)}>进入分类归档</Button>
      {isOwner && <Button danger size="small" disabled={!selectedFileIds.length || selectedFileIds.length > 20 || busy} onClick={() => void previewRemove()}>删除 / 撤销导入（{selectedFileIds.length}）</Button>}
    </Space>}>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<ArchiveBatchItem> size="small" loading={busy} rowKey={traceKey} dataSource={rows}
        rowSelection={isOwner ? { selectedRowKeys: selectedKeys, onChange: keys => setSelectedKeys(keys.map(String)), getCheckboxProps: r => ({ disabled: r.file.file_category === "conference_contract" }) } : undefined}
        scroll={{ x: 1600 }} pagination={{ current: page, total, pageSize, showSizeChanger: false, onChange: setPage }}
        locale={{ emptyText: error ? "读取失败" : "暂无归档记录" }}
        rowClassName={r => trace && traceKey(r) === traceKey(trace) ? "evidence-trace-selected" : ""}
        onRow={r => ({ onClick: () => { setTraceId(traceKey(r)); setUploaded(null); }, onDoubleClick: () => setSelected(r.file), style: { cursor: "pointer" } })}
        columns={[
          { title: "原始文件", width: 230, render: (_, r) => <><Text strong>{r.file.original_filename}</Text><div><Text type="secondary">文件 #{r.file.id} · {r.batch?.batch_code ?? "仅归档"}</Text></div></> },
          { title: "归属期间", width: 150, render: (_, r) => <><Tag color={r.file.period_code === "MIXED" || !r.file.period_code ? "orange" : "blue"}>{periodLabel(r.file)}</Tag>{r.file.period_source === "declared_only" && <Tag>日期未核实</Tag>}</> },
          { title: "导入时间（北京）", width: 160, render: (_, r) => fmt(r.file.created_at) },
          { title: "原始日期范围", width: 200, render: (_, r) => r.original_summary?.date_start && r.original_summary.date_end ? r.original_summary.date_start + " ～ " + r.original_summary.date_end : rangeLabel(r.file) },
          { title: "原始记录数", width: 100, render: (_, r) => r.original_summary?.record_count ?? r.file.period_rows ?? r.batch?.total_rows ?? "未获取" },
          { title: "原件归档", width: 120, render: (_, r) => <><Tag color={r.file.storage_backend === "r2" ? "blue" : "default"}>{r.file.storage_backend === "r2" ? "R2 归档记录" : r.file.storage_backend || "未识别"}</Tag><div>{(r.file.byte_size / 1024).toFixed(1)} KB</div></> },
          { title: "原始数据", width: 140, render: (_, r) => r.original_summary ? <Tag color="blue">有原始行记录</Tag> : <Tag>原始行未核实</Tag> },
          { title: "业务加工", width: 145, render: (_, r) => { const status = r.batch?.status; const item = status ? labels[status] : null; return <Tag color={item?.[0] ?? "default"}>{item?.[1] ?? status ?? "未加工"}</Tag>; } },
          { title: "WORK-OS 引用", width: 130, render: () => <Tag>未核实</Tag> },
          { title: "异常 / 重复", width: 125, render: (_, r) => r.batch ? <>{r.batch.error_rows} / {String(r.batch.summary_json.dedup_skipped_rows ?? r.batch.summary_json.duplicates ?? "—")}</> : "—" },
          { title: "明细", width: 160, render: (_, r) => <Space size={4}><Button type="link" size="small" onClick={() => setSelected(r.file)}>原件</Button>{r.batch && !r.batch.batch_type.startsWith("invoice_register_") && <Button type="link" size="small" onClick={() => onNavigate("/evidence/imports?batch=" + r.batch!.id)}>加工</Button>}</Space> },
        ]} />
      <Text type="secondary">双击打开原文件；加工记录显示实际批次状态，不代表已迁移至目标双库。归档数量按原件及批次记录统计。</Text>
    </Card>
    <Modal open={removeOpen} title="删除错误原始凭证 · 影响预览" width={660}
      onCancel={() => { if (!removeBusy) setRemoveOpen(false); }} onOk={() => void confirmRemove()}
      okText="确认撤销" confirmLoading={removeBusy} okButtonProps={{ danger: true, disabled: !removePlan?.can_remove || !removeReason.trim() || removeConfirm !== "确认撤销导入" }}
      cancelButtonProps={{ disabled: removeBusy }} maskClosable={!removeBusy} closable={!removeBusy}>
      <Space direction="vertical" size={10} style={{width:"100%"}}>
        <Alert type="warning" showIcon message="本阶段仅支持撤销未确认、未入库、无下游引用的导入。原件备份保留在存储中，原始行和加工记录从有效数据中删除；已参与业务计算的文件暂时阻断，不能只删原件。" />
        {removeBusy && !removePlan && <Text>正在检查影响范围…</Text>}
        {removeError && <Alert type="error" showIcon message={removeError} />}
        {removePlan && <>
          <Text strong>文件 {removePlan.files.length} 份 · 批次 {removePlan.batch_count} · 原始行 {removePlan.raw_rows} · 加工行 {removePlan.staged_rows}</Text>
          <div style={{maxHeight:160,overflow:"auto"}}>{removePlan.files.map(f => <div key={f.id}>#{f.id} · {f.filename}（{f.batch_count} 个批次）</div>)}</div>
          {!removePlan.can_remove ? <Alert type="error" showIcon message="禁止删除：存在未解决影响" description={<div>{removePlan.blockers.map(b => <div key={b}>{b}</div>)}</div>} />
          : <><Alert type="success" showIcon message="影响检查通过，允许事务化撤销" />
            <Input.TextArea value={removeReason} onChange={e => setRemoveReason(e.target.value)} placeholder="删除原因（必填）" maxLength={500} rows={2} disabled={removeBusy}/>
            <Input value={removeConfirm} onChange={e => setRemoveConfirm(e.target.value)} placeholder="输入：确认撤销导入" disabled={removeBusy}/></>}
        </>}
      </Space>
    </Modal>
    <Modal open={uploadOpen} title="导入原始文件 · Cloudflare R2" onCancel={() => { if (!uploading) setUploadOpen(false); }}
      onOk={() => void importFile()} okText="确认归档" confirmLoading={uploading} closable={!uploading} maskClosable={!uploading}
      cancelButtonProps={{ disabled: uploading }} okButtonProps={{ disabled: !uploadFile || previewBusy || (autoPeriod ? !periodPreview : !uploadPeriod) }}>
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Alert showIcon type="info" message="原文件只归档至 R2，保留 SHA-256 与来源记录；不直接写入业务表、不重复上传。后续解析、复核须使用原有业务流程。" />
        <div><Text strong>凭证分类</Text><Select style={{ width: "100%", marginTop: 4 }} value={uploadType} onChange={changeUploadType} options={uploadTypes} disabled={uploading} /></div>
        <div><Text strong>选择原始文件</Text><div style={{ marginTop: 6 }}><input type="file" onChange={selectFile} disabled={uploading} aria-label="选择原始文件" /></div></div>
        {autoPeriod ? <div>
          <Text strong>业务期间（自动识别）</Text>
          <div style={{marginTop:6}}>
            {previewBusy ? <Alert type="info" showIcon message="正在读取原始表格日期…" />
            : previewError ? <Alert type="error" showIcon message={previewError} />
            : periodPreview ? <Alert type="success" showIcon
                message={periodPreview.period_code === "INIT" ? "历史初始化（截至2026-10-31）" : periodPreview.period_code + " 月度数据"}
                description={<>实际日期：{periodPreview.period_start} ～ {periodPreview.period_end}<br/>识别记录：{periodPreview.period_rows.toLocaleString("zh-CN")} 行（不代表整月资料齐全）</>} />
            : <Text type="secondary">选择文件后自动识别日期范围和归属期间，无需手动填写。</Text>}
          </div>
        </div> : <div><Text strong>业务期间（附件人工选择）</Text><Space wrap style={{marginTop:4}}><Select value={uploadYear} options={yearOptions.filter(y=>y.value>=2026)} onChange={v=>{setUploadYear(v);setUploadPeriod(undefined);}} disabled={uploading} style={{width:110}}/><Select value={uploadPeriod} placeholder="选择自然月或历史初始化" style={{width:230}} disabled={uploading} onChange={setUploadPeriod} options={[...(uploadYear===2026?[{value:"INIT",label:"历史初始化（截至2026-10-31）"}]:[]),...monthOptions(uploadYear)]}/></Space><div><Text type="secondary">非结构化附件的日期不自动认定为已核实。</Text></div></div>}
        <Text type="secondary">导入时间由服务器自动记录，按北京时间展示，与业务期间分开。</Text>
        {uploadError && <Alert type="error" showIcon message={uploadError} />}
      </Space>
    </Modal>
    <OriginalFileModal file={selected} onClose={() => setSelected(null)} />
  </Space>;
}
