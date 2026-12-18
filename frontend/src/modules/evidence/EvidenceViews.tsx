import { AlertOutlined, CheckCircleOutlined, DownloadOutlined, ReloadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Drawer, Input, Select, Space, Spin, Table, Tabs, Tag, Tooltip, Typography } from "antd";
import { useEffect, useState } from "react";
import { useLocation, useSearchParams } from "react-router-dom";
import { l1Api, type EvidenceFileItem, type ImportBatchDetail } from "../../shared/api/l1";
import { l3Api, type InvoiceImportPreview, type InvoiceImportRecord } from "../../shared/api/l3";
import { OriginalFileModal } from "./OriginalArchive";
import { categories, ensureBusinessBatch, loadTasks, queueOf, type Task } from "./processing";

interface EvidencePageProps {
  onNotify: (msg: string) => void;
  onNavigate: (path: string) => void;
  roles: string[];
}

const sections = {
  imports: "待加工凭证",
  review: "异常与复核",
  history: "加工记录",
};
const overviewTabs = [
  { key: "all", label: "全部" },
  { key: "bank", label: "银行流水" },
  { key: "input", label: "取得发票" },
  { key: "output", label: "开具发票" },
  { key: "purchase", label: "采购入库" },
  { key: "sale", label: "销售出库" },
  { key: "sales_ledger", label: "销售明细账" },
  { key: "other", label: "其他凭证" },
] as const;
function overviewGroupOf(t: Task): string {
  if (t.kind) return categories[t.kind].group;
  const fc = t.file.file_category;
  if (fc === "bank_statement" || fc === "import_bank_statement") return "bank";
  if (fc === "invoice_input" || fc === "import_invoice_input") return "input";
  if (fc === "invoice_output" || fc === "import_invoice_output") return "output";
  if (fc === "purchase_inbound" || fc === "purchase_order_archive") return "purchase";
  if (fc === "sales_outbound") return "sale";
  if (fc === "sales_ledger" || fc === "import_sales_ledger") return "sales_ledger";
  return "other";
}
const statusLabels = {
  uploaded: "待映射", mapped: "待校验", validated: "待复核",
  confirmed: "待入库", posted: "已入库", dedup_archived: "全量去重", rejected: "已驳回",
};
function statusOf({batch}: Task) {
  if (!batch) return "待解析";
  if (batch.batch_type === "archive_raw") return "待加工";
  if (batch.status === "rejected") return "已驳回";
  if (batch.error_rows) return "校验异常";
  return statusLabels[batch.status];
}

function FileProgress({task}: {task: Task}) {
  const {batch, file} = task;
  const failed = !!batch && (batch.status === "rejected" || batch.error_rows > 0);
  const steps = [
    {name: "原件归档", done: file.storage_backend === "r2"},
    {name: "原始行解析", done: !!batch?.total_rows},
    {name: "加工校验", done: !!batch && !failed && ["validated","confirmed","posted","dedup_archived"].includes(batch.status)},
    {name: "入库或去重", done: batch?.status === "posted" || batch?.status === "dedup_archived"},
  ];
  const label = statusOf(task);
  return <Tooltip title={steps.map((s,i) => <div key={s.name}>{s.name} · {failed && i === 2 ? label : s.done ? "完成" : "待处理"}</div>)}>
    <span tabIndex={0} style={{display:"inline-grid",gap:5, fontSize:12,color:failed?"#b42318":steps[3].done?"#227446":"#42557a"}}>
      {label}
      <span style={{display:"flex",gap:3}}>{steps.map((s,i) =>
        <span key={s.name} style={{height:5,width:23,borderRadius:3,background:failed && i === 2?"#dc524c":s.done?"#37a06b":"#dce3ed"}} />
      )}</span>
    </span>
  </Tooltip>;
}

const messageOf = (e: unknown) => e instanceof Error ? e.message : "操作失败，请刷新重试";
const keyOf = (r: Task) => r.batch ? "b"+r.batch.id : "f"+r.file.id;

