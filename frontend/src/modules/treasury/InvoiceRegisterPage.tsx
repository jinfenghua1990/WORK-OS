import {AccountChoice} from "./AccountChoice";
import {InvoiceVoucherSubjectModal} from "./InvoiceVoucherSubjectModal";
import {JournalVoucherPreviewModal} from "./JournalVoucherPreviewModal";
import { RegisterColumnSettings } from "./RegisterColumnSettings";
import { queueRequest } from "../../app/InvoiceTasks";
import { FileDropZone } from "../../shared/components/FileUpload";
import { SplitDetailLayout } from "../../shared/components/SplitDetailLayout";
import { FilterPresetsBar } from "../../shared/components/FilterPresetsBar";
import { Alert, Button, Descriptions, Input, Modal, Select, Space, Spin, Table, Tag, Tooltip } from "antd";
import { InfoCircleOutlined } from "@ant-design/icons";
import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { apiFetch, notifyIfSessionExpired } from "../../shared/api/client";
import { l1Api, type BusinessLineItem, type EntityItem, type UserProfile } from "../../shared/api/l1";
import { l2Api, type AccountItem } from "../../shared/api/l2";
import { l3Api, type InvoiceDTO, type InvoiceLineDTO, type InvoiceRegisterDTO, type InvoiceImportPreview, type InvoiceImportBatch, type InvoiceImportRecord, type InvoicePreviewDTO } from "../../shared/api/l3";
import { useLockedTableHeight } from "../../shared/hooks/useLockedTableHeight";
import { useRowArrowNav } from "../../shared/hooks/useRowArrowNav";
import { InvoicePreview } from "./InvoicePreview";
import { InvoiceProcessingPanel } from "./InvoiceProcessingPanel";
import { buildQuickInvoiceUrl, copyAndOpenLemonRedRush } from "../../shared/utils/quickInvoice";

type Props = {
  direction: "input" | "output";
  currentUser: UserProfile;
  onNotify: (message: string) => void;
  onNavigate: (path: string) => void;
  showRedRushAction?: boolean;
};
type ImportEntry = { key:string; name:string; preview?:InvoiceImportPreview; error?:string; loading?:boolean; posted?:boolean };

