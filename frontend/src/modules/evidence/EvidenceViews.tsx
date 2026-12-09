import {
  AlertOutlined,
  CheckCircleOutlined,
  CloudUploadOutlined,
  DownloadOutlined,
  FileProtectOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  ThunderboltOutlined,
} from "@ant-design/icons";
import { useCallback, useEffect, useMemo, useState, type ChangeEvent } from "react";
import { useSearchParams } from "react-router-dom";
import {
  l1Api,
  type EvidenceFileItem,
  type ImportBatchDetail,
  type ImportBatchItem,
} from "../../shared/api/l1";

interface EvidencePageProps {
  onNotify: (msg: string) => void;
  onNavigate?: (path: string) => void;
}

const BATCH_TYPE_LABELS: Record<string, string> = {
  bank_statement: "银行流水",
  invoice_input: "进项发票",
  invoice_output: "销项发票",
  sales_ledger: "销售明细",
};

const CATEGORY_LABELS: Record<string, string> = {
  bank_statement: "银行流水原表",
  import_bank_statement: "银行流水原表",
  invoice_input: "进项发票原表",
  import_invoice_input: "进项发票原表",
  invoice_output: "销项发票原表",
  import_invoice_output: "销项发票原表",
  sales_ledger: "销售明细原表",
  import_sales_ledger: "销售明细原表",
  bank_receipt: "银行回单",
  tax_return: "税务申报回执",
  conference_contract: "会务合同附件",
  general: "其他原始凭证",
};

function isTabularFilename(name: string): boolean {
  const lower = name.toLowerCase();
  return lower.endsWith(".csv") || lower.endsWith(".xlsx") || lower.endsWith(".json");
}

function getBatchStatusBadge(status: string, errorRows = 0): { label: string; className: string } {
  if (status === "posted") return { label: "已正式入库", className: "pill-success" };
  if (status === "dedup_archived") return { label: "已归档·全量去重", className: "pill-info" };
  if (status === "rejected") return { label: "已驳回", className: "pill-danger" };
  if (status === "confirmed") return { label: "已确认待入库", className: "pill-info" };
  if (status === "validated") {
    return errorRows > 0
      ? { label: `有报错(${errorRows})`, className: "pill-danger" }
      : { label: "待确认入库", className: "pill-warning" };
  }
  return { label: "加工中", className: "pill-neutral" };
}

