import { useEffect, useRef, useState } from "react";
import { Alert, Button, Card, Col, Input, Modal, Row, Select, Space, Table, Tabs, Tag, Typography, Upload } from "antd";
import { ArrowRightOutlined, CloudUploadOutlined, ReloadOutlined, CheckCircleFilled, ClockCircleOutlined, ExclamationCircleFilled } from "@ant-design/icons";
import { l1Api, type ArchiveBatchItem, type EvidenceFileItem, type EvidenceRemovalPlan } from "../../shared/api/l1";
import { OriginalFileModal } from "../evidence/OriginalArchive";
import "./storage-architecture.css";

const { Text, Title } = Typography;
const categories = [
  { value: "bank", label: "银行流水" },
  { value: "input", label: "取得发票" },
  { value: "output", label: "开具发票" },
  { value: "purchase", label: "采购入库单" },
  { value: "sale", label: "销售出库单" },
  { value: "sales_ledger", label: "销售单明细账" },
  { value: "other", label: "其他原始凭证" },
  { value: "items", label: "货品档案" },
];
const uploadTypes = [
  { value: "bank_statement", label: "银行流水", category: "bank" },
  { value: "invoice_input", label: "取得发票", category: "input" },
  { value: "invoice_output", label: "开具发票", category: "output" },
  { value: "purchase_inbound", label: "采购入库单", category: "purchase" },
  { value: "sales_outbound", label: "销售出库单", category: "sale" },
  { value: "sales_ledger", label: "销售单明细账", category: "sales_ledger" },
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
const periodLabel = (file: EvidenceFileItem) => ["item_archive","consumable_archive"].includes(file.file_category) ? "主数据" : file.period_code === "INIT" ? "历史初始化" : file.period_code === "MIXED" ? "跨期间 · 待核对" : file.period_code ?? "待核验";
const rangeLabel = (file?: EvidenceFileItem | null) => file?.period_start && file.period_end ? file.period_start + " ～ " + file.period_end : "未核实";
const numberText = (value: unknown) => typeof value === "number" && Number.isFinite(value)
  ? value.toLocaleString("zh-CN") : typeof value === "string" && /^\d+$/.test(value) ? value : "—";
export default function OriginalsArchitecturePage({ onNavigate, isOwner, initialSearch = "", legacyPath = "" }: { onNavigate: (path: string) => void; isOwner: boolean; initialSearch?: string; legacyPath?: string }) {
  const params = new URLSearchParams(initialSearch);
  const initialCategory = params.get("category") ?? legacyPath.split("/").pop() ?? "";
  const initialYear = Number(params.get("year") || currentYear);
  const [category, setCategory] = useState(categories.some(c => c.value === initialCategory) ? initialCategory : "bank");
  const [year, setYear] = useState(yearOptions.some(y => y.value === initialYear) ? initialYear : currentYear);
  const [period, setPeriod] = useState(params.get("period") || "all");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const filters = {year, period, search, status};
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [rows, setRows] = useState<ArchiveBatchItem[]>([]);
  const [total, setTotal] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<EvidenceFileItem | null>(null);
  const [traceId, setTraceId] = useState<string | null>(null);
  const uploadLock = useRef(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [uploadName, setUploadName] = useState("");
  const [uploadSuccess, setUploadSuccess] = useState(false);
  const [notice, setNotice] = useState("");
  const [parsing, setParsing] = useState<number | null>(null);
  const retryParse = async (file: EvidenceFileItem) => {
    setParsing(file.id); setUploadError(""); setNotice("");
    try {
      const batch = await l1Api.parseOriginal(file.id);
      setUploadSuccess(true); setNotice("原件已解析：" + batch.total_rows + " 原始行，未入账");
      setRefresh(r => r + 1);
    } catch (e) {
      setUploadName(file.original_filename);
      setUploadError(e instanceof Error ? e.message : "原件已保留，解析失败");
    } finally { setParsing(null); }
  };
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
      setUploadSuccess(false); setNotice("已撤销 " + result.removed_files + " 份文件及 " + result.removed_batches + " 个未入库批次；原件备份仍保留。");
      setRemoveOpen(false); setRemovePlan(null); setSelectedKeys([]); setTraceId(null); setUploaded(null); setSelected(null); setPage(1); setRefresh(v => v + 1);
    } catch (e) { setRemoveError(e instanceof Error ? e.message : "撤销失败"); setRemovePlan(null); }
    finally { setRemoveBusy(false); }
  };
  useEffect(() => {
    let ignore = false;
    setBusy(true); setError(""); setRows([]); setTotal(0);
    l1Api.archiveBatches(category, (page - 1) * pageSize, pageSize, category === "items" ? undefined : filters).then(r => {
      if (!ignore) { setRows(r.items); setTotal(r.total); }
    }).catch(e => { if (!ignore) setError(e instanceof Error ? e.message : "读取归档批次失败"); })
      .finally(() => { if (!ignore) setBusy(false); });
    return () => { ignore = true; };
  }, [category, page, refresh, year, period, search, status]);
  const resetTrace = () => { setPage(1); setTraceId(null); setUploaded(null); setSelectedKeys([]); };
  const choose = (value: string) => { setCategory(value); resetTrace(); };
  const changeYear = (value: number) => { setYear(value); setPeriod("all"); resetTrace(); };
  const trace = rows.find(r => traceKey(r) === traceId) ?? (uploaded ? rows.find(r => r.file.id === uploaded.id) : undefined);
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
  const importFile = async (file: File, kind = "auto") => {
    const manual = !["auto","bank_statement","invoice_input","invoice_output","sales_ledger"].includes(kind);
    if (manual && !(period === "INIT" || /^\d{4}-\d{2}$/.test(period))) {
      setUploadName(file.name); setUploadError("请先在上方选择归档月份或历史初始化"); return;
    }
    if (uploadLock.current) return;
    uploadLock.current = true;
    setUploading(true); setUploadName(file.name); setUploadError(""); setNotice(""); setUploadSuccess(false);
    try {
      const result = await l1Api.uploadEvidence(file, manual || kind === "auto" ? kind : "auto:" + kind, false, true, period === "INIT" || /^\d{4}-\d{2}$/.test(period) ? period : undefined);
      const original = result.file;
      const actual = uploadTypes.find(t => t.value === original.file_category.replace(/^import_/, ""));
      const actualPeriod = original.period_code;
      setCategory(actual?.category ?? "other");
      setYear(actualPeriod === "INIT" ? 2026 : actualPeriod && /^\d{4}-\d{2}$/.test(actualPeriod) ? Number(actualPeriod.slice(0,4)) : currentYear);
      setPeriod(actualPeriod === "INIT" || actualPeriod === "MIXED" || (actualPeriod && /^\d{4}-\d{2}$/.test(actualPeriod)) ? actualPeriod : "UNVERIFIED");
      setSearch(""); setStatus("all"); setPage(1); setTraceId(null); setUploaded(original);
      setRefresh(v => v + 1);
      if (original.storage_backend !== "r2") {
        setUploadError("发现历史重复记录，实际归档位置为 " + original.storage_backend + "，需核实迁移。");
      } else if (result.archive_parse_error) {
        setUploadError("原件已经保存到 R2，不需要重新上传。" + result.archive_parse_error);
      } else {
        setUploadSuccess(true);
        setNotice((result.deduplicated ? "文件已存在，未重复归档" : "导入成功") + " · " + original.original_filename + " · " +
          (actual?.label ?? original.file_category) + " · " + periodLabel(original) + " · " + rangeLabel(original) +
          " · " + numberText(original.period_rows) + " 行（R2 原件归档，尚未业务入账）" +
          (result.auto_processed_batch?.batch_type === "archive_raw" ? "，已解析原始行 " + result.auto_processed_batch.total_rows : ""));
      }
    } catch (e) { setUploadError(e instanceof Error ? e.message : "导入失败"); }
    finally { uploadLock.current = false; setUploading(false); }
  };
  return <Space className="wos-architecture" direction="vertical" size={12} style={{ width: "100%" }}>
    <Card className="arch-overview" size="small">
      <Row align="middle" justify="space-between" gutter={[12, 8]}>
        <Col><Title level={4} style={{ margin: 0 }}>原始凭证导入</Title><Text type="secondary">按 TAB 选择凭证类型，上传原件后独立加工</Text></Col>
        <Col><Space wrap><Button onClick={() => onNavigate("/evidence/files")}>原始凭证总览</Button><Button icon={<ReloadOutlined />} loading={busy} onClick={() => setRefresh(v => v + 1)}>刷新</Button></Space></Col>
      </Row>
    </Card>
    <Card className="arch-panel" size="small">
      <Tabs activeKey={category} onChange={choose} items={categories.map(c => ({key:c.value,label:c.label}))} />
      <Space wrap size={10}>
        {category !== "items" && <><Text strong>年度</Text><Select value={year} options={yearOptions} onChange={changeYear} style={{width:116}} />
        <Text strong>期间</Text><Select value={period} style={{width:200}} onChange={v => {setPeriod(v);resetTrace();}} options={[
          {value:"all",label:"全部期间"}, ...(year===2026 ? [{value:"INIT",label:"历史初始化（截至10月31日）"}] : []),
          ...monthOptions(year), {value:"MIXED",label:"跨期间"}, {value:"UNVERIFIED",label:"日期 / 期间待核验"}]} /></>}
        <Select value={status} disabled={category==="items"} style={{width:126}} onChange={v=>{setStatus(v);resetTrace();}} options={[{value:"all",label:"全部加工状态"},{value:"unprocessed",label:"仅归档"}, ...Object.entries(labels).map(([value,label])=>({value,label:label[1]}))]} />
        <Input.Search disabled={category==="items"} allowClear placeholder="搜索原始文件名" maxLength={160} onSearch={v=>{setSearch(v);resetTrace();}} style={{width:200}} />
      </Space>
      <Alert showIcon type="info" style={{marginTop:10}} message="R2 与系统按同一规则归档：凭证类型 → 归档期间。历史初始化截至 2026-10-31；2026-11 起按自然月，跨期或未核实的文件单独存放。归档不等于入账。" />
    </Card>
    <Card className="arch-panel arch-runtime" size="small" title={categories.find(c=>c.value===category)?.label + " · 上传原件"}>
      {notice && <Alert type={uploadSuccess ? "success" : "info"} showIcon closable onClose={() => setNotice("")} message={notice} style={{ marginBottom: 12 }} />}
      {uploadError && <Alert type="error" showIcon closable onClose={() => setUploadError("")} message={uploadName + "：有待处理的问题"} description={uploadError} style={{marginBottom:12}} />}
      {category === "items" ? <Space><Text>货品档案属于主数据，不按自然月统计。</Text><Button type="primary" onClick={()=>onNavigate("/coffee/items?import=goods")}>导入货品</Button><Button onClick={()=>onNavigate("/coffee/items?import=consumable")}>导入耗材</Button></Space> :
        uploadTypes.filter(t => t.category === category).map(t => <div key={t.value} style={{marginBottom:8}}>
          <Upload.Dragger disabled={uploading} showUploadList={false}
            beforeUpload={file => { void importFile(file, t.value); return Upload.LIST_IGNORE; }}>
            <p><CloudUploadOutlined style={{fontSize:24}} /></p><p>点击或拖入{t.label}文件</p>
            <p>{uploading ? "正在上传…" : ["bank_statement","sales_ledger","invoice_input","invoice_output"].includes(t.value) ? "自动核验类型及所属期间" : "按选定期间归档"}</p>
          </Upload.Dragger>
        </div>)}
      {activeFile && <>
      <Space wrap style={{marginTop:10}}>
        <Text strong>{activeFile.original_filename}</Text><Tag>{periodLabel(activeFile)}</Tag>
        <Text>{dateRange}</Text><Text>原始行 {numberText(rawCount)} · 重复行 {numberText(duplicateCount)}</Text>
        <Tag>{batchState?.[1] ?? "仅归档"}</Tag><Text>{stageCount}/4</Text>
      </Space>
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
      </>}
    </Card>
    <Card className="arch-panel arch-runtime" size="small" title="原始文件清单 · 单击追踪，双击查看原件" extra={<Space wrap>
      {isOwner && <Button danger size="small" disabled={!selectedFileIds.length || selectedFileIds.length > 20 || busy} onClick={() => void previewRemove()}>删除 / 撤销导入（{selectedFileIds.length}）</Button>}
    </Space>}>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<ArchiveBatchItem> size="small" loading={busy} rowKey={traceKey} dataSource={rows}
        rowSelection={isOwner ? { selectedRowKeys: selectedKeys, onChange: keys => setSelectedKeys(keys.map(String)), getCheckboxProps: r => ({ disabled: ["conference_contract","item_archive","consumable_archive"].includes(r.file.file_category) }) } : undefined}
        scroll={{ x: 1600 }} pagination={{ current: page, total, pageSize, showSizeChanger: false, onChange: setPage }}
        locale={{ emptyText: error ? "读取失败" : "暂无归档记录" }}
        rowClassName={r => trace && traceKey(r) === traceKey(trace) ? "evidence-trace-selected" : ""}
        onRow={r => ({ onClick: () => { setTraceId(traceKey(r)); setUploaded(null); }, onDoubleClick: () => setSelected(r.file), style: { cursor: "pointer" } })}
        columns={[
          { title: "原始文件", width: 230, render: (_, r) => <><Text strong>{r.file.original_filename}</Text><div><Text type="secondary">文件 #{r.file.id} · {r.batch?.batch_code ?? "仅归档"}</Text></div></> },
          { title: "凭证分类", width: 155, render: (_, r) => { const type = r.file.file_category.replace(/^import_/, ""); if(type === "item_archive") return "货品档案"; if(type === "consumable_archive") return "耗材档案"; return uploadTypes.find(t => t.value === type)?.label ?? (type === "purchase_order_archive" ? "采购订单原件" : "其他原始凭证"); } },
          { title: "归属期间", width: 150, render: (_, r) => <><Tag color={["item_archive","consumable_archive"].includes(r.file.file_category) ? "blue" : r.file.period_code === "MIXED" || !r.file.period_code ? "orange" : "blue"}>{periodLabel(r.file)}</Tag>{r.file.period_source === "declared_only" && <Tag>日期未核实</Tag>}</> },
          { title: "导入时间（北京）", width: 160, render: (_, r) => fmt(r.file.created_at) },
          { title: "原始日期范围", width: 200, render: (_, r) => r.original_summary?.date_start && r.original_summary.date_end ? r.original_summary.date_start + " ～ " + r.original_summary.date_end : rangeLabel(r.file) },
          { title: "原始记录数", width: 100, render: (_, r) => r.original_summary?.record_count ?? r.file.period_rows ?? r.batch?.total_rows ?? "未获取" },
          { title: "原件归档", width: 120, render: (_, r) => <><Tag color={r.file.storage_backend === "r2" ? "blue" : "default"}>{r.file.storage_backend === "r2" ? "R2 归档记录" : r.file.storage_backend || "未识别"}</Tag><div>{(r.file.byte_size / 1024).toFixed(1)} KB</div></> },
          { title: "原始数据", width: 140, render: (_, r) => r.original_summary ? <Tag color="blue">有原始行记录</Tag> : <Tag>原始行未核实</Tag> },
          { title: "业务加工", width: 145, render: (_, r) => { const status = r.batch?.status; const item = status ? labels[status] : null; if (r.batch?.batch_type === "archive_raw") return <Tag>已解析，未入账</Tag>; return <Tag color={item?.[0] ?? "default"}>{item?.[1] ?? status ?? "未加工"}</Tag>; } },
          { title: "WORK-OS 引用", width: 130, render: (_, r) => r.batch ? <Tag color="blue">已关联批次 #{r.batch.id}</Tag> : <Tag>未引用</Tag> },
          { title: "异常 / 重复", width: 125, render: (_, r) => r.batch ? <>{r.batch.error_rows} / {String(r.batch.summary_json.dedup_skipped_rows ?? r.batch.summary_json.duplicates ?? "—")}</> : "—" },
          { title: "明细", width: 160, render: (_, r) => <Space size={4}><Button type="link" size="small" onClick={() => setSelected(r.file)}>原件</Button>{isOwner && !r.batch && !["item_archive","consumable_archive"].includes(r.file.file_category) && r.file.storage_backend === "r2" &&
            /\.(xlsx|csv|json)$/i.test(r.file.original_filename) && <Button type="link" size="small" loading={parsing === r.file.id} disabled={parsing !== null} onClick={e => { e.stopPropagation(); void retryParse(r.file); }}>解析原件</Button>}{r.batch && r.batch.batch_type !== "archive_raw" && !r.batch.batch_type.startsWith("invoice_register_") && <Button type="link" size="small" onClick={() => onNavigate("/evidence/imports?batch=" + r.batch!.id)}>加工</Button>}</Space> },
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
    <OriginalFileModal file={selected} onClose={() => setSelected(null)} />
  </Space>;
}
