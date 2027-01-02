import {cashFlowTotals,ledgerStatus,uniqueHistoricalAccount} from "./simpleLedger";
import { formatCents, sumCents, toCents } from "../../shared/utils/money";
import { downloadCsv } from "../../shared/utils/csv";
import {AccountChoice} from "./AccountChoice";
import { FileUploadButton } from "../../shared/components/FileUpload";
import { SplitDetailLayout } from "../../shared/components/SplitDetailLayout";
import { useTabActive } from "../../shared/components/TabActivity";
import { FilterPresetsBar } from "../../shared/components/FilterPresetsBar";
import { useRowArrowNav } from "../../shared/hooks/useRowArrowNav";
import { PageLoading } from "../../shared/components/RequestActivity";
import { isSharedQueueAvailable, submitImportFiles } from "../../app/InvoiceTasks";
import {

  CloudSyncOutlined,
  DeleteOutlined,
  InfoCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SearchOutlined,
  SwapOutlined,
} from "@ant-design/icons";
import { RegisterColumnSettings } from "./RegisterColumnSettings";
import { Table, Alert, Button, Descriptions, Drawer, Input, Modal, Select, Space, Tag, Tooltip } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  l1Api,
  type BusinessLineItem,
  type EntityItem,
  type PartyItem,
  type UserProfile,
} from "../../shared/api/l1";
import { apiFetch } from "../../shared/api/client";
import { l2Api, type SubledgerItemDTO } from "../../shared/api/l2";
import { type TableColumnDef } from "../../shared/components/ConfigurableTable";
import {
  l3Api,
  type BankAccountDTO,
  type BankTransactionDTO,
  type BankTxAccountingMode,
  type BankTxSummaryDTO,
  type PostableAccountDTO,
} from "../../shared/api/l3";

interface BankTransactionsPageProps {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate?: (path: string, state?: { bankLookup: {entityId: number; keyword: string} }) => void;
}

const WRITE_ROLES = ["owner", "finance_approver", "finance_clerk"];
const STANDARD_BUSINESS_CODES = ["coffee", "exhibition", "alsvid", "shared"];

function ResizeInvoiceHeading({label,width,onWidth}:{label:string;width:number;onWidth:(width:number)=>void}) {
  const drag=useRef<{x:number;width:number}|null>(null);
  function start(e:React.PointerEvent<HTMLSpanElement>){
    e.preventDefault();e.stopPropagation();
    drag.current={x:e.clientX,width};
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  return <span style={{display:"block",position:"relative"}}>
    {label}
    <span role="separator" aria-label={label+"列宽"} aria-orientation="vertical" tabIndex={0}
      style={{position:"absolute",right:-9,top:-6,bottom:-6,width:10,cursor:"col-resize",touchAction:"none",borderRight:"2px solid var(--border-hairline)"}}
      onPointerDown={start} onClick={e=>e.stopPropagation()}
      onPointerMove={e=>{if(drag.current)onWidth(Math.max(85,Math.min(700,drag.current.width+e.clientX-drag.current.x)))}}
      onPointerUp={()=>{drag.current=null}} onPointerCancel={()=>{drag.current=null}}
      onKeyDown={e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();onWidth(Math.max(85,Math.min(700,width+(e.key==="ArrowLeft"?-10:10))))}}}
    />
  </span>;
}
const CLAIM_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  unclaimed: { label: "待核算", cls: "pill-warning" },
  pending_approval: { label: "待确认审批", cls: "pill-info" },
  claimed_subledger: { label: "已核销往来", cls: "pill-success" },
  claimed_suspense: { label: "已暂挂待分类", cls: "pill-neutral" },
  claimed_direct: { label: "已直接记账", cls: "pill-success" },
  claimed_transfer: { label: "已内部转账", cls: "pill-success" },
  ignored: { label: "已忽略", cls: "pill-neutral" },
};

const ACCOUNTING_MODE_LABELS: Record<BankTxAccountingMode, string> = {
  subledger: "核销应收/应付",
  direct: "直接科目记账",
  internal_transfer: "内部银行转账",
  suspense: "暂挂待分类",
};

const SUBLEDGER_TYPE_LABELS: Record<SubledgerItemDTO["item_type"], string> = {
  ar: "应收",
  ap: "应付",
  employee_ap: "员工应付",
  advance_in: "预收",
  advance_out: "预付",
};

const MODE_CARDS: Array<{
  value: BankTxAccountingMode;
  title: string;
  desc: string;
  instant?: boolean;
}> = [
  {
    value: "suspense",
    title: "暂挂待分类",
    desc: "先挂入待分类科目，不确认收入/费用；后续可重分类。",
    instant: true,
  },
  {
    value: "subledger",
    title: "核销应收/应付",
    desc: "仅冲销已有往来子账，不重复确认收入/费用。",
  },
  {
    value: "direct",
    title: "直接科目记账",
    desc: "选择真实末级科目，可拆分为多行，合计须等于流水金额。",
  },
  {
    value: "internal_transfer",
    title: "内部银行转账",
    desc: "同币种银行账户间资产互转，不产生收入/费用。",
  },
];

const EMPTY_SUMMARY: BankTxSummaryDTO = {
  total: 0,
  by_status: {},
  by_direction: [],
  periods: [],
  earliest_date: null,
  latest_date: null,
};

interface AllocationDraft {
  account_id?: number;
  amount: string;
  memo: string;
  party_id?: number;
  business_line_id?: number;
  project_id: string;
}

interface ClaimDialogState {
  tx: BankTransactionDTO;
  reclassify: boolean;
  mode: BankTxAccountingMode;
  subledger_item_id?: number;
  counter_bank_account_id?: number;
  allocations: AllocationDraft[];
  note: string;
  settlement_rate: string;
  error: string;
}

function StatusPill({ cls, label }: { cls: string; label: string }) {
  return (
    <span className={`pill ${cls}`}>
      <span className="pill-dot" />
      {label}
    </span>
  );
}

function formatAmount(value: string | number): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return String(value);
  return n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function formatDateTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function newAllocation(amount: string, businessLineId?: number | null): AllocationDraft {
  return {
    account_id: undefined,
    amount,
    memo: "",
    party_id: undefined,
    business_line_id: businessLineId ?? undefined,
    project_id: "",
  };
}

