import { batchItem } from "../coffee/SalesBilling";
import { coffeeSalesInvoiceRemark } from "../coffee/salesInvoiceContract";
import { formatInvoicePreviewItemName, resolveCoffeeInvoiceLine } from "../../shared/utils/quickInvoice";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  DownOutlined,
  ExclamationCircleFilled,
  MoreOutlined,
  PlusOutlined,
  SyncOutlined,
  TagsOutlined,
  UpOutlined,
} from "@ant-design/icons";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Dropdown,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Radio,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import type { MenuProps } from "antd";
import { apiFetch } from "../../shared/api/client";
import type { UserProfile } from "../../shared/api/l1";
import { LemonInvoiceDashboard } from "./LemonInvoiceDashboard";
import { CustomerInfoPanel, ExtraTemplatesPanel, ItemCatalogPanel, RedInvoicePanel } from "./LemonInvoiceSubViews";
import {
  applyTaxResolveResults,
  collectTaxResolveTargets,
  listLinesMissingTaxFields,
  type TaxResolveResultItem,
} from "./lemonInvoiceResolve";
import {
  ISSUE_UNKNOWN_OUTCOME_HINT,
  PREVIEW_SAVED_DRAFT_REJECTION_HINT,
  REMOTE_DRAFT_SAVED_NOTICE,
  createInvoicePreviewSession,
  type BoundInvoicePreview,
  type RemotePreviewLike,
  isPreviewSavedDraftRejection,
  remotePreviewForFormalIssue,
  resolvePreviewAfterDraftSave,
} from "./lemonInvoiceDraftFlow";

export type LemonInvoiceSection = "home" | "issue" | "red" | "customers" | "items" | "extras" | "drafts" | "connection";

type InvoiceType = 0 | 1;
type BuyerType = 1 | 2;

type CloudInvoiceStatus = {
  entity_id: number;
  entity_name: string;
  live_enabled: boolean;
  launcher_available: boolean;
  has_api_key: boolean;
  authenticated: boolean;
  bound_eiscid: string | null;
  ready: boolean;
  reason: string;
};

type SellerCompany = {
  eiscid: string;
  companyId: string;
  name: string;
  uscic: string;
  taxpayerType: 1 | 2;
  taxationRoleType?: number | null;
  taxBureauLoginType?: number | null;
};

// Scoped to the logged-in profile. Backend checks the live seller before issuing.
type InvoiceContext = { status: CloudInvoiceStatus; seller: SellerCompany | null };
const contexts = new WeakMap<UserProfile, Promise<InvoiceContext>>();
const sellerStorage = "workos.invoice.seller.v1";

function clearStoredSeller() {
  try { sessionStorage.removeItem(sellerStorage); } catch { /* storage disabled */ }
}

function invoiceContext(user: UserProfile, force: boolean): Promise<InvoiceContext> {
  const cached = contexts.get(user);
  if (!force && cached) return cached;
  if (force) clearStoredSeller();
  const request = (async (): Promise<InvoiceContext> => {
    const status = await apiFetch<CloudInvoiceStatus>(
      `/api/v1/tax-integration/cloud-invoice/status?entity_id=${ENTITY_ID}`,
    );
    if (!status.ready) return { status, seller: null };
    const key = JSON.stringify([user.id, user.username, status.entity_id, status.entity_name, status.bound_eiscid]);
    if (!force) {
      try {
        const saved = JSON.parse(sessionStorage.getItem(sellerStorage) || "null");
        if (saved?.key === key && saved.value?.uscic && saved.value?.name &&
            (!status.bound_eiscid || saved.value.eiscid === status.bound_eiscid)) {
          return { status, seller: saved.value };
        }
      } catch { /* fetch a fresh company */ }
    }
    try {
      const seller = await apiFetch<SellerCompany>(
        `/api/v1/tax-integration/cloud-invoice/company?entity_id=${ENTITY_ID}`,
      );
      try { sessionStorage.setItem(sellerStorage, JSON.stringify({ key, value: seller })); } catch { /* memory only */ }
      return { status, seller };
    } catch {
      return { status, seller: null };
    }
  })();
  contexts.set(user, request);
  const discard = () => {
    if (contexts.get(user) === request) {
      contexts.delete(user);
      clearStoredSeller();
    }
  };
  void request.then(result => { if (!result.seller) discard(); }, discard);
  return request;
}

type BuyerCandidate = {
  id?: string;
  customerId?: string;
  name?: string;
  customerName?: string;
  taxNo?: string;
  uscic?: string;
  type?: number;
  email?: string;
  mail?: string;
  recipientEmail?: string;
  phone?: string;
  phoneNumber?: string;
  mobile?: string;
  contactName?: string;
  receiverName?: string;
  linkMan?: string;
};

type SavedBuyerContact = {
  taxId?: string;
  buyerType?: BuyerType;
  receiverName?: string;
  email?: string;
  phone?: string;
};

const CONTACTS_STORAGE_KEY_PREFIX = "workos_lemon_invoice_contacts_v2:";
const LEGACY_CONTACTS_STORAGE_KEY = "workos_lemon_invoice_contacts_v1";

function contactsStorageKey(userId: number | string): string {
  return `${CONTACTS_STORAGE_KEY_PREFIX}${userId}`;
}