export function EvidenceCenterPage({ onNotify, onNavigate }: EvidencePageProps) {
  const [files, setFiles] = useState<EvidenceFileItem[]>([]);
  const [category, setCategory] = useState("invoice_input");
  const [uploading, setUploading] = useState(false);
  const [processingId, setProcessingId] = useState<number | null>(null);

  const loadFiles = useCallback(async () => {
    try {
      setFiles(await l1Api.evidenceFiles());
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载原始凭证失败");
    }
  }, [onNotify]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  const stats = useMemo(() => {
    let posted = 0;
    let dedupArchived = 0;
    let pendingReview = 0;
    for (const f of files) {
      const st = f.processing?.status;
      if (st === "posted") posted += 1;
      else if (st === "dedup_archived") dedupArchived += 1;
      else if (st === "validated" || st === "confirmed") pendingReview += 1;
    }
    return { total: files.length, posted, dedupArchived, pendingReview };
  }, [files]);

  const handleFileChange = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    try {
      const res = await l1Api.uploadEvidence(file, category, true);
      const b = res.auto_processed_batch;
      if (b) {
        const s = b.summary_json || {};
        const eff = Number(s.effective_new_rows ?? 0);
        const dedup = Number(s.dedup_skipped_rows ?? 0);
        if (b.status === "dedup_archived") {
          onNotify(
            `原件 #${res.file.id} 已归档；自动加工发现全部 ${dedup} 条均已在历史入账批次中存在，已自动去重归档（有效新增 0 条）`,
          );
        } else {
          onNotify(
            `原件 #${res.file.id} 已归档并自动加工完成：有效新增 ${eff} 条 / 自动去重跳过 ${dedup} 条 / 错误 ${b.error_rows} 条`,
          );
        }
      } else {
        onNotify(
          res.deduplicated
            ? `SHA-256 去重命中！复用已归档原件 #${res.file.id}（指纹 ${res.file.sha256.slice(0, 12)}...）`
            : `原件已不可变归档 #${res.file.id}（SHA-256: ${res.file.sha256.slice(0, 12)}...）`,
        );
      }
      await loadFiles();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "上传原件失败");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const handleManualProcess = async (file: EvidenceFileItem) => {
    setProcessingId(file.id);
    try {
      const batch = await l1Api.processEvidenceFile(file.id);
      const s = batch.summary_json || {};
      onNotify(
        batch.status === "dedup_archived"
          ? `自动加工完成：全部 ${Number(s.dedup_skipped_rows ?? 0)} 条重复，已自动去重归档`
          : `自动加工完成（批次 ${batch.batch_code}）：有效新增 ${Number(s.effective_new_rows ?? 0)} 条，自动去重 ${Number(s.dedup_skipped_rows ?? 0)} 条`,
      );
      await loadFiles();
      onNavigate?.(`/evidence/imports?batch=${batch.id}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "自动加工失败");
    } finally {
      setProcessingId(null);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">原始凭证收件与自动加工中心</h1>
            <span className="pill pill-success">
              <SafetyCertificateOutlined /> 原件不可变留档 · 表格自动加工去重
            </span>
          </div>
          <p className="wos-page-subtitle">
            所有银行流水、进销项导出表、回单 PDF 统一先收进原始凭证（SHA-256 锁定），表格类原件自动完成解析、校验与跨批次去重
          </p>
        </div>
        <div className="wos-header-actions">
          <select
            className="wos-input"
            style={{ minWidth: 155 }}
            value={category}
            onChange={(e) => setCategory(e.target.value)}
          >
            <option value="bank_statement">银行流水原表 (自动加工)</option>
            <option value="invoice_input">进项发票原表 (自动加工)</option>
            <option value="invoice_output">销项发票原表 (自动加工)</option>
            <option value="sales_ledger">销售明细原表 (自动加工)</option>
            <option value="bank_receipt">银行电子回单 (仅归档)</option>
            <option value="tax_return">增值税申报回执 (仅归档)</option>
            <option value="general">其他原始凭证</option>
          </select>
          <label className="btn btn-primary" style={{ cursor: "pointer" }}>
            <CloudUploadOutlined /> {uploading ? "归档并自动加工中..." : "上传原始凭证（自动加工去重）"}
            <input type="file" style={{ display: "none" }} onChange={handleFileChange} disabled={uploading} />
          </label>
          <button className="btn" onClick={() => void loadFiles()} title="刷新列表">
            <ReloadOutlined />
          </button>
        </div>
      </div>

      {/* Summary KPI strip */}
      <div className="kpi-grid" style={{ marginBottom: 16 }}>
        <div className="kpi-card">
          <div className="kpi-label">已归档不可变原件</div>
          <div className="kpi-value mono-num">{stats.total}</div>
          <div className="kpi-sub">SHA-256 内容寻址，永不篡改</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">已加工并正式入库</div>
          <div className="kpi-value mono-num" style={{ color: "#059669" }}>
            {stats.posted}
          </div>
          <div className="kpi-sub">经人工确认落账，可用于下游核算</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">全量去重自动归档</div>
          <div className="kpi-value mono-num" style={{ color: "#2563eb" }}>
            {stats.dedupArchived}
          </div>
          <div className="kpi-sub">原件留档备查，0 新增不污染账务</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">待人工复核确认</div>
          <div className="kpi-value mono-num" style={{ color: stats.pendingReview > 0 ? "#d97706" : "#64748b" }}>
            {stats.pendingReview}
          </div>
          <div className="kpi-sub">
            {stats.pendingReview === 0 ? "当前无积压待处理批次" : "点击对应原件「查看加工明细」复核"}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>原件 ID / 文件名</th>
                <th>分类 / 存储</th>
                <th>自动加工与去重结果</th>
                <th>SHA-256 指纹</th>
                <th>归档时间</th>
                <th className="align-right">加工 / 验签</th>
              </tr>
            </thead>
            <tbody>
              {files.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)", padding: 28 }}>
                    原件库当前为空，点击右上角「上传原始凭证」即可自动完成原件归档、解析、校验与去重
                  </td>
                </tr>
              ) : (
                files.map((f) => {
                  const p = f.processing;
                  const badge = p ? getBatchStatusBadge(p.status, p.error_rows) : null;
                  const canProcess = !p && isTabularFilename(f.original_filename);
                  return (
                    <tr key={f.id}>
                      <td>
                        <div className="cell-primary">
                          <FileProtectOutlined style={{ marginRight: 6, color: "var(--brand-primary)" }} />
                          #{f.id} · {f.original_filename}
                        </div>
                        <div className="cell-sub mono">
                          {f.byte_size.toLocaleString()} Bytes · {f.object_key.slice(0, 32)}...
                        </div>
                      </td>
                      <td>
                        <span className="pill pill-info">{CATEGORY_LABELS[f.file_category] || f.file_category}</span>{" "}
                        <span className="pill pill-neutral mono">{f.storage_backend}</span>
                      </td>
                      <td>
                        {p && badge ? (
                          <div>
                            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                              <span className={`pill ${badge.className}`}>{badge.label}</span>
                              <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                                共 {p.total_rows} 条 · 有效新增 <b>{p.effective_new_rows}</b> · 自动去重{" "}
                                <b>{p.dedup_skipped_rows}</b>
                              </span>
                            </div>
                            {p.cross_year_warning && (
                              <div className="cell-sub" style={{ color: "#b45309", marginTop: 3 }}>
                                <AlertOutlined style={{ marginRight: 4 }} />
                                {p.cross_year_warning}
                              </div>
                            )}
                          </div>
                        ) : (
                          <span className="pill pill-neutral">
                            {isTabularFilename(f.original_filename) ? "未加工（可一键自动加工）" : "纯原件归档"}
                          </span>
                        )}
                      </td>
                      <td className="mono">{f.sha256.slice(0, 16)}...</td>
                      <td className="mono">{new Date(f.created_at).toLocaleString("zh-CN")}</td>
                      <td className="align-right">
                        <div style={{ display: "inline-flex", gap: 6 }}>
                          {p && onNavigate && (
                            <button
                              className="btn btn-sm btn-primary"
                              onClick={() => onNavigate(`/evidence/imports?batch=${p.batch_id}`)}
                            >
                              查看加工明细
                            </button>
                          )}
                          {canProcess && (
                            <button
                              className="btn btn-sm btn-primary"
                              disabled={processingId === f.id}
                              onClick={() => void handleManualProcess(f)}
                            >
                              <ThunderboltOutlined /> {processingId === f.id ? "加工中..." : "自动加工"}
                            </button>
                          )}
                          <a
                            className="btn btn-sm"
                            href={`/api/v1/evidence/files/${f.id}/download`}
                            target="_blank"
                            rel="noreferrer"
                          >
                            <DownloadOutlined /> 验签下载
                          </a>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

const STAGE_STEPS = [
  { key: "uploaded", num: 1, title: "原件归档", desc: "SHA-256 锁定原件" },
  { key: "raw", num: 2, title: "原始行留存", desc: "JSONB 永久保存" },
  { key: "mapped", num: 3, title: "自动字段映射", desc: "智能识别标准列头" },
  { key: "validated", num: 4, title: "自动校验去重", desc: "精度校验+跨批去重" },
  { key: "confirmed", num: 5, title: "人工复核确认", desc: "仅新增/异常需拍板" },
  { key: "posted", num: 6, title: "正式入库", desc: "锁定进入下游账务" },
];

const STATUS_STEP_INDEX: Record<string, number> = {
  uploaded: 2,
  mapped: 3,
  validated: 4,
  confirmed: 5,
  posted: 6,
  dedup_archived: 6,
  rejected: 0,
};

type BatchFilter = "all" | "pending" | "posted" | "dedup_archived" | "rejected";

export function SixStageImportPage({ onNotify, onNavigate }: EvidencePageProps) {
  const [searchParams] = useSearchParams();
  const requestedBatchId = Number(searchParams.get("batch") || 0) || null;

  const [batches, setBatches] = useState<ImportBatchItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(requestedBatchId);
  const [filter, setFilter] = useState<BatchFilter>("all");
  const [detail, setDetail] = useState<ImportBatchDetail | null>(null);
  const [batchType, setBatchType] = useState("bank_statement");
  const [busy, setBusy] = useState(false);

  const loadBatches = useCallback(async () => {
    try {
      const list = await l1Api.importBatches();
      setBatches(list);
      setSelectedId((prev) => {
        if (requestedBatchId && list.some((b) => b.id === requestedBatchId)) return requestedBatchId;
        if (prev !== null && list.some((b) => b.id === prev)) return prev;
        return list.length > 0 ? list[0].id : null;
      });
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载加工批次失败");
    }
  }, [onNotify, requestedBatchId]);

  const loadDetail = useCallback(
    async (id: number) => {
      try {
        setDetail(await l1Api.importBatchDetail(id));
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "加载批次明细失败");
      }
    },
    [onNotify],
  );

  useEffect(() => {
    void loadBatches();
  }, [loadBatches]);

  useEffect(() => {
    if (requestedBatchId) {
      setSelectedId(requestedBatchId);
    }
  }, [requestedBatchId]);

  useEffect(() => {
    if (selectedId !== null) {
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const filteredBatches = useMemo(() => {
    return batches.filter((b) => {
      if (filter === "all") return true;
      if (filter === "pending") return ["uploaded", "mapped", "validated", "confirmed"].includes(b.status);
      return b.status === filter;
    });
  }, [batches, filter]);

  const handleUploadBatch = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    try {
      const created = await l1Api.uploadImportBatch(file, batchType, true);
      const s = created.summary_json || {};
      const eff = Number(s.effective_new_rows ?? 0);
      const dedup = Number(s.dedup_skipped_rows ?? 0);
      if (created.status === "dedup_archived") {
        onNotify(
          `原件已归档；自动加工发现全部 ${dedup} 条已在历史批次入账，已自动去重归档（批次 ${created.batch_code}）`,
        );
      } else {
        onNotify(
          `自动加工完成（${created.batch_code}）：共 ${created.total_rows} 条，有效新增 ${eff} 条 / 自动去重跳过 ${dedup} 条 / 错误 ${created.error_rows} 条`,
        );
      }
      await loadBatches();
      setSelectedId(created.id);
      await loadDetail(created.id);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "上传并自动加工失败");
    } finally {
      setBusy(false);
      e.target.value = "";
    }
  };

  const runAction = async (fn: () => Promise<unknown>, okMsg: string) => {
    if (!detail) return;
    setBusy(true);
    try {
      await fn();
      onNotify(okMsg);
      await loadBatches();
      await loadDetail(detail.batch.id);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusy(false);
    }
  };

  const currentBatch = detail?.batch;
  const activeStep = currentBatch ? STATUS_STEP_INDEX[currentBatch.status] ?? 0 : 0;
  const summary = (currentBatch?.summary_json || {}) as Record<string, unknown>;
  const dedupSkipped = Number(summary.dedup_skipped_rows ?? 0);
  const effectiveNew =
    summary.effective_new_rows !== undefined
      ? Number(summary.effective_new_rows)
      : currentBatch
        ? Math.max(0, currentBatch.total_rows - dedupSkipped - currentBatch.error_rows)
        : 0;
  const unackedWarnings = useMemo(() => {
    if (!detail) return 0;
    return detail.staged_rows.filter((r) => r.validation_status === "warning" && !r.user_acknowledged).length;
  }, [detail]);
  const crossYearWarning = typeof summary.cross_year_warning === "string" ? summary.cross_year_warning : null;
  const outcomeNote = typeof summary.outcome_note === "string" ? summary.outcome_note : null;

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">原始凭证自动加工与入账复核</h1>
            <span className="pill pill-info">上传即自动解析 · 映射 · 校验 · 跨批去重</span>
          </div>
          <p className="wos-page-subtitle">
            100% 重复文件自动归档跳过不干扰待办；常规新增数据一键确认入库（仍严格保留第 5 段人工复核审计签名）
          </p>
        </div>
        <div className="wos-header-actions">
          {onNavigate && (
            <button className="btn" onClick={() => onNavigate("/evidence/files")}>
              <FileProtectOutlined /> 返回原件中心
            </button>
          )}
          <select
            className="wos-input"
            style={{ minWidth: 150 }}
            value={batchType}
            onChange={(e) => setBatchType(e.target.value)}
          >
            <option value="bank_statement">银行流水 (bank_statement)</option>
            <option value="invoice_input">取得进项发票 (invoice_input)</option>
            <option value="invoice_output">开具销项发票 (invoice_output)</option>
            <option value="sales_ledger">销售明细账 (sales_ledger)</option>
          </select>
          <label className="btn btn-primary" style={{ cursor: "pointer" }}>
            <CloudUploadOutlined /> {busy ? "自动加工中..." : "上传原件并自动加工"}
            <input
              type="file"
              accept=".csv,.xlsx,.json"
              style={{ display: "none" }}
              onChange={handleUploadBatch}
              disabled={busy}
            />
          </label>
        </div>
      </div>

      {/* 6-Stage Stepper */}
      <div className="stage-stepper">
        {STAGE_STEPS.map((s) => {
          const done = currentBatch ? activeStep >= s.num : false;
          const current =
            currentBatch && currentBatch.status !== "rejected" && currentBatch.status !== "dedup_archived"
              ? activeStep + 1 === s.num
              : s.num === 1 && !currentBatch;
          return (
            <div key={s.key} className={`stage-step-card ${done ? "done" : ""} ${current ? "current" : ""}`}>
              <div className="stage-step-num">
                <span>STAGE 0{s.num}</span>
                {done && <CheckCircleOutlined style={{ color: "#10b981" }} />}
              </div>
              <div className="stage-step-title">{s.title}</div>
              <div className="stage-step-desc">{s.desc}</div>
            </div>
          );
        })}
      </div>

      <div className="cockpit-grid" style={{ gridTemplateColumns: "355px 1fr" }}>
        <div className="card">
          <div className="section-card-head">
            <div className="section-card-title">加工批次 ({filteredBatches.length}/{batches.length})</div>
            <button className="btn btn-sm" onClick={() => void loadBatches()}>
              <ReloadOutlined />
            </button>
          </div>
          <div style={{ padding: "8px 10px 0", display: "flex", gap: 6, flexWrap: "wrap" }}>
            {(
              [
                ["all", "全部"],
                ["pending", "待复核"],
                ["posted", "已入库"],
                ["dedup_archived", "全量去重"],
                ["rejected", "已驳回"],
              ] as Array<[BatchFilter, string]>
            ).map(([k, label]) => (
              <button
                key={k}
                className={`btn btn-sm ${filter === k ? "btn-primary" : ""}`}
                onClick={() => setFilter(k)}
              >
                {label}
              </button>
            ))}
          </div>
          <div style={{ padding: 10, display: "flex", flexDirection: "column", gap: 8, maxHeight: 620, overflowY: "auto" }}>
            {filteredBatches.length === 0 ? (
              <div style={{ padding: 20, textAlign: "center", color: "var(--text-muted)", fontSize: 12.5 }}>
                当前筛选条件下暂无加工批次
              </div>
            ) : (
              filteredBatches.map((b) => {
                const badge = getBatchStatusBadge(b.status, b.error_rows);
                const bs = (b.summary_json || {}) as Record<string, unknown>;
                const bDedup = Number(bs.dedup_skipped_rows ?? 0);
                const bEff =
                  bs.effective_new_rows !== undefined
                    ? Number(bs.effective_new_rows)
                    : Math.max(0, b.total_rows - bDedup - b.error_rows);
                const bFile = typeof bs.uploaded_filename === "string" ? bs.uploaded_filename : null;
                return (
                  <div
                    key={b.id}
                    className="todo-item"
                    style={{
                      borderColor: selectedId === b.id ? "#3b82f6" : undefined,
                      background: selectedId === b.id ? "#eff6ff" : undefined,
                    }}
                    onClick={() => setSelectedId(b.id)}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div className="todo-title mono" style={{ fontSize: 12.5 }}>
                        #{b.id} · {b.batch_code}
                      </div>
                      <div className="todo-desc">
                        {BATCH_TYPE_LABELS[b.batch_type] || b.batch_type} · 新增 {bEff} / 去重 {bDedup}
                        {bFile ? ` · ${bFile}` : ""}
                      </div>
                    </div>
                    <span className={`pill ${badge.className}`} style={{ whiteSpace: "nowrap" }}>
                      {badge.label}
                    </span>
                  </div>
                );
              })
            )}
          </div>
        </div>

        <div className="card">
          {!currentBatch ? (
            <div style={{ padding: 36, textAlign: "center", color: "var(--text-muted)" }}>
              请选择左侧批次或点击右上角上传原始文件开始自动加工
            </div>
          ) : (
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
                    {currentBatch.status === "dedup_archived"
                      ? "已归档 · 全量去重无新增（不污染下游账务）"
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
                  {currentBatch.status === "validated" && currentBatch.error_rows === 0 && (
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
                          "已完成第 5 段人工确认并正式入库锁定（status = posted）",
                        )
                      }
                    >
                      <CheckCircleOutlined />{" "}
                      {unackedWarnings > 0 ? "复核全部预警并一键入库" : "一键确认并正式入库"}
                    </button>
                  )}
                  {currentBatch.status === "confirmed" && (
                    <button
                      className="btn btn-sm btn-emerald"
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          () => l1Api.postImportBatch(currentBatch.id),
                          "第 6 段：批次已正式入库锁定（status = posted）",
                        )
                      }
                    >
                      正式入库
                    </button>
                  )}
                  {["uploaded", "mapped", "validated", "dedup_archived"].includes(currentBatch.status) && (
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
                      <ReloadOutlined /> 重新校验去重
                    </button>
                  )}
                  {currentBatch.status === "validated" && (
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
                  <DownloadOutlined /> 下载不可变原件
                </a>
              </div>

              <div className="wos-table-wrap">
                <table className="wos-table">
                  <thead>
                    <tr>
                      <th>行号</th>
                      <th>来源键 (source_key)</th>
                      <th>标准化字段预览</th>
                      <th>自动校验与去重说明</th>
                      <th className="align-right">复核状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detail.staged_rows.length === 0 ? (
                      detail.raw_rows.slice(0, 20).map((rr) => (
                        <tr key={rr.id}>
                          <td className="mono">#{rr.row_number}</td>
                          <td className="mono" style={{ color: "var(--text-muted)" }}>
                            待映射
                          </td>
                          <td className="mono" colSpan={3} style={{ fontSize: 11.5, color: "var(--text-secondary)" }}>
                            {JSON.stringify(rr.raw_data)}
                          </td>
                        </tr>
                      ))
                    ) : (
                      detail.staged_rows.slice(0, 50).map((sr) => {
                        const isDedup = Boolean(sr.normalized_data?.dedup_skipped);
                        return (
                          <tr key={sr.id} style={isDedup ? { opacity: 0.72 } : undefined}>
                            <td className="mono">#{sr.row_number}</td>
                            <td className="mono">{sr.source_key || "—"}</td>
                            <td className="mono" style={{ fontSize: 11.5, maxWidth: 420, wordBreak: "break-all" }}>
                              {JSON.stringify(sr.normalized_data)}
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
                              ) : sr.validation_status === "warning" &&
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
          )}
        </div>
      </div>
    </div>
  );
}
