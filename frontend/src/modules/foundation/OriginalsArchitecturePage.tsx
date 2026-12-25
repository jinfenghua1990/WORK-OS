import { useEffect, useRef, useState } from "react";
import { isSharedQueueAvailable, submitImportFiles, submitStructuredImport } from "../../app/InvoiceTasks";
import { Alert, Button, Drawer, Input, Modal, Select, Space, Table, Tag, Tooltip, Typography, Upload } from "antd";
import { CloudUploadOutlined, DeleteOutlined, ReloadOutlined, CheckCircleFilled, DownOutlined, UpOutlined, SearchOutlined, EyeOutlined, DownloadOutlined, FileExcelFilled, FilePdfFilled, FileTextFilled } from "@ant-design/icons";
import { l1Api, type ArchiveBatchItem, type EvidenceFileItem, type EvidenceRemovalBusinessImpact, type EvidenceRemovalPlan } from "../../shared/api/l1";
import { BatchDetail } from "../evidence/EvidenceViews";
import { OriginalFileModal } from "../evidence/OriginalArchive";
import { originalsOnly } from "../evidence/processing";
import MonthlyEvidenceOverview from "../evidence/MonthlyEvidenceOverview";
import "./archive-library.css";

function businessImpactParts(impact?: EvidenceRemovalBusinessImpact): string[] {
  if (!impact) return [];
  const parts: string[] = [];
  if (impact.bank_transactions) parts.push(`银行流水 ${impact.bank_transactions} 条`);
  if (impact.invoices) parts.push(`发票 ${impact.invoices} 张`);
  if (impact.sales_orders) parts.push(`销售单 ${impact.sales_orders} 单`);
  if (impact.goods_receipts) {
    parts.push(`采购入库单 ${impact.goods_receipts} 张` + (impact.inventory_lots ? `（库存批次 ${impact.inventory_lots} 个）` : ""));
  }
  if (impact.items) parts.push(`货品档案 ${impact.items} 个`);
  return parts;
}

function postedSummary(batch: NonNullable<ArchiveBatchItem["batch"]>) {
  const sync = batch.summary_json?.business_sync as Record<string, number> | undefined;
  if (sync && batch.batch_type === "sales_ledger") {
    return "销售单入库 " + sync.orders_created + " 单，明细 " + sync.lines_created + " 行，跳过重复 " + sync.orders_skipped_duplicate + " 单";
  }
  if (sync && batch.batch_type === "bank_statement") {
    return "银行流水入库 " + sync.bank_transactions_created + " 条，跳过重复 " + sync.bank_transactions_skipped + " 条";
  }
  return "已入库";
}

function fileSize(bytes: number) {
  return bytes >= 1048576 ? (bytes / 1048576).toFixed(1)+" MB" : (bytes / 1024).toFixed(1)+" KB";
}
function FileGlyph({name}: {name: string}) {
  if (/\.(xlsx?|csv)$/i.test(name)) return <span className="library-glyph excel"><FileExcelFilled/></span>;
  if (/\.pdf$/i.test(name)) return <span className="library-glyph pdf"><FilePdfFilled/></span>;
  return <span className="library-glyph"><FileTextFilled/></span>;
}

const { Text } = Typography;
const categories = [
  { value: "bank", label: "银行流水" },
  { value: "input", label: "税务发票-取得" },
  { value: "output", label: "税务发票-开具" },
  { value: "purchase_finished", label: "正品-采购入库单" },
  { value: "purchase_consumable", label: "耗材-采购入库单" },
  { value: "sales_ledger", label: "销售单明细账原件" },
  { value: "items_finished", label: "正品档案" },
  { value: "items_consumable", label: "耗材档案" },
  { value: "items_warehouses", label: "仓库档案" },
  { value: "other", label: "其他原始凭证" },
];
const uploadTypes = [
  { value: "bank_statement", label: "银行流水", category: "bank" },
  { value: "invoice_input", label: "税务发票-取得", category: "input" },
  { value: "invoice_output", label: "税务发票-开具", category: "output" },
  { value: "purchase_inbound_finished", label: "正品-采购入库单", category: "purchase_finished" },
  { value: "purchase_inbound_consumable", label: "耗材-采购入库单", category: "purchase_consumable" },
  { value: "sales_ledger", label: "销售单明细账原件", category: "sales_ledger" },
  { value: "item_archive", label: "正品档案", category: "items_finished" },
  { value: "consumable_archive", label: "耗材档案", category: "items_consumable" },
  { value: "warehouse_archive", label: "仓库档案", category: "items_warehouses" },
  { value: "bank_receipt", label: "银行回单", category: "other" },
  { value: "tax_return", label: "税务回执", category: "other" },
  { value: "general", label: "其他原始凭证", category: "other" },
];
const traceKey = (r: ArchiveBatchItem) => "f" + r.file.id;
const fmt = (value: string) => {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "未获取" : d.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
};
const subCategoryLabel = (fileCategory: string) => {
  const type = fileCategory.replace(/^import_/, "");
  if (type === "item_archive") return "货品档案";
  if (type === "consumable_archive") return "耗材档案";
  if (type === "warehouse_archive") return "仓库档案";
  return uploadTypes.find(t => t.value === type)?.label ?? (type === "purchase_order_archive" ? "采购订单原件" : "其他原始凭证");
};
const pageSize = 50;
const currentYear = Number(new Intl.DateTimeFormat("en", {year:"numeric", timeZone:"Asia/Shanghai"}).format(new Date()));
const yearOptions = Array.from({length: Math.max(2027, currentYear + 1) - 2020 + 1}, (_, i) => ({value:Math.max(2027,currentYear+1)-i,label:String(Math.max(2027,currentYear+1)-i)+" 年"}));
const monthOptions = (year: number) => Array.from({length:12}, (_, i) => i+1).filter(m => year > 2026 || (year === 2026 && m >= 11)).map(m => ({value:year+"-"+String(m).padStart(2,"0"),label:m+" 月"}));
const periodLabel = (file: EvidenceFileItem, summary?: ArchiveBatchItem["original_summary"]) => {
  if (["item_archive","consumable_archive","warehouse_archive"].includes(file.file_category)) return "主数据";
  const code = file.period_code;
  const start = (file.period_start || summary?.date_start)?.slice(0,7);
  const end = (file.period_end || summary?.date_end)?.slice(0,7);
  const months = start && end ? (start === end ? start : start + " ～ " + end) : "";
  if (code === "INIT") return months ? months + " · 历史初始化" : "历史初始化";
  if (code === "MIXED") return (months || "跨期间") + " · 待核对";
  return code || (months ? months + " · 待核验" : "待核验");
};
const rangeLabel = (file?: EvidenceFileItem | null) => file?.period_start && file.period_end ? file.period_start + " ～ " + file.period_end : "未核实";
const numberText = (value: unknown) => typeof value === "number" && Number.isFinite(value)
  ? value.toLocaleString("zh-CN") : typeof value === "string" && /^\d+$/.test(value) ? value : "—";
