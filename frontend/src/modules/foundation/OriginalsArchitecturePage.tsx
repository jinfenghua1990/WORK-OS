import { useEffect, useState, type ChangeEvent } from "react";
import { Alert, Button, Card, Col, Modal, Row, Select, Space, Table, Tag, Typography } from "antd";
import { ArrowRightOutlined, CloudUploadOutlined, ReloadOutlined } from "@ant-design/icons";
import { l1Api, type ArchiveBatchItem, type EvidenceFileItem } from "../../shared/api/l1";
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
const pageSize = 30;
export default function OriginalsArchitecturePage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [category, setCategory] = useState("bank");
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
  const [notice, setNotice] = useState("");
  const [uploaded, setUploaded] = useState<EvidenceFileItem | null>(null);
  useEffect(() => {
    let ignore = false;
    setCounts(null);
    l1Api.archiveBatches("all", 0, 1).then(r => { if (!ignore) setCounts(r.category_counts ?? null); })
      .catch(() => { if (!ignore) setCounts(null); });
    return () => { ignore = true; };
  }, [refresh]);
  useEffect(() => {
    let ignore = false;
    setBusy(true); setError(""); setRows([]); setTotal(0);
    l1Api.archiveBatches(category, (page - 1) * pageSize, pageSize).then(r => {
      if (!ignore) { setRows(r.items); setTotal(r.total); }
    }).catch(e => { if (!ignore) setError(e instanceof Error ? e.message : "读取归档批次失败"); })
      .finally(() => { if (!ignore) setBusy(false); });
    return () => { ignore = true; };
  }, [category, page, refresh]);
  const choose = (value: string) => { setCategory(value); setPage(1); setTraceId(null); setUploaded(null); };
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
  const progress = [
    { label: "R2 原件归档记录", done: archived },
    { label: "当前库原始行", done: rawKnown },
    { label: "当前库加工", done: processed },
    { label: "批次已入库 / 去重归档", done: posted || dedup },
  ];
  const openUpload = () => {
    setUploadType(category === "input" ? "invoice_input" : category === "output" ? "invoice_output" : category === "other" ? "sales_ledger" : "bank_statement");
    setUploadFile(null); setUploadError(""); setUploadOpen(true);
  };
  const selectFile = (e: ChangeEvent<HTMLInputElement>) => { setUploadFile(e.target.files?.[0] ?? null); setUploadError(""); };
  const importFile = async () => {
    if (!uploadFile || uploading) return;
    if (uploadFile.size === 0) { setUploadError("不能导入空文件"); return; }
    if (uploadType === "sales_ledger" && !/\\.xlsx$/i.test(uploadFile.name)) { setUploadError("销售单明细账仅接收规定的 XLSX 原始文件；业务导入仍需专用格式校验。"); return; }
    setUploading(true); setUploadError(""); setNotice("");
    try {
      const result = await l1Api.uploadEvidence(uploadFile, uploadType, false, true);
      const original = result.file;
      const actual = uploadTypes.find(t => t.value === original.file_category.replace(/^import_/, ""));
      setCategory(actual?.category ?? "other"); setPage(1); setTraceId(null); setUploaded(original);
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
    <Card className="arch-panel arch-topology" size="small" title="原始凭证数据流向" extra={<Text type="secondary">点击下方任意批次，追踪同一原件</Text>}>
      {notice && <Alert type="info" showIcon closable onClose={() => setNotice("")} message={notice} style={{ marginBottom: 12 }} />}
      <div className="evidence-flow-focus">
        <Text strong>当前追踪：</Text>
        {activeFile ? <><Text>{activeFile.original_filename}</Text><Tag>文件 #{activeFile.id}</Tag>{activeBatch && <Tag>{activeBatch.batch_code}</Tag>}</> : <Text type="secondary">{busy ? "正在读取记录" : "请选择原始凭证"}</Text>}
      </div>
      <div className="evidence-flow-grid">
        {flow.map(([key, name, desc], i) => <div className="evidence-flow-unit" key={key}>
          <Card className={"arch-service evidence-flow-node arch-" + key} size="small">
            <div className="evidence-flow-step">0{i + 1} · {["原始文件", "原始数据", "业务加工", "应用引用"][i]}</div>
            <Title level={5} style={{ margin: "4px 0" }}>{name}</Title>
            <Text type="secondary">{desc}</Text>
            <div className="evidence-flow-status">
              {key === "r2" ? <><Tag color={archived ? "green" : "default"}>{activeFile ? archived ? "R2 归档记录" : "非 R2 归档记录" : "未选择原件"}</Tag>
                <div>{activeFile ? (activeFile.byte_size / 1024).toFixed(1) + " KB · " + fmt(activeFile.created_at) : "—"}</div></>
              : key === "originals" ? <><Tag color="default">独立落库未验证</Tag><div>当前库原始行：{rawCount ?? "未核实"}</div></>
              : key === "business" ? <><Tag color="default">目标库未验证</Tag><div>当前批次：{batchState?.[1] ?? "未加工"}</div><div>有效行：{activeBatch?.valid_rows ?? "—"} · 异常：{activeBatch?.error_rows ?? "—"}</div></>
              : <><Tag color={posted ? "blue" : "default"}>{posted ? "批次已入库" : dedup ? "去重归档" : "待入库 / 未核实"}</Tag><div>实际业务引用：未核实</div></>}
            </div>
            <div className="evidence-flow-actions">
              {key === "r2" ? <Space wrap size={4}><Button type="primary" size="small" icon={<CloudUploadOutlined />} onClick={openUpload}>导入文件</Button>{activeFile && <Button size="small" onClick={() => setSelected(activeFile)}>原件</Button>}</Space>
              : key === "originals" && activeFile ? <Button size="small" onClick={() => setSelected(activeFile)}>查看原表</Button>
              : key === "business" && activeBatch && !activeBatch.batch_type.startsWith("invoice_register_") ? <Button size="small" onClick={() => onNavigate("/evidence/imports?batch=" + activeBatch.id)}>查看加工</Button>
              : key === "run" ? <Text type="secondary">业务引用需独立验证</Text> : <Text type="secondary">按原件编号追溯</Text>}
            </div>
          </Card>
          {i < flow.length - 1 && <div className="evidence-flow-connector" aria-label="目标链路尚未验证"><div className="evidence-flow-dash" /><ArrowRightOutlined /><span>待验证</span></div>}
        </div>)}
      </div>
      <div className="evidence-actual-flow">
        <Text strong>当前系统实际记录（非双库迁移进度）</Text>
        <div className="evidence-actual-steps">
          {progress.map((step, i) => <div key={step.label} className={"evidence-actual-step" + (step.done ? " is-done" : "")}>
            <span className="evidence-actual-dot">{step.done ? "✓" : "·"}</span><span>{step.label}</span>{i < progress.length - 1 && <ArrowRightOutlined />}
          </div>)}
        </div>
      </div>
      <Alert type="info" showIcon style={{ marginTop: 12 }} message="虚线表示目标链路尚未验证；绿色节点仅表示所选原件已有相应实际记录。导入只在 R2 节点进行原件归档，后续加工仍使用现有复核流程，未接通的 Supabase 数据库不显示已流转。" />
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
    <Card className="arch-panel arch-runtime" size="small" title="原件与加工批次明细" extra={<Space wrap>
      <Select value={category} options={categories} onChange={choose} style={{ width: 220 }} />
      <Button size="small" onClick={() => onNavigate("/evidence/" + category)}>进入分类归档</Button>
    </Space>}>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<ArchiveBatchItem> size="small" loading={busy} rowKey={traceKey} dataSource={rows}
        scroll={{ x: 1280 }} pagination={{ current: page, total, pageSize, showSizeChanger: false, onChange: setPage }}
        locale={{ emptyText: error ? "读取失败" : "暂无归档记录" }}
        rowClassName={r => trace && traceKey(r) === traceKey(trace) ? "evidence-trace-selected" : ""}
        onRow={r => ({ onClick: () => { setTraceId(traceKey(r)); setUploaded(null); }, onDoubleClick: () => setSelected(r.file), style: { cursor: "pointer" } })}
        columns={[
          { title: "原始文件", width: 230, render: (_, r) => <><Text strong>{r.file.original_filename}</Text><div><Text type="secondary">文件 #{r.file.id} · {r.batch?.batch_code ?? "仅归档"}</Text></div></> },
          { title: "导入时间（北京）", width: 160, render: (_, r) => fmt(r.batch?.created_at ?? r.file.created_at) },
          { title: "原始日期范围", width: 200, render: (_, r) => r.original_summary?.date_start && r.original_summary.date_end ? r.original_summary.date_start + " ～ " + r.original_summary.date_end : "未识别" },
          { title: "原始记录数", width: 100, render: (_, r) => r.original_summary?.record_count ?? r.batch?.total_rows ?? "未获取" },
          { title: "原件归档", width: 120, render: (_, r) => <><Tag color={r.file.storage_backend === "r2" ? "blue" : "default"}>{r.file.storage_backend === "r2" ? "R2 归档记录" : r.file.storage_backend || "未识别"}</Tag><div>{(r.file.byte_size / 1024).toFixed(1)} KB</div></> },
          { title: "原始数据", width: 140, render: (_, r) => r.original_summary ? <Tag color="blue">有原始行记录</Tag> : <Tag>原始行未核实</Tag> },
          { title: "业务加工", width: 145, render: (_, r) => { const status = r.batch?.status; const item = status ? labels[status] : null; return <Tag color={item?.[0] ?? "default"}>{item?.[1] ?? status ?? "未加工"}</Tag>; } },
          { title: "异常 / 重复", width: 125, render: (_, r) => r.batch ? <>{r.batch.error_rows} / {String(r.batch.summary_json.dedup_skipped_rows ?? r.batch.summary_json.duplicates ?? "—")}</> : "—" },
          { title: "明细", width: 160, render: (_, r) => <Space size={4}><Button type="link" size="small" onClick={() => setSelected(r.file)}>原件</Button>{r.batch && !r.batch.batch_type.startsWith("invoice_register_") && <Button type="link" size="small" onClick={() => onNavigate("/evidence/imports?batch=" + r.batch!.id)}>加工</Button>}</Space> },
        ]} />
      <Text type="secondary">双击打开原文件；加工记录显示实际批次状态，不代表已迁移至目标双库。归档数量按原件及批次记录统计。</Text>
    </Card>
    <Modal open={uploadOpen} title="导入原始文件 · Cloudflare R2" onCancel={() => { if (!uploading) setUploadOpen(false); }}
      onOk={() => void importFile()} okText="确认归档" confirmLoading={uploading} closable={!uploading} maskClosable={!uploading}
      cancelButtonProps={{ disabled: uploading }} okButtonProps={{ disabled: !uploadFile }}>
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Alert showIcon type="info" message="原文件只归档至 R2，保留 SHA-256 与来源记录；不直接写入业务表、不重复上传。后续解析、复核须使用原有业务流程。" />
        <div><Text strong>凭证分类</Text><Select style={{ width: "100%", marginTop: 4 }} value={uploadType} onChange={setUploadType} options={uploadTypes} disabled={uploading} /></div>
        <div><Text strong>选择原始文件</Text><div style={{ marginTop: 6 }}><input type="file" onChange={selectFile} disabled={uploading} aria-label="选择原始文件" /></div></div>
        {uploadError && <Alert type="error" showIcon message={uploadError} />}
      </Space>
    </Modal>
    <OriginalFileModal file={selected} onClose={() => setSelected(null)} />
  </Space>;
}
