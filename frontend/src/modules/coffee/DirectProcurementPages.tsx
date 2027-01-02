import { isSharedQueueAvailable, submitStructuredImport } from "../../app/InvoiceTasks";
import { ConfigurableTable } from "../../shared/components/ConfigurableTable";
import { useTabActive } from "../../shared/components/TabActivity";
import type { ColumnsType } from "antd/es/table";
import PurchaseInvoiceClaimModal from "./PurchaseInvoiceClaimModal";
import { BalanceStatusBadge } from "../../shared/components/BalanceStatusBadge";
import { centsOf } from "./purchaseInvoiceAllocation";
import { formatCents, sumCents } from "../../shared/utils/money";
import { downloadCsv } from "../../shared/utils/csv";
import { receivingId } from "./logicalWarehouse";
import {
  defaultSelectedInvoiceLinkIds,
  getReversibleInvoiceLinks,
  getReverseActionAvailability,
  summarizeInvoiceReleaseResults,
  type InvoiceReleaseFailure,
  type ReceiptReverseMode,
} from "./receiptReverseChoice";
import { FileDropZone, FileUploadButton } from "../../shared/components/FileUpload";
import {
  Alert,
  Button,
  Checkbox,
  DatePicker,
  Descriptions,
  Dropdown,
  Empty,
  Input,
  Modal,
  Pagination,
  Popconfirm,
  Radio,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Tooltip,
} from "antd";
import { ContainerOutlined, DownOutlined, HistoryOutlined, PlusOutlined, ReloadOutlined, UploadOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { COFFEE_INVOICE_LINKS_CHANGED, notifyIfSessionExpired } from "../../shared/api/client";
import { l1Api, type EntityItem, type PartyItem, type UserProfile } from "../../shared/api/l1";
import { useLockedTableHeight } from "../../shared/hooks/useLockedTableHeight";
import {
  coffeeApi,
  coffeeReceiptApi,
  importErpGoodsReceipts,
  type CoffeeItemDTO,
  type DirectGoodsReceiptDTO,
  type DirectGoodsReceiptLineDTO,
  type DirectGoodsReceiptListDTO,
  type DirectReceiptPackagingDTO,
  type DirectReceiptPackagingRequirementDTO,
  type ErpReceiptImportResultDTO,
  type FinanceCandidateDTO,
  type FinanceCheckSummaryDTO,
  type FinanceLinkRecordDTO,
  type FinanceReconciliationDetailDTO,
  type InventoryBalanceRowDTO,
  type InventoryIssueDTO,
  type InventoryMovementDTO,
  type PlatformOptionDTO,
  type PurchaseSourceDTO,
  type StockSummaryRowDTO,
  type WarehouseDTO,
} from "../../shared/api/coffee";
import {
  QuickStocktakeModal,
  StocktakeHistoryModal,
  type SingleStocktakeTarget,
} from "./StocktakePage";

const writeRoles = ["owner", "finance_approver", "finance_clerk", "ops_clerk"];
const financeWriteRoles = ["owner", "finance_approver", "finance_clerk"];

const invTypeLabel: Record<string, { text: string; color: string }> = {
  finished: { text: "正品", color: "blue" },
  consumable: { text: "耗材", color: "green" },
};

const receiptStatusLabel: Record<string, { text: string; color: string }> = {
  draft: { text: "草稿", color: "default" },
  posted: { text: "已入库", color: "green" },
  reversed: { text: "已冲销", color: "red" },
};

const finOverallLabel: Record<string, { text: string; color: string }> = {
  completed: { text: "已完成", color: "green" },
  partial: { text: "部分关联", color: "orange" },
  incomplete: { text: "未完成", color: "red" },
};

const paymentDiagnosisMeta: Record<string, { text: string; color: string }> = {
  bank_paid: { text: "公户已付", color: "green" },
  personal_reimbursed: { text: "个人已报销", color: "green" },
  pending_confirm: { text: "付款待确认", color: "gold" },
  missing_bank_statement: { text: "缺当月流水", color: "red" },
  possible_combined_payment: { text: "疑似合并付款", color: "purple" },
  suspected_personal_advance: { text: "疑似个人垫付", color: "orange" },
  unpaid_or_pending: { text: "待核对付款", color: "default" },
};

function describeFinanceMissing(fs: FinanceCheckSummaryDTO): string[] {
  const missing: string[] = [];
  if (fs.invoice_status === "unobtained") missing.push("缺发票");
  else if (fs.invoice_status === "partial") missing.push("发票不全");
  else if (fs.invoice_status === "amount_mismatch") missing.push("发票金额异常");
  else if (fs.invoice_status === "pending_confirm") missing.push("发票待确认");

  if (fs.payment_status === "partial") {
    missing.push("部分付款/报销");
  } else if (fs.payment_status === "unpaid" || fs.payment_status === "unlinked") {
    if (fs.payment_diagnosis === "missing_bank_statement") missing.push("缺当月流水");
    else if (fs.payment_diagnosis === "possible_combined_payment") missing.push("疑似合并付款");
    else if (fs.payment_diagnosis === "suspected_personal_advance") missing.push("疑似个人垫付");
    else if (fs.payment_diagnosis === "pending_confirm") missing.push("付款待确认");
    else if (fs.personal_payment_status === "not_required") missing.push("待关联公户付款");
    else if (fs.expense_status === "approved") missing.push("报销待打款");
    else if (fs.expense_status === "in_review") missing.push("报销审核中");
    else if (fs.expense_status === "unsubmitted") missing.push("报销未提交");
    else missing.push("待核对付款");
  }

  if (fs.pending_confirm_count > 0) missing.push(`待确认 ${fs.pending_confirm_count} 项`);
  return missing;
}

function renderFinanceStatusTag(fs?: FinanceCheckSummaryDTO | null) {
  if (!fs) return <Tag color="red">缺发票 · 待核对付款</Tag>;
  const detailTip = [
    `发票：${invStatusText[fs.invoice_status] ?? fs.invoice_status}`,
    `付款：${payStatusText[fs.payment_status] ?? fs.payment_status}`,
    `垫付：${paStatusText[fs.personal_advance_status] ?? fs.personal_advance_status}`,
    `报销：${expStatusText[fs.expense_status] ?? fs.expense_status}`,
    ...(fs.payment_diagnosis_note ? [`诊断：${fs.payment_diagnosis_note}`] : []),
  ].join(" ｜ ");
  if (fs.overall_status === "completed") {
    return <Tooltip title={detailTip}><Tag color="green">已完成</Tag></Tooltip>;
  }
  const missing = describeFinanceMissing(fs);
  const fallback = finOverallLabel[fs.overall_status] ?? { text: fs.overall_status, color: "default" };
  const color = fs.overall_status === "incomplete" ? "red" : "orange";
  return (
    <Tooltip title={detailTip}>
      <Tag color={color}>{missing.length > 0 ? missing.join(" · ") : fallback.text}</Tag>
    </Tooltip>
  );
}

const paStatusText: Record<string, string> = {
  unlinked: "未关联",
  pending_confirm: "待人工确认",
  linked: "已关联",
};
const expStatusText: Record<string, string> = {
  unsubmitted: "未提交",
  in_review: "审核中",
  approved: "已批准",
  paid: "已付款",
  unlinked: "未关联",
};
const invStatusText: Record<string, string> = {
  unobtained: "未到票",
  partial: "部分到票",
  linked: "已到票",
  amount_mismatch: "金额异常",
  pending_confirm: "待人工确认",
};
const payStatusText: Record<string, string> = {
  unpaid: "未付款",
  partial: "部分付款",
  paid: "已付款",
  unlinked: "未关联",
};
const personalPayStatusLabel: Record<string, { text: string; color: string }> = {
  paid: { text: "已付个人", color: "green" },
  partial: { text: "部分支付", color: "orange" },
  unpaid: { text: "缺支付到个人", color: "red" },
  not_required: { text: "不适用", color: "default" },
  unknown: { text: "待核实付款人或金额", color: "orange" },
};
const linkKindLabel: Record<string, string> = {
  personal_advance: "个人垫付",
  operating_expense: "报销/费用",
  invoice: "取得发票",
  bank_tx: "实际付款流水",
};
const movementTypeText: Record<string, string> = {
  purchase_in: "采购入库",
  outbound: "出库",
  packaging_use: "包装领用",
  stocktake_gain: "盘盈",
  stocktake_loss: "盘亏",
  transfer_in: "调拨入库",
  transfer_out: "调拨出库",
  adjustment: "库存调整",
  reversal: "入库冲销",
};
const inventoryUnitNames: Record<string, string> = {
  ea: "个", box: "盒", pcs: "只", pc: "件", piece: "件", kg: "千克", g: "克",
  bag: "袋", pack: "包", bottle: "瓶", can: "罐", set: "套", unit: "件",
  carton: "箱", l: "升", ml: "毫升", roll: "卷", pair: "双",
};
const displayInventoryUnit = (code: string, uomNames?: Record<string, string>) => {
  const key = (code || "").toLowerCase();
  return uomNames?.[key] ?? inventoryUnitNames[key] ?? code;
};
const sumInventoryQty = (rows: InventoryBalanceRowDTO[], key: "in_qty" | "out_qty" | "on_hand_qty" | "safety_stock_qty") => {
  const total = rows.reduce((acc, r) => acc + (Number(r[key]) || 0), 0);
  return Number.isInteger(total) ? String(total) : total.toFixed(2);
};

function receiptConfirmationText(receipts: DirectGoodsReceiptDTO[], batch = false): string {
  const types = new Set(receipts.flatMap(receipt => receipt.lines.map(line => line.inventory_type)));
  const hasFinished = types.has("finished");
  const hasConsumable = types.has("consumable");
  const action = hasFinished && hasConsumable
    ? "按实收数量增加正品和耗材库存；正品如配置包装配方，将按配方扣减对应耗材。"
    : hasFinished
      ? "按实收数量增加正品库存；如配置包装配方，将按配方扣减对应耗材。"
      : hasConsumable
        ? "按实收数量增加耗材库存。"
        : "按实收数量增加库存。";
  return batch ? `${action}批量操作逐张处理，部分单据可能因校验失败未入库。` : action;
}

const issueReasonText: Record<string, string> = {
  sale: "销售",
  internal_use: "领用",
  damage: "报损",
  other: "其他",
};

async function uploadEvidenceFile(entityId: number, file: File): Promise<number> {
  const fd = new FormData();
  fd.append("entity_id", String(entityId));
  fd.append("file_category", "other");
  fd.append("auto_process", "false");
  fd.append("file", file);
  const res = await fetch("/api/v1/evidence/files/upload", {
    method: "POST",
    credentials: "include",
    body: fd,
  });
  notifyIfSessionExpired(res.status, "/api/v1/evidence/files/upload");
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.message || err.detail || `上传失败 (${res.status})`);
  }
  const data = await res.json();
  return data.file.id as number;
}

type DraftLine = {
  item_id: number | undefined;
  inventory_type?: "finished" | "consumable";
  qty_received: string;
  unit_cost: string;
  note: string;
};

