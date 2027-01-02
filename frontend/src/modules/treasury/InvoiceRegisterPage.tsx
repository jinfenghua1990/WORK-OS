import type { ColumnType } from "antd/es/table";
import { InvoiceOrders } from "../coffee/SalesBilling";
import { LemonInvoiceSync } from "./LemonInvoiceSync";
import { useLocation } from "react-router-dom";
import {eligibleInvoiceIds,selectedRows,invoiceTotals} from "./invoiceSelection";
import {AccountChoice} from "./AccountChoice";
import { RegisterColumnSettings } from "./RegisterColumnSettings";
import { queueRequest } from "../../app/InvoiceTasks";
import { FileDropZone } from "../../shared/components/FileUpload";
import { SplitDetailLayout } from "../../shared/components/SplitDetailLayout";
import { useTabActive } from "../../shared/components/TabActivity";
import { FilterPresetsBar } from "../../shared/components/FilterPresetsBar";
import { Alert, Button, Input, Modal, Select, Space, Spin, Table, Tag, Tooltip } from "antd";
import { InfoCircleOutlined } from "@ant-design/icons";
import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { COFFEE_INVOICE_LINKS_CHANGED, notifyIfSessionExpired } from "../../shared/api/client";
import { l1Api, type BusinessLineItem, type EntityItem, type UserProfile } from "../../shared/api/l1";
import { l2Api, type AccountItem } from "../../shared/api/l2";
import { l3Api, type InvoiceDTO, type InvoiceRegisterDTO, type InvoiceImportPreview, type InvoiceImportBatch, type InvoiceImportRecord, type InvoicePreviewDTO } from "../../shared/api/l3";
import { useLockedTableHeight } from "../../shared/hooks/useLockedTableHeight";
import { useRowArrowNav } from "../../shared/hooks/useRowArrowNav";
import { InvoicePreview } from "./InvoicePreview";
import { InvoiceProcessingPanel } from "./InvoiceProcessingPanel";
import { CoffeeInvoiceOrderLinks } from "./CoffeeInvoiceOrderLinks";
import { BulkInvoiceOrderRelease } from "./BulkInvoiceOrderRelease";
import { buildQuickInvoiceUrl, copyAndOpenLemonRedRush } from "../../shared/utils/quickInvoice";
import { downloadCsv } from "../../shared/utils/csv";
import { formatCents, toCents } from "../../shared/utils/money";

type Props = {
  direction: "input" | "output";
  currentUser: UserProfile;
  onNotify: (message: string) => void;
  onNavigate: (path: string) => void;
  showRedRushAction?: boolean;
  /** 嵌入业务项目入口时固定展示该业务线的发票（如会务项目取得发票）。 */
  businessLineCode?: "exhibition" | "coffee" | "alsvid" | "shared";
};
type ImportEntry = { key:string; name:string; preview?:InvoiceImportPreview; error?:string; loading?:boolean; posted?:boolean };

const financeReadRoles = ["owner","finance_approver","finance_clerk","auditor","viewer"];
type AdjustableColumn = "ownership" | "claim" | "business" | "account";
const defaultInvoiceWidths: Record<AdjustableColumn,number> = {ownership:165,claim:220,business:180,account:236};
function ResizeInvoiceHeading({label,width,onWidth,onMove}:{label:string;width:number;onWidth:(width:number)=>void;onMove:(from:string)=>void}) {
  const drag=useRef<{x:number;width:number}|null>(null);
  function start(e:ReactPointerEvent<HTMLSpanElement>){
    e.preventDefault();e.stopPropagation();
    drag.current={x:e.clientX,width};
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  return <span style={{display:"block",position:"relative"}}
    onDragOver={e=>{if(e.dataTransfer.types.includes("application/x-workos-column")){e.preventDefault();e.currentTarget.style.boxShadow="inset 3px 0 #4169ef"}}}
    onDragLeave={e=>{e.currentTarget.style.boxShadow=""}}
    onDrop={e=>{e.preventDefault();e.currentTarget.style.boxShadow="";onMove(e.dataTransfer.getData("application/x-workos-column"))}}>
    <span draggable title="拖动表头调整位置，拖动右侧边线调整列宽" style={{display:"block",cursor:"grab",overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}
      onDragStart={e=>{e.dataTransfer.effectAllowed="move";e.dataTransfer.setData("application/x-workos-column",label)}}>{label}</span>
    <span role="separator" aria-label={label+"列宽"} aria-orientation="vertical" tabIndex={0}
      style={{position:"absolute",right:0,top:-6,bottom:-6,width:10,cursor:"col-resize",touchAction:"none",borderRight:"2px solid var(--border-hairline)"}}
      onPointerDown={start} onClick={e=>e.stopPropagation()}
      onPointerMove={e=>{if(drag.current)onWidth(Math.max(85,Math.min(700,drag.current.width+e.clientX-drag.current.x)))}}
      onPointerUp={()=>{drag.current=null}} onPointerCancel={()=>{drag.current=null}}
      onKeyDown={e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();onWidth(Math.max(85,Math.min(700,width+(e.key==="ArrowLeft"?-10:10))))}}}
    />
  </span>;
}
const writeRoles = ["owner","finance_approver","finance_clerk"];
const empty: InvoiceRegisterDTO = {items:[],total:0,scope_total:0,unassigned:0,page:1,page_size:50};
const RATE_COLORS: Record<string,string> = {"13":"blue","9":"cyan","6":"purple","3":"orange","1":"gold","0":"default"};
const RAW_INVOICE_COLUMNS = [
  ["序号","序号"],["发票代码","发票代码"],["发票号码","发票号码"],["开票日期","开票日期"],
  ["金额","金额"],["税额","税额"],["价税合计","价税合计"],["备注","备注"],
  ["数电发票号码","数电发票号码"],["销方识别号","销方识别号"],["销方名称","销方名称"],
  ["购方识别号","购方识别号"],["购买方名称","购买方名称"],["税收分类编码","税收分类编码"],
  ["特定业务类型","特定业务类型"],["货物或应税劳务名称","货物或应税劳务名称"],["规格型号","规格型号"],
  ["单位","单位"],["数量","数量"],["单价","单价"],["税率","税率"],["发票来源","发票来源"],
  ["发票状态","发票状态"],["是否正数发票","是否正数发票"],["发票风险等级","发票风险等级"],
  ["开票人","开票人"],["明细金额","明细金额"],["明细税额","明细税额"],["明细价税合计","明细价税合计"],
] as const;
const defaultColumns = (input:boolean) => [
  "数电发票号码","开票日期",input?"销方名称":"购买方名称",input?"购买方名称":"销方名称",
  "货物或应税劳务名称","税率","金额","税额","价税合计",input?"销方识别号":"购方识别号","税收分类编码",
];
const validColumns = (values:unknown[]) => [...new Set(values.filter((v):v is string=>
  typeof v==="string" && RAW_INVOICE_COLUMNS.some(([key])=>key===v)))];
const rawText=(r:InvoiceDTO,key:string)=>{
  const text=String(r.raw_invoice_fields?.[key]??"").trim();
  return text && !["-","--","—","——","/"].includes(text)?text:"";
};
const rateText=(value:string)=>{
  const n=Number(value);
  if(!value.trim()||!Number.isFinite(n)) return value;
  return n<=1?`${Number((n*100).toFixed(4))}%`:`${n}%`;
};