export function ProcessingCenter({roles, onNotify, onNavigate}: EvidencePageProps) {
  const {pathname} = useLocation();
  const [params, setParams] = useSearchParams();
  const section = pathname === "/evidence/review" ? "review" : pathname === "/evidence/history" ? "history" : "imports";
  const [tasks,setTasks] = useState<Task[]>([]);
  const [version,refresh] = useState(0);
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState("");
  const [activeTab,setActiveTab] = useState<string>("all");
  const [search,setSearch] = useState("");
  const [status,setStatus] = useState<string>();
  const [file,setFile] = useState<EvidenceFileItem|null>(null);
  const [selected,setSelected] = useState<number|null>(Number(params.get("batch")) || null);
  const [invoice,setInvoice] = useState<InvoiceImportPreview|null>(null);
  const [running,setRunning] = useState("");
  const canReview = roles.some(r => ["owner","finance_approver","finance_clerk"].includes(r));
  const canProcess = canReview || roles.includes("ops_clerk");
  useEffect(() => {
    let ignore = false;
    setLoading(true);
    loadTasks().then(rows => {
      if (!ignore) { setTasks(rows); setError(""); }
    }).catch(e => { if (!ignore) setError(messageOf(e)); })
      .finally(() => { if (!ignore) setLoading(false); });
    return () => { ignore = true; };
  },[version]);

  const queue = tasks.filter(t => queueOf(t) === section);
  if (section === "review") queue.sort((a,b) => Number(!!b.batch?.error_rows) - Number(!!a.batch?.error_rows));
  const tabCounts = queue.reduce<Record<string, number>>((acc, t) => {
    const g = overviewGroupOf(t);
    acc[g] = (acc[g] ?? 0) + 1;
    return acc;
  }, {});
  const rows = queue.filter(t => (activeTab === "all" || overviewGroupOf(t) === activeTab) &&
    (!status || statusOf(t) === status) &&
    [t.file.original_filename, t.batch?.batch_code].some(v => v?.toLowerCase().includes(search.trim().toLowerCase())));
  async function process(task: Task) {
    if (running) return;
    setRunning(keyOf(task));
    setError("");
    try {
      if (task.kind === "invoice_input" || task.kind === "invoice_output") {
        const preview = await l3Api.previewArchivedInvoice(task.file.id);
        setInvoice(preview);
        refresh(v => v+1);
        return;
      }
      if (!task.batch) await l1Api.parseOriginal(task.file.id);
      if (task.kind) {
        const result = await ensureBusinessBatch(task.file,task.kind);
        setSelected(result.id);
      } else onNotify("原始行已解析");
      refresh(v => v+1);
    } catch(e) {
      const msg = messageOf(e);
      setError(task.file.original_filename + " · " + (msg === "Not Found" || msg === "HTTP 404" ? "当前服务尚未提供归档发票加工接口" : msg));
    } finally { setRunning(""); }
  }
  return <>
    <div className="wos-page-header">
      <div className="wos-page-title-row">
        <h1 className="wos-page-title">{sections[section]}</h1>
        <Tag color="blue">{loading ? "读取中" : queue.length+" 条"}</Tag>
      </div>
      <Space wrap>
        <Button onClick={() => onNavigate("/evidence/upload")}>原始凭证导入</Button>
        <Button icon={<ReloadOutlined />} loading={loading} onClick={() => refresh(v => v+1)}>刷新</Button>
      </Space>
    </div>
    <Card size="small">
      <Tabs
        size="small"
        activeKey={activeTab}
        onChange={setActiveTab}
        style={{ marginBottom: 10 }}
        items={overviewTabs.map(t => {
          const count = t.key === "all" ? queue.length : (tabCounts[t.key] ?? 0);
          return {
            key: t.key,
            label: (
              <span>
                {t.label}
                <span style={{ marginLeft: 4, fontSize: 11, color: count > 0 ? "#475569" : "#94a3b8", fontVariantNumeric: "tabular-nums" }}>
                  ({count})
                </span>
              </span>
            ),
          };
        })}
      />
      <Space wrap style={{marginBottom:12}}>
        <Select allowClear placeholder="全部状态" style={{width:140}} value={status} onChange={setStatus}
          options={Array.from(new Set(queue.map(statusOf))).map(value => ({label:value,value}))} />
        <Input allowClear placeholder="搜索文件名或批次号" value={search} onChange={e => setSearch(e.target.value)} style={{width:236}} />
      </Space>
      {error && <Alert type="error" showIcon message={error} style={{marginBottom:12}} />}
      <Table<Task> size="small" rowKey={keyOf} loading={loading} dataSource={rows} scroll={{x:1030}}
        pagination={{defaultPageSize:20,showSizeChanger:true,showTotal:n => "共 "+n+" 条"}}
        locale={{emptyText:error ? "读取失败，请刷新" : activeTab !== "all" || status || search ? "没有匹配的文件" : "暂无"+sections[section]}}
        columns={[
          {title:"原始凭证",width:270,render:(_,t) => <div>
            <Typography.Link style={{overflowWrap:"anywhere"}} onClick={() => t.batch && t.batch.batch_type !== "archive_raw" ? setSelected(t.batch.id) : setFile(t.file)}>{t.file.original_filename}</Typography.Link>
            <div style={{fontSize:12,color:"#64748b"}}>{t.kind ? categories[t.kind].label : "仅解析原件"} · {t.batch?.batch_code ?? "文件 #"+t.file.id}</div>
          </div>},
          {title:"日期范围",width:150,render:(_,t) => <span>{t.file.period_start ?? t.original_summary?.date_start ?? t.file.period_code ?? "待核验"}<br/>{t.file.period_end ?? t.original_summary?.date_end}</span>},
          {title:"记录数",width:80,align:"right",render:(_,t) => (t.batch?.total_rows ?? t.file.period_rows)?.toLocaleString() ?? "—"},
          {title:"业务加工",width:135,render:(_,t) => <FileProgress task={t}/>},
          {title:"异常 / 重复",width:130,render:(_,t) => {
            const b = t.batch;
            if (!b || b.batch_type === "archive_raw" || (!b.error_rows && ["uploaded","mapped"].includes(b.status))) return "—";
            return <><Typography.Text type={b.error_rows ? "danger":undefined}>{b.error_rows}</Typography.Text> / {String(b.summary_json.dedup_skipped_rows ?? b.summary_json.duplicates ?? "—")}</>;
          }},
          {title:"更新时间（北京）",width:145,render:(_,t) => new Date(t.batch?.updated_at ?? t.file.created_at).toLocaleString("zh-CN",{timeZone:"Asia/Shanghai"})},
          {title:"操作",width:170,fixed:"right",render:(_,t) => <Space size={4}>
            <Button size="small" type="link" onClick={() => setFile(t.file)}>原件</Button>
            {t.batch && t.batch.batch_type !== "archive_raw"
              ? <Button size="small" onClick={() => setSelected(t.batch!.id)}>{section === "review" && canReview ? "查看复核" : "批次明细"}</Button>
              : !t.kind && canProcess && <Button size="small" loading={running===keyOf(t)} disabled={!!running} onClick={() => void process(t)}>重新解析</Button>}
          </Space>},
        ]}/>
    </Card>
    <OriginalFileModal file={file} onClose={() => setFile(null)} />
    <Drawer open={!!selected || !!invoice} width="min(1120px, 96vw)" title="加工明细" onClose={() => {
      setSelected(null); setInvoice(null);
      if (params.has("batch")) setParams({}, {replace:true});
    }}>
      {invoice ? <InvoiceReview preview={invoice} canReview={canReview} onDone={msg => {
        onNotify(msg); setInvoice(null); refresh(v => v+1);
      }}/> : selected && <BatchDetail key={selected} id={selected} canReview={canReview} canProcess={canProcess} onNotify={onNotify} onChange={() => refresh(v=>v+1)} />}
    </Drawer>
  </>;
}