export default function OriginalsArchitecturePage({ onNavigate, isOwner, roles = [], onNotify, initialSearch = "", legacyPath = "" }: { onNavigate: (path: string) => void; isOwner: boolean; roles?: string[]; onNotify?: (msg: string) => void; initialSearch?: string; legacyPath?: string }) {
  const params = new URLSearchParams(initialSearch);
  const requestedCategory = params.get("category") ?? legacyPath.split("/").pop() ?? "";
  const initialCategory = ["sale", "sales_outbound"].includes(requestedCategory) ? "sales_ledger" : requestedCategory;
  const initialYear = Number(params.get("year") || currentYear);
  const [detailBatchId, setDetailBatchId] = useState<number | null>(Number(params.get("batch")) || null);
  const canReview = isOwner || roles.some(r => ["owner", "finance_approver", "finance_clerk"].includes(r));
  const canProcess = canReview || roles.includes("ops_clerk");
  const [category, setCategory] = useState(categories.some(c => c.value === initialCategory) ? initialCategory : "bank");
  const [year, setYear] = useState(yearOptions.some(y => y.value === initialYear) ? initialYear : currentYear);
  const requestedPeriod = params.get("period") ?? "all";
  const [period, setPeriod] = useState(() =>
    (year === 2026 && requestedPeriod === "INIT") || ["MIXED", "UNVERIFIED"].includes(requestedPeriod)
      || monthOptions(year).some(m => m.value === requestedPeriod) ? requestedPeriod : "all");
  const [showUpload,setShowUpload] = useState(legacyPath !== "/evidence/files");
  const [expanded,setExpanded] = useState(true);
  const detailsRef = useRef<HTMLDivElement>(null);
  const [search, setSearch] = useState("");
  const [query,setQuery] = useState("");
  useEffect(() => {
    if (query === search) return;
    const timer = window.setTimeout(() => { setSearch(query); resetTrace(); }, 300);
    return () => window.clearTimeout(timer);
  }, [query, search]);
  const status = "all";
  const filters = {year, period, search, status};
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [rows, setRows] = useState<ArchiveBatchItem[]>([]);
  const [storageStatus, setStorageStatus] = useState<Record<string, boolean | null>>({});
  useEffect(() => {
    let ignore = false;
    setStorageStatus({});
    const ids = rows
      .filter(row => row.file.storage_backend === "r2").map(row => row.file.id);
    if (ids.length) {
      l1Api.evidenceStorageStatus(ids).then(status => {
        if (!ignore) setStorageStatus(status);
      }).catch(() => { /* Unreachable storage stays "待核验", never "已缺失". */ });
    }
    return () => { ignore = true; };
  }, [rows, page]);
  const [bizBatchByFile, setBizBatchByFile] = useState<Record<number, NonNullable<ArchiveBatchItem["batch"]>>>({});
  const [total, setTotal] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<EvidenceFileItem | null>(null);
  const [traceId, setTraceId] = useState<string | null>(null);
  const uploadLock = useRef(false);
  const uploadQueue = useRef<Array<{ file: File; kind: string }>>([]);
  const batchStats = useRef({ total: 0, done: 0, ok: 0, errors: [] as string[], lastNotice: "" });
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [uploadName, setUploadName] = useState("");
  const [uploadSuccess, setUploadSuccess] = useState(false);
  const [notice, setNotice] = useState("");
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [removeOpen, setRemoveOpen] = useState(false);
  const [removePlan, setRemovePlan] = useState<EvidenceRemovalPlan | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const [removeError, setRemoveError] = useState("");
  const [removeReason, setRemoveReason] = useState("");
  const [removeConfirm, setRemoveConfirm] = useState("");
  const selectedFileIds = [...new Set(rows.filter(r => selectedKeys.includes(traceKey(r))).map(r => r.file.id))];
  useEffect(() => { setSelectedKeys([]); }, [category, page, refresh, year, period, search, status]);
  const previewRemove = async (targetIds?: number[]) => {
    const ids = targetIds?.length ? [...new Set(targetIds)] : selectedFileIds;
    if (!isOwner || !ids.length) return;
    setRemoveOpen(true); setRemovePlan(null); setRemoveError(""); setRemoveReason(""); setRemoveConfirm(""); setRemoveBusy(true);
    try { setRemovePlan(await l1Api.previewEvidenceRemoval(ids)); }
    catch (e) { setRemoveError(e instanceof Error ? e.message : "预览失败"); }
    finally { setRemoveBusy(false); }
  };
  const confirmRemove = async () => {
    if (!removePlan?.can_remove || removeConfirm !== "确认删除" || !removeReason.trim() || removeBusy) return;
    setRemoveBusy(true); setRemoveError("");
    try {
      const result = await l1Api.executeEvidenceRemoval(removePlan, removeReason.trim(), removeConfirm);
      const bizSummary = businessImpactParts(result.business_impact).join("、");
      const warnCount = result.storage_delete_warnings?.length ?? 0;
      setUploadSuccess(warnCount === 0);
      setNotice(
        `已删除 ${result.removed_files} 份原件`
        + (bizSummary ? `（同步移除：${bizSummary}）` : "")
        + `，物理清理 R2/存储对象 ${result.deleted_storage_objects ?? 0} 个。`
      );
      if (warnCount > 0 && result.storage_delete_warnings) {
        setUploadName("部分存储对象未能物理删除");
        setUploadError(result.storage_delete_warnings.join("；"));
      }
      setRemoveOpen(false); setRemovePlan(null); setSelectedKeys([]); setTraceId(null); setSelected(null); setPage(1); setRefresh(v => v + 1);
    } catch (e) { setRemoveError(e instanceof Error ? e.message : "删除失败"); setRemovePlan(null); }
    finally { setRemoveBusy(false); }
  };
  useEffect(() => {
    let ignore = false;
    setBusy(true); setError(""); setRows([]); setTotal(0);
    l1Api.archiveBatches(category, (page - 1) * pageSize, pageSize,
      category.startsWith("items_") ? undefined : filters, false, false, true).then(result => {
      if (ignore) return;
      const items = result.items;
      const bizMap: Record<number, NonNullable<ArchiveBatchItem["batch"]>> = {};
      for (const item of items) {
        const b = item.batch;
        if (!b || b.batch_type === "archive_raw") continue;
        const prev = bizMap[item.file.id];
        if (!prev || (prev.status === "rejected" && b.status !== "rejected") || (prev.status === b.status && b.id > prev.id) || (prev.status !== "rejected" && b.status !== "rejected" && b.id > prev.id)) {
          bizMap[item.file.id] = b;
        }
      }
      const files = originalsOnly(items);
      setBizBatchByFile(bizMap);
      setRows(files);
      setTotal(result.total);
    }).catch(e => { if (!ignore) setError(e instanceof Error ? e.message : "读取归档批次失败"); })
      .finally(() => { if (!ignore) setBusy(false); });
    return () => { ignore = true; };
  }, [category, page, refresh, year, period, search, status]);
  const resetTrace = () => { setPage(1); setTraceId(null);  setSelectedKeys([]); };
  const choose = (value: string) => {
    detailsRef.current?.scrollTo({top:0});
    setCategory(value); setQuery(""); setSearch(""); setNotice(""); setUploadError(""); resetTrace();
  };
  const selectCell = (month: string, type: string) => {
    choose(type);
    setPeriod(month);
    setShowUpload(false);
  };
  const changeYear = (value: number) => { setYear(value); setPeriod("all"); resetTrace(); };
  const trace = rows.find(r => traceKey(r) === traceId);
  const activeFile = trace?.file;
  const dateRange = trace?.original_summary?.date_start && trace?.original_summary?.date_end
    ? trace.original_summary.date_start + " ～ " + trace.original_summary.date_end : rangeLabel(activeFile);
  const importSingleFile = async (file: File, kind = "auto", isBatch = false) => {
    // Sales detail ledgers are recognized by their contents and may span multiple
    // periods. Keep them on the raw archive path even if dropped on another tab.
    const uploadKind = kind === "sales_ledger" || /销售单明细账.*\.xlsx$/i.test(file.name)
      ? "sales_ledger" : kind;
    if (uploadKind === "item_archive" || uploadKind === "consumable_archive") {
      const fileType = uploadKind === "consumable_archive" ? "consumable" : "finished";
      const api = await import("../../shared/api/coffee");
      try {
        const entities = await l1Api.entities();
        if (!entities.length) throw new Error("请先在系统主数据中设置经营主体");
        const uoms = await l1Api.uoms();
        const result = await api.coffeeApi.importItems(file, entities[0].id, fileType, uoms.find(u => u.code === "pcs")?.code ?? uoms[0]?.code ?? "pcs", true);
        if (!isBatch) {
          setUploadSuccess(true); setCategory(category); setPeriod("all"); setShowUpload(false);
          setNotice(`已导入${fileType === "consumable" ? "耗材" : "正品"}档案 ${result.imported} 条，重复 ${result.counts.duplicate} 条`);
          setRefresh(v => v + 1);
        }
        return { ok: true, notice: `已导入${fileType === "consumable" ? "耗材" : "正品"}档案 ${result.imported} 条，重复 ${result.counts.duplicate} 条` };
      } catch (e) {
        const msg = e instanceof Error ? e.message : "档案导入失败";
        if (!isBatch) setUploadError(msg);
        return { ok: false, error: `${file.name}：${msg}` };
      }
    }
    const autoDetectedTypes = ["auto","bank_statement","invoice_input","invoice_output","sales_ledger"];
    const isPurchaseAuto = ["purchase_inbound_finished","purchase_inbound_consumable"].includes(uploadKind);
    const manual = !autoDetectedTypes.includes(uploadKind) && !isPurchaseAuto;
    if (manual && !(period === "INIT" || /^\d{4}-\d{2}$/.test(period))) {
      const msg = "请在文件清单中选择归档月份或历史初始化";
      if (!isBatch) { setUploadName(file.name); setUploadError(msg); }
      return { ok: false, error: `${file.name}：${msg}` };
    }
    try {
      const periodCode = autoDetectedTypes.includes(uploadKind) || isPurchaseAuto ? undefined
        : period === "INIT" || /^\d{4}-\d{2}$/.test(period) ? period : undefined;
      const uploadCategoryArg = uploadKind === "auto" ? "auto" : autoDetectedTypes.includes(uploadKind) ? "auto:" + uploadKind : uploadKind;
      const result = await l1Api.uploadEvidence(file, uploadCategoryArg, isPurchaseAuto, true, periodCode);
      const original = result.file;
      const normalizedKind = original.file_category.replace(/^import_/, "");
      if (["sales_ledger", "bank_statement", "invoice_input", "invoice_output", "purchase_inbound_finished", "purchase_inbound_consumable"].includes(normalizedKind)
          && (!result.auto_processed_batch || result.auto_processed_batch.batch_type === "archive_raw")) {
        result.archive_parse_error ||= "未生成业务批次，请查看处理状态。";
      }
      const actual = uploadTypes.find(t => t.value === normalizedKind)
        ?? (normalizedKind === "purchase_order_archive" ? uploadTypes.find(t => t.value === "purchase_inbound_finished") : undefined);
      const actualPeriod = original.period_code;
      if (!isBatch) {
        setCategory(actual?.category ?? "other");
        setYear(actualPeriod === "INIT" ? 2026 : actualPeriod && /^\d{4}-\d{2}$/.test(actualPeriod) ? Number(actualPeriod.slice(0,4)) : currentYear);
        setPeriod(actualPeriod === "INIT" || actualPeriod === "MIXED" || (actualPeriod && /^\d{4}-\d{2}$/.test(actualPeriod)) ? actualPeriod : "UNVERIFIED");
        setShowUpload(false); setQuery(""); setSearch(""); setPage(1); setTraceId(null);
        setRefresh(v => v + 1);
      }
      if (original.storage_backend !== "r2") {
        const msg = "发现历史重复记录，实际归档位置为 " + original.storage_backend + "，需核实迁移。";
        if (!isBatch) setUploadError(msg);
        return { ok: false, error: `${file.name}：${msg}` };
      }
      if (result.archive_parse_error) {
        const msg = "原件已经保存到 R2，不需要重新上传。" + result.archive_parse_error;
        if (!isBatch) setUploadError(msg);
        return { ok: false, error: `${file.name}：${msg}` };
      }
      const batch = result.auto_processed_batch;
      const statusSuffix = batch && batch.batch_type !== "archive_raw"
        ? (batch.status === "posted"
          ? "，" + postedSummary(batch)
          : batch.status === "dedup_archived"
            ? "，已自动全量去重归档"
            : "，已自动校验（含异常或预警，可点文件名查看详情）")
        : batch?.batch_type === "archive_raw" ? "，已解析 " + batch.total_rows + " 行" : "";
      const singleNotice = (result.deduplicated ? "文件已存在，未重复归档" : "导入成功") + " · " + original.original_filename + " · " +
        (actual?.label ?? original.file_category) + " · " + periodLabel(original) + " · " + rangeLabel(original) +
        " · " + numberText(original.period_rows) + " 行（R2 原件归档）" + statusSuffix;
      if (!isBatch) {
        setUploadSuccess(true);
        setNotice(singleNotice);
      }
      return { ok: true, notice: singleNotice };
    } catch (e) {
      const msg = e instanceof Error ? e.message : "导入失败";
      if (!isBatch) setUploadError(msg);
      return { ok: false, error: `${file.name}：${msg}` };
    }
  };
  const enqueueUpload = async (file: File, kind = "auto") => {
    if (isSharedQueueAvailable()) {
      if (kind === "bank_statement" || kind === "sales_ledger") {
        try {
          await submitImportFiles(kind, [file]);
          setNotice("后台已接收 " + file.name + "，可在顶部导入状态查看结果");
          setUploadError("");
        } catch (e) {
          setUploadName(file.name);
          setUploadError(e instanceof Error ? e.message : "后台接收失败");
        }
        return;
      }
      if (kind !== "item_archive" && kind !== "consumable_archive" && kind !== "warehouse_archive") {
        const automatic = ["auto", "invoice_input", "invoice_output"].includes(kind);
        const purchase = ["purchase_inbound_finished", "purchase_inbound_consumable"].includes(kind);
        if (!automatic && !purchase && !(period === "INIT" || /^\d{4}-\d{2}$/.test(period))) {
          setUploadName(file.name);
          setUploadError("请先选择归档月份或历史初始化");
          return;
        }
        const categoryArg = kind === "auto" ? "auto" : automatic ? "auto:" + kind : kind;
        try {
          await submitStructuredImport("original", [file], {
            file_category: categoryArg,
            auto_process: purchase,
            period_code: automatic || purchase ? undefined : period,
          });
          setNotice("后台已接收 " + file.name + "，可在顶部查看处理结果");
          setUploadError("");
        } catch (e) {
          setUploadName(file.name);
          setUploadError(e instanceof Error ? e.message : "后台接收失败");
        }
        return;
      }
    }
    uploadQueue.current.push({ file, kind });
    batchStats.current.total += 1;
    if (uploadLock.current) return;
    uploadLock.current = true;
    setUploading(true); setUploadError(""); setNotice(""); setUploadSuccess(false);
    // Let synchronous Ant Design beforeUpload calls finish queuing the dropped batch.
    await Promise.resolve();
    try {
      while (uploadQueue.current.length > 0) {
        const next = uploadQueue.current.shift()!;
        const isBatch = batchStats.current.total > 1;
        batchStats.current.done += 1;
        setUploadName(isBatch ? `正在上传 (${batchStats.current.done}/${batchStats.current.total})：${next.file.name}` : next.file.name);
        const res = await importSingleFile(next.file, next.kind, isBatch);
        if (res.ok) {
          batchStats.current.ok += 1;
          batchStats.current.lastNotice = res.notice ?? "";
        } else if (res.error) {
          batchStats.current.errors.push(res.error);
        }
      }
      if (batchStats.current.total > 1) {
        const { total: totalCount, ok, errors: errs } = batchStats.current;
        setShowUpload(false); setPeriod("all"); setQuery(""); setSearch(""); setPage(1); setTraceId(null);
        setRefresh(v => v + 1);
        setUploadSuccess(errs.length === 0);
        setNotice(`批量上传完成：共 ${totalCount} 份，成功 ${ok} 份${errs.length ? `，失败 ${errs.length} 份` : ""}`);
        if (errs.length) {
          setUploadName(`有 ${errs.length} 份文件处理失败`);
          setUploadError(errs.join("；"));
        }
      }
    } finally {
      batchStats.current = { total: 0, done: 0, ok: 0, errors: [], lastNotice: "" };
      uploadLock.current = false;
      setUploading(false);
    }
  };
  const [resuming, setResuming] = useState<number | null>(null);
  const resume = async (file: EvidenceFileItem, kind: "sales_ledger" | "bank_statement") => {
    setResuming(file.id); setUploadName(file.original_filename); setUploadError(""); setNotice("");
    try {
      const batch = await l1Api.processEvidenceFile(file.id, kind);
      setUploadSuccess(batch.status === "posted" || batch.status === "dedup_archived");
      setNotice(file.original_filename + " · " + (batch.status === "posted" ? postedSummary(batch) :
        batch.status === "dedup_archived" ? "已去重" : "请查看批次明细并核对预警或错误"));
    } catch (e) { setUploadError(e instanceof Error ? e.message : "业务入库失败"); }
    finally { setResuming(null); setRefresh(n => n + 1); }
  };
  const categoryUploadTypes = uploadTypes.filter(t => t.category === category);
  const isItemCategory = category.startsWith("items_");
  const categoryName = categories.find(c => c.value === category)?.label;
  const showTrace = (row: ArchiveBatchItem) => setTraceId(traceKey(row));
  const recordCount = (row: ArchiveBatchItem) =>
    row.original_summary?.record_count ?? row.file.period_rows ?? row.batch?.total_rows;
  const selectedPeriod = activeFile ? periodLabel(activeFile, trace?.original_summary) : "";
  return <div className="archive-library">
    <section className="library-top" aria-label="年度总览">
    <header className="library-center-header">
      <h1 className="wos-page-title">原始凭证中心</h1>
      <Space wrap size={6}>
        {expanded && year >= 2026 ? categories.filter(c=>c.value.startsWith("items_")).map(c=>
          <Button key={c.value} type={category===c.value?"primary":"default"} onClick={()=>selectCell("all",c.value)}>{c.label}</Button>
        ) : <Select aria-label="凭证分类" value={category} options={categories} style={{width:180}} onChange={v=>selectCell("all",v)} />}
        <Select aria-label="业务年度" value={year} options={yearOptions} onChange={changeYear} style={{width:116}} />
      {year >= 2026 && <Button icon={expanded ? <UpOutlined/> : <DownOutlined/>}
          onClick={() => setExpanded(v=>!v)}>{expanded ? "收起总览" : "展开总览"}</Button>}
        <Button icon={<ReloadOutlined />} loading={busy} onClick={()=>setRefresh(v=>v+1)}>刷新</Button>
      </Space>
    </header>
    {expanded && year >= 2026 && <MonthlyEvidenceOverview key={year} year={year} period={period} category={category}
      refresh={refresh} onRefresh={()=>setRefresh(v=>v+1)} onSelect={selectCell} />}
    </section>
    <section className="library-panel library-list" aria-label="凭证明细">
      <div className="library-bottom-scroll" ref={detailsRef}>
    {notice && <Alert type={uploadSuccess ? "success" : "info"} showIcon closable onClose={() => setNotice("")} message={notice} />}
    {uploadError && <Alert type="error" showIcon closable onClose={() => setUploadError("")} message={uploadName} description={uploadError} />}
        <header className="library-toolbar">
          <div className="library-heading"><h2>{categoryName}</h2><span>{busy ? "读取中…" : total+" 份文件"}</span></div>
          <div className="library-filters">
            {!isItemCategory && <>
              <Select aria-label="期间" value={period} style={{width:146}} popupMatchSelectWidth={240}
                onChange={v => {setPeriod(v);resetTrace();}} options={[
                  {value:"all",label:"全部期间"}, ...(year===2026 ? [{value:"INIT",label:"历史初始化"}] : []),
                  ...monthOptions(year), {value:"MIXED",label:"跨期间"}, {value:"UNVERIFIED",label:"期间待核验"}]} />
              <Input prefix={<SearchOutlined />} allowClear aria-label="搜索文件名" placeholder="搜索文件名" maxLength={160}
                value={query} onChange={e => setQuery(e.target.value)} className="library-search" />
            </>}
        <Button type={showUpload?"default":"primary"} icon={<CloudUploadOutlined/>} aria-expanded={showUpload}
          onClick={()=>{setShowUpload(v=>!v);detailsRef.current?.scrollTo({top:0});}}>{showUpload?"收起上传":"上传"+categoryName}</Button>
          </div>
        </header>
      {showUpload && <section className="library-upload">
        {isItemCategory ? <Space wrap>
          <Button type="primary" onClick={()=>onNavigate(category==="items_warehouses"?"/coffee/warehouses?import=warehouse":category==="items_finished"?"/coffee/items?import=goods":"/coffee/items?import=consumable")}>导入{category==="items_warehouses"?"仓库":category==="items_finished"?"正品":"耗材"}</Button>
        </Space> : <div className={categoryUploadTypes.length>1?"library-multiple":"library-single"}>
          {categoryUploadTypes.map(t=><Upload.Dragger key={t.value} multiple disabled={uploading} showUploadList={false}
            beforeUpload={file=>{void enqueueUpload(file,t.value);return Upload.LIST_IGNORE;}}>
            <div className="library-drop">
              <span className="library-cloud"><CloudUploadOutlined /></span>
              <div><strong>{uploading?(uploadName || "正在上传并核验…"):categoryUploadTypes.length>1?t.label:"拖放文件到这里（支持一次多选）"}</strong>
                <small>{["bank_statement","sales_ledger","invoice_input","invoice_output"].includes(t.value)?"自动识别类型及归属期间":["purchase_inbound_finished","purchase_inbound_consumable"].includes(t.value)?"原件先归档；收货仓唯一匹配才自动入库":"按所选期间归档"}</small>
              </div>
              <span className="library-choose">选择文件</span>
            </div>
          </Upload.Dragger>)}
        </div>}
      </section>}
        {isOwner && selectedFileIds.length > 0 && <div className="library-selection">
          <span>已选择 {selectedFileIds.length} 份文件</span>
          <Button size="small" onClick={() => setSelectedKeys([])}>取消选择</Button>
          <Button danger size="small" disabled={selectedFileIds.length > 20 || busy} onClick={() => void previewRemove()}>批量删除所选</Button>
        </div>}
        {error && <Alert type="error" showIcon message={error} />}
        <Table<ArchiveBatchItem> className="library-table" tableLayout="fixed" size="small" loading={busy} rowKey={traceKey} dataSource={rows}
          rowSelection={isOwner ? { columnWidth:44, selectedRowKeys:selectedKeys, onChange:keys=>setSelectedKeys(keys.map(String)),
            getCheckboxProps:r=>({disabled:r.file.file_category === "conference_contract"}) } : undefined}
          scroll={{x:1100}} pagination={{current:page,total,pageSize,hideOnSinglePage:true,showSizeChanger:false,onChange:v=>{setPage(v);setTraceId(null);detailsRef.current?.scrollTo({top:0});}}}
          locale={{emptyText:error ? "读取失败" : search ? "没有匹配的文件" : "暂无归档文件"}}
          onRow={r=>({onDoubleClick:()=>setSelected(r.file)})}
          columns={[
            {title:"原始文件",render:(_,r)=><div className="library-file">
              <FileGlyph name={r.file.original_filename} />
              <button className="library-name" title={r.file.original_filename+" · 查看详情"} onClick={()=>showTrace(r)}>{r.file.original_filename}</button>
          {(category==="other" || isItemCategory) && <span className="library-subtype">{subCategoryLabel(r.file.file_category)}</span>}
            </div>},
            {title:"归属期间",width:"21%",render:(_,r)=><span className={r.file.period_code==="MIXED" || r.file.period_source==="declared_only" ? "library-warning":""}>
              {periodLabel(r.file,r.original_summary)}{r.file.period_source==="declared_only" && " · 日期未核实"}
            </span>},
            {title:"记录数",width:"8%",align:"right",render:(_,r)=><strong>{numberText(recordCount(r))}</strong>},
            {title:"原始存放",width:"9%",align:"center",render:(_,r)=>r.file.storage_backend==="r2"
              ? (storageStatus[r.file.id]===false
                  ? <Tag color="red" style={{marginInlineEnd:0}}>R2 已缺失</Tag>
                  : storageStatus[r.file.id]===true
                    ? <span className="library-storage"><CheckCircleFilled/> R2 实存</span>
                    : <span className="library-warning">R2 待核验</span>)
              : <span className="library-warning">{r.file.storage_backend||"未识别"}</span>},
            {title:"处理状态",width:126,align:"center",render:(_,r)=>{
              const b = bizBatchByFile[r.file.id] ?? (r.batch && r.batch.batch_type !== "archive_raw" ? r.batch : null);
              const kind = r.file.file_category.replace(/^import_/, "");
              if ((kind === "sales_ledger" || kind === "bank_statement") && r.file.storage_backend === "r2"
                  && ((!b && r.batch?.batch_type === "archive_raw") || (b && ["confirmed","mapped","uploaded"].includes(b.status)))) {
                return <Space size={2}><Tag color="orange" style={{marginInlineEnd:0}}>待入库</Tag>
                  {canProcess && <Button size="small" type="link" loading={resuming === r.file.id} disabled={resuming !== null && resuming !== r.file.id}
                    onClick={e=>{e.stopPropagation(); void resume(r.file,kind);}}>重试</Button>}</Space>;
              }
              if (!b) return <Tag style={{marginInlineEnd:0}}>{r.batch?.batch_type === "archive_raw" ? "原始行已解析" : "已归档"}</Tag>;
              const canOpen = !b.batch_type.startsWith("invoice_register_");
              let color = "default";
              let text: string = b.status;
              if (b.status === "posted") { color = "green"; text = "已入库"; }
              else if (b.status === "dedup_archived") { color = "cyan"; text = "全量去重"; }
              else if (b.status === "rejected") { color = "red"; text = "已驳回"; }
              else if (b.error_rows > 0) { color = "red"; text = `异常 (${b.error_rows})`; }
              else if (b.status === "validated" || b.status === "confirmed") { color = "orange"; text = "待核对"; }
              else if (b.status === "uploaded" || b.status === "mapped") { color = "blue"; text = "处理中"; }
              const tag = <Tag color={color} style={{marginInlineEnd:0,cursor:canOpen?"pointer":"default"}} onClick={canOpen ? (e)=>{e.stopPropagation();setDetailBatchId(b.id);} : undefined}>{text}</Tag>;
              return canOpen ? <Tooltip title={b.status === "posted" ? postedSummary(b) + " · 点击查看批次明细" : "点击查看批次明细"}>{tag}</Tooltip> : tag;
            }},
            {title:"导入时间（北京）",width:168,render:(_,r)=>fmt(r.file.created_at)},
            {title:"操作",width:128,align:"center",render:(_,r)=><Space size={4}>
              <Tooltip title="预览原件"><Button className="library-icon" type="text" aria-label="预览原件" icon={<EyeOutlined/>} onClick={()=>setSelected(r.file)}/></Tooltip>
              <Tooltip title="下载原件"><Button className="library-icon" type="text" aria-label="下载原件" icon={<DownloadOutlined/>}
                href={"/api/v1/evidence/files/"+r.file.id+"/download"} target="_blank" rel="noreferrer"/></Tooltip>
              {isOwner && <Tooltip title={r.file.file_category === "conference_contract" ? "会议合同附件请从合同页处理" : "删除原件及关联业务数据"}>
                <Button className="library-icon" type="text" danger aria-label="删除原件" icon={<DeleteOutlined/>}
                  disabled={r.file.file_category === "conference_contract" || busy}
                  onClick={e => { e.stopPropagation(); void previewRemove([r.file.id]); }}/>
              </Tooltip>}
            </Space>},
          ]}/>
      </div>
    </section>
    <Modal open={!!activeFile} title="文件详情" footer={null} width={460} onCancel={()=>setTraceId(null)}>
      {activeFile && <div className="library-detail">
        <div className="library-file"><FileGlyph name={activeFile.original_filename}/><strong>{activeFile.original_filename}</strong></div>
        <dl>
          <dt>归属期间</dt><dd>{selectedPeriod}</dd>
          {!category.startsWith("items_") && <><dt>原始日期</dt><dd>{dateRange}</dd></>}
          <dt>记录数</dt><dd>{trace && numberText(recordCount(trace))}</dd>
          <dt>文件大小</dt><dd>{fileSize(activeFile.byte_size)}</dd>
          <dt>导入时间</dt><dd>{fmt(activeFile.created_at)}</dd>
          <dt>SHA-256</dt><dd><Text copyable={{text:activeFile.sha256}} title={activeFile.sha256} code>{activeFile.sha256.slice(0,8)}…{activeFile.sha256.slice(-6)}</Text></dd>
        </dl>
        <div className="library-actions">
          <Button type="primary" icon={<EyeOutlined/>} onClick={()=>{setTraceId(null);setSelected(activeFile);}}>预览原件</Button>
          {(() => {
            const biz = activeFile ? (bizBatchByFile[activeFile.id] ?? (trace?.batch && trace.batch.batch_type !== "archive_raw" ? trace.batch : null)) : null;
            return biz && !biz.batch_type.startsWith("invoice_register_") ? (
              <Button onClick={() => { setTraceId(null); setDetailBatchId(biz.id); }}>批次明细</Button>
            ) : null;
          })()}
          <Button icon={<DownloadOutlined/>} href={"/api/v1/evidence/files/"+activeFile.id+"/download"} target="_blank" rel="noreferrer">下载</Button>
          {isOwner && activeFile.file_category !== "conference_contract" && (
            <Button danger icon={<DeleteOutlined/>} onClick={() => { const id = activeFile.id; setTraceId(null); void previewRemove([id]); }}>删除</Button>
          )}
        </div>
      </div>}
    </Modal>
    <Modal open={removeOpen} title="删除原始凭证及关联业务数据 · 影响预览" width={660}
      onCancel={() => { if (!removeBusy) setRemoveOpen(false); }} onOk={() => void confirmRemove()}
      okText="确认删除" confirmLoading={removeBusy} okButtonProps={{ danger: true, disabled: !removePlan?.can_remove || !removeReason.trim() || removeConfirm !== "确认删除" }}
      cancelButtonProps={{ disabled: removeBusy }} maskClosable={!removeBusy} closable={!removeBusy}>
      <Space direction="vertical" size={10} style={{width:"100%"}}>
        <Alert type="warning" showIcon message="确认删除后，将同步移除下方列出的未关联业务数据，并物理删除 R2/存储中的原件文件，操作不可恢复。若已产生出库、财务凭证、认领或已结账，系统会自动拦截保护。" />
        {removeBusy && !removePlan && <Text>正在检查影响范围…</Text>}
        {removeError && <Alert type="error" showIcon message={removeError} />}
        {removePlan && (() => {
          const bizParts = businessImpactParts(removePlan.business_impact);
          return <>
            <Text strong>文件 {removePlan.files.length} 份 · 批次 {removePlan.batch_count} · 原始行 {removePlan.raw_rows} · 加工行 {removePlan.staged_rows}</Text>
            <Text type="secondary">同步删除业务数据：{bizParts.length ? bizParts.join("、") : "无关联业务数据（仅删除原件与导入记录）"}</Text>
            <div style={{maxHeight:160,overflow:"auto"}}>{removePlan.files.map(f => <div key={f.id}>#{f.id} · {f.filename}（{f.batch_count} 个批次 · {f.storage_backend.toUpperCase()}）</div>)}</div>
            {!removePlan.can_remove ? <Alert type="error" showIcon message="禁止删除：存在未解决影响" description={<div>{removePlan.blockers.map(b => <div key={b}>{b}</div>)}</div>} />
            : <><Alert type="success" showIcon message="影响检查通过，允许物理删除原件并回滚业务数据" />
              <Input.TextArea value={removeReason} onChange={e => setRemoveReason(e.target.value)} placeholder="删除原因（必填）" maxLength={500} rows={2} disabled={removeBusy}/>
              <Input value={removeConfirm} onChange={e => setRemoveConfirm(e.target.value)} placeholder="输入：确认删除" disabled={removeBusy}/></>}
          </>;
        })()}
      </Space>
    </Modal>
    <OriginalFileModal file={selected} onClose={() => setSelected(null)} />
    <Drawer open={!!detailBatchId} width="min(1120px, 96vw)" title="批次明细" onClose={() => setDetailBatchId(null)}>
      {detailBatchId && (
        <BatchDetail
          key={detailBatchId}
          id={detailBatchId}
          canReview={canReview}
          canProcess={canProcess}
          onNotify={msg => { onNotify?.(msg); setNotice(msg); }}
          onChange={() => setRefresh(v => v + 1)}
        />
      )}
    </Drawer>
  </div>;
}