export function InvoiceRegisterPage({direction,currentUser,onNotify,onNavigate,showRedRushAction=false,businessLineCode}: Props) {
  const tabActive = useTabActive();
  const widthKey="wos.invoice.column-widths."+direction;
  const [columnWidths,setColumnWidths]=useState<Record<string,number>>(()=>{
    try{
      const saved=JSON.parse(localStorage.getItem(widthKey)??"{}");
      return {...defaultInvoiceWidths,...Object.fromEntries(Object.entries(saved).filter(([,v])=>typeof v==="number"&&v>=85&&v<=700))} as Record<string,number>;
    }catch{return defaultInvoiceWidths}
  });
  useEffect(()=>{try{localStorage.setItem(widthKey,JSON.stringify(columnWidths))}catch{/* storage unavailable */}},[widthKey,columnWidths]);
  const orderKey=widthKey+".order";
  const [columnOrder,setColumnOrder]=useState<string[]>(()=>{
    try{const v=JSON.parse(localStorage.getItem(orderKey)??"[]");return Array.isArray(v)?v.filter(x=>typeof x==="string"):[]}catch{return []}
  });
  useEffect(()=>{try{localStorage.setItem(orderKey,JSON.stringify(columnOrder))}catch{}},[orderKey,columnOrder]);
  function arrange(columns:ColumnType<InvoiceDTO>[]):ColumnType<InvoiceDTO>[]{
    const rank=(c:ColumnType<InvoiceDTO>)=>{const i=columnOrder.indexOf(String(c.title));return i<0?columnOrder.length:i};
    const ordered=columns.sort((a,b)=>rank(a)-rank(b));
    const labels=ordered.map(c=>String(c.title));
    return ordered.map(c=>{
      const label=String(c.title), key=String(c.key??label), width=columnWidths[key]??Number(c.width??155);
      return {...c,key,width,title:<ResizeInvoiceHeading label={label} width={width}
        onWidth={v=>setColumnWidths(prev=>({...prev,[key]:v}))}
        onMove={from=>{
          if(!labels.includes(from)||from===label)return;
          const next=labels.filter(x=>x!==from);
          next.splice(labels.indexOf(label),0,from);
          setColumnOrder(next);
        }}/>};
    });
  }
  const title = direction === "input" ? "取得发票" : "开具发票";
  const isFinanceRead = currentUser.roles.some(r=>financeReadRoles.includes(r));
  const canRead = isFinanceRead || (!!businessLineCode && currentUser.roles.includes("ops_clerk"));
  const canWrite = currentUser.roles.some(r=>writeRoles.includes(r));
  const [entities,setEntities] = useState<EntityItem[]>([]);
  const [lines,setLines] = useState<BusinessLineItem[]>([]);
  const [accounts,setAccounts] = useState<AccountItem[]>([]);
  const [subjectState,setSubjectState]=useState<string>();
  const [showSubject,setShowSubject]=useState(()=>localStorage.getItem(widthKey+".subject")!=="hide");
  const lookup = useLocation().state?.bankLookup;
  const initialKeyword = typeof lookup?.keyword === "string" ? lookup.keyword : "";
  const previousLookup = useRef<string | null>(lookup ? JSON.stringify(lookup) : null);
  const [entityId,setEntityId] = useState<number | undefined>(typeof lookup?.entityId === "number" ? lookup.entityId : undefined);
  const [year,setYear] = useState<number>();
  const [month,setMonth] = useState<number>();
  const [assignment,setAssignment] = useState("all");
  const [keyword,setKeyword] = useState<string>(initialKeyword);
  const [search,setSearch] = useState<string>(initialKeyword);
  const [page,setPage] = useState(1);
  const [pageSize,setPageSize] = useState(20);
  // 用户手动选过每页条数后不再自动改写；否则按屏幕可用高度自适应。
  const [sizePinned,setSizePinned] = useState(false);
  const [autoRows,setAutoRows] = useState(20);
  const { wrapRef, tableWrapRef, modH } = useLockedTableHeight();
  const [tableMaxH, setTableMaxH] = useState(560);
  const [data,setData] = useState<InvoiceRegisterDTO>(empty);
  const [reload,setReload] = useState(0);
  const [coffeeLinksVersion,setCoffeeLinksVersion] = useState(0);
  const lastListScope = useRef("");
  const [loading,setLoading] = useState(true);
  const [failure,setFailure] = useState("");
  const [expanded,setExpanded]=useState(false);
  const [fullScreen,setFullScreen]=useState(false);
  const deskGuard=useRef({busy:false,dirty:false});
  function guardLeaveDesk(action: () => void){
    if(deskGuard.current.busy)return;
    if(!deskGuard.current.dirty){action();return;}
    Modal.confirm({
      title:"确认离开当前发票",
      content:"当前有未保存的选择或预览，确定离开这张发票？",
      okText:"确认离开",
      cancelText:"继续编辑",
      onOk:()=>action(),
    });
  }
  const [face,setFace] = useState<{row:InvoiceDTO;data:InvoicePreviewDTO|null;loading:boolean;error:string}|null>(null);
  const [traceInvoice,setTraceInvoice] = useState<InvoiceDTO | null>(null);
  const splitRow=face?.row??null;
  const [uploading,setUploading] = useState(false);
  const [uploadOpen,setUploadOpen] = useState(false);
  const [uploadEntity,setUploadEntity] = useState<number>();
  const [importEntries,setImportEntries] = useState<ImportEntry[]>([]);
  const [selectedImport,setSelectedImport] = useState<string>();
  const [importProgress,setImportProgress] = useState("");
  const importLock = useRef(false);
  const [batches,setBatches]=useState<InvoiceImportBatch[]>([]);
  const [historyOpen,setHistoryOpen]=useState(false);
  const [selectedIds,storeSelectedIds]=useState<number[]>([]);
  const [priorRows,setPriorRows]=useState<InvoiceDTO[]>([]);
  const selectedInvoices=selectedRows(selectedIds,priorRows,data.items);
  const historicalSelectedCount=selectedInvoices.filter(row=>row.archive_readonly).length;
  const [releaseInvoices,setReleaseInvoices]=useState<InvoiceDTO[]|null>(null);
  const editableIds=eligibleInvoiceIds(selectedIds,[],selectedInvoices);
  const assignableIds=selectedInvoices.map(r=>r.id);
  const labelOnlyCount=selectedInvoices.filter(r=>r.tax_status==="void"||r.journal_entry_id).length;
  function setSelectedIds(ids:number[]){
    if(ids.length>500){onNotify("每次最多选择 500 张发票，请先减少勾选");return;}
    setPriorRows(selectedRows(ids,priorRows,data.items));
    storeSelectedIds(ids);
  }
  const [batchLineId,setBatchLineId]=useState<number>();
  const [batchClear,setBatchClear]=useState(false);
  const [batchOpen,setBatchOpen]=useState(false);
  const [batchBusy,setBatchBusy]=useState(false);
  const [batchError,setBatchError]=useState("");
  const [batchResult,setBatchResult]=useState<{updated:number;skipped:{id:number;invoice_no:string;reason:string}[]}|null>(null);
  const defaults=defaultColumns(direction==="input");
  const legacyKey=`workos.invoice-register.columns.${direction}`;
  const rawColumnStorageKey=legacyKey+".original-v2";
  const [rawColumns,setRawColumns]=useState<string[]>(()=>{
    try{
      const saved=JSON.parse(localStorage.getItem(rawColumnStorageKey)??"null");
      if(Array.isArray(saved))return validColumns(saved);
      const old=JSON.parse(localStorage.getItem(legacyKey)??"null");
      const extras=Array.isArray(old)?validColumns(old).filter(k=>
        !["发票号码","明细金额","明细税额","明细价税合计","是否正数发票"].includes(k)):[];
      return validColumns([...defaults,...extras]);
    }catch{return defaults}
  });
  useEffect(()=>{
    try{localStorage.setItem(rawColumnStorageKey,JSON.stringify(rawColumns))}catch{/* browser storage may be disabled */}
  },[rawColumnStorageKey,rawColumns]);

  const activeLines=lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code));
  const scopedLine=businessLineCode?activeLines.find(l=>l.code===businessLineCode):undefined;
  const scopedLineId=scopedLine?.id;
  const [linesReady,setLinesReady]=useState(false);
  useEffect(()=>{
    if(scopedLineId&&!batchClear)setBatchLineId(prev=>prev??scopedLineId);
  },[scopedLineId,batchClear]);

  const [ownerRevision,setOwnerRevision]=useState(0);
  const [savingRow,setSavingRow]=useState<number>();
  async function confirmClearInvoice(): Promise<boolean> {
    if (deskGuard.current.busy) return false;
    if (deskGuard.current.dirty) {
      const ok = await new Promise<boolean>((resolve) => {
        Modal.confirm({
          title: "确认离开当前发票",
          content: "当前有未保存的选择或预览，确定离开这张发票？",
          okText: "确认离开",
          cancelText: "继续编辑",
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        });
      });
      if (!ok) return false;
    }
    deskGuard.current = { busy: false, dirty: false };
    setFullScreen(false);
    setExpanded(false);
    setFace(null);
    return true;
  }
  async function quickOwner(row:InvoiceDTO,value:number){
    if(batchBusy||savingRow||!canWrite||(!row.legacy_only&&row.business_line_id===value))return;
    if(face&&(deskGuard.current.busy||deskGuard.current.dirty)&&!(await confirmClearInvoice()))return;
    setSavingRow(row.id);
    try{
      await l3Api.updateInvoiceBusinessLine(row.id,value);
      setOwnerRevision(n=>n+1);
      setData(prev=>({...prev,items:prev.items.map(r=>r.id===row.id?{...r,business_line_id:value,allocation_status:"assigned",legacy_only:false}:r)}));
      setReload(n=>n+1);
      if(row.original_lines?.length&&!row.original_lines.includes(value))onNotify("红票已按你的选择保存，与原蓝票归属不同");
    }catch(e){onNotify(e instanceof Error?e.message:"保存归属失败")}
    finally{setSavingRow(undefined)}
  }
  async function submitBatch(){
    if(!canWrite||batchBusy||savingRow||selectedIds.length===0)return;
    if(face&&(deskGuard.current.busy||deskGuard.current.dirty)&&!(await confirmClearInvoice()))return;
    if(!batchClear&&!batchLineId){
      setBatchError("请选择要批量设置的归属业务线，或改用「批量清除归属」");
      return;
    }
    setBatchBusy(true);setBatchError("");
    try{
      const targetIds=assignableIds;
      if(targetIds.length===0)return;
      const result=await l3Api.batchUpdateInvoiceBusinessLine(targetIds,batchClear?null:(batchLineId??null));
      setOwnerRevision(n=>n+1);
      setBatchResult({updated:result.updated_count,skipped:result.skipped});
      onNotify(`批量归属完成：成功 ${result.updated_count} 张${result.skipped.length?`，跳过 ${result.skipped.length} 张`:""}`);
      setBatchOpen(false);setSelectedIds([]);setBatchLineId(scopedLineId);setBatchClear(false);
      setReload(n=>n+1);
    }catch(e){
      setBatchError(e instanceof Error?e.message:"批量调整归属失败");
    }finally{
      setBatchBusy(false);
    }
  }

  function selectPageRows(){
    const pageIds=data.items.map(r=>r.id);
    setSelectedIds(Array.from(new Set([...selectedIds,...pageIds])));
  }

  async function history(){
    try{setBatches(await l3Api.invoiceImportBatches(direction));setHistoryOpen(true)}
    catch(e){onNotify(e instanceof Error?e.message:"读取批次失败")}
  }
  async function reopen(id:number){
    try{
      const preview=await l3Api.invoiceImportBatch(id);
      const key=String(preview.batch_id);
      setImportEntries([{key,name:preview.filename,preview,posted:preview.status==="posted"}]);
      setSelectedImport(key);setUploadEntity(preview.entity_id);setHistoryOpen(false);setUploadOpen(true);
    }catch(e){onNotify(e instanceof Error?e.message:"读取批次失败")}
  }
  const updateImport=(key:string,patch:Partial<ImportEntry>)=>setImportEntries(old=>old.map(e=>e.key===key?{...e,...patch}:e));
  const canConfirm=(e:ImportEntry)=>!!e.preview && !e.posted && e.preview.status==="validated" && !e.preview.errors.length;
  const [sending,setSending]=useState(false);
  const [exportingCsv,setExportingCsv]=useState(false);
  async function exportAllFilteredCsv(){
    if(exportingCsv||loading||data.total===0)return;
    setExportingCsv(true);
    try{
      const MAX_EXPORT=5000;
      const rows:InvoiceDTO[]=[];
      const seen=new Set<number>();
      if(page===1&&data.items.length>=data.total){
        rows.push(...data.items);
      }else{
        const targetTotal=Math.min(data.total,MAX_EXPORT);
        const totalPages=Math.ceil(targetTotal/100);
        for(let p=1;p<=totalPages;p++){
          const res=await l3Api.invoiceRegister(direction,{
            entity_id:entityId,business_line_id:scopedLineId,year,month,
            subject_state:subjectState,assignment,search,page:p,page_size:100,
          });
          for(const item of res.items){
            if(!seen.has(item.id)){seen.add(item.id);rows.push(item);}
          }
          if(res.items.length<100||rows.length>=MAX_EXPORT)break;
        }
      }
      const label=direction==="input"?"取得发票":"开具发票";
      const blName=(id:number|null)=>lines.find(l=>l.id===id)?.name??"";
      const entName=(id:number)=>entities.find(e=>e.id===id)?.name??`#${id}`;
      downloadCsv(
        `${label}-全部筛选(${rows.length}张)-${year??"全部"}.csv`,
        ["经营主体","发票号码","发票代码","票种","红字","开票日期","期间","往来单位","币种","未税金额","税额","价税合计","认证状态","所属业务线","会计科目","关联凭证号","备注"],
        rows.map(r=>[
          entName(r.entity_id),r.invoice_no,r.invoice_code,r.invoice_type,
          r.is_red?"红字":"蓝字",r.issue_date,r.period_ym,r.counterparty_name,r.currency_code,
          formatCents(toCents(r.amount_excl_tax),{grouped:false}),
          formatCents(toCents(r.tax_amount),{grouped:false}),
          formatCents(toCents(r.total_amount),{grouped:false}),
          r.tax_status,blName(r.business_line_id),
          r.accounting_account_code?`${r.accounting_account_code} ${r.accounting_account_name??""}`.trim():"",
          r.journal_entry_no??"",r.remark,
        ]),
      );
      if(data.total>MAX_EXPORT)onNotify(`已导出前 ${MAX_EXPORT} 张发票，请按年份或主体缩小范围后分批导出`);
    }catch(e){
      onNotify(e instanceof Error?e.message:"导出发票失败");
    }finally{
      setExportingCsv(false);
    }
  }
  useEffect(()=>{
    const refresh=()=>setReload(n=>n+1);
    window.addEventListener("invoice:finished",refresh);
    return ()=>window.removeEventListener("invoice:finished",refresh);
  },[]);
  useEffect(()=>{
    if(direction!=="input")return;
    const refresh=()=>setCoffeeLinksVersion(n=>n+1);
    window.addEventListener(COFFEE_INVOICE_LINKS_CHANGED,refresh);
    return ()=>window.removeEventListener(COFFEE_INVOICE_LINKS_CHANGED,refresh);
  },[direction]);
  async function addImports(files:File[]){
    if(!uploadEntity||!canWrite||sending)return;
    const data=new FormData();
    data.append("entity_id",String(uploadEntity));
    files.forEach(f=>data.append("files",f));
    window.dispatchEvent(new Event('invoice:start'));setSending(true);setUploadOpen(false);onNotify("正在传送，可切换模块。收到接收提示后可关闭页签");
    try{
      const res=await queueRequest(direction,{method:"POST",body:data});
      notifyIfSessionExpired(res.status,"/api/v1/treasury/invoice-queue/"+direction);
      if(!res.ok){const body=await res.json().catch(()=>({}));throw Error(typeof body.message==="string"?body.message:`接收失败 (${res.status})`);}
      onNotify("后台已接收 "+files.length+" 份文件，可以关闭页签");
      window.dispatchEvent(new Event('invoice:refresh'));
    }catch(err){onNotify("文件接收未确认，请查看后台任务："+(err instanceof Error?err.message:"网络异常"))}
    finally{setSending(false);window.dispatchEvent(new Event('invoice:end'))}
  }
  async function commitImports(){
    if(!canWrite||importLock.current)return;
    const pending=importEntries.filter(canConfirm);
    if(!pending.length)return;
    importLock.current=true;setUploading(true);
    let created=0,duplicates=0,failed=0;
    try{
      for(const [index,e] of pending.entries()){
        setImportProgress(`正在确认登记 ${index+1}/${pending.length} · ${e.name}`);
        try{
          const result=await l3Api.confirmInvoiceImport(e.preview!.batch_id);
          created+=result.created;duplicates+=result.duplicates;
          updateImport(e.key,{posted:true,error:undefined});
        }catch(err){failed++;updateImport(e.key,{error:err instanceof Error?err.message:"确认失败"})}
      }
      onNotify(`登记 ${created} 张，跳过重复 ${duplicates} 张，失败 ${failed} 批`);
      setReload(n=>n+1);
    }finally{importLock.current=false;setUploading(false);setImportProgress("")}
  }

  const [focusRequest,setFocusRequest]=useState(0);
  function selectInvoice(row:InvoiceDTO, enlarge=false){
    const finish=()=>{
      setFocusRequest(n=>n+1);
      if(enlarge)setExpanded(true);
    };
    if(splitRow?.id!==row.id){
      guardLeaveDesk(()=>{
        deskGuard.current={busy:false,dirty:false};
        setFace({row,data:null,loading:true,error:""});
        finish();
      });
      return;
    }
    finish();
  }
  function closeDesk(){
    if(fullScreen){setFullScreen(false);return}
    if(expanded){setExpanded(false);return}
    clearInvoice();
  }
  function clearInvoice(onCleared?: () => void){
    guardLeaveDesk(()=>{
      deskGuard.current={busy:false,dirty:false};
      setFullScreen(false);
      setExpanded(false);
      setFace(null);
      onCleared?.();
    });
  }

  // A bank-to-invoice lookup can target an already open tab. Apply that new
  // navigation request without remounting the register on ordinary tab clicks.
  useEffect(() => {
    const next = lookup ? JSON.stringify(lookup) : null;
    if (next === previousLookup.current) return;
    previousLookup.current = next;
    if (!lookup) return;
    clearInvoice(() => {
      const nextKeyword = typeof lookup.keyword === "string" ? lookup.keyword : "";
      if (typeof lookup.entityId === "number") setEntityId(lookup.entityId);
      setKeyword(nextKeyword);
      setSearch(nextKeyword);
      setPage(1);
    });
  }, [lookup?.entityId, lookup?.keyword]);
  const selectedInvoiceId=splitRow?.id;
  useEffect(()=>{
    if(!selectedInvoiceId)return;
    let active=true;
    const timer=window.setTimeout(()=>{
      l3Api.invoiceFacePreview(selectedInvoiceId).then(data=>{
        if(active)setFace(f=>f?.row.id===selectedInvoiceId?{...f,data,loading:false}:f);
      }).catch(e=>{
        if(active)setFace(f=>f?.row.id===selectedInvoiceId?{...f,error:e instanceof Error?e.message:"无法读取票面",loading:false}:f);
      });
    },130);
    return ()=>{active=false;clearTimeout(timer)};
  },[selectedInvoiceId]);
  useEffect(()=>{
    if(!expanded)return;
    const old=document.body.style.overflow;
    document.body.style.overflow="hidden";
    return ()=>{document.body.style.overflow=old};
  },[expanded]);
  useEffect(()=>{
    const onQueueFinished=()=>setReload(n=>n+1);
    window.addEventListener("invoice:finished",onQueueFinished);
    return ()=>window.removeEventListener("invoice:finished",onQueueFinished);
  },[]);

  useEffect(()=>{
    if (!canRead) return;
    let active=true;
    Promise.all([l1Api.entities(),l1Api.businessLines(),l2Api.accounts()]).then(([e,b,a])=>{
      if(active){setEntities(e);setLines(b);setAccounts(a)}
    }).catch(e=>{if(active)onNotify(e instanceof Error?e.message:"档案读取失败")}).finally(()=>{if(active)setLinesReady(true)});
    return ()=>{active=false};
  },[canRead,onNotify,reload]);

  const accountOptions=useMemo(()=>{
    const parents=new Set(accounts.map(a=>a.parent_code).filter(Boolean));
    const activeLeaves=accounts.filter(a=>a.is_active&&!parents.has(a.code)&&
      (direction==="output"?a.category==="revenue":(["asset","expense","cost"].includes(a.category)&&!/^100[12]/.test(a.code))));
    const priority=(code:string)=>
      direction==="output"
        ? (code==="5001"||code==="5051"||code.startsWith("5301")?0:1)
        : (code==="1405"||code==="1411"||code==="1601"||code==="5401"||code.startsWith("5601")||code.startsWith("5602")||code.startsWith("5603")?0:1);
    return [...activeLeaves]
      .sort((x,y)=>priority(x.code)-priority(y.code)||x.code.localeCompare(y.code))
      .map(a=>({value:a.id,code:a.code,label:`${a.code} ${a.name}`}));
  },[accounts,direction]);

  useEffect(()=>{
    if(!canRead){setLoading(false);return;}
    if(businessLineCode&&!scopedLineId){setLoading(!linesReady);return;}
    let active=true;
    const scope=JSON.stringify([direction,entityId,scopedLineId,year,month,subjectState,assignment,search,page,pageSize]);
    setLoading(true);setFailure("");
    if(lastListScope.current!==scope)setData(empty);
    lastListScope.current=scope;
    l3Api.invoiceRegister(direction,{entity_id:entityId,business_line_id:scopedLineId,year,month,subject_state:subjectState,assignment,search,page,page_size:pageSize})
      .then(result=>{if(active)setData(result)})
      .catch(e=>{if(active)setFailure(e instanceof Error?e.message:"发票加载失败")})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[canRead,direction,entityId,scopedLineId,businessLineCode,linesReady,year,month,subjectState,assignment,search,page,pageSize,reload,coffeeLinksVersion]);
  // A selection made under one filter must not silently survive a different scope.
  useEffect(()=>{setSelectedIds([])},[direction,entityId,year,month,subjectState,assignment,search]);
  // 按屏幕剩余高度设置每页行数；表格按实际列宽显示，列多时使用横向滚动条。
  // Measure the stable page container rather than the loading table.
  useEffect(()=>{
    if(!tabActive)return;
    const measure=()=>{
      const top=wrapRef.current?.getBoundingClientRect().top??100;
      setAutoRows(Math.max(5,Math.min(100,Math.floor((window.innerHeight-top-180)/39))));
    };
    measure();
    window.addEventListener("resize",measure);
    return ()=>window.removeEventListener("resize",measure);
  },[wrapRef,tabActive]);
  useEffect(()=>{
    if(sizePinned||selectedInvoiceId||autoRows===pageSize)return;
    setPageSize(autoRows);
    setPage(1);
  },[autoRows,sizePinned,!!selectedInvoiceId]);

  const entityName=(id:number)=>entities.find(e=>e.id===id)?.name??`主体 #${id}`;
  const entityTaxId=(id:number)=>entities.find(e=>e.id===id)?.tax_id??"";
  const businessName=(id:number|null)=>id===null?"—":lines.find(b=>b.id===id)?.name??`业务 #${id}`;
  const isOffsetRow=(r:InvoiceDTO)=>r.red_offset_status==="full"||(r.red_offset_status==="red"&&!!r.original_invoice_id);
  const ownership=(r:InvoiceDTO)=>{
    if(r.allocation_status==="invalid")return <Tag color="red">归属异常待核对</Tag>;
    if(r.legacy_only)return <Tag color="orange">旧归属待确认</Tag>;
    if(r.allocation_status==="partial")return <Tag color="orange">部分归属</Tag>;
    if((r.allocation_count??0)>1)return <Tag color="blue">拆分归属</Tag>;
    if(r.allocation_status==="unassigned"||r.business_line_id===null)return <Tag color="red">未归属</Tag>;
    return <Tag color="green">已归属</Tag>;
  };

  const pageSizeOptions = useMemo(
    ()=>Array.from(new Set([autoRows,20,50,100])).sort((a,b)=>a-b).map(String),
    [autoRows],
  );
  const rawColLabel = (key: string) => RAW_INVOICE_COLUMNS.find(([k]) => k === key)?.[1] ?? key;
  const originalValue=(r:InvoiceDTO,key:string)=>{
    const raw=rawText(r,key);
    if(raw)return raw;
    const input=direction==="input";
    switch(key){
      case "数电发票号码":return rawColumns.includes("发票号码")&&rawText(r,"发票号码")?"":rawText(r,"发票号码")||r.invoice_no;
      case "发票号码":return rawColumns.includes("数电发票号码")?"":r.invoice_no;
      case "开票日期":return r.issue_date;
      case "销方名称":return rawText(r,"销售方名称")||(input?r.counterparty_name:entityName(r.entity_id));
      case "购买方名称":return rawText(r,"购方名称")||(input?entityName(r.entity_id):r.counterparty_name);
      case "销方识别号":return input?(r.counterparty_tax_id||""):entityTaxId(r.entity_id);
      case "购方识别号":return input?entityTaxId(r.entity_id):(r.counterparty_tax_id||"");
      case "货物或应税劳务名称":return rawText(r,"项目名称")||r.lines.map(l=>l.item_name).filter(Boolean).join(" / ");
      case "金额":return r.amount_excl_tax;
      case "税额":return r.tax_amount;
      case "价税合计":return r.total_amount;
      case "备注":return r.remark;
      default:return "";
    }
  };
  const extraInvoiceColumns = rawColumns.map(key=>{
    const money=["金额","税额","价税合计"].includes(key);
    const width=money?110:key==="开票日期"?108:key==="税率"?100:key==="货物或应税劳务名称"?240:key.endsWith("名称")?210:180;
    return {
      title:rawColLabel(key),key:"raw-"+key,width,align:money?"right" as const:"left" as const,
      ellipsis:{showTitle:false},
      render:(_:unknown,r:InvoiceDTO)=>{
        if(key==="税率"){
          const raw=rawText(r,key);
          const rates=[...new Set((raw?raw.split(" / "):r.lines.map(l=>l.tax_rate)).filter(Boolean).map(rateText))];
          return rates.length?<Tooltip title={rates.join(" / ")}><span>{rates.map(v=>
            <Tag key={v} color={RATE_COLORS[v.replace("%","")]??"default"}>{v}</Tag>)}</span></Tooltip>:"—";
        }
        const value=originalValue(r,key)||"—";
        return <Tooltip title={value}><span className={isOffsetRow(r)?"wos-strike":undefined}
          style={{display:"block",maxWidth:width-16,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{value}</span></Tooltip>;
      },
    };
  });

  useEffect(() => {
    if (!tabActive) return;
    const calc = () => {
      const top = tableWrapRef.current?.getBoundingClientRect().top ?? 220;
      setTableMaxH(Math.max(232, Math.floor(window.innerHeight - top - 116)));
    };
    calc();
    const timer = window.setTimeout(calc, 80);
    window.addEventListener("resize", calc);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("resize", calc);
    };
  }, [tableWrapRef, selectedIds.length, loading, tabActive]);

  useRowArrowNav(data.items,splitRow,r=>selectInvoice(r),expanded||uploadOpen||historyOpen||batchOpen);
  if(!canRead) return <Alert type="warning" showIcon message="当前账号无权读取完整财务发票清单" description="后续业务负责人通过本项目财务单据入口查看自己的分配记录。"/>;
  return <div ref={wrapRef} className="wos-locked-page" style={{minHeight:modH,overflow:"visible"}}>
    <div className="wos-page-header">
      <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
        <h1 className="wos-page-title" style={{margin:0}}>{title}</h1>
        {businessLineCode==="exhibition"&&<Tag color="blue" style={{marginInlineEnd:0}}>会务项目</Tag>}
        {!loading&&!failure&&<Space size={4} wrap>
          <Tag color="blue" style={{marginInlineEnd:0}}>共 {data.scope_total}</Tag>
          <Tag color={data.unassigned?"red":"green"} style={{marginInlineEnd:0}}>未 {data.unassigned}</Tag>
          <Tag color="green" style={{marginInlineEnd:0}}>已 {data.scope_total-data.unassigned}</Tag>
          {canWrite&&<Tag color={selectedIds.length?"blue":"default"} style={{marginInlineEnd:0}}>选 {selectedIds.length}{assignableIds.length!==selectedIds.length?"（可归属 "+assignableIds.length+"）":""}</Tag>}
        </Space>}
      </div>
      <div className="wos-header-actions">
        <Button onClick={()=>{localStorage.setItem(widthKey+".subject",showSubject?"hide":"show");setShowSubject(!showSubject)}}>{showSubject?"隐藏":"显示"}科目</Button>
        <RegisterColumnSettings columns={rawColumns} onChange={v=>{setRawColumns(v);setColumnOrder(old=>{const raw=new Set(RAW_INVOICE_COLUMNS.map(([,name])=>String(name)));const next=v.map(rawColLabel);let i=0;return old.flatMap(x=>raw.has(x)?(i<next.length?[next[i++]]:[]):[x])})}}
          options={RAW_INVOICE_COLUMNS.map(([value,label])=>({value,label}))} onReset={()=>{setRawColumns(defaults);setColumnOrder([]);setColumnWidths(defaultInvoiceWidths)}}/>
        <Button onClick={()=>clearInvoice(()=>setReload(n=>n+1))}>刷新</Button>
        <Button
          className="btn-export"
          loading={exportingCsv}
          disabled={loading || data.total === 0}
          onClick={() => void exportAllFilteredCsv()}
        >
          导出全部 CSV ({data.total})
        </Button>
        {isFinanceRead&&<Button onClick={()=>void history()}>导入批次</Button>}<Button onClick={()=>onNavigate(`/evidence/files?category=${direction}`)}>原件中心</Button>
        {direction==="output"&&<Button onClick={()=>onNavigate(buildQuickInvoiceUrl({source:"销项发票台账"}))}>快速开票</Button>}
        {canWrite&&<LemonInvoiceSync entity={entityId} entities={entities} userId={currentUser.id} direction={direction} onNotify={onNotify} onDone={()=>setReload(n=>n+1)}/>}

      </div>
    </div>
    <div className="card wos-locked-card" style={{padding:"8px 12px", marginTop:10, flex:"none",overflow:"visible"}}>
      <Space size={[6,6]} wrap align="center">
        {businessLineCode==="exhibition"&&<Tag color="blue" style={{marginInlineEnd:0}}>仅会务业务发票</Tag>}
        <Select placeholder="全部主体" allowClear style={{width:155}} value={entityId} options={entities.map(e=>({value:e.id,label:e.name}))} onChange={v=>clearInvoice(()=>{setEntityId(v);setPage(1)})}/>
        <Select placeholder="年份" allowClear style={{width:95}} value={year} options={Array.from({length:30},(_,i)=>new Date().getFullYear()+1-i).map(y=>({value:y,label:`${y} 年`}))} onChange={v=>clearInvoice(()=>{setYear(v);setPage(1)})}/>
        <Select placeholder="月份" allowClear style={{width:85}} value={month} options={Array.from({length:12},(_,i)=>({value:i+1,label:`${i+1} 月`}))} onChange={v=>clearInvoice(()=>{setMonth(v);setPage(1)})}/>
        <Select style={{width:110}} value={assignment} options={[{value:"all",label:"全部归属"},{value:"unassigned",label:"未归属"},{value:"recorded",label:"已归属"}]} onChange={v=>clearInvoice(()=>{setAssignment(v);setPage(1)})}/>
        <Input.Search
          allowClear
          value={keyword}
          placeholder="关键词：号码/单位/内容/科目"
          style={{width:220}}
          onChange={e=>{const v=e.target.value;if(!v&&search){clearInvoice(()=>{setKeyword(v);setSearch("");setPage(1)});return;}setKeyword(v);if(!v){setSearch("");setPage(1)}}}
          onSearch={v=>clearInvoice(()=>{setSearch(v.trim());setPage(1)})}
        />
        <Select allowClear placeholder="科目状态" style={{width:125}} value={subjectState}
          onChange={v=>clearInvoice(()=>{setSubjectState(v);setPage(1);setSelectedIds([])})} options={["自动","指定","待确认","关联凭证"].map(value=>({value,label:value}))}/>
        {canWrite&&<>
          <Select
            style={{width:150}}
            placeholder="批量归属到..."
            allowClear
            value={batchLineId}
            disabled={batchClear}
            options={activeLines.map(l=>({value:l.id,label:l.name}))}
            onChange={v=>{setBatchLineId(v);setBatchClear(false)}}
          />
          <AccountChoice batch kind="invoice" ids={editableIds} excluded={selectedIds.length-editableIds.length} options={accountOptions} notify={onNotify} refresh={()=>{setSelectedIds([]);setReload(n=>n+1)}}/>
          <Button type="primary" loading={batchBusy&&!batchClear} disabled={!!savingRow||assignableIds.length===0||batchClear||!batchLineId} onClick={()=>void submitBatch()}>批量归属{assignableIds.length>0?"（"+assignableIds.length+"）":""}</Button>
          <Button danger disabled={assignableIds.length===0||batchBusy||!!savingRow} onClick={()=>{setBatchClear(true);setBatchLineId(undefined);setBatchError("");setBatchOpen(true)}}>清除</Button>
          {direction==="input" && currentUser.roles.some(role=>["owner","finance_approver","finance_clerk"].includes(role)) && <Button danger disabled={!selectedInvoices.some(row=>row.coffee_order_links?.length)} onClick={()=>setReleaseInvoices(selectedInvoices.filter(row=>row.coffee_order_links?.length))}>批量取消订单关联</Button>}
          <Button onClick={selectPageRows} disabled={!data.items.length}>全选本页</Button>
          {selectedIds.length>0&&<Button onClick={()=>setSelectedIds([])}>取消</Button>}
          <Tooltip title="可按发票号码、往来单位、开票内容或已指定及历史科目编码、名称筛选，再点「全选本页」批量归属；勾选跨页保留，单次最多 500 张。">
            <InfoCircleOutlined style={{color:"#8c8c8c"}}/>
          </Tooltip>
        </>}
      </Space>
      <FilterPresetsBar
        storageKey={`workos.invoice.${direction}.filterPresets`}
        onNotify={onNotify}
        current={{
          entityId,
          year,
          month,
          assignment,
          keyword: search,
          subjectState,
        }}
        builtinPresets={(() => {
          const now = new Date();
          return [
            { id: "all", label: "全部", builtin: true, values: { entityId: undefined, year: undefined, month: undefined, assignment: "all", keyword: "", subjectState: undefined } },
            { id: "unassigned", label: "未归属", builtin: true, values: { entityId, year, month, assignment: "unassigned", keyword: "", subjectState: undefined } },
            { id: "subject-pending", label: "科目待确认", builtin: true, values: { entityId, year, month, assignment: "all", keyword: "", subjectState: "待确认" } },
            { id: "linked-journal", label: "已关联凭证", builtin: true, values: { entityId, year, month, assignment: "all", keyword: "", subjectState: "关联凭证" } },
            { id: "subject-assigned", label: "已指定科目", builtin: true, values: { entityId, year, month, assignment: "all", keyword: "", subjectState: "指定" } },
            { id: "this-month", label: "本月", builtin: true, values: { entityId, year: now.getFullYear(), month: now.getMonth() + 1, assignment: "all", keyword: "", subjectState: undefined } },
          ];
        })()}
        onApply={(v) => {
          clearInvoice(() => {
            setEntityId(typeof v.entityId === "number" ? v.entityId : undefined);
            setYear(typeof v.year === "number" ? v.year : undefined);
            setMonth(typeof v.month === "number" ? v.month : undefined);
            setAssignment(typeof v.assignment === "string" && v.assignment ? v.assignment : "all");
            const kw = typeof v.keyword === "string" ? v.keyword : "";
            setKeyword(kw);
            setSearch(kw);
            setSubjectState(typeof v.subjectState === "string" && v.subjectState ? v.subjectState : undefined);
            setPage(1);
            setSelectedIds([]);
          });
        }}
      />
      {failure&&<Alert style={{marginTop:10}} showIcon type="error" message="发票加载失败" description={failure} action={<Button size="small" onClick={()=>setReload(n=>n+1)}>重试</Button>}/>}
      {businessLineCode&&linesReady&&!scopedLineId&&<Alert style={{marginTop:10}} showIcon type="warning" message="未找到对应的业务线档案，无法加载业务发票范围"/>}
      {batchError&&!batchOpen&&<Alert type="error" message={batchError} closable onClose={()=>setBatchError("")}/>}
      {batchResult&&(batchResult.skipped.length>0)&&<Alert style={{marginTop:10}} closable onClose={()=>setBatchResult(null)} showIcon type="warning" message={`批量归属完成：成功 ${batchResult.updated} 张，跳过 ${batchResult.skipped.length} 张`} description={<div style={{maxHeight:120,overflow:"auto"}}>{batchResult.skipped.map(s=><div key={s.id}>发票 {s.invoice_no}：{s.reason}</div>)}</div>}/>}
      {loading&&data.items.length===0&&<div role="status" aria-live="polite" style={{display:"grid",placeContent:"center",justifyItems:"center",gap:12,minHeight:180,flex:1,color:"var(--text-secondary)"}}><Spin size="large"/><span>正在加载发票数据，请稍候…</span></div>}
      {selectedIds.length>0&&(()=>{
        const pageSelected=data.items.filter(r=>selectedIds.includes(r.id));
        const totals=invoiceTotals(selectedInvoices);
        const fmt=(n:number)=>n.toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
        return <div style={{marginTop:8,padding:"6px 12px",background:"#eff6ff",border:"1px solid #bfdbfe",borderRadius:6,display:"flex",alignItems:"center",gap:8,flexWrap:"wrap",fontSize:12}}>
          <span style={{fontWeight:600,color:"var(--brand-primary)"}}>
            已选 {selectedIds.length} 张{pageSelected.length!==selectedIds.length?`（本页匹配 ${pageSelected.length} 张）`:""}
          </span>
          {labelOnlyCount>0&&<span>其中 {labelOnlyCount} 张已制证或作废，仅调整业务归属</span>}
          {selectedInvoices.length!==selectedIds.length ? <span>选中数据不完整，请重新选择</span> :
            totals.map(({currency,values:[net,tax,gross]})=><span key={currency}>
              <Tag>{currency==="CNY"?"¥":currency} 未税 {fmt(net)}</Tag>
              <Tag>税额 {fmt(tax)}</Tag>
              <Tag color="blue">价税合计 {fmt(gross)}</Tag>
            </span>)}
        </div>;
      })()}
      <SplitDetailLayout
        open={!!face}
        alwaysFixed={false}
        expanded={expanded}
        windowed={expanded&&!fullScreen}
        preserveDetail
        focusRequest={focusRequest}
        availableHeight={tableMaxH-110}
        defaultHeight={Math.min(460,Math.max(270,Math.round(window.innerHeight*.4)))}
        storageKey={`workos.invoice.${direction}.deskHeight`}
        onClose={closeDesk}
        title={splitRow&&<span title={splitRow.counterparty_name??""}>发票与财务处理　{splitRow.invoice_no}　{splitRow.counterparty_name}</span>}
        extra={face&&<>
          <Tag color={face.row.is_red?"red":"blue"}>{face.row.is_red?"红字发票":"财务加工"}</Tag>
          {direction==="output"&&<InvoiceOrders key={face.row.id} entity={face.row.entity_id} code={face.row.invoice_no}/>}
          {face.row.evidence_file_id&&<a href={`/api/v1/evidence/files/${face.row.evidence_file_id}/download`} target="_blank" rel="noreferrer">下载归档原件</a>}
            {face.row.import_batch_id&&<Button size="small" onClick={()=>guardLeaveDesk(()=>onNavigate(`/evidence/imports?batch=${face.row.import_batch_id}`))}>导入批次</Button>}
          {([-1,1] as const).map(step=>{
            const pos=data.items.findIndex(x=>x.id===face.row.id);
            const next=pos<0?undefined:data.items[pos+step];
            return <Button key={step} size="small" disabled={!next} onClick={()=>next&&selectInvoice(next)}>{step<0?"上一张":"下一张"}</Button>
          })}
          {expanded&&<Button size="small" onClick={()=>setFullScreen(v=>!v)}>{fullScreen?"退出全屏":"全屏"}</Button>}
          <Button size="small" type="primary" onClick={()=>{setFullScreen(false);setExpanded(v=>!v)}}>{expanded?"还原分屏":"放大处理"}</Button>
          <Button size="small" onClick={()=>clearInvoice()}>关闭</Button>
        </>}
        detail={face&&<InvoicePreview embedded key={face.row.id} data={face.data} loading={face.loading} error={face.error} close={closeDesk} project=""
          processing={<InvoiceProcessingPanel key={face.row.id+"-"+ownerRevision} unified sellerTaxId={face.data?.extra.seller_tax_id} onNext={(()=>{
            const i=data.items.findIndex(x=>x.id===face.row.id);const next=data.items[i+1];
            return next?()=>{deskGuard.current={busy:false,dirty:false};setFace({row:next,data:null,loading:true,error:""});setFocusRequest(n=>n+1)}:undefined;
          })()} initialRow={ownerRevision?undefined:face.row} initialAccounts={accounts} onGuard={(busy,dirty)=>{deskGuard.current={busy,dirty}}}
            direction={direction} id={face.row.id} entityId={face.row.entity_id} invoiceNo={face.row.invoice_no}
            canWrite={canWrite} onChanged={()=>setReload(n=>n+1)}
/>}
          />}
      >
      {({bottomHeight})=>(
      <div ref={tableWrapRef} className="wos-invoice-register-table wos-locked-table-wrap" style={{marginTop:10,display:loading&&data.items.length===0?"none":"block",flex:"none",overflow:"visible"}}>
      <Table<InvoiceDTO> className="wos-table-compact" size="small" rowKey="id" loading={loading} dataSource={data.items} scroll={{x:"max-content",y:Math.max(80,tableMaxH-bottomHeight)}}
        rowSelection={canWrite?{
          selectedRowKeys:selectedIds,
          preserveSelectedRowKeys:true,
          onChange:keys=>setSelectedIds(keys as number[]),
          getCheckboxProps:r=>({name:r.invoice_no}),
        }:undefined}
        pagination={{current:page,pageSize,total:data.total,showSizeChanger:true,pageSizeOptions:pageSizeOptions,showTotal:n=>`共 ${n} 张`}}
        onChange={p=>{
          clearInvoice(()=>{
            const nextSize=p.pageSize??pageSize;
            if(nextSize!==pageSize)setSizePinned(true);
            setPage(nextSize!==pageSize?1:p.current??1);
            setPageSize(nextSize);
          });
        }}
        locale={{emptyText:failure?"读取失败":loading?"正在读取":"当前范围暂无发票台账数据"}}
        onRow={r=>({
          onClick:e=>{if(!(e.target as HTMLElement).closest("button,a,.ant-checkbox-wrapper,.ant-table-selection-column"))selectInvoice(r)},
          onDoubleClick:e=>{if(!(e.target as HTMLElement).closest("button,a,.ant-table-selection-column"))selectInvoice(r,true)},
          style:splitRow?.id===r.id?{background:"#e8f2ff",cursor:"pointer"}:{cursor:"pointer"},
        })}
        rowClassName={r=>isOffsetRow(r)?"wos-row-red-offset":r.red_offset_status==="partial"?"wos-row-red-partial":""}
        columns={arrange([
          {key:"ownership",title:"归属状态",width:columnWidths.ownership,render:(_,r)=>ownership(r)},
          ...(showSubject?[{key:"account",title:"会计科目",width:columnWidths.account,
            render:(_:unknown,r:InvoiceDTO)=>{
              const booked=r.journal_entry_id
                ? (r.journal_entry_status==="posted"?"":r.journal_entry_status==="reversed"?"已冲销 · ":"草稿 · ")+(r.booked_account_code?`${r.booked_account_code} ${r.booked_account_name??""}`:"多科目")
                : r.accounting_account_code ? `已指定 · ${r.accounting_account_code} ${r.accounting_account_name??""}` : "";
              const cloud=r.cloud_subject_snapshot;
              const isAuxiliary=(code?:string)=>!code||/^(2221|2241|1002|1001|2202|2203|3103)/.test(code);
              const pickPrimary=(list?:Array<{subject_code?:string;subject_name?:string}>)=>{
                const seen=new Map<string,string>();
                for(const x of list??[]){
                  const c=(x.subject_code??"").trim();
                  if(!c||isAuxiliary(c)) continue;
                  const n=(x.subject_name??"").trim();
                  seen.set(c, n.startsWith(c)?n:`${c} ${n}`.trim());
                }
                return Array.from(seen.values());
              };
              const cloudSubjects=pickPrimary(cloud?.subjects?.length ? cloud.subjects : cloud?.linked_voucher_lines);
              const reference=cloudSubjects.length===1
                ? `${cloud?.voucher_context?.length?"云端":"参考"} · ${cloudSubjects[0]}`
                : cloudSubjects.length>1
                  ? `${cloud?.voucher_context?.length?"云端":"参考"} · 多科目（${cloudSubjects.length}）`
                  : cloud?.subjects?.length || cloud?.voucher_context?.length
                    ? "云端 · 柠檬云凭证"
                    : cloud?.group_match ? "参考 · 汇总推测" : "";
              const display=booked||reference||"未指定";
              const tip=booked||(cloudSubjects.length?`${cloud?.voucher_context?.length?"云端凭证科目":"云端参考科目（待核实）"}：${cloudSubjects.join(" / ")}`:reference)||"未指定";
              return <button type="button" className="desk-cell-link" title={tip} onClick={()=>selectInvoice(r,true)}>{display==="未指定" ? (canWrite&&!r.journal_entry_id&&!r.is_red&&r.tax_status!=="void" ? "选择科目" : "查看详情") : display}</button>;
            }}]:[]),
          {key:"business",title:"所属业务",width:columnWidths.business,ellipsis:true,render:(_,r)=>{
            if((r.allocation_count??0)>1)return `已拆分 ${r.allocation_count} 项`;
            if(!canWrite||r.allocation_status==="partial"||r.allocation_status==="invalid")return businessName(r.business_line_id);
            const differs=!!r.original_lines?.length&&!!r.business_line_id&&!r.original_lines.includes(r.business_line_id);
            return <div onClick={e=>e.stopPropagation()} onDoubleClick={e=>e.stopPropagation()}>
              <Select size="small" style={{width:"100%"}} aria-label={"业务归属 "+r.invoice_no} placeholder="选择业务" value={r.business_line_id??undefined}
                status={differs?"warning":undefined} title={differs?"与原蓝票归属不同":r.journal_entry_id||r.tax_status==="void"?"仅调整业务归属，凭证和发票状态不变":undefined}
                loading={savingRow===r.id} disabled={batchBusy||!!savingRow}
                options={activeLines.map(l=>({value:l.id,label:l.name}))} onChange={v=>void quickOwner(r,v)}/>
            </div>
          }},
          {title:"操作",width:direction==="output"&&showRedRushAction?155:92,render:(_,r)=><Space size={0}>
            <Button size="small" type="link" onClick={()=>selectInvoice(r,true)}>{!canWrite?"查看":r.journal_entry_id||r.tax_status==="void"?"调归属":r.is_red?((r.allocation_status==="unassigned"||r.business_line_id===null)?"补归属":"调整"):"处理"}</Button>
            {direction==="output"&&showRedRushAction&&!r.is_red&&r.tax_status!=="void"&&(
              <Tooltip title="复制原发票号码并打开柠檬云去红冲（Skill 暂未开放红冲接口）">
                <Button size="small" type="link" danger onClick={()=>void copyAndOpenLemonRedRush(r.invoice_no,onNotify)}>去红冲</Button>
              </Tooltip>
            )}
          </Space>},
          {title:"红蓝字 / 对冲",width:150,ellipsis:{showTitle:false},render:(_,r)=>{
            if(r.tax_status==="void"){
              return <Tooltip title="发票已作废"><Tag color="default">已作废</Tag></Tooltip>;
            }
            if(r.is_red&&!r.original_invoice_id&&r.original_invoice_no)return <Tooltip title={"原蓝票未关联 "+r.original_invoice_no}><Tag color="orange">待核原蓝票</Tag></Tooltip>;
            if(r.pair_candidates?.length){
              const other=r.is_red?"蓝票":"红票";
              return <Tooltip title={"候选"+other+"（未确认） "+r.pair_candidates.join("、")}><Tag color={r.is_red?"red":"blue"}>{r.is_red?"红":"蓝"} · 候选{other} {r.pair_candidates.length>1?r.pair_candidates.length+"张":"尾"+r.pair_candidates[0].slice(-4)}</Tag></Tooltip>;
            }
            if(r.is_red){
              return <Tooltip title={r.original_invoice_no?`对冲蓝票：${r.original_invoice_no}`:"红字冲销"}><Tag color="red">{r.original_invoice_id?"红字·已对冲":"红字·待核对"}</Tag></Tooltip>;
            }
            if(r.red_offset_status==="full"){
              return <Tooltip title={r.red_offset_invoice_nos?.length?`红票：${r.red_offset_invoice_nos.join(", ")}`:"已全额红冲"}><Tag color="default">蓝字·已全额红冲</Tag></Tooltip>;
            }
            if(r.red_offset_status==="partial"){
              return <Tooltip title={r.red_offset_invoice_nos?.length?`红票：${r.red_offset_invoice_nos.join(", ")}`:"部分红冲"}><Tag color="orange">蓝字·部分红冲 (-{r.red_flushed_amount})</Tag></Tooltip>;
            }
            return <Tag color="blue">蓝字</Tag>;
          }},
          {title:"关联凭证",width:155,render:(_,r)=>{
            if(r.journal_entry_id&&r.journal_entry_no){
              const stLabel=r.journal_entry_status==="posted"?"已过账":r.journal_entry_status==="reversed"?"已冲销":"草稿";
              const color=r.journal_entry_status==="posted"?"green":r.journal_entry_status==="reversed"?"default":"blue";
              return <Tag color={color} style={{cursor:"pointer"}} onClick={e=>{e.stopPropagation();selectInvoice(r,true)}}>{r.journal_entry_no} · {stLabel}</Tag>;
            }
            const cloud=r.cloud_subject_snapshot;
            const refs=cloud?.voucher_context??[];
            if(refs.length||cloud?.group_match)return <Space size={2} wrap>
              {refs.map(v=><Button key={v.period+v.number} size="small" type="link" onClick={()=>selectInvoice(r,true)}>柠檬云 {v.period} · {v.number}</Button>)}
              {!refs.length&&cloud?.group_match&&<Button size="small" type="link" onClick={()=>selectInvoice(r,true)}>柠檬云 {cloud.group_match.voucher_no} · 汇总参考</Button>}
            </Space>;
            const review=r.invoice_review;
            if(review)return <Tooltip trigger={["hover","click"]} title={<>
              <div>历史核对 · {review.label}</div>
              {review.reference!=="—"&&<div>相关凭证（仅供核对） {review.reference}</div>}
              <div>{review.note}</div>
            </>}>
              <Tag style={{cursor:"help"}} color={review.offset?"cyan":"orange"}>{review.label}</Tag>
            </Tooltip>;
            if(cloud?.memo_vouchers?.length)return <Button size="small" type="link" onClick={()=>selectInvoice(r,true)}>柠檬云候选 · 待核实</Button>;
            return <span style={{color:"#8c8c8c"}}>未制证</span>;
          }},
          {key:"claim",title:"订单 / 业务关联",width:columnWidths.claim,render:(_,r)=>{
            const claims=r.project_claims??[];
            const label:Record<string,string>={unassigned_business:"待分配业务",available:"待认领",claimed:"已认领",blocked_red:"待关联原蓝票",not_required:"无需认领"};
            const status=r.project_claim_status??"unassigned_business";
            const orderLinks=r.coffee_order_links??[];
            const activeOrders=orderLinks.filter(link=>link.status==="active");
            const hasCoffee=r.coffee_linked_amount!=null || orderLinks.length>0;
            const linkedCoffee=Number(r.coffee_linked_amount??0);
            const remainingCoffee=Number(r.coffee_available_amount??0);
            const partialCoffee=linkedCoffee>0 && remainingCoffee>0;
            const coffeeHint=Number(r.coffee_linked_amount??0)>0
              ? `咖啡采购已关联 ¥${Number(r.coffee_linked_amount).toFixed(2)}，剩余可关联 ¥${Number(r.coffee_available_amount??0).toFixed(2)}` : undefined;
            const coffeeLabel = status==="blocked_red" ? label.blocked_red : partialCoffee ? "部分关联订单"
              : activeOrders.length ? "已关联订单" : orderLinks.length ? "订单待确认" : "未关联订单";
            return <Space size={4} wrap><Tooltip title={coffeeHint}><Tag color={hasCoffee?(activeOrders.length&&!partialCoffee&&remainingCoffee===0?"green":"orange"):status==="claimed"?"green":status==="available"?"orange":"default"}>{hasCoffee?coffeeLabel:label[status]??status}</Tag></Tooltip>
              {orderLinks.length>0&&<Button type="link" size="small" onClick={e=>{e.stopPropagation();setTraceInvoice(r)}}>查看 {orderLinks.length} 单</Button>}
              {claims.map((c,i)=><Tooltip key={`${c.target_id}-${i}`} title={[c.name,c.claimed_at?.slice(0,10)].filter(Boolean).join(" · ")}><Tag color="blue">{c.code||c.name||"项目"}</Tag></Tooltip>)}</Space>;
          }},
          ...extraInvoiceColumns,
        ])}/>
      </div>
      )}
      </SplitDetailLayout>
    </div>
    {releaseInvoices && <BulkInvoiceOrderRelease invoices={releaseInvoices} onClose={()=>setReleaseInvoices(null)} onDone={()=>{setReload(v=>v+1);setSelectedIds([])}} />}
    {traceInvoice && <CoffeeInvoiceOrderLinks invoice={data.items.find(item=>item.id===traceInvoice.id) ?? traceInvoice} canRelease={currentUser.roles.some(role=>["owner", "finance_approver", "finance_clerk"].includes(role))} onReleased={()=>{setReload(v=>v+1); onNotify("已取消发票与订单关联");}} onClose={()=>setTraceInvoice(null)} />}
    <Modal centered open={uploadOpen} title={`导入${title}`} width={1100}
      onCancel={()=>{if(!uploading)setUploadOpen(false)}} closable={!uploading} maskClosable={!uploading}
      footer={<Space><Button disabled={uploading} onClick={()=>setUploadOpen(false)}>关闭</Button>
        {canWrite&&importEntries.length>0&&<Button type="primary" loading={uploading} disabled={!importEntries.some(canConfirm)} onClick={()=>void commitImports()}>批量确认登记（不记账）</Button>}</Space>}>
      <Alert type="info" showIcon message="选择文件后自动提交，后台归档并登记通过校验的发票，不自动记账。可在「后台任务」查看结果。"/>
      {importProgress&&<Alert style={{marginTop:8}} type="info" showIcon message={importProgress}/>}
      <div style={{margin:"12px 0"}}>经营主体</div>
      <Select value={uploadEntity} onChange={setUploadEntity} disabled={uploading||importEntries.length>0}
        style={{width:"100%"}} placeholder="选择经营主体" options={entities.filter(e=>e.is_active).map(e=>({value:e.id,label:e.name}))}/>
      {canWrite&&!importEntries.length&&<div style={{marginTop:12}}><FileDropZone accept=".xlsx" multiple disabled={sending||uploading||!uploadEntity} onFiles={files=>void addImports(files)}/></div>}
      {!!importEntries.length&&<>
        <Table<ImportEntry> size="small" rowKey="key" pagination={false} dataSource={importEntries} style={{marginTop:12}}
          scroll={{y:160}} columns={[
            {title:"文件",dataIndex:"name"},
            {title:"状态",render:(_,e)=>e.loading?<Tag>归档解析中</Tag>:e.posted?<Tag color="green">已登记</Tag>:e.error||e.preview?.errors.length?<Tag color="red">异常</Tag>:e.preview?.status==="dedup_archived"?<Tag>全量去重</Tag>:<Tag color="blue">待确认</Tag>},
            {title:"新增 / 重复",render:(_,e)=>e.preview?`${e.preview.new_count} / ${e.preview.duplicate_count}`:"—"},
            {title:"操作",render:(_,e)=><Space><Button type="link" onClick={()=>setSelectedImport(e.key)}>查看</Button>
              {!e.posted&&<Button type="link" disabled={uploading} onClick={()=>{setImportEntries(old=>old.filter(v=>v.key!==e.key));if(selectedImport===e.key)setSelectedImport(undefined)}}>移除</Button>}</Space>}
          ]}/>
        {(()=>{const e=importEntries.find(v=>v.key===selectedImport)??importEntries[0]; const p=e?.preview;
          return <div style={{marginTop:12}}>
            {e?.error&&<Alert type="error" showIcon message={e.error}/>}
            {p&&<>
              <Space wrap><Tag>{p.filename}</Tag><Tag>{entityName(p.entity_id)}</Tag><Tag>重复 {p.duplicate_count} 张</Tag></Space>
              {!!p.errors.length&&<Alert type="error" showIcon message="发现异常，禁止确认" description={<div style={{maxHeight:120,overflow:"auto"}}>{p.errors.map((v,i)=><div key={i}>{v}</div>)}</div>}/>}
              <Table<InvoiceImportRecord> size="small" rowKey="row" dataSource={p.invoices} scroll={{x:850,y:200}} pagination={{pageSize:10}} columns={[
                {title:"状态",render:(_,r)=><Tag color={r.status==="new"?"green":r.status==="duplicate"?"default":"red"}>{r.status==="new"?(e.posted?"已登记":"待登记"):r.status==="duplicate"?"重复":"冲突"}</Tag>},
                {title:"发票号",dataIndex:"invoice_no",width:160},{title:"日期",dataIndex:"issue_date",width:110},{title:"往来单位",dataIndex:"counterparty_name"},
                {title:"未税金额",dataIndex:"net",align:"right"},{title:"税额",dataIndex:"tax",align:"right"},{title:"价税合计",dataIndex:"gross",align:"right"},
                {title:"红冲原票",render:(_,r)=>r.is_red?r.original_invoice_no||"待关联":"—"}
              ]}/>
            </>}
          </div>})()}
      </>}
    </Modal>
    <Modal open={historyOpen} title={`${title}导入批次（最近100批）`} onCancel={()=>setHistoryOpen(false)} footer={null} width={850}>
      <Table<InvoiceImportBatch> size="small" rowKey="batch_id" dataSource={batches} columns={[
        {title:"原件",dataIndex:"filename"},{title:"主体",render:(_,r)=>entityName(r.entity_id)},
        {title:"状态",render:(_,r)=>r.status==="posted"?"已登记":r.error_count?"异常待核验":"待确认"},
        {title:"发票数",dataIndex:"total"},{title:"操作",render:(_,r)=><Button type="link" onClick={()=>void reopen(r.batch_id)}>查看</Button>}
      ]}/>
    </Modal>
    <Modal open={batchOpen} title={batchClear?"批量清除归属":"批量设置归属"} onCancel={()=>{if(!batchBusy){setBatchOpen(false);setBatchClear(false)}}} onOk={()=>void submitBatch()} okText="确认执行" cancelText="取消" confirmLoading={batchBusy} okButtonProps={{danger:batchClear}} maskClosable={!batchBusy} closable={!batchBusy}>
      <Alert type={batchClear?"warning":"info"} showIcon message={batchClear?`将把已选 ${assignableIds.length} 张可处理发票的归属清空为「未归属」。`:`将把 ${assignableIds.length} 张可处理发票的归属设置为「${businessName(batchLineId??null)}」${selectedIds.length>assignableIds.length?"，另有 "+(selectedIds.length-assignableIds.length)+" 张因状态不符而跳过":""}。`}/>
      <div style={{marginTop:12,fontSize:13,color:"#595959"}}>
        <div>· 每张发票写入一条审计日志，整批在同一个事务内提交，失败则全部不生效。</div>
        <div>· 红票可以一并处理。已认领的项目请先解除关联。</div>
        <div>· 此操作同步业务发票池，不产生过账或核销。</div>
      </div>
      {historicalSelectedCount>0&&<Alert style={{marginTop:12}} type="warning" showIcon
        message={`所选包含 ${historicalSelectedCount} 张 2026年10月前的历史发票`}
        description="只清除 WORK-OS 业务归属，保留柠檬云原账。"/>}
      {batchError&&<Alert style={{marginTop:12}} type="error" showIcon message={batchError}/>}
    </Modal>
  </div>;
}
