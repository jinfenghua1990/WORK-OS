import { FileDropZone, FileUploadButton } from "../../shared/components/FileUpload";
import { Alert, Button, Card, Col, Form, Input, Modal, Row, Select, Space, Table, Tabs, Tag, Upload } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiFetch, notifyIfSessionExpired } from "../../shared/api/client";
import { ContractGap, ContractProgress, type MeetingIssue } from "./MeetingDashboard";
import { ProjectCostPanel } from "./ProjectCostPanel";
import { ProjectOverviewPanel, type SessionItem } from "./ProjectOverviewPanel";
import { ProjectInvoiceLedger } from "./ProjectInvoiceLedger";
import { ExpenseTable } from "./ExpenseTable";
import { SharedInvoiceTable, type SharedInvoiceRecord } from "../../shared/components/SharedInvoiceTable";
import { ExpenseReferences } from "./ExpenseReferences";
import { ContractAttachments } from "./ContractAttachments";
import { OperatingReport } from "./OperatingReport";
import { CostClaimsPanel } from "./CostClaimsPanel";
import type { FinanceKind } from "./FinanceLinkCell";
import { AutoMatchModal } from "./AutoMatchModal";
import { buildQuickInvoiceUrl } from "../../shared/utils/quickInvoice";
import { detailRow, ScopedInvoicePreview } from "./DetailPreviews";
import { FinanceRecordDetail } from "./FinanceRecordDetail";
import { InvestorCashflowPanel } from "./InvestorCashflowPanel";
import { VerificationTag } from "./VerificationTag";
import { cats, categoryName, money, projectTypeLabel, statuses } from "./projectMeta";
import { l1Api, type PartyItem, type UserProfile } from "../../shared/api/l1";
import { InvoiceClaimModal } from "../../shared/components/InvoiceClaimModal";
import { extractContractFields } from "./contractPdfRecognition";
import { extractMeetingFields } from "./meetingRecognition";
import { toCents } from "../../shared/utils/money";