function loadBuyerContacts(userId: number | string): Record<string, SavedBuyerContact> {
  try {
    const raw = window.localStorage.getItem(contactsStorageKey(userId));
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function saveBuyerContact(userId: number | string, buyerName: string, contact: SavedBuyerContact): void {
  const key = buyerName.trim();
  if (!key) return;
  if (!contact.taxId && !contact.receiverName && !contact.email && !contact.phone) return;
  try {
    const map = loadBuyerContacts(userId);
    const prev = map[key] || {};
    map[key] = {
      taxId: contact.taxId?.trim() || prev.taxId || "",
      buyerType: contact.buyerType ?? prev.buyerType ?? 2,
      receiverName: contact.receiverName?.trim() || prev.receiverName || "",
      email: contact.email?.trim() || prev.email || "",
      phone: contact.phone?.trim() || prev.phone || "",
    };
    window.localStorage.setItem(contactsStorageKey(userId), JSON.stringify(map));
    window.localStorage.removeItem(LEGACY_CONTACTS_STORAGE_KEY);
  } catch {
    // ignore storage quota errors
  }
}

function extractContactFromCandidate(c: BuyerCandidate): { receiverName: string; email: string; phone: string } {
  return {
    receiverName: (c.receiverName || c.contactName || c.linkMan || "").trim(),
    email: (c.recipientEmail || c.email || c.mail || "").trim(),
    phone: (c.phoneNumber || c.phone || c.mobile || "").trim(),
  };
}

type InvoiceLineItem = {
  id: string;
  itemName: string;
  taxClassificationCode: string;
  taxClassificationShortName: string;
  spec: string;
  unit: string;
  qty: number | null;
  unitPrice: number | null;
  inputAmount: number | null;
  taxRateType: number;
  resolveMessages?: string[];
};

type ComputedLine = InvoiceLineItem & {
  rate: number;
  netAmount: number;
  taxAmount: number;
  grossAmount: number;
  displayAmount: number;
};

type InvoiceDraftRecord = {
  id: string;
  savedAt: string;
  invoiceType: InvoiceType;
  buyerType: BuyerType;
  taxIncluded: boolean;
  contract: string;
  buyer: string;
  taxId: string;
  receiverName: string;
  deliveryEmail: string;
  deliveryPhone: string;
  remark: string;
  payee: string;
  reviewer: string;
  issuer: string;
  lines: InvoiceLineItem[];
  totalNet: number;
  totalTax: number;
  totalGross: number;
};

const STALE_PREVIEW_HINT = "开票内容已变更，请核对后重新预览。";

type IssueOutcomeState = {
  outcome: "submitted" | "auth_required" | "quota_exceeded" | "failed";
  eiscid?: string;
  invoiceId?: string | null;
  idempotencyKey?: string | null;
  authLink?: string | null;
  validationFailureType?: string | null;
  message: string;
};

type ContractOption = {
  id: number;
  contract_no: string;
  name: string;
  project_id: number;
  project_name: string;
  party_name: string;
  party_tax_id: string;
  gross_amount: string;
  status: string;
  invoiced: boolean;
  note: string;
};

type IssueResultState = {
  ok: boolean;
  invoiceId: string;
  shouldContinuePolling: boolean;
  invoiceState: number | null;
  invoiceStateText: string;
  digitalInvoiceCode?: string;
  xmlDownloadUrl?: string;
  pdfDownloadUrl?: string;
  ofdDownloadUrl?: string;
  issueFailureReason?: string;
  helpLink?: string | null;
  message: string;
};

const ENTITY_ID = 1;
const DRAFTS_STORAGE_KEY_PREFIX = "workos_lemon_invoice_drafts_v2:";
const LEGACY_DRAFTS_STORAGE_KEY = "workos_lemon_invoice_drafts_v1";

function draftsStorageKey(userId: number | string): string {
  return `${DRAFTS_STORAGE_KEY_PREFIX}${userId}`;
}

const TAX_RATE_OPTIONS: { value: number; label: string; rate: number; text: string }[] = [
  { value: 1, label: "13%", rate: 0.13, text: "13%" },
  { value: 2, label: "9%", rate: 0.09, text: "9%" },
  { value: 3, label: "6%", rate: 0.06, text: "6%" },
  { value: 4, label: "5%", rate: 0.05, text: "5%" },
  { value: 5, label: "3%", rate: 0.03, text: "3%" },
  { value: 8, label: "1%", rate: 0.01, text: "1%" },
  { value: 13, label: "0.5%", rate: 0.005, text: "0.5%" },
  { value: 9, label: "0%", rate: 0, text: "0%" },
  { value: 10, label: "免税", rate: 0, text: "免税" },
  { value: 11, label: "不征税", rate: 0, text: "不征税" },
];

const TAX_RATE_BY_TYPE = new Map(TAX_RATE_OPTIONS.map((o) => [o.value, o]));

const QUICK_ITEM_PRESETS = [
  "*会议展览服务*会议服务费",
  "*现代服务*服务费",
  "*饮料*咖啡",
  "*企业管理服务*咨询服务费",
];

function makeLineId(): string {
  return `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

function emptyLine(itemName = "", amount: number | null = null, taxRateType = 3): InvoiceLineItem {
  return {
    id: makeLineId(),
    itemName,
    taxClassificationCode: "",
    taxClassificationShortName: "",
    spec: "",
    unit: "",
    qty: amount && amount > 0 ? 1 : null,
    unitPrice: amount && amount > 0 ? amount : null,
    inputAmount: amount,
    taxRateType,
  };
}

function initialSheetLines(): InvoiceLineItem[] {
  return [emptyLine("", null, 3), emptyLine("", null, 3), emptyLine("", null, 3)];
}

function round2(n: number): number {
  return Math.round((n + Number.EPSILON) * 100) / 100;
}

function isLineEmpty(line: InvoiceLineItem): boolean {
  const hasName = line.itemName.trim() !== "";
  const hasAmt = line.inputAmount !== null && line.inputAmount !== 0;
  const hasPrice = line.unitPrice !== null && line.unitPrice !== 0;
  return !hasName && !hasAmt && !hasPrice;
}

function computeLine(line: InvoiceLineItem, taxIncluded: boolean): ComputedLine {
  const opt = TAX_RATE_BY_TYPE.get(line.taxRateType) ?? TAX_RATE_OPTIONS[2];
  const rate = opt.rate;
  const rawTotal =
    line.inputAmount !== null && Number.isFinite(line.inputAmount)
      ? round2(line.inputAmount)
      : line.qty && line.unitPrice
      ? round2(line.qty * line.unitPrice)
      : 0;
  if (taxIncluded || rate === 0) {
    const grossAmount = rawTotal;
    const netAmount = rate > 0 ? round2(grossAmount / (1 + rate)) : grossAmount;
    const taxAmount = round2(grossAmount - netAmount);
    return { ...line, rate, netAmount, taxAmount, grossAmount, displayAmount: grossAmount };
  }
  const netAmount = rawTotal;
  const taxAmount = round2(netAmount * rate);
  const grossAmount = round2(netAmount + taxAmount);
  return { ...line, rate, netAmount, taxAmount, grossAmount, displayAmount: netAmount };
}

function numberToChineseMoney(amount: number): string {
  const fraction = ["角", "分"];
  const digit = ["零", "壹", "贰", "叁", "肆", "伍", "陆", "柒", "捌", "玖"];
  const unit: string[][] = [
    ["元", "万", "亿"],
    ["", "拾", "佰", "仟"],
  ];
  const head = amount < 0 ? "负" : "";
  let num = Math.abs(round2(amount));
  let s = "";
  for (let i = 0; i < fraction.length; i += 1) {
    const d = Math.floor(num * 10 * Math.pow(10, i) + 1e-6) % 10;
    s += (digit[d] + fraction[i]).replace(/零./, "");
  }
  s = s || "整";
  num = Math.floor(num + 1e-6);
  for (let i = 0; i < unit[0].length && num > 0; i += 1) {
    let p = "";
    for (let j = 0; j < unit[1].length && num > 0; j += 1) {
      p = digit[num % 10] + unit[1][j] + p;
      num = Math.floor(num / 10);
    }
    s = p.replace(/(零.)*零$/, "").replace(/^$/, "零") + unit[0][i] + s;
  }
  return (
    head +
    s
      .replace(/(零.)*零元/, "元")
      .replace(/(零.)+/g, "零")
      .replace(/^整$/, "零元整")
  );
}

function defaultItemBySource(source: string): { itemName: string; taxRateType: number } {
  if (source.includes("会务") || source.includes("会议")) {
    return { itemName: "*会议展览服务*会议服务费", taxRateType: 3 };
  }
  if (source.includes("咖啡")) {
    return { itemName: "咖啡", taxRateType: 1 };
  }
  return { itemName: "*现代服务*服务费", taxRateType: 3 };
}

function loadSavedDrafts(userId: number | string): InvoiceDraftRecord[] {
  try {
    const raw = window.localStorage.getItem(draftsStorageKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function persistDrafts(userId: number | string, list: InvoiceDraftRecord[]): void {
  try {
    window.localStorage.setItem(draftsStorageKey(userId), JSON.stringify(list));
    window.localStorage.removeItem(LEGACY_DRAFTS_STORAGE_KEY);
  } catch {
    // ignore storage quota errors
  }
}

const SHEET_HEADER_CELL: React.CSSProperties = {
  background: "#f3f5f8",
  borderRight: "1px solid #d9dfe7",
  borderBottom: "1px solid #d9dfe7",
  padding: "7px 8px",
  fontSize: 12,
  fontWeight: 600,
  color: "#1f2937",
  whiteSpace: "nowrap",
};

const SHEET_BODY_CELL: React.CSSProperties = {
  borderRight: "1px solid #e5e9f0",
  borderBottom: "1px solid #e5e9f0",
  padding: "3px 6px",
  verticalAlign: "middle",
  background: "#ffffff",
};

export default function LemonInvoicePage({
  onNavigate,
  currentUser,
  initialSection = "home",
  standalone = false,
}: {
  onNavigate: (path: string) => void;
  currentUser: UserProfile;
  initialSection?: LemonInvoiceSection;
  standalone?: boolean;
}) {
  const [batch]=useState(()=>batchItem(currentUser.username));
  const missingBatch=new URLSearchParams(window.location.search).has("salesBatch")&&!batch;
  const defaultIssuer = currentUser.display_name || currentUser.username || "管理员";
  const canFormalIssue = currentUser.roles.some((r) => ["owner", "finance_approver"].includes(r));

  const [status, setStatus] = useState<CloudInvoiceStatus | null>(null);
  const [seller, setSeller] = useState<SellerCompany | null>(null);
  const [statusLoading, setStatusLoading] = useState<boolean>(false);

  const [activeTab, setActiveTab] = useState<string>(initialSection);

  useEffect(() => {
    const qs = new URLSearchParams(window.location.search);
    if (qs.get("view") === "drafts") {
      setActiveTab("drafts");
      return;
    }
    const hasPrefill = ["contract", "buyer", "taxId", "total", "source", "itemName", "remark"].some((k) =>
      Boolean(qs.get(k)?.trim()),
    );
    if (!hasPrefill) {
      setActiveTab(initialSection);
    }
  }, [initialSection]);
  const [invoiceType, setInvoiceType] = useState<InvoiceType>(0);
  const [buyerType, setBuyerType] = useState<BuyerType>(2);
  const [taxIncluded, setTaxIncluded] = useState<boolean>(false);
  const [buyer, setBuyer] = useState<string>("");
  const [taxId, setTaxId] = useState<string>("");
  const [customerId, setCustomerId] = useState<string>("");
  const [contract, setContract] = useState<string>("");
  const [receiverName, setReceiverName] = useState<string>("");
  const [deliveryEmail, setDeliveryEmail] = useState<string>("");
  const [deliveryPhone, setDeliveryPhone] = useState<string>("");
  const [remark, setRemark] = useState<string>("");
  const [payee, setPayee] = useState<string>("");
  const [reviewer, setReviewer] = useState<string>("");
  const [issuer, setIssuer] = useState<string>(defaultIssuer);
  const [givingUpReason, setGivingUpReason] = useState<1 | 2 | undefined>(undefined);
  const [lines, setLines] = useState<InvoiceLineItem[]>(initialSheetLines);
  const [checkedIds, setCheckedIds] = useState<string[]>([]);
  const [buyerMoreOpen, setBuyerMoreOpen] = useState(true);
  const [specialBizType, setSpecialBizType] = useState<string | undefined>(undefined);
  const [diffTaxMode, setDiffTaxMode] = useState<string | undefined>(undefined);
  const [reducedTaxMode, setReducedTaxMode] = useState<string | undefined>(undefined);
  const [contracts, setContracts] = useState<ContractOption[]>([]);
  const [contractsError, setContractsError] = useState<string>("");
  const [selectedContractId, setSelectedContractId] = useState<number | undefined>(undefined);
  const selectedContractRef = useRef<ContractOption | null>(null);
  const syncedContractInvoiceRef = useRef<string>("");
  const buyerRef = useRef<string>("");
  buyerRef.current = buyer;

  const loadContracts = useCallback(async () => {
    try {
      setContractsError("");
      const res = await apiFetch<{ items: ContractOption[] }>("/api/v1/tax-integration/cloud-invoice/contracts");
      setContracts(res.items || []);
    } catch (e) {
      setContractsError(e instanceof Error ? e.message : "合同列表加载失败");
    }
  }, []);

  useEffect(() => {
    void loadContracts();
  }, [loadContracts]);
  const [sellerMoreOpen, setSellerMoreOpen] = useState(false);
  const [bottomOpen, setBottomOpen] = useState(true);
  const [prefillSource, setPrefillSource] = useState<string>("");
  const [quickSalesOrderId, setQuickSalesOrderId] = useState<number | null>(null);

  const [buyerCandidates, setBuyerCandidates] = useState<BuyerCandidate[]>([]);
  const [searchingBuyer, setSearchingBuyer] = useState(false);
  const [resolvingCodes, setResolvingCodes] = useState(false);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [draftBusy, setDraftBusy] = useState(false);
  const [issueBusy, setIssueBusy] = useState(false);

  const [formError, setFormError] = useState<string>("");
  const [notice, setNotice] = useState<string>("");
  const [previewOpen, setPreviewOpen] = useState(false);
  const [localPreview, setLocalPreview] = useState<InvoiceDraftRecord | null>(null);
  const [previewSession] = useState(createInvoicePreviewSession);
  const [remotePreview, setRemotePreview] = useState<BoundInvoicePreview | null>(null);
  const [savedDrafts, setSavedDrafts] = useState<InvoiceDraftRecord[]>(() => loadSavedDrafts(currentUser.id));

  const [confirmPreview, setConfirmPreview] = useState<BoundInvoicePreview | null>(null);
  const [confirmInput, setConfirmInput] = useState("");
  const [issueOutcome, setIssueOutcome] = useState<(IssueOutcomeState & { preview: BoundInvoicePreview }) | null>(null);
  const [issueResult, setIssueResult] = useState<IssueResultState | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const busyRef = useRef({ preview: false, draft: false, issue: false, resolve: false });
  const anyBusy = () => Object.values(busyRef.current).some(Boolean);

  const invalidatePreview = useCallback(() => {
    previewSession.invalidate();
    setConfirmPreview(null);
    setConfirmInput("");
    setPreviewOpen(false);
    setLocalPreview(null);
    setRemotePreview(null);
  }, [previewSession]);

  const statusVersion = useRef(0);
  const loadStatus = useCallback(async (force = true) => {
    const version = ++statusVersion.current;
    setStatusLoading(true);
    try {
      const result = await invoiceContext(currentUser, force);
      if (version !== statusVersion.current) return;
      setStatus(result.status);
      setSeller(result.seller);
    } catch {
      if (version !== statusVersion.current) return;
      setSeller(null);
      setStatus(null);
    } finally {
      if (version === statusVersion.current) setStatusLoading(false);
    }
  }, [currentUser]);

  useEffect(() => {
    if (!["connection", "customers", "items"].includes(activeTab)) return;
    void loadStatus(false);
    return () => { statusVersion.current++; };
  }, [loadStatus, activeTab]);

  useEffect(() => {
    const qs = new URLSearchParams(window.location.search);
    const qContract = qs.get("contract")?.trim() || "";
    const qBuyer = batch?.buyer || qs.get("buyer")?.trim() || "";
    const qTaxId = batch?.taxId || qs.get("taxId")?.trim() || "";
    const qTotal = batch?.part.amount || qs.get("total")?.trim() || "";
    const qQty = qs.get("qty")?.trim() || "";
    const qSource = batch ? "咖啡销售单批量开票" : qs.get("source")?.trim() || "";
    const qInvoiceType = qs.get("invoiceType")?.trim();
    const qItemName = qs.get("itemName")?.trim() || "";
    const qRate = qs.get("rate")?.trim() || "";
    const qRemark = batch?.part.remark || qs.get("remark")?.trim() || "";
    const qReceiverName = qs.get("receiverName")?.trim() || "";
    const qEmail = qs.get("email")?.trim() || "";
    const qPhone = qs.get("phone")?.trim() || "";
    const qSalesOrderId = Number(qs.get("salesOrderId") || 0) || null;
    if (!qContract && !qBuyer && !qTaxId && !qTotal && !qSource && !qItemName && !qRemark && !qInvoiceType && !qReceiverName && !qEmail && !qPhone) return;
    if (qSalesOrderId && !batch) setQuickSalesOrderId(qSalesOrderId);

    const savedContact = qBuyer ? loadBuyerContacts(currentUser.id)[qBuyer] : undefined;
    if (qInvoiceType === "0" || qInvoiceType === "1") {
      const t = Number(qInvoiceType) as InvoiceType;
      setInvoiceType(t);
      if (t === 1) setBuyerType(2);
    } else if (savedContact?.buyerType) {
      setBuyerType(savedContact.buyerType);
    }
    if (qBuyer) setBuyer(qBuyer);
    if (qTaxId || savedContact?.taxId) setTaxId(qTaxId || savedContact?.taxId || "");
    if (qReceiverName || savedContact?.receiverName) setReceiverName(qReceiverName || savedContact?.receiverName || "");
    if (qEmail || savedContact?.email) setDeliveryEmail(qEmail || savedContact?.email || "");
    if (qPhone || savedContact?.phone) setDeliveryPhone(qPhone || savedContact?.phone || "");
    if (qContract) {
      setContract(qContract);
      setBuyerMoreOpen(true);
    }
    if (qRemark) {
      setRemark(qRemark);
      setBottomOpen(true);
    } else if (qContract) {
      const coffeeRemark = qSource === "咖啡销售单" ? coffeeSalesInvoiceRemark(qBuyer, qContract) : "";
      setRemark(coffeeRemark || `业务单号：${qContract}${qSource ? `（${qSource}）` : ""}`);
    }
    const preset = defaultItemBySource(qSource);
    const rateMatch = qRate ? TAX_RATE_OPTIONS.find((o) => o.text === qRate) : undefined;
    const rateType = rateMatch?.value ?? preset.taxRateType;
    const parsedTotal = Number(qTotal);
    const amount = Number.isFinite(parsedTotal) && parsedTotal > 0 ? round2(parsedTotal) : null;
    const goods=batch?.part.items||[];
    const coffeeLine = qSource === "咖啡销售单" ? resolveCoffeeInvoiceLine(amount, qQty) : null;
    if (batch && goods.length && goods.length<=100 && goods.every(g=>g.name && Number(g.amount)>0 && Number(g.amount)===round2(Number(g.amount))) &&
        round2(goods.reduce((sum,g)=>sum+Number(g.amount),0))===amount) {
      setTaxIncluded(true);
      setLines(goods.map(g=>({...emptyLine(g.name,Number(g.amount),rateType),qty:null,unitPrice:null})));
    } else if (qItemName || amount || qSource) {
      setTaxIncluded(true);
      setLines([
        {
          id: makeLineId(),
          itemName: batch ? "" : qItemName || preset.itemName,
          taxClassificationCode: "",
          taxClassificationShortName: "",
          spec: "",
          unit: "项",
          qty: coffeeLine ? coffeeLine.qty : amount ? 1 : null,
          unitPrice: coffeeLine ? coffeeLine.unitPrice : amount,
          inputAmount: amount,
          taxRateType: rateType,
        },
        emptyLine("", null, rateType),
        emptyLine("", null, rateType),
      ]);
    }
    if (qSource) setPrefillSource(qSource);
    invalidatePreview();
    setActiveTab("issue");
  }, [invalidatePreview]);

  useEffect(() => {
    return () => {
      if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
    };
  }, []);

  const computedLines = useMemo(
    () => lines.map((line) => computeLine(line, taxIncluded)),
    [lines, taxIncluded],
  );

  const activeComputedLines = useMemo(
    () => computedLines.filter((l) => !isLineEmpty(l)),
    [computedLines],
  );

  const totals = useMemo(() => {
    const totalDisplay = round2(activeComputedLines.reduce((sum, l) => sum + l.displayAmount, 0));
    const totalNet = round2(activeComputedLines.reduce((sum, l) => sum + l.netAmount, 0));
    const totalTax = round2(activeComputedLines.reduce((sum, l) => sum + l.taxAmount, 0));
    const totalGross = round2(activeComputedLines.reduce((sum, l) => sum + l.grossAmount, 0));
    return { totalDisplay, totalNet, totalTax, totalGross };
  }, [activeComputedLines]);

  const needsSmallScaleReason = (!seller || seller.taxpayerType === 1) && activeComputedLines.some((l) => l.taxRateType === 5);

  const updateLine = <K extends keyof InvoiceLineItem>(id: string, key: K, value: InvoiceLineItem[K]) => {
    setLines((prev) =>
      prev.map((line) => {
        if (line.id !== id) return line;
        const next: InvoiceLineItem = { ...line, [key]: value };
        if (key === "itemName") {
          next.taxClassificationCode = "";
          next.taxClassificationShortName = "";
          next.resolveMessages = undefined;
        }
        if (key === "qty" || key === "unitPrice") {
          const q = key === "qty" ? (value as number | null) : line.qty;
          const p = key === "unitPrice" ? (value as number | null) : line.unitPrice;
          if (q !== null && p !== null && Number.isFinite(q) && Number.isFinite(p)) {
            next.inputAmount = round2(q * p);
          }
        }
        if (key === "inputAmount") {
          const amt = value as number | null;
          if (amt !== null && Number.isFinite(amt) && line.qty && line.qty > 0) {
            next.unitPrice = Number((amt / line.qty).toFixed(4));
          }
        }
        return next;
      }),
    );
    invalidatePreview();
  };

  const addLine = () => {
    setLines((prev) => [...prev, emptyLine("", null, 3)]);
    invalidatePreview();
  };

  const removeCheckedLines = () => {
    if (!checkedIds.length) return;
    setLines((prev) => {
      const remaining = prev.filter((l) => !checkedIds.includes(l.id));
      return remaining.length ? remaining : initialSheetLines();
    });
    setCheckedIds([]);
    invalidatePreview();
  };

  const resetForm = () => {
    setInvoiceType(0);
    setBuyerType(2);
    setTaxIncluded(false);
    setBuyer("");
    setTaxId("");
    setCustomerId("");
    setContract("");
    setSelectedContractId(undefined);
    selectedContractRef.current = null;
    syncedContractInvoiceRef.current = "";
    setReceiverName("");
    setDeliveryEmail("");
    setDeliveryPhone("");
    setRemark("");
    setPayee("");
    setReviewer("");
    setIssuer(defaultIssuer);
    setGivingUpReason(undefined);
    setLines(initialSheetLines());
    setCheckedIds([]);
    setBuyerCandidates([]);
    setPrefillSource("");
    setQuickSalesOrderId(null);
    setFormError("");
    setNotice("");
    setIssueOutcome(null);
    setIssueResult(null);
    invalidatePreview();
  };

  const buildPayloadBody = (computed: ComputedLine[] = activeComputedLines) => ({
    sales_order_ids:batch?.part.ids||[],
    quick_sales_order_id:batch ? null : quickSalesOrderId,
    sales_note:batch?.note||"",
    sales_channel:batch?.part.channel||"",
    entity_id: ENTITY_ID,
    invoice_type: invoiceType,
    buyer_type: buyerType,
    buyer_name: buyer.trim(),
    buyer_tax_id: taxId.trim(),
    customer_id: customerId,
    contract_no: contract.trim(),
    receiver_name: receiverName.trim(),
    delivery_email: deliveryEmail.trim(),
    delivery_phone: deliveryPhone.trim(),
    remark: remark.trim(),
    payee: payee.trim(),
    reviewer: reviewer.trim(),
    issuer: issuer.trim() || defaultIssuer,
    giving_up_reason:
      (!seller || seller.taxpayerType === 1) && computed.some((l) => l.taxRateType === 5) ? givingUpReason ?? null : null,
    flow_id: remotePreview?.flowId ?? "",
    lines: computed.map((c) => ({
      item_name: c.itemName.trim(),
      item_tax_classification_code: c.taxClassificationCode.trim(),
      item_tax_classification_short_name: c.taxClassificationShortName.trim(),
      spec: c.spec.trim(),
      unit: c.unit.trim(),
      quantity: c.qty && c.qty > 0 ? c.qty : null,
      unit_price: c.qty && c.qty > 0 ? Number((c.netAmount / c.qty).toFixed(6)) : null,
      tax_rate_type: c.taxRateType,
      amount: c.netAmount.toFixed(2),
      tax: c.taxAmount.toFixed(2),
      amount_include_tax: c.grossAmount.toFixed(2),
    })),
  });

  const buildLocalSnapshot = (requireValid: boolean, sourceLines: InvoiceLineItem[] = lines): InvoiceDraftRecord | null => {
    setFormError("");
    const cleanBuyer = buyer.trim();
    const cleanTaxId = taxId.trim();
    const nonEmpty = sourceLines.filter((l) => !isLineEmpty(l));
    if (requireValid && !cleanBuyer) {
      setFormError("请填写购买方名称（抬头）");
      return null;
    }
    if (requireValid && invoiceType === 1 && (buyerType !== 2 || !cleanTaxId)) {
      setFormError("开具专用发票时购买方必须为企业且填写纳税人识别号");
      return null;
    }
    if (requireValid && nonEmpty.length === 0) {
      setFormError("请至少填写一行商品或服务项目");
      return null;
    }
    if (requireValid && nonEmpty.some((l) => !l.itemName.trim())) {
      setFormError("请补齐已填金额行的项目名称");
      return null;
    }
    const snapshotComputed = nonEmpty.map((l) => computeLine(l, taxIncluded));
    const snapshotTotals = {
      totalNet: round2(snapshotComputed.reduce((sum, l) => sum + l.netAmount, 0)),
      totalTax: round2(snapshotComputed.reduce((sum, l) => sum + l.taxAmount, 0)),
      totalGross: round2(snapshotComputed.reduce((sum, l) => sum + l.grossAmount, 0)),
    };
    if (requireValid && snapshotTotals.totalGross <= 0) {
      setFormError("价税合计金额必须大于 0");
      return null;
    }
    return {
      id: `DRAFT-${Date.now()}`,
      savedAt: new Date().toLocaleString("zh-CN", { hour12: false }),
      invoiceType,
      buyerType,
      taxIncluded,
      contract: contract.trim(),
      buyer: cleanBuyer,
      taxId: cleanTaxId,
      receiverName: receiverName.trim(),
      deliveryEmail: deliveryEmail.trim(),
      deliveryPhone: deliveryPhone.trim(),
      remark: remark.trim(),
      payee: payee.trim(),
      reviewer: reviewer.trim(),
      issuer: issuer.trim() || defaultIssuer,
      lines: nonEmpty.map((l) => ({ ...l, itemName: l.itemName.trim(), spec: l.spec.trim(), unit: l.unit.trim() })),
      totalNet: snapshotTotals.totalNet,
      totalTax: snapshotTotals.totalTax,
      totalGross: snapshotTotals.totalGross,
    };
  };

  const handleSearchBuyer = async () => {
    if (status && !status.ready) {
      setFormError("正式开票通道尚未开启，无法检索柠檬云客户库；可直接手工填写购方抬头与税号。");
      return;
    }
    const kw = buyer.trim();
    if (!kw) {
      setFormError("请先输入购买方名称关键字再查询");
      return;
    }
    setSearchingBuyer(true);
    setFormError("");
    try {
      const res = await apiFetch<{ items: BuyerCandidate[] }>(
        `/api/v1/tax-integration/cloud-invoice/customers?entity_id=${ENTITY_ID}&keyword=${encodeURIComponent(kw)}`,
      );
      setBuyerCandidates(res.items || []);
      if (!res.items?.length) {
        setNotice("柠檬云客户库未命中匹配企业，请直接补齐购方抬头与税号。");
      } else if (res.items.length === 1) {
        const c = res.items[0];
        const bName = c.customerName || c.name || kw;
        const bTax = c.taxNo || c.uscic || "";
        const contact = extractContactFromCandidate(c);
        const cached = loadBuyerContacts(currentUser.id)[bName];
        setBuyer(bName);
        setTaxId(bTax || cached?.taxId || "");
        setCustomerId(String(c.customerId || c.id || ""));
        if (c.type === 1 || c.type === 2) setBuyerType(c.type);
        const nextRecv = contact.receiverName || cached?.receiverName || "";
        const nextEmail = contact.email || cached?.email || "";
        const nextPhone = contact.phone || cached?.phone || "";
        if (nextRecv) setReceiverName(nextRecv);
        if (nextEmail) setDeliveryEmail(nextEmail);
        if (nextPhone) setDeliveryPhone(nextPhone);
        saveBuyerContact(currentUser.id, bName, { taxId: bTax, buyerType: c.type === 1 ? 1 : 2, receiverName: nextRecv, email: nextEmail, phone: nextPhone });
        setNotice(
          nextEmail || nextPhone
            ? `已匹配购方「${bName}」，并自动填入接收信息（${[nextRecv, nextEmail, nextPhone].filter(Boolean).join(" / ")}）。`
            : "已自动匹配唯一购方客户。",
        );
        invalidatePreview();
      } else {
        setBuyerMoreOpen(true);
        setNotice(`查到 ${res.items.length} 条候选购方，请在购方扩展栏选择。`);
      }
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "查询购方客户失败");
    } finally {
      setSearchingBuyer(false);
    }
  };

  const resolveMissingTaxItems = async (
    currentLines: InvoiceLineItem[],
    onlyMissing: boolean,
  ): Promise<{ lines: InvoiceLineItem[]; ok: boolean; error?: string; failed?: number }> => {
    const targets = collectTaxResolveTargets(currentLines, onlyMissing);
    if (!targets.length) {
      return { lines: currentLines, ok: true, failed: 0 };
    }
    setResolvingCodes(true);
    try {
      const res = await apiFetch<{ items: TaxResolveResultItem[] }>(
        "/api/v1/tax-integration/cloud-invoice/tax-items/resolve",
        {
          method: "POST",
          body: JSON.stringify({
            entity_id: ENTITY_ID,
            rows: targets.map((t) => ({
              item_name: t.itemName,
              spec: t.spec,
              unit: t.unit,
              tax_rate_text: TAX_RATE_BY_TYPE.get(t.taxRateType)?.text ?? "",
            })),
          }),
        },
      );
      const items = res.items || [];
      const resolvedLines = applyTaxResolveResults(currentLines, targets, items);
      const failed = items.filter((x) => !x.ok).length;
      return { lines: resolvedLines, ok: true, failed };
    } catch (e) {
      return {
        lines: currentLines,
        ok: false,
        error: e instanceof Error ? e.message : "商品批量赋码失败",
      };
    } finally {
      setResolvingCodes(false);
    }
  };

  const handleResolveTaxItems = async () => {
    if (anyBusy()) return;
    const targets = collectTaxResolveTargets(lines, false);
    if (!targets.length) {
      setFormError("请先至少填写一行项目名称再赋码");
      return;
    }
    setFormError("");
    const request = previewSession.begin();
    busyRef.current.resolve = true;
    const result = await resolveMissingTaxItems(lines, false).finally(() => {
      busyRef.current.resolve = false;
    });
    if (!request.isCurrent()) {
      setFormError("赋码期间开票内容已变更，请核对后重新赋码。");
      return;
    }
    if (!result.ok) {
      setFormError(result.error || "商品批量赋码失败");
      return;
    }
    setLines(result.lines);
    invalidatePreview();
    const failed = result.failed ?? 0;
    setNotice(
      failed === 0
        ? "已赋码成功，请核对后点击「发票预览」或「发票开具」。"
        : `赋码完成，其中 ${failed} 行有提示，请检查项目名称下方的说明。`,
    );
  };

  const batchError = missingBatch ? "开票方案已失效，请返回销售单重新选择" :
    batch && (remark.trim()!==batch.part.remark || buyer.trim()!==batch.buyer ||
    (batch.taxId && taxId.trim()!==batch.taxId) || totals.totalGross.toFixed(2)!==batch.part.amount)
      ? "购方、备注或价税合计与批量开票方案不符，请核对或返回销售单调整" : "";
  const generatePreviewCore = async (openModal = true): Promise<BoundInvoicePreview | null> => {
    if(batchError){setFormError(batchError);return null;}
    const snap = buildLocalSnapshot(true);
    if (!snap) return null;
    saveBuyerContact(currentUser.id, snap.buyer, {
      taxId: snap.taxId,
      buyerType: snap.buyerType,
      receiverName: snap.receiverName,
      email: snap.deliveryEmail,
      phone: snap.deliveryPhone,
    });
    invalidatePreview();
    setNotice("");
    setLocalPreview(snap);

    if (status && !status.ready) {
      if (openModal) setPreviewOpen(true);
      setNotice("已生成模拟票面预览（正式开票通道尚未开启）。");
      return null;
    }

    const request = previewSession.begin();
    let workingLines = lines;
    let autoResolved = false;
    if (listLinesMissingTaxFields(workingLines).length > 0) {
      const resolved = await resolveMissingTaxItems(workingLines, true);
      if (!request.isCurrent()) {
        setFormError(STALE_PREVIEW_HINT);
        return null;
      }
      if (!resolved.ok) {
        setFormError(`自动赋码失败，已停止生成预览：${resolved.error || "请稍后重试"}`);
        return null;
      }
      workingLines = resolved.lines;
      autoResolved = true;
      setLines(workingLines);
      const resolvedSnap = buildLocalSnapshot(true, workingLines);
      if (!resolvedSnap) return null;
      setLocalPreview(resolvedSnap);
    }

    const resolvedComputedLines = workingLines
      .filter((l) => !isLineEmpty(l))
      .map((l) => computeLine(l, taxIncluded));
    const stillMissing = listLinesMissingTaxFields(workingLines);
    if (stillMissing.length > 0) {
      setFormError(
        `自动赋码后仍有 ${stillMissing.length} 行缺少税收分类编码或简称，请检查项目名称下方的赋码提示或手动点「赋码」后重试。`,
      );
      return null;
    }

    if (batch) {
      const nextTotalGross = round2(resolvedComputedLines.reduce((sum, l) => sum + l.grossAmount, 0));
      if (
        remark.trim() !== batch.part.remark ||
        buyer.trim() !== batch.buyer ||
        (batch.taxId && taxId.trim() !== batch.taxId) ||
        nextTotalGross.toFixed(2) !== batch.part.amount
      ) {
        setFormError("自动赋码后购方、备注或价税合计与批量开票方案不符，请核对或返回销售单调整");
        return null;
      }
    }

    setPreviewBusy(true);
    setFormError("");
    try {
      const payload = buildPayloadBody(resolvedComputedLines);
      const res = await apiFetch<RemotePreviewLike>("/api/v1/tax-integration/cloud-invoice/preview", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const accepted = request.accept(res, payload);
      if (!accepted) {
        setFormError(request.isCurrent() ? "未取得有效的云端预览批次，请重新预览。" : STALE_PREVIEW_HINT);
        return null;
      }
      setRemotePreview(accepted);
      if (openModal) setPreviewOpen(true);
      setNotice(
        autoResolved
          ? "已自动补齐税收分类编码并生成柠檬云预览批次，核对无误后可点击「发票开具」或推送草稿。"
          : "柠檬云预览批次已生成，核对无误后可点击「发票开具」或推送草稿。",
      );
      return accepted;
    } catch (e) {
      setFormError(!request.isCurrent() ? STALE_PREVIEW_HINT : e instanceof Error ? e.message : "生成柠檬云预览失败");
      return null;
    } finally {
      setPreviewBusy(false);
    }
  };

  const handleGeneratePreview = async (openModal = true): Promise<BoundInvoicePreview | null> => {
    if (anyBusy()) return null;
    busyRef.current.preview = true;
    try {
      return await generatePreviewCore(openModal);
    } finally {
      busyRef.current.preview = false;
    }
  };

  const checkedPreview = () => {
    if (remotePreview && remotePreview === previewSession.current && previewSession.matches(buildPayloadBody())) {
      return remotePreview;
    }
    invalidatePreview();
    setFormError(STALE_PREVIEW_HINT);
    return null;
  };

  const handleClickIssueButton = async () => {
    if (anyBusy()) return;
    if(batchError){setFormError(batchError);return;}
    if (status && !status.ready) {
      setFormError("正式开票通道尚未开启：请先配置 LEMONCLAW_INVOICE_LIVE_ENABLED=true 与 LEMONCLAW_API_KEY。");
      return;
    }
    if (!canFormalIssue) {
      setFormError("仅 owner 或 finance_approver 角色可执行正式开票。");
      return;
    }
    busyRef.current.issue = true;
    try {
      if (remotePreview && !checkedPreview()) return;
      const currentPreview = await remotePreviewForFormalIssue(remotePreview, () =>
        generatePreviewCore(false),
      );
      if (!currentPreview || currentPreview !== previewSession.current) return;
      setConfirmInput("");
      setConfirmPreview(currentPreview);
    } finally {
      busyRef.current.issue = false;
    }
  };

  const handleSaveRemoteDraft = async () => {
    if (anyBusy()) return;
    if(batch||missingBatch){setFormError("请通过销售单批量开票方案继续处理，普通草稿不会保留订单关联");return;}
    if (!remotePreview) {
      setFormError("请先点击「发票预览」生成柠檬云预览批次，再推送草稿。");
      return;
    }
    const startedPreview = checkedPreview();
    if (!startedPreview) return;
    busyRef.current.draft = true;
    setDraftBusy(true);
    setFormError("");
    try {
      await apiFetch("/api/v1/tax-integration/cloud-invoice/save-draft", {
        method: "POST",
        body: JSON.stringify({
          ...buildPayloadBody(),
          batch_id: startedPreview.batchId,
          retry: false,
        }),
      });
      const next = resolvePreviewAfterDraftSave(previewSession.current, startedPreview, true);
      if (next.clearLocalPreview) invalidatePreview();
      setNotice(REMOTE_DRAFT_SAVED_NOTICE);
    } catch (e) {
      setFormError(e instanceof Error ? e.message : "推送柠檬云草稿失败");
    } finally {
      busyRef.current.draft = false;
      setDraftBusy(false);
    }
  };

  const pollIssueResult = useCallback(async (eiscid: string, invoiceId: string) => {
    try {
      const res = await apiFetch<IssueResultState>(
        `/api/v1/tax-integration/cloud-invoice/issue-result?entity_id=${ENTITY_ID}&eiscid=${encodeURIComponent(eiscid)}&invoice_id=${encodeURIComponent(invoiceId)}`,
      );
      setIssueResult(res);
      if (res.ok && res.shouldContinuePolling) {
        if (pollTimerRef.current) window.clearTimeout(pollTimerRef.current);
        pollTimerRef.current = window.setTimeout(() => {
          void pollIssueResult(eiscid, invoiceId);
        }, 5000);
      } else if (
        res.ok &&
        !res.shouldContinuePolling &&
        res.invoiceState === 30
      ) {
        const picked = selectedContractRef.current;
        const syncKey = `${picked?.id || ""}:${res.digitalInvoiceCode || res.invoiceId}`;
        if (picked && syncedContractInvoiceRef.current !== syncKey) {
          const currentBuyer = buyerRef.current.trim();
          if (picked.party_name && (!currentBuyer || picked.party_name.trim() !== currentBuyer)) {
            setNotice(
              `发票已开具成功，但当前购方「${currentBuyer || "未填"}」与所选合同甲方「${picked.party_name}」不一致，已跳过自动标记合同，请人工核对。`
            );
          } else {
            try {
              await apiFetch(`/api/v1/tax-integration/cloud-invoice/contracts/${picked.id}/mark-invoiced`, {
                method: "POST",
                body: JSON.stringify({
                  invoice_no: res.digitalInvoiceCode || "",
                  invoice_id: res.invoiceId || "",
                  buyer_name: currentBuyer,
                }),
              });
              syncedContractInvoiceRef.current = syncKey;
              setNotice(`开票成功，已自动同步标记至合同「${picked.name}」（${picked.contract_no}）。`);
              void loadContracts();
            } catch (syncErr) {
              const reason = syncErr instanceof Error ? syncErr.message : "合同回写失败";
              setNotice(`开票已成功，但自动标记合同「${picked.name}」失败（${reason}），请稍后手动核对合同开票状态。`);
            }
          }
        }
      }
    } catch (e) {
      setIssueResult({
        ok: false,
        invoiceId,
        shouldContinuePolling: false,
        invoiceState: null,
        invoiceStateText: "查询失败",
        message: e instanceof Error ? e.message : "开票结果查询失败",
      });
    }
  }, []);

  const clearStalePreviewAfterIssueRejection = (startedPreview: BoundInvoicePreview) => {
    if (previewSession.current === startedPreview) invalidatePreview();
  };

  const submitFormalIssue = async (confirmationText: string, reuseIdempotencyKey = "") => {
    if (anyBusy()) return;
    const startedPreview = checkedPreview();
    if (!startedPreview) return;
    if (startedPreview !== (reuseIdempotencyKey ? issueOutcome?.preview : confirmPreview)) {
      setFormError(STALE_PREVIEW_HINT);
      return;
    }
    if(batchError){setFormError(batchError);return;}
    busyRef.current.issue = true;
    setIssueBusy(true);
    setFormError("");
    setIssueResult(null);
    try {
      const res = await apiFetch<IssueOutcomeState>("/api/v1/tax-integration/cloud-invoice/issue", {
        method: "POST",
        body: JSON.stringify({
          ...buildPayloadBody(),
          batch_id: startedPreview.batchId,
          confirmation_text: confirmationText,
          idempotency_key: reuseIdempotencyKey,
        }),
      });
      setIssueOutcome({ ...res, preview: startedPreview });
      setConfirmPreview(null);
      setPreviewOpen(false);
      setConfirmInput("");
      if (res.outcome === "failed" && isPreviewSavedDraftRejection(res.message)) {
        clearStalePreviewAfterIssueRejection(startedPreview);
        setFormError(PREVIEW_SAVED_DRAFT_REJECTION_HINT);
        return;
      }
      if (res.outcome === "submitted" && res.invoiceId && res.eiscid) {
        void pollIssueResult(res.eiscid, res.invoiceId);
      }
    } catch (e) {
      const message = e instanceof Error ? e.message : "正式开票提交失败";
      if (isPreviewSavedDraftRejection(message)) {
        clearStalePreviewAfterIssueRejection(startedPreview);
        setFormError(PREVIEW_SAVED_DRAFT_REJECTION_HINT);
        return;
      }
      setFormError(`${message}。${ISSUE_UNKNOWN_OUTCOME_HINT}`);
    } finally {
      busyRef.current.issue = false;
      setIssueBusy(false);
    }
  };

  const handleSaveLocalDraft = () => {
    if(batch||missingBatch){setFormError("批量开票方案已保存在本标签页，请从销售单继续处理");return;}
    const snap = buildLocalSnapshot(false);
    if (!snap) return;
    saveBuyerContact(currentUser.id, snap.buyer, {
      taxId: snap.taxId,
      buyerType: snap.buyerType,
      receiverName: snap.receiverName,
      email: snap.deliveryEmail,
      phone: snap.deliveryPhone,
    });
    const next = [snap, ...savedDrafts].slice(0, 50);
    setSavedDrafts(next);
    persistDrafts(currentUser.id, next);
    setNotice("已保存至本地「开票草稿」。");
  };

  const handleLoadDraft = (rec: InvoiceDraftRecord) => {
    setInvoiceType(rec.invoiceType);
    setBuyerType(rec.buyerType ?? 2);
    setTaxIncluded(rec.taxIncluded);
    setContract(rec.contract);
    setSelectedContractId(undefined);
    selectedContractRef.current = null;
    syncedContractInvoiceRef.current = "";
    setBuyer(rec.buyer);
    setTaxId(rec.taxId);
    setReceiverName(rec.receiverName || "");
    setDeliveryEmail(rec.deliveryEmail || "");
    setDeliveryPhone(rec.deliveryPhone || "");
    setRemark(rec.remark);
    setPayee(rec.payee || "");
    setReviewer(rec.reviewer || "");
    setIssuer(rec.issuer);
    const loaded = rec.lines.length
      ? rec.lines.map((l) => ({ ...l, id: makeLineId() }))
      : [];
    while (loaded.length < 3) loaded.push(emptyLine("", null, 3));
    setLines(loaded);
    setCheckedIds([]);
    invalidatePreview();
    setFormError("");
    setNotice(`已载入草稿：${rec.buyer || "未填购方"}（¥${rec.totalGross.toFixed(2)}）`);
    setActiveTab("issue");
  };

  const handleDeleteDraft = (id: string) => {
    const next = savedDrafts.filter((d) => d.id !== id);
    setSavedDrafts(next);
    persistDrafts(currentUser.id, next);
  };

  const anyBusyState = previewBusy || draftBusy || issueBusy || resolvingCodes;

  const moreMenuItems: MenuProps["items"] = [
    {
      key: "save-remote-draft",
      label: "推送柠檬云草稿",
      disabled: status?.ready === false || !remotePreview || anyBusyState,
      onClick: () => void handleSaveRemoteDraft(),
    },
    {
      key: "save-local-draft",
      label: "保存本地草稿",
      onClick: handleSaveLocalDraft,
    },
    {
      key: "resolve",
      label: "一键赋码（柠檬云）",
      disabled: status?.ready === false || anyBusyState,
      onClick: () => void handleResolveTaxItems(),
    },
    { type: "divider" },
    {
      key: "reset",
      label: "清空重置",
      danger: true,
      onClick: resetForm,
    },
  ];

  const invoiceTitle =
    invoiceType === 1 ? "电子发票（增值税专用发票）" : "电子发票（普通发票）";
  const sellerName = seller?.name || status?.entity_name || "浙江柴本网络科技有限公司";
  const sellerTaxId = seller?.uscic || "91331021MA2HJK362B";

  const allChecked = lines.length > 0 && checkedIds.length === lines.length;

  const statusBar = (
    <Space size="small" wrap>
      <Tag color="blue" style={{ marginInlineEnd: 0 }}>{sellerName}</Tag>
      {!status ? <Tag>开票时核验</Tag> : status.ready ? (
        <Tag color="success" style={{ marginInlineEnd: 0 }}>正式通道已就绪</Tag>
      ) : (
        <Tag color="orange" style={{ marginInlineEnd: 0 }}>未接通 · 预览模式</Tag>
      )}
      <Button size="small" title="重新核对柠檬云登录状态和销方资料" disabled={statusLoading} icon={<SyncOutlined spin={statusLoading} />} onClick={() => void loadStatus()} />
      <Button size="small" onClick={() => onNavigate("/treasury/invoices-out")}>开具发票台账</Button>
    </Space>
  );

  const tabItems = [
          {
            key: "home",
            label: "首页",
            children: (
              <LemonInvoiceDashboard
                entityId={ENTITY_ID}
                liveReady={!!status?.ready}
                onOpenIssue={(t) => {
                  if (standalone) {
                    onNavigate(`/lemon/invoice/issue?invoiceType=${t}`);
                  } else {
                    setInvoiceType(t);
                    invalidatePreview();
                    setActiveTab("issue");
                  }
                }}
                onOpenDrafts={() => {
                  if (standalone) onNavigate("/lemon/invoice/issue?view=drafts");
                  else setActiveTab("drafts");
                }}
                onNavigate={onNavigate}
              />
            ),
          },
          {
            key: "issue",
            label: "立即开票",
            children: (
              <div
                style={{
                  background: "#ffffff",
                  border: "1px solid #e5e9f0",
                  borderRadius: 6,
                  padding: "12px 16px 18px",
                }}
              >
                {(batch||missingBatch)&&<Alert style={{marginBottom:10}} type="info" showIcon
                  message={batch ? `第 ${batch.index+1}/${batch.parts.length} 张 · ${batch.part.channel||batch.part.platform} · ${batch.part.ids.length} 单 · ¥${batch.part.amount} · 请核对货品、税率和购方` : batchError}
                  description={batch&&<div>{batch.part.remark}
                    <details><summary>核对商品及订单金额（按实际情况选择税收分类和税率）</summary>
                    {batch.part.items.map(g=><div key={g.sku+g.name}>{g.sku}　{g.name}　¥{g.amount}</div>)}</details></div>}
                  action={<Button onClick={()=>onNavigate("/coffee/sales?billing=1")}>返回拆票清单</Button>}/>}
                {prefillSource && (
                  <Alert
                    style={{ marginBottom: 10 }}
                    type="info"
                    showIcon
                    closable
                    onClose={() => setPrefillSource("")}
                    message={`已从「${prefillSource}」自动带入开票信息，请核对后预览或开具。`}
                  />
                )}
                {formError && (
                  <Alert
                    style={{ marginBottom: 10 }}
                    type="error"
                    showIcon
                    closable
                    onClose={() => setFormError("")}
                    message={formError}
                  />
                )}
                {notice && (
                  <Alert
                    style={{ marginBottom: 10 }}
                    type="success"
                    showIcon
                    closable
                    onClose={() => setNotice("")}
                    message={notice}
                  />
                )}
                {issueOutcome && (
                  <Alert
                    style={{ marginBottom: 10 }}
                    type={
                      issueOutcome.outcome === "submitted"
                        ? issueResult?.invoiceState === 30
                          ? "success"
                          : issueResult?.invoiceState === 20
                          ? "error"
                          : "info"
                        : issueOutcome.outcome === "auth_required"
                        ? "warning"
                        : "error"
                    }
                    showIcon
                    message={
                      issueOutcome.outcome === "submitted"
                        ? issueResult?.message || issueOutcome.message
                        : issueOutcome.outcome === "auth_required"
                        ? "税局登录或数电授权校验未通过，已停止开票"
                        : issueOutcome.outcome === "quota_exceeded"
                        ? "开票额度校验未通过，已停止开票"
                        : `开票请求提交失败：${issueOutcome.message}`
                    }
                    description={
                      <Space wrap size="small">
                        {issueOutcome.invoiceId && <span>发票 ID：{issueOutcome.invoiceId}</span>}
                        {issueResult?.digitalInvoiceCode && <span>数电票号码：<strong>{issueResult.digitalInvoiceCode}</strong></span>}
                        {issueResult?.pdfDownloadUrl && (
                          <Button size="small" type="primary" href={issueResult.pdfDownloadUrl} target="_blank">下载 PDF</Button>
                        )}
                        {issueResult?.ofdDownloadUrl && (
                          <Button size="small" href={issueResult.ofdDownloadUrl} target="_blank">下载 OFD</Button>
                        )}
                        {issueResult?.xmlDownloadUrl && (
                          <Button size="small" href={issueResult.xmlDownloadUrl} target="_blank">下载 XML</Button>
                        )}
                        {issueResult?.helpLink && (
                          <a href={issueResult.helpLink} target="_blank" rel="noreferrer">查看帮助</a>
                        )}
                        {issueOutcome.outcome === "submitted" && issueOutcome.eiscid && issueOutcome.invoiceId && (
                          <Button size="small" onClick={() => void pollIssueResult(issueOutcome.eiscid!, issueOutcome.invoiceId!)}>
                            刷新结果
                          </Button>
                        )}
                        {issueOutcome.outcome === "auth_required" && issueOutcome.authLink && (
                          <Button size="small" type="primary" href={issueOutcome.authLink} target="_blank">
                            前往数电认证
                          </Button>
                        )}
                        {issueOutcome.preview === remotePreview && issueOutcome.idempotencyKey && (issueOutcome.outcome === "auth_required" || issueOutcome.outcome === "quota_exceeded") && (
                          <Button
                            size="small"
                            loading={issueBusy}
                            onClick={() => void submitFormalIssue(
                              issueOutcome.outcome === "auth_required" ? "已完成认证，重新开票" : "额度已处理，重新开票",
                              issueOutcome.idempotencyKey!,
                            )}
                          >
                            复用原幂等键重新开票
                          </Button>
                        )}
                      </Space>
                    }
                  />
                )}

                {/* 1. Top Toolbar — matches screenshot */}
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 12,
                    flexWrap: "wrap",
                    paddingBottom: 12,
                    borderBottom: "1px solid #eef1f6",
                  }}
                >
                  <Space wrap size={16}>
                    <Space size={6}>
                      <span style={{ fontSize: 13, color: "#374151" }}>发票类型：</span>
                      <Radio.Group
                        value={invoiceType}
                        onChange={(e) => {
                          const t = e.target.value as InvoiceType;
                          setInvoiceType(t);
                          if (t === 1) setBuyerType(2);
                          invalidatePreview();
                        }}
                      >
                        <Radio value={0}>普通发票</Radio>
                        <Radio value={1}>专用发票</Radio>
                      </Radio.Group>
                    </Space>
                    <Space size={6}>
                      <span style={{ fontSize: 13, color: "#374151" }}>特定业务：</span>
                      <Select
                        size="small"
                        allowClear
                        placeholder="非必选"
                        style={{ width: 118 }}
                        value={specialBizType}
                        onChange={(v) => {
                          setSpecialBizType(v);
                          invalidatePreview();
                        }}
                        options={[
                          { value: "building", label: "建筑服务" },
                          { value: "real_estate_lease", label: "不动产租赁" },
                          { value: "real_estate_sale", label: "不动产销售" },
                          { value: "cargo_transport", label: "货物运输服务" },
                          { value: "passenger_transport", label: "旅客运输服务" },
                          { value: "agri_purchase", label: "农产品收购" },
                        ]}
                      />
                    </Space>
                    <Space size={6}>
                      <span style={{ fontSize: 13, color: "#374151" }}>差额征税：</span>
                      <Select
                        size="small"
                        allowClear
                        placeholder="非必选"
                        style={{ width: 118 }}
                        value={diffTaxMode}
                        onChange={(v) => {
                          setDiffTaxMode(v);
                          invalidatePreview();
                        }}
                        options={[
                          { value: "full", label: "全额开票" },
                          { value: "diff_deduct", label: "差额开票" },
                        ]}
                      />
                    </Space>
                    <Space size={6}>
                      <span style={{ fontSize: 13, color: "#374151" }}>减按征税：</span>
                      <Select
                        size="small"
                        allowClear
                        placeholder="非必选"
                        style={{ width: 124 }}
                        value={reducedTaxMode}
                        onChange={(v) => {
                          setReducedTaxMode(v);
                          invalidatePreview();
                        }}
                        options={[
                          { value: "1.5pct", label: "减按 1.5% 征收" },
                          { value: "1.0pct", label: "减按 1% 征收" },
                          { value: "0.5pct", label: "减按 0.5% 征收" },
                        ]}
                      />
                    </Space>
                  </Space>

                  <Space size={8}>
                    {!remotePreview && (
                      <Button size="small" disabled={anyBusyState} onClick={() => {
                        if (batchError) { setFormError(batchError); return; }
                        const snap = buildLocalSnapshot(true);
                        if (!snap) return;
                        setLocalPreview(snap);
                        setPreviewOpen(true);
                      }}>本地预览</Button>
                    )}
                    {remotePreview && localPreview && (
                      <Button size="small" disabled={anyBusyState} onClick={() => {
                        if (checkedPreview()) setPreviewOpen(true);
                      }}>查看已有预览</Button>
                    )}
                    <Button
                      size="small"
                      loading={previewBusy}
                      disabled={draftBusy || issueBusy || resolvingCodes}
                      onClick={() => void handleGeneratePreview(true)}
                    >
                      {remotePreview ? "重新生成预览" : "云端预览"}
                    </Button>
                    <Button size="small" onClick={() => setActiveTab("drafts")}>
                      复制开票
                    </Button>
                    <Button
                      size="small"
                      type="primary"
                      loading={issueBusy || previewBusy || draftBusy}
                      disabled={draftBusy || previewBusy || resolvingCodes}
                      onClick={() => void handleClickIssueButton()}
                    >
                      发票开具
                    </Button>
                    <Dropdown menu={{ items: moreMenuItems }} placement="bottomRight">
                      <Button size="small">
                        更多 <MoreOutlined />
                      </Button>
                    </Dropdown>
                  </Space>
                </div>

                {/* 2. Buyer (Left) & Seller (Right) — 2-column compact header */}
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
                    gap: 32,
                    padding: "14px 0 12px",
                  }}
                >
                  {/* Buyer Column */}
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                      <Space size={14}>
                        <strong style={{ fontSize: 13, color: "#111827" }}>购买方信息</strong>
                        <Radio.Group
                          size="small"
                          value={buyerType}
                          disabled={invoiceType === 1}
                          onChange={(e) => {
                            setBuyerType(e.target.value);
                            invalidatePreview();
                          }}
                        >
                          <Radio value={2}>企业</Radio>
                          <Radio value={1}>自然人</Radio>
                        </Radio.Group>
                      </Space>
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: 0 }}
                        onClick={() => setBuyerMoreOpen((v) => !v)}
                      >
                        查看更多 {buyerMoreOpen ? <UpOutlined /> : <DownOutlined />}
                      </Button>
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                      <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>
                        <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>名&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;称：
                      </label>
                      <Input
                        size="small"
                        maxLength={150}
                        value={buyer}
                        placeholder="请输入完整的公司名称"
                        onChange={(e) => {
                          const nextVal = e.target.value;
                          setBuyer(nextVal);
                          setCustomerId("");
                          const hit = loadBuyerContacts(currentUser.id)[nextVal.trim()];
                          if (hit) {
                            if (!taxId && hit.taxId) setTaxId(hit.taxId);
                            if (!receiverName && hit.receiverName) setReceiverName(hit.receiverName);
                            if (!deliveryEmail && hit.email) setDeliveryEmail(hit.email);
                            if (!deliveryPhone && hit.phone) setDeliveryPhone(hit.phone);
                          }
                          invalidatePreview();
                        }}
                        suffix={
                          <Tooltip title={status?.ready !== false ? "检索柠檬云购方客户" : "正式通道未开启，可手工填写"}>
                            <span
                              style={{ cursor: searchingBuyer ? "wait" : "pointer", color: "#6b7280", padding: "0 2px" }}
                              onClick={() => void handleSearchBuyer()}
                            >
                              ···
                            </span>
                          </Tooltip>
                        }
                      />
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                      <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>
                        {invoiceType === 1 && <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>}
                        纳税人识别号：
                      </label>
                      <Input
                        size="small"
                        maxLength={32}
                        value={taxId}
                        placeholder={invoiceType === 1 ? "专票必填统一社会信用代码" : "选填"}
                        onChange={(e) => {
                          setTaxId(e.target.value);
                          invalidatePreview();
                        }}
                      />
                    </div>
                    {buyerMoreOpen && (
                      <>
                        {buyerCandidates.length > 1 && (
                          <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                            <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>候选客户：</label>
                            <Select
                              size="small"
                              placeholder="选择匹配客户"
                              options={buyerCandidates.map((c, idx) => ({
                                value: idx,
                                label: `${c.customerName || c.name || ""}（${c.taxNo || c.uscic || "无税号"}）`,
                              }))}
                              onChange={(idx) => {
                                const c = buyerCandidates[idx];
                                if (!c) return;
                                const bName = c.customerName || c.name || buyer;
                                const bTax = c.taxNo || c.uscic || "";
                                const contact = extractContactFromCandidate(c);
                                const cached = loadBuyerContacts(currentUser.id)[bName];
                                setBuyer(bName);
                                setTaxId(bTax || cached?.taxId || "");
                                setCustomerId(String(c.customerId || c.id || ""));
                                if (c.type === 1 || c.type === 2) setBuyerType(c.type);
                                const nextRecv = contact.receiverName || cached?.receiverName || "";
                                const nextEmail = contact.email || cached?.email || "";
                                const nextPhone = contact.phone || cached?.phone || "";
                                if (nextRecv) setReceiverName(nextRecv);
                                if (nextEmail) setDeliveryEmail(nextEmail);
                                if (nextPhone) setDeliveryPhone(nextPhone);
                                saveBuyerContact(currentUser.id, bName, { taxId: bTax, buyerType: c.type === 1 ? 1 : 2, receiverName: nextRecv, email: nextEmail, phone: nextPhone });
                                invalidatePreview();
                              }}
                            />
                          </div>
                        )}
                        <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                          <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>关联单号：</label>
                          <Select
                            size="small"
                            showSearch
                            allowClear
                            style={{ width: "100%" }}
                            placeholder={contractsError ? `合同加载失败：${contractsError}` : "自动带出合同列表，搜索合同号/合同名称选择"}
                            status={contractsError ? "warning" : undefined}
                            value={selectedContractId}
                            optionFilterProp="label"
                            options={contracts.map((c) => ({
                              value: c.id,
                              label: `${c.contract_no} · ${c.name}${c.gross_amount ? ` (¥${c.gross_amount})` : ""}${c.invoiced ? " [已开票]" : ""}`,
                            }))}
                            onChange={(val) => {
                              setSelectedContractId(val);
                              const picked = contracts.find((c) => c.id === val) ?? null;
                              selectedContractRef.current = picked;
                              syncedContractInvoiceRef.current = "";
                              if (picked) {
                                setContract(picked.contract_no || picked.name);
                                setRemark(picked.name);
                                if (picked.party_name) {
                                  setBuyer(picked.party_name);
                                }
                                if (picked.party_tax_id) {
                                  setTaxId(picked.party_tax_id);
                                }
                              } else {
                                setContract("");
                              }
                              invalidatePreview();
                            }}
                          />
                        </div>
                      </>
                    )}
                  </div>

                  {/* Seller Column */}
                  <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                    <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
                      <Space size={12}>
                        <strong style={{ fontSize: 13, color: "#111827" }}>销售方信息</strong>
                        <span style={{ fontSize: 12, color: "#6b7280" }}>
                          可用发票额度：{" "}
                          <strong style={{ color: "#111827", fontSize: 14 }}>
                            开票时由税局核验
                          </strong>
                        </span>
                        <SyncOutlined
                          spin={statusLoading}
                          style={{ color: "#2563eb", cursor: "pointer", fontSize: 12 }}
                          onClick={() => void loadStatus()}
                        />
                      </Space>
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: 0 }}
                        onClick={() => setSellerMoreOpen((v) => !v)}
                      >
                        查看更多 {sellerMoreOpen ? <UpOutlined /> : <DownOutlined />}
                      </Button>
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                      <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>
                        <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>名&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;称：
                      </label>
                      <Input
                        size="small"
                        readOnly
                        value={sellerName}
                        style={{ background: "#f5f6f8", color: "#1f2937" }}
                      />
                    </div>
                    <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                      <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>纳税人识别号：</label>
                      <Input
                        size="small"
                        readOnly
                        value={sellerTaxId}
                        style={{ background: "#f5f6f8", color: "#1f2937" }}
                      />
                    </div>
                    {sellerMoreOpen && (
                      <div style={{ display: "grid", gridTemplateColumns: "96px 1fr", alignItems: "center", gap: 8 }}>
                        <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>纳税人类型：</label>
                        <div style={{ fontSize: 12, color: "#4b5563" }}>
                          {seller ? (seller.taxpayerType === 1 ? "小规模纳税人" : "一般纳税人") : "按需刷新销方资料"}
                          {seller?.eiscid ? ` · ${seller.eiscid}` : ""}
                        </div>
                      </div>
                    )}
                  </div>
                </div>

                {/* 3. Line-Item Action Strip — matches screenshot */}
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: 8,
                    padding: "6px 0 8px",
                  }}
                >
                  <Space size={10} wrap>
                    <Button size="small" icon={<PlusOutlined />} onClick={addLine}>
                      新增行
                    </Button>
                    <Button
                      size="small"
                      disabled={checkedIds.length === 0}
                      onClick={removeCheckedLines}
                    >
                      删除行
                    </Button>
                    <Radio.Group
                      size="small"
                      value={taxIncluded}
                      onChange={(e) => {
                        setTaxIncluded(e.target.value);
                        invalidatePreview();
                      }}
                    >
                      <Radio value={true}>含税</Radio>
                      <Radio value={false}>不含税</Radio>
                    </Radio.Group>
                    <Tooltip title={status?.ready !== false ? "点击云端预览或开具时会自动补齐缺失的税收分类编码，也可手动点此重新赋码刷新" : "正式通道未开启，接通后可一键赋码"}>
                      <Button
                        size="small"
                        icon={<TagsOutlined />}
                        loading={resolvingCodes}
                        disabled={status?.ready === false || anyBusyState}
                        onClick={() => void handleResolveTaxItems()}
                        style={status?.ready !== false ? { color: "#15803d", borderColor: "#86efac", background: "#f0fdf4" } : undefined}
                      >
                        赋码
                      </Button>
                    </Tooltip>
                  </Space>
                  <Button size="small" onClick={resetForm}>
                    清空重填
                  </Button>
                </div>

                {/* 4. Spreadsheet-Style Invoice Grid — matches screenshot */}
                <div style={{ overflowX: "auto", border: "1px solid #d9dfe7", borderBottom: "none" }}>
                  <table style={{ width: "100%", minWidth: 940, borderCollapse: "collapse", tableLayout: "fixed" }}>
                    <colgroup>
                      <col style={{ width: 58 }} />
                      <col style={{ width: "26%" }} />
                      <col style={{ width: "10%" }} />
                      <col style={{ width: "7%" }} />
                      <col style={{ width: "9%" }} />
                      <col style={{ width: "12%" }} />
                      <col style={{ width: "12%" }} />
                      <col style={{ width: "11%" }} />
                      <col style={{ width: "10%" }} />
                    </colgroup>
                    <thead>
                      <tr>
                        <th style={{ ...SHEET_HEADER_CELL, textAlign: "center" }}>
                          <Checkbox
                            checked={allChecked}
                            indeterminate={checkedIds.length > 0 && !allChecked}
                            onChange={(e) => setCheckedIds(e.target.checked ? lines.map((l) => l.id) : [])}
                          />
                        </th>
                        <th style={SHEET_HEADER_CELL}>
                          <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>项目名称
                        </th>
                        <th style={SHEET_HEADER_CELL}>规格型号</th>
                        <th style={SHEET_HEADER_CELL}>单位</th>
                        <th style={{ ...SHEET_HEADER_CELL, textAlign: "right" }}>数量</th>
                        <th style={{ ...SHEET_HEADER_CELL, textAlign: "right" }}>
                          {taxIncluded ? "单价(含税)" : "单价(不含税)"}
                        </th>
                        <th style={{ ...SHEET_HEADER_CELL, textAlign: "right" }}>
                          <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>
                          {taxIncluded ? "金额(含税)" : "金额(不含税)"}
                        </th>
                        <th style={{ ...SHEET_HEADER_CELL, textAlign: "center" }}>
                          <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>税率/征收率
                        </th>
                        <th style={{ ...SHEET_HEADER_CELL, borderRight: "none", textAlign: "right" }}>
                          <span style={{ color: "#ef4444", marginRight: 2 }}>*</span>税额
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {computedLines.map((row, idx) => (
                        <tr key={row.id}>
                          <td style={{ ...SHEET_BODY_CELL, textAlign: "center", fontSize: 12, color: "#6b7280" }}>
                            <Space size={4}>
                              <Checkbox
                                checked={checkedIds.includes(row.id)}
                                onChange={(e) =>
                                  setCheckedIds((prev) =>
                                    e.target.checked ? [...prev, row.id] : prev.filter((id) => id !== row.id),
                                  )
                                }
                              />
                              <span>{idx + 1}</span>
                            </Space>
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <Select
                              variant="borderless"
                              mode="tags"
                              maxCount={1}
                              size="small"
                              style={{ width: "100%" }}
                              placeholder="选择或输入商品/服务名称"
                              value={row.itemName ? [row.itemName] : []}
                              options={QUICK_ITEM_PRESETS.map((v) => ({ value: v, label: v }))}
                              onChange={(vals) => updateLine(row.id, "itemName", vals[0] ?? "")}
                            />
                            {(row.taxClassificationCode || (row.resolveMessages && row.resolveMessages.length > 0)) && (
                              <div style={{ paddingLeft: 7, fontSize: 11, color: row.resolveMessages?.length ? "#d97706" : "#6b7280" }}>
                                {row.taxClassificationCode
                                  ? `税编 ${row.taxClassificationCode}（${row.taxClassificationShortName}）`
                                  : ""}
                                {row.resolveMessages?.length ? ` · ${row.resolveMessages.join("；")}` : ""}
                              </div>
                            )}
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <Input
                              variant="borderless"
                              size="small"
                              value={row.spec}
                              onChange={(e) => updateLine(row.id, "spec", e.target.value)}
                            />
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <Input
                              variant="borderless"
                              size="small"
                              value={row.unit}
                              onChange={(e) => updateLine(row.id, "unit", e.target.value)}
                            />
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <InputNumber
                              variant="borderless"
                              size="small"
                              min={0}
                              style={{ width: "100%", textAlign: "right" }}
                              value={row.qty}
                              onChange={(val) => updateLine(row.id, "qty", val === null ? null : Number(val))}
                            />
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <InputNumber
                              variant="borderless"
                              size="small"
                              min={0}
                              precision={4}
                              style={{ width: "100%" }}
                              value={row.unitPrice}
                              onChange={(val) => updateLine(row.id, "unitPrice", val === null ? null : Number(val))}
                            />
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <InputNumber
                              variant="borderless"
                              size="small"
                              min={0}
                              precision={2}
                              style={{ width: "100%" }}
                              value={row.inputAmount}
                              onChange={(val) => updateLine(row.id, "inputAmount", val === null ? null : Number(val))}
                            />
                          </td>
                          <td style={SHEET_BODY_CELL}>
                            <Select
                              variant="borderless"
                              size="small"
                              style={{ width: "100%" }}
                              value={row.taxRateType}
                              options={TAX_RATE_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
                              onChange={(val) => updateLine(row.id, "taxRateType", val)}
                            />
                          </td>
                          <td
                            style={{
                              ...SHEET_BODY_CELL,
                              borderRight: "none",
                              textAlign: "right",
                              fontSize: 12,
                              color: "#111827",
                              paddingRight: 10,
                            }}
                          >
                            {isLineEmpty(row) ? "" : row.taxAmount.toFixed(2)}
                          </td>
                        </tr>
                      ))}
                      {/* Total Row */}
                      <tr style={{ background: "#fafbfc", fontWeight: 600 }}>
                        <td style={{ ...SHEET_BODY_CELL, borderRight: "none", padding: "8px 12px", fontSize: 13 }} colSpan={6}>
                          合计：
                        </td>
                        <td style={{ ...SHEET_BODY_CELL, borderRight: "none", textAlign: "right", paddingRight: 10, fontSize: 13 }}>
                          ¥ {totals.totalDisplay.toFixed(2)}
                        </td>
                        <td style={{ ...SHEET_BODY_CELL, borderRight: "none" }} />
                        <td style={{ ...SHEET_BODY_CELL, borderRight: "none", textAlign: "right", paddingRight: 10, fontSize: 13 }}>
                          ¥ {totals.totalTax.toFixed(2)}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                {/* Grand Total Highlight Strip — warm cream matching screenshot */}
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "140px 1fr 200px",
                    alignItems: "center",
                    background: "#fff7ed",
                    border: "1px solid #f0dfd0",
                    padding: "9px 14px",
                    fontSize: 13,
                    color: "#3f2e21",
                  }}
                >
                  <strong>价税合计：</strong>
                  <div style={{ textAlign: "center", fontWeight: 600 }}>
                    (大写)：{numberToChineseMoney(totals.totalGross)}
                  </div>
                  <div style={{ textAlign: "right", fontWeight: 600 }}>
                    (小写)：<span style={{ color: "#111827", fontSize: 15 }}>{totals.totalGross.toFixed(2)}</span>
                  </div>
                </div>

                {/* Hint + Collapse Toggle Row */}
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    flexWrap: "wrap",
                    gap: 8,
                    padding: "10px 2px",
                    fontSize: 12,
                  }}
                >
                  <span style={{ color: "#6b7280" }}>
                    <ExclamationCircleFilled style={{ color: "#f59e0b", marginRight: 6 }} />
                    提示：0%、免税、不征税开票请先核对税收分类编码与政策；点击「发票预览」或「发票开具」时会自动补齐缺失的税收分类编码，也可随时手动点「赋码」刷新。
                  </span>
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: 0 }}
                    onClick={() => setBottomOpen((v) => !v)}
                  >
                    {bottomOpen ? "收起备注、交付信息" : "展开备注、交付信息"}{" "}
                    {bottomOpen ? <UpOutlined /> : <DownOutlined />}
                  </Button>
                </div>

                {needsSmallScaleReason && (
                  <Alert
                    style={{ marginBottom: 12 }}
                    type="warning"
                    showIcon
                    message="仅小规模纳税人开具 3% 征收率发票需填写以下原因，其他企业请跳过"
                    description={
                      <Radio.Group
                        value={givingUpReason}
                        onChange={(e) => {
                          setGivingUpReason(e.target.value);
                          invalidatePreview();
                        }}
                        style={{ marginTop: 4 }}
                      >
                        <Space direction="vertical">
                          <Radio value={1}>原因 1：前期已开具 3% 发票发生红冲/重开</Radio>
                          {invoiceType === 1 && <Radio value={2}>原因 2：因实际经营业务需要放弃减按 1%</Radio>}
                        </Space>
                      </Radio.Group>
                    }
                  />
                )}

                {/* 5. Bottom 2-Column Section: 备注信息 (Left) + 交付信息 (Right) */}
                {bottomOpen && (
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
                      gap: 32,
                      paddingTop: 10,
                      borderTop: "1px dashed #e5e9f0",
                    }}
                  >
                    <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                      <strong style={{ fontSize: 13, color: "#111827" }}>备注信息：</strong>
                      <div style={{ display: "grid", gridTemplateColumns: "64px 1fr", gap: 8, alignItems: "start" }}>
                        <label style={{ fontSize: 12, textAlign: "right", color: "#374151", paddingTop: 4 }}>备注：</label>
                        <Input.TextArea
                          rows={3}
                          maxLength={300}
                          readOnly={!!batch}
                          value={remark}
                          placeholder="shift+enter可换行"
                          onChange={(e) => {
                            setRemark(e.target.value);
                            invalidatePreview();
                          }}
                        />
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12 }}>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <label style={{ fontSize: 12, color: "#374151", whiteSpace: "nowrap" }}>收款人：</label>
                          <Input size="small" placeholder="请输入" value={payee} onChange={(e) => { setPayee(e.target.value); invalidatePreview(); }} />
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <label style={{ fontSize: 12, color: "#374151", whiteSpace: "nowrap" }}>复核人：</label>
                          <Input size="small" placeholder="请输入" value={reviewer} onChange={(e) => { setReviewer(e.target.value); invalidatePreview(); }} />
                        </div>
                        <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                          <label style={{ fontSize: 12, color: "#374151", whiteSpace: "nowrap" }}>开票人：</label>
                          <Input
                            size="small"
                            value={issuer}
                            onChange={(e) => {
                              setIssuer(e.target.value);
                              invalidatePreview();
                            }}
                          />
                        </div>
                      </div>
                    </div>

                    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                      <strong style={{ fontSize: 13, color: "#111827" }}>交付信息：</strong>
                      <div style={{ display: "grid", gridTemplateColumns: "88px 1fr", gap: 8, alignItems: "center" }}>
                        <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>接收人姓名：</label>
                        <Input
                          size="small"
                          maxLength={60}
                          placeholder="请输入"
                          value={receiverName}
                          onChange={(e) => {
                            setReceiverName(e.target.value);
                            invalidatePreview();
                          }}
                        />
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "88px 1fr", gap: 8, alignItems: "center" }}>
                        <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>接收邮箱：</label>
                        <Input
                          size="small"
                          maxLength={150}
                          placeholder="最多支持3个邮箱,用逗号隔开"
                          value={deliveryEmail}
                          onChange={(e) => {
                            setDeliveryEmail(e.target.value);
                            invalidatePreview();
                          }}
                        />
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "88px 1fr", gap: 8, alignItems: "center" }}>
                        <label style={{ fontSize: 12, textAlign: "right", color: "#374151" }}>接收手机号：</label>
                        <Input
                          size="small"
                          maxLength={40}
                          placeholder="请输入"
                          value={deliveryPhone}
                          onChange={(e) => {
                            setDeliveryPhone(e.target.value);
                            invalidatePreview();
                          }}
                        />
                      </div>
                    </div>
                  </div>
                )}
              </div>
            ),
          },
          {
            key: "red",
            label: "红票管理",
            children: <RedInvoicePanel onNavigate={onNavigate} />,
          },
          {
            key: "customers",
            label: "客户信息",
            children: (
              <CustomerInfoPanel
                liveReady={!!status?.ready}
                onNavigate={onNavigate}
                onUseCustomer={(name, uTaxId, cid, cType, contact) => {
                  if (standalone) {
                    const qs = new URLSearchParams({ buyer: name, taxId: uTaxId });
                    if (contact?.receiverName) qs.set("receiverName", contact.receiverName);
                    if (contact?.email) qs.set("email", contact.email);
                    if (contact?.phone) qs.set("phone", contact.phone);
                    onNavigate(`/lemon/invoice/issue?${qs.toString()}`);
                    return;
                  }
                  setBuyer(name);
                  setTaxId(uTaxId);
                  setCustomerId(cid);
                  setBuyerType(cType);
                  if (contact?.receiverName) setReceiverName(contact.receiverName);
                  if (contact?.email) setDeliveryEmail(contact.email);
                  if (contact?.phone) setDeliveryPhone(contact.phone);
                  invalidatePreview();
                  setNotice(`已带入客户：${name}`);
                  setActiveTab("issue");
                }}
              />
            ),
          },
          {
            key: "items",
            label: "项目信息",
            children: (
              <ItemCatalogPanel
                liveReady={!!status?.ready}
                onUseItem={(itemName, rateText) => {
                  if (standalone) {
                    const qs = new URLSearchParams({ itemName, rate: rateText });
                    onNavigate(`/lemon/invoice/issue?${qs.toString()}`);
                    return;
                  }
                  const matched = TAX_RATE_OPTIONS.find((o) => o.text === rateText);
                  const rType = matched?.value ?? 3;
                  setLines((prev) => {
                    const next = [...prev];
                    const emptyIdx = next.findIndex((l) => isLineEmpty(l));
                    if (emptyIdx >= 0) {
                      next[emptyIdx] = { ...next[emptyIdx], itemName, taxRateType: rType };
                    } else {
                      next.push(emptyLine(itemName, null, rType));
                    }
                    return next;
                  });
                  invalidatePreview();
                  setNotice(`已带入项目：${itemName}（${rateText}）`);
                  setActiveTab("issue");
                }}
              />
            ),
          },
          {
            key: "extras",
            label: "附加信息",
            children: (
              <ExtraTemplatesPanel
                userId={currentUser.id}
                onApplyRemark={(text) => {
                  if (standalone) {
                    const qs = new URLSearchParams({ remark: text });
                    onNavigate(`/lemon/invoice/issue?${qs.toString()}`);
                    return;
                  }
                  setRemark((prev) => (prev.trim() ? `${prev.trim()}\n${text}` : text));
                  setBottomOpen(true);
                  invalidatePreview();
                  setNotice("已将模板填入「立即开票」备注栏");
                  setActiveTab("issue");
                }}
              />
            ),
          },
          {
            key: "drafts",
            label: `开票草稿 (${savedDrafts.length})`,
            children: (
              <Card size="small" title="本地开票草稿（复制开票）">
                <Alert
                  type="info"
                  showIcon
                  style={{ marginBottom: 12 }}
                  message="点击「载入编辑」可快速复制到「立即开票」；正式通道开启后，在「更多 → 推送柠檬云草稿」可同步至柠檬云草稿列表。"
                />
                <Table<InvoiceDraftRecord>
                  rowKey="id"
                  size="small"
                  pagination={{ pageSize: 10 }}
                  dataSource={savedDrafts}
                  locale={{ emptyText: "暂无本地开票草稿" }}
                  columns={[
                    { title: "保存时间", dataIndex: "savedAt", width: 165 },
                    {
                      title: "票种",
                      dataIndex: "invoiceType",
                      width: 110,
                      render: (v: InvoiceType) => (
                        <Tag color={v === 1 ? "purple" : "blue"}>{v === 1 ? "专用发票" : "普通发票"}</Tag>
                      ),
                    },
                    { title: "购买方抬头", dataIndex: "buyer", ellipsis: true },
                    { title: "关联单号", dataIndex: "contract", width: 160, render: (v: string) => v || "—" },
                    { title: "明细行数", width: 80, align: "right", render: (_, r) => r.lines.length },
                    {
                      title: "价税合计",
                      dataIndex: "totalGross",
                      width: 120,
                      align: "right",
                      render: (v: number) => <strong>¥{Number(v).toFixed(2)}</strong>,
                    },
                    {
                      title: "操作",
                      width: 130,
                      render: (_, r) => (
                        <Space size={4}>
                          <Button size="small" type="link" onClick={() => handleLoadDraft(r)}>
                            载入编辑
                          </Button>
                          <Popconfirm title="确认删除这条本地草稿？" onConfirm={() => handleDeleteDraft(r.id)}>
                            <Button size="small" type="link" danger>
                              删除
                            </Button>
                          </Popconfirm>
                        </Space>
                      ),
                    },
                  ]}
                />
              </Card>
            ),
          },
          {
            key: "connection",
            label: "接入状态",
            children: (
              <Card size="small" title="柠檬云开票（invoice）Skill 实时诊断">
                <Descriptions size="small" bordered column={1}>
                  <Descriptions.Item label="正式开票总开关 (LEMONCLAW_INVOICE_LIVE_ENABLED)">
                    {status?.live_enabled ? <Tag color="success">已开启</Tag> : <Tag color="default">未开启（false）</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="本机 Skill 启动器">
                    {status?.launcher_available ? <Tag color="success">可用</Tag> : <Tag color="error">未找到</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="API Key (LEMONCLAW_API_KEY)">
                    {status?.has_api_key ? <Tag color="success">已配置</Tag> : <Tag color="warning">未配置</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="Skill 登录状态">
                    {status?.authenticated ? <Tag color="success">已认证</Tag> : <Tag color="default">未认证</Tag>}
                  </Descriptions.Item>
                  <Descriptions.Item label="绑定销方 (LEMONCLAW_INVOICE_EISCID)">
                    {seller ? `${seller.name}（${seller.eiscid} · ${seller.taxpayerType === 1 ? "小规模纳税人" : "一般纳税人"}）` : status?.bound_eiscid || "未绑定（开启后自动匹配主体名称）"}
                  </Descriptions.Item>
                  <Descriptions.Item label="完整 5 步开票协议">
                    <code>company-detail</code> → <code>customer-search</code> → <code>tax-item-batch-resolve</code> →{" "}
                    <code>invoice-preview</code> → <code>invoice-save-draft</code> /{" "}
                    <code>idempotency-key-generate</code> + <code>invoice-issue</code> → <code>invoice-issue-result</code>
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            ),
          },
  ];

  const issueSubTabs = tabItems.filter((it) => it.key === "issue" || it.key === "drafts");
  const singleSectionNode = tabItems.find((it) => it.key === initialSection)?.children;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      {standalone && initialSection === "issue" ? (
        <Tabs
          activeKey={activeTab === "drafts" ? "drafts" : "issue"}
          onChange={setActiveTab}
          tabBarStyle={{ marginBottom: 8 }}
          tabBarExtraContent={statusBar}
          items={issueSubTabs}
        />
      ) : standalone ? (
        <>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>{statusBar}</div>
          {singleSectionNode}
        </>
      ) : (
        <Tabs
          activeKey={activeTab}
          onChange={setActiveTab}
          tabBarStyle={{ marginBottom: 8 }}
          tabBarExtraContent={statusBar}
          items={tabItems}
        />
      )}

      {/* Preview Modal */}
      <Modal
        open={previewOpen}
        width={960}
        title={remotePreview ? "发票预览（已生成柠檬云预览批次）" : "发票模拟预览（非税务原件）"}
        onCancel={() => {
          if (!anyBusyState) setPreviewOpen(false);
        }}
        footer={
          <Space>
            {remotePreview?.previewUrl && (
              <Button href={remotePreview.previewUrl} target="_blank">
                打开柠檬云 H5 预览
              </Button>
            )}
            <Button
              loading={draftBusy}
              disabled={previewBusy || issueBusy || !remotePreview}
              title={!remotePreview ? "请先生成云端预览" : undefined}
              onClick={() => {
                if (anyBusyState) return;
                if (status?.ready === false || !remotePreview) {
                  setPreviewOpen(false);
                  setFormError("正式开票通道尚未接通柠檬云远程草稿，已支持点击「保存本地草稿」或前往「设置」查看接入诊断。");
                  return;
                }
                void handleSaveRemoteDraft();
              }}
            >
              推送柠檬云草稿
            </Button>
            <Button disabled={anyBusyState} onClick={handleSaveLocalDraft}>保存本地草稿</Button>
            <Button
              type="primary"
              disabled={anyBusyState}
              onClick={() => {
                if (anyBusyState) return;
                setPreviewOpen(false);
                void handleClickIssueButton();
              }}
            >
              发票开具
            </Button>
            <Button disabled={anyBusyState} onClick={() => setPreviewOpen(false)}>关闭</Button>
          </Space>
        }
      >
        {localPreview && (
          <div
            style={{
              border: "2px solid #9e5b47",
              padding: 18,
              background: "#fffdf9",
              color: "#4f2d21",
              borderRadius: 4,
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
              <Tag color={remotePreview ? "green" : "gold"} style={{ marginInlineEnd: 0 }}>
                {remotePreview ? "已生成云端预览批次" : "模拟预览 · 非税务原件"}
              </Tag>
              <div style={{ textAlign: "center" }}>
                <div style={{ fontSize: 22, fontWeight: 600, letterSpacing: 2, color: "#8c4632" }}>
                  {invoiceTitle}
                </div>
                <div style={{ borderTop: "2px double #9e5b47", marginTop: 4 }} />
              </div>
              <div style={{ fontSize: 12, textAlign: "right" }}>
                <div>发票号码：待正式开具生成</div>
                <div>开票日期：{localPreview.savedAt.slice(0, 10)}</div>
              </div>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "36px 1fr 36px 1fr", border: "1px solid #9e5b47", fontSize: 13 }}>
              <div style={{ borderRight: "1px solid #9e5b47", padding: 6, textAlign: "center", fontWeight: 600 }}>购<br />买<br />方</div>
              <div style={{ borderRight: "1px solid #9e5b47", padding: "8px 12px" }}>
                <div>名称：<strong>{localPreview.buyer}</strong></div>
                <div>纳税人识别号：{localPreview.taxId || "—"}</div>
              </div>
              <div style={{ borderRight: "1px solid #9e5b47", padding: 6, textAlign: "center", fontWeight: 600 }}>销<br />售<br />方</div>
              <div style={{ padding: "8px 12px" }}>
                <div>名称：{sellerName}</div>
                <div>纳税人识别号：{sellerTaxId}</div>
              </div>
            </div>
            <table style={{ width: "100%", borderCollapse: "collapse", borderLeft: "1px solid #9e5b47", borderRight: "1px solid #9e5b47", borderBottom: "1px solid #9e5b47", fontSize: 12 }}>
              <thead>
                <tr style={{ background: "#faf2ec", borderBottom: "1px solid #9e5b47" }}>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "left" }}>项目名称</th>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47" }}>规格型号</th>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47" }}>单位</th>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>数量</th>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>单价（不含税）</th>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>金额</th>
                  <th style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "center" }}>税率</th>
                  <th style={{ padding: 6, textAlign: "right" }}>税额</th>
                </tr>
              </thead>
              <tbody>
                {localPreview.lines.map((line) => {
                  const c = computeLine(line, localPreview.taxIncluded);
                  const netUnitPrice = c.qty && c.qty > 0 ? c.netAmount / c.qty : 0;
                  const label = TAX_RATE_BY_TYPE.get(c.taxRateType)?.text ?? "";
                  return (
                    <tr key={line.id} style={{ borderBottom: "1px solid #e4cdc4" }}>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47" }}>{formatInvoicePreviewItemName(c.itemName, c.taxClassificationShortName) || "—"}</td>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "center" }}>{c.spec || "—"}</td>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "center" }}>{c.unit || "—"}</td>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>{c.qty ?? "—"}</td>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>{c.qty ? netUnitPrice.toFixed(4) : "—"}</td>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>{c.netAmount.toFixed(2)}</td>
                      <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "center" }}>{label}</td>
                      <td style={{ padding: 6, textAlign: "right" }}>{c.taxAmount.toFixed(2)}</td>
                    </tr>
                  );
                })}
                <tr style={{ fontWeight: 600, borderTop: "1px solid #9e5b47" }}>
                  <td colSpan={5} style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "center" }}>合 计</td>
                  <td style={{ padding: 6, borderRight: "1px solid #9e5b47", textAlign: "right" }}>¥{localPreview.totalNet.toFixed(2)}</td>
                  <td style={{ padding: 6, borderRight: "1px solid #9e5b47" }} />
                  <td style={{ padding: 6, textAlign: "right" }}>¥{localPreview.totalTax.toFixed(2)}</td>
                </tr>
              </tbody>
            </table>
            <div style={{ display: "grid", gridTemplateColumns: "140px 1fr 200px", borderLeft: "1px solid #9e5b47", borderRight: "1px solid #9e5b47", borderBottom: "1px solid #9e5b47", fontSize: 13 }}>
              <div style={{ padding: 8, borderRight: "1px solid #9e5b47", textAlign: "center", fontWeight: 600 }}>价税合计（大写）</div>
              <div style={{ padding: 8, borderRight: "1px solid #9e5b47", fontWeight: 600 }}>{numberToChineseMoney(localPreview.totalGross)}</div>
              <div style={{ padding: 8 }}>（小写）<strong>¥{localPreview.totalGross.toFixed(2)}</strong></div>
            </div>
            <div style={{ display: "grid", gridTemplateColumns: "60px 1fr", borderLeft: "1px solid #9e5b47", borderRight: "1px solid #9e5b47", borderBottom: "1px solid #9e5b47", fontSize: 12, minHeight: 44 }}>
              <div style={{ padding: 8, borderRight: "1px solid #9e5b47", textAlign: "center", fontWeight: 600 }}>备<br />注</div>
              <div style={{ padding: 8, whiteSpace: "pre-wrap" }}>
                {localPreview.remark || (localPreview.contract ? `业务单号：${localPreview.contract}` : "—")}
              </div>
            </div>
            <div style={{ marginTop: 8, fontSize: 12, display: "flex", gap: 24 }}>
              <span>收款人：{localPreview.payee || "—"}</span>
              <span>复核人：{localPreview.reviewer || "—"}</span>
              <span>开票人：{localPreview.issuer}</span>
            </div>
          </div>
        )}
      </Modal>

      {/* Formal Issue Confirmation Modal */}
      <Modal
        open={confirmPreview !== null}
        title="正式开票二次确认"
        okText="确认正式开票"
        okButtonProps={{
          danger: true,
          loading: issueBusy,
          disabled: anyBusyState || confirmInput.trim() !== "确认开票",
        }}
        cancelText="取消"
        onCancel={() => {
          if (!anyBusyState) setConfirmPreview(null);
        }}
        onOk={() => {
          if (!anyBusyState) void submitFormalIssue("确认开票");
        }}
        destroyOnClose
      >
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          message="此操作将向税局提交正式数电发票，开具后无法直接删除（仅可红冲）。"
        />
        <Descriptions size="small" bordered column={1} style={{ marginBottom: 12 }}>
          <Descriptions.Item label="票种">{invoiceTitle}</Descriptions.Item>
          <Descriptions.Item label="购买方抬头">{buyer}</Descriptions.Item>
          <Descriptions.Item label="购方税号">{taxId || "—"}</Descriptions.Item>
          <Descriptions.Item label="价税合计">
            <strong style={{ color: "#cf1322" }}>¥{totals.totalGross.toFixed(2)}</strong>（{numberToChineseMoney(totals.totalGross)}）
          </Descriptions.Item>
          {remotePreview?.previewUrl && (
            <Descriptions.Item label="云端预览链接">
              <a href={remotePreview.previewUrl} target="_blank" rel="noreferrer">打开核对预览</a>
            </Descriptions.Item>
          )}
        </Descriptions>
        <Typography.Text>请输入「<strong>确认开票</strong>」以解锁提交：</Typography.Text>
        <Input
          style={{ marginTop: 8 }}
          placeholder="确认开票"
          value={confirmInput}
          onChange={(e) => setConfirmInput(e.target.value)}
        />
      </Modal>
    </div>
  );
}

