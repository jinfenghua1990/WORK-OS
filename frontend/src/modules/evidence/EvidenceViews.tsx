import {
  CheckCircleOutlined,
  CloudUploadOutlined,
  DownloadOutlined,
  FileProtectOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { useCallback, useEffect, useState, type ChangeEvent } from "react";
import {
  l1Api,
  type EvidenceFileItem,
  type ImportBatchDetail,
  type ImportBatchItem,
} from "../../shared/api/l1";

interface NotifyProps {
  onNotify: (msg: string) => void;
}

export function EvidenceCenterPage({ onNotify }: NotifyProps) {
  const [files, setFiles] = useState<EvidenceFileItem[]>([]);
  const [category, setCategory] = useState("bank_receipt");
  const [uploading, setUploading] = useState(false);

  const loadFiles = useCallback(async () => {
    try {
      setFiles(await l1Api.evidenceFiles());
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载原件列表失败");
    }
  }, [onNotify]);

  useEffect(() => {
    void loadFiles();
  }, [loadFiles]);

  const handleFileChange = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    try {
      const res = await l1Api.uploadEvidence(file, category);
      onNotify(
        res.deduplicated
          ? `SHA-256 去重命中！复用已归档原件 #${res.file.id}（指纹 ${res.file.sha256.slice(0, 12)}...）`
          : `原件已不可变归档 #${res.file.id}（SHA-256: ${res.file.sha256.slice(0, 12)}...）`,
      );
      await loadFiles();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "上传原件失败");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">不可变原件中心（R2 / Local 统一存储抽象）</h1>
            <span className="pill pill-success">
              <SafetyCertificateOutlined /> SHA-256 全局去重与下载校验
            </span>
          </div>
          <p className="wos-page-subtitle">
            统一归档银行回单、数电发票 PDF/OFD、原始导入表与盘点签字单，写入后只读锁定不可篡改
          </p>
        </div>
        <div className="wos-header-actions">
          <select className="wos-input" style={{ minWidth: 140 }} value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="bank_receipt">银行电子回单</option>
            <option value="invoice_input">进项发票原件</option>
            <option value="invoice_output">销项发票原件</option>
            <option value="sales_ledger">销售明细原表</option>
            <option value="tax_return">增值税申报回执</option>
            <option value="general">其他原始凭证</option>
          </select>
          <label className="btn btn-primary" style={{ cursor: "pointer" }}>
            <CloudUploadOutlined /> {uploading ? "归档中..." : "上传原始凭证"}
            <input type="file" style={{ display: "none" }} onChange={handleFileChange} disabled={uploading} />
          </label>
          <button className="btn" onClick={() => void loadFiles()}>
            <ReloadOutlined />
          </button>
        </div>
      </div>

      <div className="card">
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>原件 ID / 文件名</th>
                <th>分类 / 存储后端</th>
                <th>SHA-256 不可变指纹</th>
                <th className="align-right">大小 (Bytes)</th>
                <th>归档时间</th>
                <th className="align-right">校验下载</th>
              </tr>
            </thead>
            <tbody>
              {files.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)", padding: 28 }}>
                    原件库当前为空，点击右上角「上传原始凭证」即可体验 SHA-256 内容寻址与自动去重
                  </td>
                </tr>
              ) : (
                files.map((f) => (
                  <tr key={f.id}>
                    <td>
                      <div className="cell-primary">
                        <FileProtectOutlined style={{ marginRight: 6, color: "var(--brand-primary)" }} />
                        #{f.id} · {f.original_filename}
                      </div>
                      <div className="cell-sub mono">{f.object_key}</div>
                    </td>
                    <td>
                      <span className="pill pill-info">{f.file_category}</span>{" "}
                      <span className="pill pill-neutral mono">{f.storage_backend}</span>
                    </td>
                    <td className="mono">{f.sha256.slice(0, 24)}...</td>
                    <td className="align-right mono-num">{f.byte_size.toLocaleString()}</td>
                    <td className="mono">{new Date(f.created_at).toLocaleString("zh-CN")}</td>
                    <td className="align-right">
                      <a
                        className="btn btn-sm"
                        href={`/api/v1/evidence/files/${f.id}/download`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <DownloadOutlined /> 下载验签
                      </a>
                    </td>
                  </tr>
                ))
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
  { key: "mapped", num: 3, title: "字段映射", desc: "匹配标准列头" },
  { key: "validated", num: 4, title: "精度防重校验", desc: "Decimal 与方向隔离" },
  { key: "confirmed", num: 5, title: "人工确认门禁", desc: "强制人工复核落库" },
  { key: "posted", num: 6, title: "正式入库", desc: "仅确认批次允许" },
];

const STATUS_STEP_INDEX: Record<string, number> = {
  uploaded: 2,
  mapped: 3,
  validated: 4,
  confirmed: 5,
  posted: 6,
  rejected: 0,
};

export function SixStageImportPage({ onNotify }: NotifyProps) {
  const [batches, setBatches] = useState<ImportBatchItem[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<ImportBatchDetail | null>(null);
  const [batchType, setBatchType] = useState("bank_statement");
  const [busy, setBusy] = useState(false);

  const loadBatches = useCallback(async () => {
    try {
      const list = await l1Api.importBatches();
      setBatches(list);
      if (list.length > 0 && selectedId === null) {
        setSelectedId(list[0].id);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载导入批次失败");
    }
  }, [onNotify, selectedId]);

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
    if (selectedId !== null) {
      void loadDetail(selectedId);
    }
  }, [selectedId, loadDetail]);

  const handleUploadBatch = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setBusy(true);
    try {
      const created = await l1Api.uploadImportBatch(file, batchType);
      onNotify(`已完成第 1-2 段：原件归档并解析 ${created.total_rows} 条不可变原始行（批次 ${created.batch_code}）`);
      await loadBatches();
      setSelectedId(created.id);
      await loadDetail(created.id);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "上传解析失败");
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

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">六段式人工确认数据导入管道</h1>
            <span className="pill pill-info">支持真实 .csv / .xlsx / .json 文件</span>
          </div>
          <p className="wos-page-subtitle">
            原生适配你 `桌面\数据\_已对齐` 的银行流水与进销项标准表；强门禁禁止跳过第 5 步人工确认直接入库
          </p>
        </div>
        <div className="wos-header-actions">
          <select className="wos-input" style={{ minWidth: 150 }} value={batchType} onChange={(e) => setBatchType(e.target.value)}>
            <option value="bank_statement">银行流水 (bank_statement)</option>
            <option value="invoice_input">取得进项发票 (invoice_input)</option>
            <option value="invoice_output">开具销项发票 (invoice_output)</option>
            <option value="sales_ledger">销售明细账 (sales_ledger)</option>
          </select>
          <label className="btn btn-primary" style={{ cursor: "pointer" }}>
            <CloudUploadOutlined /> {busy ? "处理中..." : "上传文件建批 (第1-2段)"}
            <input type="file" accept=".csv,.xlsx,.json" style={{ display: "none" }} onChange={handleUploadBatch} disabled={busy} />
          </label>
        </div>
      </div>

      {/* 6-Stage Stepper */}
      <div className="stage-stepper">
        {STAGE_STEPS.map((s) => {
          const done = currentBatch ? activeStep >= s.num : false;
          const current = currentBatch ? activeStep + 1 === s.num && currentBatch.status !== "rejected" : s.num === 1;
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

      <div className="cockpit-grid" style={{ gridTemplateColumns: "340px 1fr" }}>
        <div className="card">
          <div className="section-card-head">
            <div className="section-card-title">导入批次列表 ({batches.length})</div>
            <button className="btn btn-sm" onClick={() => void loadBatches()}>
              <ReloadOutlined />
            </button>
          </div>
          <div style={{ padding: 10, display: "flex", flexDirection: "column", gap: 8 }}>
            {batches.length === 0 ? (
              <div style={{ padding: 20, textAlign: "center", color: "var(--text-muted)", fontSize: 12.5 }}>
                暂无导入批次。请点击右上角上传你 `桌面\数据\_已对齐\` 中的真实 CSV/Excel 文件体验全流程！
              </div>
            ) : (
              batches.map((b) => (
                <div
                  key={b.id}
                  className="todo-item"
                  style={{
                    borderColor: selectedId === b.id ? "#3b82f6" : undefined,
                    background: selectedId === b.id ? "#eff6ff" : undefined,
                  }}
                  onClick={() => setSelectedId(b.id)}
                >
                  <div>
                    <div className="todo-title mono">{b.batch_code}</div>
                    <div className="todo-desc">
                      {b.batch_type} · {b.total_rows} 行
                    </div>
                  </div>
                  <span
                    className={`pill ${
                      b.status === "posted"
                        ? "pill-success"
                        : b.status === "rejected"
                          ? "pill-danger"
                          : b.status === "confirmed"
                            ? "pill-info"
                            : "pill-warning"
                    }`}
                  >
                    {b.status}
                  </span>
                </div>
              ))
            )}
          </div>
        </div>

        <div className="card">
          {!currentBatch ? (
            <div style={{ padding: 36, textAlign: "center", color: "var(--text-muted)" }}>
              请选择左侧批次或上传新文件开始六段式导入处理
            </div>
          ) : (
            <div>
              <div className="wos-toolbar">
                <div>
                  <span className="cell-primary mono">{currentBatch.batch_code}</span>
                  <span style={{ marginLeft: 10, fontSize: 12, color: "var(--text-muted)" }}>
                    原件：{detail.evidence_file.original_filename} · 共 {currentBatch.total_rows} 行（通过{" "}
                    {currentBatch.valid_rows} / 预警 {String(currentBatch.summary_json?.warning_rows ?? 0)} / 自动去重{" "}
                    {String(currentBatch.summary_json?.dedup_skipped_rows ?? 0)} / 错误 {currentBatch.error_rows}）
                  </span>
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                  <button
                    className="btn btn-sm"
                    disabled={busy || !["uploaded", "mapped", "validated"].includes(currentBatch.status)}
                    onClick={() =>
                      void runAction(
                        () => l1Api.mapImportBatch(currentBatch.id, currentBatch.batch_type),
                        "第 3 段：已完成智能字段映射并生成暂存行",
                      )
                    }
                  >
                    3. 字段映射
                  </button>
                  <button
                    className="btn btn-sm"
                    disabled={busy || !["mapped", "validated"].includes(currentBatch.status)}
                    onClick={() =>
                      void runAction(
                        () => l1Api.validateImportBatch(currentBatch.id),
                        "第 4 段：已完成 Decimal 精度、方向隔离与自动去重校验",
                      )
                    }
                  >
                    4. 精度防重校验
                  </button>
                  {currentBatch.status === "validated" &&
                    Number(currentBatch.summary_json?.warning_rows ?? 0) > 0 && (
                      <button
                        className="btn btn-sm"
                        disabled={busy}
                        onClick={() =>
                          void runAction(
                            () => l1Api.acknowledgeAllWarnings(currentBatch.id),
                            "已一键确认本批次全部预警与自动去重跳过行",
                          )
                        }
                      >
                        一键确认全部预警
                      </button>
                    )}
                  <button
                    className="btn btn-sm btn-primary"
                    disabled={busy || currentBatch.status !== "validated"}
                    onClick={() =>
                      void runAction(
                        () => l1Api.confirmImportBatch(currentBatch.id, "界面人工复核确认通过"),
                        "第 5 段：人工复核确认已落库（记录 confirmed_by / confirmed_at）",
                      )
                    }
                  >
                    5. 人工确认批次
                  </button>
                  <button
                    className="btn btn-sm btn-emerald"
                    disabled={busy || currentBatch.status !== "confirmed"}
                    onClick={() =>
                      void runAction(
                        () => l1Api.postImportBatch(currentBatch.id),
                        "第 6 段：批次已正式入库锁定（status = posted）",
                      )
                    }
                  >
                    6. 正式入库
                  </button>
                </div>
              </div>

              <div className="wos-table-wrap">
                <table className="wos-table">
                  <thead>
                    <tr>
                      <th>行号</th>
                      <th>来源键 (source_key)</th>
                      <th>标准化字段预览</th>
                      <th>校验状态与说明</th>
                      <th className="align-right">人工确认</th>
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
                      detail.staged_rows.slice(0, 50).map((sr) => (
                        <tr key={sr.id}>
                          <td className="mono">#{sr.row_number}</td>
                          <td className="mono">{sr.source_key || "—"}</td>
                          <td className="mono" style={{ fontSize: 11.5 }}>
                            {JSON.stringify(sr.normalized_data)}
                          </td>
                          <td>
                            <span
                              className={`pill ${
                                sr.validation_status === "valid"
                                  ? "pill-success"
                                  : sr.validation_status === "error"
                                    ? "pill-danger"
                                    : sr.validation_status === "warning"
                                      ? "pill-warning"
                                      : "pill-neutral"
                              }`}
                            >
                              {Boolean(sr.normalized_data?.dedup_skipped) ? "自动去重跳过" : sr.validation_status}
                            </span>
                            {sr.validation_messages.length > 0 && (
                              <div className="cell-sub">{sr.validation_messages.join("；")}</div>
                            )}
                          </td>
                          <td className="align-right">
                            {sr.validation_status === "warning" && !sr.user_acknowledged && currentBatch.status === "validated" ? (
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
                              <span className="pill pill-success">已确认</span>
                            ) : (
                              "—"
                            )}
                          </td>
                        </tr>
                      ))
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