const base="/api/v1/projects/exhibitions";
const bridge="/api/v1/business-bridge";
const read=<T,>(path:string)=>apiFetch<T>(path);
const write=<T,>(path:string,data:unknown,method="POST")=>apiFetch<T>(path,{method,body:JSON.stringify(data)});
type Row=Record<string,unknown>;
const rowInvoices=(row:Row):Row[]=>row.kind==="invoice"?[row]:(Array.isArray(row.invoice_references)?row.invoice_references as Row[]:[]);
type Project={id:number;entity_id:number;business_line_id:number;project_no:string;name:string;status:string;city:string;venue:string;project_type:string;meeting_mode?:string|null;contract_amount?:string|null;note:string;starts_on:string|null;ends_on:string|null;start_time?:string|null;end_time?:string|null;customer_name?:string|null;association_name?:string|null;session_count?:number;sessions?:SessionItem[];target_id:number|null;permissions:Record<string,boolean>;budget_currency?:string;contract_income?:string;contract_expense?:string;contract_count?:number;invoice_count?:number;actual_expense?:string;budget_total?:string;budget_line_count?:number;accounting_currency?:string|null;accounting_revenue?:string|null;accounting_expense?:string|null;accounting_profit?:string|null;accounting_line_count?:number;entity_name?:string|null;owner_name?:string|null;owner_user_id?:number|null;created_at?:string};
type Scope={entity_id:number;entity_name:string;business_line_code:string;business_line_id:number;can_classify:boolean};
type SessionView={session:SessionItem;expenses:Row[];payments:Row[];project_income_contracts:Row[];project_income_payments:Row[];contracts:Row[];invoices:Row[];bank_transactions:Row[];reimbursements:Row[];summary:Record<string,string|number>};
const msg=(e:unknown)=>e instanceof Error?e.message:String(e);
const payer=[{value:"company",label:"公司支付"},{value:"project_fund",label:"项目资金支付"},{value:"employee",label:"个人垫付"},{value:"other",label:"其他"}];
const reimburse=[{value:"pending",label:"需要报销"},{value:"self_paid",label:"个人承担、不报销"}];
const payerLabels:Record<string,string>={company:"公司付款",project_fund:"项目资金",employee:"个人垫付",other:"其他"};
const options=(xs:Record<string,string>)=>Object.entries(xs).map(([value,label])=>({value,label}));
const weekdays=["周日","周一","周二","周三","周四","周五","周六"];
const weekdayOf=(value?:string|null)=>{if(!value)return "—";const d=new Date(String(value).slice(0,10)+"T00:00:00");return Number.isNaN(d.getTime())?"—":weekdays[d.getDay()]};
const timeOf=(value?:string|null)=>value?String(value).slice(0,5):"—";
const timeRangeOf=(row:{start_time?:string|null;end_time?:string|null})=>row.start_time||row.end_time?[timeOf(row.start_time),timeOf(row.end_time)].filter(v=>v!=="—").join(" - "):"—";
const placeText=(...values:(string|null|undefined)[])=>[...new Set(values.map(v=>String(v??"").trim()).filter(Boolean))].join(" · ");
const localDateKey=()=>{const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`};
function projectStatusView(project:Project){
  if(["settled","archived","cancelled"].includes(project.status))return {key:project.status,label:statuses[project.status]??project.status,color:project.status==="settled"?"green":"default",hint:""};
  const today=localDateKey();
  const start=project.starts_on??"";
  const end=project.ends_on??start;
  if(end&&end<today)return {key:"invoice_followup",label:"发票跟进",color:"red",hint:"会议已结束，请跟进发票及项目收尾"};
  if(start&&end&&start<=today&&today<=end)return {key:"meeting_active",label:"会议进行中",color:"green",hint:"会议日期在今天"};
  if(project.status==="preparing"&&start&&start>today){
    const days=Math.floor((Date.parse(`${start}T00:00:00Z`)-Date.parse(`${today}T00:00:00Z`))/86400000);
    if(days<=3)return {key:"preparing_urgent",label:"紧急筹备",color:"red",hint:`距离会议 ${days} 天`};
    if(days<=7)return {key:"preparing_soon",label:"临近筹备",color:"orange",hint:`距离会议 ${days} 天`};
    return {key:"preparing",label:"筹备",color:"blue",hint:`距离会议 ${days} 天`};
  }
  const colors:Record<string,string>={executing:"cyan",closing:"orange"};
  return {key:project.status,label:statuses[project.status]??project.status,color:colors[project.status]??"default",hint:""};
}
const projectStatusOptions=[
  {value:"preparing",label:"筹备"},{value:"preparing_soon",label:"临近筹备"},{value:"preparing_urgent",label:"紧急筹备"},
  {value:"meeting_active",label:"会议进行中"},{value:"invoice_followup",label:"发票跟进"},
  ...Object.entries(statuses).filter(([key])=>key!=="preparing").map(([value,label])=>({value,label})),
];
const tip=(text:string)=><span title={text}>{text}</span>;
const columns=(fields:[string,string][])=>fields.map(([dataIndex,title])=>({dataIndex,title,render:(v:unknown)=>v==null?"—":dataIndex==="category"||dataIndex==="budget_category"?categoryName(v):dataIndex==="tax_status"?({void:"作废",pending:"待确认",verified:"已核验"} as Record<string,string>)[String(v)]??String(v):String(v)}));
function decimalUnits(value:unknown):bigint{
  const raw=String(value??"0").trim();
  if(!raw)return 0n;
  const negative=raw.startsWith("-");
  const normalized=negative?raw.slice(1):raw;
  const [wholePart,fractionPart=""]=normalized.split(".");
  const units=BigInt(wholePart||"0")*10000n+BigInt((fractionPart+"0000").slice(0,4));
  return negative?-units:units;
}
function formatMoneyUnits(units:bigint):string{
  const negative=units<0n;
  const absolute=negative?-units:units;
  const cents=(absolute+50n)/100n;
  const whole=(cents/100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g,",");
  return (negative?"-":"")+whole+"."+(cents%100n).toString().padStart(2,"0");
}
function currencyTotals(rows:Project[],getCurrency:(row:Project)=>string|undefined,getValue:(row:Project)=>string|null|undefined):string{
  const totals=new Map<string,bigint>();
  for(const row of rows){
    const value=getValue(row);
    if(value===null||value===undefined||value==="")continue;
    const currency=getCurrency(row)||"未指定币种";
    totals.set(currency,(totals.get(currency)??0n)+decimalUnits(value));
  }
  return [...totals.entries()].sort(([a],[b])=>a.localeCompare(b,"zh-CN"))
    .map(([currency,value])=>currency+" "+formatMoneyUnits(value)).join(" / ")||"—";
}

export function ExhibitionWorkspace({currentUser,team=false,mode="management",hideTitle=false,embedded=false,initialProjectId,onNavigate}:{currentUser:UserProfile;team?:boolean;mode?:"management"|"settlement";hideTitle?:boolean;embedded?:boolean;initialProjectId?:number;onNavigate?:(path:string)=>void}){
  const [projects,setProjects]=useState<Project[]>([]);
  const [scopes,setScopes]=useState<Scope[]>([]);
  const [projectQuery,setProjectQuery]=useState("");
  const [statusFilter,setStatusFilter]=useState<string>();
  const [typeFilter,setTypeFilter]=useState<string>();
  const [dateFrom,setDateFrom]=useState("");
  const [dateTo,setDateTo]=useState("");
  const [ledgerPick,setLedgerPick]=useState<number[]>([]);
  const [notice,setNotice]=useState("");
  const [importing,setImporting]=useState(false);
  const [autoMatchOpen,setAutoMatchOpen]=useState(false);
  const [openProjectTabs,setOpenProjectTabs]=useState<number[]>([]);
  const [selected,setSelected]=useState<number>();
  const [entity,setEntity]=useState<number>();
  const [detail,setDetail]=useState<Project|null>(null);
  const [dashboardRevision,setDashboardRevision]=useState(0);
  const [sessionPick,setSessionPick]=useState<number|null>(null);
  const [sessionScope,setSessionScope]=useState<"all"|"public"|"session">("session");
  const [sessionView,setSessionView]=useState<SessionView|null>(null);
  const [sessionBusy,setSessionBusy]=useState(false);
  const issueRequest=useRef<AbortController|null>(null);
  const loadVersion=useRef(0);
  const [tab,setTab]=useState(mode==="settlement"?"operating-report":"overview");
  const [teamTab,setTeamTab]=useState("claims");
  const [data,setData]=useState<Row[]>([]);
  const [poolDirection,setPoolDirection]=useState<"input"|"output">("input");
  const [failure,setFailure]=useState("");
  const [saveNotice,setSaveNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const [modal,setModal]=useState<string|null>(null);
  const [form]=Form.useForm();
  const watchedKind=Form.useWatch("project_kind",form);
  const watchedStart=Form.useWatch("starts_on",form);
  const watchedSessionOn=Form.useWatch("session_on",form);
  const sessionList=detail?.sessions??[];
  const activeSession=sessionList.find(item=>item.id===sessionPick)??sessionList[0]??null;
  const lastAutoStart=useRef("");
  useEffect(()=>{
    if(modal!=="project"){lastAutoStart.current=watchedStart??"";return;}
    if(!watchedStart){lastAutoStart.current="";return;}
    const compact=String(watchedStart).replace(/-/g,"");
    const currentNo=String(form.getFieldValue("project_no")??"");
    if(!currentNo||/^ZH-\d{8}(-\d{2})?$/.test(currentNo)){
      form.setFieldValue("project_no","ZH-"+compact);
    }
    const currentEnd=form.getFieldValue("ends_on");
    if(!currentEnd||currentEnd===lastAutoStart.current){
      form.setFieldValue("ends_on",watchedStart);
    }
    lastAutoStart.current=String(watchedStart);
  },[watchedStart,modal,form]);
  const [contracts,setContracts]=useState<Row[]>([]);
  const [attachment,setAttachment]=useState<Row|null>(null);
  const [expenseReference,setExpenseReference]=useState<Row|null>(null);
  const [financeDetail,setFinanceDetail]=useState<{kind:"funding"|"payment";row:Row}|null>(null);
  const [invoicePreview,setInvoicePreview]=useState<string|null>(null);
  const [claimEditRow,setClaimEditRow]=useState<Row|null>(null);
  const [invoiceExpense,setInvoiceExpense]=useState<Row|null>(null);
  const [invoiceExpenseCategory,setInvoiceExpenseCategory]=useState("other");
  const [invoiceExpenseSessionId,setInvoiceExpenseSessionId]=useState<number|null>(null);
  const [expenses,setExpenses]=useState<Row[]>([]);
  const [payments,setPayments]=useState<Row[]>([]);
  const [contractParties,setContractParties]=useState<PartyItem[]>([]);
  const [contractPdfFile,setContractPdfFile]=useState<File|null>(null);
  const [pdfNotice,setPdfNotice]=useState("");
  const [contractText,setContractText]=useState("");
  const [meetingText,setMeetingText]=useState("");
  const [meetingNotice,setMeetingNotice]=useState("");
  const [meetingReading,setMeetingReading]=useState(false);
  const meetingReadVersion=useRef(0);
  const meetingManualFields=useRef(new Set<string>());
  const meetingAutoFields=useRef(new Set<string>());
  useEffect(()=>{
    if(modal!=="project"){
      meetingReadVersion.current++;
      setMeetingText("");setMeetingNotice("");setMeetingReading(false);
    }
  },[modal]);
  const [fundingParties,setFundingParties]=useState<PartyItem[]>([]);
  const [expensePayers,setExpensePayers]=useState<{id:number;name:string}[]>([]);
  const [users,setUsers]=useState<UserProfile[]>([]);
  const owner=currentUser.roles.includes("owner");
  const canFinance=currentUser.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r));
  const canCreate=owner||currentUser.roles.includes("ops_clerk");
  const closed=detail&&["settled","archived","cancelled"].includes(detail.status);
  const allowed=(area:string)=>!!detail?.permissions?.[area]&&!closed;
  const loadProjects=useCallback(async()=>{
    try {setProjects(await read<Project[]>(base+"/projects"));}catch(e){setFailure(msg(e))}
  },[]);
  useEffect(()=>{void loadProjects();read<Scope[]>(bridge+"/project/scopes").then(s=>{const list=s.filter(x=>x.business_line_code==="exhibition");setScopes(list);if(list.length>0)setEntity(list[0].entity_id)}).catch(e=>setFailure(msg(e)));l1Api.users().then(items=>setUsers(items.filter(u=>u.is_active))).catch(()=>{})},[loadProjects]);
  // 从会议日历弹窗进来时直接定位到指定项目，不显示会务清单列表
  const focusedProject=useRef<number|undefined>(undefined);
  useEffect(()=>{
    if(!initialProjectId||focusedProject.current===initialProjectId)return;
    if(!projects.some(item=>item.id===initialProjectId))return;
    focusedProject.current=initialProjectId;
    openProject(initialProjectId);
  },[initialProjectId,projects]);
  useEffect(()=>{loadVersion.current++;issueRequest.current?.abort();setDetail(null);setAttachment(null);setExpenseReference(null);setFinanceDetail(null);setInvoicePreview(null);setData([]);setContracts([]);setExpenses([]);setPayments([]);
    setSessionScope("session");setSessionPick(null);setSessionView(null);
    if(!selected)return;
    let active=true; read<Project>(base+"/projects/"+selected).then(d=>{if(active)setDetail(d)}).catch(e=>{if(active)setFailure(msg(e))});return()=>{active=false};
  },[selected]);
  const reload=useCallback(async()=>{
    const version=++loadVersion.current;
    const current=()=>version===loadVersion.current;
    setData([]);
    if(team&&!entity||!team&&!detail){setBusy(false);return;}
    setBusy(true);setFailure("");
    try{
      if(team){const rows=await read<Row[]>(base+"/expenses?scope=team&entity_id="+entity);if(current())setData(rows);return;}
      const businessTab=tab==="income"||tab==="expense";
      const invoiceTab=tab==="invoices-input"||tab==="invoices-output"||businessTab;
      if(!detail||tab==="operating-report"||tab==="overview"||tab==="items"||tab==="costs")return;
      const path=base+"/projects/"+detail.id;
      if(tab==="sessions"){
        const [rows,invoices,projectContracts,projectPayments]=await Promise.all([
          read<Row[]>(base+"/expenses?project_id="+detail.id),
          read<Row[]>(path+"/invoices"),
          read<Row[]>(path+"/contracts"),
          read<Row[]>(path+"/payments"),
        ]);
        if(current()){setExpenses(rows);setData(invoices);setContracts(projectContracts);setPayments(projectPayments)}
        return;
      }
      const rows=await read<Row[]>(invoiceTab?path+"/invoices":tab==="expenses"?base+"/expenses?project_id="+detail.id:path+"/"+tab);
      if(!current())return;
      setData(rows);
      if(tab==="contracts"){setContracts(rows);}
      if(invoiceTab||tab==="payments"){
        const list=await read<Row[]>(path+"/contracts");
        if(!current())return;
        setContracts(list);
      }
      if(invoiceTab){
        if(businessTab){const list=await read<Row[]>(path+"/payments");if(!current())return;setPayments(list);}
        const list=await read<Row[]>(base+"/expenses?project_id="+detail.id);
        if(!current())return;
        setExpenses(list);
      }
    }catch(e){if(current())setFailure(msg(e))}finally{if(current())setBusy(false)}
  },[team,entity,detail,tab,poolDirection]);
  useEffect(()=>{void reload()},[reload]);
  const sessionId=activeSession?.id??null;
  useEffect(()=>{
    if(tab!=="sessions"||sessionScope!=="session"||!detail||!sessionId){setSessionView(null);return;}
    let active=true;setSessionBusy(true);
    read<SessionView>(base+"/projects/"+detail.id+"/sessions/"+sessionId+"/overview")
      .then(view=>{if(active)setSessionView(view)})
      .catch(e=>{if(active)setFailure(msg(e))})
      .finally(()=>{if(active)setSessionBusy(false)});
    return()=>{active=false};
  },[tab,detail,sessionId,sessionScope,dashboardRevision]);
  const sessionOptions=sessionList.map(item=>({value:item.id,label:item.session_on+"（"+weekdayOf(item.session_on)+"）"+(item.city?" · "+item.city:"")}));
  const sessionExpenses=sessionView?.expenses??[];
  const linkedSessionPayments=new Set(sessionExpenses.flatMap(row=>((row.payment_ids??[]) as number[]).map(Number)));
  const linkedSessionClaims=new Set(sessionExpenses.flatMap(row=>((row.invoice_references??[]) as Row[]).map(invoice=>Number(invoice.claim_id))));
  const sessionOutflowRows:Row[]=[
    ...sessionExpenses.map(row=>({kind:"expense",...row})),
    ...(data.filter(row=>row.direction==="input"&&row.expense_id==null&&(!row.contract_id||contracts.find(c=>Number(c.id)===Number(row.contract_id))?.direction==="expense")&&!linkedSessionClaims.has(Number(row.claim_id))).map(row=>({kind:"invoice",...row}))),
    ...((sessionView?.payments??[]).filter(row=>row.direction==="out"&&!linkedSessionPayments.has(Number(row.id))).map(row=>({kind:"payment",...row}))),
  ];
  function applyContractText(text:string){
    const fields=extractContractFields(text);
    if(Object.keys(fields).length){form.setFieldsValue(fields);setPdfNotice("已提取 "+Object.keys(fields).length+" 项，请核对；其他字段可继续补充。")}
    else setPdfNotice(text.trim()?"暂未提取到可填字段，已有内容不会清空，可手动填写。":"");
  }
  function applyMeetingText(text:string){
    const extracted=extractMeetingFields(text);
    const update:Record<string,string>={};
    for(const [key,value] of Object.entries(extracted)){
      const current=form.getFieldValue(key);
      if(!meetingManualFields.current.has(key)&&(!current||key==="project_kind"||meetingAutoFields.current.has(key))){
        update[key]=value;meetingAutoFields.current.add(key);
      }
    }
    if(Object.keys(update).length){
      form.setFieldsValue(update);
      setMeetingNotice("已识别 "+Object.keys(update).length+" 项，请检查后再保存；已填写的内容会保留。");
    }else setMeetingNotice(text.trim()?"没有新的可填字段，请检查文字或手动填写。":"");
  }
  async function readMeetingWord(file:File){
    if(!file.name.toLowerCase().endsWith(".docx")){setMeetingNotice("请选择 .docx 文件，旧版 .doc 请先另存为 .docx。");return}
    if(file.size>10*1024*1024||!file.size){setMeetingNotice("Word 文件需非空且不超过 10 MB。");return}
    const version=++meetingReadVersion.current;
    setMeetingReading(true);setMeetingNotice("");
    try{
      const mammoth=await import("mammoth/mammoth.browser");
      const result=await mammoth.extractRawText({arrayBuffer:await file.arrayBuffer()});
      if(version!==meetingReadVersion.current)return;
      setMeetingText(result.value);applyMeetingText(result.value);
    }catch{if(version===meetingReadVersion.current)setMeetingNotice("无法读取该 Word 文件，请检查是否损坏或加密。")}
    finally{if(version===meetingReadVersion.current)setMeetingReading(false)}
  }
  useEffect(()=>{
    if(modal!=="project"||!meetingText.trim())return;
    const timer=window.setTimeout(()=>applyMeetingText(meetingText),600);
    return ()=>window.clearTimeout(timer);
  },[meetingText,modal]);
  function attachContractPdf(file:File){
    if(file.type!=="application/pdf"&&!file.name.toLowerCase().endsWith(".pdf")){setFailure("请选择 PDF 文件作为合同原件");return}
    if(file.size>30*1024*1024){setFailure("PDF 文件不能超过 30 MB");return}
    setFailure("");setContractPdfFile(file);setPdfNotice("已添加合同原件，保存合同后将归档。文件内容不会自动识别。")
  }
  function open(kind:string,initial:Row={}){
    form.resetFields();
    if(kind==="project"){meetingReadVersion.current++;meetingManualFields.current.clear();meetingAutoFields.current.clear();setMeetingText("");setMeetingNotice("");setMeetingReading(false);}
    const writableScopes=scopes.filter(s=>owner||s.can_classify);
    const defaultEntityId=writableScopes[0]?.entity_id??scopes[0]?.entity_id;
    form.setFieldsValue(kind==="project"?{project_kind:"meeting_offline",...(defaultEntityId!==undefined?{entity_id:defaultEntityId}:{}),...initial}:kind==="contract"?{contract_no:detail?.project_no,...initial}:initial);
    if(kind==="contract"||kind==="contract-edit"){setContractPdfFile(null);setPdfNotice("");setContractText("");}
    setModal(kind);
    if((kind==="funding"||kind==="funding-edit")&&canFinance){setFundingParties([]);l1Api.parties().then(items=>setFundingParties(items.filter(p=>p.is_active&&(p.entity_id==null||p.entity_id===detail?.entity_id)))).catch(e=>setFailure(msg(e)))}
    if((kind==="contract"||kind==="contract-edit")&&detail){setContractParties([]);l1Api.parties().then(items=>setContractParties(items.filter(p=>p.is_active&&(p.entity_id==null||p.entity_id===detail.entity_id)))).catch(e=>setFailure(msg(e)))}
    if(kind==="expense"){
      setExpensePayers([]);
      const path=team?base+"/cost-claims/people?entity_id="+entity:base+"/projects/"+detail?.id+"/expense-payers";
      read<{id:number;name:string}[]>(path).then(setExpensePayers).catch(e=>setFailure(msg(e)));
    }
  }
  function projectPayload(v:Row):Row{
    const {project_kind,...rest}=v;
    const kind=String(project_kind??"meeting_offline");
    return {...rest,project_type:kind==="activity"?"activity":kind==="exhibition"?"exhibition":"meeting",
      meeting_mode:kind==="meeting_online"?"online":kind==="meeting_offline"?"offline":null,
      starts_on:v.starts_on||null,ends_on:v.ends_on||null,start_time:v.start_time||null,end_time:v.end_time||null};
  }
  async function save(){
    let saveWarning="";
    try{
      const v=await form.validateFields();
      setBusy(true);setFailure("");setSaveNotice("");
      if(modal==="project"){
        const payload:Row=projectPayload(v);
        if(payload.contract_amount===""||payload.contract_amount==null)delete payload.contract_amount;
        const p=await write<Project>(base+"/projects",payload);await loadProjects();setOpenProjectTabs(prev=>prev.includes(p.id)?prev:[...prev,p.id]);setSelected(p.id);
      }else if(modal==="project-edit"&&detail){
        const payload:Row=projectPayload(v);
        if(payload.contract_amount===""||payload.contract_amount==null)delete payload.contract_amount;
        await write(base+"/projects/"+detail.id,payload,"PUT");
        setDetail(await read<Project>(base+"/projects/"+detail.id));await loadProjects();
      }else if(modal==="release"&&detail){
        await write(bridge+"/project/allocations/"+v.allocation_id+"/release",{entity_id:detail.entity_id,business_line_id:detail.business_line_id,target_id:detail.target_id,reason:v.reason});
      }else if(modal==="link"&&detail){
        await write(base+"/projects/"+detail.id+"/invoices/"+v.claim_id,{contract_id:v.contract_id??null,expense_id:v.expense_id??null,note:v.note??""},"PUT");
      }else if(modal==="expense"){
        const {payer_user_id,...rest}=v;
        await write(base+"/expenses",{...rest,entity_id:team?entity:detail?.entity_id,project_id:team?null:detail?.id,
          reimbursement_status:v.payer_type==="employee"?v.reimbursement_status:"none",payer_user_id:v.payer_type==="employee"&&payer_user_id?Number(payer_user_id):null});
      }else if(detail&&modal==="budget"){
        await write(base+"/projects/"+detail.id+"/budgets",{lines:[v]},"PUT");
      }else if(detail&&(modal==="contract"||modal==="contract-edit")){
        const role=String(v.contract_role);
        const {id,party_name:_partyName,party_tax_id:_partyTaxId,...values}=v;
        const partyName=String(v.party_name??"").trim();
        const taxId=String(v.party_tax_id??"").trim();
        if(!partyName||!taxId)throw new Error("请填写合同往来单位和税号");
        const normalizedTaxId=taxId.replace(/[^A-Za-z0-9]/g,"").toUpperCase();
        if(!normalizedTaxId)throw new Error("请输入有效税号");
        let partyId:number|null=null;
        const existingByTax=contractParties.find(p=>p.is_active&&(p.entity_id==null||p.entity_id===detail.entity_id)&&(p.normalized_tax_id||p.tax_id?.replace(/[^A-Za-z0-9]/g,"").toUpperCase())===normalizedTaxId);
        if(existingByTax&&existingByTax.name.trim().toLocaleLowerCase()!==partyName.toLocaleLowerCase())throw new Error("该税号已登记为「"+existingByTax.name+"」，请核对单位名称或税号");
        const party=existingByTax??await l1Api.createParty({entity_id:detail.entity_id,code:"EXH-"+Date.now().toString(36).toUpperCase()+"-"+Math.random().toString(36).slice(2,6).toUpperCase(),name:partyName,tax_id:taxId,party_roles:[role==="expense"?"supplier":"customer"],default_currency:"CNY"});
        partyId=party.id;
        if(!existingByTax)setContractParties(prev=>[party,...prev]);
        const result=await write<Row[]>(modal==="contract-edit"?base+"/contracts/"+id:base+"/projects/"+detail.id+"/contracts",{...values,party_id:partyId,signed_on:v.signed_on||null,direction:role==="expense"?"expense":"income",
          parent_contract_id:role==="income_amendment"?Number(v.parent_contract_id):null},modal==="contract-edit"?"PUT":"POST");
        const savedContract=modal==="contract-edit"?{id:Number(id)}:result.find(r=>!contracts.some(c=>c.id===r.id));
        if(modal==="contract"&&savedContract)setAttachment(savedContract);
        if(contractPdfFile&&savedContract){
          try{
            const fd=new FormData();fd.append("file",contractPdfFile);
            const uploadUrl=base+"/contracts/"+String(savedContract.id)+"/attachments";
            const response=await fetch(uploadUrl,{method:"POST",credentials:"include",body:fd});
            notifyIfSessionExpired(response.status,uploadUrl);
            if(!response.ok){
              const err=await response.json().catch(()=>({})) as {message?:string;detail?:string};
              throw new Error(err.message||err.detail||`HTTP ${response.status}`);
            }
          }catch(uploadErr){
            const reason=uploadErr instanceof Error&&uploadErr.message?`（${uploadErr.message}）`:"";
            saveWarning=`合同已保存，但 PDF 原件归档失败${reason}；请在合同附件中重新上传。`;
          }
        }else if(contractPdfFile){saveWarning="合同已保存，但未能确认合同编号，PDF 原件未归档；请在合同附件中重新上传。";}
      }else if(detail&&modal==="payment"){
        await write(base+"/projects/"+detail.id+"/payments",v);
      }else if(detail&&modal==="funding"){
        await write(base+"/projects/"+detail.id+"/fundings",{...v,receipts:[]});
      }else if(detail&&modal==="funding-edit"){
        const {id,...values}=v;
        await write(base+"/fundings/"+id,values,"PUT");
      }else if(detail&&modal==="task"){
        await write(base+"/projects/"+detail.id+"/tasks",v);
      }else if(detail&&modal==="session"){
        await write(base+"/projects/"+detail.id+"/sessions",{...v,start_time:v.start_time||null,end_time:v.end_time||null});
      }else if(detail&&modal==="session-edit"){
        const {id,...values}=v;
        await write(base+"/projects/"+detail.id+"/sessions/"+id,{...values,start_time:v.start_time||null,end_time:v.end_time||null},"PUT");
      }
      setModal(null);setDashboardRevision(n=>n+1);await reload();await loadProjects();if(detail)setDetail(await read<Project>(base+"/projects/"+detail.id));
      if(saveWarning)setSaveNotice(saveWarning);
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  async function registerInvoiceExpense(){
    if(!detail||!invoiceExpense)return;
    setBusy(true);setFailure("");
    try{
      await write(base+"/projects/"+detail.id+"/invoices/"+String(invoiceExpense.claim_id)+"/register-expense",{category:invoiceExpenseCategory,...(invoiceExpenseSessionId?{session_id:invoiceExpenseSessionId}:{})});
      setInvoiceExpense(null);setInvoiceExpenseSessionId(null);setDashboardRevision(n=>n+1);await reload();await loadProjects();
      setNotice("已将发票按含税金额登记为项目支出；银行流水和报销核销仍需按实际记录核对。");
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  async function updateTaskStatus(taskId:number,status:string){
    setBusy(true);setFailure("");
    try{
      const rows=await write<Row[]>(base+"/tasks/"+taskId,{status},"PUT");
      setData(rows);setDashboardRevision(n=>n+1);
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  async function removeTask(taskId:number){
    setBusy(true);setFailure("");
    try{
      await write(base+"/tasks/"+taskId,{},"DELETE");
      await reload();setDashboardRevision(n=>n+1);
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  async function removeSession(sessionId:number){
    if(!detail)return;
    setBusy(true);setFailure("");
    try{
      await write(base+"/projects/"+detail.id+"/sessions/"+sessionId,{},"DELETE");
      setDetail(await read<Project>(base+"/projects/"+detail.id));await loadProjects();
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  const expenseCanWrite=team?(owner||canFinance||scopes.some(s=>s.entity_id===entity&&s.can_classify)):allowed("expense");
  function showFinance(kind:Exclude<FinanceKind,"payout">,row:Row){if(kind==="expense")setExpenseReference(row);else setFinanceDetail({kind,row})}
  function patchRow(_row:Row){setDashboardRevision(n=>n+1);void reload();void loadProjects()}
  function changeTab(value:string){
    const next=mode==="management"?({contracts:"income",payments:"income","project-invoices":"sessions","invoices-input":"sessions","invoices-output":"sessions",expenses:"sessions",expense:"sessions",costs:"sessions"} as Record<string,string>)[value]??value:value;
    setTab(next);
    if(next==="invoices-input"||next==="expense")setPoolDirection("input");
    if(next==="invoices-output"||next==="income")setPoolDirection("output");
  }
  function openProject(id:number){
    setOpenProjectTabs(prev=>prev.includes(id)?prev:[...prev,id]);
    setSelected(id);
    setTab(mode==="settlement"?"operating-report":"overview");
  }
  function closeProjectTab(key:string){
    const id=Number(key);
    setOpenProjectTabs(prev=>{
      const next=prev.filter(value=>value!==id);
      if(selected===id){
        const fallback=next[next.length-1];
        setSelected(fallback);
        if(!fallback)setDetail(null);
        setTab(mode==="settlement"?"operating-report":"overview");
      }
      return next;
    });
  }
  async function openIssue(issue:MeetingIssue){
    if(!detail)return;
    issueRequest.current?.abort();const c=new AbortController();issueRequest.current=c;
    setFailure("");
    try{
      if(issue.record_type==="invoice_claim"){changeTab("project-invoices");setInvoicePreview(base+"/projects/"+detail.id+"/invoice-preview/"+issue.record_id);return}
      if(issue.record_type==="contract"){setAttachment({id:issue.record_id,name:issue.reference});return}
      if(!["expense","payment","funding"].includes(issue.record_type))return;
      const kind=issue.record_type as "expense"|"payment"|"funding";
      const r=await apiFetch<Row>(base+"/"+({expense:"expenses",payment:"payments",funding:"fundings"}[kind])+"/"+issue.record_id+"/detail",{signal:c.signal});
      if(!c.signal.aborted)showFinance(kind,r);
    }catch(e){if(!c.signal.aborted)setFailure(msg(e))}
  }
  const claimPath=(row:Row)=>base+"/projects/"+detail?.id+"/invoice-preview/"+row.claim_id;
  const invoiceRows=data.filter(r=>String(r.direction)===poolDirection);
  const fields:Record<string,[string,string][]>={
    contracts:[["contract_no","合同编号"],["name","合同名称"],["contract_role_label","合同类型"],["parent_contract_no","所属主合同"],["gross_amount","合同金额"],["status","状态"]],
    budgets:[["category","费用类别"],["budget_total","预算"],["committed_amount","合同承诺"],["actual_amount","已登记费用"],["remaining","余额"]],
    fundings:[["investor_name","出资人"],["committed_amount","承诺投入"],["verified_amount","真实到账"],["verified_outstanding","未到账认缴"],["principal_return_verified","已退本金"],["remaining_principal","未退本金"],["profit_distribution_verified","已核对利润分配"],["payout_pending_count","待核对付款"]],
    payments:[["id","记录 ID"],["paid_on","日期"],["direction","收付方向"],["amount","金额"],["counterparty","往来单位"],["payer_type","付款来源"]],
    expenses:[["incurred_on","日期"],["description","用途"],["category","费用类别"],["amount","金额"],["payer_type","付款来源"],["payer_user_name","垫付人"],["reimbursement_status","原业务报销登记"],["verified_amount","实际核销金额"]],
    tasks:[["title","任务"],["due_on","期限"],["status","状态"]],
    members:[["display_name","成员"],["role","角色"]],
  };
  function financeColumns(kind:"funding"|"payment"){
    return [...columns(fields[kind==="funding"?"fundings":"payments"]),
      {title:"财务核对",render:(_:unknown,r:Row)=><Tag color={["verified","reimbursed"].includes(String(r.finance_state))?"green":"orange"}>{({verified:"已核对",reimbursed:"已报销",unmatched:"待核对",not_requested:"无需报销",self_paid:"个人承担",awaiting_submission:"待提交",pending_approval:"待审核",awaiting_payment:"待支付",partial_settlement:"部分核销",invalid:"需复核",needs_review:"需复核"} as Record<string,string>)[String(r.finance_state)]??"待核对"}</Tag>},
      {title:"操作",render:(_:unknown,r:Row)=><Space size={4}>
        <Button size="small" onClick={()=>showFinance(kind,r)}>详情</Button>
        {onNavigate&&kind==="payment"&&String(r.direction)==="in"&&<Button size="small" type="link" onClick={e=>{e.stopPropagation();onNavigate(buildQuickInvoiceUrl({contract:String(detail?.project_no??""),buyer:String(r.counterparty??""),total:String(r.amount??""),source:"会务收款"}))}}>快速开票</Button>}
      </Space>} ];
  }
  const label=team?"团队与个人费用":mode==="settlement"?"项目结算":"会务清单";
  const scopedExpenses=expenses.filter(row=>sessionScope==="public"?row.session_id==null:true);
  const sessionExpenseTotals=useMemo(()=>{
    const sum=(rows:Row[],field:string)=>formatMoneyUnits(rows.reduce((total,row)=>total+decimalUnits(row[field]),0n));
    const pendingPeople=new Set(scopedExpenses.filter(row=>row.payer_type==="employee"&&row.reimbursement_status!=="self_paid"&&row.finance_state!=="reimbursed")
      .map(row=>String(row.payer_user_id??row.payer_user_name??row.id)));
    const categories=new Map<string,Row>();
    for(const row of scopedExpenses){
      const key=String(row.category??"other");
      const item=categories.get(key)??{category:key,amount:0n,company:0n,personal:0n};
      item.amount=(item.amount as bigint)+decimalUnits(row.amount);
      if(row.payer_type==="employee")item.personal=(item.personal as bigint)+decimalUnits(row.amount);
      else item.company=(item.company as bigint)+decimalUnits(row.amount);
      categories.set(key,item);
    }
    return {
      total:sum(scopedExpenses,"amount"),paid:formatMoneyUnits(scopedExpenses.reduce((total,row)=>total+decimalUnits(row.paid_amount)+decimalUnits(row.self_paid_amount),0n)),
      companyPending:sum(scopedExpenses.filter(row=>row.payer_type!=="employee"),"unpaid_amount"),
      personalPending:sum(scopedExpenses.filter(row=>row.payer_type==="employee"&&row.reimbursement_status!=="self_paid"),"unpaid_amount"),
      people:pendingPeople.size,
      categories:[...categories.values()].map(row=>({category:row.category,amount:formatMoneyUnits(row.amount as bigint),company:formatMoneyUnits(row.company as bigint),personal:formatMoneyUnits(row.personal as bigint)})),
    };
  },[scopedExpenses]);
  const visibleProjects=useMemo(()=>projects.filter(p=>{
    const q=projectQuery.trim().toLowerCase();
    const matchesText=!q||(p.project_no+" "+p.name+" "+p.city+" "+p.venue+" "+(p.customer_name??"")+" "+(p.association_name??"")+" "+(p.entity_name??"")+" "+(p.owner_name??"")).toLowerCase().includes(q);
    const start=p.starts_on??"";
    const end=p.ends_on??start;
    const rangeStart=start||end;
    const rangeEnd=end||start;
    const inRange=(!dateFrom&&!dateTo)||!!rangeStart&&!!rangeEnd&&(!dateFrom||rangeEnd>=dateFrom)&&(!dateTo||rangeStart<=dateTo);
    return matchesText&&inRange&&(!statusFilter||projectStatusView(p).key===statusFilter)&&(!typeFilter||p.project_type===typeFilter);
  }),[projects,projectQuery,statusFilter,typeFilter,dateFrom,dateTo]);
  const ledgerTotals=useMemo(()=>({
    count:visibleProjects.length,
    contract:currencyTotals(visibleProjects,p=>p.budget_currency,p=>p.contract_income??"0"),
    actual:currencyTotals(visibleProjects,p=>p.budget_currency,p=>p.actual_expense??"0"),
  }),[visibleProjects]);
  function parseCsv(text:string){
    const rows:string[][]=[];let row:string[]=[];let cell="";let quoted=false;
    const clean=text.replace(/^\ufeff/,"");
    for(let i=0;i<clean.length;i++){
      const ch=clean[i];
      if(quoted){if(ch==='"'){if(clean[i+1]==='"'){cell+='"';i++;}else quoted=false;}else cell+=ch;continue;}
      if(ch==='"'){quoted=true;continue;}
      if(ch===","){row.push(cell);cell="";continue;}
      if(ch==="\n"||ch==="\r"){if(ch==="\r"&&clean[i+1]==="\n")i++;row.push(cell);rows.push(row);row=[];cell="";continue;}
      cell+=ch;
    }
    if(cell||row.length){row.push(cell);rows.push(row);}
    return rows.filter(r=>r.some(v=>v.trim()));
  }
  function exportLedger(){
    const header=["项目状态","会议编号","日期","星期","开始时间","结束时间","场次","地点 / 线上平台","会议名称","客户名称","协会名称","会议形式","合同金额","已支出金额","合同数量","已关联发票","备注"];
    const source=ledgerPick.length?visibleProjects.filter(p=>ledgerPick.includes(p.id)):visibleProjects;
    const lines=source.map(p=>{
      return [projectStatusView(p).label,p.project_no,p.starts_on??"",weekdayOf(p.starts_on),timeOf(p.start_time),timeOf(p.end_time),p.session_count??0,placeText(p.city,p.venue),p.name,p.customer_name??"",p.association_name??"",projectTypeLabel(p.project_type,p.meeting_mode),p.contract_income??"0",p.actual_expense??"0",p.contract_count??0,p.invoice_count??0,p.note??""];
    });
    const safeCell=(c:unknown)=>{const s=String(c??"");const guarded=/^[\s]*[=+\-@]/.test(s)?`'${s}`:s;return `"${guarded.replace(/"/g,'""')}"`;};
    const csv=[header,...lines].map(r=>r.map(safeCell).join(",")).join("\r\n");
    const url=URL.createObjectURL(new Blob(["\ufeff"+csv],{type:"text/csv;charset=utf-8;"}));
    const link=document.createElement("a");link.href=url;link.download="会务清单.csv";link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
    setNotice(`已导出 ${source.length} 个项目`);
  }
  async function importLedger(file:File){
    setImporting(true);setFailure("");setNotice("");
    try{
      const rows=parseCsv(await file.text());
      if(rows.length<2)throw new Error("CSV 至少需要表头和一行数据");
      const head=rows[0].map(h=>h.trim());
      const at=(name:string,row:string[])=>row[head.indexOf(name)]?.trim()??"";
      const toTime=(value:string)=>{const m=value.match(/^(\d{1,2}):(\d{2})/);return m?m[1].padStart(2,"0")+":"+m[2]:null};
      const existingProjects=await read<Project[]>(base+"/projects");
      setProjects(existingProjects);
      const existingNos=new Set(existingProjects.map(p=>String(p.entity_id)+":"+p.project_no));
      let created=0;const failed:string[]=[];
      for(const row of rows.slice(1)){
        const name=at("会议名称",row)||at("项目名称",row);
        if(!name){failed.push("存在缺少会议名称的行");continue;}
        const entityNameFromFile=at("经营主体",row);
        const entity=scopes.find(s=>s.entity_name===entityNameFromFile)??(scopes.length===1?scopes[0]:undefined);
        if(!entity){failed.push(name+"：经营主体无法唯一匹配");continue;}
        const projectNo=at("会议编号",row)||at("项目编号",row);
        if(projectNo&&existingNos.has(String(entity.entity_id)+":"+projectNo)){failed.push(name+"：会议编号已存在，未重复导入");continue;}
        const typeValue=at("项目类型",row);
        const budgetCurrency=(at("预算币种",row)||"CNY").toUpperCase();
        if(!/^[A-Z]{3}$/.test(budgetCurrency)){failed.push(name+"：预算币种必须为三位字母代码");continue;}
        const mode=at("会议形式",row);
        const ownerName=at("负责人",row);
        const ownerUser=ownerName?users.find(u=>u.display_name===ownerName||u.username===ownerName):undefined;
        const startDate=at("日期",row)||at("开始日期",row);
        try{
          await write(base+"/projects",{entity_id:entity.entity_id,name,project_no:projectNo||null,budget_currency:budgetCurrency,
            project_type:typeValue==="活动"?"activity":typeValue==="历史会务"||typeValue==="展会"?"exhibition":"meeting",
            meeting_mode:mode.includes("线上")?"online":mode.includes("线下")?"offline":undefined,
            customer_name:at("客户名称",row),association_name:at("协会名称",row),owner_user_id:ownerUser?.id??null,
            city:at("城市",row),venue:at("地点 / 线上平台",row)||at("酒店 / 会场",row)||at("举办地点",row),
            starts_on:startDate||null,ends_on:at("结束日期",row)||startDate||null,
            start_time:toTime(at("开始时间",row)),end_time:toTime(at("结束时间",row)),note:at("备注",row)});
          if(projectNo)existingNos.add(String(entity.entity_id)+":"+projectNo);
          created++;
        }catch(e){failed.push(name+"："+msg(e));}
      }
      await loadProjects();
      setNotice(`导入完成：成功 ${created} 个${failed.length?"，失败 "+failed.length+" 个（"+failed.slice(0,3).join("；")+"）":""}。仅导入项目基础资料，预算、费用和会计数据不会通过 CSV 回写。`);
    }catch(e){setFailure(msg(e))}finally{setImporting(false);}
  }
  const workspaceItems=[
    {key:"ledger",label:"会务清单",closable:false},
    ...openProjectTabs.map(id=>{const p=projects.find(item=>item.id===id);return {key:String(id),label:p?p.project_no+" · "+p.name:"项目 "+id,closable:true};})
  ];
  return <section className="conference-workspace">{!hideTitle&&!detail&&mode!=="management"&&<h2>{label}</h2>}
    {failure&&<Alert style={{marginTop:8}} type="error" showIcon closable onClose={()=>setFailure("")} message={failure}/>}
    {saveNotice&&<Alert style={{marginTop:8}} type="warning" showIcon closable onClose={()=>setSaveNotice("")} message={saveNotice}/>}
    {!team&&!embedded&&openProjectTabs.length>0&&<Tabs className="conference-workspace-tabs" type="editable-card" hideAdd activeKey={selected?String(selected):"ledger"} items={workspaceItems}
      onChange={key=>{if(key==="ledger"){setSelected(undefined);setDetail(null);setTab(mode==="settlement"?"operating-report":"overview")}else{setSelected(Number(key));setTab(mode==="settlement"?"operating-report":"overview")}}}
      onEdit={(targetKey,action)=>{if(action==="remove"&&typeof targetKey==="string")closeProjectTab(targetKey)}} />}
    {team?<Space style={{margin:"12px 0"}}><Button onClick={()=>void reload()}>刷新</Button>{entity&&teamTab==="expenses"&&(owner||scopes.some(s=>s.entity_id===entity&&s.can_classify))&&<Button type="primary" onClick={()=>open("expense",{payer_type:"company",reimbursement_status:"none",category:"other"})}>登记团队费用</Button>}</Space>:detail?null:<Card size="small" style={{marginTop:8}} title={mode==="management"?"会务清单":"选择项目查看结算"}>
      {notice&&<Alert type="success" showIcon closable onClose={()=>setNotice("")} message={notice} style={{marginBottom:12}}/>}
      <Space className="wos-compact-filters" style={{marginBottom:8}}>
        <Select allowClear value={typeFilter} onChange={setTypeFilter} placeholder="项目类型" style={{width:140}} options={[{value:"meeting",label:"会议"},{value:"activity",label:"活动"},{value:"exhibition",label:"历史会务"}]}/>
        <Select allowClear value={statusFilter} onChange={setStatusFilter} placeholder="项目状态" style={{width:140}} options={projectStatusOptions}/>
        <span>时间范围</span>
        <Input type="date" value={dateFrom} onChange={e=>setDateFrom(e.target.value)} style={{width:150}}/>
        <span>~</span>
        <Input type="date" value={dateTo} onChange={e=>setDateTo(e.target.value)} style={{width:150}}/>
        <Input.Search allowClear value={projectQuery} onChange={e=>setProjectQuery(e.target.value)} placeholder="会议编号 / 项目名称 / 关键词" style={{width:260}}/>
        <Button onClick={()=>{setProjectQuery("");setStatusFilter(undefined);setTypeFilter(undefined);setDateFrom("");setDateTo("");setLedgerPick([])}}>重置</Button>
        {mode==="management"&&<>
          <Button type="primary" disabled={!canCreate} onClick={()=>open("project")}>新建项目</Button>
          <Button onClick={()=>setAutoMatchOpen(true)}>自动识别流水与发票</Button>
          <FileUploadButton title="导入会务清单" accept=".csv,text/csv" disabled={importing||!canCreate} onFiles={files=>importLedger(files[0])}>导入</FileUploadButton>
          <Button onClick={exportLedger}>导出</Button>
        </>}
        <Button onClick={()=>void loadProjects()}>刷新</Button>
      </Space>
      <Table<Project> className="wos-ledger-table" size="small" rowKey="id" dataSource={visibleProjects}
        rowSelection={{selectedRowKeys:ledgerPick,onChange:keys=>setLedgerPick(keys.map(Number))}}
        pagination={{pageSize:20,showSizeChanger:true,showTotal:total=>"共 "+total+" 条"}}
        scroll={{x:2330}}
        onRow={r=>({...detailRow(()=>openProject(r.id)),className:`wos-ledger-row wos-ledger-row-${projectStatusView(r).key}`})}
        columns={[
          {title:"项目状态",dataIndex:"status",fixed:"left",width:120,render:(_:unknown,r:Project)=>{const state=projectStatusView(r);return <Tag title={state.hint} color={state.color}>{state.label}</Tag>}},
          {title:"会议编号",dataIndex:"project_no",fixed:"left",width:180,render:(v:string,r:Project)=><Button type="link" onClick={()=>openProject(r.id)}>{v}</Button>},
          {title:"日期",width:150,render:(_:unknown,r:Project)=>r.starts_on?<span style={{whiteSpace:"nowrap"}} title={r.starts_on+(r.ends_on&&r.ends_on!==r.starts_on?" 至 "+r.ends_on:"")}>{r.ends_on&&r.ends_on!==r.starts_on?r.starts_on+"—"+r.ends_on.slice(5):r.starts_on}</span>:"—"},
          {title:"星期",width:70,render:(_:unknown,r:Project)=>weekdayOf(r.starts_on)},
          {title:"时间",width:120,render:(_:unknown,r:Project)=>timeRangeOf(r)},
          {title:"场次",width:90,render:(_:unknown,r:Project)=>(r.session_count??0)>1?<Tag color="blue">{r.session_count} 场</Tag>:<span className="muted">单场</span>},
          {title:"地点 / 线上平台",width:200,render:(_:unknown,r:Project)=>{const text=placeText(r.city,r.venue);return text?tip(text):"—";}},
          {title:"会议名称",dataIndex:"name",width:260,render:(v:string)=>tip(v)},
          {title:"客户名称",width:140,render:(_:unknown,r:Project)=>r.customer_name?tip(r.customer_name):"—"},
          {title:"协会名称",width:140,render:(_:unknown,r:Project)=>r.association_name?tip(r.association_name):"—"},
          {title:"会议形式",width:110,render:(_:unknown,r:Project)=><Tag color={r.project_type==="meeting"?(r.meeting_mode==="online"?"cyan":"blue"):"purple"}>{projectTypeLabel(r.project_type,r.meeting_mode)}</Tag>},
          {title:"合同金额",dataIndex:"contract_income",width:150,align:"right",render:(v:string|null,r:Project)=>money(v,r.budget_currency)},
          {title:"已支出金额",dataIndex:"actual_expense",width:150,align:"right",render:(v:string|null,r:Project)=>money(v,r.budget_currency)},
          {title:"预算执行",width:170,render:(_:unknown,r:Project)=>{
            const budgetCents=toCents(r.budget_total);
            if(budgetCents<=0n)return <span className="muted">未设预算</span>;
            const actualCents=toCents(r.actual_expense);
            const pct=Number((actualCents*1000n)/budgetCents)/10;
            const over=actualCents>budgetCents;
            const warn=!over&&pct>=85;
            const barColor=over?"#cf1322":warn?"#d97706":"#16a34a";
            return <div title={`已支出 ${money(r.actual_expense,r.budget_currency)} / 预算 ${money(r.budget_total,r.budget_currency)}`} style={{display:"flex",alignItems:"center",gap:6}}>
              <div style={{flex:1,minWidth:46,height:7,background:"#f1f5f9",borderRadius:4,overflow:"hidden"}}>
                <div style={{width:`${Math.min(100,Math.max(0,pct))}%`,height:"100%",background:barColor}}/>
              </div>
              <Tag color={over?"red":warn?"orange":"green"} style={{marginInlineEnd:0,fontVariantNumeric:"tabular-nums"}}>
                {over?`超支 ${pct.toFixed(1)}%`:`${pct.toFixed(1)}%`}
              </Tag>
            </div>;
          }},
          {title:"合同情况",dataIndex:"contract_count",width:120,render:(v:number)=>Number(v??0)>0?`${v} 份合同`:"暂无合同"},
          {title:"发票情况",dataIndex:"invoice_count",width:120,render:(v:number)=>Number(v??0)>0?`${v} 张已关联`:"暂无关联发票"},
          {title:"操作",fixed:"right",width:90,render:(_:unknown,r:Project)=><Button size="small" type="primary" ghost onClick={()=>openProject(r.id)}>打开</Button>}
        ]}
        summary={()=>(
          <Table.Summary fixed>
            <Table.Summary.Row>
              <Table.Summary.Cell index={0}/>
              <Table.Summary.Cell index={1} colSpan={10}>合计（{ledgerTotals.count} 个项目）</Table.Summary.Cell>
              <Table.Summary.Cell index={11}/>
              <Table.Summary.Cell index={12} align="right">{ledgerTotals.contract}</Table.Summary.Cell>
              <Table.Summary.Cell index={13} align="right">{ledgerTotals.actual}</Table.Summary.Cell>
              <Table.Summary.Cell index={14} align="right">—</Table.Summary.Cell>
              <Table.Summary.Cell index={15} align="right">—</Table.Summary.Cell>
              <Table.Summary.Cell index={16} align="right">—</Table.Summary.Cell>
              <Table.Summary.Cell index={17}/>
            </Table.Summary.Row>
          </Table.Summary>
        )}/>
    </Card>}
    {team?<><Tabs activeKey={teamTab} onChange={setTeamTab} items={[{key:"claims",label:"团队 / 个人发票领取"},{key:"expenses",label:"团队费用登记与报销核对"}]}/>
      {teamTab==="claims"?entity&&scopes.find(s=>s.entity_id===entity)&&<CostClaimsPanel key={entity} entity={entity}
        line={scopes.find(s=>s.entity_id===entity)!.business_line_id} canWrite={owner||scopes.some(s=>s.entity_id===entity&&s.can_classify&&currentUser.roles.includes("ops_clerk"))} user={currentUser}/>
        :<ExpenseTable rows={data} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>}</>:detail&&<>
      {(mode==="management"||mode==="settlement")&&<div style={{display:"flex",alignItems:"center",gap:8}}>
        <Tabs style={{flex:1}} activeKey={mode==="management"?(["overview","income","sessions","budgets","fundings","operating-report","tasks"].includes(tab)?tab:""):tab} onChange={changeTab} items={mode==="settlement"?[
          {key:"operating-report",label:"经营结算"},
          {key:"fundings",label:"合作资金（投资人）"},
        ]:[
          {key:"overview",label:"会务概况"},
          {key:"income",label:"承接业务（收入）"},
          {key:"sessions",label:"费用支出"},
          {key:"budgets",label:"预算与执行"},
          {key:"fundings",label:"合作资金（投资人）"},
          {key:"operating-report",label:"项目结算"},
          {key:"tasks",label:"内部待办"},
        ]}/>
        {mode==="management"&&tab==="overview"&&<Button disabled={!allowed("manage")} onClick={()=>open("project-edit",{name:detail.name,project_no:detail.project_no,project_kind:detail.project_type==="meeting"?(detail.meeting_mode==="online"?"meeting_online":"meeting_offline"):detail.project_type,contract_amount:Number(detail.contract_amount??0)>0?detail.contract_amount??undefined:undefined,customer_name:detail.customer_name??undefined,association_name:detail.association_name??undefined,city:detail.city,venue:detail.venue,starts_on:detail.starts_on??undefined,ends_on:detail.ends_on??undefined,start_time:detail.start_time?String(detail.start_time).slice(0,5):undefined,end_time:detail.end_time?String(detail.end_time).slice(0,5):undefined,owner_user_id:detail.owner_user_id??undefined,note:detail.note})}>编辑项目</Button>}
      </div>}
      {tab==="overview"?<ProjectOverviewPanel key={detail.id} detail={detail} revision={dashboardRevision} onOpen={r=>void openIssue(r)} onTab={changeTab}/>:tab==="costs"?<ProjectCostPanel key={detail.id} detail={detail} revision={dashboardRevision}/>:tab==="operating-report"?<OperatingReport key={detail.id} projectId={detail.id} canConfirm={canFinance&&allowed("funding")} onConfirmed={()=>{void loadProjects();void read<Project>(base+"/projects/"+detail.id).then(setDetail).catch(e=>setFailure(msg(e)))}} onNavigate={value=>{if(value==="sessions")setSessionScope("all");changeTab(value)}}/>:tab==="fundings"?<InvestorCashflowPanel key={detail.id} projectId={detail.id} entityId={detail.entity_id} revision={dashboardRevision} canEditFunding={allowed("funding")} canEditExpense={allowed("expense")} canFinance={canFinance} onCreateFunding={()=>open("funding")} onCreateProjectFundExpense={()=>open("expense",{payer_type:"project_fund",reimbursement_status:"none",category:"other"})} onOpenExpenseDetail={expenseId=>void apiFetch<Row>(`${base}/expenses/${expenseId}/detail`).then(r=>showFinance("expense",r)).catch(e=>setFailure(msg(e)))} onEditFunding={row=>open("funding-edit",{id:row.id,investor_name:row.investor_name,investor_party_id:row.investor_party_id??undefined,committed_amount:row.committed_amount,share_note:row.share_note,note:row.note})} onOpenFundingDetail={row=>showFinance("funding",row)} onMutated={()=>{setDashboardRevision(n=>n+1);void loadProjects();void read<Project>(base+"/projects/"+detail.id).then(setDetail).catch(e=>setFailure(msg(e)))}}/>:tab==="sessions"?<>
        <Space wrap style={{margin:"0 0 10px"}}>
          <Button onClick={()=>void reload()}>刷新</Button>
          {allowed("contract")&&<Button type="primary" onClick={()=>open("contract",{contract_role:"expense",status:"draft",budget_category:"other"})}>新增支出合同</Button>}
          {allowed("expense")&&<Button onClick={()=>open("expense",{payer_type:"company",reimbursement_status:"none",category:"other",...(sessionScope==="session"&&activeSession?{session_id:activeSession.id}:{})})}>登记费用支出</Button>}
          {allowed("payment")&&<Button onClick={()=>open("payment",{direction:"out",payer_type:"company",...(sessionScope==="session"&&activeSession?{session_id:activeSession.id}:{})})}>登记分批付款</Button>}
          {allowed("manage")&&<Button onClick={()=>open("session",{meeting_mode:detail.meeting_mode??"offline"})}>新增场次</Button>}
        </Space>
        {sessionList.length===0&&expenses.length===0
          ?<Card size="small" title="场次与费用范围"><span className="muted">本会议暂无场次或费用支出，可使用上方按钮新增场次、登记支出合同或费用。</span></Card>
          :<Row gutter={[12,12]}>
            <Col xs={24} flex="0 0 15%" style={{maxWidth:"15%",minWidth:280}} className="conference-session-sidebar">
              <Card size="small" title={<span className="conference-session-sidebar-title">场次与费用范围 <Tag>{sessionList.length} 场</Tag></span>} extra={allowed("manage")&&<Button size="small" type="primary" onClick={()=>open("session",{meeting_mode:detail.meeting_mode??"offline"})}>新增场次</Button>} styles={{body:{padding:10}}}>
                <Space className="wos-compact-filters" size={6} style={{marginBottom:8}}>
                  <Button size="small" type={sessionScope==="all"?"primary":"default"} onClick={()=>setSessionScope("all")}>全部场次</Button>
                  <Button size="small" type={sessionScope==="public"?"primary":"default"} onClick={()=>setSessionScope("public")}>项目公共费用</Button>
                </Space>
                <div className="wos-session-list">
                  {sessionList.map(item=>(
                    <div key={item.id} className={"wos-session-item wos-session-sidebar-item"+(sessionScope==="session"&&activeSession?.id===item.id?" is-active":"")} onClick={()=>{setSessionPick(item.id);setSessionScope("session")}}>
                      <div className="wos-session-item-heading">
                        <div>
                          <div className="wos-session-item-main">{item.session_on||"—"}（{weekdayOf(item.session_on)||"—"}）</div>
                          <div className="wos-session-item-sub">{[timeRangeOf(item),item.city].filter(v=>v&&v!=="—").join(" · ")||"待补充时间地点"}</div>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
                {sessionScope==="session"&&activeSession&&<div className="wos-session-selected-detail">
                  <div className="wos-session-selected-heading">
                    <strong>场次信息</strong>
                    {allowed("manage")&&<Space size={6}>
                      <Button size="small" onClick={()=>open("session-edit",{...activeSession,start_time:activeSession.start_time?String(activeSession.start_time).slice(0,5):undefined,end_time:activeSession.end_time?String(activeSession.end_time).slice(0,5):undefined})}>编辑</Button>
                      <Button size="small" danger onClick={()=>void removeSession(activeSession.id)}>删除</Button>
                    </Space>}
                  </div>
                  <div className="wos-session-info-grid">{[
                    ["日期",activeSession.session_on||"—"],
                    ["星期",weekdayOf(activeSession.session_on)||"—"],
                    ["时间",timeRangeOf(activeSession)],
                    ["会议形式",activeSession.meeting_mode==="online"?"线上":activeSession.meeting_mode==="offline"?"线下":"—"],
                    ["城市",activeSession.city||"—"],
                    ["地点 / 线上平台",activeSession.venue||"—"],
                    ["备注",activeSession.note||"—"],
                  ].map(([label,value])=><div className="wos-session-info-item" key={label}><span>{label}</span><b>{value}</b></div>)}</div>
                  <div className="wos-session-summary-compact">
                    <strong className="wos-session-summary-title">本场次收支</strong>
                    {[ ["费用合计",sessionView?.summary.expense_total], ["付款合计",sessionView?.summary.payment_out_total], ["收款合计",sessionView?.summary.payment_in_total], ["待报销",sessionView?.summary.reimbursement_pending], ["已报销",sessionView?.summary.reimbursement_done] ].map(([label,value])=><div className="wos-session-summary-item" key={String(label)}><span>{label}</span><b>{sessionBusy?"加载中":money(value,detail.budget_currency??"CNY")}</b></div>)}
                  </div>
                </div>}
              </Card>
            </Col>
            <Col xs={24} flex="1 1 0" style={{minWidth:0}}>
              {(sessionScope!=="session"||!activeSession)&&<Card size="small" title={sessionScope==="public"?"项目公共费用":"全部场次与项目公共费用"} loading={busy}>
                <Row gutter={[8,8]} style={{marginBottom:12}}>
                  {[["支出总额",sessionExpenseTotals.total],["已付款及报销",sessionExpenseTotals.paid],["待公司付款",sessionExpenseTotals.companyPending],["待个人报销",sessionExpenseTotals.personalPending],["未完成报销人数",String(sessionExpenseTotals.people)+" 人"]].map(([title,value])=><Col key={String(title)} xs={12} sm={8} lg={Math.floor(24/5)}><Card size="small"><div>{title}</div><strong>{title==="未完成报销人数"?String(value):money(value,detail.budget_currency??"CNY")}</strong></Card></Col>)}
                </Row>
                <Table<Row> size="small" rowKey="category" pagination={false} dataSource={sessionExpenseTotals.categories} locale={{emptyText:"暂无费用分类记录"}} columns={[
                  {title:"费用类别",dataIndex:"category",render:v=>categoryName(v)},
                  {title:"支出合计",dataIndex:"amount",align:"right",render:v=>money(v,detail.budget_currency??"CNY")},
                  {title:"非个人垫付",dataIndex:"company",align:"right",render:v=>money(v,detail.budget_currency??"CNY")},
                  {title:"个人垫付",dataIndex:"personal",align:"right",render:v=>money(v,detail.budget_currency??"CNY")},
                ]} summary={()=> <Table.Summary.Row><Table.Summary.Cell index={0}>合计</Table.Summary.Cell><Table.Summary.Cell index={1} align="right">{money(sessionExpenseTotals.total,detail.budget_currency??"CNY")}</Table.Summary.Cell><Table.Summary.Cell index={2} align="right">{money(sessionExpenseTotals.categories.reduce((n,r)=>n+decimalUnits(r.company),0n).toString(),detail.budget_currency??"CNY")}</Table.Summary.Cell><Table.Summary.Cell index={3} align="right">{money(sessionExpenseTotals.categories.reduce((n,r)=>n+decimalUnits(r.personal),0n).toString(),detail.budget_currency??"CNY")}</Table.Summary.Cell></Table.Summary.Row>} />
                <h4>费用明细</h4>
                <ExpenseTable rows={scopedExpenses} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>
              </Card>}
              {sessionScope==="session"&&activeSession&&<Card size="small" title={`费用支出（${sessionOutflowRows.length}）`} loading={sessionBusy}>
                <Alert type="info" showIcon style={{marginBottom:10}} message="费用支出以领取到本项目的发票为主记录；合同、银行支出和报销凭据关联到同一条费用，不重复列项。" />
                <SharedInvoiceTable<Row & SharedInvoiceRecord>
                  rowKey={r=>String(r.kind)+"-"+String(r.id??r.claim_id)} loading={sessionBusy}
                  dataSource={sessionOutflowRows.map(row=>{
                    const invoices=rowInvoices(row);
                    const invoice=invoices[0]??{};
                    const sum=(field:string)=>invoices.reduce((total,item)=>total+Number(item[field]??0),0);
                    return {
                      ...row,
                      hasInvoice:invoices.length>0,
                      invoice_no:invoices.map(item=>String(item.invoice_no??"")).filter(Boolean).join("、"),
                      issue_date:String(invoice.issue_date??""),
                      counterparty_name:String(invoice.counterparty_name??row.counterparty??""),
                      item_summary:String(invoice.item_summary??row.description??""),
                      entity_name:String(row.entity_name??detail.entity_name??""),
                      is_red:invoices.length===1&&Boolean(invoice.is_red),
                      tax_status:invoices.length===1?String(invoice.tax_status??""):null,
                      red_offset_status:invoices.length===1?String(invoice.red_offset_status??""):null,
                      original_invoice_no:String(invoice.original_invoice_no??""),
                      red_offset_invoice_nos:Array.isArray(invoice.red_offset_invoice_nos)?invoice.red_offset_invoice_nos.map(String):[],
                      red_flushed_amount:String(invoice.red_flushed_amount??""),
                      tax_rates:[...new Set(invoices.flatMap(item=>Array.isArray(item.tax_rates)?item.tax_rates.map(String):[]))],
                      net:sum("net"),tax:sum("tax"),total:sum("total"),
                    };
                  })}
                  emptyText="本场次暂无已领取发票或付款记录"
                  onRowDoubleClick={r=>r.kind==="expense"?showFinance("expense",r):r.kind==="payment"?showFinance("payment",r):setInvoicePreview(claimPath(r))}
                  leadingColumns={[
                  {title:"结算状态",fixed:"left",width:190,ellipsis:true,render:(_,r)=>{
                    if(r.kind!=="expense"){
                      const next=r.kind==="payment"?"待关联发票":
                        r.payer_type!=="employee"?"缺银行支出":
                        r.reimbursement_intent==="self_paid"?"个人承担":"待报销";
                      const label=[r.contract_id?"":"缺合同",next].filter(Boolean).join("、");
                      return <Tag color="orange" title={label}>{label}</Tag>;
                    }
                    const contract=contracts.find(c=>Number(c.id)===Number(r.contract_id));
                    const contractStatus=String(contract?.status??"");
                    const contractDone=!!contract&&["signed","performing","completed"].includes(contractStatus);
                    const paymentState=String(r.payment_state??"");
                    const paid=paymentState==="paid";
                    const payerType=String(r.payer_type??"");
                    const reimbursementState=String(r.finance_state??r.reimbursement_status??"");
                    const reimbursed=payerType!=="employee"||["reimbursed","self_paid"].includes(reimbursementState);
                    const parts=[
                      {label:contractDone?({signed:"合同已签",performing:"合同履行中",completed:"合同已完成"} as Record<string,string>)[contractStatus]:contract?contractStatus==="draft"?"合同待签":"合同待完成":"缺合同",done:contractDone},
                      {label:paid?"支出已核对":paymentState==="partial"?"银行支出未完成":paymentState==="review"?"银行待核对":payerType==="employee"?"个人垫付":"缺银行支出",done:paid||payerType==="employee"},
                      {label:payerType!=="employee"?"无需报销":reimbursementState==="reimbursed"?"报销已完成":reimbursementState==="self_paid"?"个人承担":"缺报销",done:reimbursed},
                    ];
                    const complete=parts.every(part=>part.done);
                    const missing=parts.filter(part=>!part.done).map(part=>part.label).join("、");
                    const label=complete?"已结算":missing;
                    return <Tag color={complete?"green":"orange"} title={parts.map(part=>part.label).join("、")}>{label}</Tag>;
                  }},
                  {title:"操作",fixed:"left",width:180,render:(_,r)=>r.kind==="expense"?<Button size="small" type="link" onClick={()=>showFinance("expense",r)}>详情 / 关联</Button>:r.kind==="invoice"?<Space size={2}>
                    {allowed("expense")&&<Button size="small" type="link" onClick={()=>{setInvoiceExpense(r);setInvoiceExpenseCategory(String(r.budget_category??"other"));setInvoiceExpenseSessionId(activeSession.id)}}>登记费用</Button>}
                    {allowed("invoice")&&<><Button size="small" type="link" onClick={()=>setClaimEditRow(r)}>修改领取</Button><Button size="small" type="link" danger onClick={()=>open("release",{allocation_id:r.allocation_id})}>撤回</Button></>}
                  </Space>:<Button size="small" type="link" onClick={()=>showFinance("payment",r)}>查看付款</Button>},
                  {title:"付款 / 报销人",width:150,render:(_,r)=>{const person=String(r.payer_user_name??"");const employee=r.payer_type==="employee";return <Tag color={employee?"orange":"default"}>{employee?(person||"待指定")+" · "+(r.finance_state==="reimbursed"?"已报销":(r.reimbursement_status??r.reimbursement_intent)==="self_paid"?"个人承担":"待报销"):(payerLabels[String(r.payer_type)]??"待确定")}</Tag>}},
                  {title:"合同情况",width:140,ellipsis:true,render:(_,r)=>{
                    const contract=contracts.find(c=>Number(c.id)===Number(r.contract_id));
                    const no=String(r.contract_no??contract?.contract_no??"");
                    const name=String(r.contract_name??contract?.name??"");
                    const status=String(contract?.status??"");
                    const info=[no,name,({draft:"草稿",signed:"已签订",performing:"履行中",completed:"已完成",terminated:"已终止"} as Record<string,string>)[status],contract?.gross_amount!=null?money(contract.gross_amount,detail.budget_currency??"CNY"):""].filter(Boolean).join(" · ");
                    return no?<span title={info}>{no}</span>:<span className="muted">未关联合同</span>;
                  }},
                  {title:"银行 / 报销凭据",width:150,ellipsis:true,render:(_,r)=>{
                    const links=(r.finance_links??[]) as Row[];
                    const refs=links.map(link=>String(link.bank_reference??link.reference??link.invoice_no??link.employee_name??"")).filter(Boolean);
                    const bank=(r.bank_reference?String(r.bank_reference):"");
                    const all=[...new Set([...refs,bank].filter(Boolean))];
                    return all.length?<span title={all.join("、")}>{all.join("、")}</span>:<span className="muted">待关联</span>;
                  }},
                  ]}
                  trailingColumns={[{title:"支出金额",width:125,align:"right",render:(_,r)=>r.kind==="invoice"?"—":money(r.amount,detail.budget_currency??"CNY")},{title:"会计科目",width:160,render:(_,r)=>{const invoice=rowInvoices(r)[0]??{};return invoice.account_code?String(invoice.account_code)+" · "+String(invoice.account_name??""):"—"}}]}
                />
              </Card>}
            </Col>
          </Row>}
        <Card size="small" style={{marginTop:12}} title={`支出合同清单（${contracts.filter(c=>c.direction==="expense").length}）`} extra={allowed("contract")&&<Button size="small" type="primary" onClick={()=>open("contract",{contract_role:"expense",status:"draft",budget_category:"other"})}>新增支出合同</Button>}>
          <Table<Row> size="small" rowKey="id" loading={busy} pagination={false} dataSource={contracts.filter(c=>c.direction==="expense")} scroll={{x:1350}} locale={{emptyText:"本项目暂无支出合同"}} onRow={r=>detailRow(()=>setAttachment(r))} columns={[
            ...columns([["contract_no","合同编号"],["name","合同事项"],["status","合同状态"],["party_name","供应商 / 往来单位"],["budget_category","费用类别"],["gross_amount","含税合同金额"]]),
            {title:"取得发票",render:(_,r)=><ContractProgress row={r} kind="invoice"/>},
            {title:"待到票",render:(_,r)=><ContractGap row={r} kind="invoice"/>},
            {title:"付款进度",render:(_,r)=><ContractProgress row={r} kind="payment"/>},
            {title:"待付款",render:(_,r)=><ContractGap row={r} kind="payment"/>},
            {title:"自动校验",render:(_,r)=><VerificationTag value={r.verification}/>},
            {title:"操作",render:(_,r)=><Space wrap><Button size="small" onClick={()=>setAttachment(r)}>合同附件</Button>{allowed("contract")&&<Button size="small" onClick={()=>open("contract-edit",r)}>编辑</Button>}{allowed("payment")&&<Button size="small" onClick={()=>open("payment",{direction:"out",contract_id:r.id,payer_type:"company",counterparty:r.party_name??""})}>登记付款</Button>}</Space>}
          ]} expandable={{expandedRowRender:r=><Space direction="vertical" style={{width:"100%"}}>
            <strong>已关联取得发票</strong><ProjectInvoiceLedger rows={data.filter(i=>i.direction==="input"&&i.contract_id===r.id)} contracts={contracts} expenses={expenses} emptyText="该支出合同暂无关联发票" canExpense={allowed("expense")} canInvoice={allowed("invoice")} onPreview={inv=>setInvoicePreview(claimPath(inv))} onRegisterExpense={inv=>{setInvoiceExpense(inv);setInvoiceExpenseCategory(String(r.budget_category??"other"))}} onEditClaim={inv=>setClaimEditRow(inv)} onRelease={inv=>open("release",{allocation_id:inv.allocation_id})}/>
            <strong>付款明细（可分批）</strong><Table<Row> size="small" pagination={false} rowKey="id" dataSource={payments.filter(p=>p.contract_id===r.id)} columns={financeColumns("payment")}/>
          </Space>}}/>
        </Card>
      </>:(tab==="invoices-input"||tab==="invoices-output"||tab==="income"||tab==="expense")?<>
        {(tab==="income"||tab==="expense")&&<>
          <Space wrap style={{margin:"8px 0"}}><Button onClick={()=>void reload()}>刷新</Button>
            {allowed("contract")&&<Button type="primary" onClick={()=>open("contract",{contract_role:tab==="expense"?"expense":contracts.some(c=>c.contract_role==="income_main")?"income_amendment":"income_main",status:"draft",budget_category:"other"})}>{tab==="income"?"新增收入合同 / 补充协议":"新增支出合同"}</Button>}
            {allowed("payment")&&<Button onClick={()=>open("payment",{direction:tab==="income"?"in":"out",payer_type:"company"})}>{tab==="income"?"登记分批收款":"登记分批付款"}</Button>}
          </Space>
          <Table<Row> size="small" rowKey="id" loading={busy} dataSource={contracts.filter(c=>c.direction===tab)} scroll={{x:1450}} onRow={r=>detailRow(()=>setAttachment(r))} columns={[
            ...columns([["contract_no","合同编号"],["name","会议内容 / 合同事项"],["contract_role_label","合同类型"],["status","合同状态"],["party_name","往来单位"],["budget_category","费用类别"],["gross_amount","含税合同金额"]]),
            {title:tab==="income"?"开票进度":"取得发票",render:(_,r)=><ContractProgress row={r} kind="invoice"/>},
            {title:tab==="income"?"待开票":"待到票",render:(_,r)=><ContractGap row={r} kind="invoice"/>},
            {title:tab==="income"?"收款进度":"付款进度",render:(_,r)=><ContractProgress row={r} kind="payment"/>},
            {title:tab==="income"?"待收款":"待付款",render:(_,r)=><ContractGap row={r} kind="payment"/>},
            {title:"自动校验",render:(_,r)=><VerificationTag value={r.verification}/>},
            {title:"操作",render:(_,r)=><Space wrap><Button size="small" onClick={()=>setAttachment(r)}>合同附件</Button>{allowed("contract")&&<Button size="small" onClick={()=>open("contract-edit",r)}>编辑</Button>}{allowed("payment")&&<Button size="small" onClick={()=>open("payment",{direction:tab==="income"?"in":"out",contract_id:r.id,payer_type:"company",counterparty:r.party_name??""})}>{tab==="income"?"登记收款":"登记付款"}</Button>}{tab==="income"&&onNavigate&&<Button size="small" type="link" onClick={e=>{e.stopPropagation();onNavigate(buildQuickInvoiceUrl({contract:String(r.contract_no??detail?.project_no??""),buyer:String(r.party_name??detail?.customer_name??""),taxId:String(r.party_tax_id??""),total:String(r.gross_amount??""),source:"会务收入合同"}))}}>快速开票</Button>}</Space>}
          ]} expandable={{expandedRowRender:r=><Space direction="vertical" style={{width:"100%"}}>
            <strong>发票明细</strong><ProjectInvoiceLedger rows={invoiceRows.filter(i=>i.contract_id===r.id)} contracts={contracts} expenses={expenses} emptyText="该合同暂无关联发票" canExpense={allowed("expense")} canInvoice={allowed("invoice")} onPreview={inv=>setInvoicePreview(claimPath(inv))} onRegisterExpense={inv=>{setInvoiceExpense(inv);setInvoiceExpenseCategory("other")}} onEditClaim={inv=>setClaimEditRow(inv)} onRelease={inv=>open("release",{allocation_id:inv.allocation_id})}/>
            <strong>收付款明细（可分批）</strong><Table<Row> size="small" pagination={false} rowKey="id" dataSource={payments.filter(p=>p.contract_id===r.id)} columns={financeColumns("payment")}/>
            {tab==="expense"&&<><strong>所属支出事项（含直接付款及报销）</strong><ExpenseTable rows={expenses.filter(e=>e.contract_id===r.id)} loading={busy} categories={cats} onOpen={e=>showFinance("expense",e)}/></>}
          </Space>}}/>
          {tab==="expense"&&<><h4>全部支出事项（含无需合同及个人报销）</h4><ExpenseTable rows={expenses} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/></>}
        </>}
      </>:<>
        <Space style={{marginBottom:8}}><Button onClick={()=>void reload()}>刷新</Button>
        {tab==="contracts"&&allowed("contract")&&<Button type="primary" onClick={()=>open("contract",{contract_role:contracts.some(c=>c.contract_role==="income_main")?"expense":"income_main",status:"draft",budget_category:"other"})}>新增收入主合同 / 补充协议 / 支出合同</Button>}
        {tab==="payments"&&allowed("payment")&&<Button type="primary" onClick={()=>open("payment",{direction:"out",payer_type:"company"})}>登记待核对收付款</Button>}
        {tab==="fundings"&&allowed("funding")&&<Button type="primary" onClick={()=>open("funding")}>登记认缴投入</Button>}
        {tab==="tasks"&&allowed("task")&&<Button type="primary" onClick={()=>open("task",{status:"todo"})}>新建任务</Button>}</Space>
        {tab==="attachments"?<Table rowKey={r=>String(r.contract_id)+"-"+String(r.id)} size="small" loading={busy} dataSource={data} locale={{emptyText:"本项目暂无合同附件"}} columns={[{title:"文件名称",dataIndex:"original_filename",render:(v:string,r:Row)=><>{v} {r.primary&&<Tag>主原件</Tag>}</>},{title:"所属合同",render:(_:unknown,r:Row)=>String(r.contract_no??"")+" · "+String(r.contract_name??"")},{title:"大小",dataIndex:"byte_size",render:(v:unknown)=>Math.ceil(Number(v)/1024)+" KB"},{title:"SHA-256",dataIndex:"sha256",render:(v:unknown)=><span title={String(v)}>{String(v).slice(0,12)}…</span>},{title:"操作",render:(_:unknown,r:Row)=><Space><Button size="small" onClick={()=>setAttachment({id:Number(r.contract_id),name:String(r.contract_name??"")})}>合同附件</Button><Button size="small" href={base+"/contracts/"+r.contract_id+"/attachments/"+r.id}>下载原件</Button></Space>}]}/>:tab==="expenses"?<ExpenseTable rows={data} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>:<Table rowKey={r=>String(r.id??r.category??r.user_id)} size="small" loading={busy} dataSource={data} scroll={tab==="contracts"?{x:1550}:undefined} onRow={r=>tab==="contracts"?detailRow(()=>setAttachment(r)):tab==="fundings"?detailRow(()=>showFinance("funding",r)):tab==="payments"?detailRow(()=>showFinance("payment",r)):{}} columns={tab==="fundings"?financeColumns("funding"):tab==="payments"?financeColumns("payment"):tab==="tasks"?[
          {title:"任务名称",dataIndex:"title"},
          {title:"负责人",dataIndex:"assignee_name",render:(v:unknown)=>v?String(v):"—"},
          {title:"期限",dataIndex:"due_on",width:120,render:(v:unknown)=>v?String(v):"—"},
          {title:"状态",dataIndex:"status",width:150,render:(v:unknown,r:Row)=>allowed("task")?<Select size="small" value={String(v)} style={{width:110}} onChange={next=>void updateTaskStatus(Number(r.id),next)} options={options({todo:"待处理",doing:"执行中",done:"完成",blocked:"阻塞"})}/>:<Tag>{({todo:"待处理",doing:"执行中",done:"完成",blocked:"阻塞"} as Record<string,string>)[String(v)]??String(v)}</Tag>},
          {title:"操作",width:90,render:(_:unknown,r:Row)=>allowed("task")?<Button size="small" danger type="link" onClick={()=>void removeTask(Number(r.id))}>删除</Button>:"—"},
        ]:tab==="budgets"?[...columns(fields.budgets).filter(c=>!["budget_total","remaining"].includes(c.dataIndex)),{title:"已设预算",render:(_:unknown,r:Row)=>r.budget_configured?String(r.budget_total):"未设置"},{title:"登记支出后余额",render:(_:unknown,r:Row)=>r.budget_configured?String(r.remaining):"—"},{title:"状态",render:(_:unknown,r:Row)=><Tag color={!r.budget_configured?"default":r.over_budget?"red":"green"}>{!r.budget_configured?"未设置":r.over_budget?"超预算":"正常"}</Tag>},{title:"操作",render:(_:unknown,r:Row)=>allowed("budget")?<Button size="small" onClick={()=>open("budget",{category:r.category,initial_amount:r.initial_amount,approved_adjustment:r.approved_adjustment,note:r.note})}>设置 / 调整</Button>:"—"}]:tab==="contracts"?[...columns(fields.contracts),{title:"收付款执行",render:(_:unknown,r:Row)=><ContractProgress row={r} kind="payment"/>},{title:"收付待处理",render:(_:unknown,r:Row)=><ContractGap row={r} kind="payment"/>},{title:"发票执行",render:(_:unknown,r:Row)=><ContractProgress row={r} kind="invoice"/>},{title:"票面待处理",render:(_:unknown,r:Row)=><ContractGap row={r} kind="invoice"/>},{title:"操作",render:(_:unknown,r:Row)=><Space size={4}><Button size="small" onClick={()=>setAttachment(r)}>详情 / 附件</Button>{onNavigate&&String(r.direction)==="income"&&<Button size="small" type="link" onClick={e=>{e.stopPropagation();onNavigate(buildQuickInvoiceUrl({contract:String(r.contract_no??detail?.project_no??""),buyer:String(r.party_name??detail?.customer_name??""),taxId:String(r.party_tax_id??""),total:String(r.gross_amount??""),source:"会务收入合同"}))}}>快速开票</Button>}</Space>} ]:columns(fields[tab]??[])}/>}
      </>}
    </>}
    {expenseReference&&<ExpenseReferences key={Number(expenseReference.id)} row={expenseReference} finance={canFinance} team={team} canWrite={expenseCanWrite} canFinance={canFinance&&!closed} onClose={()=>setExpenseReference(null)} onSaved={patchRow}/>}
    {financeDetail&&<FinanceRecordDetail key={financeDetail.kind+String(financeDetail.row.id)} kind={financeDetail.kind} row={financeDetail.row} entityId={detail?.entity_id??0} canWrite={canFinance&&!closed} close={()=>setFinanceDetail(null)} onUpdated={patchRow}/>}
    {invoicePreview&&<ScopedInvoicePreview key={invoicePreview} path={invoicePreview} close={()=>setInvoicePreview(null)}/>}
    <InvoiceClaimModal
      open={claimEditRow!==null}
      entityId={claimEditRow?.entity_id!=null?Number(claimEditRow.entity_id):detail?.entity_id}
      businessLineId={claimEditRow?.business_line_id!=null?Number(claimEditRow.business_line_id):detail?.business_line_id}
      businessCode="exhibition"
      direction={claimEditRow?.direction==="output"?"output":"input"}
      editingClaim={claimEditRow?{
        claimId:Number(claimEditRow.claim_id),
        targetId:claimEditRow.target_id!=null?Number(claimEditRow.target_id):undefined,
        accountId:claimEditRow.account_id!=null?Number(claimEditRow.account_id):undefined,
        payerType:claimEditRow.payer_type?String(claimEditRow.payer_type):"company",
        payerUserId:claimEditRow.payer_user_id!=null?Number(claimEditRow.payer_user_id):undefined,
        reimbursementIntent:claimEditRow.reimbursement_intent?String(claimEditRow.reimbursement_intent):"pending",
      }:null}
      selectedCount={1}
      selectedNetSum={Number(claimEditRow?.net??0)}
      onCancel={()=>setClaimEditRow(null)}
      onSuccess={message=>{
        setClaimEditRow(null);
        setSaveNotice(message);
        void reload();
        setDashboardRevision(n=>n+1);
      }}
    />
    {attachment&&detail&&<ContractAttachments key={Number(attachment.id)} contractId={Number(attachment.id)} name={String(attachment.name)} canWrite={allowed("contract")} onClose={()=>setAttachment(null)}/>}
    <Modal open={invoiceExpense!==null} title="登记为项目支出" onCancel={()=>{if(!busy){setInvoiceExpense(null);setInvoiceExpenseSessionId(null)}}} onOk={()=>void registerInvoiceExpense()} confirmLoading={busy} okText="登记费用" cancelText="取消" destroyOnClose>
      {invoiceExpense&&<>
        <p>将发票含税金额 <b>{money(invoiceExpense.total,detail?.budget_currency??"CNY")}</b> 登记为一笔项目费用，付款人和报销意向沿用领取信息。</p>
        <Select style={{width:"100%"}} value={invoiceExpenseCategory} onChange={setInvoiceExpenseCategory} options={cats}/>
        <Alert style={{marginTop:12}} type="info" showIcon message="只创建费用记录并关联这张发票，不生成会计凭证或银行流水。实际公司付款仍按银行流水核对；个人垫付进入现有报销跟进。"/>
      </>}
    </Modal>
    <Modal centered open={modal!==null} destroyOnClose width={modal==="project"||modal==="project-edit"?760:modal==="session"||modal==="session-edit"?640:modal==="contract"||modal==="contract-edit"?1120:520} className={modal==="project"||modal==="project-edit"||modal==="contract"||modal==="contract-edit"?"wos-project-modal":undefined} title={({project:"新建会议项目","project-edit":"编辑项目信息",session:"新增场次","session-edit":"编辑场次",release:"撤回领取",link:"项目内归入合同",expense:"费用登记",contract:"新建合同","contract-edit":"编辑合同",funding:"登记投资人认缴","funding-edit":"编辑投资人认缴",payment:"登记待核对收付款",task:"新建任务"} as Record<string,string>)[modal??""]} onCancel={()=>{if(!busy){meetingReadVersion.current++;setMeetingText("");setModal(null)}}} onOk={()=>void save()} confirmLoading={busy} okButtonProps={{disabled:meetingReading}} okText={modal==="project"||modal==="project-edit"||modal==="session"||modal==="session-edit"?"保存":"确定"} cancelText="取消">
      {failure&&<Alert type="error" message={failure}/>}
      <Form form={form} layout="vertical" onValuesChange={changed=>{if(modal==="project")Object.keys(changed).forEach(key=>meetingManualFields.current.add(key));}}>
        {(modal==="session"||modal==="session-edit")&&<>
          <Form.Item name="id" hidden><Input/></Form.Item>
          <Row gutter={16}>
            <Col span={12}><Form.Item name="session_on" label="日期" rules={[{required:true,message:"请选择日期"}]}><Input type="date"/></Form.Item></Col>
            <Col span={12}><Form.Item label="星期"><div className="wos-readonly-field">{weekdayOf(watchedSessionOn)}</div></Form.Item></Col>
            <Col span={12}><Form.Item name="start_time" label="开始时间"><Input type="time"/></Form.Item></Col>
            <Col span={12}><Form.Item name="end_time" label="结束时间"><Input type="time"/></Form.Item></Col>
            <Col span={12}><Form.Item name="meeting_mode" label="会议形式"><Select allowClear placeholder="留空沿用项目形式" options={options({offline:"线下",online:"线上"})}/></Form.Item></Col>
            <Col span={12}><Form.Item name="city" label="城市"><Input maxLength={64} placeholder="如：恩施"/></Form.Item></Col>
            <Col span={24}><Form.Item name="venue" label="地点 / 线上平台"><Input maxLength={200} placeholder="如：酒店会场或腾讯会议"/></Form.Item></Col>
            <Col span={24}><Form.Item name="note" label="备注"><Input.TextArea rows={2} placeholder="选填，记录本场次说明"/></Form.Item></Col>
          </Row>
        </>}
        {(modal==="project"||modal==="project-edit")&&<>
          {modal==="project"&&<div className="wos-form-section">
            <div className="wos-form-section-title">识别会议信息</div>
            <Input.TextArea value={meetingText} rows={4} placeholder={"粘贴会议信息，例如：\n会议名称：运营交流会\n会议日期：2026年12月20日\n会议地点：杭州"} onChange={e=>setMeetingText(e.target.value)} onBlur={()=>{if(meetingText.trim())applyMeetingText(meetingText)}}/>
            <Space wrap style={{marginTop:8}}>
              <Button disabled={!meetingText.trim()||meetingReading} onClick={()=>applyMeetingText(meetingText)}>识别文字</Button>
              <Upload accept=".docx" showUploadList={false} disabled={meetingReading} beforeUpload={file=>{void readMeetingWord(file);return Upload.LIST_IGNORE}}>
                <Button loading={meetingReading}>选择 Word 识别</Button>
              </Upload>
              <span>Word 仅在浏览器读取，不上传或保存。</span>
            </Space>
            {meetingNotice&&<Alert style={{marginTop:8}} type="info" showIcon message={meetingNotice}/>}
          </div>}
          <div className="wos-form-section">
            <div className="wos-form-section-title">会议信息</div>
            <Row gutter={16}>
              <Col span={24}><Form.Item name="name" label="会议名称" rules={[{required:true,message:"请输入会议名称"}]}><Input maxLength={200} placeholder="如：公立医院高质量发展实践计划——多学科融合运营管理交流会"/></Form.Item></Col>
              <Col span={12}><Form.Item name="customer_name" label="客户名称"><Input maxLength={128} placeholder="如：东阳光"/></Form.Item></Col>
              <Col span={12}><Form.Item name="association_name" label="协会名称"><Input maxLength={128} placeholder="如：中国人体"/></Form.Item></Col>
              <Col span={12}><Form.Item name="project_kind" label="项目类型 / 会议形式"><Select options={options({meeting_offline:"线下会议",meeting_online:"线上会议",activity:"活动",exhibition:"历史会务"})}/></Form.Item></Col>
              <Col span={12}><Form.Item name="owner_user_id" label="负责人"><Select allowClear showSearch optionFilterProp="label" placeholder="默认当前用户" options={users.map(u=>({value:u.id,label:u.display_name}))}/></Form.Item></Col>
            </Row>
          </div>
          <div className="wos-form-section">
            <div className="wos-form-section-title">时间与地点</div>
            <Row gutter={16}>
              <Col span={8}><Form.Item name="starts_on" label="日期"><Input type="date"/></Form.Item></Col>
              <Col span={8}><Form.Item name="ends_on" label="结束日期"><Input type="date"/></Form.Item></Col>
              <Col span={8}><Form.Item label="星期"><div className="wos-readonly-field">{weekdayOf(watchedStart)}</div></Form.Item></Col>
              <Col span={8}><Form.Item name="start_time" label="开始时间"><Input type="time"/></Form.Item></Col>
              <Col span={8}><Form.Item name="end_time" label="结束时间"><Input type="time"/></Form.Item></Col>
              <Col span={8}><Form.Item name="city" label="城市"><Input maxLength={64} placeholder="如：恩施"/></Form.Item></Col>
              <Col span={24}><Form.Item name="venue" label={watchedKind==="meeting_online"?"线上平台":"地点 / 会场"}><Input maxLength={200} placeholder={watchedKind==="meeting_online"?"如：腾讯会议 / 线上直播平台":"如：酒店或会场名称"}/></Form.Item></Col>
            </Row>
          </div>
          <div className="wos-form-section">
            <div className="wos-form-section-title">项目档案</div>
            <Row gutter={16}>
              {modal==="project"&&<Col span={24}><Form.Item name="entity_id" label="经营主体" hidden rules={[{required:true,message:"请选择经营主体"}]}><Select placeholder="请选择经营主体" options={scopes.filter(s=>owner||s.can_classify).map(s=>({value:s.entity_id,label:s.entity_name}))}/></Form.Item></Col>}
              <Col span={12}><Form.Item name="project_no" label="会议编号" rules={modal==="project-edit"?[{required:true,message:"请输入会议编号"}]:[]} extra={modal==="project"?"留空按日期自动生成":undefined}><Input maxLength={32} placeholder="ZH-YYYYMMDD"/></Form.Item></Col>
              <Col span={12}><Form.Item name="contract_amount" label="合同金额（含税）"><Input placeholder="选填，自动生成收入主合同"/></Form.Item></Col>
            </Row>
          </div>
          <div className="wos-form-section">
            <div className="wos-form-section-title">补充说明</div>
            <Row gutter={16}>
              <Col span={24}><Form.Item name="note" label="备注"><Input.TextArea rows={2} placeholder="选填，记录会议相关说明"/></Form.Item></Col>
            </Row>
          </div>
        </>}
        {modal==="release"&&<><Form.Item name="allocation_id" hidden><Input/></Form.Item><Form.Item name="reason" label="原因" rules={[{required:true}]}><Input.TextArea/></Form.Item></>}
        {modal==="link"&&<><Form.Item name="claim_id" hidden><Input/></Form.Item><Form.Item name="invoice_direction" hidden><Input/></Form.Item>
          <Form.Item name="contract_id" label="本项目合同（开具发票选收入合同，取得发票选支出合同）"><Select allowClear options={contracts.filter(c=>c.direction===(form.getFieldValue("invoice_direction")==="output"?"income":"expense")).map(c=>({value:Number(c.id),label:String(c.name)+" · "+String(c.contract_role_label??"")}))} onChange={()=>form.setFieldsValue({expense_id:undefined})}/></Form.Item>
          <Form.Item name="expense_id" label="或本项目费用事项"><Select disabled={form.getFieldValue("invoice_direction")==="output"} allowClear options={expenses.map(e=>({value:Number(e.id),label:String(e.description)+" · "+String(e.amount)}))} onChange={()=>form.setFieldsValue({contract_id:undefined})}/></Form.Item>
          <Form.Item name="note" label="说明"><Input.TextArea/></Form.Item></>}
        {modal==="budget"&&<><Form.Item name="category" label="费用分类" rules={[{required:true}]}><Select disabled options={cats}/></Form.Item><Form.Item name="initial_amount" label="初始预算" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="approved_adjustment" label="已批准预算调整" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="note" label="预算调整依据"><Input.TextArea/></Form.Item></>}
        {(modal==="contract"||modal==="contract-edit")&&<div className="wos-contract-editor">
          <div className="wos-contract-editor-fields">
            <Form.Item name="id" hidden><Input/></Form.Item>
            <Form.Item name="contract_no" label="合同编号（默认项目编号，可修改）"><Input disabled={modal==="contract-edit"}/></Form.Item>
            <Form.Item name="party_name" label="合同往来单位" rules={[{required:true,message:"请输入往来单位名称"}]}><Input allowClear maxLength={128} placeholder="新往来单位会随合同自动建档"/></Form.Item>
            <Form.Item name="party_tax_id" label="税号" rules={[{required:true,message:"税号为必填项"}]}><Input maxLength={64} placeholder="统一社会信用代码 / 纳税人识别号"/></Form.Item>
            <Form.Item name="signed_on" label="签署日期"><Input type="date"/></Form.Item>
            <Form.Item className="wos-contract-editor-field-wide" name="name" label="会议内容 / 合同名称" rules={[{required:true}]}><Input/></Form.Item>
          <Form.Item name="contract_role" label="合同类型" rules={[{required:true}]}><Select disabled={modal==="contract-edit"} options={[
            {value:"income_main",label:"上游收入主合同",disabled:tab==="expense"||tab==="sessions"||contracts.some(c=>c.contract_role==="income_main")},
            {value:"income_amendment",label:"收入补充协议",disabled:tab==="expense"||tab==="sessions"||!contracts.some(c=>c.contract_role==="income_main")},
            {value:"expense",label:"支出合同",disabled:tab==="income"},
          ]}/></Form.Item>
            <Form.Item name="status" label="状态"><Select options={options({draft:"草稿",signed:"已签订",performing:"履行中",completed:"完成",terminated:"终止"})}/></Form.Item>
          <Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue("contract_role")==="income_amendment"?<Form.Item className="wos-contract-editor-field-wide" name="parent_contract_id" label="所属上游收入主合同" rules={[{required:true}]}><Select options={contracts.filter(c=>c.contract_role==="income_main").map(c=>({value:Number(c.id),label:String(c.contract_no)+" · "+String(c.name)}))}/></Form.Item>:null}</Form.Item>
          <Form.Item name="gross_amount" label="合同含税金额" rules={[{required:true}]}><Input/></Form.Item>
          <Form.Item name="budget_category" label="费用分类"><Select options={cats}/></Form.Item>
            <Form.Item className="wos-contract-editor-field-wide" name="note" label="合同约定 / 会议内容"><Input.TextArea rows={3}/></Form.Item>
          </div>
          <aside className="wos-contract-editor-recognition">
            <div className="wos-contract-recognition-title">粘贴文字自动识别</div>
            <div className="wos-contract-recognition-hint">粘贴合同文字后，识别到的字段会填入左侧；未识别到的字段可手动补充。</div>
            <Input.TextArea className="wos-contract-recognition-input" value={contractText} placeholder="在此粘贴合同文字……" onChange={e=>{const text=e.target.value;setContractText(text);applyContractText(text)}}/>
            {pdfNotice&&<Alert type="info" showIcon message={pdfNotice} style={{marginTop:10}}/>}
            <div style={{marginTop:12}}><FileDropZone accept="application/pdf,.pdf" files={contractPdfFile?[contractPdfFile]:[]} disabled={busy} onFiles={files=>{if(files[0])attachContractPdf(files[0]);}}/></div>
            <div className="wos-contract-recognition-footnote">PDF 仅作为合同原件存档；文字识别仅处理你粘贴的内容。</div>
          </aside>
        </div>}
        {modal==="expense"&&<><Form.Item name="description" label="费用用途" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="category" label="类别"><Select options={cats}/></Form.Item><Form.Item name="amount" label="金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="incurred_on" label="发生日期" rules={[{required:true}]}><Input type="date"/></Form.Item>{!team&&<Form.Item name="session_id" label="所属场次（可选）"><Select allowClear placeholder="不指定则归整个项目" options={sessionOptions}/></Form.Item>}<Form.Item name="payer_type" label="付款来源"><Select options={payer} onChange={v=>form.setFieldsValue({payer_user_id:undefined,reimbursement_status:v==="employee"?undefined:"none"})}/></Form.Item><Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue("payer_type")==="employee"?<>
          <Form.Item name="payer_user_id" label="实际垫付人" rules={[{required:true}]}><Select showSearch optionFilterProp="label" options={expensePayers.map(p=>({value:p.id,label:p.name}))}/></Form.Item>
          <Form.Item name="reimbursement_status" label="是否报销" rules={[{required:true}]}><Select options={reimburse}/></Form.Item></>:null}</Form.Item></>}
        {(modal==="funding"||modal==="funding-edit")&&<>
          {modal==="funding-edit"&&<Form.Item name="id" hidden><Input/></Form.Item>}
          <Form.Item name="investor_name" label="投资人 / 合作方" rules={[{required:true,message:"请填写投资人名称"}]}><Input/></Form.Item>
          {canFinance&&<Form.Item name="investor_party_id" label="对应真实往来单位（可随后由财务绑定）"><Select allowClear showSearch optionFilterProp="label" options={fundingParties.map(p=>({value:p.id,label:p.code+" · "+p.name}))}/></Form.Item>}
          <Form.Item name="committed_amount" label="认缴金额" rules={[{required:true,message:"请填写认缴金额"}]}><Input inputMode="decimal" placeholder="0.00"/></Form.Item>
          <Form.Item name="share_note" label="投资协议 / 分配约定"><Input.TextArea rows={3}/></Form.Item>
          <Form.Item name="note" label="备注"><Input.TextArea rows={2}/></Form.Item>
        </>}
        {modal==="payment"&&<><Form.Item name="direction" label="方向" rules={[{required:true}]}><Select disabled={tab==="income"||tab==="expense"||tab==="sessions"} options={options({in:"收款",out:"付款"})} onChange={()=>form.setFieldsValue({contract_id:undefined})}/></Form.Item><Form.Item name="amount" label="金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item noStyle shouldUpdate>{({getFieldValue})=><Form.Item name="contract_id" label="本项目合同（可选）"><Select allowClear options={contracts.filter(c=>c.direction===(getFieldValue("direction")==="in"?"income":"expense")).map(c=>({value:Number(c.id),label:String(c.name)}))}/></Form.Item>}</Form.Item><Form.Item name="paid_on" label="业务日期" rules={[{required:true}]}><Input type="date"/></Form.Item>{!team&&<Form.Item name="session_id" label="所属场次（可选）"><Select allowClear placeholder="不指定则归整个项目" options={sessionOptions}/></Form.Item>}<Form.Item name="payer_type" label="资金来源"><Select options={payer.filter(p=>p.value!=="employee")}/></Form.Item><Form.Item name="counterparty" label="往来单位"><Input/></Form.Item><Form.Item name="note" label="用途说明"><Input.TextArea/></Form.Item></>}
        {modal==="task"&&<><Form.Item name="title" label="任务名称" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="due_on" label="期限"><Input type="date"/></Form.Item><Form.Item name="status" label="状态"><Select options={options({todo:"待处理",doing:"执行中",done:"完成",blocked:"阻塞"})}/></Form.Item></>}
      </Form>
    </Modal>
    <AutoMatchModal
      open={autoMatchOpen}
      entityId={entity ?? scopes[0]?.entity_id ?? 1}
      canApply={canFinance || owner}
      onClose={()=>setAutoMatchOpen(false)}
      onApplied={message=>{setNotice(message);void loadProjects();if(detail)void reload();}}
    />
  </section>
}