export function BatchDetail({id,canReview,canProcess,onNotify,onChange}: {
  id:number; canReview:boolean; canProcess:boolean; onNotify:(s:string)=>void; onChange:()=>void;
}) {
  const [invoice,setInvoice] = useState<InvoiceImportPreview|null>(null);
  const [detail,setDetail] = useState<ImportBatchDetail|null>(null);
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const [reload,setReload] = useState(0);
  useEffect(() => {
    let ignore = false;
    setInvoice(null);
    setDetail(null);
    setError("");
    l1Api.importBatchDetail(id).then(async d => {
      if (ignore) return;
      if (d.batch.batch_type.startsWith("invoice_register_")) {
        const preview = await l3Api.invoiceImportBatch(id);
        if (!ignore) setInvoice(preview);
      } else setDetail(d);
    })
      .catch(e => { if (!ignore) setError(messageOf(e)); });
    return () => { ignore = true; };
  },[id,reload]);
  async function runAction(fn: () => Promise<unknown>, okMsg:string) {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
      onNotify(okMsg);
      onChange();
      setReload(v=>v+1);
    } catch(e) { onNotify(messageOf(e)); }
    finally { setBusy(false); }
  }
  if (error) return <Alert type="error" message={error} action={<Button onClick={() => setReload(v=>v+1)}>重试</Button>}/>;
  if (invoice) return <InvoiceReview preview={invoice} canReview={canReview} onDone={msg => {
    onNotify(msg); setInvoice(null); onChange(); setReload(v => v+1);
  }}/>;
  if (!detail) return <Spin />;
  const currentBatch = detail.batch;
  const summary = currentBatch.summary_json;
  const dedupSkipped = Number(summary.dedup_skipped_rows ?? 0);
  const effectiveNew = Number(summary.effective_new_rows ?? Math.max(0,currentBatch.total_rows-dedupSkipped-currentBatch.error_rows));
  const unackedWarnings = Number(summary.unacked_warning_rows ?? detail.staged_rows.filter(r => r.validation_status === "warning" && !r.user_acknowledged).length);
  const crossYearWarning = typeof summary.cross_year_warning === "string" ? summary.cross_year_warning : null;
  const outcomeNote = typeof summary.outcome_note === "string" ? summary.outcome_note : null;
  const isBusiness = Object.hasOwn(categories,currentBatch.batch_type);
  const displayed = detail.staged_rows.length || detail.raw_rows.length;
  return (
            <div>
              {/* Processing outcome summary banner */}
              <div
                style={{
                  padding: "12px 16px",
                  borderBottom: "1px solid var(--border-subtle)",
                  background:
                    currentBatch.status === "dedup_archived"
                      ? "#eff6ff"
                      : currentBatch.error_rows > 0
                        ? "#fef2f2"
                        : currentBatch.status === "posted"
                          ? "#ecfdf5"
                          : "#fffbeb",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  gap: 12,
                  flexWrap: "wrap",
                }}
              >
                <div>
                  <div style={{ fontWeight: 600, fontSize: 13.5, color: "var(--text-primary)" }}>
                    {!isBusiness ? "原件解析记录" :
                     currentBatch.status === "rejected" ? "已驳回 · " + (currentBatch.rejected_reason || "请核对原件") :
                     ["uploaded","mapped","confirmed"].includes(currentBatch.status) ? statusLabels[currentBatch.status] :
                     currentBatch.status === "dedup_archived"
                      ? "全量重复，已归档"
                      : currentBatch.status === "posted"
                        ? "已人工复核并正式入库锁定"
                        : currentBatch.error_rows > 0
                          ? `自动加工阻断：发现 ${currentBatch.error_rows} 条错误行`
                          : unackedWarnings > 0
                            ? `自动加工完成：有效新增 ${effectiveNew} 条，另有 ${unackedWarnings} 条财务预警待复核`
                            : `自动加工通过：有效新增 ${effectiveNew} 条（自动去重跳过 ${dedupSkipped} 条），可一键确认入库`}
                  </div>
                  <div style={{ fontSize: 12.5, color: "var(--text-secondary)", marginTop: 3 }}>
                    {outcomeNote ||
                      `原件：${detail.evidence_file.original_filename} · 共 ${currentBatch.total_rows} 行 · 有效金额 ${String(summary.total_amount ?? "0")}`}
                  </div>
                  {crossYearWarning && (
                    <div style={{ fontSize: 12, color: "#b45309", marginTop: 4, fontWeight: 600 }}>
                      <AlertOutlined style={{ marginRight: 5 }} />
                      跨年预警：{crossYearWarning}
                    </div>
                  )}
                </div>

                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  {canReview && isBusiness && currentBatch.status === "validated" && currentBatch.error_rows === 0 && (
                    <button
                      className="btn btn-sm btn-emerald"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () =>
                            l1Api.confirmAndPostImportBatch(
                              currentBatch.id,
                              unackedWarnings > 0
                                ? `复核 ${unackedWarnings} 条预警并确认正式入库`
                                : "复核自动加工汇总通过并正式入库",
                              unackedWarnings > 0,
                            ),
                          "已确认并入库",
                        )
                      }
                    >
                      <CheckCircleOutlined />{" "}
                      {unackedWarnings > 0 ? "复核全部预警并一键入库" : "一键确认并正式入库"}
                    </button>
                  )}
                  {canReview && isBusiness && currentBatch.status === "confirmed" && (
                    <button
                      className="btn btn-sm btn-emerald"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => l1Api.postImportBatch(currentBatch.id),
                          "批次已入库",
                        )
                      }
                    >
                      正式入库
                    </button>
                  )}
                  {canProcess && isBusiness && ["uploaded", "mapped", "validated", "dedup_archived"].includes(currentBatch.status) && (
                    <button
                      className="btn btn-sm"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          async () => {
                            if (currentBatch.status === "uploaded") {
                              await l1Api.mapImportBatch(currentBatch.id, currentBatch.batch_type);
                            }
                            await l1Api.validateImportBatch(currentBatch.id);
                          },
                          "已重新执行自动校验与跨批次去重",
                        )
                      }
                    >
                      <ReloadOutlined /> {currentBatch.status === "uploaded" || currentBatch.status === "mapped" ? "继续加工" : "重新校验去重"}
                    </button>
                  )}
                  {canReview && isBusiness && currentBatch.status === "validated" && (
                    <button
                      className="btn btn-sm"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => l1Api.rejectImportBatch(currentBatch.id, "人工复核后主动驳回"),
                          "已驳回该加工批次（原件仍保留在原始凭证中心）",
                        )
                      }
                    >
                      驳回批次
                    </button>
                  )}
                </div>
              </div>

              <div className="wos-toolbar">
                <div>
                  <span className="cell-primary mono">
                    #{currentBatch.id} · {currentBatch.batch_code}
                  </span>
                  <span style={{ marginLeft: 10, fontSize: 12, color: "var(--text-muted)" }}>
                    原件：{detail.evidence_file.original_filename} · 共 {currentBatch.total_rows} 行（有效新增{" "}
                    {effectiveNew} / 自动去重 {dedupSkipped} / 预警 {String(summary.warning_rows ?? 0)} / 错误{" "}
                    {currentBatch.error_rows} · 净额 {String(summary.total_amount ?? "0")}）
                  </span>
                </div>
                <a
                  className="btn btn-sm"
                  href={`/api/v1/evidence/files/${detail.evidence_file.id}/download`}
                  target="_blank"
                  rel="noreferrer"
                >
                  <DownloadOutlined /> 下载原件
                </a>
              </div>

              {displayed < currentBatch.total_rows && <Alert showIcon type="info" message={`当前预览前 ${displayed} 行，共 ${currentBatch.total_rows} 行。确认入库将作用于整个批次。`} />}
              <div className="wos-table-wrap">
                <table className="wos-table">
                  <thead>
                    <tr>
                      <th>行号</th>
                      <th>来源编号</th>
                      <th>识别结果</th>
                      <th>自动校验与去重说明</th>
                      <th className="align-right">复核状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.staged_rows.length === 0 ? (
                      detail.raw_rows.map((rr) => (
                        <tr key={rr.id}>
                          <td className="mono">#{rr.row_number}</td>
                          <td className="mono" style={{ color: "var(--text-muted)" }}>
                            待映射
                          </td>
                          <td className="mono" colSpan={3} style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                            尚未映射；请查看原件核对内容
                          </td>
                        </tr>
                      ))
                    ) : (
                      detail.staged_rows.map((sr) => {
                        const isDedup = Boolean(sr.normalized_data?.dedup_skipped);
                        return (
                          <tr key={sr.id} style={isDedup ? { opacity: 0.72 } : undefined}>
                            <td className="mono">#{sr.row_number}</td>
                            <td className="mono">{sr.source_key || "—"}</td>
                            <td className="mono" style={{ fontSize: 11.5, maxWidth: 420, wordBreak: "break-all" }}>
                              {[sr.normalized_data?.biz_date, sr.normalized_data?.direction, sr.normalized_data?.amount_normalized ?? sr.normalized_data?.amount, sr.normalized_data?.currency, sr.normalized_data?.counterparty].filter(v => v !== undefined && v !== null && v !== "").map(String).join(" · ") || "—"}
                            </td>
                            <td>
                              <span
                                className={`pill ${
                                  isDedup
                                    ? "pill-info"
                                    : sr.validation_status === "valid"
                                      ? "pill-success"
                                      : sr.validation_status === "error"
                                        ? "pill-danger"
                                        : sr.validation_status === "warning"
                                          ? "pill-warning"
                                          : "pill-neutral"
                                }`}
                              >
                                {isDedup
                                  ? "自动去重跳过"
                                  : sr.validation_status === "valid"
                                    ? "校验通过"
                                    : sr.validation_status === "warning"
                                      ? "财务预警"
                                      : sr.validation_status === "error"
                                        ? "阻断错误"
                                        : sr.validation_status}
                              </span>
                              {sr.validation_messages.length > 0 && (
                                <div className="cell-sub">{sr.validation_messages.join("；")}</div>
                              )}
                            </td>
                            <td className="align-right">
                              {currentBatch.status === "dedup_archived" ? (
                                <span className="pill pill-info">自动归档跳过</span>
                              ) : canReview && isBusiness && sr.validation_status === "warning" &&
                                !sr.user_acknowledged &&
                                currentBatch.status === "validated" ? (
                                <button
                                  className="btn btn-sm btn-primary"
                                  onClick={() =>
                                    void runAction(
                                      () => l1Api.acknowledgeImportRow(currentBatch.id, sr.id),
                                      `已逐行人工勾选确认第 #${sr.row_number} 行预警`,
                                    )
                                  }
                                >
                                  确认差异
                                </button>
                              ) : sr.user_acknowledged ? (
                                <span className="pill pill-success">
                                  {Boolean(sr.normalized_data?.auto_dedup_acknowledged) ? "自动去重确认" : "已确认"}
                                </span>
                              ) : (
                                "—"
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            </div>
  );
}

function InvoiceReview({preview,canReview,onDone}: {
  preview:InvoiceImportPreview; canReview:boolean; onDone:(msg:string)=>void;
}) {
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  async function confirm() {
    if (busy) return;
    setBusy(true);
    try {
      const result = await l3Api.confirmInvoiceImport(preview.batch_id);
      onDone(result.already_confirmed ? "该批次已登记" : `登记 ${result.created} 张，跳过重复 ${result.duplicates} 张`);
    } catch (e) { setError(messageOf(e)); }
    finally { setBusy(false); }
  }
  const posted = preview.status === "posted";
  return <Space direction="vertical" style={{width:"100%"}} size={12}>
    <Typography.Text strong>{preview.filename}</Typography.Text>
    <Space wrap>
      {preview.status === "dedup_archived" ? <Tag color="green">全量去重</Tag> : <Tag color="blue">{posted ? "已登记" : "待登记"} {preview.new_count} 张</Tag>}
      <Tag>重复 {preview.duplicate_count} 张</Tag>
      {canReview && preview.status === "validated" && !preview.errors.length &&
        <Button type="primary" loading={busy} onClick={() => void confirm()}>确认登记发票（不记账）</Button>}
    </Space>
    {(error || preview.errors.length > 0) && <Alert type="error" showIcon message={error || "存在冲突或解析异常"}
      description={preview.errors.map((e,i) => <div key={i}>{e}</div>)}/>}
    <Table<InvoiceImportRecord> size="small" rowKey="row" dataSource={preview.invoices} scroll={{x:770}}
      pagination={{pageSize:20,showSizeChanger:false}} columns={[
        {title:"原表行号",dataIndex:"row"},
        {title:"发票号码",dataIndex:"invoice_no"},
        {title:"开票日期",dataIndex:"issue_date"},
        {title:"对方单位",dataIndex:"counterparty_name"},
        {title:"价税合计",dataIndex:"gross",align:"right"},
        {title:"加工结果",render:(_,r) => r.status === "duplicate" ? <Tag>重复跳过</Tag>
          : r.status === "conflict" ? <Tag color="red">冲突</Tag> : <Tag color="blue">{posted ? "已登记" : "待登记"}</Tag>},
      ]}/>
  </Space>;
}