export function CoffeePurchaseReceiptsPage({
  mode,
  inventoryType,
  currentUser,
  onNotify,
}: {
  mode: "receipts" | "records";
  inventoryType?: "finished" | "consumable";
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
}) {
  const tabActive = useTabActive();
  const canWrite = currentUser.roles.some((r) => writeRoles.includes(r));
  const canFinance = currentUser.roles.some((r) => financeWriteRoles.includes(r));
  const canClaimInvoice = currentUser.roles.some((r) => writeRoles.includes(r));
  const [claimReceipts,setClaimReceipts] = useState<DirectGoodsReceiptDTO[]|null>(null);
  const [selectedReceiptIds,setSelectedReceiptIds] = useState<number[]>([]);
  const [returnDraftOpen, setReturnDraftOpen] = useState(false);
  const [returnDraftReason, setReturnDraftReason] = useState("");
  const [splitTarget, setSplitTarget] = useState<DirectGoodsReceiptDTO | null>(null);
  const [splitQuantities, setSplitQuantities] = useState<Record<number, string>>({});
  const [splitting, setSplitting] = useState(false);
  const splitDraft = async () => {
    if (!splitTarget || splitting) return;
    const quantities = splitTarget.lines.map(line => ({ line_id: line.id, qty: (splitQuantities[line.id] || "0").trim(), expected_qty: line.qty_received }));
    if (quantities.some(({ qty }, index) => !Number.isFinite(Number(qty)) || Number(qty) < 0 || Number(qty) > Number(splitTarget.lines[index].qty_received))) {
      onNotify("拆分数量不能小于零或超过原数量"); return;
    }
    const selected = quantities.filter(part => Number(part.qty) > 0);
    if (!selected.length || quantities.every((part, index) => Number(part.qty) === Number(splitTarget.lines[index].qty_received))) {
      onNotify("拆分后原单和新单都要保留商品"); return;
    }
    setSplitting(true);
    try {
      const result = await coffeeReceiptApi.splitDirectReceipt(splitTarget.id, quantities);
      setSplitTarget(null);
      setSelectedReceiptIds([]);
      await loadList();
      const original = result.find(row => row.id === splitTarget.id);
      if (original) void openDetail(original);
      const child = result.find(row => row.id !== splitTarget.id);
      onNotify(`拆分成功，新草稿 ${child?.receipt_no || "已生成"}`);
    } catch (e) { onNotify(e instanceof Error ? e.message : "拆分失败"); }
    finally { setSplitting(false); }
  };
  const [receiptSettingsHost, setReceiptSettingsHost] = useState<HTMLDivElement | null>(null);
  const canBatchSelect = canWrite || canClaimInvoice;

  const [, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [platforms, setPlatforms] = useState<PlatformOptionDTO[]>([]);
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [parties, setParties] = useState<PartyItem[]>([]);

  const [platformCode, setPlatformCode] = useState<string>();
  const [warehouseId, setWarehouseId] = useState<number>();
  const [invType, setInvType] = useState<string | undefined>(inventoryType ?? "finished");
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined);
  const [finFilter, setFinFilter] = useState<string>();
  const [search, setSearch] = useState("");
  const [kw, setKw] = useState("");
  const [dateRange, setDateRange] = useState<[string, string] | null>(null);
  const [page, setPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [listData, setListData] = useState<DirectGoodsReceiptListDTO>({
    items: [],
    total: 0,
    draft_count: 0,
    posted_count: 0,
    incomplete_finance_count: 0,
    page: 1,
    page_size: 50,
  });

  // Form Drawer
  const [formOpen, setFormOpen] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editingPostedConsumable, setEditingPostedConsumable] = useState(false);
  const [saving, setSaving] = useState(false);
  const [fPlatform, setFPlatform] = useState("pdd");
  const [fOrderNo, setFOrderNo] = useState("");
  const [fOrderDate, setFOrderDate] = useState("");
  const [fPaidAt, setFPaidAt] = useState("");
  const [fPayerId, setFPayerId] = useState<number>();
  const [fSupplierName, setFSupplierName] = useState("");
  const [fPaidAmount, setFPaidAmount] = useState("");
  const [fWarehouseId, setFWarehouseId] = useState<number>();
  const [fReceiptDate, setFReceiptDate] = useState(dayjs().format("YYYY-MM-DD"));
  const [fErpNo, setFErpNo] = useState("");
  const [fNote, setFNote] = useState("");
  const [fEvIds, setFEvIds] = useState<number[]>([]);
  const [fLines, setFLines] = useState<DraftLine[]>([{ item_id: undefined, qty_received: "1", unit_cost: "0", note: "" }]);

  // Detail Drawer
  const [detailRow, setDetailRow] = useState<DirectGoodsReceiptDTO | null>(null);
  const detailIdRef = useRef<number | null>(null);
  detailIdRef.current = detailRow?.id ?? null;
  const [detailSource, setDetailSource] = useState<PurchaseSourceDTO | null>(null);
  const [detailMovements, setDetailMovements] = useState<InventoryMovementDTO[]>([]);
  const [detailRecon, setDetailRecon] = useState<FinanceReconciliationDetailDTO | null>(null);
  const [detailPackaging, setDetailPackaging] = useState<DirectReceiptPackagingDTO | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [correctingCost, setCorrectingCost] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const actionBusyRef = useRef(false);
  const detailReqRef = useRef(0);
  const listReqRef = useRef(0);

  // Reverse Modal
  const [revTarget, setRevTarget] = useState<DirectGoodsReceiptDTO | null>(null);
  const [revMode, setRevMode] = useState<ReceiptReverseMode>("stock");
  const [revReason, setRevReason] = useState("");
  const [revInvoiceLinks, setRevInvoiceLinks] = useState<FinanceLinkRecordDTO[]>([]);
  const [revInvoiceLoading, setRevInvoiceLoading] = useState(false);
  const [revInvoiceError, setRevInvoiceError] = useState("");
  const [selectedInvoiceLinkIds, setSelectedInvoiceLinkIds] = useState<number[]>([]);
  const [revReleaseFailures, setRevReleaseFailures] = useState<InvoiceReleaseFailure[]>([]);
  const [revInvoiceReloadTick, setRevInvoiceReloadTick] = useState(0);
  const revInvoiceReqRef = useRef(0);
  const openReverseModal = (row: DirectGoodsReceiptDTO, mode: ReceiptReverseMode) => {
    ++revInvoiceReqRef.current;
    setRevTarget(row);
    setRevMode(row.status === "reversed" ? "stock" : mode);
    setRevReason("");
    setRevInvoiceLinks([]);
    setSelectedInvoiceLinkIds([]);
    setRevInvoiceError("");
    setRevInvoiceLoading(false);
    setRevReleaseFailures([]);
  };
  const closeReverseModal = () => {
    ++revInvoiceReqRef.current;
    setRevTarget(null);
    setRevReason("");
    setRevInvoiceLinks([]);
    setSelectedInvoiceLinkIds([]);
    setRevInvoiceError("");
    setRevInvoiceLoading(false);
    setRevReleaseFailures([]);
  };
  const changeRevMode = (mode: ReceiptReverseMode) => {
    setRevMode(mode);
    setRevReleaseFailures([]);
  };
  useEffect(() => {
    if (!revTarget || revTarget.status !== "posted" || revMode !== "invoice") return;
    const sourceId = revTarget.purchase_source_id;
    const reqId = ++revInvoiceReqRef.current;
    if (!sourceId) {
      setRevInvoiceLinks([]);
      setSelectedInvoiceLinkIds([]);
      setRevInvoiceError("");
      setRevInvoiceLoading(false);
      return;
    }
    setRevInvoiceLoading(true);
    setRevInvoiceError("");
    coffeeReceiptApi.getFinanceReconciliation(sourceId)
      .then((recon) => {
        if (reqId !== revInvoiceReqRef.current) return;
        const links = getReversibleInvoiceLinks(recon.links);
        setRevInvoiceLinks(links);
        setSelectedInvoiceLinkIds(defaultSelectedInvoiceLinkIds(links));
      })
      .catch((e) => {
        if (reqId !== revInvoiceReqRef.current) return;
        setRevInvoiceLinks([]);
        setSelectedInvoiceLinkIds([]);
        setRevInvoiceError(e instanceof Error ? e.message : "加载发票关联失败");
      })
      .finally(() => {
        if (reqId === revInvoiceReqRef.current) setRevInvoiceLoading(false);
      });
    return () => { ++revInvoiceReqRef.current; };
  }, [revTarget, revMode, revInvoiceReloadTick]);
  const [postedEdit, setPostedEdit] = useState<DirectGoodsReceiptDTO | null>(null);
  const [postedNote, setPostedNote] = useState("");
  const [postedOrderDate, setPostedOrderDate] = useState("");
  const [postedSaving, setPostedSaving] = useState(false);
  const editReceipt = (row: DirectGoodsReceiptDTO) => {
    if (!canWrite) { void openDetail(row); return; }
    if (row.status === "draft" || (row.status === "posted" && row.lines.length > 0 && row.lines.every(line => line.inventory_type === "consumable"))) { void openEditForm(row); return; }
    setPostedNote(row.note || "");
    setPostedOrderDate(row.order_date || "");
    setPostedEdit(row);
  };
  const savePostedNote = async () => {
    if (!postedEdit || postedSaving) return;
    setPostedSaving(true);
    try {
      const saved = await coffeeReceiptApi.updateDirectReceipt(postedEdit.id, { note: postedNote, order_date: postedOrderDate || null });
      setPostedEdit(null);
      if (detailIdRef.current === saved.id) void openDetail(saved);
      await loadList();
      onNotify("入库单信息已保存");
    } catch (e) { onNotify(e instanceof Error ? e.message : "保存失败"); }
    finally { setPostedSaving(false); }
  };

  // Manual Finance Link Modal
  const [linkModalOpen, setLinkModalOpen] = useState(false);
  const [linkKind, setLinkKind] = useState<"personal_advance" | "operating_expense" | "invoice" | "bank_tx">("personal_advance");
  const [linkKw, setLinkKw] = useState("");
  const [candidates, setCandidates] = useState<FinanceCandidateDTO[]>([]);
  const [candLoading, setCandLoading] = useState(false);

  // Release Finance Link Modal
  const [relLinkId, setRelLinkId] = useState<number | null>(null);
  const [relReason, setRelReason] = useState("");

  // Import ERP Receipt Modal
  const [impOpen, setImpOpen] = useState(false);
  const [impItemType, setImpItemType] = useState<"finished" | "consumable">("finished");
  const eligibleWarehouses = (kind?:string) => warehouses.filter(w=>w.is_active && w.entity_id===entityId &&
    items.some(i=>i.is_active && (!kind || i.item_type===kind) && receivingId(i,warehouses)===w.id));
  const uniqueWarehouse = (kind?:string) => {
    const choices=eligibleWarehouses(kind);
    return choices.length===1 ? choices[0].id : undefined;
  };
  const [formPackagingWh, setFormPackagingWh] = useState<number>();
  const [importPackagingWh, setImportPackagingWh] = useState<number>();
  const packagingWarehouseOptions = eligibleWarehouses("consumable").map(w=>({ value:w.id, label:w.name }));
  const [formKind,setFormKind]=useState<string>();
  const [impWh, setImpWh] = useState<number>();
  const [impFiles, setImpFiles] = useState<File[]>([]);
  const [impAutoConfirm, setImpAutoConfirm] = useState(false);
  const [impPreview, setImpPreview] = useState<ErpReceiptImportResultDTO | null>(null);
  const [impBusy, setImpBusy] = useState(false);
  const [impError, setImpError] = useState("");

  // Warehouse selection must remain available even before items have warehouse mappings.
  const importWarehouses = warehouses.filter(w => w.is_active && w.entity_id === entityId);
  const [impAttempted, setImpAttempted] = useState(false);
  const validateImport = (preview: boolean) => {
    setImpAttempted(true);
    if (!entityId) { setImpError("请先选择经营主体"); return false; }
    if (!impWh || !importWarehouses.some(w => w.id === impWh)) {
      setImpError("请选择已启用的收货仓库"); return false;
    }
    if (!impFiles.length) { setImpError("请先选择导入文件"); return false; }
    if (preview && impFiles.length !== 1) { setImpError("预览请选择一份文件"); return false; }
    setImpError("");
    return true;
  };

  useEffect(() => {
    Promise.all([l1Api.entities(), coffeeReceiptApi.platforms()])
      .then(([es, pls]) => {
        setEntities(es);
        setPlatforms(pls);
        if (es.length > 0 && !entityId) {
          setEntityId(es[0].id);
        }
      })
      .catch((e) => onNotify(e instanceof Error ? e.message : "初始化失败"));
  }, [onNotify]);

  useEffect(() => {
    if (!entityId) return;
    let active = true;
    let version = 0;
    const fail = (e:unknown) => { if (active) onNotify(e instanceof Error ? e.message : "档案加载失败"); };
    const refresh = (event?:Event) => {
      const id = ++version;
      void coffeeApi.warehouses(entityId, !!event).then(rows=>{if(active && id===version)setWarehouses(rows)}).catch(fail);
      void coffeeApi.items(entityId, undefined, !!event).then(rows=>{if(active && id===version)setItems(rows)}).catch(fail);
    };
    refresh();
    void l1Api.parties().then(pts=>{if(active)setParties(pts.filter(p=>p.entity_id===null || p.entity_id===entityId))}).catch(fail);
    window.addEventListener("archive:updated", refresh);
    return () => { active=false; window.removeEventListener("archive:updated", refresh); };
  }, [entityId, onNotify]);

  const [detailTab, setDetailTab] = useState("lines");
  const openDetail = useCallback(async (row: DirectGoodsReceiptDTO) => {
    ++detailReqRef.current;
    if (row.id !== detailIdRef.current) setDetailTab("lines");
    detailIdRef.current = row.id;
    setDetailRow({...row});
    setDetailSource(null);
    setDetailRecon(null);
    setDetailPackaging(null);
    setDetailMovements([]);
    setDetailLoading(false);
  }, []);

  useEffect(() => {
    if (!detailRow || detailTab === "lines") return;
    const row = detailRow;
    const id = ++detailReqRef.current;
    const source = row.purchase_source_id;
    async function loadTab() {
      setDetailLoading(true);
      try {
        if (detailTab === "movements") {
          const rows = await coffeeReceiptApi.inventoryMovements({entity_id:row.entity_id,receipt_id:row.id});
          if (id===detailReqRef.current) setDetailMovements(rows.filter(m=>m.source_id===String(row.id)));
        } else if (detailTab === "packaging") {
          const pkg = await coffeeReceiptApi.getDirectReceiptPackaging(row.id);
          if (id===detailReqRef.current) setDetailPackaging(pkg);
        } else if (detailTab==="evidence" && source) {
          const src = await coffeeReceiptApi.purchaseSource(source);
          if (id===detailReqRef.current) setDetailSource(src);
        } else if ((detailTab==="finance" || detailTab==="receipt-info") && source) {
          const recon = await coffeeReceiptApi.getFinanceReconciliation(source);
          if (id===detailReqRef.current) setDetailRecon(recon);
        }
      } catch(e) {
        if (id===detailReqRef.current) onNotify(e instanceof Error ? e.message : "读取入库详情失败");
      } finally {
        if (id===detailReqRef.current) setDetailLoading(false);
      }
    }
    void loadTab();
    return () => { ++detailReqRef.current; };
  }, [detailRow, detailTab, onNotify]);

  const loadList = useCallback(async () => {
    if (!entityId) return;
    const reqId = ++listReqRef.current;
    setLoading(true);
    setSelectedReceiptIds([]);
    try {
      const res = await coffeeReceiptApi.listDirectReceipts({
        entity_id: entityId,
        platform_code: platformCode,
        warehouse_id: warehouseId,
        inventory_type: invType,
        status: statusFilter,
        finance_status: finFilter,
        search: search || undefined,
        date_from: dateRange?.[0],
        date_to: dateRange?.[1],
        page,
        page_size: 50,
      });
      if (reqId !== listReqRef.current) return;
      setListData(res);
      if (res.items.length > 0) {
        void openDetail(res.items.find(x => x.id === detailIdRef.current) ?? res.items[0]);
      } else {
        ++detailReqRef.current;
        detailIdRef.current = null;
        setDetailLoading(false);
        setDetailRow(null);
      }
    } catch (e) {
      if (reqId !== listReqRef.current) return;
      setListData(prev => ({ ...prev, missing_invoice_count: undefined, missing_personal_payment_count: undefined, unknown_personal_payment_count: undefined }));
      onNotify(e instanceof Error ? e.message : "读取入库单失败");
    } finally {
      if (reqId === listReqRef.current) {
        setLoading(false);
      }
    }
  }, [entityId, platformCode, warehouseId, invType, statusFilter, finFilter, search, dateRange, page, onNotify, openDetail]);

  useEffect(() => {
    void loadList();
  }, [loadList]);

  useEffect(() => {
    const refresh = (event: Event) => {
      const origin = (event as CustomEvent<{ origin?: string }>).detail?.origin;
      const ownPath = mode === "records" ? "/coffee/purchase/records" : `/coffee/purchase/${inventoryType}`;
      if (origin === ownPath || (inventoryType === "finished" && origin === "/coffee/purchase/receipts")) return;
      void loadList();
      if (detailRow) void openDetail(detailRow);
    };
    window.addEventListener(COFFEE_INVOICE_LINKS_CHANGED, refresh);
    return () => window.removeEventListener(COFFEE_INVOICE_LINKS_CHANGED, refresh);
  }, [loadList, openDetail, detailRow]);

  const openNewForm = () => {
    setEditingPostedConsumable(false);
    setFormPackagingWh(undefined);
    setEditingId(null);
    setFPlatform("pdd");
    setFOrderNo("");
    setFOrderDate("");
    setFPaidAt("");
    setFPayerId(undefined);
    setFSupplierName("");
    setFPaidAmount("");
    setFormKind(invType);
    setFWarehouseId(uniqueWarehouse(invType));
    setFReceiptDate(dayjs().format("YYYY-MM-DD"));
    setFErpNo("");
    setFNote("");
    setFEvIds([]);
    setFLines([{ item_id: undefined, qty_received: "1", unit_cost: "0", note: "" }]);
    setFormOpen(true);
  };

  const openEditForm = async (row: DirectGoodsReceiptDTO) => {
    setEditingPostedConsumable(row.status === "posted");
    setFormPackagingWh(undefined);
    setEditingId(row.id);
    setFPlatform(row.platform_code || "pdd");
    setFOrderNo(row.platform_order_no || "");
    setFormKind(row.status === "posted" ? "consumable" : undefined);
    setFWarehouseId(row.warehouse_id);
    setFReceiptDate(row.receipt_date);
    setFErpNo(row.erp_receipt_no && !row.erp_receipt_no.startsWith("PUR-") ? row.erp_receipt_no : "");
    setFNote(row.note || "");
    setFEvIds(row.evidence_file_ids || []);
    setFLines(
      row.lines.map((l) => ({
        item_id: l.item_id,
        inventory_type: l.inventory_type,
        qty_received: l.qty_received,
        unit_cost: l.unit_cost,
        note: l.note,
      })),
    );
    if (row.purchase_source_id) {
      try {
        const src = await coffeeReceiptApi.purchaseSource(row.purchase_source_id);
        setFOrderDate(src.order_date || "");
        setFPaidAt(src.paid_at || "");
        setFPayerId(src.payer_party_id ?? undefined);
        setFSupplierName(src.supplier_name || "");
        setFPaidAmount(src.paid_amount || "");
      } catch (e) {
        onNotify(e instanceof Error ? e.message : "读取采购来源失败，请重试");
        return;
      }
    } else if (row.status === "posted") {
      onNotify("采购来源不存在，无法编辑已入库单");
      return;
    }
    setFormOpen(true);
  };

  const saveForm = async (andConfirm: boolean) => {
    if (!entityId || !fWarehouseId || !fOrderNo.trim()) {
      onNotify("请填写采购平台、平台订单号与收货仓库");
      return;
    }
    if (fLines.some(l=>!items.some(i=>i.id===l.item_id && i.is_active && receivingId(i,warehouses)===fWarehouseId))) {
      onNotify("商品与收货仓不匹配，请检查所属逻辑仓"); return;
    }
    const validLines = fLines.filter((l) => l.item_id && Number(l.qty_received) > 0);
    if (!validLines.length || validLines.length !== fLines.length) {
      onNotify("请为每行选择商品并填写正数实收数量，或删除空行");
      return;
    }
    setSaving(true);
    try {
      const payload = {
        entity_id: entityId,
        warehouse_id: fWarehouseId,
        receipt_date: fReceiptDate,
        erp_receipt_no: fErpNo.trim() || null,
        source: {
          platform_code: fPlatform,
          platform_order_no: fOrderNo.trim(),
          order_date: fOrderDate || null,
          paid_at: fPaidAt || null,
          payer_party_id: fPayerId ?? null,
          supplier_name: fSupplierName.trim(),
          paid_amount: fPaidAmount.trim() || null,
          currency_code: "CNY",
          evidence_file_ids: fEvIds,
        },
        evidence_file_ids: fEvIds,
        note: fNote.trim(),
        lines: validLines.map((l) => {
          const it = items.find((x) => x.id === l.item_id);
          return {
            item_id: l.item_id!,
            inventory_type: l.inventory_type || it?.item_type || "finished",
            qty_received: l.qty_received,
            unit_cost: l.unit_cost || "0",
            note: l.note,
          };
        }),
      };
      const saved = editingId
        ? editingPostedConsumable
          ? await coffeeReceiptApi.correctPostedConsumableReceipt(editingId, payload)
          : await coffeeReceiptApi.updateDirectReceipt(editingId, payload)
        : await coffeeReceiptApi.createDirectReceipt(payload);
      if (editingPostedConsumable) {
        onNotify(`入库单 ${saved.receipt_no} 已保存，库存已同步更新`);
        if (detailIdRef.current === saved.id) void openDetail(saved);
      } else if (andConfirm) {
        setEditingId(saved.id);
        const confirmed = await coffeeReceiptApi.confirmDirectReceipt(saved.id, formPackagingWh);
        onNotify(`入库单 ${confirmed.receipt_no} 已确认入库，库存已按实收数量增加`);
      } else {
        onNotify(`入库单 ${saved.receipt_no} 草稿已保存`);
      }
      setFormOpen(false);
      await loadList();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const handleConfirmRow = async (id: number) => {
    if (actionBusyRef.current) return;
    // The confirmation transaction checks the live item, warehouse and receipt lines.
    // Lookup data may still be loading or stale after another device edits an item.
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      const res = await coffeeReceiptApi.confirmDirectReceipt(id);
      onNotify(`入库单 ${res.receipt_no} 已确认入库`);
      await loadList();
      if (detailRow?.id === id) void openDetail(res);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "确认入库失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const confirmSelectedDrafts = async () => {
    if (actionBusyRef.current) return;
    const drafts = listData.items.filter(r => selectedReceiptIds.includes(r.id) && r.status === "draft");
    if (!drafts.length) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    let ok = 0;
    const failures: string[] = [];
    for (const receipt of drafts) {
      const label = receipt.receipt_no;
      try {
        await coffeeReceiptApi.confirmDirectReceipt(receipt.id);
        ok += 1;
      } catch (e) {
        failures.push(`${label}：${e instanceof Error ? e.message : "确认入库失败"}`);
      }
    }
    actionBusyRef.current = false;
    setActionBusy(false);
    onNotify(failures.length ? `已确认入库 ${ok} 张，未完成 ${failures.length} 张：${failures.join("；")}` : `已确认入库 ${ok} 张草稿入库单`);
    await loadList();
  };

  const handleReverse = async () => {
    if (actionBusyRef.current || !revTarget) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      const res = await coffeeReceiptApi.reverseDirectReceipt(revTarget.id, revReason.trim() || (revTarget.status === "reversed" ? "手动恢复入库草稿" : "手动冲销采购入库"));
      onNotify(`入库单 ${res.receipt_no} 已退回草稿`);
      closeReverseModal();
      // The returned receipt is a draft. Clear unrelated filters and locate it directly.
      setStatusFilter("draft");
      setPlatformCode(undefined);
      setWarehouseId(undefined);
      setFinFilter(undefined);
      setDateRange(null);
      setKw(res.receipt_no);
      setSearch(res.receipt_no);
      setPage(1);
      if (detailRow?.id === res.id) void openDetail(res);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "冲销失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const handleReverseInvoice = async () => {
    if (actionBusyRef.current || !revTarget?.purchase_source_id) return;
    if (!canFinance || selectedInvoiceLinkIds.length === 0) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    setRevReleaseFailures([]);
    const sourceId = revTarget.purchase_source_id;
    const targetId = revTarget.id;
    const reason = revReason.trim() || "采购入库冲销发票关联";
    const selected = revInvoiceLinks.filter((link) => selectedInvoiceLinkIds.includes(link.id));
    const outcomes: { linkId: number; docNo: string; ok: boolean; error?: string }[] = [];
    for (const link of selected) {
      try {
        await coffeeReceiptApi.releaseFinanceLink(sourceId, link.id, reason);
        outcomes.push({ linkId: link.id, docNo: link.doc_no, ok: true });
      } catch (e) {
        outcomes.push({
          linkId: link.id,
          docNo: link.doc_no,
          ok: false,
          error: e instanceof Error ? e.message : "解除关联失败",
        });
      }
    }
    const summary = summarizeInvoiceReleaseResults(outcomes);
    actionBusyRef.current = false;
    setActionBusy(false);
    if (summary.allSucceeded) {
      onNotify(`已解除 ${summary.successCount} 张发票与本采购单的关联`);
      closeReverseModal();
      await loadList();
      if (detailRow?.id === targetId) void openDetail(detailRow);
      return;
    }
    setRevReleaseFailures(summary.failures);
    if (summary.partialSuccess) await loadList();
    setRevInvoiceReloadTick((tick) => tick + 1);
  };

  const refreshRecon = async () => {
    if (actionBusyRef.current || !detailRow?.purchase_source_id) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      const recon = await coffeeReceiptApi.refreshFinanceReconciliation(detailRow.purchase_source_id);
      setDetailRecon(recon);
      await loadList();
      onNotify("已完成公共财务重新核对");
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "重新核对失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const searchCandidates = async (kind = linkKind, kwStr = linkKw) => {
    if (!detailRow?.purchase_source_id) return;
    setCandLoading(true);
    try {
      const rows = await coffeeReceiptApi.searchFinanceCandidates(detailRow.purchase_source_id, kind, kwStr);
      setCandidates(rows);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "查询候选财务记录失败");
    } finally {
      setCandLoading(false);
    }
  };

  const [reviewLink, setReviewLink] = useState<FinanceCandidateDTO | null>(null);
  const [reviewReason, setReviewReason] = useState("");
  const warningFor = (cand: FinanceCandidateDTO) => {
    if (detailRow?.status === "reversed") return "入库已冲销。可先留档，恢复入库或改选正确单据后再核销。";
    if (cand.link_kind === "bank_tx" && cand.live_status === "ignored") return "流水已忽略。确认付款前请先取消忽略并重新认领。";
    if (cand.link_kind === "bank_tx" && cand.live_status === "claimed_transfer") return "流水已记为内部划转。如记错，请冲销原凭证再重新认领。";
    if (cand.link_kind === "personal_advance" && cand.live_status === "rejected") return "垫付已驳回，请修改后重新提交。";
    if (cand.link_kind === "invoice" && cand.live_status === "void") return "发票已作废，仅保留查阅记录。";
    if (cand.link_kind === "invoice" && cand.live_status === "red") return "红票跟随原蓝票冲减。请核对原蓝票，避免重复扣减。";
    return "";
  };
  const linkCandidate = async (cand: FinanceCandidateDTO, reason?: string, restoreIgnored = false) => {
    if (!reason && warningFor(cand)) {
      setReviewReason("");
      setReviewLink(cand);
      return;
    }
    if (actionBusyRef.current || !detailRow?.purchase_source_id) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      await coffeeReceiptApi.linkFinanceRecord(detailRow.purchase_source_id, {
        link_kind: cand.link_kind,
        target_id: cand.target_id,
        goods_receipt_id: detailRow.id,
        restore_ignored: restoreIgnored,
        reference_reason: reason,
        match_basis: `人工核对关联 ${cand.doc_no}`,
      });
      setReviewLink(null);
      setLinkModalOpen(false);
      await openDetail(detailRow);
      await loadList();
      onNotify(reason ? "已留档，未核销" : `已关联 ${cand.doc_no}`);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "关联失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const confirmPendingLink = async (linkKindStr: FinanceCandidateDTO["link_kind"], targetId: number) => {
    if (actionBusyRef.current || !detailRow?.purchase_source_id) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      await coffeeReceiptApi.linkFinanceRecord(detailRow.purchase_source_id, {
        link_kind: linkKindStr,
        target_id: targetId,
        goods_receipt_id: detailRow.id,
        match_basis: "人工确认候选匹配",
      });
      await openDetail(detailRow);
      await loadList();
      onNotify("已确认财务关联");
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "确认失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const submitReleaseLink = async () => {
    if (actionBusyRef.current || !detailRow?.purchase_source_id || !relLinkId) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      await coffeeReceiptApi.releaseFinanceLink(detailRow.purchase_source_id, relLinkId, relReason.trim() || "采购单手动解除财务关联");
      setRelLinkId(null);
      setRelReason("");
      await openDetail(detailRow);
      await loadList();
      onNotify("已解除关联");
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "解除关联失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const itemOptions = useMemo(
    () =>
      items
        .filter(i => i.is_active && (!formKind || i.item_type===formKind) &&
          warehouses.some(w=>w.is_active && w.id===receivingId(i,warehouses) && (!fWarehouseId || w.id===fWarehouseId)))
        .map((i) => ({
          value: i.id,
          label: `${i.sku_code} · ${i.name} (${invTypeLabel[i.item_type]?.text ?? i.item_type})`,
        })),
    [items, warehouses, formKind, fWarehouseId],
  );

  // 整个模块固定在视口内：页头/筛选栏固定，列表占剩余空间内部滚动，明细面板保留足够高度优先显示商品栏
  const wrapRef = useRef<HTMLDivElement>(null);
  const [modH, setModH] = useState(640);
  useLayoutEffect(() => {
    if (!tabActive) return;
    const calc = () => {
      const top = wrapRef.current?.getBoundingClientRect().top ?? 90;
      setModH(Math.max(420, window.innerHeight - top - 28));
    };
    calc();
    window.addEventListener("resize", calc);
    return () => window.removeEventListener("resize", calc);
  }, [tabActive]);
  const detailHeightKey = "wos.coffee.receipts.detail-height";
  const [detailHeight, setDetailHeight] = useState<number | null>(() => {
    try {
      const saved = Number(localStorage.getItem(detailHeightKey));
      return Number.isFinite(saved) && saved >= 120 ? saved : null;
    } catch { return null; }
  });
  const detailHeightRef = useRef(detailHeight);
  detailHeightRef.current = detailHeight;
  const splitDragRef = useRef<{ startY: number; startHeight: number; pointerId: number; lastHeight: number } | null>(null);
  const clampDetailHeight = (value: number) => Math.max(120, Math.min(Math.round(value), Math.max(160, modH - 240)));
  const detailH = clampDetailHeight(detailHeight ?? Math.round(modH * 0.20));
  const persistDetailHeight = (value: number | null) => {
    try {
      if (value === null) localStorage.removeItem(detailHeightKey);
      else localStorage.setItem(detailHeightKey, String(value));
    } catch { /* ignore */ }
  };
  const startSplitDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    event.preventDefault();
    splitDragRef.current = { startY: event.clientY, startHeight: detailH, pointerId: event.pointerId, lastHeight: detailH };
    try { event.currentTarget.setPointerCapture(event.pointerId); } catch { /* ignore */ }
    event.currentTarget.classList.add("is-dragging");
  };
  const moveSplitDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = splitDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    // 向上拖动放大下方明细区
    drag.lastHeight = clampDetailHeight(drag.startHeight - (event.clientY - drag.startY));
    setDetailHeight(drag.lastHeight);
  };
  const endSplitDrag = (event: ReactPointerEvent<HTMLDivElement>) => {
    const drag = splitDragRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    splitDragRef.current = null;
    event.currentTarget.classList.remove("is-dragging");
    try { if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId); } catch { /* ignore */ }
    persistDetailHeight(drag.lastHeight);
  };
  const packagingItemIds = useMemo(() => new Set(items.filter(item => item.item_type === "finished" && item.packaging_mode === "bom").map(item => item.id)), [items]);
  const receiptColumns: ColumnsType<DirectGoodsReceiptDTO> = [
            {
              title: "耗材扣减",
              width: 100,
              render: (_, r) => r.lines.some(line => line.inventory_type === "finished" && packagingItemIds.has(line.item_id))
                ? <Tooltip title="确认入库时按包装 BOM 扣减耗材，已入库单可在明细查看记录"><Tag color="orange">需扣耗材</Tag></Tooltip>
                : "—",
            },
            {
              title: "系统入库单号",
              width: 170,
              fixed: "left",
              ellipsis: { showTitle: false },
              render: (_, r) => {
                const displayNo = r.receipt_no;
                const sourceNo = r.erp_receipt_no?.startsWith("PUR-") ? null : r.erp_receipt_no;
                const tip =
                  sourceNo && r.receipt_no !== sourceNo
                    ? `来源入库单号：${sourceNo}；系统入库单号：${r.receipt_no}`
                    : `系统入库单号：${displayNo}`;
                return (
                  <Tooltip title={tip}>
                    <span className="mono">{displayNo}</span>
                  </Tooltip>
                );
              },
            },
            {
              title: "平台",
              width: 90,
              render: (_, r) => (r.platform_label ? <Tag style={{ marginInlineEnd: 0 }}>{r.platform_label}</Tag> : "—"),
            },
            {
              title: "平台订单号",
              width: 175,
              ellipsis: { showTitle: false },
              render: (_, r) => (
                <Tooltip title={r.platform_order_no || "—"}>
                  <span className="mono">{r.platform_order_no || "—"}</span>
                </Tooltip>
              ),
            },
            { title: "供应商／工厂", dataIndex: "supplier_name", width: 155, ellipsis: true, render: v => v || "—" },
            { title: "下单日期", dataIndex: "order_date", width: 105, render: v => v || "—" },
            { title: "到货日期", dataIndex: "receipt_date", width: 105 },
            { title: "SKU", width: 145, ellipsis: true, render: (_, r) => r.lines.map(l=>l.sku_code).join("、") || "—" },
            { title: "货品名称", width: 200, ellipsis: true, render: (_, r) => r.lines.map(l=>l.item_name).join("、") || "—" },
            {
              title: "货品明细",
              width: 260,
              ellipsis: { showTitle: false },
              render: (_, r) => {
                const detail = r.lines.map(l => `${l.sku_code} · ${l.item_name} · ${l.qty_received} ${displayInventoryUnit(l.uom_code)} · ${l.line_cost_total}`).join("；");
                return <Tooltip title={detail}><span>{detail || "—"}</span></Tooltip>;
              },
            },
            { title: "采购金额", width: 110, align: "right", render: (_, r) =>
              formatCents(sumCents(r.lines.map((line) => line.line_cost_total))) },
            {
              title: "商品摘要",
              dataIndex: "item_summary",
              width: 200,
              ellipsis: true,
            },
            { title: "实收数量", dataIndex: "total_qty", align: "right", width: 90 },
            { title: "仓库", dataIndex: "warehouse_name", width: 130, ellipsis: true },
            {
              title: "入库状态",
              width: 90,
              render: (_, r) => {
                const st = receiptStatusLabel[r.status] ?? { text: r.status, color: "default" };
                return <Tag color={st.color}>{st.text}</Tag>;
              },
            },
            {
              title: "财务状态",
              width: 155,
              render: (_, r) => renderFinanceStatusTag(r.finance_summary),
            },
            {
              title: "取得发票",
              width: 260,
              render: (_, r) => {
                if (r.status === "reversed") return "—";
                const fs = r.finance_summary;
                const status = fs?.invoice_status;
                const lineTotalCents = sumCents(r.lines.map((line) => line.line_cost_total));
                const costCents = fs?.purchase_cost_amount != null
                  ? centsOf(Number(fs.purchase_cost_amount))
                  : Number(lineTotalCents);
                const invCents = centsOf(Number(fs?.invoice_amount ?? 0));
                const diffCents = invCents - costCents;
                const isBalanced = status === "linked" && diffCents === 0 && !fs?.red_offset_exceeded;
                return (
                  <div style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "nowrap", whiteSpace: "nowrap" }}>
                    <BalanceStatusBadge
                      size="compact"
                      isZero={isBalanced}
                      label={
                        isBalanced
                          ? `¥0.00 已到票`
                          : status === "unobtained" || !status
                            ? `缺票 ¥${(costCents / 100).toFixed(2)}`
                            : `${invStatusText[status] ?? status} ${diffCents > 0 ? "+" : ""}¥${(diffCents / 100).toFixed(2)}`
                      }
                    />
                    {fs?.invoice_amount && <small className="mono-num" style={{ whiteSpace: "nowrap", flexShrink: 0 }}>已关联 ¥{fs.invoice_amount}</small>}
                  </div>
                );
              },
            },
            {
              title: "支付 / 垫付诊断",
              width: 145,
              render: (_, r) => {
                if (r.status !== "posted") return "—";
                const fs = r.finance_summary;
                const diag = fs?.payment_diagnosis ? paymentDiagnosisMeta[fs.payment_diagnosis] : null;
                if (diag && (fs?.personal_payment_status === "unknown" || fs?.payment_diagnosis === "missing_bank_statement" || fs?.payment_diagnosis === "possible_combined_payment" || fs?.payment_diagnosis === "suspected_personal_advance")) {
                  return <Tooltip title={fs?.payment_diagnosis_note || diag.text}><Tag color={diag.color}>{diag.text}</Tag></Tooltip>;
                }
                const status = personalPayStatusLabel[fs?.personal_payment_status ?? "unknown"];
                return <Tooltip title={fs?.payment_diagnosis_note || status.text}><Tag color={status.color}>{status.text}</Tag></Tooltip>;
              },
            },
            {
              title: "操作",
              width: 245,
              fixed: "right",
              render: (_, r) => (
                <Space size={0} onClick={e=>e.stopPropagation()} style={{ whiteSpace: "nowrap", flexWrap: "nowrap" }}>
                  <Button size="small" type="link" onClick={() => void openDetail(r)}>详情</Button>
                  {canClaimInvoice && (r.status==="draft" || r.status==="posted") && r.purchase_source_id && <Button size="small" type="link" onClick={e=>{e.stopPropagation();setClaimReceipts([r]);}}>关联发票</Button>}
                  {canWrite && r.status === "draft" && (
                    <>
                      <Button size="small" type="link" onClick={() => void openEditForm(r)}>编辑</Button>
                      {import.meta.env.VITE_DISABLE_RECEIPT_SPLIT !== "1" && <Button size="small" type="link" onClick={() => { setSplitQuantities({}); setSplitTarget(r); }}>拆分</Button>}
                      <Popconfirm
                        title="确认入库？"
                        description={receiptConfirmationText([r])}
                        onConfirm={() => handleConfirmRow(r.id)}
                      >
                        <Button size="small" type="link" disabled={actionBusy}>确认入库</Button>
                      </Popconfirm>
                    </>
                  )}
                  {canWrite && r.status === "reversed" && <Button size="small" type="link" onClick={() => openReverseModal(r, "stock")}>恢复草稿</Button>}
                  {r.status === "posted" && (() => {
                    const availability = getReverseActionAvailability({
                      canWrite,
                      canFinance,
                      hasPurchaseSource: !!r.purchase_source_id,
                      status: r.status,
                    });
                    return (
                      <>
                        {canWrite && <Button size="small" type="link" onClick={()=>editReceipt(r)}>编辑</Button>}
                        {availability.showReverse && (
                          <Dropdown
                            trigger={["click"]}
                            menu={{
                              items: [
                                {
                                  key: "invoice",
                                  disabled: !availability.canReverseInvoice,
                                  label: (
                                    <span title={availability.invoiceDisabledReason || undefined} style={{ whiteSpace: "nowrap" }}>
                                      冲销发票
                                    </span>
                                  ),
                                },
                                {
                                  key: "stock",
                                  disabled: !availability.canReverseStock,
                                  label: (
                                    <span title={availability.stockDisabledReason || undefined} style={{ whiteSpace: "nowrap" }}>
                                      冲销库存
                                    </span>
                                  ),
                                },
                              ],
                              onClick: ({ key }) => openReverseModal(r, key === "invoice" ? "invoice" : "stock"),
                            }}
                          >
                            <Button
                              size="small"
                              type="link"
                              danger
                              style={{ paddingInline: 4, whiteSpace: "nowrap" }}
                              onClick={(e) => e.stopPropagation()}
                            >
                              冲销 <DownOutlined style={{ fontSize: 10 }} />
                            </Button>
                          </Dropdown>
                        )}
                      </>
                    );
                  })()}
                </Space>
              ),
            },
          ];
  const firstColumns = ["入库状态", "财务状态", "取得发票", "支付到个人", "操作", "入库单号"];
  const orderedReceiptColumns = [...receiptColumns].sort((a,b) => {
    const ai=firstColumns.indexOf(String(a.title)), bi=firstColumns.indexOf(String(b.title));
    return (ai < 0 ? firstColumns.length : ai) - (bi < 0 ? firstColumns.length : bi);
  }).map(c => ({...c, fixed: undefined}));

  const selectedRows = listData.items.filter(r => selectedReceiptIds.includes(r.id));
  const summaryRows = selectedRows.length ? selectedRows : listData.items;
  const summaryTotals = useMemo(() => {
    let cents = 0;
    const quantities: Record<string, number> = {};
    for (const receipt of summaryRows) {
      for (const line of receipt.lines) {
        cents += Math.round(Number(line.line_cost_total || 0) * 100);
        const unit = displayInventoryUnit(line.uom_code || "未标单位");
        quantities[unit] = (quantities[unit] || 0) + Number(line.qty_received || 0);
      }
    }
    return { amount: cents / 100, quantities };
  }, [summaryRows]);
  const selectedLinkable = selectedRows.filter(r => (r.status === "draft" || r.status === "posted") && r.purchase_source_id);
  const selectedDrafts = selectedRows.filter(r => r.status === "draft");
  const canReturnSelected = currentUser.roles.includes("owner") && selectedRows.length > 0
    && selectedRows.length === selectedReceiptIds.length
    && selectedRows.every(r => r.status === "posted" && r.lines.length > 0 && r.lines.every(l => l.inventory_type === "finished"));

  const returnSelectedToDraft = async () => {
    if (!canReturnSelected || !returnDraftReason.trim() || actionBusyRef.current) return;
    actionBusyRef.current = true;
    setActionBusy(true);
    try {
      const result = await coffeeReceiptApi.returnFinishedReceiptsToDraft(selectedReceiptIds, returnDraftReason.trim());
      setReturnDraftOpen(false);
      setReturnDraftReason("");
      setSelectedReceiptIds([]);
      setDetailRow(null);
      await loadList();
      onNotify(`已将 ${result.length} 张正品入库单退回草稿`);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "退回草稿失败");
    } finally {
      actionBusyRef.current = false;
      setActionBusy(false);
    }
  };

  const revAvailability = getReverseActionAvailability({
    canWrite,
    canFinance,
    hasPurchaseSource: !!revTarget?.purchase_source_id,
    status: revTarget?.status ?? "",
  });
  const revIsReversed = revTarget?.status === "reversed";
  const revIsInvoice = !revIsReversed && revMode === "invoice";
  const revTitle = revTarget
    ? revIsReversed
      ? `恢复草稿 · ${revTarget.receipt_no}`
      : revIsInvoice
        ? `冲销发票 · ${revTarget.receipt_no}`
        : `冲销库存 · ${revTarget.receipt_no}`
    : "";
  const revInvoiceConfirmDisabled =
    !canFinance || revInvoiceLoading || selectedInvoiceLinkIds.length === 0 || actionBusy;

  return (
    <div ref={wrapRef} style={{ height: modH, display: "flex", flexDirection: "column", overflow: "hidden" }}>
      <div className="wos-page-header" style={{ marginBottom: 0, flex: "none" }}>
        <div className="wos-page-title-row" style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
          <h1 className="wos-page-title" style={{ margin: 0 }}>
            {mode === "receipts" ? `采购入库 - ${inventoryType === "consumable" ? "耗材" : "正品"}` : "入库记录"}
          </h1>
          <Space size={4}>
            <Tag color="blue" style={{ marginInlineEnd: 0 }}>总数 {listData.total}</Tag>
            <Tag color="default" style={{ marginInlineEnd: 0 }}>草稿 {listData.draft_count}</Tag>
            <Tag color="green" style={{ marginInlineEnd: 0 }}>已入库 {listData.posted_count}</Tag>
            <Tag color={listData.incomplete_finance_count ? "orange" : "green"} style={{ marginInlineEnd: 0 }}>
              财务未完成 {listData.incomplete_finance_count}
            </Tag>
            <Tooltip title="当前筛选范围内已入库采购订单，未取得、部分取得或待确认发票均计入；按采购订单去重">
              <Tag style={{ marginInlineEnd: 0 }} color={listData.missing_invoice_count === undefined ? "default" : listData.missing_invoice_count ? "red" : "green"}>
                缺发票 {loading ? "…" : listData.missing_invoice_count ?? "—"}
              </Tag>
            </Tooltip>
            <Tooltip title="仅统计已确认个人垫付且未足额支付给个人的采购订单，不计公司直接付款">
              <Tag style={{ marginInlineEnd: 0 }} color={listData.missing_personal_payment_count === undefined ? "default" : listData.missing_personal_payment_count ? "orange" : "green"}>
                缺支付到个人 {loading ? "…" : listData.missing_personal_payment_count ?? "—"}
              </Tag>
            </Tooltip>
            {!!listData.unknown_personal_payment_count && <Tag color="orange" style={{ marginInlineEnd: 0 }}>付款待核实 {loading ? "…" : listData.unknown_personal_payment_count}</Tag>}
          </Space>
        </div>
        <div className="wos-header-actions">
          <Button
            className="btn-export"
            disabled={loading || listData.items.length === 0}
            onClick={() => {
              downloadCsv(
                `咖啡采购入库单-第${page}页.csv`,
                ["入库单号", "类型", "入库日期", "采购平台", "平台订单号", "供应商", "商品摘要", "采购金额", "实收数量", "仓库", "入库状态", "发票状态", "付款状态", "备注"],
                listData.items.map((r) => [
                  r.receipt_no,
                  (r.inventory_types ?? []).map((t) => invTypeLabel[t]?.text ?? t).join(" / "),
                  r.receipt_date,
                  r.platform_code ?? "",
                  r.platform_order_no ?? "",
                  r.supplier_name ?? "",
                  r.item_summary ?? "",
                  formatCents(sumCents(r.lines.map((l) => l.line_cost_total)), { grouped: false }),
                  r.total_qty,
                  r.warehouse_name ?? "",
                  receiptStatusLabel[r.status]?.text ?? r.status,
                  r.finance_summary?.invoice_status ?? "",
                  r.finance_summary?.payment_status ?? "",
                  r.note ?? "",
                ]),
              );
            }}
          >
            导出本页 CSV ({listData.items.length})
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => void loadList()}>刷新</Button>

          {canWrite && (
            <>
              <Button
                icon={<UploadOutlined />}
                onClick={() => {
                  setImpWh(uniqueWarehouse(invType==="consumable"?"consumable":"finished"));
                  setImpFiles([]);
                  setImportPackagingWh(undefined);
                  setImpPreview(null);
                  setImpItemType(invType==="consumable"?"consumable":"finished");
                  setImpAutoConfirm(false);
                  setImpError("");
                  setImpAttempted(false);
                  setImpOpen(true);
                }}
              >
                导入入库单
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={openNewForm}>
                新建入库单
              </Button>
            </>
          )}
        </div>
      </div>

      <div className="card receipt-filter-bar" style={{ padding: "8px 12px", marginTop: 0, flex: "none" }}>
        {!inventoryType && <Tabs
          size="small"
          style={{ marginBottom: 0 }}
          activeKey={invType ?? "all"}
          onChange={(k) => {
            setInvType(k === "all" ? undefined : k);
            setPage(1);
          }}
          items={[
            { key: "all", label: "全部" },
            { key: "finished", label: "正品" },
            { key: "consumable", label: "耗材" },
          ]}
        />}
        <Space size={[6, 6]} wrap align="center">
          <Select
            allowClear
            style={{ width: 120 }}
            placeholder="采购平台"
            value={platformCode}
            options={platforms.map((p) => ({ value: p.code, label: p.label }))}
            onChange={(v) => {
              setPlatformCode(v);
              setPage(1);
            }}
          />
          <Select
            allowClear
            style={{ width: 130 }}
            placeholder="收货仓库"
            value={warehouseId}
            options={warehouses.map((w) => ({ value: w.id, label: w.name }))}
            onChange={(v) => {
              setWarehouseId(v);
              setPage(1);
            }}
          />
          <Select
            allowClear
            style={{ width: 100 }}
            placeholder="入库状态"
            value={statusFilter}
            options={[
              { value: "draft", label: "草稿" },
              { value: "posted", label: "已入库" },
              { value: "reversed", label: "已冲销" },
            ]}
            onChange={(v) => {
              setStatusFilter(v);
              setPage(1);
            }}
          />
          <Select
            allowClear
            style={{ width: 110 }}
            placeholder="财务状态"
            value={finFilter}
            options={[
              { value: "completed", label: "已完成" },
              { value: "partial", label: "部分关联" },
              { value: "incomplete", label: "未完成" },
            ]}
            onChange={(v) => {
              setFinFilter(v);
              setPage(1);
            }}
          />
          <DatePicker.RangePicker
            style={{ width: 225 }}
            onChange={(dates) => {
              if (dates && dates[0] && dates[1]) {
                setDateRange([dates[0].format("YYYY-MM-DD"), dates[1].format("YYYY-MM-DD")]);
              } else {
                setDateRange(null);
              }
              setPage(1);
            }}
          />
          <Input.Search
            allowClear
            style={{ width: 210 }}
            placeholder="单号/ERP号/订单号/SKU/供应商/商品"
            value={kw}
            onChange={(e) => {
              setKw(e.target.value);
              if (!e.target.value) {
                setSearch("");
                setPage(1);
              }
            }}
            onSearch={(v) => {
              setSearch(v.trim());
              setPage(1);
            }}
          />
        </Space>
        <div ref={setReceiptSettingsHost} className="receipt-inline-table-controls" />
      </div>

      <div className="card receipt-list-card" style={{ marginTop: 0, flex: "1 1 0", minHeight: 0, overflow: "hidden", display: "flex", flexDirection: "column" }}>
        <div className="receipt-list-scroll">
        <ConfigurableTable<DirectGoodsReceiptDTO>
          tableKey="coffee_purchase_receipt_columns_v2" rows={listData.items} rowKey={r=>r.id} defaultPageSize={0}
          resizable
          settingsHost={receiptSettingsHost}
          hint={false}
          columns={orderedReceiptColumns.map(c=>({key:String(c.title),label:String(c.title),render:()=>null,
            width: typeof c.width==="number" ? c.width : undefined,
            locked:c.title==="入库单号",defaultVisible:!["SKU","货品名称","货品明细"].includes(String(c.title))}))}
          renderTable={(visible, api) => {
            const columns: ColumnsType<DirectGoodsReceiptDTO> = visible.map(def => {
              const base = orderedReceiptColumns.find(c => String(c.title) === def.key)!;
              const width = Math.max(api.widthOf(def.key) ?? 0, Array.from(def.key).length * 16 + 38);
              return {
                ...base,
                key: def.key,
                width,
                title: api.resizeTitle(def.key, String(base.title)),
                onHeaderCell: () => api.headerCellProps(def.key),
              };
            });
            const totalWidth = columns.reduce((sum, col) => sum + (typeof col.width === "number" ? col.width : 140), 0) + (canBatchSelect ? 38 : 0);
            return (
        <Table<DirectGoodsReceiptDTO>
          className="wos-table-compact receipt-list-table"
          size="small"
          rowKey="id"
          loading={loading}
          dataSource={listData.items}
          scroll={{ x: totalWidth }}
          sticky
          pagination={false}
          rowSelection={canBatchSelect ? {
            selectedRowKeys: selectedReceiptIds,
            onSelect: (row) => {
              if (detailIdRef.current !== row.id) void openDetail(row);
            },
            columnWidth: 38,
            onChange: (keys) => setSelectedReceiptIds(keys.map(Number)),
          } : undefined}
          onRow={(r) => ({
            onMouseDown: (e) => { if (e.detail > 1) e.preventDefault(); },
            onDoubleClick: () => editReceipt(r),
            onClick: (e) => {
              if ((e.target as HTMLElement).closest(".ant-table-selection-column")) return;
              if (detailIdRef.current !== r.id) void openDetail(r);
            },
          })}
          rowClassName={(r) => (detailRow?.id === r.id ? "ant-table-row-selected" : "")}
          columns={columns}
        />
            );
          }} />
        </div>
        <div className="receipt-list-pagination" style={{ gap: 12, flexWrap: "wrap", alignItems: "center" }}>
          {mode === "receipts" && canBatchSelect && (
            <Space size={[12, 4]} wrap aria-live="polite">
              <Tag color="blue">已选 {selectedRows.length} 张</Tag>
              <span>{selectedRows.length ? "已选采购金额合计" : "当前页采购金额合计"} <strong style={{ color: selectedRows.length ? "var(--brand-primary)" : undefined }}>¥{summaryTotals.amount.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</strong></span>
              <span>{selectedRows.length ? "已选实收数量合计" : "当前页实收数量合计"} <strong style={{ color: selectedRows.length ? "var(--brand-primary)" : undefined }}>{
                Object.entries(summaryTotals.quantities).length
                  ? Object.entries(summaryTotals.quantities).map(([unit, qty]) =>
                    qty.toLocaleString("zh-CN", { maximumFractionDigits: 4 }) + " " + unit).join(" · ")
                  : "0"
              }</strong></span>
            </Space>
          )}
          {canBatchSelect && (
            <Space size={6}>
              {canClaimInvoice && (
                <Tooltip title={selectedRows.length > 0 && selectedLinkable.length === 0 ? "所选采购单暂无可关联发票，请核对采购金额和已关联金额" : undefined}>
                  <span>
                    <Button size="small" type="primary" disabled={!selectedLinkable.length} onClick={() => {
                      if (!selectedLinkable.length) return;
                      setClaimReceipts(selectedLinkable);
                    }}>关联发票{selectedLinkable.length ? `（已选 ${selectedLinkable.length}）` : "（无可关联单据）"}</Button>
                  </span>
                </Tooltip>
              )}
              {canWrite && selectedDrafts.length > 0 && (
                <Popconfirm
                  title={`确认将所选 ${selectedDrafts.length} 张草稿入库？`}
                  description={receiptConfirmationText(selectedDrafts, true)}
                  onConfirm={() => void confirmSelectedDrafts()}
                >
                  <Button size="small" type="primary" disabled={actionBusy}>确认入库（{selectedDrafts.length} 张草稿）</Button>
                </Popconfirm>
              )}
              {canReturnSelected && <Button size="small" disabled={actionBusy} onClick={() => setReturnDraftOpen(true)}>
                退回草稿（{selectedRows.length} 张）
              </Button>}
              {!!selectedReceiptIds.length && <Button size="small" onClick={() => setSelectedReceiptIds([])}>取消选择</Button>}
            </Space>
          )}
          <Pagination style={{ marginLeft: "auto" }} size="small" current={page} pageSize={50} total={listData.total}
            showSizeChanger={false} showTotal={(total) => `共 ${total} 条`} onChange={setPage} />
        </div>
      </div>

      <Modal open={!!splitTarget} title={`拆分草稿 · ${splitTarget?.receipt_no || ""}`}
        onCancel={() => !splitting && setSplitTarget(null)} onOk={() => void splitDraft()}
        okText="拆分为新草稿" confirmLoading={splitting} width={760}>
        <Alert type="info" showIcon style={{ marginBottom: 12 }} message="填写要拆到新草稿的数量；原单保留剩余数量。两张单仍关联同一采购订单及发票，拆分不会增加或扣减库存。" />
        <Table<DirectGoodsReceiptLineDTO> size="small" pagination={false} rowKey="id" dataSource={splitTarget?.lines || []}
          columns={[
            { title: "商品", render: (_, line) => `${line.sku_code} · ${line.item_name}` },
            { title: "原数量", width: 120, render: (_, line) => `${line.qty_received} ${displayInventoryUnit(line.uom_code)}` },
            { title: "拆出数量", width: 170, render: (_, line) => <Input type="number" min="0" max={line.qty_received} step="any" value={splitQuantities[line.id] ?? ""} placeholder="0" onChange={e => setSplitQuantities(prev => ({ ...prev, [line.id]: e.target.value }))} /> },
          ]} />
      </Modal>

      <Modal open={returnDraftOpen} title={`退回 ${selectedRows.length} 张正品入库单`}
        onCancel={() => !actionBusy && setReturnDraftOpen(false)} onOk={() => void returnSelectedToDraft()}
        okText="确认退回草稿" confirmLoading={actionBusy} okButtonProps={{ disabled: !returnDraftReason.trim() }}>
        <Alert type="warning" showIcon message="退回将冲回原入库库存，保留单据和发票关联；全部成功后才能完成。" />
        <Input.TextArea style={{ marginTop: 12 }} rows={3} maxLength={500} value={returnDraftReason}
          onChange={e => setReturnDraftReason(e.target.value)} placeholder="请输入退回原因" />
      </Modal>

      <Modal open={!!postedEdit} title={(postedEdit?.status === "reversed" ? "编辑已冲销单据 · " : "编辑已入库单据 · ") + (postedEdit?.receipt_no || "")}
        onCancel={()=>!postedSaving && setPostedEdit(null)} onOk={()=>void savePostedNote()} confirmLoading={postedSaving}>
        <Alert type="info" showIcon message={postedEdit?.status === "reversed" ? "已冲销单据可补充修改备注。" : "已入库单据可修改下单日期和备注。数量、仓库和成本变更需通过冲销或成本更正处理。"} style={{marginBottom:12}} />
        <div style={{ marginBottom: 12 }}>下单日期 <Input type="date" value={postedOrderDate} onChange={e => setPostedOrderDate(e.target.value)} style={{ width: 180, marginLeft: 12 }} /></div>
        <Input.TextArea value={postedNote} maxLength={500} rows={5} onChange={e=>setPostedNote(e.target.value)} />
      </Modal>
      {/* 新建 / 编辑入库单 Modal */}
      <Modal centered
        open={formOpen}
        title={editingPostedConsumable ? "编辑采购入库单（已入库耗材）" : editingId ? "编辑采购入库单（草稿）" : "新建采购入库单"}
        width={900}
        maskClosable={!saving}
        onCancel={() => !saving && setFormOpen(false)}
        footer={
          <Space>
            <Button disabled={saving} onClick={() => setFormOpen(false)}>取消</Button>
            {editingPostedConsumable ? <Popconfirm title="保存更正并同步库存？" description="系统将检查原批次，并在同一事务中冲回原入库、按更正后的信息重新入库。" onConfirm={() => void saveForm(false)}><Button type="primary" loading={saving}>保存更正</Button></Popconfirm> : <>
              <Button loading={saving} onClick={() => void saveForm(false)}>保存草稿</Button>
              <Button type="primary" loading={saving} onClick={() => void saveForm(true)}>确认入库（按实收数量增加库存）</Button>
            </>}
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={editingPostedConsumable ? "更正已入库单据时，系统会核对原批次并同步库存。已被消耗的批次或已记账单据不能直接更正。采购平台、订单号及付款信息请保持不变。" : "商品实际到仓后登记：系统按实收数量增加库存；确认入库后自动核对公共财务（个人垫付/报销/发票/付款）。"}
        />
        <div style={{ fontWeight: 600, marginBottom: 8 }}>1. 采购来源信息（同平台+同订单号自动复用，保留前导零）</div>
        <div style={{ display: "grid", gridTemplateColumns: "150px 1fr 190px 140px", gap: 10, marginBottom: 10 }}>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>采购平台 *</div>
            <Select disabled={editingPostedConsumable} style={{ width: "100%" }} value={fPlatform} options={platforms.map((p) => ({ value: p.code, label: p.label }))} onChange={setFPlatform} />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>平台订单号 *</div>
            <Input disabled={editingPostedConsumable} placeholder="输入平台原始订单号" value={fOrderNo} onChange={(e) => setFOrderNo(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>付款人（往来主体）</div>
            <Select
              allowClear
              showSearch
              optionFilterProp="label"
              style={{ width: "100%" }}
              placeholder="选择付款人"
              disabled={editingPostedConsumable}
              value={fPayerId}
              options={parties.map((p) => ({ value: p.id, label: p.name }))}
              onChange={setFPayerId}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>实付金额（可选）</div>
            <Input disabled={editingPostedConsumable} placeholder="0.00" value={fPaidAmount} onChange={(e) => setFPaidAmount(e.target.value)} />
          </div>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 160px 160px", gap: 10, marginBottom: 14 }}>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>店铺 / 供应商名称</div>
            <Input disabled={editingPostedConsumable} placeholder="如：河北鸿鲲食品有限公司" value={fSupplierName} onChange={(e) => setFSupplierName(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>下单日期</div>
            <Input type="date" value={fOrderDate} onChange={(e) => setFOrderDate(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>付款日期</div>
            <Input disabled={editingPostedConsumable} type="date" value={fPaidAt} onChange={(e) => setFPaidAt(e.target.value)} />
          </div>
        </div>

        <div style={{ fontWeight: 600, marginBottom: 8 }}>2. 收货信息</div>
        {formKind !== "consumable" && <Space wrap style={{ marginBottom: 8 }}>
          <span>耗材扣减仓</span>
          <Select aria-label="耗材扣减仓" allowClear style={{ width: 220 }} value={formPackagingWh}
            options={packagingWarehouseOptions} onChange={setFormPackagingWh}
            placeholder="不选则按耗材所属仓" />
        </Space>}
        <div style={{ display: "grid", gridTemplateColumns: "160px 210px 190px 1fr", gap: 10, marginBottom: 14 }}>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>到货日期 *</div>
            <Input type="date" value={fReceiptDate} onChange={(e) => setFReceiptDate(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>收货仓库 *</div>
            <Select
              style={{ width: "100%" }}
              placeholder="选商品自动带出，或先选仓"
              value={fWarehouseId}
              allowClear
              options={eligibleWarehouses(formKind).map(w=>({value:w.id,label:w.name}))}
              onChange={v=>{
                if(fLines.some(l=>l.item_id && !items.some(i=>i.id===l.item_id && receivingId(i,warehouses)===v))){
                  onNotify("请先清除已选商品，再切换收货仓"); return;
                }
                setFWarehouseId(v);
              }}
            />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>ERP 入库单号（可选）</div>
            <Input placeholder="如：RK202608310001" value={fErpNo} onChange={(e) => setFErpNo(e.target.value)} />
          </div>
          <div>
            <div style={{ fontSize: 12, color: "#595959", marginBottom: 4 }}>备注（可选）</div>
            <Input placeholder="收货备注" value={fNote} onChange={(e) => setFNote(e.target.value)} />
          </div>
        </div>

        <div style={{ fontWeight: 600, marginBottom: 6 }}>3. 实收商品明细（按所属逻辑仓筛选）{items.some(i=>i.logical_warehouse_id===undefined) && <Tag color="orange">云端未升级，按既定仓名匹配</Tag>}</div>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 68px 110px 56px 115px 60px", gap: 8, padding: "4px 0", fontSize: 12, color: "#8c8c8c", borderBottom: "1px solid #f0f0f0", marginBottom: 8 }}>
          <span>商品 (SKU) *</span>
          <span>类型</span>
          <span>实收数量 *</span>
          <span>单位</span>
          <span>入库单价（选填）</span>
          <span>操作</span>
        </div>
        {fLines.map((ln, idx) => {
          const matchedItem = items.find((i) => i.id === ln.item_id);
          return (
            <div key={idx} style={{ display: "grid", gridTemplateColumns: "1fr 68px 110px 56px 115px 60px", gap: 8, alignItems: "center", marginBottom: 8 }}>
              <Select
                showSearch
                optionFilterProp="label"
                style={{ width: "100%" }}
                placeholder="选择咖啡货品（SKU）"
                value={ln.item_id}
                allowClear
                options={itemOptions}
                onChange={(v) => {
                  const it = items.find((x) => x.id === v);
                  if (it) setFWarehouseId(receivingId(it, warehouses));
                  setFLines((prev) =>
                    prev.map((x, i) =>
                      i === idx ? { ...x, item_id: v, inventory_type: it?.item_type, unit_cost: it?.latest_purchase_unit_cost || "0" } : x,
                    ),
                  );
                }}
              />
              <div>
                <Tag color={invTypeLabel[matchedItem?.item_type ?? "finished"]?.color} style={{ marginInlineEnd: 0 }}>
                  {matchedItem ? invTypeLabel[matchedItem.item_type]?.text : "—"}
                </Tag>
              </div>
              <Input
                placeholder="数量"
                value={ln.qty_received}
                onChange={(e) => setFLines((prev) => prev.map((x, i) => (i === idx ? { ...x, qty_received: e.target.value } : x)))}
              />
              <span style={{ fontSize: 12, color: "#8c8c8c" }}>{matchedItem?.uom_code || "PCS"}</span>
              <Input
                placeholder="入库单价"
                value={ln.unit_cost}
                onChange={(e) => setFLines((prev) => prev.map((x, i) => (i === idx ? { ...x, unit_cost: e.target.value } : x)))}
              />
              <Button
                danger
                size="small"
                disabled={fLines.length <= 1}
                onClick={() => setFLines((prev) => prev.filter((_, i) => i !== idx))}
              >
                删除
              </Button>
            </div>
          );
        })}
        <Button size="small" icon={<PlusOutlined />} onClick={() => setFLines((p) => [...p, { item_id: undefined, qty_received: "1", unit_cost: "0", note: "" }])}>
          添加商品行
        </Button>

        <div style={{ fontWeight: 600, marginTop: 14, marginBottom: 8 }}>4. 凭证附件（订单/支付/物流/ERP单据）</div>
        <Space wrap>
          <FileUploadButton title="上传凭证附件" disabled={!entityId} multiple onFiles={async files => {
            if (!entityId) return;
            const failures: string[] = [];
            for (const f of files) {
              try {
                const fid = await uploadEvidenceFile(entityId, f);
                setFEvIds(prev => prev.includes(fid) ? prev : [...prev, fid]);
              } catch (err) { failures.push(f.name + "：" + (err instanceof Error ? err.message : "上传失败")); }
            }
            onNotify(failures.length ? failures.join("；") : "附件已归档");
          }}>上传凭证附件</FileUploadButton>
          {fEvIds.map((fid) => (
            <Tag key={fid} closable onClose={() => setFEvIds((prev) => prev.filter((x) => x !== fid))}>
              凭证 #{fid}
            </Tag>
          ))}
        </Space>
      </Modal>

      {/* 导入 ERP 采购入库单 Modal */}
      <Modal
        centered
        open={impOpen}
        title="导入 ERP 采购入库单（CSV / Excel）"
        width={920}
        maskClosable={!impBusy}
        onCancel={() => !impBusy && setImpOpen(false)}
        footer={
          <Space>
            <Button disabled={impBusy} onClick={() => setImpOpen(false)}>关闭</Button>
            <Button disabled={impBusy} onClick={async()=>{
              if(!validateImport(true)||!entityId||!impWh)return;
              setImpBusy(true);setImpError("");
              try{
                setImpPreview(await importErpGoodsReceipts({entity_id:entityId,warehouse_id:impWh,
                  packaging_warehouse_id:impAutoConfirm&&impItemType==="finished"?importPackagingWh:undefined,
                  dry_run:true,auto_confirm:impAutoConfirm,item_type:impItemType,file:impFiles[0]}));
              }catch(e){setImpError(e instanceof Error?e.message:"解析失败")}
              finally{setImpBusy(false)}
            }}>预览单份文件</Button>
            <Button type="primary" loading={impBusy} disabled={impBusy}
              onClick={async()=>{
                if(!validateImport(false)||!entityId||!impWh)return;
                setImpBusy(true);setImpError("");
                try{
                  if (isSharedQueueAvailable()) {
                    await submitStructuredImport("purchase_inbound",impFiles,{entity_id:entityId,
                      warehouse_id:impWh,packaging_warehouse_id:impAutoConfirm&&impItemType==="finished"?importPackagingWh:undefined,
                      item_type:impItemType,auto_confirm:impAutoConfirm});
                    setImpOpen(false);setImpFiles([]);setImpPreview(null);
                    onNotify("后台已接收采购文件，可在顶部查看处理结果");
                  } else {
                    for (const f of impFiles) {
                      await importErpGoodsReceipts({
                        entity_id: entityId,
                        warehouse_id: impWh,
                        packaging_warehouse_id: impAutoConfirm && impItemType === "finished" ? importPackagingWh : undefined,
                        dry_run: false,
                        auto_confirm: impAutoConfirm,
                        item_type: impItemType,
                        file: f,
                      });
                    }
                    setImpOpen(false);setImpFiles([]);setImpPreview(null);
                    onNotify(`已完成 ${impFiles.length} 份采购入库文件导入`);
                  }
                  await loadList();
                }catch(e){setImpError(e instanceof Error?e.message:"导入失败")}
                finally{setImpBusy(false)}
              }}>提交后台导入</Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="可批量选择文件并提交后台处理。未设置逻辑仓的货品将在导入时关联至所选仓库；已关联其他仓库的货品会提示冲突。勾选自动确认才会增加库存。单份文件可先预览。"
        />
        {impError && <Alert type="error" showIcon message={impError} style={{marginBottom:12}} />}
        <Space wrap style={{ marginBottom: 12 }}>
          <Select disabled={impBusy} value={impItemType} style={{width:150}} onChange={v=>{setImpItemType(v);setImpWh(uniqueWarehouse(v));setImpPreview(null);}} options={[{value:"finished",label:"正品采购"},{value:"consumable",label:"耗材采购"}]}/>
          <Select
            style={{ width: 220 }}
            disabled={impBusy}
            placeholder="选择收货仓库（必填）"
            value={impWh}
            status={impAttempted && !impWh ? "error" : undefined}
            notFoundContent="当前主体没有已启用的仓库，请先维护仓库档案"
            options={importWarehouses.map(w=>({value:w.id,label:w.name}))}
            onChange={v=>{setImpWh(v);setImpPreview(null);setImpError("");setImpAttempted(false);}}
          />
          {impItemType === "finished" && impAutoConfirm && <Select aria-label="耗材扣减仓" allowClear disabled={impBusy}
            style={{ width: 220 }} value={importPackagingWh} options={packagingWarehouseOptions}
            onChange={v=>{setImportPackagingWh(v);setImpPreview(null);}} placeholder="耗材扣减仓（可选）" />}
          <Checkbox checked={impAutoConfirm} disabled={impBusy} onChange={(e) => setImpAutoConfirm(e.target.checked)}>
            导入后自动确认入库（按实收数量增加库存）
          </Checkbox>
        </Space>
        {entityId && importWarehouses.length===0 && <Alert type="warning" showIcon
          message="当前主体没有已启用的仓库，请先维护仓库档案。" style={{marginBottom:12}} />}
        <FileDropZone multiple accept=".csv,.xlsx" disabled={impBusy} files={impFiles} onFiles={files => {
          setImpFiles(files);setImpPreview(null);setImpError("");setImpAttempted(false);
          if(files.length===1&&/耗材/.test(files[0].name)){setImpItemType("consumable");if(impItemType!=="consumable"||!impWh)setImpWh(uniqueWarehouse("consumable"));}
          else if(files.length===1&&/正品|货品/.test(files[0].name)){setImpItemType("finished");if(impItemType!=="finished"||!impWh)setImpWh(uniqueWarehouse("finished"));}
        }}/>

        {impBusy && <Alert type="info" showIcon message="正在归档原件或解析处理，请稍候。" style={{marginTop:12}} />}
        {impPreview && (
          <>
            <Space style={{ marginBottom: 8 }}>
              <Tag color="blue">总明细 {impPreview.total_rows} 行</Tag>
              <Tag color="green">新增入库单 {impPreview.new_count} 张</Tag>
              <Tag color="default">跳过重复 {impPreview.duplicate_count} 张</Tag>
            </Space>
            <Table
              size="small"
              rowKey="platform_order_no"
              dataSource={impPreview.items}
              pagination={{ pageSize: 10 }}
              columns={[
                {
                  title: "状态",
                  width: 85,
                  render: (_, r) => <Tag color={r.status === "new" ? "green" : "default"}>{r.status === "new" ? "待导入" : "重复跳过"}</Tag>,
                },
                { title: "系统入库单号", dataIndex: "system_receipt_no", width: 150 },
                { title: "日期", dataIndex: "receipt_date", width: 105 },
                { title: "平台", dataIndex: "platform_code", width: 70 },
                { title: "平台订单号", dataIndex: "platform_order_no", width: 185 },
                { title: "往来单位", dataIndex: "supplier_name", ellipsis: true },
                { title: "明细数", dataIndex: "line_count", width: 70, align: "right" },
                { title: "总数量", dataIndex: "total_qty", width: 80, align: "right" },
                { title: "采购总额", dataIndex: "total_amount", width: 95, align: "right" },
              ]}
            />
          </>
        )}
      </Modal>

      {/* 可拖动分隔条：DIY 调整明细区高度，双击恢复自动比例 */}
      <div className="receipt-splitter" role="separator" aria-orientation="horizontal" tabIndex={0}
        aria-label="调整下方明细区高度" title="拖动调整下方明细区高度，双击恢复自动高度"
        onPointerDown={startSplitDrag} onPointerMove={moveSplitDrag} onPointerUp={endSplitDrag} onPointerCancel={endSplitDrag}
        onDoubleClick={() => { setDetailHeight(null); persistDetailHeight(null); }}
        onKeyDown={(event) => {
          if (event.key !== "ArrowUp" && event.key !== "ArrowDown") return;
          event.preventDefault();
          const next = clampDetailHeight(detailH + (event.key === "ArrowUp" ? 16 : -16));
          setDetailHeight(next);
          persistDetailHeight(next);
        }}>
        <span className="receipt-splitter-grip" aria-hidden="true" />
      </div>

      {/* 入库单详情固定在列表下方；完整单据信息不挤占商品表格 */}
      <div className="card" style={{ marginTop: 0, padding: "6px 12px 8px", height: detailH, flex: "none", display: "flex", flexDirection: "column", overflow: "hidden" }}>
        <div style={{ flex: 1, minHeight: 0, overflow: "auto" }}>
        {detailRow ? (
          <>


            <Tabs key={detailRow.id} activeKey={detailTab} onChange={setDetailTab}
              size="small"
              tabBarExtraContent={{
                left: <strong className="receipt-detail-title">入库单明细 · <span className="mono">{detailRow.receipt_no}</span></strong>,
                right: <span className="receipt-detail-hint">单击切换明细 · 双击修改入库单</span>,
              }}
              tabBarStyle={{ marginBottom: 6 }}
              items={[
                {
                  key: "lines",
                  label: "商品明细 (" + detailRow.lines.length + ")",
                  children: (
                    <Table<DirectGoodsReceiptLineDTO>
                      className="wos-table-compact"
                      size="small"
                      rowKey="id"
                      pagination={false}
                      dataSource={detailRow.lines}
                      scroll={{ x: 800 }}
                      columns={[
                        { title: "行号", dataIndex: "line_no", width: 60 },
                        { title: "SKU", dataIndex: "sku_code", width: 140 },
                        { title: "商品名称", dataIndex: "item_name" },
                        {
                          title: "库存类型",
                          width: 90,
                          render: (_, r) => <Tag color={invTypeLabel[r.inventory_type]?.color}>{invTypeLabel[r.inventory_type]?.text}</Tag>,
                        },
                        { title: "实收数量", dataIndex: "qty_received", align: "right", width: 95 },
                        { title: "单位", dataIndex: "uom_code", width: 64, render: (code: string) => displayInventoryUnit(code) },
                        { title: "入库单价", dataIndex: "unit_cost", align: "right", width: 108 },
                        { title: "入库金额", dataIndex: "line_cost_total", align: "right", width: 112 },
                        { title: "操作", width: 105, render: (_, line) =>
                          currentUser.roles.includes("owner") && detailRow.status === "posted" && line.inventory_type === "finished" && detailRow.purchase_source_id ?
                          <Button type="link" size="small" onClick={() => {
                            let next = "";
                            Modal.confirm({
                              title: "更正实收数量 · " + line.sku_code,
                              content: <Space direction="vertical">
                                <span>原数量 {line.qty_received}，入库金额 ¥{line.line_cost_total} 保持不变。</span>
                                <Input placeholder="填写实际数量" onChange={e => { next = e.target.value.trim(); }} />
                                <span>确认后重算单价、库存及关联耗材。已记账销售将自动过账差额凭证。历史包装费用请单独核对。</span>
                              </Space>,
                              okText: "确认更正并调整成本", cancelText: "取消",
                              onOk: async () => {
                                try {
                                  if (!Number.isFinite(Number(next)) || Number(next) <= 0) throw new Error("请填写有效数量");
                                  const saved = await coffeeReceiptApi.correctQuantity(detailRow.purchase_source_id!, detailRow.id, line, next);
                                  if (detailIdRef.current === saved.id) await openDetail(saved);
                                  void loadList();
                                  onNotify("已更正数量并重算关联成本");
                                } catch (e) { onNotify(e instanceof Error ? e.message : "更正失败"); throw e; }
                              },
                            });
                          }}>更正数量</Button> : null },
                      ]}
                    />
                  ),
                },
                {
                  key: "packaging",
                  label: (() => {
                    if (!detailPackaging) return "关联耗材出库";
                    if (detailRow.status === "draft" && detailPackaging.requirements.length > 0) {
                      return (
                        <Space size={4}>
                          <span>耗材预检</span>
                          <Tag color={detailPackaging.ready_to_confirm ? "green" : "red"} style={{ marginInlineEnd: 0 }}>
                            {detailPackaging.ready_to_confirm ? "充足" : "库存不足"}
                          </Tag>
                        </Space>
                      );
                    }
                    return `关联耗材出库 (${detailPackaging.linked_issues.length})`;
                  })(),
                  children: detailLoading ? "正在核对耗材…" : detailRow.status === "draft" ? (
                    detailPackaging && detailPackaging.requirements.length > 0 ? (
                      <div>
                        <Alert
                          type={detailPackaging.ready_to_confirm ? "success" : "warning"}
                          showIcon
                          style={{ marginBottom: 8 }}
                          message={
                            detailPackaging.ready_to_confirm
                              ? `关联耗材库存充足（截至 ${detailRow.receipt_date}），确认入库时将自动生成对应的耗材出库单并扣减耗材库存。`
                              : `关联耗材库存不足（截至 ${detailRow.receipt_date}），当前无法确认入库，请先完成耗材入库并确保耗材入库日期不晚于成品入库日期。`
                          }
                        />
                        <Table<DirectReceiptPackagingRequirementDTO>
                          className="wos-table-compact"
                          size="small"
                          rowKey={(r) => `${r.consumable_item_id}-${r.warehouse_id ?? 0}`}
                          pagination={false}
                          loading={detailLoading}
                          dataSource={detailPackaging.requirements}
                          scroll={{ x: 860 }}
                          columns={[
                            { title: "耗材 SKU", dataIndex: "sku_code", width: 150 },
                            { title: "耗材名称", dataIndex: "item_name", width: 210, ellipsis: true },
                            { title: "耗材仓", dataIndex: "warehouse_name", width: 120, render: (v: string) => v || "未设置" },
                            { title: "需扣减", dataIndex: "required_qty", align: "right", width: 85 },
                            { title: `截止 ${detailRow.receipt_date} 可用`, dataIndex: "available_on_date", align: "right", width: 130 },
                            { title: "总库存", dataIndex: "total_on_hand", align: "right", width: 85 },
                            { title: "缺口", dataIndex: "shortage_qty", align: "right", width: 85, render: (v: string) => (Number(v) > 0 ? <strong style={{ color: "#cf1322" }}>{v}</strong> : "0") },
                            {
                              title: "校验状态",
                              width: 115,
                              render: (_, r) => {
                                if (r.warehouse_unassigned) return <Tag color="red">未设耗材仓</Tag>;
                                if (r.date_mismatch) return <Tag color="orange">耗材日期偏晚</Tag>;
                                if (Number(r.shortage_qty) > 0) return <Tag color="red">库存不足</Tag>;
                                return <Tag color="green">库存充足</Tag>;
                              },
                            },
                            { title: "关联成品", width: 140, ellipsis: true, render: (_, r) => r.finished_skus.join("、") },
                          ]}
                        />
                      </div>
                    ) : (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="该草稿未涉及需要扣减的包材配方" />
                    )
                  ) : detailPackaging && detailPackaging.linked_issues.length > 0 ? (
                    <Table<InventoryIssueDTO>
                      className="wos-table-compact"
                      size="small"
                      rowKey="id"
                      pagination={false}
                      loading={detailLoading}
                      dataSource={detailPackaging.linked_issues}
                      scroll={{ x: 860 }}
                      columns={[
                        { title: "耗材出库单号", dataIndex: "issue_no", width: 165 },
                        { title: "出库日期", dataIndex: "issue_date", width: 105 },
                        { title: "耗材仓", dataIndex: "warehouse_name", width: 120 },
                        { title: "耗材 SKU / 名称", render: (_, r) => `${r.sku_code} ${r.item_name}` },
                        { title: "领用数量", dataIndex: "qty", align: "right", width: 90 },
                        {
                          title: "FIFO 成本",
                          dataIndex: "total_cost",
                          align: "right",
                          width: 100,
                          render: (v?: string | null) => (v != null ? `¥${v}` : "—"),
                        },
                        { title: "状态", width: 80, render: (_, r) => <Tag color={r.status === "reversed" ? "red" : r.status === "confirmed" ? "green" : "default"}>{r.status === "reversed" ? "已冲销" : r.status === "confirmed" ? "已确认" : "草稿"}</Tag> },
                        { title: "备注", dataIndex: "note", ellipsis: true },
                      ]}
                    />
                  ) : (
                    <Empty
                      image={Empty.PRESENTED_IMAGE_SIMPLE}
                      description={
                        detailRow.inventory_types.includes("finished")
                          ? "该入库单暂无自动生成的耗材出库单（历史入库单在配置耗材配方前过账，未自动领用）"
                          : "非成品入库单，无需扣减耗材"
                      }
                    />
                  ),
                },
                {
                  key: "receipt-info",
                  label: "单据信息",
                  children: (
                    <Descriptions className="wos-desc-compact" size="small" bordered column={3} style={{ marginBottom: 6 }}>
                      <Descriptions.Item label="系统入库单号"><span className="mono">{detailRow.receipt_no}</span></Descriptions.Item>
                      <Descriptions.Item label="来源入库单号">{detailRow.erp_receipt_no && !detailRow.erp_receipt_no.startsWith("PUR-") ? detailRow.erp_receipt_no : "—"}</Descriptions.Item>
                      <Descriptions.Item label="入库状态">
                        <Tag color={receiptStatusLabel[detailRow.status]?.color}>{receiptStatusLabel[detailRow.status]?.text}</Tag>
                      </Descriptions.Item>
                      <Descriptions.Item label="采购平台 / 订单号">
                        {detailRow.platform_label} · <span className="mono">{detailRow.platform_order_no || "—"}</span>
                      </Descriptions.Item>
                      <Descriptions.Item label="到货日期">{detailRow.receipt_date}</Descriptions.Item>
                      <Descriptions.Item label="财务核对">
                        {detailRecon ? renderFinanceStatusTag(detailRecon.summary) : "—"}
                      </Descriptions.Item>
                    </Descriptions>
                  ),
                },
                {
                  key: "movements",
                  label: `库存流水 (${detailMovements.length})`,
                  children: (
                    <Table
                      className="wos-table-compact"
                      size="small"
                      rowKey="id"
                      pagination={false}
                      loading={detailLoading}
                      dataSource={detailMovements}
                      columns={[
                        { title: "流水号", dataIndex: "movement_no", width: 170 },
                        { title: "业务日期", dataIndex: "movement_date", width: 110 },
                        { title: "流水类型", width: 100, render: (_, r) => movementTypeText[r.movement_type] ?? r.movement_type },
                        { title: "数量变动", dataIndex: "qty_delta", align: "right", width: 100 },
                        { title: "备注", dataIndex: "note" },
                      ]}
                    />
                  ),
                },
                {
                  key: "finance",
                  label: "财务核对",
                  children: detailRecon ? (
                    <div>
                      <Space wrap size={10} align="center" style={{ marginBottom: 8 }}>
                        <span>采购金额 <strong className="mono-num">¥{detailRecon.summary.purchase_cost_amount ?? "—"}</strong></span>
                        <span>已关联发票 <strong className="mono-num">¥{detailRecon.summary.invoice_amount ?? "—"}</strong></span>
                        {(() => {
                          const costCents = centsOf(Number(detailRecon.summary.purchase_cost_amount ?? 0));
                          const invCents = centsOf(Number(detailRecon.summary.invoice_amount ?? 0));
                          const diffCents = invCents - costCents;
                          const matched = detailRecon.summary.invoice_status === "linked" && diffCents === 0 && !detailRecon.summary.red_offset_exceeded;
                          return (
                            <BalanceStatusBadge
                              size="large"
                              isZero={matched}
                              label={
                                matched
                                  ? "发票差额 ¥0.00（已全额匹配）"
                                  : `发票与采购差额 ${diffCents > 0 ? "+" : ""}¥${(diffCents / 100).toFixed(2)}（${invStatusText[detailRecon.summary.invoice_status] ?? detailRecon.summary.invoice_status}）`
                              }
                            />
                          );
                        })()}
                        {canClaimInvoice && (detailRow.status === "posted" || detailRow.status === "draft") && detailRecon.summary.purchase_cost_amount && detailRecon.summary.invoice_amount && Number(detailRecon.summary.purchase_cost_amount) !== Number(detailRecon.summary.invoice_amount) && (
                          <Popconfirm title="确认按已到票金额修正采购成本？" description="请确认已全部到票且差额属于采购成本。草稿将按原明细金额比例分摊，已入库单据将重算关联批次与出库成本。归档期(<2026-10)总账保持只读。实际付款和原始凭证不变。" onConfirm={async () => {
                            if (correctingCost || !detailRow.purchase_source_id) return;
                            setCorrectingCost(true);
                            try {
                              await coffeeReceiptApi.correctPurchaseCost(detailRow.purchase_source_id, detailRecon.summary.purchase_cost_amount!, detailRecon.summary.invoice_amount!);
                              onNotify("采购成本已修正，关联批次成本已重算");
                              await openDetail(detailRow);
                              await loadList();
                            } catch (e) { onNotify(e instanceof Error ? e.message : "采购成本修正失败"); }
                            finally { setCorrectingCost(false); }
                          }}>
                            <Button size="small" type="primary" loading={correctingCost}>按发票修正采购金额</Button>
                          </Popconfirm>
                        )}
                      </Space>
                      <Space style={{ marginBottom: 6 }}>
                        <Button size="small" icon={<ReloadOutlined />} loading={actionBusy} onClick={() => void refreshRecon()}>
                          重新核对
                        </Button>
                        {canClaimInvoice && (detailRow.status === "draft" || detailRow.status === "posted") && detailRow.purchase_source_id && (
                          <Button size="small" type="primary" onClick={() => setClaimReceipts([detailRow])}>
                            关联发票
                          </Button>
                        )}
                        {canFinance && (
                          <Button
                            size="small"
                            type={canClaimInvoice ? "default" : "primary"}
                            onClick={() => {
                              setLinkModalOpen(true);
                              void searchCandidates(linkKind, "");
                            }}
                          >
                            关联现有财务记录
                          </Button>
                        )}
                      </Space>
                      <Table
                        className="wos-table-compact"
                        size="small"
                        rowKey="item"
                        pagination={false}
                        style={{ marginBottom: 8 }}
                        dataSource={[
                          { item: "个人垫付款", status: paStatusText[detailRecon.summary.personal_advance_status] ?? detailRecon.summary.personal_advance_status },
                          { item: "报销申请", status: expStatusText[detailRecon.summary.expense_status] ?? detailRecon.summary.expense_status },
                          { item: "取得发票", status: invStatusText[detailRecon.summary.invoice_status] ?? detailRecon.summary.invoice_status },
                          { item: "实际付款", status: payStatusText[detailRecon.summary.payment_status] ?? detailRecon.summary.payment_status },
                          { item: "支付到个人", status: personalPayStatusLabel[detailRecon.summary.personal_payment_status ?? "unknown"].text },
                        ]}
                        columns={[
                          { title: "核对项", dataIndex: "item", width: 180 },
                          {
                            title: "当前状态（来自公共财务真实数据）",
                            dataIndex: "status",
                            render: (v: string) => (
                              <Tag color={v === "不适用" ? "default" : v.includes("已") ? "green" : v.includes("待") || v.includes("审") || v.includes("部分") ? "orange" : "red"}>
                                {v}
                              </Tag>
                            ),
                          },
                        ]}
                      />
                      <div style={{ fontWeight: 600, fontSize: 12, marginBottom: 4 }}>已匹配 / 候选公共财务记录</div>
                      <Table
                        className="wos-table-compact"
                        size="small"
                        rowKey="id"
                        pagination={false}
                        dataSource={detailRecon.links}
                        locale={{ emptyText: "暂未匹配到公共财务记录（显示未完成）" }}
                        columns={[
                          { title: "类型", width: 110, render: (_, r) => linkKindLabel[r.link_kind] ?? r.link_kind },
                          { title: "单号", dataIndex: "doc_no", width: 150 },
                          { title: "日期", dataIndex: "doc_date", width: 105 },
                          { title: "往来单位/人员", dataIndex: "party_name", width: 150, ellipsis: true },
                          { title: "金额", dataIndex: "amount", align: "right", width: 95 },
                          { title: "财务实时状态", dataIndex: "live_status_label", width: 110 },
                          { title: "匹配依据", dataIndex: "match_basis", ellipsis: true },
                          {
                            title: "操作",
                            width: 140,
                            render: (_, r) =>
                              canFinance ? (
                                <Space size={0}>
                                  {r.status === "pending_confirm" && r.match_mode === "manual" && Number(r.linked_amount) === 0 ? <Tag>仅留档</Tag> : r.status === "pending_confirm" && (
                                    <Button size="small" type="link" disabled={actionBusy} onClick={() => void confirmPendingLink(r.link_kind, r.target_id)}>
                                      确认关联
                                    </Button>
                                  )}
                                  <Button size="small" type="link" danger onClick={() => { setRelLinkId(r.id); setRelReason(""); }}>
                                    解除
                                  </Button>
                                </Space>
                              ) : null,
                          },
                        ]}
                      />
                    </div>
                  ) : (
                    <Alert type="warning" message="未绑定采购来源记录" />
                  ),
                },
                {
                  key: "evidence",
                  label: "附件与操作记录",
                  children: (
                    <div>
                      <p><strong>创建时间：</strong>{detailRow.created_at}</p>
                      {detailRow.confirmed_at && <p><strong>确认入库时间：</strong>{detailRow.confirmed_at}</p>}
                      {detailRow.reversed_at && <p style={{ color: "#cf1322" }}><strong>冲销时间：</strong>{detailRow.reversed_at}　<strong>原因：</strong>{detailRow.reverse_reason}</p>}
                      <p><strong>入库单备注：</strong>{detailRow.note || "—"}</p>
                      <p><strong>采购来源备注：</strong>{detailSource?.note || "—"}</p>
                      <div style={{ marginTop: 8 }}>
                        <strong>已归档凭证附件：</strong>
                        <Space wrap style={{ marginLeft: 8 }}>
                          {Array.from(new Set([...(detailRow.evidence_file_ids || []), ...(detailSource?.evidence_file_ids || [])])).map((fid) => (
                            <a key={fid} href={`/api/v1/evidence/files/${fid}/download`} target="_blank" rel="noreferrer">
                              下载凭证 #{fid}
                            </a>
                          ))}
                        </Space>
                      </div>
                    </div>
                  ),
                },
              ]}
            />
          </>
        ) : (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={loading ? "正在加载入库单明细..." : "暂无入库单，点击或双击上方列表行查看明细"}
            style={{ margin: "24px 0" }}
          />
        )}
        </div>
      </div>

      {claimReceipts && <PurchaseInvoiceClaimModal canAssign={canFinance} key={claimReceipts.map(r=>r.id).join("-")} receipts={claimReceipts} onClose={()=>setClaimReceipts(null)} onSaved={()=>{const ids=claimReceipts.map(r=>r.id);void loadList();if(detailRow&&ids.includes(detailRow.id))void openDetail(detailRow);}}/>}

      {/* 冲销弹窗 */}
      <Modal
        open={!!revTarget}
        title={revTitle}
        width={revIsInvoice ? 760 : 520}
        onCancel={() => { if (!actionBusy) closeReverseModal(); }}
        onOk={() => void (revIsInvoice ? handleReverseInvoice() : handleReverse())}
        confirmLoading={actionBusy}
        okText={revIsReversed ? undefined : revIsInvoice ? "确认冲销发票" : "确认冲销库存"}
        okButtonProps={{
          danger: true,
          disabled: revIsInvoice
            ? revInvoiceConfirmDisabled
            : !revAvailability.canReverseStock || actionBusy,
        }}
      >
        {revTarget?.status === "posted" && (
          <div style={{ marginBottom: 12 }}>
            <Radio.Group
              optionType="button"
              buttonStyle="solid"
              value={revMode}
              onChange={(e) => changeRevMode(e.target.value as ReceiptReverseMode)}
              options={[
                {
                  value: "invoice",
                  label: "冲销发票",
                  disabled: !revAvailability.canReverseInvoice,
                  title: revAvailability.invoiceDisabledReason || undefined,
                },
                {
                  value: "stock",
                  label: "冲销库存",
                  disabled: !revAvailability.canReverseStock,
                  title: revAvailability.stockDisabledReason || undefined,
                },
              ]}
            />
          </div>
        )}
        {revIsInvoice ? (
          <>
            <Alert
              type="info"
              showIcon
              message="仅解除所选发票与本采购单的关联，保留发票原件，不影响已入库库存与成本。已关联过账凭证的发票无法直接冲销。"
              style={{ marginBottom: 10 }}
            />
            {revInvoiceError && (
              <Alert
                type="error"
                showIcon
                message="加载发票关联失败"
                description={revInvoiceError}
                style={{ marginBottom: 10 }}
                action={<Button size="small" onClick={() => setRevInvoiceReloadTick((tick) => tick + 1)}>重试</Button>}
              />
            )}
            {revReleaseFailures.length > 0 && (
              <Alert
                type="error"
                showIcon
                message="部分发票冲销失败，弹窗已保留"
                description={(
                  <ul style={{ margin: 0, paddingInlineStart: 18 }}>
                    {revReleaseFailures.map((failure) => (
                      <li key={failure.linkId}>{failure.docNo}：{failure.message}</li>
                    ))}
                  </ul>
                )}
                style={{ marginBottom: 10 }}
              />
            )}
            {!revInvoiceLoading && !revInvoiceError && revInvoiceLinks.length === 0 && (
              <Alert
                type="warning"
                showIcon
                message="当前采购单暂无已关联或待确认的发票关联。"
                style={{ marginBottom: 10 }}
              />
            )}
            <Table<FinanceLinkRecordDTO>
              size="small"
              rowKey="id"
              loading={revInvoiceLoading}
              dataSource={revInvoiceLinks}
              pagination={false}
              scroll={{ y: 260 }}
              rowSelection={{
                selectedRowKeys: selectedInvoiceLinkIds,
                onChange: (keys) => setSelectedInvoiceLinkIds(keys.map(Number)),
              }}
              columns={[
                {
                  title: "发票号",
                  dataIndex: "doc_no",
                  width: 220,
                  render: (_, link) => (
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "nowrap", whiteSpace: "nowrap" }}>
                      <span className="mono">{link.doc_no}</span>
                      <Tag
                        color={link.status === "active" ? "green" : "gold"}
                        style={{ marginInlineEnd: 0, flexShrink: 0 }}
                      >
                        {link.status === "active" ? "已关联" : "待确认"}
                      </Tag>
                    </span>
                  ),
                },
                { title: "开票日期", dataIndex: "doc_date", width: 100, render: (value) => value || "—" },
                { title: "销方/对方", dataIndex: "party_name", width: 150, ellipsis: true, render: (value) => value || "—" },
                {
                  title: "本单关联金额",
                  width: 115,
                  align: "right",
                  render: (_, link) => `¥${Number(link.linked_amount ?? link.amount ?? 0).toFixed(2)}`,
                },
                { title: "实时状态", dataIndex: "live_status_label", width: 100, render: (value) => value || "—" },
              ]}
            />
            <Input.TextArea
              rows={3}
              style={{ marginTop: 10 }}
              placeholder="冲销原因（选填，默认：采购入库冲销发票关联）"
              value={revReason}
              onChange={(e) => setRevReason(e.target.value)}
            />
          </>
        ) : (
          <>
            <Alert type="warning" showIcon message={revTarget?.status === "reversed" ? "仅恢复草稿，不重复冲销或增加库存。核对后可重新确认入库。" : "冲销后采购入库单退回草稿，保留单据和关联耗材出库历史，并生成反向库存流水。原批次已被领用时会阻止冲销。"} style={{ marginBottom: 10 }} />
            <Input.TextArea rows={3} placeholder="操作原因（选填）" value={revReason} onChange={(e) => setRevReason(e.target.value)} />
          </>
        )}
      </Modal>

      {/* 关联现有财务记录 Modal */}
      <Modal
        open={linkModalOpen}
        title="关联现有公共财务记录（仅同经营主体）"
        width={780}
        footer={null}
        onCancel={() => setLinkModalOpen(false)}
      >
        <Space style={{ marginBottom: 10 }} wrap>
          <Select
            style={{ width: 150 }}
            value={linkKind}
            options={[
              { value: "personal_advance", label: "个人垫付" },
              { value: "operating_expense", label: "报销/费用" },
              { value: "invoice", label: "取得发票" },
              { value: "bank_tx", label: "实际付款流水" },
            ]}
            onChange={(v) => {
              setLinkKind(v);
              void searchCandidates(v, linkKw);
            }}
          />
          <Input.Search
            style={{ width: 260 }}
            placeholder="单号 / 摘要 / 往来单位"
            value={linkKw}
            onChange={(e) => setLinkKw(e.target.value)}
            onSearch={(v) => void searchCandidates(linkKind, v)}
          />
        </Space>
        <Table
          size="small"
          rowKey={(r) => `${r.link_kind}-${r.target_id}`}
          loading={candLoading}
          dataSource={candidates}
          pagination={{ pageSize: 8 }}
          columns={[
            { title: "单号", dataIndex: "doc_no", width: 150 },
            { title: "日期", dataIndex: "doc_date", width: 100 },
            { title: "往来单位/人员", dataIndex: "party_name", width: 150, ellipsis: true },
            { title: "金额", dataIndex: "amount", align: "right", width: 95 },
            { title: "状态", dataIndex: "live_status_label", width: 100 },
            { title: "摘要", dataIndex: "memo", ellipsis: true },
            {
              title: "操作",
              width: 80,
              render: (_, r) => <Button size="small" type="link" disabled={actionBusy} onClick={() => void linkCandidate(r)}>{warningFor(r) ? "核对留档" : "关联"}</Button>,
            },
          ]}
        />
      </Modal>

      <Modal open={!!reviewLink} title="核对异常单据" okText="确认关联留档"
        confirmLoading={actionBusy}
        onCancel={() => setReviewLink(null)}
        onOk={() => reviewLink && void linkCandidate(reviewLink, reviewReason.trim() || "异常单据手动关联留档")}>
        {reviewLink && <Alert type="warning" showIcon message={warningFor(reviewLink)}
          description={`${reviewLink.doc_no} · 单据金额 ¥${reviewLink.amount} · 本次核销 ¥0.00。保留关联记录，不改变付款、库存和凭证。`} />}
        {reviewLink?.link_kind === "bank_tx" && reviewLink.live_status === "ignored" &&
          <Button disabled={actionBusy} onClick={() => void linkCandidate(reviewLink, reviewReason.trim() || "手动取消忽略并关联留档", true)}>
            取消忽略并留档，流水退回待认领
          </Button>}
        <Input.TextArea maxLength={350} value={reviewReason} onChange={e => setReviewReason(e.target.value)}
          placeholder="关联原因（选填）" style={{ marginTop: 12 }} />
      </Modal>
      {/* 解除关联原因 Modal */}
      <Modal
        open={!!relLinkId}
        title="解除财务关联"
        onCancel={() => !actionBusy && setRelLinkId(null)}
        onOk={() => void submitReleaseLink()}
        confirmLoading={actionBusy}
        okButtonProps={{ danger: true }}
      >
        <Input.TextArea rows={3} placeholder="解除关联原因（选填）" value={relReason} onChange={(e) => setRelReason(e.target.value)} />
      </Modal>
    </div>
  );
}

export function CoffeeSimpleInventoryPage({
  mode,
  currentUser,
  onNotify,
  onNavigate,
}: {
  mode: "finished" | "consumable" | "movements";
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate?: (path: string) => void;
}) {
  const canWrite = currentUser.roles.some((r) => writeRoles.includes(r));
  const [, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [stockSummary, setStockSummary] = useState<StockSummaryRowDTO[]>([]);
  const [warehouseId, setWarehouseId] = useState<number>();
  const [search, setSearch] = useState("");
  const [onlyBelowSafety, setOnlyBelowSafety] = useState(false);
  const [balances, setBalances] = useState<InventoryBalanceRowDTO[]>([]);
  const [uomNames, setUomNames] = useState<Record<string, string>>({});
  const [issues, setIssues] = useState<InventoryIssueDTO[]>([]);
  const [movements, setMovements] = useState<InventoryMovementDTO[]>([]);
  const [mvTypeFilter, setMvTypeFilter] = useState<string>();
  const [mvInvTypeFilter, setMvInvTypeFilter] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [singleStocktakeTarget, setSingleStocktakeTarget] = useState<SingleStocktakeTarget | null>(null);
  const [batchStocktakeOpen, setBatchStocktakeOpen] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);

  const [issueOpen, setIssueOpen] = useState(false);
  const [issWh, setIssWh] = useState<number>();
  const [issItem, setIssItem] = useState<number>();
  const [issQty, setIssQty] = useState("1");
  const [issDate, setIssDate] = useState(dayjs().format("YYYY-MM-DD"));
  const [issReason, setIssReason] = useState("sale");
  const [issNote, setIssNote] = useState("");
  const [saving, setSaving] = useState(false);

  const pageTitle =
    mode === "finished" ? "正品库存" : mode === "consumable" ? "耗材库存" : "库存流水";
  const { wrapRef, tableWrapRef, modH, tableBodyH } = useLockedTableHeight();

  const maxOnHand = useMemo(
    () => Math.max(0, ...balances.map((r) => Number(r.on_hand_qty) || 0)),
    [balances],
  );
  const balanceColumns: ColumnsType<InventoryBalanceRowDTO> = useMemo(() => [
    { title: "仓库", dataIndex: "warehouse_name", width: 150 },
    { title: "SKU 编码", dataIndex: "sku_code", width: 140 },
    { title: "商品名称", dataIndex: "item_name", width: 300, ellipsis: { showTitle: true } },
    { title: "单位", dataIndex: "uom_code", width: 70, render: (code: string) => displayInventoryUnit(code, uomNames) },
    { title: "累计入库", dataIndex: "in_qty", align: "right", width: 100 },
    { title: "累计出库", dataIndex: "out_qty", align: "right", width: 100 },
    {
      title: "当前结存",
      dataIndex: "on_hand_qty",
      align: "right",
      width: 160,
      render: (v: string, r) => {
        const qty = Number(v || 0);
        const safe = Number(r.safety_stock_qty || 0);
        const pct = maxOnHand > 0 ? Math.min(100, Math.max(0, (qty / maxOnHand) * 100)) : 0;
        const color = r.below_safety || (safe > 0 && qty < safe)
          ? "#ff7875"
          : safe > 0 && qty < safe * 1.5 ? "#fadb14" : "#52c41a";
        return (
          <div style={{ display: "flex", alignItems: "center", gap: 6, justifyContent: "flex-end" }}>
            <div style={{ flex: 1, minWidth: 28, maxWidth: 80, height: 12, background: "#f0f0f0", borderRadius: 2, overflow: "hidden" }}>
              <div style={{ width: `${pct}%`, height: "100%", background: color, borderRadius: 2 }} />
            </div>
            <strong style={{ minWidth: 40, textAlign: "right", color: r.below_safety ? "#d46b08" : undefined, fontVariantNumeric: "tabular-nums" }}>{v}</strong>
          </div>
        );
      },
    },
    { title: "安全库存", dataIndex: "safety_stock_qty", align: "right", width: 100 },
    ...(canWrite ? [{
      title: "操作",
      fixed: "right" as const,
      width: 110,
      render: (_: unknown, r: InventoryBalanceRowDTO) => (
        <Button
          size="small"
          type="primary"
          ghost
          onClick={() => setSingleStocktakeTarget({
            warehouseId: r.warehouse_id,
            warehouseName: r.warehouse_name,
            itemId: r.item_id,
            skuCode: r.sku_code,
            itemName: r.item_name,
            itemType: r.inventory_type,
            uomCode: r.uom_code,
            bookQty: r.on_hand_qty,
          })}
        >
          盘点校正
        </Button>
      ),
    }] : []),
  ], [uomNames, maxOnHand, canWrite]);

  const belowSafetyCount = useMemo(
    () => balances.filter((b) => b.below_safety).length,
    [balances],
  );
  const visibleBalances = useMemo(
    () => (onlyBelowSafety ? balances.filter((b) => b.below_safety) : balances),
    [balances, onlyBelowSafety],
  );

  const balanceSummary = () => (
    <Table.Summary fixed>
      <Table.Summary.Row>
        <Table.Summary.Cell index={0} colSpan={4}>合计（共 {visibleBalances.length} 条）</Table.Summary.Cell>
        <Table.Summary.Cell index={4} align="right">{sumInventoryQty(visibleBalances, "in_qty")}</Table.Summary.Cell>
        <Table.Summary.Cell index={5} align="right">{sumInventoryQty(visibleBalances, "out_qty")}</Table.Summary.Cell>
        <Table.Summary.Cell index={6} align="right"><strong>{sumInventoryQty(visibleBalances, "on_hand_qty")}</strong></Table.Summary.Cell>
        <Table.Summary.Cell index={7} align="right">{sumInventoryQty(visibleBalances, "safety_stock_qty")}</Table.Summary.Cell>
        {canWrite && <Table.Summary.Cell index={8} />}
      </Table.Summary.Row>
    </Table.Summary>
  );

  useEffect(() => {
    l1Api.entities().then((es) => {
      setEntities(es);
      if (es.length > 0) {
        setEntityId((prev) => prev ?? es[0].id);
      } else {
        setLoading(false);
      }
    }).catch((e) => {
      setLoading(false);
      onNotify(e instanceof Error ? e.message : "加载经营主体失败");
    });
  }, [onNotify]);

  useEffect(() => {
    l1Api.uoms().then((list) => {
      setUomNames(Object.fromEntries(list.map((u) => [u.code.toLowerCase(), u.name])));
    }).catch(() => {});
  }, []);

  useEffect(() => {
    if (!entityId) return;
    let cancelled = false;
    Promise.all([coffeeApi.warehouses(entityId), coffeeApi.items(entityId), coffeeApi.stockSummary(entityId)])
      .then(([whs, its, summary]) => {
        if (cancelled) return;
        setWarehouses(whs);
        setItems(its);
        setStockSummary(summary);
      })
      .catch((e) => {
        if (!cancelled) onNotify(e instanceof Error ? e.message : "加载仓库与货品失败");
      });
    return () => {
      cancelled = true;
    };
  }, [entityId, onNotify]);

  const loadData = useCallback(async () => {
    if (!entityId) return;
    setLoading(true);
    try {
      if (mode === "movements") {
        const mvs = await coffeeReceiptApi.inventoryMovements({
          entity_id: entityId,
          warehouse_id: warehouseId,
          inventory_type: mvInvTypeFilter,
          movement_type: mvTypeFilter,
        });
        setMovements(mvs);
      } else {
        const [bals, iss] = await Promise.all([
          coffeeReceiptApi.inventoryBalances({
            entity_id: entityId,
            warehouse_id: warehouseId,
            inventory_type: mode,
            search: search || undefined,
          }),
          coffeeReceiptApi.inventoryIssues(entityId, mode),
        ]);
        setBalances(bals);
        setIssues(iss);
      }
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "加载库存数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, mode, warehouseId, search, mvInvTypeFilter, mvTypeFilter, onNotify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const refreshAfterStocktake = useCallback(() => {
    void loadData();
    if (entityId) {
      coffeeApi.stockSummary(entityId).then(setStockSummary).catch((e) => {
        onNotify(e instanceof Error ? e.message : "刷新库存汇总失败");
      });
    }
  }, [loadData, entityId, onNotify]);

  const submitIssue = async () => {
    if (!entityId || !issWh || !issItem) {
      onNotify("请选择仓库和货品");
      return;
    }
    setSaving(true);
    try {
      const created = await coffeeReceiptApi.createInventoryIssue({
        entity_id: entityId,
        warehouse_id: issWh,
        item_id: issItem,
        inventory_type: mode === "movements" ? undefined : mode,
        qty: issQty,
        issue_date: issDate,
        reason_type: issReason,
        note: issNote.trim(),
      });
      await coffeeReceiptApi.confirmInventoryIssue(created.id);
      onNotify(`出库单 ${created.issue_no} 已确认出库`);
      setIssueOpen(false);
      await loadData();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "出库失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div ref={wrapRef} className="wos-locked-page" style={{ height: modH }}>
      <div className="wos-page-header">
        <div className="wos-page-title-row">
          <h1 className="wos-page-title">{pageTitle}</h1>
        </div>
        <div className="wos-header-actions">
          <Button
            className="btn-export"
            disabled={loading || (mode === "movements" ? movements.length === 0 : visibleBalances.length === 0)}
            onClick={() => {
              if (mode === "movements") {
                downloadCsv(
                  "咖啡库存流水.csv",
                  ["流水号", "业务日期", "仓库", "SKU", "商品名称", "流水类型", "数量变动", "单位成本", "成本金额", "来源类型", "来源单据", "关联凭证", "备注"],
                  movements.map((m) => [
                    m.movement_no,
                    m.movement_date,
                    m.warehouse_name ?? "",
                    m.sku_code ?? "",
                    m.item_name ?? "",
                    movementTypeText[m.movement_type] ?? m.movement_type,
                    m.qty_delta,
                    m.unit_cost,
                    m.total_cost,
                    m.source_type ?? "",
                    m.source_id ?? "",
                    m.journal_entry_id ? `#${m.journal_entry_id}` : "",
                    m.note ?? "",
                  ]),
                );
              } else {
                downloadCsv(
                  `${pageTitle}${onlyBelowSafety ? "-低库存预警" : ""}.csv`,
                  ["仓库", "SKU", "商品名称", "类型", "单位", "累计入库", "累计出库", "当前结存", "安全库存", "低库存预警"],
                  visibleBalances.map((b) => [
                    b.warehouse_name,
                    b.sku_code,
                    b.item_name,
                    b.inventory_type === "consumable" ? "耗材" : "正品",
                    uomNames[b.uom_code.toLowerCase()] ?? b.uom_code,
                    b.in_qty,
                    b.out_qty,
                    b.on_hand_qty,
                    b.safety_stock_qty,
                    b.below_safety ? "低于安全库存" : "正常",
                  ]),
                );
              }
            }}
          >
            导出 CSV ({mode === "movements" ? movements.length : visibleBalances.length})
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => void loadData()}>刷新</Button>
          {mode !== "movements" && (
            <>
              <Button icon={<HistoryOutlined />} onClick={() => setHistoryOpen(true)}>盘点记录</Button>
              {canWrite && (
                <Button icon={<ContainerOutlined />} onClick={() => setBatchStocktakeOpen(true)}>批量盘点</Button>
              )}
              <Button icon={<ContainerOutlined />} onClick={() => onNavigate?.("/coffee/inventory/stocktakes")}>
                完整盘点页
              </Button>
            </>
          )}
          {canWrite && mode !== "movements" && (
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => {
                setIssWh(warehouses.find((w) => w.is_active)?.id);
                setIssItem(undefined);
                setIssQty("1");
                setIssNote("");
                setIssueOpen(true);
              }}
            >
              简单出库
            </Button>
          )}
        </div>
      </div>

      <div className="card" style={{ padding: "8px 12px", marginTop: 10, flex: "none" }}>
        <Space wrap>
          <Select
            allowClear
            style={{ width: 160 }}
            placeholder="全部仓库"
            value={warehouseId}
            options={warehouses.map((w) => ({ value: w.id, label: w.name }))}
            onChange={setWarehouseId}
          />
          {mode === "movements" ? (
            <>
              <Select
                allowClear
                style={{ width: 120 }}
                placeholder="库存类型"
                value={mvInvTypeFilter}
                options={[
                  { value: "finished", label: "正品" },
                  { value: "consumable", label: "耗材" },
                ]}
                onChange={setMvInvTypeFilter}
              />
              <Select
                allowClear
                style={{ width: 130 }}
                placeholder="流水类型"
                value={mvTypeFilter}
                options={Object.entries(movementTypeText).map(([k, v]) => ({ value: k, label: v }))}
                onChange={setMvTypeFilter}
              />
            </>
          ) : (
            <>
              <Input.Search allowClear style={{ width: 220 }} placeholder="SKU / 商品名称" onSearch={setSearch} />
              <Button
                danger={belowSafetyCount > 0}
                type={onlyBelowSafety ? "primary" : "default"}
                onClick={() => setOnlyBelowSafety((v) => !v)}
              >
                {onlyBelowSafety ? `已筛选低库存 (${belowSafetyCount})` : `仅看低库存预警 (${belowSafetyCount})`}
              </Button>
            </>
          )}
        </Space>
      </div>

      {mode === "movements" ? (
        <div ref={tableWrapRef} className="card wos-locked-card wos-locked-table-wrap" style={{ marginTop: 10 }}>
          <Table<InventoryMovementDTO>
            className="wos-table-compact"
            size="small"
            rowKey="id"
            loading={loading}
            dataSource={movements}
            scroll={{ x: 1100, y: tableBodyH }}
            pagination={{ pageSize: 50, showTotal: (t) => `共 ${t} 条` }}
            columns={[
              { title: "流水号", dataIndex: "movement_no", width: 170 },
              { title: "业务日期", dataIndex: "movement_date", width: 110 },
              { title: "仓库", dataIndex: "warehouse_name", width: 130 },
              { title: "SKU", dataIndex: "sku_code", width: 130 },
              { title: "商品名称", dataIndex: "item_name", width: 180 },
              { title: "流水类型", width: 100, render: (_, r) => movementTypeText[r.movement_type] ?? r.movement_type },
              {
                title: "数量变动",
                dataIndex: "qty_delta",
                align: "right",
                width: 100,
                render: (v: string) => <span style={{ color: Number(v) >= 0 ? "#389e0d" : "#cf1322" }}>{v}</span>,
              },
              { title: "来源单据", width: 140, render: (_, r) => (r.source_type ? `${r.source_type} #${r.source_id || ""}` : "—") },
              { title: "备注", dataIndex: "note", ellipsis: true },
            ]}
          />
        </div>
      ) : issues.length > 0 ? (
        <div className="card wos-locked-card" style={{ marginTop: 10, padding: "6px 12px 8px" }}>
          <Tabs
            size="small"
            tabBarStyle={{ marginBottom: 6 }}
            items={[
              {
                key: "balances",
                label: `当前库存 (${balances.length})`,
                children: (
                  <div ref={tableWrapRef} className="wos-locked-table-wrap" style={{ height: Math.max(180, modH - 165) }}>
                    <Table<InventoryBalanceRowDTO>
                      style={{ maxWidth: 1200 }}
                      tableLayout="fixed"
                      className="wos-table-compact"
                      size="small"
                      rowKey={(r) => `${r.warehouse_id}-${r.item_id}-${r.inventory_type}`}
                      loading={loading}
                      dataSource={visibleBalances}
                      scroll={{ x: 980, y: tableBodyH }}
                      pagination={{ pageSize: 50, showTotal: (t) => `共 ${t} 条` }}
                      rowClassName={(r) => r.below_safety ? "wos-row-red-partial" : ""}
                      columns={balanceColumns}
                      summary={balanceSummary}
                    />
                  </div>
                ),
              },
              {
                key: "issues",
                label: `出库单记录 (${issues.length})`,
                children: (
                  <Table<InventoryIssueDTO>
                    className="wos-table-compact"
                    size="small"
                    rowKey="id"
                    dataSource={issues}
                    scroll={{ x: 980, y: tableBodyH }}
                    pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 条` }}
                    columns={[
                      { title: "出库单号", dataIndex: "issue_no", width: 165 },
                      { title: "出库日期", dataIndex: "issue_date", width: 105 },
                      { title: "仓库", dataIndex: "warehouse_name", width: 130 },
                      { title: "SKU / 名称", render: (_, r) => `${r.sku_code} ${r.item_name}` },
                      { title: "数量", dataIndex: "qty", align: "right", width: 90 },
                      {
                        title: "FIFO 成本",
                        dataIndex: "total_cost",
                        align: "right",
                        width: 100,
                        render: (v?: string | null) => (v != null ? `¥${v}` : "—"),
                      },
                      { title: "原因", width: 85, render: (_, r) => issueReasonText[r.reason_type] ?? r.reason_type },
                      { title: "状态", width: 85, render: (_, r) => <Tag color={r.status === "reversed" ? "red" : r.status === "confirmed" ? "green" : "default"}>{r.status === "reversed" ? "已冲销" : r.status === "confirmed" ? "已确认" : "草稿"}</Tag> },
                      { title: "备注", dataIndex: "note", ellipsis: true },
                    ]}
                  />
                ),
              },
            ]}
          />
        </div>
      ) : (
        <div ref={tableWrapRef} className="card wos-locked-card wos-locked-table-wrap" style={{ marginTop: 10 }}>
          <Table<InventoryBalanceRowDTO>
            style={{ maxWidth: 1200 }}
            tableLayout="fixed"
            className="wos-table-compact"
            size="small"
            rowKey={(r) => `${r.warehouse_id}-${r.item_id}-${r.inventory_type}`}
            loading={loading}
            dataSource={visibleBalances}
            scroll={{ x: 980, y: tableBodyH }}
            pagination={{ pageSize: 50, showTotal: (t) => `共 ${t} 条` }}
            rowClassName={(r) => r.below_safety ? "wos-row-red-partial" : ""}
            columns={balanceColumns}
            summary={balanceSummary}
          />
        </div>
      )}

      <Modal
        open={issueOpen}
        title={`简单出库 · ${pageTitle}`}
        width={500}
        maskClosable={!saving}
        onCancel={() => !saving && setIssueOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setIssueOpen(false)}>取消</Button>
            <Button type="primary" loading={saving} onClick={() => void submitIssue()}>确认出库</Button>
          </Space>
        }
      >
        <Alert type="info" showIcon message="出库严格校验可用结存，库存不足时阻止出库并提示可用数量。" style={{ marginBottom: 12 }} />
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <Select
            style={{ width: "100%" }}
            placeholder="出库仓库"
            value={issWh}
            options={warehouses.filter((w) => w.is_active).map((w) => ({ value: w.id, label: w.name }))}
            onChange={setIssWh}
          />
          <Select
            showSearch
            optionFilterProp="label"
            style={{ width: "100%" }}
            placeholder="选择商品"
            value={issItem}
            options={items
              .filter((i) => i.is_active && (mode === "movements" || i.item_type === mode))
              .map((i) => ({ value: i.id, label: `${i.sku_code} · ${i.name}` }))}
            onChange={setIssItem}
          />
          <Input placeholder="实际出库数量" value={issQty} onChange={(e) => setIssQty(e.target.value)} />
          <Input type="date" value={issDate} onChange={(e) => setIssDate(e.target.value)} />
          <Select
            style={{ width: "100%" }}
            value={issReason}
            options={Object.entries(issueReasonText).map(([k, v]) => ({ value: k, label: v }))}
            onChange={setIssReason}
          />
          <Input.TextArea rows={3} placeholder="备注（可选）" value={issNote} onChange={(e) => setIssNote(e.target.value)} />
        </Space>
      </Modal>

      {mode !== "movements" && entityId && (
        <>
          <QuickStocktakeModal
            open={!!singleStocktakeTarget}
            entityId={entityId}
            warehouses={warehouses}
            items={items}
            stockSummary={stockSummary}
            defaultItemType={mode === "finished" ? "finished" : "consumable"}
            single={singleStocktakeTarget}
            currentUser={currentUser}
            onNotify={onNotify}
            onClose={() => setSingleStocktakeTarget(null)}
            onCompleted={refreshAfterStocktake}
          />
          <QuickStocktakeModal
            open={batchStocktakeOpen}
            entityId={entityId}
            warehouses={warehouses}
            items={items}
            stockSummary={stockSummary}
            defaultItemType={mode === "finished" ? "finished" : "consumable"}
            currentUser={currentUser}
            onNotify={onNotify}
            onClose={() => setBatchStocktakeOpen(false)}
            onCompleted={refreshAfterStocktake}
          />
          <StocktakeHistoryModal
            open={historyOpen}
            entityId={entityId}
            currentUser={currentUser}
            onNotify={onNotify}
            onClose={() => setHistoryOpen(false)}
            onCompleted={refreshAfterStocktake}
            onOpenFullPage={
              onNavigate
                ? () => {
                    setHistoryOpen(false);
                    onNavigate("/coffee/inventory/stocktakes");
                  }
                : undefined
            }
          />
        </>
      )}
    </div>
  );
}

export function CoffeeConsumableOutboundPage({
  onNotify,
}: {
  onNotify: (msg: string) => void;
}) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [receipts, setReceipts] = useState<import("../../shared/api/coffee").PackagingReceipt[]>([]);
  const [page,setPage] = useState(1);
  const [total,setTotal] = useState(0);
  const request = useRef<AbortController|null>(null);
  const [packagingByReceipt, setPackagingByReceipt] = useState<Record<number, DirectReceiptPackagingDTO>>({});
  const [packagingLoading, setPackagingLoading] = useState<Record<number, boolean>>({});
  const [packagingErrors, setPackagingErrors] = useState<Record<number, string>>({});
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    l1Api.entities().then((rows) => {
      setEntities(rows);
      if (rows.length) setEntityId((old) => old ?? rows[0].id);
    }).catch((e) => onNotify(e instanceof Error ? e.message : "加载经营主体失败"));
  }, [onNotify]);

  const loadData = useCallback(async () => {
    if (!entityId) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setReceipts([]);
    setPackagingByReceipt({});
    setPackagingLoading({});
    setPackagingErrors({});
    try {
      const result = await coffeeReceiptApi.packagingReceipts(entityId, page, controller.signal);
      if (controller.signal.aborted) return;
      setTotal(result.total);
      setReceipts(result.items);
      if (!result.items.length && page>1) setPage(Math.max(1, Math.ceil(result.total/30)));
    } catch (e) {
      if (!controller.signal.aborted) onNotify(e instanceof Error ? e.message : "加载耗材出库单失败");
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }, [entityId, page, onNotify]);

  useEffect(() => {
    void loadData();
    return () => request.current?.abort();
  }, [loadData]);

  const loadPackaging = useCallback(async (receiptId: number) => {
    setPackagingLoading((old) => ({ ...old, [receiptId]: true }));
    setPackagingErrors((old) => ({ ...old, [receiptId]: "" }));
    try {
      const detail = await coffeeReceiptApi.getDirectReceiptPackaging(receiptId);
      setPackagingByReceipt((old) => ({ ...old, [receiptId]: detail }));
    } catch (e) {
      setPackagingErrors((old) => ({ ...old, [receiptId]: e instanceof Error ? e.message : "加载耗材出库明细失败" }));
    } finally {
      setPackagingLoading((old) => ({ ...old, [receiptId]: false }));
    }
  }, []);

  return (
    <div className="wos-page">
      <div className="wos-page-header">
        <div className="wos-page-title-row"><h1 className="wos-page-title">耗材出库单</h1></div>
        <div className="wos-header-actions"><Button icon={<ReloadOutlined />} onClick={() => void loadData()}>刷新</Button></div>
      </div>
      <div className="card" style={{ padding: "8px 12px", marginTop: 10 }}>
        <Space wrap>
          <Select style={{ width: 240 }} value={entityId} options={entities.map((e) => ({ value: e.id, label: e.name }))} onChange={v=>{setEntityId(v);setPage(1);}} placeholder="选择经营主体" />
          <span style={{ color: "#667085" }}>显示配置了有效 BOM 的已入库正品采购单，展开查看对应耗材流水</span>
        </Space>
      </div>
      <div className="card" style={{ marginTop: 10, padding: "6px 12px 8px" }}>
        <Table<import("../../shared/api/coffee").PackagingReceipt>
          rowKey="id"
          size="small"
          loading={loading}
          dataSource={receipts}
          pagination={{ current:page, total, onChange:setPage, showSizeChanger:false, pageSize: 30, showTotal: (total) => `共 ${total} 张采购入库单` }}
          expandable={{
            onExpand: (expanded, receipt) => {
              if (expanded && !packagingByReceipt[receipt.id] && !packagingLoading[receipt.id]) void loadPackaging(receipt.id);
            },
            expandedRowRender: (receipt) => {
              if (packagingLoading[receipt.id]) return <div style={{ padding: 12 }}>正在读取该采购单的耗材出库明细…</div>;
              if (packagingErrors[receipt.id]) return <Alert type="error" showIcon message="耗材出库明细读取失败" description={packagingErrors[receipt.id]} action={<Button size="small" onClick={() => void loadPackaging(receipt.id)}>重试</Button>} />;
              const details = packagingByReceipt[receipt.id]?.linked_issues ?? [];
              return details.length ? <Table<InventoryIssueDTO> size="small" pagination={false} rowKey="id" dataSource={details} columns={[
                { title: "耗材出库单号", dataIndex: "issue_no", width: 170 },
                { title: "日期", dataIndex: "issue_date", width: 110 },
                { title: "耗材仓", dataIndex: "warehouse_name", width: 130 },
                { title: "耗材 SKU", dataIndex: "sku_code", width: 140 },
                { title: "耗材名称", dataIndex: "item_name", width: 200 },
                { title: "出库数量", dataIndex: "qty", width: 110, align: "right" },
                { title: "FIFO 成本", dataIndex: "total_cost", width: 110, align: "right", render: (value?: string | null) => value != null ? `¥${value}` : "—" },
                { title: "状态", width: 90, render: (_, row) => <Tag color={row.status === "confirmed" ? "green" : "default"}>{row.status === "confirmed" ? "已确认" : "草稿"}</Tag> },
                { title: "备注", dataIndex: "note", ellipsis: true },
              ]} /> : <Alert type="warning" showIcon message="未找到对应的耗材出库单" description="该采购单已入库且配置了 BOM；请核对库存流水与耗材结存。此页面不会自动补记历史库存。" />;
            },
          }}
          columns={[
            { title: "采购入库单号", dataIndex: "receipt_no", width: 190 },
            { title: "来源入库单号", dataIndex: "erp_receipt_no", width: 190, render: (value: string | null) => value && !value.startsWith("PUR-") ? value : "—" },
            { title: "入库日期", dataIndex: "receipt_date", width: 120 },
            { title: "仓库", dataIndex: "warehouse_name", width: 150 },
            { title: "正品数量", dataIndex: "total_qty", width: 110, align: "right" },
            { title: "耗材出库状态", width: 160, render: (_, receipt) => {
              const detail = packagingByReceipt[receipt.id];
              if (packagingLoading[receipt.id]) return <Tag>核对中</Tag>;
              if (packagingErrors[receipt.id]) return <Tag color="red">读取失败</Tag>;
              if (!detail) return <Tag>展开核对</Tag>;
              return detail.linked_issues.length ? <Tag color="green">已生成 {detail.linked_issues.length} 单</Tag> : <Tag color="orange">未找到出库单</Tag>;
            } },
          ]}
        />
      </div>
    </div>
  );
}