const readRoles = ["owner","finance_approver","finance_clerk","viewer"];
type AdjustableColumn = "ownership" | "claim" | "business" | "account";
const defaultInvoiceWidths: Record<AdjustableColumn,number> = {ownership:165,claim:220,business:180,account:236};
function ResizeInvoiceHeading({label,width,onWidth}:{label:string;width:number;onWidth:(width:number)=>void}) {
  const drag=useRef<{x:number;width:number}|null>(null);
  function start(e:ReactPointerEvent<HTMLSpanElement>){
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
const writeRoles = ["owner","finance_approver","finance_clerk"];
const taxLabels: Record<string, string> = {
  pending: "待认证", verified_deductible: "已认证可抵扣",
  non_deductible: "不可抵扣", void: "作废",
};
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

export function InvoiceRegisterPage({direction,currentUser,onNotify,onNavigate,showRedRushAction=false}: Props) {
  const widthKey="wos.invoice.column-widths."+direction;
  const [columnWidths,setColumnWidths]=useState<Record<AdjustableColumn,number>>(()=>{
    try{
      const saved=JSON.parse(localStorage.getItem(widthKey)??"{}");
      return Object.fromEntries(Object.entries(defaultInvoiceWidths).map(([k,v])=>[k,typeof saved[k]==="number"?Math.max(85,Math.min(700,saved[k])):v])) as Record<AdjustableColumn,number>;
    }catch{return defaultInvoiceWidths}
  });
  useEffect(()=>{try{localStorage.setItem(widthKey,JSON.stringify(columnWidths))}catch{/* storage unavailable */}},[widthKey,columnWidths]);
  const heading=(key:AdjustableColumn,label:string)=><ResizeInvoiceHeading label={label} width={columnWidths[key]} onWidth={width=>setColumnWidths(prev=>({...prev,[key]:width}))}/>;
  const title = direction === "input" ? "取得发票" : "开具发票";
  const canRead = currentUser.roles.some(r=>readRoles.includes(r));
  const canWrite = currentUser.roles.some(r=>writeRoles.includes(r));
  const [entities,setEntities] = useState<EntityItem[]>([]);
  const [lines,setLines] = useState<BusinessLineItem[]>([]);
  const [accounts,setAccounts] = useState<AccountItem[]>([]);
  const [subjectState,setSubjectState]=useState<string>();
  const [showSubject,setShowSubject]=useState(()=>localStorage.getItem(widthKey+".subject")!=="hide");
  const [entityId,setEntityId] = useState<number>();
  const [year,setYear] = useState<number>();
  const [month,setMonth] = useState<number>();
  const [assignment,setAssignment] = useState("all");
  const [keyword,setKeyword] = useState("");
  const [search,setSearch] = useState("");
  const [page,setPage] = useState(1);
  const [pageSize,setPageSize] = useState(20);
  // 用户手动选过每页条数后不再自动改写；否则按屏幕可用高度自适应。
  const [sizePinned,setSizePinned] = useState(false);
  const [autoRows,setAutoRows] = useState(20);
  const { wrapRef, tableWrapRef, modH } = useLockedTableHeight();
  const [tableMaxH, setTableMaxH] = useState(560);
  const [data,setData] = useState<InvoiceRegisterDTO>(empty);
  const [reload,setReload] = useState(0);
  const [loading,setLoading] = useState(true);
  const [failure,setFailure] = useState("");
  const [preview,setPreview] = useState<InvoiceDTO|null>(null);
  const [splitRow,setSplitRow] = useState<InvoiceDTO|null>(null);
  const deskGuard=useRef({busy:false,dirty:false});
  function leaveDesk(){
    return !deskGuard.current.busy&&(!deskGuard.current.dirty||window.confirm("当前有未保存的选择或预览，确定离开这张发票？"));
  }
  const [deskVersion,refreshDesk]=useState(0);
  const [face,setFace] = useState<{row:InvoiceDTO;data:InvoicePreviewDTO|null;loading:boolean;error:string}|null>(null);
  const [subjectModalRow,setSubjectModalRow] = useState<InvoiceDTO|null>(null);
  const [previewEntry,setPreviewEntry] = useState<{id:number;entityId:number;period?:string|null}|null>(null);
  const [uploading,setUploading] = useState(false);
  const [uploadOpen,setUploadOpen] = useState(false);
  const [uploadEntity,setUploadEntity] = useState<number>();
  const [importEntries,setImportEntries] = useState<ImportEntry[]>([]);
  const [selectedImport,setSelectedImport] = useState<string>();
  const [importProgress,setImportProgress] = useState("");
  const importLock = useRef(false);
  const [batches,setBatches]=useState<InvoiceImportBatch[]>([]);
  const [historyOpen,setHistoryOpen]=useState(false);
  const [savingId,setSavingId]=useState<number|null>(null);
  const [splitModal,setSplitModal]=useState<{
    row: InvoiceDTO;
    version: number;
    rows: {target:number|undefined;net:string;tax:string}[];
    reason: string;
    loading: boolean;
    saving: boolean;
    error: string;
  }|null>(null);
  const [selectedIds,setSelectedIds]=useState<number[]>([]);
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

  async function submitBatch(){
    if(!canWrite||selectedIds.length===0)return;
    if(!batchClear&&!batchLineId){
      setBatchError("请选择要批量设置的归属业务线，或改用「批量清除归属」");
      return;
    }
    setBatchBusy(true);setBatchError("");
    try{
      const result=await l3Api.batchUpdateInvoiceBusinessLine(selectedIds,batchClear?null:(batchLineId??null));
      setBatchResult({updated:result.updated_count,skipped:result.skipped});
      onNotify(`批量归属完成：成功 ${result.updated_count} 张${result.skipped.length?`，跳过 ${result.skipped.length} 张（作废票）`:""}`);
      setBatchOpen(false);setSelectedIds([]);setBatchLineId(undefined);setBatchClear(false);
      setReload(n=>n+1);
    }catch(e){
      setBatchError(e instanceof Error?e.message:"批量调整归属失败");
    }finally{
      setBatchBusy(false);
    }
  }

  function selectPageRows(){
    const pageIds=data.items.filter(r=>r.tax_status!=="void").map(r=>r.id);
    setSelectedIds(prev=>Array.from(new Set([...prev,...pageIds])));
  }

  async function openSplit(row:InvoiceDTO){
    setSplitModal({
      row,
      version:0,
      rows:[{target:row.business_line_id??undefined,net:row.amount_excl_tax,tax:row.tax_amount}],
      reason:"财务归属分配",
      loading:true,
      saving:false,
      error:"",
    });
    try{
      const detail=await apiFetch<{version:number;net:string;tax:string;allocations:{business_line_id:number;net:string;tax:string}[]}>(`/api/v1/business-bridge/finance/invoices/${row.id}`);
      const initialRows=detail.allocations.length
        ? detail.allocations.map(a=>({target:a.business_line_id,net:a.net,tax:a.tax}))
        : [{target:row.business_line_id??undefined,net:detail.net,tax:detail.tax}];
      setSplitModal(prev=>prev?{...prev,version:detail.version,rows:initialRows,loading:false}:null);
    }catch(e){
      setSplitModal(prev=>prev?{...prev,loading:false,error:e instanceof Error?e.message:"读取归属明细失败"}:null);
    }
  }

  async function submitSplit(){
    if(!splitModal||!canWrite)return;
    const {row,version,rows,reason}=splitModal;
    if(!reason.trim()||rows.some(r=>!r.target||!r.net.trim()||!r.tax.trim())){
      setSplitModal(prev=>prev?{...prev,error:"请完整填写归属项目、未税金额、税额和原因"}:null);
      return;
    }
    setSplitModal(prev=>prev?{...prev,saving:true,error:""}:null);
    try{
      await apiFetch(`/api/v1/business-bridge/finance/invoices/${row.id}/allocations`,{
        method:"PUT",
        body:JSON.stringify({
          version,
          reason:reason.trim(),
          splits:rows.map(r=>({business_line_id:r.target,net:r.net.trim(),tax:r.tax.trim()})),
        }),
      });
      setReload(n=>n+1);
      onNotify(rows.length?`发票 ${row.invoice_no} 归属分配已更新`:"发票归属已撤回");
      setSplitModal(null);refreshDesk(v=>v+1);
    }catch(e){
      setSplitModal(prev=>prev?{...prev,saving:false,error:e instanceof Error?e.message:"保存归属失败"}:null);
    }
  }

  async function changeBusinessLine(row:InvoiceDTO, businessLineId:number|undefined){
    if(!canWrite)return;
    setSavingId(row.id);
    try{
      const updated=await l3Api.updateInvoiceBusinessLine(row.id, businessLineId ?? null);
      setReload(n=>n+1);
      onNotify(`发票 ${row.invoice_no} 归属已更新为「${businessName(updated.business_line_id)}」`);
    }catch(e){
      onNotify(e instanceof Error?e.message:"更新归属失败");
    }finally{
      setSavingId(null);
    }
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
  useEffect(()=>{
    const refresh=()=>setReload(n=>n+1);
    window.addEventListener("invoice:finished",refresh);
    return ()=>window.removeEventListener("invoice:finished",refresh);
  },[]);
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

  const faceReqRef = useRef(0);
  async function openFace(row:InvoiceDTO){
    deskGuard.current={busy:false,dirty:false};
    const reqId = ++faceReqRef.current;
    setFace({row,data:null,loading:true,error:""});
    try{
      const data = await l3Api.invoiceFacePreview(row.id);
      if (reqId === faceReqRef.current) setFace({row,data,loading:false,error:""});
    }
    catch(e){
      if (reqId === faceReqRef.current) setFace({row,data:null,loading:false,error:e instanceof Error?e.message:"无法读取发票原件"});
    }
  }

  useEffect(()=>{
    if (!canRead) return;
    let active=true;
    Promise.all([l1Api.entities(),l1Api.businessLines(),l2Api.accounts()]).then(([e,b,a])=>{
      if(active){setEntities(e);setLines(b);setAccounts(a)}
    }).catch(e=>{if(active)onNotify(e instanceof Error?e.message:"档案读取失败")});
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
    let active=true;
    setLoading(true);setFailure("");setData(empty);
    l3Api.invoiceRegister(direction,{entity_id:entityId,year,month,subject_state:subjectState,assignment,search,page,page_size:pageSize})
      .then(result=>{if(active)setData(result)})
      .catch(e=>{if(active)setFailure(e instanceof Error?e.message:"发票加载失败")})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[canRead,direction,entityId,year,month,subjectState,assignment,search,page,pageSize,reload]);
  // A selection made under one filter must not silently survive a different scope.
  useEffect(()=>{setSelectedIds([])},[direction,entityId,year,month,subjectState,assignment,search]);
  // 按屏幕剩余高度设置每页行数；表格按实际列宽显示，列多时使用横向滚动条。
  // Measure the stable page container rather than the loading table.
  useEffect(()=>{
    const measure=()=>{
      const top=wrapRef.current?.getBoundingClientRect().top??100;
      setAutoRows(Math.max(5,Math.min(100,Math.floor((window.innerHeight-top-180)/39))));
    };
    measure();
    window.addEventListener("resize",measure);
    return ()=>window.removeEventListener("resize",measure);
  },[wrapRef]);
  useEffect(()=>{
    if(sizePinned)return;
    setPageSize(autoRows);
    setPage(1);
  },[autoRows,sizePinned]);

  const entityName=(id:number)=>entities.find(e=>e.id===id)?.name??`主体 #${id}`;
  const businessName=(id:number|null)=>id===null?"—":lines.find(b=>b.id===id)?.name??`业务 #${id}`;
  const isOffsetRow=(r:InvoiceDTO)=>r.red_offset_status==="full"||r.red_offset_status==="red";
  const itemSummary=(r:InvoiceDTO)=>r.lines.map(l=>l.item_name).filter(Boolean).join("；")||r.remark||"—";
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
    const calc = () => {
      const top = tableWrapRef.current?.getBoundingClientRect().top ?? 220;
      setTableMaxH(Math.max(260, Math.floor(window.innerHeight - top - 112)));
    };
    calc();
    const timer = window.setTimeout(calc, 80);
    window.addEventListener("resize", calc);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("resize", calc);
    };
  }, [tableWrapRef, selectedIds.length, loading]);

  useRowArrowNav(data.items, splitRow, setSplitRow, !!preview || !!face || !!subjectModalRow || !!previewEntry || uploadOpen || historyOpen || batchOpen);
  if(!canRead) return <Alert type="warning" showIcon message="当前账号无权读取完整财务发票清单" description="后续业务负责人通过本项目财务单据入口查看自己的分配记录。"/>;
  return <div ref={wrapRef} className="wos-locked-page" style={{minHeight:modH,overflow:"visible"}}>
    <div className="wos-page-header">
      <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
        <h1 className="wos-page-title" style={{margin:0}}>{title}</h1>
        {!loading&&!failure&&<Space size={4} wrap>
          <Tag color="blue" style={{marginInlineEnd:0}}>共 {data.scope_total}</Tag>
          <Tag color={data.unassigned?"red":"green"} style={{marginInlineEnd:0}}>未 {data.unassigned}</Tag>
          <Tag color="green" style={{marginInlineEnd:0}}>已 {data.scope_total-data.unassigned}</Tag>
          {canWrite&&<Tag color={selectedIds.length?"blue":"default"} style={{marginInlineEnd:0}}>选 {selectedIds.length}</Tag>}
        </Space>}
      </div>
      <div className="wos-header-actions">
        <Button onClick={()=>{localStorage.setItem(widthKey+".subject",showSubject?"hide":"show");setShowSubject(!showSubject)}}>{showSubject?"隐藏":"显示"}科目</Button>
        <RegisterColumnSettings columns={rawColumns} onChange={setRawColumns}
          options={RAW_INVOICE_COLUMNS.map(([value,label])=>({value,label}))} onReset={()=>setRawColumns(defaults)}/>
        <Button onClick={()=>setReload(n=>n+1)}>刷新</Button>
        <Button onClick={()=>void history()}>导入批次</Button><Button onClick={()=>onNavigate(`/evidence/files?category=${direction}`)}>原件中心</Button>
        {direction==="output"&&<Button onClick={()=>onNavigate(buildQuickInvoiceUrl({source:"销项发票台账"}))}>快速开票</Button>}
        {canWrite&&<Button type="primary" onClick={()=>{setImportEntries([]);setSelectedImport(undefined);setUploadEntity(entities.find(e=>e.id===entityId&&e.is_active)?.id??entities.find(e=>e.is_active)?.id);setUploadOpen(true)}}>导入{title}</Button>}
      </div>
    </div>
    <div className="card wos-locked-card" style={{padding:"8px 12px", marginTop:10, flex:"none",overflow:"visible"}}>
      <Space size={[6,6]} wrap align="center">
        <Select placeholder="全部主体" allowClear style={{width:155}} value={entityId} options={entities.map(e=>({value:e.id,label:e.name}))} onChange={v=>{setEntityId(v);setPage(1)}}/>
        <Select placeholder="年份" allowClear style={{width:95}} value={year} options={Array.from({length:30},(_,i)=>new Date().getFullYear()+1-i).map(y=>({value:y,label:`${y} 年`}))} onChange={v=>{setYear(v);setPage(1)}}/>
        <Select placeholder="月份" allowClear style={{width:85}} value={month} options={Array.from({length:12},(_,i)=>({value:i+1,label:`${i+1} 月`}))} onChange={v=>{setMonth(v);setPage(1)}}/>
        <Select style={{width:110}} value={assignment} options={[{value:"all",label:"全部归属"},{value:"unassigned",label:"未归属"},{value:"recorded",label:"已归属"}]} onChange={v=>{setAssignment(v);setPage(1)}}/>
        <Input.Search
          allowClear
          value={keyword}
          placeholder="关键词：号码/单位/开票内容"
          style={{width:220}}
          onChange={e=>{const v=e.target.value;setKeyword(v);if(!v){setSearch("");setPage(1)}}}
          onSearch={v=>{setSearch(v.trim());setPage(1)}}
        />
        <Select allowClear placeholder="科目状态" style={{width:125}} value={subjectState}
          onChange={v=>{setSubjectState(v);setPage(1);setSelectedIds([])}} options={["自动","指定","待确认","关联凭证"].map(value=>({value,label:value}))}/>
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
          <AccountChoice batch kind="invoice" ids={selectedIds.filter(id=>data.items.some(r=>r.id===id&&!r.journal_entry_id&&r.tax_status!=="void"))} options={accountOptions} notify={onNotify} refresh={()=>{setSelectedIds([]);setReload(n=>n+1)}}/>
          <Button type="primary" disabled={selectedIds.length===0||batchClear||!batchLineId} onClick={()=>{setBatchError("");setBatchOpen(true)}}>批量归属</Button>
          <Button danger disabled={selectedIds.length===0} onClick={()=>{setBatchClear(true);setBatchLineId(undefined);setBatchError("");setBatchOpen(true)}}>清除</Button>
          <Button onClick={selectPageRows} disabled={!data.items.some(r=>r.tax_status!=="void")}>全选本页</Button>
          {selectedIds.length>0&&<Button onClick={()=>setSelectedIds([])}>取消</Button>}
          <Tooltip title="可先按关键词筛选（支持发票号码、往来单位、开票内容/备注），再点「全选本页」批量归属；勾选跨页保留，单次最多 500 张。">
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
        }}
      />
      {failure&&<Alert style={{marginTop:10}} showIcon type="error" message="发票加载失败" description={failure} action={<Button size="small" onClick={()=>setReload(n=>n+1)}>重试</Button>}/>}
      {batchResult&&(batchResult.skipped.length>0)&&<Alert style={{marginTop:10}} closable onClose={()=>setBatchResult(null)} showIcon type="warning" message={`批量归属完成：成功 ${batchResult.updated} 张，跳过 ${batchResult.skipped.length} 张`} description={<div style={{maxHeight:120,overflow:"auto"}}>{batchResult.skipped.map(s=><div key={s.id}>发票 {s.invoice_no}：{s.reason==="VOID_INVOICE"?"作废发票不可调整归属":s.reason}</div>)}</div>}/>}
      {loading&&data.items.length===0&&<div role="status" aria-live="polite" style={{display:"grid",placeContent:"center",justifyItems:"center",gap:12,minHeight:180,flex:1,color:"var(--text-secondary)"}}><Spin size="large"/><span>正在加载发票数据，请稍候…</span></div>}
      {selectedIds.length>0&&(()=>{
        const pageSelected=data.items.filter(r=>selectedIds.includes(r.id));
        const netSum=pageSelected.reduce((acc,r)=>acc+Number(r.amount_excl_tax||0),0);
        const taxSum=pageSelected.reduce((acc,r)=>acc+Number(r.tax_amount||0),0);
        const grossSum=pageSelected.reduce((acc,r)=>acc+Number(r.total_amount||0),0);
        const fmt=(n:number)=>n.toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2});
        return <div style={{marginTop:8,padding:"6px 12px",background:"#eff6ff",border:"1px solid #bfdbfe",borderRadius:6,display:"flex",alignItems:"center",gap:8,flexWrap:"wrap",fontSize:12.5}}>
          <span style={{fontWeight:600,color:"var(--brand-primary)"}}>
            已选 {selectedIds.length} 张{pageSelected.length!==selectedIds.length?`（本页匹配 ${pageSelected.length} 张）`:""}
          </span>
          <Tag style={{marginInlineEnd:0}}>未税 ¥{fmt(netSum)}</Tag>
          <Tag style={{marginInlineEnd:0}}>税额 ¥{fmt(taxSum)}</Tag>
          <Tag color="blue" style={{marginInlineEnd:0}}>价税合计 ¥{fmt(grossSum)}</Tag>
        </div>;
      })()}
      <SplitDetailLayout
        open={!!splitRow}
        storageKey={`workos.invoice.${direction}.splitHeight`}
        onClose={()=>setSplitRow(null)}
        title={splitRow?(
          <Space size={8} wrap>
            <span>发票详情预览</span>
            <Tag color={splitRow.is_red?"red":"blue"}>{splitRow.is_red?"红字":"蓝字"}</Tag>
            <span>{splitRow.invoice_no}</span>
            <span style={{fontWeight:400,color:"#64748b"}}>{splitRow.issue_date} · {splitRow.counterparty_name||"—"} · ¥{splitRow.total_amount}</span>
          </Space>
        ):"发票详情预览"}
        extra={splitRow&&(
          <Space size={6} wrap>
            <Button size="small" type="primary" onClick={()=>void openFace(splitRow)}>票面 / 处理</Button>
            {canWrite&&splitRow.tax_status!=="void"&&(
              <Button size="small" onClick={()=>void openSplit(splitRow)}>分配业务线</Button>
            )}
            <Button size="small" onClick={()=>setSubjectModalRow(splitRow)}>AI推荐科目</Button>
            <Button size="small" onClick={()=>onNavigate("/treasury/bank")}>联查银行流水</Button>
            {splitRow.journal_entry_id&&(
              <Button size="small" onClick={()=>setPreviewEntry({id:splitRow.journal_entry_id!,entityId:splitRow.entity_id,period:splitRow.journal_entry_period_ym})}>
                联查凭证 {splitRow.journal_entry_no||`#${splitRow.journal_entry_id}`}
              </Button>
            )}
          </Space>
        )}
        detail={splitRow&&(
          <Space direction="vertical" size={8} style={{display:"flex"}}>
            <Descriptions size="small" column={4} bordered>
              <Descriptions.Item label="发票号码" span={2}>{splitRow.invoice_no}</Descriptions.Item>
              <Descriptions.Item label="开票日期 / 期间">{splitRow.issue_date}（{splitRow.period_ym}）</Descriptions.Item>
              <Descriptions.Item label="票种">{splitRow.invoice_type||"—"}</Descriptions.Item>
              <Descriptions.Item label={direction==="input"?"销售方":"购买方"} span={2}>{splitRow.counterparty_name||"—"}</Descriptions.Item>
              <Descriptions.Item label="所属业务">{businessName(splitRow.business_line_id)}</Descriptions.Item>
              <Descriptions.Item label="价税合计"><strong>¥{splitRow.total_amount}</strong>（税 ¥{splitRow.tax_amount}）</Descriptions.Item>
              <Descriptions.Item label="备注" span={4}>{splitRow.remark||"—"}</Descriptions.Item>
            </Descriptions>
            <Table<InvoiceLineDTO>
              size="small"
              rowKey="id"
              pagination={false}
              dataSource={splitRow.lines}
              columns={[
                {title:"行号",dataIndex:"line_no",width:58},
                {title:"货物或应税劳务/服务名称",dataIndex:"item_name"},
                {title:"税率",dataIndex:"tax_rate",width:86,render:(v:string)=>rateText(v)},
                {title:"未税金额",dataIndex:"amount_excl_tax",align:"right",width:110},
                {title:"税额",dataIndex:"tax_amount",align:"right",width:95},
                {title:"价税合计",dataIndex:"total_amount",align:"right",width:110},
              ]}
            />
          </Space>
        )}
      >
      {({bottomHeight})=>(
      <div ref={tableWrapRef} className="wos-invoice-register-table wos-locked-table-wrap" style={{marginTop:10,display:loading&&data.items.length===0?"none":"block",flex:"none",overflow:"visible"}}>
      <Table<InvoiceDTO> className="wos-table-compact" size="small" rowKey="id" loading={loading} dataSource={data.items} scroll={{x:"max-content",y:Math.max(200,tableMaxH-bottomHeight)}}
        rowSelection={canWrite?{
          selectedRowKeys:selectedIds,
          preserveSelectedRowKeys:true,
          onChange:keys=>setSelectedIds(keys as number[]),
          getCheckboxProps:r=>({disabled:r.tax_status==="void",name:r.invoice_no}),
        }:undefined}
        pagination={{current:page,pageSize,total:data.total,showSizeChanger:true,pageSizeOptions:pageSizeOptions,showTotal:n=>`共 ${n} 张`}}
        onChange={p=>{
          const nextSize=p.pageSize??pageSize;
          if(nextSize!==pageSize)setSizePinned(true);
          setPage(nextSize!==pageSize?1:p.current??1);
          setPageSize(nextSize);
        }}
        locale={{emptyText:failure?"读取失败":loading?"正在读取":"当前范围暂无发票台账数据"}}
        onRow={r=>({
          onClick:()=>setSplitRow(r),
          onDoubleClick:()=>void openFace(r),
          style:splitRow?.id===r.id?{background:"#e8f2ff",cursor:"pointer"}:{cursor:"pointer"},
        })}
        rowClassName={r=>isOffsetRow(r)?"wos-row-red-offset":r.red_offset_status==="partial"?"wos-row-red-partial":""}
        columns={[
          {title:heading("ownership","归属状态"),width:columnWidths.ownership,render:(_,r)=>ownership(r)},
          ...(showSubject?[{title:heading("account","会计科目"),width:columnWidths.account,
            render:(_:unknown,r:InvoiceDTO)=>{
              const booked=r.journal_entry_id
                ? (r.journal_entry_status==="posted"?"已过账 · ":"关联凭证 · ")+(r.booked_account_code?`${r.booked_account_code} ${r.booked_account_name??""}`:"多科目")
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
                ? `已记账 · ${cloudSubjects[0]}`
                : cloudSubjects.length>1
                  ? `已记账 · 多科目（${cloudSubjects.length}）`
                  : cloud?.subjects?.length || cloud?.voucher_context?.length
                    ? "已记账 · 柠檬云凭证"
                    : cloud?.group_match ? "已记账 · 汇总凭证" : "";
              const display=booked||reference||"未指定";
              const tip=booked||(cloudSubjects.length?`已记账科目：${cloudSubjects.join(" / ")}`:reference)||"未指定";
              return <div style={{display:"flex",alignItems:"center",gap:4}}>
                <span style={{flex:1,minWidth:0,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",color:display==="未指定"?"#8c8c8c":undefined}} title={tip}>{display}</span>
                <Button type="link" size="small" onClick={(e)=>{e.stopPropagation();setSubjectModalRow(r)}}>AI推荐科目</Button>
              </div>;
            }}]:[]),
          {title:heading("business","所属业务（可调整）"),width:columnWidths.business,render:(_,r)=>canWrite&&r.tax_status!=="void"&&(r.allocation_count??0)<2&&r.allocation_status!=="partial"&&r.allocation_status!=="invalid"?(
            <Select
              size="small"
              allowClear
              placeholder="未归属 · 点击选择"
              style={{width:"100%"}}
              loading={savingId===r.id}
              value={r.legacy_only?undefined:r.business_line_id??undefined}
              options={activeLines.map(l=>({value:l.id,label:l.name}))}
              onChange={v=>void changeBusinessLine(r,v)}
            />
          ):businessName(r.business_line_id)},
          {title:"操作",width:direction==="output"&&showRedRushAction?195:145,render:(_,r)=><Space size={0}>
            <Button size="small" type="link" disabled={!canWrite||r.tax_status==="void"} onClick={()=>void openSplit(r)}>分配/撤回</Button>
            <Button size="small" type="link" onClick={()=>void openFace(r)}>详情</Button>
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
            if(r.is_red){
              return <Tooltip title={r.original_invoice_no?`对冲蓝票：${r.original_invoice_no}`:"红字冲销"}><Tag color="red">红字冲销</Tag></Tooltip>;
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
              return <Tag color={color} style={{cursor:"pointer"}} onClick={()=>r.journal_entry_id&&setPreviewEntry({id:r.journal_entry_id,entityId:r.entity_id,period:r.journal_entry_period_ym})}>{r.journal_entry_no} · {stLabel}</Tag>;
            }
            const cloud=r.cloud_subject_snapshot;
            const refs=cloud?.voucher_context??[];
            if(refs.length||cloud?.group_match)return <Space size={2} wrap>
              {refs.map(v=><Button key={v.period+v.number} size="small" type="link" onClick={()=>setSubjectModalRow(r)}>柠檬云 {v.period} · {v.number}</Button>)}
              {!refs.length&&cloud?.group_match&&<Button size="small" type="link" onClick={()=>setSubjectModalRow(r)}>柠檬云 {cloud.group_match.voucher_no} · 汇总</Button>}
            </Space>;
            if(cloud?.memo_vouchers?.length)return <Button size="small" type="link" onClick={()=>setSubjectModalRow(r)}>柠檬云候选 · 待核实</Button>;
            return <span style={{color:"#8c8c8c"}}>未制证</span>;
          }},
          {title:heading("claim","业务认领"),width:columnWidths.claim,render:(_,r)=>{
            const claims=r.project_claims??[];
            const label:Record<string,string>={unassigned_business:"待分配业务",available:"待认领",claimed:"已认领",blocked_red:"待关联原蓝票",not_required:"无需认领"};
            const status=r.project_claim_status??"unassigned_business";
            return <Space size={4} wrap><Tag color={status==="claimed"?"green":status==="available"?"orange":"default"}>{label[status]??status}</Tag>{claims.map((c,i)=><Tooltip key={`${c.target_id}-${i}`} title={[c.name,c.claimed_at?.slice(0,10)].filter(Boolean).join(" · ")}><Tag color="blue">{c.code||c.name||"项目"}</Tag></Tooltip>)}</Space>;
          }},
          ...extraInvoiceColumns,
        ]}/>
      </div>
      )}
      </SplitDetailLayout>
    </div>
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
    <Modal open={!!preview} onCancel={()=>setPreview(null)} footer={<Button onClick={()=>setPreview(null)}>关闭</Button>} width={960} title={`${title} · 台账明细预览（非税务原件）`}>
      {preview&&<>
        <Space wrap>{ownership(preview)}<Tag>{entityName(preview.entity_id)}</Tag><Tag>{preview.invoice_type}</Tag><Tag color={preview.is_red?"red":"blue"}>{preview.is_red?"红字":"蓝字"}</Tag>{preview.evidence_file_id&&<a href={`/api/v1/evidence/files/${preview.evidence_file_id}/download`} target="_blank" rel="noreferrer">下载归档原件</a>}{preview.import_batch_id&&<Button type="link" onClick={()=>onNavigate(`/evidence/imports?batch=${preview.import_batch_id}`)}>导入批次</Button>}</Space>
        <p>发票号码：{preview.invoice_no}　开票日期：{preview.issue_date}　发票代码：{preview.invoice_code||"—"}</p>
        <p>{direction==="input"?"销售方":"购买方"}：{preview.counterparty_name||"—"}　币种：{preview.currency_code}　所属业务：{businessName(preview.business_line_id)}</p>
        {preview.is_red&&<p>原蓝字发票：{preview.original_invoice_no||"待关联核验"}</p>}
        {!preview.is_red&&(preview.red_offset_status==="full"||preview.red_offset_status==="partial")&&(
          <p style={{color:"#cf1322"}}>红冲状态：{preview.red_offset_status==="full"?"已全额红冲对冲":"部分红冲"}（已冲减 {preview.red_flushed_amount}，关联红票：{preview.red_offset_invoice_nos?.join(", ")||"—"}）</p>
        )}
        <Table<InvoiceLineDTO> size="small" rowKey="id" pagination={false} dataSource={preview.lines} columns={[
          {title:"行号",dataIndex:"line_no",width:65},{title:"货物或服务",dataIndex:"item_name"},{title:"税率（小数）",dataIndex:"tax_rate",width:125},{title:"未税金额",dataIndex:"amount_excl_tax",align:"right"},{title:"税额",dataIndex:"tax_amount",align:"right"},{title:"价税合计",dataIndex:"total_amount",align:"right"},
        ]}/>
        <p style={{textAlign:"right"}}>未税合计：{preview.amount_excl_tax}　税额：{preview.tax_amount}　<strong>价税合计：{preview.total_amount}</strong></p>
        <p>备注：{preview.remark||"—"}　账务关联金额：{preview.linked_subledger_total}（不等于实际付款）</p>
        {direction==="input"&&<p>认证状态：{taxLabels[preview.tax_status]??preview.tax_status}</p>}
        <Alert type="info" showIcon message="业务归属确认及项目内部归纳将在下一增量实现，此处不产生分配、过账或核销。"/>
      </>}
    </Modal>
    {splitModal&&<Modal
      open
      title={`分配 / 撤回归属 · ${splitModal.row.invoice_no}`}
      width={780}
      confirmLoading={splitModal.saving}
      onCancel={()=>{if(!splitModal.saving)setSplitModal(null)}}
      footer={<Space>
        <Button disabled={splitModal.saving} onClick={()=>setSplitModal(null)}>取消</Button>
        <Button danger disabled={splitModal.saving||splitModal.loading} onClick={()=>setSplitModal(p=>p?{...p,rows:[]}:null)}>清空全部（撤回）</Button>
        <Button type="primary" loading={splitModal.saving} disabled={splitModal.loading} onClick={()=>void submitSplit()}>确认保存</Button>
      </Space>}
    >
      <div style={{marginBottom:10,padding:"8px 12px",background:"#fafafa",borderRadius:6,fontSize:13}}>
        <div><strong>{direction==="input"?"销售方":"购买方"}：</strong>{splitModal.row.counterparty_name}　<strong>未税：</strong>{splitModal.row.amount_excl_tax}　<strong>税额：</strong>{splitModal.row.tax_amount}　<strong>价税合计：</strong>{splitModal.row.total_amount}</div>
        <div style={{marginTop:4}}><strong>开票内容：</strong>{itemSummary(splitModal.row)}</div>
      </div>
      {splitModal.error&&<Alert type="error" showIcon message={splitModal.error} style={{marginBottom:10}}/>}
      {splitModal.rows.map((item,idx)=><Space key={idx} style={{display:"flex",marginBottom:8}} wrap>
        <Select
          style={{width:240}}
          placeholder="选择归属业务线"
          value={item.target}
          options={lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name}))}
          onChange={v=>setSplitModal(p=>p?{...p,rows:p.rows.map((x,i)=>i===idx?{...x,target:v}:x)}:null)}
        />
        <Input style={{width:140}} value={item.net} placeholder="未税金额" onChange={e=>setSplitModal(p=>p?{...p,rows:p.rows.map((x,i)=>i===idx?{...x,net:e.target.value}:x)}:null)}/>
        <Input style={{width:120}} value={item.tax} placeholder="税额" onChange={e=>setSplitModal(p=>p?{...p,rows:p.rows.map((x,i)=>i===idx?{...x,tax:e.target.value}:x)}:null)}/>
        <Button danger onClick={()=>setSplitModal(p=>p?{...p,rows:p.rows.filter((_,i)=>i!==idx)}:null)}>移除</Button>
      </Space>)}
      <Button size="small" onClick={()=>setSplitModal(p=>p?{...p,rows:[...p.rows,{target:undefined,net:"",tax:"0"}]}:null)}>+ 增加拆分行</Button>
      <Input.TextArea rows={2} style={{marginTop:10}} value={splitModal.reason} placeholder="分配或撤回原因（必填）" onChange={e=>setSplitModal(p=>p?{...p,reason:e.target.value}:null)}/>
    </Modal>}
    <Modal open={batchOpen} title={batchClear?"批量清除归属":"批量设置归属"} onCancel={()=>{if(!batchBusy)setBatchOpen(false)}} onOk={()=>void submitBatch()} okText="确认执行" cancelText="取消" confirmLoading={batchBusy} okButtonProps={{danger:batchClear}} maskClosable={!batchBusy} closable={!batchBusy}>
      <Alert type={batchClear?"warning":"info"} showIcon message={batchClear?`将把已选 ${selectedIds.length} 张发票的归属清空为「未归属」。`:`将把已选 ${selectedIds.length} 张发票的归属设置为「${businessName(batchLineId??null)}」。`}/>
      <div style={{marginTop:12,fontSize:13,color:"#595959"}}>
        <div>· 每张发票写入一条审计日志，整批在同一个事务内提交，失败则全部不生效。</div>
        <div>· 作废发票会被跳过并在完成后列出。</div>
        <div>· 此操作同步业务发票池，不产生过账或核销。</div>
      </div>
      {batchError&&<Alert style={{marginTop:12}} type="error" showIcon message={batchError}/>}
    </Modal>
    {face&&<InvoicePreview key={face.row.id} data={face.data} loading={face.loading} error={face.error} close={()=>{if(!leaveDesk())return;faceReqRef.current++;setFace(null)}}
      project=""
      processing={<InvoiceProcessingPanel onGuard={(busy,dirty)=>{deskGuard.current={busy,dirty}}} direction={direction} onSplit={()=>void openSplit(face.row)} key={face.row.id+"-"+deskVersion} id={face.row.id} entityId={face.row.entity_id}
        invoiceNo={face.row.invoice_no} canWrite={canWrite} onChanged={()=>setReload(n=>n+1)}
        onCloud={setSubjectModalRow} onVoucher={(id,entity,period)=>setPreviewEntry({id,entityId:entity,period})}/>}
      actions={<>
        {face.row.evidence_file_id&&<a href={`/api/v1/evidence/files/${face.row.evidence_file_id}/download`} target="_blank" rel="noreferrer">下载归档原件</a>}
        {face.row.import_batch_id&&<Button size="small" onClick={()=>onNavigate(`/evidence/imports?batch=${face.row.import_batch_id}`)}>导入批次</Button>}
        <Button size="small" onClick={()=>setPreview(face.row)}>台账明细</Button>
        {([-1,1] as const).map(step=>{
          const pos=data.items.findIndex(x=>x.id===face.row.id);
          const next=pos<0?undefined:data.items[pos+step];
          return <Button key={step} size="small" disabled={!next} onClick={()=>{if(next&&leaveDesk()){setSplitRow(next);void openFace(next)}}}>{step<0?"上一张":"下一张"}</Button>
        })}
      </>}/>}
    <JournalVoucherPreviewModal entryId={previewEntry?.id??null} entityId={previewEntry?.entityId} period={previewEntry?.period} onClose={()=>setPreviewEntry(null)}/>
    <InvoiceVoucherSubjectModal
      invoice={subjectModalRow}
      direction={direction}
      accountOptions={accountOptions}
      canWrite={canWrite}
      onClose={()=>setSubjectModalRow(null)}
      onSaved={()=>{setReload(n=>n+1);refreshDesk(v=>v+1)}}
      onNotify={onNotify}
      onOpenVoucher={periodYm=>onNavigate(`/yct/accounting?tab=journals${periodYm?`&period=${periodYm}`:""}`)}
    />
  </div>;
}