export function BankTransactionsPage({ currentUser, onNotify, onNavigate }: BankTransactionsPageProps) {
  const tabActive = useTabActive();
  const canWrite = currentUser.roles.some((role) => WRITE_ROLES.includes(role));
  const soloOwner = Boolean(currentUser.solo_owner_mode && currentUser.roles.includes("owner"));

  const [simpleLedger,setSimpleLedger]=useState(true);
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [accounts, setAccounts] = useState<BankAccountDTO[]>([]);
  const [businessLines, setBusinessLines] = useState<BusinessLineItem[]>([]);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [meetingProjects,setMeetingProjects]=useState<{id:number;entity_id:number;business_line_id:number;project_no:string;name:string;status:string}[]>([]);
  const [postable, setPostable] = useState<PostableAccountDTO[]>([]);
  const [balances, setBalances] = useState<{entity:number; ar:string; ap:string}>();
  const [subledgers, setSubledgers] = useState<SubledgerItemDTO[]>([]);

  const [keyword, setKeyword] = useState("");
  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [dirFilter, setDirFilter] = useState("");
  const [accountFilter, setAccountFilter] = useState<number | undefined>(undefined);
  const [periodFilter, setPeriodFilter] = useState<string | undefined>(undefined);

  const [loaded, setTxs] = useState<BankTransactionDTO[]>([]);
  const [summary, setSummary] = useState<BankTxSummaryDTO>(EMPTY_SUMMARY);
  const [loading, setLoading] = useState(false);
  const [bankProgress,setBankProgress] = useState("");
  const [bankIssues,setBankIssues] = useState<string[]>([]);
  async function importStatements(files: File[]) {
    setBankIssues([]);
    setBankProgress("正在传送文件");
    try {
      if (isSharedQueueAvailable()) {
        await submitImportFiles("bank_statement",files);
        onNotify("后台已接收银行流水，可关闭页面，点击顶部导入状态查看结果");
      } else {
        for (const f of files) {
          await l1Api.uploadEvidence(f, "bank_statement", true, true);
        }
        onNotify(`已完成 ${files.length} 份银行流水上传并触发加工`);
        setLookupTick((v) => v + 1);
      }
    } catch(err) {
      setBankIssues([err instanceof Error?err.message:"文件接收失败"]);
      throw err;
    } finally { setBankProgress(""); }
  }
  const [syncing, setSyncing] = useState(false);
  const [exportingCsv, setExportingCsv] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [lookupTick, setLookupTick] = useState(0);

  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchBlId, setBatchBlId] = useState<number | undefined>(undefined);
  const [batchMode, setBatchMode] = useState<"suspense" | "direct">("suspense");
  const [batchAccountId, setBatchAccountId] = useState<number | undefined>(undefined);
  const [batchNote, setBatchNote] = useState("");
  const [batchConfirmOpen, setBatchConfirmOpen] = useState(false);
  const [batchBusy, setBatchBusy] = useState(false);
  const [savingLineId, setSavingLineId] = useState<number | null>(null);

  const [dialog, setDialog] = useState<ClaimDialogState | null>(null);
  const [detailTx, setDetailTx] = useState<BankTransactionDTO | null>(null);
  const [activeTx, setPreviewTx] = useState<BankTransactionDTO | null>();

  const tableAnchorRef = useRef<HTMLDivElement | null>(null);
  const [tableMaxHeight, setTableMaxHeight] = useState(480);

  const measureTable = useCallback(() => {
    const el = tableAnchorRef.current;
    if (!el) return;
    const top = el.getBoundingClientRect().top;
    setTableMaxHeight(Math.max(260, Math.floor(window.innerHeight - top - 58)));
  }, []);

  useEffect(() => {
    if (!tabActive) return;
    measureTable();
    const timer = window.setTimeout(measureTable, 80);
    const observer = new ResizeObserver(measureTable);
    observer.observe(document.body);
    window.addEventListener("resize", measureTable);
    return () => {
      window.clearTimeout(timer);
      observer.disconnect();
      window.removeEventListener("resize", measureTable);
    };
  }, [measureTable, tabActive]);

  useEffect(() => {
    measureTable();
  }, [measureTable, loading, summary.total, selectedIds.length, dialog !== null]);

  // Debounce the keyword so typing does not fire one query per keystroke.
  useEffect(() => {
    const timer = window.setTimeout(() => setSearchText(keyword.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [keyword]);

  // Static dictionaries: load once.
  useEffect(() => {
    let alive = true;
    Promise.all([l1Api.entities(), l1Api.businessLines(), l1Api.parties(), l3Api.postableAccounts()])
      .then(([ents, bls, ptys, leafAccounts]) => {
        if (!alive) return;
        setEntities(ents);
        setBusinessLines(bls);
        setParties(ptys);
        setPostable(leafAccounts);
        setEntityId((prev) => prev ?? ents[0]?.id);
      })
      .catch((err) => {
        if (alive) setLoadError(err instanceof Error ? err.message : "基础档案加载失败");
      });
    return () => {
      alive = false;
    };
  }, []);

  // Load the current finance-visible meeting list only while a claim dialog is open.
  const claimEntity=dialog?.tx.entity_id;
  useEffect(()=>{
    if(claimEntity===undefined)return;
    const c=new AbortController();
    setMeetingProjects([]);
    apiFetch<typeof meetingProjects>("/api/v1/projects/exhibitions/projects",{signal:c.signal})
      .then(rows=>{if(!c.signal.aborted)setMeetingProjects(rows.filter(p=>p.entity_id===claimEntity&&!["settled","archived","cancelled"].includes(p.status)))})
      .catch(e=>{if(!c.signal.aborted)setLoadError(e instanceof Error?e.message:"会务项目读取失败")});
    return()=>c.abort();
  },[claimEntity]);

  // Account-specific lookups.
  useEffect(() => {
    if (entityId === undefined) return;
    let alive = true;

    setBalances(undefined);
    // The settlement picker only returns the latest 100 rows. Use full aging totals.
    Promise.all(["ar", "ap"].map(kind =>
      apiFetch<{summary:{total_open:string}}>(`/api/v1/ledger/books/aging?entity_id=${entityId}&item_type=${kind}`)
    )).then(([ar, ap]) => {
      if (alive) setBalances({entity:entityId, ar:ar.summary.total_open, ap:ap.summary.total_open});
    }).catch(() => { if (alive) setBalances(undefined); });
    Promise.all([l3Api.bankAccounts(entityId), l2Api.subledgerItems({ entity_id: entityId })])
      .then(([accts, sls]) => {
        if (!alive) return;

        setAccounts(accts);
        setSubledgers(sls.filter((s) => s.status === "open" || s.status === "partial"));
      })
      .catch((err) => {
        if (alive) setLoadError(err instanceof Error ? err.message : "银行账户/子账加载失败");
      });
    return () => {
      alive = false;
    };
  }, [entityId, lookupTick]);

  const txReqRef = useRef(0);
  const loadTxData = useCallback(async () => {
    if (entityId === undefined) return;
    const reqId = ++txReqRef.current;
    setLoading(true);
    setLoadError("");
    try {
      const params = {
        entity_id: entityId,
        bank_account_id: accountFilter,
        period_ym: periodFilter,
        claim_status: statusFilter || undefined,
        direction: dirFilter || undefined,
        keyword: searchText || undefined,
      };
      const [rows, sum] = await Promise.all([
        l3Api.bankTransactions({ ...params, limit: 1000 }),
        l3Api.bankTxSummary(params),
      ]);
      if (reqId !== txReqRef.current) return;
      const time=(t:BankTransactionDTO)=>{
        const value=t.original_cells?.[t.original_headers?.indexOf("交易时间")??-1]??"";
        return t.tx_date+value.replace(/[^0-9]/g,"").slice(-6).padStart(6,"0");
      };
      setTxs(rows.sort((a,b)=>time(b).localeCompare(time(a))||b.id-a.id));
      setSummary(sum);
    } catch (err) {
      if (reqId !== txReqRef.current) return;
      setLoadError(err instanceof Error ? err.message : "加载银行流水失败");
      setTxs([]);
    } finally {
      if (reqId === txReqRef.current) {
        setLoading(false);
      }
    }
  }, [entityId, accountFilter, periodFilter, statusFilter, dirFilter, searchText]);

  useEffect(() => {
    if (entityId === undefined) return;
    void loadTxData();
  }, [entityId, loadTxData]);

  // A selection made under one filter must not survive a different scope.
  useEffect(() => {
    setSelectedIds([]);
  }, [entityId, accountFilter, periodFilter, statusFilter, dirFilter, searchText]);

  const standardBusinessLines = useMemo(
    () => businessLines.filter((b) => b.is_active && STANDARD_BUSINESS_CODES.includes(b.code)),
    [businessLines],
  );
  const blMap = useMemo(() => Object.fromEntries(businessLines.map((b) => [b.id, b.name])), [businessLines]);
  const partyMap = useMemo(() => Object.fromEntries(parties.map((p) => [p.id, p.name])), [parties]);

  const statusCount = useCallback(
    (status: string) => summary.by_status[status] ?? 0,
    [summary],
  );
  const allCount = useMemo(
    () => Object.values(summary.by_status).reduce((sum, n) => sum + n, 0),
    [summary.by_status],
  );
  const unclaimedCount = statusCount("unclaimed");
  const pendingCount = statusCount("pending_approval");
  const suspenseCount = statusCount("claimed_suspense");

  const [order,setOrder]=useState<string[]>(()=>{
    try {
      const keys=JSON.parse(localStorage.getItem("bank.order")||"[]");
      return Array.isArray(keys)?keys.filter(k=>typeof k==="string"):[];
    } catch {return []}
  });
  useEffect(()=>{try{localStorage.setItem("bank.order",JSON.stringify(order))}catch{}},[order]);
  const [hidden,setHidden]=useState<string[]>(()=>{
    try {const keys=JSON.parse(localStorage.getItem("bank.hidden")||"[]");return Array.isArray(keys)?keys:[]}catch{return []}
  });
  useEffect(()=>{try{localStorage.setItem("bank.hidden",JSON.stringify(hidden))}catch{}},[hidden]);
  const [year,setYear]=useState<string>();
  const [month,setMonth]=useState<string>();
  const [owner,setOwner]=useState<string>();
  const [receipt,setReceipt]=useState<string>();
  const [business,setBusiness]=useState<number>();
  const [page,setPage]=useState(1);
  const [size,setSize]=useState(25);
  const [widths,setWidths]=useState<Record<string,number>>(()=>{
    try { return JSON.parse(localStorage.getItem("bank.columnWidths")||"{}")||{} } catch { return {} }
  });
  const linesOf=(t:BankTransactionDTO)=>Array.from(new Set((t.allocations?.length?t.allocations.map(a=>a.business_line_id??t.business_line_id):[t.business_line_id]).filter((x):x is number=>x!=null)));
  const ownership=(t:BankTransactionDTO)=>!linesOf(t).length?"未归属":t.allocations?.some(a=>!(a.business_line_id??t.business_line_id))?"部分归属":"已归属";
  const projectIds=(t:BankTransactionDTO)=>Array.from(new Set([t.project_id,...(t.allocations??[]).map(a=>a.project_id)].filter((x):x is number=>x!=null)));
  const received=(t:BankTransactionDTO)=>{
    const ids=linesOf(t);
    if(!ids.length)return "待分配业务";
    const shared=businessLines.find(b=>b.code==="shared")?.id;
    if(ids.every(id=>id===shared))return "无需领取";
    if(!projectIds(t).length)return "待项目领取";
    return t.allocations?.some(a=>(a.business_line_id??t.business_line_id)!==shared&&!(a.project_id??t.project_id))?"部分领取":"已领取";
  };
  const [subjectState,setSubjectState]=useState<string>();
  type HistoricalBankHint={posted_journal_id?:number;status:string;voucher_no:string;period:string;subjects:Record<string,string>;evidence?:string;bank_line_no?:number};
  const [bankHints,setBankHints]=useState<Record<string,HistoricalBankHint[]>>({});
  const [historyTick,setHistoryTick]=useState(0);
  const [historyBusy,setHistoryBusy]=useState(false);
  const [historyLoaded,setHistoryLoaded]=useState(false);
  useEffect(()=>{setBankHints({});setHistoryBusy(false);setHistoryLoaded(false)},[entityId]);
  useEffect(()=>{
    if(!entityId)return;
    let active=true;setHistoryBusy(true);
    apiFetch<{rows:Record<string,HistoricalBankHint[]>}>(`/api/v1/ledger/historical/bank-subject-register?entity_id=${entityId}`)
      .then(r=>r.rows)
      .catch(()=>apiFetch<{bank_rows:Record<string,HistoricalBankHint[]>}>(`/api/v1/ledger/historical/subject-snapshot?entity_id=${entityId}`).then(r=>r.bank_rows))
      .then(rows=>{if(active){setBankHints(rows||{});setHistoryLoaded(true)}})
      .catch(e=>{if(active)onNotify(String(e))})
      .finally(()=>{if(active)setHistoryBusy(false)});
    return ()=>{active=false};
  },[entityId,historyTick]);
  const lemonMatch = (t:BankTransactionDTO) => {
    const refs=bankHints[String(t.id)];
    if(t.allocations?.length || t.claim_status!=="unclaimed" || refs?.length!==1) return;
    const h=refs[0];
    if(t.journal_entry_id){
      const compatible = h.posted_journal_id===t.journal_entry_id ||
        (!("posted_journal_id" in h) && h.status==="双向唯一候选" && !!h.evidence);
      const codes=Object.keys(h.subjects);
      if(compatible && h.period===t.period_ym && codes.length && codes.every(c=>t.booked_subjects?.[c]))
        return {...h,posted_journal_id:t.journal_entry_id};
      return;
    }
    const legacy = !("posted_journal_id" in h) && h.status==="双向唯一候选" && !!h.evidence && !t.accounting_account_id;
    return (h.posted_journal_id || legacy) && h.period===t.period_ym && Object.keys(h.subjects).length ? h : undefined;
  };
  const subjectLabel=([code,name]:[string,string])=>name.trim().startsWith(code+" ") ? name.trim() : code+" "+name;
  const matchesLocalFilter = (t: BankTransactionDTO) =>
    (!subjectState || subjectState === (t.archived ? "历史归档" : t.journal_entry_id || lemonMatch(t)?.posted_journal_id ? "关联凭证" : lemonMatch(t) ? "历史匹配" : t.accounting_account_id ? "指定" : "待确认")) &&
    (!year || t.period_ym.startsWith(year)) &&
    (!month || t.period_ym.endsWith("-" + month)) &&
    (!owner || ownership(t) === owner) &&
    (!receipt || received(t) === receipt) &&
    (!business || linesOf(t).includes(business));
  const txs = loaded.filter(matchesLocalFilter);
  const current=Math.min(page,Math.max(1,Math.ceil(txs.length/size)));
  const visible=txs.slice((current-1)*size,current*size);
  const canSelectTx=(t:typeof visible[number])=>!t.archived&&!lemonMatch(t)&&!t.journal_entry_id&&t.claim_status==="unclaimed"&&!projectIds(t).length;
  const selectableTxs=visible.filter(canSelectTx);
  useEffect(()=>{
    setSelectedIds(ids=>ids.filter(id=>visible.some(t=>t.id===id&&canSelectTx(t))));
  },[bankHints]);
  useEffect(()=>{setPage(1);setSelectedIds([])},[year,month,owner,receipt,business,size,loaded,subjectState]);
  const allVisibleSelected =
    canWrite && selectableTxs.length > 0 && selectableTxs.every((tx) => selectedIds.includes(tx.id));

  const toggleAllVisible = () => {
    if (allVisibleSelected) {
      setSelectedIds([]);
    } else {
      setSelectedIds(selectableTxs.map((tx) => tx.id));
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      const result = await l3Api.syncFromImports(entityId);
      onNotify(
        `同步完成：扫描 ${result.batches_scanned} 批次，新增流水 ${result.bank_transactions_created} 条、发票 ${result.invoices_created} 张`,
      );
      setLookupTick((v) => v + 1);
      await loadTxData();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "同步失败");
    } finally {
      setSyncing(false);
    }
  };

  const handleSaveBusinessLine = async (tx: BankTransactionDTO, businessLineId: number | undefined) => {
    if (!canWrite) return;
    setSavingLineId(tx.id);
    try {
      await l3Api.updateBankTxDimensions(tx.id, {
        business_line_id: businessLineId ?? null,
        party_id: tx.party_id, project_id: tx.project_id, processing_memo: tx.processing_memo,
      });
      onNotify(
        `流水 ${tx.source_key} 的业务线已更新为「${businessLineId ? blMap[businessLineId] ?? `#${businessLineId}` : "未指定"}」`,
      );
      await loadTxData();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存业务线失败");
    } finally {
      setSavingLineId(null);
    }
  };

  const openClaimDialog = (tx: BankTransactionDTO, reclassify: boolean) => {
    setDetailTx(null);
    setDialog({
      tx,
      reclassify,
      mode: "direct",
      subledger_item_id: undefined,
      counter_bank_account_id: undefined,
      allocations: [newAllocation(tx.amount, tx.business_line_id)],
      note: "",
      settlement_rate: "1",
      error: "",
    });
  };

  const updateAllocation = (index: number, patch: Partial<AllocationDraft>) => {
    setDialog((prev) => {
      if (!prev) return prev;
      const allocations = prev.allocations.map((a, i) => (i === index ? { ...a, ...patch } : a));
      return { ...prev, allocations };
    });
  };

  const allocationTotalCents = useMemo(() => {
    if (!dialog) return 0n;
    return sumCents(dialog.allocations.map((a) => a.amount));
  }, [dialog]);

  const allocationRemainingCents = dialog ? toCents(dialog.tx.amount) - allocationTotalCents : 0n;

  const addAllocation = () => {
    setDialog((prev) => {
      if (!prev) return prev;
      const totalCents = sumCents(prev.allocations.map((a) => a.amount));
      const remainingCents = toCents(prev.tx.amount) - totalCents;
      return {
        ...prev,
        allocations: [
          ...prev.allocations,
          newAllocation(remainingCents > 0n ? formatCents(remainingCents, { grouped: false }) : "0.00", prev.tx.business_line_id),
        ],
      };
    });
  };

  const removeAllocation = (index: number) => {
    setDialog((prev) => {
      if (!prev || prev.allocations.length <= 1) return prev;
      return { ...prev, allocations: prev.allocations.filter((_, i) => i !== index) };
    });
  };

  const autoBalanceAllocation = () => {
    setDialog((prev) => {
      if (!prev) return prev;
      const totalCents = sumCents(prev.allocations.map((a) => a.amount));
      const diffCents = toCents(prev.tx.amount) - totalCents;
      if (diffCents === 0n) return prev;
      const allocations = prev.allocations.map((a) => ({ ...a }));
      const last = allocations[allocations.length - 1];
      const nextCents = toCents(last.amount) + diffCents;
      if (nextCents < 0n) {
        return { ...prev, error: "当前分摊已超出流水金额，请先下调其他行金额" };
      }
      last.amount = formatCents(nextCents, { grouped: false });
      return { ...prev, allocations, error: "" };
    });
  };

  const setDialogError = (message: string) => {
    setDialog((prev) => (prev ? { ...prev, error: message } : prev));
  };

  const submitDialog = async () => {
    if (!dialog || !canWrite) return;
    const { tx, mode, reclassify } = dialog;

    const allocations = dialog.allocations.map((a) => ({
      account_id: Number(a.account_id),
      amount: a.amount.trim(),
      business_line_id: a.business_line_id ?? null,
      project_id: a.project_id ? Number(a.project_id) : null,
      party_id: a.party_id ?? null,
      memo: a.memo.trim(),
    }));

    if (mode === "direct" || reclassify) {
      if (allocations.some((a) => !a.account_id)) {
        setDialogError("每一条分摊都必须选择会计科目");
        return;
      }
      if (allocations.some((a) => toCents(a.amount) <= 0n)) {
        setDialogError("分摊金额必须大于 0");
        return;
      }
      if (allocationTotalCents !== toCents(tx.amount)) {
        setDialogError(`分摊合计 ${formatCents(allocationTotalCents, { grouped: false })} 与流水原始金额 ${tx.amount} 不一致，禁止记账`);
        return;
      }
    }
    if (mode === "subledger" && !dialog.subledger_item_id) {
      setDialogError("核销应收/应付必须选择待核销子账");
      return;
    }
    if (mode === "internal_transfer") {
      if (!dialog.counter_bank_account_id) {
        setDialogError("内部银行转账必须选择对方银行账户");
        return;
      }
      if (dialog.counter_bank_account_id === tx.bank_account_id) {
        setDialogError("对方银行账户不能与本笔流水所在账户相同");
        return;
      }
    }

    setDialog((prev) => (prev ? { ...prev, error: "" } : prev));
    setBatchBusy(true);
    try {
      const res = reclassify
        ? await l3Api.reclassifyBankTx(tx.id, { allocations, note: dialog.note.trim(), auto_approve: soloOwner })
        : await l3Api.claimBankTx(tx.id, {
            accounting_mode: mode,
            subledger_item_id: mode === "subledger" ? dialog.subledger_item_id : null,
            counter_bank_account_id:
              mode === "internal_transfer" ? dialog.counter_bank_account_id : null,
            allocations: mode === "direct" ? allocations : [],
            settlement_rate: dialog.settlement_rate.trim() || "1",
            business_line_id: tx.business_line_id,
            note: dialog.note.trim(),
            auto_approve: soloOwner,
          });

      const requestNo = String(res.approval_request_no ?? "");
      const resStatus = String(res.status ?? "");
      if (reclassify) {
        onNotify(
          resStatus !== "pending_approval"
            ? `重分类已确认并直接过账（凭证 ${String(res.journal_entry_no ?? "")}）`
            : `已提交重分类审批单 ${requestNo}，复核通过后自动过账`,
        );
      } else if (mode === "suspense") {
        onNotify(
          `流水 ${tx.source_key} 已暂挂待分类（凭证 #${String(res.journal_entry_id ?? "")}），可稍后重分类`,
        );
      } else if (resStatus !== "pending_approval") {
        onNotify(`银行流水核算已完成并直接过账（${requestNo}）`);
      } else {
        onNotify(`已提交双人审批单 ${requestNo}，请另一位复核人批准后过账`);
      }
      setDialog(null);
      await loadTxData();
      setLookupTick((v) => v + 1);
    } catch (err) {
      setDialogError(err instanceof Error ? err.message : "核算失败");
    } finally {
      setBatchBusy(false);
    }
  };

  const handleBatchAction = async (action: "business_line" | "claim") => {
    if (!canWrite || selectedIds.length === 0) {
      onNotify("请先勾选至少一条待核算流水");
      return;
    }
    if (action === "claim" && batchMode === "direct" && !batchAccountId) {
      onNotify("批量直接科目记账必须选择一个会计科目");
      return;
    }
    if (action === "claim" && batchMode === "direct") {
      setBatchConfirmOpen(true);
      return;
    }
    await runBatchAction(action);
  };

  const runBatchAction = async (action: "business_line" | "claim") => {
    setBatchConfirmOpen(false);
    setBatchBusy(true);
    let ok = 0;
    let fail = 0;
    let firstError = "";
    for (const id of selectedIds) {
      const tx = txs.find((t) => t.id === id);
      if (!tx) continue;
      try {
        if (action === "business_line") {
          await l3Api.updateBankTxDimensions(id, {
            business_line_id: batchBlId ?? null,
            party_id: tx.party_id, project_id: tx.project_id, processing_memo: batchNote || tx.processing_memo,
          });
        } else if (batchMode === "suspense") {
          await l3Api.claimBankTx(id, {
            accounting_mode: "suspense",
            business_line_id: batchBlId ?? tx.business_line_id,
            note: batchNote || "表头批量暂挂待分类",
          });
        } else {
          await l3Api.claimBankTx(id, {
            accounting_mode: "direct",
            allocations: [
              {
                account_id: Number(batchAccountId),
                amount: tx.amount,
                business_line_id: batchBlId ?? tx.business_line_id,
                memo: batchNote,
              },
            ],
            note: batchNote || "表头批量直接科目记账",
            auto_approve: soloOwner,
          });
        }
        ok += 1;
      } catch (err) {
        fail += 1;
        if (!firstError) firstError = err instanceof Error ? err.message : "未知错误";
      }
    }
    setBatchBusy(false);
    setSelectedIds([]);
    onNotify(`批量处理完成：成功 ${ok} 条${fail > 0 ? `，失败 ${fail} 条（首条原因：${firstError}）` : ""}`);
    await loadTxData();
  };

  const accountOptions = useMemo(
    () => accounts.filter((a) => a.is_active).map((a) => ({ value: a.id, label: `${a.account_code} ${a.account_name}` })),
    [accounts],
  );
  const postableOptions = useMemo(
    () => postable.map((a) => ({ value: a.id, label: `${a.code} ${a.name}` })),
    [postable],
  );
  const subjectOptions=postableOptions.filter(a=>!a.label.startsWith("1002"));
  const [showSubject,setShowSubject]=useState(()=>localStorage.getItem("bank.subject")!=="hide");
  const partyOptions = useMemo(
    () => parties.filter((p) => p.is_active).map((p) => ({ value: p.id, label: p.name })),
    [parties],
  );
  const compatibleSubledgers = useMemo(() => {
    if (!dialog) return [];
    const allowTypes =
      dialog.tx.direction === "in" ? ["ar", "advance_in"] : ["ap", "employee_ap", "advance_out"];
    const rawParty = (dialog.tx.party_name || dialog.tx.counterparty_raw || "").trim();
    return subledgers
      .filter((s) => allowTypes.includes(s.item_type) && s.currency_code === dialog.tx.currency_code)
      .sort((a, b) => {
        const score = (s: SubledgerItemDTO) => {
          const partyMatch =
            rawParty && s.party_name && (s.party_name.includes(rawParty) || rawParty.includes(s.party_name))
              ? 2
              : 0;
          const amountMatch = Math.abs(Number(s.remaining_orig_amount) - Number(dialog.tx.amount)) < 0.005 ? 1 : 0;
          return partyMatch + amountMatch;
        };
        return score(b) - score(a);
      });
  }, [dialog, subledgers]);

  const counterBankAccounts = useMemo(() => {
    if (!dialog) return [];
    return accounts.filter(
      (a) => a.is_active && a.id !== dialog.tx.bank_account_id && a.currency_code === dialog.tx.currency_code,
    );
  }, [dialog, accounts]);

  const dialogEntity = dialog ? entities.find((e) => e.id === dialog.tx.entity_id) : undefined;
  const showSettlementRate =
    Boolean(dialog) && !dialog?.reclassify && dialog?.tx.currency_code !== (dialogEntity?.base_currency ?? "CNY");

  const directionTotals = useMemo(() => {
    const result: Record<string, string[]> = { in: [], out: [] };
    const sums = new Map<string, bigint>();
    for (const t of txs) {
      const k = t.direction + " " + t.currency_code;
      sums.set(k, (sums.get(k) ?? 0n) + toCents(t.amount));
    }
    sums.forEach((v, k) => {
      const [dir, currency] = k.split(" ");
      result[dir].push(currency + " " + formatCents(v));
    });
    return result;
  }, [txs]);
  const localSummaryFilter = !!(year || month || owner || receipt || business || subjectState);
  const cashTotals = cashFlowTotals(localSummaryFilter
    ? txs.map(t => ({direction:t.direction, currency_code:t.currency_code, total_amount:t.amount}))
    : summary.by_direction);

  const statusTabs: Array<[string, string, number]> = [
    ["", "全部", allCount],
    ["unclaimed", "待核算", unclaimedCount],
    ["linked", "已关联凭证", statusCount("linked")],
    ["pending_approval", "审批中", pendingCount],
    ["claimed_subledger", "已核销", statusCount("claimed_subledger")],
    ["claimed_direct", "已记账", statusCount("claimed_direct")],
    ["claimed_transfer", "已转账", statusCount("claimed_transfer")],
    ["claimed_suspense", "已暂挂", suspenseCount],
  ];

  const bankColumns = (() => {
    const columns: TableColumnDef<BankTransactionDTO>[] = [];
    columns.push(
      {
        key: "tx_meta",
        titleText: "日期 / 账户 / 流水号",
        label: "日期 / 账户 / 流水号",
        minWidth: 170,
        render: (tx) => (
          <>
            <div className="cell-primary mono">{tx.tx_date}</div>
            <div className="cell-sub mono" title={`${tx.bank_account_code ?? tx.raw_account_ref} · ${tx.source_key}`}>
              {tx.bank_account_code ?? tx.raw_account_ref} · {tx.source_key}
            </div>
          </>
        ),
      },
      {
        key: "amount",
        titleText: "方向 / 金额",
        label: "方向 / 金额",
        align: "right",
        minWidth: 120,
        render: (tx) => (
          <>
            <div
              className="mono-num"
              style={{
                fontWeight: 700,
                color: tx.direction === "in" ? "var(--emerald-text)" : "var(--rose-text)",
              }}
            >
              {tx.direction === "in" ? "+" : "-"}
              {formatAmount(tx.amount)}
            </div>
            <div className="cell-sub">{tx.currency_code}</div>
          </>
        ),
      },
      {
        key: "raw_summary",
        titleText: "原始摘要(不可变)",
        label: "原始摘要 (不可变)",
        minWidth: 200,
        render: (tx) => (
          <div
            style={{ maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
            title={tx.raw_summary}
          >
            {tx.raw_summary || "—"}
          </div>
        ),
      },
      {
        key: "counterparty_raw",
        titleText: "原始交易对方(不可变)",
        label: "原始交易对方 (不可变)",
        minWidth: 170,
        render: (tx) => (
          <div>
            <div style={{ fontSize: 12 }} title={tx.counterparty_raw}>
              {tx.counterparty_raw || "—"}
            </div>
            {tx.party_name && (
              <div className="cell-sub" title="按原始交易对方自动匹配的往来单位">
                已匹配：{tx.party_name}
              </div>
            )}
          </div>
        ),
      },
      {
        key: "business_line",
        titleText: "所属业务（可调整）",
        label: "所属业务（可调整）",
        minWidth: 145,
        render: (tx) => {
          if (tx.journal_entry_id || tx.claim_status !== "unclaimed" || !canWrite) {
            return (
              <span style={{ fontSize: 12 }}>
                {tx.business_line_id ? blMap[tx.business_line_id] ?? `#${tx.business_line_id}` : "—"}
              </span>
            );
          }
          return (
            <Select
              size="small"
              style={{ width: "100%", minWidth: 0 }}
              value={tx.business_line_id ?? undefined}
              allowClear
              placeholder="未归属 · 点击选择"
              loading={savingLineId === tx.id}
              disabled={savingLineId === tx.id}
              options={standardBusinessLines.map((b) => ({ value: b.id, label: b.name }))}
              onChange={(value) => void handleSaveBusinessLine(tx, value)}
            />
          );
        },
      },
      {
        key: "accounting",
        titleText: "核算方式 / 会计科目",
        label: "核算方式 / 会计科目",
        minWidth: 230,
        render: (tx) => {
          if (tx.journal_entry_id && tx.claim_status === "unclaimed") return <span>关联凭证 #{tx.journal_entry_id}</span>;
          if (tx.claim_status === "unclaimed") {
            return <span style={{ fontSize: 12, color: "var(--text-muted)" }}>在详情中选择核算方式</span>;
          }
          const modeLabel = tx.accounting_mode ? ACCOUNTING_MODE_LABELS[tx.accounting_mode] : "历史核算";
          return (
            <div>
              <div style={{ fontSize: 12, fontWeight: 600 }}>{modeLabel}</div>
              {tx.allocations.length > 0 ? (
                tx.allocations.map((a) => (
                  <div key={a.id} className="cell-sub mono">
                    {a.account_code} {a.account_name} · {formatAmount(a.amount)}
                  </div>
                ))
              ) : tx.claimed_subledger_item_id ? (
                <div className="cell-sub mono">子账 SL#{tx.claimed_subledger_item_id}</div>
              ) : tx.counter_bank_account_code ? (
                <div className="cell-sub mono">对方账户 {tx.counter_bank_account_code}</div>
              ) : (
                <div className="cell-sub">凭证 #{tx.journal_entry_id ?? "—"}</div>
              )}
            </div>
          );
        },
      },
      {
        key: "claim_status",
        titleText: "核算状态",
        label: "核算状态",
        minWidth: 120,
        render: (tx) => {
          if (tx.journal_entry_id && tx.claim_status === "unclaimed") return <Tag color="blue">已关联凭证</Tag>;
          const status = CLAIM_STATUS_LABELS[tx.claim_status] ?? {
            label: tx.claim_status,
            cls: "pill-neutral",
          };
          return <StatusPill cls={status.cls} label={status.label} />;
        },
      },
      {
        key: "actions",
        titleText: "操作",
        label: "操作",
        align: "right",
        locked: true,
        minWidth: 140,
        render: (tx) => (
          <Space size={2}>
            <Button size="small" type="link" onClick={() => setDetailTx(tx)}>
              详情
            </Button>
            {canWrite && tx.claim_status === "claimed_suspense" && (
              <Button size="small" onClick={() => openClaimDialog(tx, true)}>
                重分类
              </Button>
            )}
            {tx.claim_status === "pending_approval" && (
              <span className="cell-sub" style={{ whiteSpace: "nowrap" }}>
                待复核
              </span>
            )}
          </Space>
        ),
      },
    );
    return columns;
  })();
  const rawKeys=(headers:string[])=>headers.map((h,i)=>JSON.stringify([h,headers.slice(0,i).filter(v=>v===h).length]));
  const raw=new Map<string,string>();
  const cells=new Map<number,Map<string,string>>();
  for(const t of loaded){
    const headers=t.original_headers??[];
    const values=new Map<string,string>();
    rawKeys(headers).forEach((k,i)=>{raw.set(k,headers[i]||"空列 "+(i+1));values.set(k,t.original_cells?.[i]??"")});
    cells.set(t.id,values);
  }
  const displayedKeys=[...new Set([...order,...raw.keys()])].filter(k=>raw.has(k)&&!hidden.includes(k));
  const changeColumns=(next:string[])=>{
    setOrder([...next,...order.filter(k=>!raw.has(k))]);
    setHidden([...hidden.filter(k=>!raw.has(k)),...Array.from(raw.keys()).filter(k=>!next.includes(k))]);
  };
  const adjust=(key:string,label:string,width:number)=>({
    key,width:widths[key]??width,title:<ResizeInvoiceHeading label={label} width={widths[key]??width} onWidth={w=>{
      const next={...widths,[key]:w};setWidths(next);try{localStorage.setItem("bank.columnWidths",JSON.stringify(next))}catch{}
    }}/>
  });
  const systemColumns=(keys:string[])=>keys.map(key=>{
    const c=bankColumns.find(x=>x.key===key)!;
    return {key,title:key==="claim_status"?"核算状态":c.label,width:c.minWidth??150,render:(_:unknown,t:BankTransactionDTO,i:number)=>c.render(t,i)};
  });
  const unassigned=txs.filter(t=>ownership(t)==="未归属").length;
  const detailStatus = detailTx
    ? detailTx.archived ? {label:"历史归档",cls:"pill-neutral"} : detailTx.journal_entry_id && detailTx.claim_status==="unclaimed" ? {label:"已关联凭证",cls:"pill-neutral"} : CLAIM_STATUS_LABELS[detailTx.claim_status] ?? {
        label: detailTx.claim_status,
        cls: "pill-neutral",
      }
    : null;

  const previewTx = activeTx === null ? null : visible.find(t=>t.id===activeTx?.id) ?? visible[0] ?? null;
  const renderBusiness = (t: BankTransactionDTO, i: number) =>
    t.archived || projectIds(t).length || t.allocations?.length
      ? linesOf(t).map(id=>blMap[id]??"#"+id).join("、") || "—"
      : bankColumns.find(c=>c.key==="business_line")!.render(t,i);
  const renderSubject = (t: BankTransactionDTO, detail=false) => {
    if(t.archived){
      const refs=bankHints[String(t.id)]??[];
      const names=[...new Set(refs.flatMap(h=>Object.entries(h.subjects).map(subjectLabel)))];
      if(detail&&canWrite)return <Space wrap><Tag>{names.length?"原账 · "+names.join("、"):"历史归档"}</Tag>
        <AccountChoice kind="bank" ids={[t.id]} notify={onNotify} options={subjectOptions} value={t.accounting_account_id}
          locked={false} hint="本系统科目标记" refresh={()=>void loadTxData()}/></Space>;
      return <Tooltip title={names.join("、") || "柠檬云原账只读，未匹配具体分录"}>
        <Tag>{names.length===1?"历史参考 · "+names[0]:names.length?"历史参考 · 多科目":"历史归档"}</Tag>
      </Tooltip>;
    }
    const posted=lemonMatch(t);
    if(posted){
      const names=Object.entries(posted.subjects).map(subjectLabel);
      return <Tooltip title={posted.period+" "+posted.voucher_no+" · "+names.join("、")}>
        <Tag color="green">柠檬云 · {detail||names.length===1?names.join("、"):"多科目（"+names.length+"）"}</Tag>
      </Tooltip>;
    }
    const booked=Object.entries(t.booked_subjects??{}).map(([k,n])=>k+" "+n);
    if(booked.length)return <Tooltip title={booked.join("、")}><Tag>{booked.length===1?booked[0]:"多科目（"+booked.length+"）"}</Tag></Tooltip>;
    const historical=bankHints[String(t.id)]??[];
    if(!detail&&!t.allocations?.length&&!t.accounting_account_id&&historical.some(h=>Object.keys(h.subjects).length)){
      const names=[...new Set(historical.flatMap(h=>Object.entries(h.subjects).map(subjectLabel)))];
      return <Tooltip title={historical.map(h=>h.period+" "+h.voucher_no+" · "+h.status).join("、")}>
        <Button type="link" size="small" onClick={()=>Modal.info({title:"历史科目候选",content:historical.map((h,i)=><p key={i}>
          {h.period} {h.voucher_no} · {h.status} · {h.evidence||"待核实"} · {Object.entries(h.subjects).map(subjectLabel).join("、")||"待核实"}</p>)})}>
          候选 · {names.length===1?names[0]:`多科目（${names.length}）`}</Button></Tooltip>;
    }
    const parts=t.allocations??[];
    if(parts.length>1)return <Tooltip title={parts.map(a=>a.account_code+" "+a.account_name).join("、")}><Tag>多科目（{parts.length}）</Tag></Tooltip>;
    const hint=parts.length?parts[0].account_code+" "+parts[0].account_name:t.accounting_account_id?undefined:t.journal_entry_id?"已关联凭证":
      historyBusy&&!historyLoaded?"正在加载历史科目…":
      t.direction==="in"?"待确认 · 2203 预收账款":/国库|TIPS|社保|税/.test((t.counterparty_raw??"")+(t.raw_summary??""))?"待确认 · 税费或社保":"待确认 · 2202 应付账款";
    return <AccountChoice kind="bank" ids={[t.id]} notify={onNotify} options={subjectOptions} value={t.accounting_account_id}
      locked={!canWrite||!!t.journal_entry_id||t.claim_status!=="unclaimed"||!!parts.length} hint={detail && bankHints[String(t.id)]?.some(h=>Object.keys(h.subjects).length) && !parts.length && !t.journal_entry_id ? "请选择科目" : hint} refresh={()=>void loadTxData()}/>;
  };
  const previewMatch=previewTx ? lemonMatch(previewTx) : undefined;
  const counterIndex = previewTx?.original_headers?.findIndex(h=>/^(对方账号|对方帐号|对手账号|对手方账号|交易对方账号)$/.test(h?.trim())) ?? -1;
  useRowArrowNav(visible, previewTx, setPreviewTx, !!detailTx || batchConfirmOpen);
  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row" style={{ flexWrap: "wrap" }}>
            <h1 className="wos-page-title" style={{ margin: 0 }}>
              流水账
            </h1>
            <Tag color="blue">共 {localSummaryFilter ? txs.length : summary.total} 笔</Tag>
            {!simpleLedger && <><Tag color={unassigned?"red":"green"}>未归属 {unassigned}</Tag>
            <Tag color="green">已归属 {txs.filter(t=>ownership(t)==="已归属").length}</Tag><Tag>选 {selectedIds.length}</Tag></>}
            <Tooltip
              title={
                <div style={{ fontSize: 12, lineHeight: 1.7 }}>
                  上传银行原表的全部字段按原始列顺序只读展示；左侧调整业务归属，双击查看详情及核算。
                  <br />
                  四种核算方式：核销子账、直接科目记账（可拆分）、内部转账、暂挂待分类。
                  <br />
                  {soloOwner
                    ? "单人老板模式下，提交核算后直接自动确认并过账。"
                    : "除暂挂外均生成草稿凭证并进入审批队列，复核通过后才过账。"}
                </div>
              }
            >
              <InfoCircleOutlined style={{ color: "var(--text-muted)", cursor: "help" }} />
            </Tooltip>
          </div>
        </div>
        <div className="wos-header-actions">
          <Button onClick={()=>{
            if(!simpleLedger){setOwner(undefined);setReceipt(undefined);setSubjectState(undefined);setBusiness(undefined);setSelectedIds([]);setPage(1)}
            setSimpleLedger(v=>!v);
          }}>{simpleLedger?"查看财务明细":"返回简明流水"}</Button>
          {!simpleLedger && onNavigate && entityId && <Button onClick={() => onNavigate("/ledger/subledger?entity_id=" + entityId)}>
            往来核销{balances?.entity === entityId && <span>本位币 · 应收 {balances.ar} · 应付 {balances.ap}</span>}
          </Button>}
          {!simpleLedger && <RegisterColumnSettings columns={displayedKeys} onChange={changeColumns}
            options={Array.from(raw,([value,label])=>({value,label}))}
            onReset={()=>{setOrder([]);setHidden([]);setWidths({});try{localStorage.removeItem("bank.columnWidths")}catch{}}}/>}
          {!simpleLedger && onNavigate && (
            <Button icon={<SafetyCertificateOutlined />} onClick={() => onNavigate("/ledger/approvals")}>
              审批队列
            </Button>
          )}
          {!simpleLedger && canWrite && (
            <Button
              icon={<CloudSyncOutlined />}
              loading={syncing}
              disabled={loading||!!bankProgress}
              onClick={() => void handleSync()}
            >
              同步已有批次
            </Button>
          )}
          {canWrite && <FileUploadButton primary multiple accept=".xlsx,.csv" title="导入银行流水"
            disabled={syncing||!!bankProgress} onFiles={importStatements}>
            导入银行流水
          </FileUploadButton>}
          <Button
            className="btn-export"
            loading={exportingCsv}
            disabled={loading || exportingCsv || txs.length === 0}
            onClick={async () => {
              setExportingCsv(true);
              try {
                let sourceRows = txs;
                let truncated = false;
                if (entityId !== undefined && summary.total > loaded.length) {
                  const MAX_EXPORT = 5000;
                  const PAGE_SIZE = 1000;
                  const params = {
                    entity_id: entityId,
                    bank_account_id: accountFilter,
                    period_ym: periodFilter,
                    claim_status: statusFilter || undefined,
                    direction: dirFilter || undefined,
                    keyword: searchText || undefined,
                  };
                  const seen = new Set<number>();
                  const allRows: BankTransactionDTO[] = [];
                  for (let offset = 0; offset < MAX_EXPORT; offset += PAGE_SIZE) {
                    const chunk = await l3Api.bankTransactions({ ...params, limit: PAGE_SIZE, offset });
                    for (const row of chunk) {
                      if (!seen.has(row.id)) {
                        seen.add(row.id);
                        allRows.push(row);
                      }
                    }
                    if (chunk.length < PAGE_SIZE) break;
                    if (offset + PAGE_SIZE >= MAX_EXPORT && summary.total > MAX_EXPORT) {
                      truncated = true;
                    }
                  }
                  sourceRows = allRows.filter(matchesLocalFilter);
                }
                const entName = entities.find((e) => e.id === entityId)?.name ?? "全部主体";
                const blName = (id: number | null) => businessLines.find((b) => b.id === id)?.name ?? "";
                const statusLabelOf = (t: BankTransactionDTO) =>
                  t.archived
                    ? "历史归档"
                    : t.journal_entry_id && t.claim_status === "unclaimed"
                      ? "已关联凭证"
                      : CLAIM_STATUS_LABELS[t.claim_status]?.label ?? t.claim_status;
                downloadCsv(
                  `银行流水-${entName}-${periodFilter || year || "当前筛选"}.csv`,
                  ["交易日期", "期间", "银行账户", "方向", "币种", "金额", "对方户名", "原始摘要", "核算状态", "所属业务线", "关联凭证ID", "来源系统", "原件批次"],
                  sourceRows.map((t) => [
                    t.tx_date,
                    t.period_ym,
                    t.bank_account_name ?? "",
                    t.direction === "in" ? "收入" : "支出",
                    t.currency_code,
                    formatCents(toCents(t.amount), { grouped: false }),
                    t.counterparty_raw,
                    t.raw_summary,
                    statusLabelOf(t),
                    linesOf(t).map((id) => blName(id)).filter(Boolean).join(" / ") || blName(t.business_line_id),
                    t.journal_entry_id ? `JE#${t.journal_entry_id}` : "",
                    t.source_system,
                    t.source_batch_code ?? "",
                  ]),
                );
                onNotify(
                  truncated
                    ? `已导出前 ${sourceRows.length} 条银行流水（超出 5,000 条上限，请按期间筛选后分批导出）`
                    : `已导出 ${sourceRows.length} 条银行流水 CSV`,
                );
              } catch (err) {
                onNotify(err instanceof Error ? err.message : "导出银行流水失败");
              } finally {
                setExportingCsv(false);
              }
            }}
          >
            {summary.total > loaded.length ? `导出全部 CSV (${summary.total})` : `导出 CSV (${txs.length})`}
          </Button>
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => { setLookupTick(v => v + 1); void loadTxData(); }}>
            刷新
          </Button>
          <Button
            type={previewTx ? "primary" : "default"}
            ghost={!!previewTx}
            onClick={() => setPreviewTx(previewTx ? null : undefined)}
          >
            {previewTx ? "收起分屏" : "上下分屏"}
          </Button>
        </div>
      </div>

      {bankProgress && <Alert type="info" showIcon message={bankProgress+" · 完成前请保留浏览器页签"}/>}
      {!!bankIssues.length && <Alert type="warning" showIcon message="以下文件需核对"
        description={bankIssues.map((issue,i)=><div key={i}>{issue}</div>)}
        action={onNavigate&&<Button onClick={()=>onNavigate("/evidence/files?category=bank")}>查看原件</Button>}/>}
      <div className="card">
        <div className="wos-toolbar" style={{ alignItems: "flex-start", gap: 10 }}>
          <Space size={[8, 8]} wrap style={{ flex: 1 }}>
            <Select
              style={{ width: 210 }}
              value={entityId}
              placeholder="选择经营主体"
              options={entities.filter((e) => e.is_active).map((e) => ({ value: e.id, label: e.name }))}
              onChange={(value) => {
                setEntityId(value);
                setAccountFilter(undefined);
                setYear(undefined);setMonth(undefined);setPeriodFilter(undefined);
              }}
            />
            <Select
              style={{ width: 170 }}
              allowClear
              value={accountFilter}
              placeholder="全部银行账户"
              options={accountOptions}
              onChange={(value) => setAccountFilter(value)}
            />
            <Select allowClear placeholder="年份" style={{width:100}} value={year} onChange={v=>{setYear(v);setPeriodFilter(v&&month?v+"-"+month:undefined)}} options={Array.from(new Set(summary.periods.map(p=>p.period_ym.slice(0,4)))).sort().reverse().map(value=>({value,label:value}))}/>
            <Select allowClear placeholder="月份" style={{width:90}} value={month} onChange={v=>{setMonth(v);setPeriodFilter(year&&v?year+"-"+v:undefined)}} options={Array.from({length:12},(_,i)=>({value:String(i+1).padStart(2,"0"),label:(i+1)+"月"}))}/>
            {!simpleLedger&&<>
            <Select allowClear placeholder="全部归属" style={{width:116}} value={owner} onChange={setOwner} options={["已归属","部分归属","未归属"].map(value=>({value,label:value}))}/>
            <Select allowClear placeholder="项目领取" style={{width:140}} value={receipt} onChange={setReceipt} options={["待分配业务","待项目领取","部分领取","已领取","无需领取"].map(value=>({value,label:value}))}/>
        <Select allowClear placeholder="科目状态" style={{width:125}} value={subjectState}
          onChange={v=>{setSubjectState(v);setPage(1);setSelectedIds([])}} options={["指定","待确认","关联凭证","历史匹配"].map(value=>({value,label:value}))}/>
            <Button onClick={()=>{localStorage.setItem("bank.subject",showSubject?"hide":"show");setShowSubject(!showSubject)}}>{showSubject?"隐藏":"显示"}科目</Button>
            <Button disabled={!entityId} loading={historyBusy} onClick={()=>setHistoryTick(t=>t+1)}>刷新历史科目</Button>
            {canWrite&&<AccountChoice batch kind="bank" ids={selectedIds} options={subjectOptions} notify={onNotify} refresh={()=>void loadTxData()}/>}
            <Select allowClear placeholder="所属业务" style={{width:136}} value={business} onChange={setBusiness} options={standardBusinessLines.map(b=>({value:b.id,label:b.name}))}/>
            </>}
            <Select
              style={{ width: 110 }}
              allowClear
              value={dirFilter || undefined}
              placeholder="全部方向"
              options={[
                { value: "in", label: "收入 (+)" },
                { value: "out", label: "支出 (-)" },
              ]}
              onChange={(value) => setDirFilter(value ?? "")}
            />
            <Input
              allowClear
              prefix={<SearchOutlined style={{ color: "var(--text-muted)" }} />}
              style={{ width: 250 }}
              value={keyword}
              placeholder={simpleLedger?"搜索用途或对方":"搜索流水号 / 摘要 / 交易对方"}
              onChange={(e) => setKeyword(e.target.value)}
            />
            <Select placeholder={simpleLedger?"记账状态":"核算状态"} style={{width:148}} value={statusFilter} onChange={setStatusFilter} options={statusTabs.map(([value,label,count])=>({value,label:(value?label:"全部核算")+" ("+count+")"}))}/>
            {canWrite&&!simpleLedger&&<Button disabled={batchBusy||!selectableTxs.length} onClick={toggleAllVisible}>{allVisibleSelected?"取消选择":"全选本页"}</Button>}
            <Button onClick={()=>{setYear(undefined);setMonth(undefined);setPeriodFilter(undefined);setOwner(undefined);setBusiness(undefined);setReceipt(undefined);setKeyword("");setAccountFilter(undefined);setDirFilter("");setStatusFilter("");setSubjectState(undefined);setSelectedIds([])}}>重置</Button>
          </Space>
        </div>
        {!simpleLedger&&<div style={{ padding: "0 16px 6px", borderBottom: "1px solid var(--border-hairline)" }}>
          <FilterPresetsBar
            storageKey="workos.bank.filterPresets"
            onNotify={onNotify}
            current={{
              year,
              month,
              owner,
              receipt,
              subjectState,
              business,
              dirFilter,
              keyword,
              accountFilter,
              statusFilter,
            }}
            builtinPresets={[
              { id: "all", label: "全部", builtin: true, values: { year: undefined, month: undefined, owner: undefined, receipt: undefined, subjectState: undefined, business: undefined, dirFilter: "", keyword: "", accountFilter: undefined, statusFilter: "" } },
              { id: "unclaimed", label: "待核算", builtin: true, values: { year, month, owner: undefined, receipt: undefined, subjectState: undefined, business: undefined, dirFilter: "", keyword: "", accountFilter, statusFilter: "unclaimed" } },
              { id: "unassigned", label: "未归属", builtin: true, values: { year, month, owner: "未归属", receipt: undefined, subjectState: undefined, business: undefined, dirFilter: "", keyword: "", accountFilter, statusFilter: "" } },
              { id: "subject-pending", label: "科目待确认", builtin: true, values: { year, month, owner: undefined, receipt: undefined, subjectState: "待确认", business: undefined, dirFilter: "", keyword: "", accountFilter, statusFilter: "" } },
              { id: "pending-approval", label: "待确认", builtin: true, values: { year, month, owner: undefined, receipt: undefined, subjectState: undefined, business: undefined, dirFilter: "", keyword: "", accountFilter, statusFilter: "pending_approval" } },
              { id: "dir-in", label: "仅收入(+)", builtin: true, values: { year, month, owner: undefined, receipt: undefined, subjectState: undefined, business: undefined, dirFilter: "in", keyword: "", accountFilter, statusFilter: "" } },
              { id: "dir-out", label: "仅支出(-)", builtin: true, values: { year, month, owner: undefined, receipt: undefined, subjectState: undefined, business: undefined, dirFilter: "out", keyword: "", accountFilter, statusFilter: "" } },
            ]}
            onApply={(v) => {
              const nextYear = typeof v.year === "string" && v.year ? v.year : undefined;
              const nextMonth = typeof v.month === "string" && v.month ? v.month : undefined;
              setYear(nextYear);
              setMonth(nextMonth);
              setPeriodFilter(nextYear && nextMonth ? `${nextYear}-${nextMonth}` : undefined);
              setOwner(typeof v.owner === "string" && v.owner ? v.owner : undefined);
              setReceipt(typeof v.receipt === "string" && v.receipt ? v.receipt : undefined);
              setSubjectState(typeof v.subjectState === "string" && v.subjectState ? v.subjectState : undefined);
              setBusiness(typeof v.business === "number" ? v.business : undefined);
              setDirFilter(typeof v.dirFilter === "string" ? v.dirFilter : "");
              setKeyword(typeof v.keyword === "string" ? v.keyword : "");
              setAccountFilter(typeof v.accountFilter === "number" ? v.accountFilter : undefined);
              setStatusFilter(typeof v.statusFilter === "string" ? v.statusFilter : "");
              setPage(1);
              setSelectedIds([]);
            }}
          />
        </div>}

        {simpleLedger && !loading && !loadError && <div style={{padding:"12px 16px", borderBottom:"1px solid var(--border-hairline)"}}>
          <div className="cell-sub" style={{marginBottom:8}}>当前筛选收支{localSummaryFilter && summary.total > loaded.length ? " · 仅统计已加载的流水" : ""}</div>
          {cashTotals.length ? cashTotals.map(t => <div key={t.currency} className="kpi-grid" style={{gridTemplateColumns:"repeat(3, minmax(0, 1fr))", marginBottom:4}}>
            <div className="kpi-card"><div className="kpi-label">收入 · {t.currency}</div><strong style={{color:"var(--emerald-text)"}}>{formatAmount(t.income)}</strong></div>
            <div className="kpi-card"><div className="kpi-label">支出 · {t.currency}</div><strong style={{color:"var(--rose-text)"}}>{formatAmount(t.expense)}</strong></div>
            <div className="kpi-card"><div className="kpi-label">收支差额 · {t.currency}</div><strong>{formatAmount(t.net)}</strong></div>
          </div>) : <span className="cell-sub">暂无流水</span>}
          <div className="cell-sub">收支差额为收入减支出，不代表银行账户余额。</div>
        </div>}
        {!simpleLedger && <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 18,
            flexWrap: "wrap",
            padding: "8px 16px",
            borderBottom: "1px solid var(--border-hairline)",
            background: "#fafbfd",
            fontSize: 12,
            color: "var(--text-secondary)",
          }}
        >
          <span>
            当前筛选 <b className="mono">{txs.length}</b> 笔
          </span>
          <span>
            流入{" "}
            <b className="mono" style={{ color: "var(--emerald-text)" }}>
              {directionTotals.in.join(" / ") || "—"}
            </b>
          </span>
          <span>
            流出{" "}
            <b className="mono" style={{ color: "var(--rose-text)" }}>
              {directionTotals.out.join(" / ") || "—"}
            </b>
          </span>
          <span style={{ marginLeft: "auto", color: "var(--text-muted)" }}>
            数据区间 {summary.earliest_date ?? "—"} ~ {summary.latest_date ?? "—"}
            {summary.total > loaded.length ? ` · 当前仅展示最近 ${loaded.length} 笔` : ""}
          </span>
        </div>}

        {loadError && (
          <Alert
            style={{ margin: "10px 16px" }}
            type="error"
            showIcon
            message="银行流水加载失败"
            description={loadError}
            action={
              <Button size="small" onClick={() => void loadTxData()}>
                重试
              </Button>
            }
          />
        )}

        {canWrite && selectedIds.length > 0 && (
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 8,
              flexWrap: "wrap",
              padding: "9px 16px",
              background: "#eff6ff",
              borderBottom: "1px solid #bfdbfe",
            }}
          >
            <span style={{ fontSize: 12, fontWeight: 600, color: "var(--brand-primary)" }}>
              已选 {selectedIds.length} 条待核算流水
            </span>
            {(() => {
              const sel = txs.filter((t) => selectedIds.includes(t.id));
              const currencies = Array.from(new Set(sel.map((t) => (t.currency_code || "CNY").toUpperCase())));
              if (currencies.length > 1) {
                return (
                  <Space size={6} wrap>
                    {currencies.map((ccy) => {
                      const rows = sel.filter((t) => (t.currency_code || "CNY").toUpperCase() === ccy);
                      const inCents = sumCents(rows.filter((t) => t.direction === "in").map((t) => t.amount));
                      const outCents = sumCents(rows.filter((t) => t.direction === "out").map((t) => t.amount));
                      const netCents = inCents - outCents;
                      return (
                        <Tag key={ccy} color={netCents >= 0n ? "blue" : "orange"} style={{ marginInlineEnd: 0, fontVariantNumeric: "tabular-nums" }}>
                          {ccy} 净额 {netCents >= 0n ? "+" : ""}{formatCents(netCents)}
                        </Tag>
                      );
                    })}
                  </Space>
                );
              }
              const ccySymbol = (currencies[0] || "CNY") === "CNY" ? "¥" : `${currencies[0]} `;
              const sumInCents = sumCents(sel.filter((t) => t.direction === "in").map((t) => t.amount));
              const sumOutCents = sumCents(sel.filter((t) => t.direction === "out").map((t) => t.amount));
              const netCents = sumInCents - sumOutCents;
              return (
                <Space size={6} wrap style={{ fontVariantNumeric: "tabular-nums" }}>
                  <Tag color="green" style={{ marginInlineEnd: 0 }}>转入 +{ccySymbol}{formatCents(sumInCents)}</Tag>
                  <Tag color="red" style={{ marginInlineEnd: 0 }}>转出 -{ccySymbol}{formatCents(sumOutCents)}</Tag>
                  <Tag color={netCents >= 0n ? "blue" : "orange"} style={{ marginInlineEnd: 0 }}>净额 {netCents >= 0n ? "+" : ""}{ccySymbol}{formatCents(netCents)}</Tag>
                </Space>
              );
            })()}
            <Select
              style={{ width: 150 }}
              size="small"
              allowClear
              placeholder="批量归属到..."
              value={batchBlId}
              options={standardBusinessLines.map((b) => ({ value: b.id, label: b.name }))}
              onChange={(value) => setBatchBlId(value)}
            />
            <Select
              style={{ width: 170 }}
              size="small"
              value={batchMode}
              options={[
                { value: "suspense", label: "批量暂挂待分类" },
                { value: "direct", label: "批量直接科目记账" },
              ]}
              onChange={(value) => setBatchMode(value)}
            />
            {batchMode === "direct" && (
              <Select
                style={{ width: 230 }}
                size="small"
                showSearch
                placeholder="选择会计科目..."
                value={batchAccountId}
                options={postableOptions}
                filterOption={(input, option) =>
                  String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())
                }
                onChange={(value) => setBatchAccountId(value)}
              />
            )}
            <Input
              style={{ width: 160 }}
              size="small"
              placeholder="批量备注..."
              value={batchNote}
              onChange={(e) => setBatchNote(e.target.value)}
            />
            <Button size="small" disabled={batchBusy||!batchBlId} onClick={() => void handleBatchAction("business_line")}>
              批量归属
            </Button>
            <Button
              size="small"
              type="primary"
              disabled={batchBusy}
              onClick={() => void handleBatchAction("claim")}
            >
              执行核算
            </Button>
            <Button size="small" type="text" onClick={() => setSelectedIds([])}>
              取消选择
            </Button>
          </div>
        )}

        <div ref={tableAnchorRef}>
          <SplitDetailLayout
            alwaysFixed={false}
            open={!!previewTx}
            storageKey="workos.bank.splitHeight"
            defaultHeight={230}
            onClose={() => setPreviewTx(null)}
            title={
              previewTx ? (
                <Space size={8} wrap>
                  <span>流水财务处理</span>
                  <Tag color={previewTx.direction === "in" ? "green" : "red"}>
                    {previewTx.direction === "in" ? "转入" : "转出"} {previewTx.currency_code} {formatAmount(previewTx.amount)}
                  </Tag>
                  <span style={{ fontWeight: 400, color: "#64748b" }}>{previewTx.tx_date} · {previewTx.counterparty_raw || "未知对手方"}</span>
                </Space>
              ) : "流水财务处理"
            }
            extra={
              previewTx && (
                <Space size={6}>
                  <Button size="small" type="primary" onClick={() => setDetailTx(previewTx)}>
                    打开完整详情 / 核算
                  </Button>
                  {onNavigate && (
                    <Button
                      size="small"
                      onClick={() => onNavigate(previewTx.direction === "in" ? "/treasury/invoices-out" : "/treasury/invoices-in", {
                        bankLookup: {entityId: previewTx.entity_id, keyword: previewTx.counterparty_raw?.trim() ?? ""}
                      })}
                    >
                      {previewTx.direction === "in" ? "联查销项发票" : "联查进项发票"}
                    </Button>
                  )}
                  {onNavigate && previewTx.journal_entry_id && (
                    <Button size="small" onClick={() => onNavigate("/yct/accounting?tab=journals&journalId=" + previewTx.journal_entry_id)}>
                      联查关联凭证 #{previewTx.journal_entry_id}
                    </Button>
                  )}
                </Space>
              )
            }
            detail={
              previewTx && (
                <Descriptions key={previewTx.id} size="small" column={{xs:1,sm:2,md:2,lg:3,xl:4,xxl:4}} bordered
                  styles={{label:{padding:"4px 8px",whiteSpace:"nowrap"},content:{padding:"4px 8px"}}}>
                  <Descriptions.Item label="所属业务">{renderBusiness(previewTx,visible.indexOf(previewTx))}</Descriptions.Item>
                  <Descriptions.Item label="会计科目" span={2}>
                    <div style={{display:"flex",alignItems:"center",flexWrap:"wrap",gap:6,width:"100%"}}>
                      <div style={{flex:"1 1 210px",minWidth:0}}>{renderSubject(previewTx,true)}</div>
                      {!previewTx.journal_entry_id && !previewMatch?.posted_journal_id && <BankHistoricalReference id={previewTx.id}/>}
                    </div>
                  </Descriptions.Item>
                  <Descriptions.Item label="核算状态">
                    {previewTx.archived ? "历史归档 · 只读" : previewMatch ? (previewMatch.posted_journal_id ? "已过账" : "历史匹配")+" · 柠檬云 "+previewMatch.period+" "+previewMatch.voucher_no+(previewMatch.posted_journal_id ? " · #"+previewMatch.posted_journal_id : "") : previewTx.journal_entry_id ? "关联凭证 #"+previewTx.journal_entry_id : CLAIM_STATUS_LABELS[previewTx.claim_status]?.label ?? previewTx.claim_status}
                  </Descriptions.Item>
                  <Descriptions.Item label="本方账户">{previewTx.raw_account_ref || "—"}</Descriptions.Item>
                  <Descriptions.Item label="对方账号">{previewTx.original_cells?.[counterIndex] || "—"}</Descriptions.Item>
                  <Descriptions.Item label="银行摘要">{previewTx.raw_summary || "—"}</Descriptions.Item>
                  <Descriptions.Item label="项目">{projectIds(previewTx).map(id=>meetingProjects.find(p=>p.id===id&&p.entity_id===previewTx.entity_id)?.project_no??"#"+id).join("、")||received(previewTx)}</Descriptions.Item>
                  {!!previewTx.allocations?.length && <Descriptions.Item label="分摊明细" span={4}>{previewTx.allocations.map(a=>a.account_code+" "+a.account_name+" · "+formatAmount(a.amount)).join("、")}</Descriptions.Item>}
                  {!lemonMatch(previewTx) && (bankHints[String(previewTx.id)]??[]).filter(h=>Object.keys(h.subjects).length).map((h,i)=>
                    <Descriptions.Item key={i} label="历史参考" span={4}>{h.period} {h.voucher_no} · {h.status} · {Object.entries(h.subjects).map(subjectLabel).join("、")}</Descriptions.Item>)}
                  {previewTx.processing_memo && <Descriptions.Item label="处理备注" span={4}>{previewTx.processing_memo}</Descriptions.Item>}
                </Descriptions>
              )
            }
          >
            {({ bottomHeight }) => (
              <div className="wos-invoice-register-table" style={{ padding: "0 12px", flex: "none", minWidth: 0 }}>
                <style>{`
                  .bank-single-line .ant-table-tbody > tr.ant-table-row > td.ant-table-cell { padding: 2px 6px !important; line-height: 20px; white-space: nowrap; }
                  .bank-single-line .ant-table-thead > tr > th.ant-table-cell { padding: 5px 6px !important; }
                  .bank-single-line .ant-pagination.ant-table-pagination { margin: 6px 0; }
                `}</style>
                {loading && !loaded.length ? <PageLoading label="正在加载银行流水…" /> :
                  <Table<BankTransactionDTO> size="small" className="wos-table-compact bank-single-line" rowKey="id" dataSource={txs} loading={loading}
                    scroll={{ x: "max-content", y: Math.max(180, tableMaxHeight - 60 - bottomHeight) }}
                    onRow={t => ({
                      onClick: () => setPreviewTx(t),
                      onDoubleClick: () => setDetailTx(t),
                      style: previewTx?.id === t.id ? { background: "#e8f2ff" } : { cursor: "pointer" },
                    })}
              pagination={{current,pageSize:size,showSizeChanger:true,pageSizeOptions:[25,50,100],showTotal:n=>"共 "+n+" 笔",onChange:(p,s)=>{setPage(p);setSize(s);setSelectedIds([])}}}
              rowSelection={canWrite?{selectedRowKeys:selectedIds,onChange:keys=>setSelectedIds(keys.map(Number)),getCheckboxProps:t=>({disabled:batchBusy||!canSelectTx(t)})}:undefined}
              columns={simpleLedger?[
                {title:"日期",dataIndex:"tx_date",width:110},
                {title:"收入 / 支出",width:100,render:(_,t)=><Tag color={t.direction==="in"?"green":"red"}>{t.direction==="in"?"收入":"支出"}</Tag>},
                {title:"金额",width:130,align:"right",render:(_,t)=>formatAmount(t.amount)+" "+t.currency_code},
                {title:"对方",dataIndex:"counterparty_raw",ellipsis:true},
                {title:"用途 / 银行摘要",dataIndex:"raw_summary",ellipsis:true},
                {title:"记账状态",width:115,render:(_,t)=><Tag color={t.journal_entry_id||lemonMatch(t)?.posted_journal_id?"green":t.claim_status==="unclaimed"?"orange":"blue"}>{t.archived?"历史归档":ledgerStatus(t.journal_entry_id,lemonMatch(t)?.posted_journal_id,t.claim_status)}</Tag>},
                {title:"操作",width:140,render:(_,t)=><Space size={2}>
                  {canWrite&&!t.archived&&!t.journal_entry_id&&!lemonMatch(t)&&t.claim_status==="unclaimed"&&<Button type="link" size="small" onClick={()=>openClaimDialog(t,false)}>智能记账</Button>}
                  <Button type="link" size="small" onClick={()=>setDetailTx(t)}>详情</Button>
                </Space>}
              ]:[
                {...adjust("owner","归属状态",115),render:(_,t)=><Tag color={ownership(t)==="已归属"?"green":ownership(t)==="未归属"?"red":"orange"}>{ownership(t)}</Tag>},
                {...adjust("receipt","项目领取",160),render:(_,t)=><><Tag color={received(t)==="已领取"?"green":received(t).includes("领取")&&received(t)!=="无需领取"?"orange":"default"}>{received(t)}</Tag>{projectIds(t).map(id=><Tag key={id} color="blue">{meetingProjects.find(p=>p.id===id&&p.entity_id===t.entity_id)?.project_no??"#"+id}</Tag>)}</>},
                {...adjust("business","所属业务（可调整）",180),render:(_,t,i)=>renderBusiness(t,i)},
                ...systemColumns(["actions"]),
                ...(showSubject?[{...adjust("account","会计科目（可调整）",236),render:(_:unknown,t:BankTransactionDTO)=>{
                  return renderSubject(t);
                }}]:[]),
                ...(loaded.some(t=>!t.original_headers?.length)?systemColumns(["tx_meta","amount","raw_summary","counterparty_raw"]):[]),
                ...displayedKeys.map(key=>({key,title:raw.get(key),ellipsis:true,width:Math.max(120,Math.min(310,...visible.map(t=>(cells.get(t.id)?.get(key)?.length??0)*13+28))),render:(_:unknown,t:BankTransactionDTO)=>cells.get(t.id)?.get(key)??""})),
              ]}/>}
              </div>
            )}
          </SplitDetailLayout>
        </div>
      </div>

      <Modal
        open={batchConfirmOpen}
        title="确认批量直接科目记账"
        onCancel={() => setBatchConfirmOpen(false)}
        onOk={() => void runBatchAction("claim")}
        okText="确认生成草稿凭证"
        cancelText="取消"
        confirmLoading={batchBusy}
        width={520}
      >
        <div style={{ fontSize: 13, lineHeight: 1.7 }}>
          <div>
            将对已勾选的 <b>{selectedIds.length}</b> 条流水按<b>全额单科目</b>记账：
          </div>
          <div className="mono" style={{ margin: "6px 0" }}>
            {postable.find((a) => a.id === batchAccountId)?.code}{" "}
            {postable.find((a) => a.id === batchAccountId)?.name}
          </div>
          <div>
            {soloOwner ? (
              <>将直接生成 <b>{selectedIds.length}</b> 张凭证并按老板单人模式自动确认过账。</>
            ) : (
              <>会生成 <b>{selectedIds.length}</b> 张草稿凭证并全部进入审批队列，复核通过后才过账。</>
            )}
          </div>
          <div style={{ color: "var(--rose-text)", marginTop: 6 }}>该操作不可批量撤销，请确认科目无误。</div>
        </div>
      </Modal>

      <Modal
        open={dialog !== null}
        title={
          dialog?.reclassify
            ? `暂挂重分类 · ${dialog.tx.source_key}`
            : `流水记账 · ${dialog?.tx.counterparty_raw || dialog?.tx.tx_date || ""}`
        }
        onCancel={() => {
          if (!batchBusy) setDialog(null);
        }}
        onOk={() => void submitDialog()}
        okText={
          soloOwner
            ? dialog?.reclassify
              ? "确认重分类并过账"
              : "确认记账并过账"
            : dialog?.reclassify
              ? "提交重分类审批"
              : "确认并提交凭证审批"
        }
        cancelText="取消"
        confirmLoading={batchBusy}
        width={860}
        destroyOnClose
      >
        {dialog && (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 14,
                flexWrap: "wrap",
                padding: "9px 12px",
                background: "#f8fafc",
                border: "1px solid var(--border-hairline)",
                borderRadius: 8,
                fontSize: 12,
                color: "var(--text-secondary)",
              }}
            >
              <span>
                原始金额 <b className="mono">{formatAmount(dialog.tx.amount)}</b> {dialog.tx.currency_code}
              </span>
              <span>方向 {dialog.tx.direction === "in" ? "收入 (+)" : "支出 (-)"}</span>
              <span>
                原始交易对方 <b>{dialog.tx.counterparty_raw || "（空）"}</b>
              </span>
              <span style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                原始摘要 {dialog.tx.raw_summary || "—"}
              </span>
            </div>

            {dialog.reclassify ? (
              <Alert
                type="warning"
                showIcon
                message={
                  soloOwner
                    ? "该流水当前暂挂在待分类科目：选择真实科目后将冲销暂挂并直接确认过账。"
                    : "该流水当前暂挂在待分类科目：本次选择真实科目后生成冲销暂挂的草稿凭证，需审批后过账。"
                }
              />
            ) : simpleLedger ? (
              <div>
                <div className="kv-label" style={{marginBottom:6}}>这笔流水怎么处理</div>
                <Select style={{width:"100%"}} value={dialog.mode}
                  options={[{value:"direct",label:"按用途记账"},{value:"subledger",label:"收付款对应已有应收应付"},
                    {value:"internal_transfer",label:"公司账户之间转账"},{value:"suspense",label:"暂时不确定，暂挂待分类"}]}
                  onChange={mode=>setDialog({...dialog,mode,error:""})}/>
                <div style={{marginTop:8,color:"var(--text-muted)"}}>核对用途和金额后提交审批。暂挂会按现有规则记入待分类。</div>
              </div>
            ) : (
              <div>
                <div className="kv-label" style={{ marginBottom: 6 }}>
                  核算方式
                </div>
                <div className="bank-mode-grid">
                  {MODE_CARDS.map((mode) => (
                    <button
                      key={mode.value}
                      type="button"
                      className={`bank-mode-card ${dialog.mode === mode.value ? "active" : ""}`}
                      onClick={() => setDialog({ ...dialog, mode: mode.value, error: "" })}
                    >
                      <div className="bank-mode-card-title">
                        <span>{mode.title}</span>
                        {mode.instant ? (
                          <Tag color="default" style={{ marginInlineEnd: 0 }}>
                            即时生效
                          </Tag>
                        ) : (
                          <Tag color={soloOwner ? "green" : "blue"} style={{ marginInlineEnd: 0 }}>
                            {soloOwner ? "老板直通" : "待审批"}
                          </Tag>
                        )}
                      </div>
                      <div className="bank-mode-card-desc">{mode.desc}</div>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {dialog.mode === "subledger" && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>
                  待核销子账（同币种、同方向，共 {compatibleSubledgers.length} 条可用）
                </div>
                <Select
                  style={{ width: "100%" }}
                  showSearch
                  value={dialog.subledger_item_id}
                  placeholder="选择子账，可按单号/往来单位搜索"
                  options={compatibleSubledgers.map((s) => ({
                    value: s.id,
                    label: `${s.item_no} · ${SUBLEDGER_TYPE_LABELS[s.item_type]} · ${s.party_name ?? "—"} · 剩余 ${formatAmount(s.remaining_orig_amount)} ${s.currency_code}`,
                  }))}
                  filterOption={(input, option) =>
                    String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())
                  }
                  onChange={(value) => setDialog({ ...dialog, subledger_item_id: value, error: "" })}
                />
                {compatibleSubledgers.length === 0 && (
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                    当前主体下没有同币种、同方向的未核销子账。
                  </div>
                )}
              </div>
            )}

            {dialog.mode === "internal_transfer" && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>
                  对方银行账户（同币种，共 {counterBankAccounts.length} 个可选）
                </div>
                <Select
                  style={{ width: "100%" }}
                  showSearch
                  value={dialog.counter_bank_account_id}
                  placeholder="选择对方账户"
                  options={counterBankAccounts.map((a) => ({
                    value: a.id,
                    label: `${a.account_code} · ${a.account_name} · ${a.currency_code}`,
                  }))}
                  filterOption={(input, option) =>
                    String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())
                  }
                  onChange={(value) => setDialog({ ...dialog, counter_bank_account_id: value, error: "" })}
                />
                <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                  内部转账只会生成资产科目间的借贷，不会产生收入或费用。
                </div>
              </div>
            )}

            {(dialog.mode === "direct" || dialog.reclassify) && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>
                  {simpleLedger && !dialog.reclassify ? "这笔钱的用途分类" : "会计科目分摊（仅可选末级有效科目；合计必须等于原始金额）"}
                </div>
                {(() => {
                  const candidate=uniqueHistoricalAccount(bankHints[String(dialog.tx.id)]??[],postable);
                  return candidate&&!dialog.reclassify&&dialog.allocations.length===1&&!dialog.allocations[0].account_id
                    ? <Alert type="info" showIcon style={{marginBottom:8}} message={`历史参考：${candidate.code} ${candidate.name}`}
                        description={<Button size="small" onClick={()=>updateAllocation(0,{account_id:candidate.id})}>核对后采用</Button>}/>
                    : null;
                })()}
                {dialog.allocations.map((line, idx) => {
                  const account = postable.find((a) => a.id === line.account_id);
                  const cooperation=!!account&&["liability","equity"].includes(account.category)&&
                    businessLines.some(b=>b.code==="exhibition"&&b.id===(line.business_line_id??dialog.tx.business_line_id));
                  return (
                    <div
                      key={idx}
                      style={{
                        border: "1px solid var(--border-hairline)",
                        borderRadius: 8,
                        padding: "9px 10px",
                        marginBottom: 8,
                        background: "#ffffff",
                      }}
                    >
                      <div
                        style={{
                          display: "grid",
                          gridTemplateColumns: simpleLedger && dialog.allocations.length === 1 && !dialog.reclassify ? "1fr" : "2.2fr 1fr 1.4fr auto",
                          gap: 8,
                          alignItems: "center",
                        }}
                      >
                        <Select
                          showSearch
                          style={{ width: "100%" }}
                          value={line.account_id}
                          placeholder={simpleLedger ? "搜索用途，如差旅费、办公费" : "选择会计科目..."}
                          options={postableOptions}
                          filterOption={(input, option) =>
                            String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())
                          }
                          onChange={(value) => updateAllocation(idx, { account_id: value })}
                        />
                        {(!simpleLedger || dialog.allocations.length > 1 || dialog.reclassify) && <><Input
                          className="mono"
                          placeholder="金额"
                          value={line.amount}
                          onChange={(e) => updateAllocation(idx, { amount: e.target.value })}
                        />
                        <Input
                          placeholder="摘要（选填）"
                          value={line.memo}
                          onChange={(e) => updateAllocation(idx, { memo: e.target.value })}
                        /></>}
                        <Button
                          icon={<DeleteOutlined />}
                          disabled={dialog.allocations.length <= 1}
                          onClick={() => removeAllocation(idx)}
                        />
                      </div>
                      {account && (account.requires_party || account.requires_business_line || account.requires_project || cooperation) && (
                        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
                          <span style={{ fontSize: 12, color: "var(--text-muted)", lineHeight: "28px" }}>
                            科目 {account.code} 辅助核算：
                          </span>
                          {(account.requires_party || cooperation) && (
                            <Select
                              size="small"
                              showSearch
                              allowClear
                              style={{ minWidth: 230 }}
                              value={line.party_id}
                              placeholder={cooperation?"合作往来单位（核对必填）":"往来单位（留空按原始交易对方匹配）"}
                              options={cooperation?parties.filter(p=>p.is_active&&(p.entity_id===null||p.entity_id===dialog.tx.entity_id)).map(p=>({value:p.id,label:p.code+" · "+p.name})):partyOptions}
                              filterOption={(input, option) =>
                                String(option?.label ?? "").toLowerCase().includes(input.toLowerCase())
                              }
                              onChange={(value) => updateAllocation(idx, { party_id: value })}
                            />
                          )}
                          {account.requires_business_line && (
                            <Select
                              size="small"
                              style={{ minWidth: 170 }}
                              value={line.business_line_id}
                              placeholder="业务线（必填）"
                              options={standardBusinessLines.map((b) => ({ value: b.id, label: b.name }))}
                              onChange={(value) => updateAllocation(idx, { business_line_id: value })}
                            />
                          )}
                          {cooperation?<Select
                            size="small" showSearch optionFilterProp="label" allowClear style={{minWidth:250}}
                            placeholder="关联会务会议（核对必填）"
                            value={line.project_id?Number(line.project_id):undefined}
                            options={meetingProjects.map(p=>({value:p.id,label:p.project_no+" · "+p.name}))}
                            onChange={v=>updateAllocation(idx,{project_id:v?String(v):""})}
                          />:account.requires_project && (
                            <Input
                              size="small"
                              style={{ width: 140 }}
                              placeholder="项目 ID（必填）"
                              value={line.project_id}
                              onChange={(e) => updateAllocation(idx, { project_id: e.target.value })}
                            />
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
                <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                  <Button size="small" onClick={addAllocation}>
                    <PlusOutlined /> 新增分摊行
                  </Button>
                  {(!simpleLedger || dialog.allocations.length > 1) && <Button size="small" icon={<SwapOutlined />} onClick={autoBalanceAllocation}>
                    按差额填平
                  </Button>}
                  <span
                    className="mono"
                    style={{
                      marginLeft: "auto",
                      fontSize: 12,
                      color:
                        allocationRemainingCents !== 0n ? "var(--rose-text)" : "var(--emerald-text)",
                    }}
                  >
                    合计 {formatCents(allocationTotalCents)} / 原始 {formatAmount(dialog.tx.amount)}
                    {allocationRemainingCents !== 0n
                      ? ` · 差额 ${formatCents(allocationRemainingCents)}`
                      : " · 已平衡"}
                  </span>
                </div>
              </div>
            )}

            {simpleLedger&&dialog.mode==="direct"&&!dialog.reclassify&&(
              <div className="card" style={{padding:12}}>
                <strong>记账预览</strong>
                <p style={{color:"var(--text-muted)"}}>系统根据流水和用途生成凭证草稿，审核通过后才过账。</p>
                <div>{dialog.tx.direction === "in" ? "收到" : "支付"} {formatAmount(dialog.tx.amount)} {dialog.tx.currency_code} · {dialog.tx.counterparty_raw || "对方待核对"}</div>
                <details><summary>查看借贷分录参考</summary>
                {dialog.tx.direction==="in"&&<div>借 · {dialog.tx.bank_account_name||"银行账户"}　{formatAmount(dialog.tx.amount)} {dialog.tx.currency_code}</div>}
                {dialog.allocations.map((line,i)=>{
                  const a=postable.find(x=>x.id===line.account_id);
                  return <div key={i}>{dialog.tx.direction==="in"?"贷":"借"} · {a?a.name:"待选择用途科目"}　{line.amount} {dialog.tx.currency_code}</div>;
                })}
                {dialog.tx.direction==="out"&&<div>贷 · {dialog.tx.bank_account_name||"银行账户"}　{formatAmount(dialog.tx.amount)} {dialog.tx.currency_code}</div>}
                </details>
                {dialog.allocations.some(a=>!a.account_id)&&<Tag color="orange">请先选择用途</Tag>}
              </div>
            )}
            {showSettlementRate && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>
                  结算汇率（{dialog.tx.currency_code} → {dialogEntity?.base_currency ?? "本位币"}，用于生成凭证本位币金额）
                </div>
                <Input
                  className="mono"
                  style={{ width: 180 }}
                  value={dialog.settlement_rate}
                  onChange={(e) => setDialog({ ...dialog, settlement_rate: e.target.value })}
                />
              </div>
            )}

            <div>
              <div className="kv-label" style={{ marginBottom: 4 }}>
                核算说明（选填）
              </div>
              <Input
                placeholder="给复核人的说明..."
                value={dialog.note}
                onChange={(e) => setDialog({ ...dialog, note: e.target.value })}
              />
            </div>

            {dialog.error && <Alert type="error" showIcon message={dialog.error} />}
          </div>
        )}
      </Modal>

      <Drawer
        open={detailTx !== null}
        width={640}
        title={
          detailTx ? (
            <Space size={8} wrap>
              <span>流水详情</span>
              <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                {detailTx.source_key}
              </span>
            </Space>
          ) : (
            "流水详情"
          )
        }
        onClose={() => setDetailTx(null)}
        extra={
          detailTx &&
          detailStatus && (
            <StatusPill cls={detailStatus.cls} label={detailStatus.label} />
          )
        }
        footer={
          detailTx && (
            <Space style={{ width: "100%", justifyContent: "flex-end" }}>
              <BankHistoricalReference id={detailTx.id}/>
              {canWrite && !detailTx.archived && !detailTx.journal_entry_id && detailTx.claim_status === "unclaimed" && (
                <Button type="primary" onClick={() => openClaimDialog(detailTx, false)}>
                  选择核算方式
                </Button>
              )}
              {canWrite && !detailTx.archived && detailTx.claim_status === "claimed_suspense" && (
                <Button onClick={() => openClaimDialog(detailTx, true)}>重分类</Button>
              )}
              <Button onClick={() => setDetailTx(null)}>关闭</Button>
            </Space>
          )
        }
      >
        {detailTx && (
          <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
            {detailTx.original_headers?.length && detailTx.original_cells ? (
              <div className="card" style={{ padding: 12 }}>
                <div className="kv-label" style={{ marginBottom: 8 }}>原始银行流水行（完整原表字段，只读）</div>
                <div className="wos-table-wrap" style={{ maxHeight: 220, overflow: "auto" }}>
                  <table className="wos-table" style={{ width: "max-content", minWidth: "100%" }}>
                    <thead><tr>{detailTx.original_headers.map((header, index) => <th key={index} style={{ whiteSpace: "pre" }}>{header}</th>)}</tr></thead>
                    <tbody><tr>{detailTx.original_headers.map((_, index) => <td key={index} style={{ whiteSpace: "pre" }}>{detailTx.original_cells?.[index] ?? ""}</td>)}</tr></tbody>
                  </table>
                </div>
              </div>
            ) : null}
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="交易日期">{detailTx.tx_date}</Descriptions.Item>
              <Descriptions.Item label="所属期间">{detailTx.period_ym}</Descriptions.Item>
              <Descriptions.Item label="银行账户">
                {detailTx.bank_account_code ?? detailTx.raw_account_ref} {detailTx.bank_account_name ?? ""}
              </Descriptions.Item>
              <Descriptions.Item label="方向 / 金额">
                <span
                  className="mono"
                  style={{ color: detailTx.direction === "in" ? "var(--emerald-text)" : "var(--rose-text)" }}
                >
                  {detailTx.direction === "in" ? "+" : "-"}
                  {formatAmount(detailTx.amount)} {detailTx.currency_code}
                </span>
              </Descriptions.Item>
              <Descriptions.Item label="原始摘要（不可变）">{detailTx.raw_summary || "—"}</Descriptions.Item>
              <Descriptions.Item label="原始交易对方（不可变）">
                {detailTx.counterparty_raw || "—"}
              </Descriptions.Item>
              <Descriptions.Item label="原始账户引用（不可变）">
                <span className="mono">{detailTx.raw_account_ref || "—"}</span>
              </Descriptions.Item>
              <Descriptions.Item label="来源 / 流水号">
                <span className="mono">
                  {detailTx.source_system} · {detailTx.source_key}
                </span>
              </Descriptions.Item>
              <Descriptions.Item label="业务线 / 往来单位">
                {detailTx.business_line_id ? blMap[detailTx.business_line_id] ?? `#${detailTx.business_line_id}` : "—"}
                {" · "}
                {detailTx.party_name ?? (detailTx.party_id ? partyMap[detailTx.party_id] ?? `#${detailTx.party_id}` : "—")}
              </Descriptions.Item>
              <Descriptions.Item label="项目 ID">{detailTx.project_id ?? "—"}</Descriptions.Item>
              <Descriptions.Item label="核算方式">
                {detailTx.accounting_mode ? ACCOUNTING_MODE_LABELS[detailTx.accounting_mode] : "—"}
              </Descriptions.Item>
              <Descriptions.Item label="处理备注">{detailTx.processing_memo || "—"}</Descriptions.Item>
              <Descriptions.Item label="核算人 / 时间">
                {detailTx.claimed_by ? `用户 #${detailTx.claimed_by}` : "—"} · {formatDateTime(detailTx.claimed_at)}
              </Descriptions.Item>
              <Descriptions.Item label="凭证">
                {detailTx.journal_entry_id ? `JE #${detailTx.journal_entry_id}` : "—"}
              </Descriptions.Item>
              <Descriptions.Item label="来源批次 / 原件">
                <Space size={10} wrap>
                  {detailTx.import_batch_id && onNavigate ? (
                    <Button
                      size="small"
                      type="link"
                      style={{ padding: 0 }}
                      onClick={() => onNavigate(`/evidence/imports?batch=${detailTx.import_batch_id}`)}
                    >
                      导入批次 #{detailTx.import_batch_id}
                    </Button>
                  ) : (
                    <span>—</span>
                  )}
                  {detailTx.evidence_file_id && (
                    <a
                      href={`/api/v1/evidence/files/${detailTx.evidence_file_id}/download`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      下载归档原件
                    </a>
                  )}
                </Space>
              </Descriptions.Item>
            </Descriptions>

            {detailTx.allocations.length > 0 && (
              <div>
                <div className="kv-label" style={{ marginBottom: 6 }}>
                  核算分摊
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  {detailTx.allocations.map((a) => (
                    <div
                      key={a.id}
                      style={{
                        border: "1px solid var(--border-hairline)",
                        borderRadius: 8,
                        padding: "8px 10px",
                        fontSize: 12,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <span className="mono">
                          {a.account_code} {a.account_name}
                        </span>
                        <b className="mono">{formatAmount(a.amount)}</b>
                      </div>
                      <div className="cell-sub" style={{ marginTop: 3 }}>
                        业务线 {a.business_line_id ? blMap[a.business_line_id] ?? `#${a.business_line_id}` : "—"}
                        {" · "}项目 {a.project_id ?? "—"}
                        {" · "}往来 {a.party_name ?? (a.party_id ? partyMap[a.party_id] ?? `#${a.party_id}` : "—")}
                        {a.memo ? ` · ${a.memo}` : ""}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </Drawer>
    </div>
  );
}

function BankHistoricalReference({id}:{id:number}) {
  type Ref={voucher_id:number;period:string;voucher_no:string;status:string;
    voucher_lines:{subject_code:string;subject_name:string;memo:string;debit:string;credit:string}[];
    counterpart_lines:{subject_code:string;subject_name:string;debit:string;credit:string}[]};
  const [open,setOpen]=useState(false);
  const [data,setData]=useState<{status:string;references:Ref[]}>();
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  useEffect(()=>{
    if(!open)return;
    let active=true;setData(undefined);setError("");setLoading(true);
    apiFetch<{status:string;references:Ref[]}>("/api/v1/ledger/historical/bank/"+id+"/voucher-references")
      .then(r=>{if(active)setData(r)}).catch(e=>{if(active)setError(String(e))})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[open,id]);
  return <><Button type="link" size="small" onClick={()=>setOpen(true)}>核对历史科目</Button>
    <Modal width={900} open={open} title="银行流水历史凭证" footer={null} onCancel={()=>setOpen(false)}>
      {error&&<Alert type="error" message={error}/>}
      <p>{data?.status} · 候选凭证需核对银行账户、方向和金额</p>
      <Table size="small" loading={loading} rowKey={r=>r.voucher_id+"-"+r.voucher_no} pagination={false}
        dataSource={data?.references??[]} columns={[{title:"期间",dataIndex:"period"},
          {title:"凭证号",dataIndex:"voucher_no"},{title:"状态",dataIndex:"status"},
          {title:"对方科目候选",render:(_,r)=>r.counterpart_lines.map(l=>l.subject_code+" "+l.subject_name).join("、")||"待核实"}]}
        expandable={{expandedRowRender:r=><Table size="small" rowKey={(_,i)=>String(i)} pagination={false}
          dataSource={r.voucher_lines} columns={[{title:"科目",render:(_,l)=>l.subject_code+" "+l.subject_name},
            {title:"摘要",dataIndex:"memo"},{title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"}]}/>}}/>
    </Modal></>;
}
