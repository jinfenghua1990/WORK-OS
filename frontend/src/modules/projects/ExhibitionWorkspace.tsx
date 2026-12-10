import { Alert, Button, Card, Dropdown, Form, Input, Modal, Select, Space, Statistic, Table, Tabs, Tag } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { ContractGap, ContractProgress, type MeetingIssue } from "./MeetingDashboard";
import { ProjectOverviewPanel } from "./ProjectOverviewPanel";
import { ExpenseTable } from "./ExpenseTable";
import { ExpenseReferences } from "./ExpenseReferences";
import { ContractAttachments } from "./ContractAttachments";
import { OperatingReport } from "./OperatingReport";
import { CostClaimsPanel } from "./CostClaimsPanel";
import type { FinanceKind } from "./FinanceLinkCell";
import { detailRow, ScopedInvoicePreview } from "./DetailPreviews";
import { FinanceRecordDetail } from "./FinanceRecordDetail";
import { FundingSettlement } from "./FundingSettlement";
import { VerificationTag } from "./VerificationTag";
import { cats, categoryName, money, projectTypeName, statuses } from "./projectMeta";
import { l1Api, type PartyItem, type UserProfile } from "../../shared/api/l1";

const base="/api/v1/projects/exhibitions";
const bridge="/api/v1/business-bridge";
const read=<T,>(path:string)=>apiFetch<T>(path);
const write=<T,>(path:string,data:unknown,method="POST")=>apiFetch<T>(path,{method,body:JSON.stringify(data)});
type Row=Record<string,unknown>;
type Project={id:number;entity_id:number;business_line_id:number;project_no:string;name:string;status:string;city:string;venue:string;project_type:string;note:string;starts_on:string|null;ends_on:string|null;target_id:number|null;permissions:Record<string,boolean>;budget_currency?:string;contract_income?:string;contract_expense?:string;actual_expense?:string;budget_total?:string;budget_line_count?:number;accounting_currency?:string|null;accounting_revenue?:string|null;accounting_expense?:string|null;accounting_profit?:string|null;accounting_line_count?:number;entity_name?:string|null;owner_name?:string|null;owner_user_id?:number|null;created_at?:string};
type Scope={entity_id:number;entity_name:string;business_line_code:string;business_line_id:number;can_classify:boolean};
type Pool={direction:"input"|"output";id:number;invoice_no:string;issue_date:string;counterparty_name:string;net:string;tax:string};
const msg=(e:unknown)=>e instanceof Error?e.message:String(e);
const payer=[{value:"company",label:"公司支付"},{value:"project_fund",label:"项目资金支付"},{value:"employee",label:"个人垫付"},{value:"other",label:"其他"}];
const reimburse=[{value:"pending",label:"需要报销"},{value:"self_paid",label:"个人承担、不报销"}];
const options=(xs:Record<string,string>)=>Object.entries(xs).map(([value,label])=>({value,label}));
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

export function ExhibitionWorkspace({currentUser,team=false,mode="management",hideTitle=false}:{currentUser:UserProfile;team?:boolean;mode?:"management"|"settlement";hideTitle?:boolean}){
  const [projects,setProjects]=useState<Project[]>([]);
  const [scopes,setScopes]=useState<Scope[]>([]);
  const [projectQuery,setProjectQuery]=useState("");
  const [statusFilter,setStatusFilter]=useState<string>();
  const [typeFilter,setTypeFilter]=useState<string>();
  const [entityFilter,setEntityFilter]=useState<number>();
  const [dateFrom,setDateFrom]=useState("");
  const [dateTo,setDateTo]=useState("");
  const [ledgerPick,setLedgerPick]=useState<number[]>([]);
  const [notice,setNotice]=useState("");
  const [importing,setImporting]=useState(false);
  const importInput=useRef<HTMLInputElement|null>(null);
  const [openProjectTabs,setOpenProjectTabs]=useState<number[]>([]);
  const [selected,setSelected]=useState<number>();
  const [entity,setEntity]=useState<number>();
  const [detail,setDetail]=useState<Project|null>(null);
  const [dashboardRevision,setDashboardRevision]=useState(0);
  const issueRequest=useRef<AbortController|null>(null);
  const loadVersion=useRef(0);
  const [tab,setTab]=useState(mode==="settlement"?"operating-report":"overview");
  const [teamTab,setTeamTab]=useState("claims");
  const [data,setData]=useState<Row[]>([]);
  const [pool,setPool]=useState<Pool[]>([]);
  const [poolDirection,setPoolDirection]=useState<"input"|"output">("input");
  const [pick,setPick]=useState<number[]>([]);
  const [cursor,setCursor]=useState(0);
  const [claimReason,setClaimReason]=useState("");
  const [failure,setFailure]=useState("");
  const [busy,setBusy]=useState(false);
  const [modal,setModal]=useState<string|null>(null);
  const [form]=Form.useForm();
  const [contracts,setContracts]=useState<Row[]>([]);
  const [attachment,setAttachment]=useState<Row|null>(null);
  const [expenseReference,setExpenseReference]=useState<Row|null>(null);
  const [financeDetail,setFinanceDetail]=useState<{kind:"funding"|"payment";row:Row}|null>(null);
  const [invoicePreview,setInvoicePreview]=useState<string|null>(null);
  const [expenses,setExpenses]=useState<Row[]>([]);
  const [payments,setPayments]=useState<Row[]>([]);
  const [contractParties,setContractParties]=useState<PartyItem[]>([]);
  const [fundingParties,setFundingParties]=useState<PartyItem[]>([]);
  const [expensePayers,setExpensePayers]=useState<{id:number;name:string}[]>([]);
  const owner=currentUser.roles.includes("owner");
  const canFinance=currentUser.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r));
  const canCreate=owner||currentUser.roles.includes("ops_clerk");
  const closed=detail&&["settled","archived","cancelled"].includes(detail.status);
  const allowed=(area:string)=>!!detail?.permissions?.[area]&&!closed;
  const loadProjects=useCallback(async()=>{
    try {setProjects(await read<Project[]>(base+"/projects"));}catch(e){setFailure(msg(e))}
  },[]);
  useEffect(()=>{void loadProjects();read<Scope[]>(bridge+"/project/scopes").then(s=>setScopes(s.filter(x=>x.business_line_code==="exhibition"))).catch(e=>setFailure(msg(e)))},[loadProjects]);
  useEffect(()=>{loadVersion.current++;issueRequest.current?.abort();setDetail(null);setAttachment(null);setExpenseReference(null);setFinanceDetail(null);setInvoicePreview(null);setData([]);setPool([]);setContracts([]);setExpenses([]);setPayments([]);setPick([]);setCursor(0);
    if(!selected)return;
    let active=true; read<Project>(base+"/projects/"+selected).then(d=>{if(active)setDetail(d)}).catch(e=>{if(active)setFailure(msg(e))});return()=>{active=false};
  },[selected]);
  const reload=useCallback(async()=>{
    const version=++loadVersion.current;
    const current=()=>version===loadVersion.current;
    setData([]);setPool([]);setPick([]);
    if(team&&!entity||!team&&!detail){setBusy(false);return;}
    setBusy(true);setFailure("");
    try{
      if(team){const rows=await read<Row[]>(base+"/expenses?scope=team&entity_id="+entity);if(current())setData(rows);return;}
      const businessTab=tab==="income"||tab==="expense";
      const invoiceTab=tab==="invoices-input"||tab==="invoices-output"||businessTab;
      if(!detail||tab==="operating-report"||tab==="overview"||tab==="items")return;
      const path=base+"/projects/"+detail.id;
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
        if(allowedForPool(detail)){
          const q="entity_id="+detail.entity_id+"&business_line_id="+detail.business_line_id+"&claim=unclaimed&after_id="+cursor+"&direction="+poolDirection;
          const list=await read<Pool[]>(bridge+"/project/inbox?"+q);
          if(current())setPool(list);
        }
      }
    }catch(e){if(current())setFailure(msg(e))}finally{if(current())setBusy(false)}
  },[team,entity,detail,tab,cursor,scopes,owner,poolDirection]);
  useEffect(()=>{void reload()},[reload]);
  function allowedForPool(d:Project){return d.permissions?.invoice&&!["settled","archived","cancelled"].includes(d.status)&&(owner||scopes.some(s=>s.entity_id===d.entity_id&&s.can_classify))}
  function open(kind:string,initial:Row={}){
    form.resetFields();form.setFieldsValue(initial);setModal(kind);
    if(kind==="funding"&&canFinance){setFundingParties([]);l1Api.parties().then(items=>setFundingParties(items.filter(p=>p.is_active&&(p.entity_id==null||p.entity_id===detail?.entity_id)))).catch(e=>setFailure(msg(e)))}
    if((kind==="contract"||kind==="contract-edit")&&detail){setContractParties([]);l1Api.parties().then(items=>setContractParties(items.filter(p=>p.is_active&&(p.entity_id==null||p.entity_id===detail.entity_id)))).catch(e=>setFailure(msg(e)))}
    if(kind==="expense"){
      setExpensePayers([]);
      const path=team?base+"/cost-claims/people?entity_id="+entity:base+"/projects/"+detail?.id+"/expense-payers";
      read<{id:number;name:string}[]>(path).then(setExpensePayers).catch(e=>setFailure(msg(e)));
    }
  }
  async function save(){
    try{
      const v=await form.validateFields();
      setBusy(true);setFailure("");
      if(modal==="project"){
        const p=await write<Project>(base+"/projects",{...v,starts_on:v.starts_on||null,ends_on:v.ends_on||null});await loadProjects();setOpenProjectTabs(prev=>prev.includes(p.id)?prev:[...prev,p.id]);setSelected(p.id);
      }else if(modal==="project-edit"&&detail){
        await write(base+"/projects/"+detail.id,{...v,starts_on:v.starts_on||null,ends_on:v.ends_on||null},"PUT");
        setDetail(await read<Project>(base+"/projects/"+detail.id));await loadProjects();
      }else if(modal==="claim"&&detail){
        await write(bridge+"/project/claims",{entity_id:detail.entity_id,business_line_id:detail.business_line_id,target_id:detail.target_id,allocation_ids:pick,reason:v.reason});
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
        const {id,...values}=v;
        const result=await write<Row[]>(modal==="contract-edit"?base+"/contracts/"+id:base+"/projects/"+detail.id+"/contracts",{...values,party_id:v.party_id??null,signed_on:v.signed_on||null,direction:role==="expense"?"expense":"income",
          parent_contract_id:role==="income_amendment"?Number(v.parent_contract_id):null},modal==="contract-edit"?"PUT":"POST");
        if(modal==="contract"){const newContract=result.find(r=>!contracts.some(c=>c.id===r.id));if(newContract)setAttachment(newContract);}
      }else if(detail&&modal==="payment"){
        await write(base+"/projects/"+detail.id+"/payments",v);
      }else if(detail&&modal==="funding"){
        await write(base+"/projects/"+detail.id+"/fundings",{...v,receipts:[]});
      }else if(detail&&modal==="task"){
        await write(base+"/projects/"+detail.id+"/tasks",v);
      }
      setModal(null);setClaimReason("");setDashboardRevision(n=>n+1);await reload();await loadProjects();if(detail)setDetail(await read<Project>(base+"/projects/"+detail.id));
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  const expenseCanWrite=team?(owner||canFinance||scopes.some(s=>s.entity_id===entity&&s.can_classify)):allowed("expense");
  function showFinance(kind:Exclude<FinanceKind,"payout">,row:Row){if(kind==="expense")setExpenseReference(row);else setFinanceDetail({kind,row})}
  function patchRow(_row:Row){setDashboardRevision(n=>n+1);void reload();void loadProjects()}
  function changeTab(value:string){
    const next=mode==="management"?({contracts:"income",payments:"income","invoices-input":"expense","invoices-output":"income",expenses:"expense"} as Record<string,string>)[value]??value:value;
    setTab(next);setCursor(0);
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
      if(issue.record_type==="invoice_claim"){changeTab(issue.direction==="output"?"income":"expense");setInvoicePreview(base+"/projects/"+detail.id+"/invoice-preview/"+issue.record_id);return}
      if(issue.record_type==="contract"){setAttachment({id:issue.record_id,name:issue.reference});return}
      if(!["expense","payment","funding"].includes(issue.record_type))return;
      const kind=issue.record_type as "expense"|"payment"|"funding";
      const r=await apiFetch<Row>(base+"/"+({expense:"expenses",payment:"payments",funding:"fundings"}[kind])+"/"+issue.record_id+"/detail",{signal:c.signal});
      if(!c.signal.aborted)showFinance(kind,r);
    }catch(e){if(!c.signal.aborted)setFailure(msg(e))}
  }
  const claimPath=(row:Row)=>base+"/projects/"+detail?.id+"/invoice-preview/"+row.claim_id;
  const poolPath=(id:number)=>base+"/invoice-pool/"+id+"/preview";
  const invoiceCols=[...columns([["claim_id","领取 ID"],["invoice_no","发票号"],["direction","发票方向"],["issue_date","开票日"],["counterparty_name","往来单位"],["net","领取未税"],["tax","税额"],["total","含税金额"],["tax_status","票据状态"],["currency","币种"]]).map(c=>c.dataIndex==="direction"?{...c,render:(v:unknown)=>v==="input"?"进项（取得）":"销项（开具）"}:c),
    {title:"项目内归属",render:(_:unknown,r:Row)=>{
      const contract=contracts.find(c=>Number(c.id)===Number(r.contract_id));
      const expense=expenses.find(e=>Number(e.id)===Number(r.expense_id));
      return [contract&&String(contract.name),expense&&String(expense.description)].filter(Boolean).join(" / ")||"待归纳";
    }},
    {title:"操作",render:(_:unknown,r:Row)=><Space><Button size="small" onClick={()=>setInvoicePreview(claimPath(r))}>预览</Button>{allowed("invoice")&&<>{r.expense_id!=null?<Tag>支出明细内维护</Tag>:<Button size="small" onClick={()=>open("link",{claim_id:r.claim_id,invoice_direction:r.direction,contract_id:r.contract_id,expense_id:r.expense_id,note:r.link_note})}>归入合同 / 费用</Button>}<Button size="small" onClick={()=>open("release",{allocation_id:r.allocation_id})}>撤回领取</Button></>}</Space>}];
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
      {title:"操作",render:(_:unknown,r:Row)=><Button size="small" onClick={()=>showFinance(kind,r)}>详情</Button>} ];
  }
  const label=team?"团队与个人费用":mode==="settlement"?"项目结算":"会务清单";
  const entityName=(id:number)=>scopes.find(s=>s.entity_id===id)?.entity_name??("经营主体 #"+id);
  const entityLabel=(p:Project)=>p.entity_name??entityName(p.entity_id);
  const visibleProjects=useMemo(()=>projects.filter(p=>{
    const q=projectQuery.trim().toLowerCase();
    const matchesText=!q||(p.project_no+" "+p.name+" "+p.city+" "+p.venue+" "+(p.entity_name??"")+" "+(p.owner_name??"")).toLowerCase().includes(q);
    const start=p.starts_on??"";
    const end=p.ends_on??start;
    const rangeStart=start||end;
    const rangeEnd=end||start;
    const inRange=(!dateFrom&&!dateTo)||!!rangeStart&&!!rangeEnd&&(!dateFrom||rangeEnd>=dateFrom)&&(!dateTo||rangeStart<=dateTo);
    return matchesText&&inRange&&(!statusFilter||p.status===statusFilter)&&(!typeFilter||p.project_type===typeFilter)&&(!entityFilter||p.entity_id===entityFilter);
  }),[projects,projectQuery,statusFilter,typeFilter,entityFilter,dateFrom,dateTo]);
  const projectStatusStats=useMemo(()=>({
    total:projects.length,
    preparing:projects.filter(p=>p.status==="preparing").length,
    executing:projects.filter(p=>p.status==="executing").length,
    closing:projects.filter(p=>p.status==="closing").length,
    completed:projects.filter(p=>p.status==="settled"||p.status==="archived").length,
  }),[projects]);
  const ledgerTotals=useMemo(()=>({
    count:visibleProjects.length,
    budget:currencyTotals(visibleProjects,p=>p.budget_currency,p=>Number(p.budget_line_count??0)>0?p.budget_total:null),
    actual:currencyTotals(visibleProjects,p=>p.budget_currency,p=>p.actual_expense??"0"),
    income:currencyTotals(visibleProjects,p=>p.accounting_currency??undefined,p=>Number(p.accounting_line_count??0)>0?p.accounting_revenue:null),
    profit:currencyTotals(visibleProjects,p=>p.accounting_currency??undefined,p=>Number(p.accounting_line_count??0)>0?p.accounting_profit:null),
    bookedCount:visibleProjects.filter(p=>Number(p.accounting_line_count??0)>0).length,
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
    const header=["项目编号","项目名称","项目类型","城市","酒店 / 会场","开始日期","结束日期","经营主体","负责人","预算币种","预算金额","已登记费用","核算币种","已入账收入","已过账损益","利润率","项目状态"];
    const source=ledgerPick.length?visibleProjects.filter(p=>ledgerPick.includes(p.id)):visibleProjects;
    const lines=source.map(p=>{
      const booked=Number(p.accounting_line_count??0)>0;
      const income=booked?p.accounting_revenue??"":"";
      const profit=booked?p.accounting_profit??"":"";
      const margin=booked&&Number(income)>0?(Number(profit)/Number(income)*100).toFixed(1)+"%":"";
      return [p.project_no,p.name,projectTypeName(p.project_type),p.city,p.venue,p.starts_on??"",p.ends_on??"",entityLabel(p),p.owner_name??"",p.budget_currency??"CNY",
        Number(p.budget_line_count??0)>0?p.budget_total??"":"",p.actual_expense??"0",p.accounting_currency??"",income,profit,margin,statuses[p.status]??p.status];
    });
    const csv=[header,...lines].map(r=>r.map(c=>`"${String(c??"").replace(/"/g,'""')}"`).join(",")).join("\r\n");
    const url=URL.createObjectURL(new Blob(["\ufeff"+csv],{type:"text/csv;charset=utf-8;"}));
    const link=document.createElement("a");link.href=url;link.download="会务清单.csv";link.click();URL.revokeObjectURL(url);
    setNotice(`已导出 ${source.length} 个项目；收入和损益只导出已过账数据，未入账项目留空`);
  }
  async function importLedger(file:File){
    setImporting(true);setFailure("");setNotice("");
    try{
      const rows=parseCsv(await file.text());
      if(rows.length<2)throw new Error("CSV 至少需要表头和一行数据");
      const head=rows[0].map(h=>h.trim());
      const at=(name:string,row:string[])=>row[head.indexOf(name)]?.trim()??"";
      const existingProjects=await read<Project[]>(base+"/projects");
      setProjects(existingProjects);
      const existingNos=new Set(existingProjects.map(p=>String(p.entity_id)+":"+p.project_no));
      let created=0;const failed:string[]=[];
      for(const row of rows.slice(1)){
        const name=at("项目名称",row);
        if(!name){failed.push("存在缺少项目名称的行");continue;}
        const entityNameFromFile=at("经营主体",row);
        const entity=scopes.find(s=>s.entity_name===entityNameFromFile)??(scopes.length===1?scopes[0]:undefined);
        if(!entity){failed.push(name+"：经营主体无法唯一匹配");continue;}
        const projectNo=at("项目编号",row);
        if(projectNo&&existingNos.has(String(entity.entity_id)+":"+projectNo)){failed.push(name+"：项目编号已存在，未重复导入");continue;}
        const typeValue=at("项目类型",row);
        const budgetCurrency=(at("预算币种",row)||"CNY").toUpperCase();
        if(!/^[A-Z]{3}$/.test(budgetCurrency)){failed.push(name+"：预算币种必须为三位字母代码");continue;}
        try{
          await write(base+"/projects",{entity_id:entity.entity_id,name,project_no:projectNo||null,budget_currency:budgetCurrency,
            project_type:typeValue==="活动"?"activity":typeValue==="历史会务"?"exhibition":"meeting",
            city:at("城市",row),venue:at("酒店 / 会场",row)||at("举办地点",row),starts_on:at("开始日期",row)||null,ends_on:at("结束日期",row)||null,note:at("备注",row)});
          if(projectNo)existingNos.add(String(entity.entity_id)+":"+projectNo);
          created++;
        }catch(e){failed.push(name+"："+msg(e));}
      }
      await loadProjects();
      setNotice(`导入完成：成功 ${created} 个${failed.length?"，失败 "+failed.length+" 个（"+failed.slice(0,3).join("；")+"）":""}。仅导入项目基础资料，预算、费用和会计数据不会通过 CSV 回写。`);
    }catch(e){setFailure(msg(e))}finally{setImporting(false);if(importInput.current)importInput.current.value="";}
  }
  const workspaceItems=[
    {key:"ledger",label:"会务清单",closable:false},
    ...openProjectTabs.map(id=>{const p=projects.find(item=>item.id===id);return {key:String(id),label:p?p.project_no+" · "+p.name:"项目 "+id,closable:true};})
  ];
  return <section className="conference-workspace">{!hideTitle&&<h2>{label}</h2>}
    {team&&<Alert showIcon type="info" message="团队公共费用与具体项目分开；个人报销可属于会务业务但不强制绑定项目合同。" />}
    {failure&&<Alert style={{marginTop:8}} type="error" showIcon closable onClose={()=>setFailure("")} message={failure}/>}
    {!team&&openProjectTabs.length>0&&<Tabs className="conference-workspace-tabs" type="editable-card" hideAdd activeKey={selected?String(selected):"ledger"} items={workspaceItems}
      onChange={key=>{if(key==="ledger"){setSelected(undefined);setDetail(null);setTab(mode==="settlement"?"operating-report":"overview")}else{setSelected(Number(key));setTab(mode==="settlement"?"operating-report":"overview")}}}
      onEdit={(targetKey,action)=>{if(action==="remove"&&typeof targetKey==="string")closeProjectTab(targetKey)}} />}
    {team?<Space style={{margin:"12px 0"}}><Select style={{width:280}} placeholder="选择经营主体" value={entity} onChange={setEntity} options={scopes.map(s=>({value:s.entity_id,label:s.entity_name}))}/><Button onClick={()=>void reload()}>刷新</Button>{entity&&teamTab==="expenses"&&(owner||scopes.some(s=>s.entity_id===entity&&s.can_classify))&&<Button type="primary" onClick={()=>open("expense",{payer_type:"company",reimbursement_status:"none",category:"other"})}>登记团队费用</Button>}</Space>:detail?<Card size="small" style={{marginTop:8}} title={<Space wrap><span>会务明细 · {detail.project_no} · {detail.name}</span><Tag color={detail.status==="executing"?"green":detail.status==="closing"?"orange":"blue"}>{statuses[detail.status]??detail.status}</Tag></Space>} extra={<Space>
        {mode==="management"&&<>
          <Button disabled={!allowed("manage")} onClick={()=>open("project-edit",{name:detail.name,project_type:detail.project_type,city:detail.city,venue:detail.venue,starts_on:detail.starts_on??undefined,ends_on:detail.ends_on??undefined,note:detail.note})}>编辑项目</Button>
          <Button onClick={()=>changeTab("attachments")}>项目档案</Button>
          <Button onClick={()=>changeTab("operating-report")}>生成决算</Button>
        </>}
        <Dropdown menu={{items:[...(mode==="management"?[{key:"tasks",label:"内部事项"},{key:"budgets",label:"预算与执行"},{key:"members",label:"项目成员"},{key:"fundings",label:"合作资金"}]:[]),{key:"refresh",label:"刷新项目数据"},{key:"back",label:"返回会务清单"}],onClick:({key})=>{if(key==="refresh")void reload();else if(key==="back"){setSelected(undefined);setDetail(null);setTab(mode==="settlement"?"operating-report":"overview")}else changeTab(key)}}}>
          <Button>更多</Button>
        </Dropdown>
      </Space>}>
      <Space wrap><span>经营主体：{detail.entity_name??entityName(detail.entity_id)}</span><span>项目类型：{projectTypeName(detail.project_type)}</span><span>举办地点：{[detail.city,detail.venue].filter(Boolean).join(" · ")||"未填写"}</span><span>举办日期：{[detail.starts_on,detail.ends_on].filter(Boolean).join(" ~ ")||"未填写"}</span><span>负责人：{detail.owner_name??"待指定"}</span></Space>
    </Card>:<Card size="small" style={{marginTop:8}} title={mode==="management"?"会务清单":"选择项目查看结算"} extra={mode==="management"?<Space>
        <Button type="primary" disabled={!canCreate} onClick={()=>open("project",{project_type:"meeting"})}>新建项目</Button>
        <Button loading={importing} disabled={!canCreate} onClick={()=>importInput.current?.click()}>导入</Button>
        <input ref={importInput} type="file" accept=".csv,text/csv" style={{display:"none"}} onChange={e=>{const file=e.target.files?.[0];if(file)void importLedger(file);}}/>
        <Button onClick={exportLedger}>导出</Button>
        <Button onClick={()=>void loadProjects()}>刷新</Button>
      </Space>:<Button onClick={()=>void loadProjects()}>刷新</Button>}>
      {mode==="management"&&<div style={{display:"grid",gridTemplateColumns:"repeat(auto-fit,minmax(132px,1fr))",gap:8,marginBottom:12}}>
        <Card size="small"><Statistic title="全部项目" value={projectStatusStats.total}/></Card>
        <Card size="small"><Statistic title="筹备中" value={projectStatusStats.preparing}/></Card>
        <Card size="small"><Statistic title="执行中" value={projectStatusStats.executing}/></Card>
        <Card size="small"><Statistic title="结算中" value={projectStatusStats.closing}/></Card>
        <Card size="small"><Statistic title="已完成" value={projectStatusStats.completed}/></Card>
      </div>}
      {notice&&<Alert type="success" showIcon closable onClose={()=>setNotice("")} message={notice} style={{marginBottom:12}}/>}
      <Space wrap style={{marginBottom:12}}>
        <Select allowClear value={typeFilter} onChange={setTypeFilter} placeholder="项目类型" style={{width:140}} options={[{value:"meeting",label:"会议"},{value:"activity",label:"活动"},{value:"exhibition",label:"历史会务"}]}/>
        <Select allowClear value={statusFilter} onChange={setStatusFilter} placeholder="项目状态" style={{width:140}} options={Object.entries(statuses).map(([value,label])=>({value,label}))}/>
        <Select allowClear value={entityFilter} onChange={setEntityFilter} placeholder="经营主体" style={{width:240}} options={scopes.map(s=>({value:s.entity_id,label:s.entity_name}))}/>
        <span>时间范围</span>
        <Input type="date" value={dateFrom} onChange={e=>setDateFrom(e.target.value)} style={{width:150}}/>
        <span>~</span>
        <Input type="date" value={dateTo} onChange={e=>setDateTo(e.target.value)} style={{width:150}}/>
        <Input.Search allowClear value={projectQuery} onChange={e=>setProjectQuery(e.target.value)} placeholder="项目编号 / 项目名称 / 关键词" style={{width:260}}/>
        <Button onClick={()=>{setProjectQuery("");setStatusFilter(undefined);setTypeFilter(undefined);setEntityFilter(undefined);setDateFrom("");setDateTo("");setLedgerPick([])}}>重置</Button>
      </Space>
      <Alert type="info" showIcon message="双击项目行或点击项目编号，进入会务明细。预算与登记费用按项目币种展示；收入与损益读取已过账总账，合计按币种分组，不跨币种相加。" style={{marginBottom:12}}/>
      <Table<Project> size="small" rowKey="id" dataSource={visibleProjects}
        rowSelection={{selectedRowKeys:ledgerPick,onChange:keys=>setLedgerPick(keys.map(Number))}}
        pagination={{pageSize:20,showSizeChanger:true,showTotal:total=>"共 "+total+" 条"}}
        scroll={{x:1780}}
        onRow={r=>detailRow(()=>openProject(r.id))}
        columns={[
          {title:"项目编号",dataIndex:"project_no",fixed:"left",width:160,render:(v:string,r:Project)=><Button type="link" onClick={()=>openProject(r.id)}>{v}</Button>},
          {title:"项目名称",dataIndex:"name",width:220},
          {title:"项目类型",dataIndex:"project_type",width:100,render:(v:string)=><Tag color={v==="meeting"?"blue":"purple"}>{projectTypeName(v)}</Tag>},
          {title:"举办地点",width:180,render:(_:unknown,r:Project)=>[r.city,r.venue].filter(Boolean).join(" · ")||"—"},
          {title:"开始日期",dataIndex:"starts_on",width:110,render:(v:string|null)=>v??"—"},
          {title:"结束日期",dataIndex:"ends_on",width:110,render:(v:string|null)=>v??"—"},
          {title:"经营主体",width:200,render:(_:unknown,r:Project)=>entityLabel(r)},
          {title:"预算金额",dataIndex:"budget_total",width:150,align:"right",render:(v:string|null,r:Project)=>Number(r.budget_line_count??0)>0?money(v,r.budget_currency):"未设置"},
          {title:"已登记费用",dataIndex:"actual_expense",width:150,align:"right",render:(v:string|null,r:Project)=>money(v,r.budget_currency)},
          {title:"已入账收入",dataIndex:"accounting_revenue",width:150,align:"right",render:(v:string|null,r:Project)=>Number(r.accounting_line_count??0)>0?money(v,r.accounting_currency??undefined):"未入账"},
          {title:"已过账损益",dataIndex:"accounting_profit",width:150,align:"right",render:(v:string|null,r:Project)=>Number(r.accounting_line_count??0)>0?money(v,r.accounting_currency??undefined):"未入账"},
          {title:"利润率",width:90,align:"right",render:(_:unknown,r:Project)=>Number(r.accounting_line_count??0)>0&&Number(r.accounting_revenue??0)>0?(Number(r.accounting_profit??0)/Number(r.accounting_revenue??0)*100).toFixed(1)+"%":"—"},
          {title:"项目状态",dataIndex:"status",width:100,render:(v:string)=><Tag color={v==="executing"?"green":v==="closing"?"orange":v==="settled"?"blue":"default"}>{statuses[v]??v}</Tag>},
          {title:"负责人",width:110,render:(_:unknown,r:Project)=>r.owner_name??<span className="muted">待指定</span>},
          {title:"操作",fixed:"right",width:90,render:(_:unknown,r:Project)=><Button size="small" type="primary" ghost onClick={()=>openProject(r.id)}>打开</Button>}
        ]}
        summary={()=>(
          <Table.Summary fixed>
            <Table.Summary.Row>
              <Table.Summary.Cell index={0}/>
              <Table.Summary.Cell index={1} colSpan={7}>合计（{ledgerTotals.count} 项目） · 金额按币种分组；收入 / 损益仅计已过账项目（{ledgerTotals.bookedCount} 个）</Table.Summary.Cell>
              <Table.Summary.Cell index={8} align="right">{ledgerTotals.budget}</Table.Summary.Cell>
              <Table.Summary.Cell index={9} align="right">{ledgerTotals.actual}</Table.Summary.Cell>
              <Table.Summary.Cell index={10} align="right">{ledgerTotals.income}</Table.Summary.Cell>
              <Table.Summary.Cell index={11} align="right">{ledgerTotals.profit}</Table.Summary.Cell>
              <Table.Summary.Cell index={12} align="right">—</Table.Summary.Cell>
              <Table.Summary.Cell index={13} colSpan={3}/>
            </Table.Summary.Row>
          </Table.Summary>
        )}/>
    </Card>}
    {team?<><Tabs activeKey={teamTab} onChange={setTeamTab} items={[{key:"claims",label:"团队 / 个人发票领取"},{key:"expenses",label:"团队费用登记与报销核对"}]}/>
      {teamTab==="claims"?entity&&scopes.find(s=>s.entity_id===entity)&&<CostClaimsPanel key={entity} entity={entity}
        line={scopes.find(s=>s.entity_id===entity)!.business_line_id} canWrite={owner||scopes.some(s=>s.entity_id===entity&&s.can_classify&&currentUser.roles.includes("ops_clerk"))} user={currentUser}/>
        :<ExpenseTable rows={data} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>}</>:detail&&<>
      {(mode==="management"||mode==="settlement")&&<div style={{display:"flex",alignItems:"center",gap:8}}>
        <Tabs style={{flex:1}} activeKey={mode==="management"?(["income","expense","overview"].includes(tab)?tab:""):tab} onChange={changeTab} items={mode==="settlement"?[
          {key:"operating-report",label:"经营结算"},
          {key:"fundings",label:"合作资金"},
        ]:[
          {key:"overview",label:"会务概况"},
          {key:"income",label:"收入管理"},
          {key:"expense",label:"支出管理"},
        ]}/>
      </div>}
      {tab==="overview"?<ProjectOverviewPanel key={detail.id} detail={detail} revision={dashboardRevision} onOpen={r=>void openIssue(r)} onTab={changeTab}/>:tab==="operating-report"?<OperatingReport key={detail.id} projectId={detail.id}/>:tab==="fundings"?<>
        <Space style={{marginBottom:8}}>
          <Button onClick={()=>void reload()}>刷新合作资金</Button>
          {allowed("funding")&&<Button type="primary" onClick={()=>open("funding")}>登记认缴投入</Button>}
        </Space>
        <FundingSettlement key={detail.id+"-"+dashboardRevision} projectId={detail.id} title="合作资金与最终结算" showFundingTable={false} canConfirm={canFinance&&allowed("funding")} onConfirmed={()=>{void loadProjects();void read<Project>(base+"/projects/"+detail.id).then(setDetail).catch(e=>setFailure(msg(e)))}}/>
        <Table<Row> rowKey="id" size="small" loading={busy} dataSource={data} onRow={r=>detailRow(()=>showFinance("funding",r))} locale={{emptyText:"本项目暂无合作资金记录"}} columns={financeColumns("funding")}/>
      </>:(tab==="invoices-input"||tab==="invoices-output"||tab==="income"||tab==="expense")?<>
        {(tab==="income"||tab==="expense")&&<>
          <Space wrap style={{margin:"8px 0"}}><Button onClick={()=>void reload()}>刷新</Button>
            {allowed("contract")&&<Button type="primary" onClick={()=>open("contract",{contract_role:tab==="expense"?"expense":contracts.some(c=>c.contract_role==="income_main")?"income_amendment":"income_main",status:"draft",budget_category:"other"})}>{tab==="income"?"新增收入合同 / 补充协议":"新增支出合同"}</Button>}
            {allowed("expense")&&tab==="expense"&&<Button onClick={()=>open("expense",{payer_type:"company",reimbursement_status:"none",category:"other"})}>登记支出事项</Button>}
            {allowed("payment")&&<Button onClick={()=>open("payment",{direction:tab==="income"?"in":"out",payer_type:"company"})}>{tab==="income"?"登记分批收款":"登记分批付款"}</Button>}
          </Space>
          <Alert type="info" showIcon message="合同、发票及银行流水同一事项内跟踪；仅已核对的真实银行流水参与自动校验。票款一致不等于合同全部履行，不自动过账或跨合同匹配。" style={{marginBottom:8}}/>
          <Table<Row> size="small" rowKey="id" loading={busy} dataSource={contracts.filter(c=>c.direction===tab)} scroll={{x:1450}} onRow={r=>detailRow(()=>setAttachment(r))} columns={[
            ...columns([["contract_no","合同编号"],["name","会议内容 / 合同事项"],["contract_role_label","合同类型"],["status","合同状态"],["party_name","往来单位"],["budget_category","费用类别"],["gross_amount","含税合同金额"]]),
            {title:tab==="income"?"开票进度":"取得发票",render:(_,r)=><ContractProgress row={r} kind="invoice"/>},
            {title:tab==="income"?"待开票":"待到票",render:(_,r)=><ContractGap row={r} kind="invoice"/>},
            {title:tab==="income"?"收款进度":"付款进度",render:(_,r)=><ContractProgress row={r} kind="payment"/>},
            {title:tab==="income"?"待收款":"待付款",render:(_,r)=><ContractGap row={r} kind="payment"/>},
            {title:"自动校验",render:(_,r)=><VerificationTag value={r.verification}/>},
            {title:"操作",render:(_,r)=><Space wrap><Button size="small" onClick={()=>setAttachment(r)}>合同附件</Button>{allowed("contract")&&<Button size="small" onClick={()=>open("contract-edit",r)}>编辑</Button>}{allowed("payment")&&<Button size="small" onClick={()=>open("payment",{direction:tab==="income"?"in":"out",contract_id:r.id,payer_type:"company",counterparty:r.party_name??""})}>{tab==="income"?"登记收款":"登记付款"}</Button>}</Space>}
          ]} expandable={{expandedRowRender:r=><Space direction="vertical" style={{width:"100%"}}>
            <strong>发票明细</strong><Table<Row> size="small" pagination={false} rowKey="claim_id" dataSource={invoiceRows.filter(i=>i.contract_id===r.id)} columns={invoiceCols}/>
            <strong>收付款明细（可分批）</strong><Table<Row> size="small" pagination={false} rowKey="id" dataSource={payments.filter(p=>p.contract_id===r.id)} columns={financeColumns("payment")}/>
            {tab==="expense"&&<><strong>所属支出事项（含直接付款及报销）</strong><ExpenseTable rows={expenses.filter(e=>e.contract_id===r.id)} loading={busy} categories={cats} onOpen={e=>showFinance("expense",e)}/></>}
          </Space>}}/>
          {tab==="expense"&&<><h4>全部支出事项（含无需合同及个人报销）</h4><ExpenseTable rows={expenses} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/></>}
          <h4>未归合同的收付款登记</h4><Table<Row> size="small" rowKey="id" loading={busy} dataSource={payments.filter(p=>p.contract_id==null&&p.direction===(tab==="income"?"in":"out"))} columns={financeColumns("payment")}/>
        </>}
        <h4 style={{margin:"12px 0 8px"}}>{["income","expense"].includes(tab)?"待归集发票":"本项目已领取"} · {poolDirection==="input"?"进项（取得）":"销项（开具）"} · {(["income","expense"].includes(tab)?invoiceRows.filter(r=>r.contract_id==null&&r.expense_id==null):invoiceRows).length} 张</h4>
        <Table rowKey="claim_id" size="small" loading={busy} dataSource={["income","expense"].includes(tab)?invoiceRows.filter(r=>r.contract_id==null&&r.expense_id==null):invoiceRows} onRow={r=>detailRow(()=>setInvoicePreview(claimPath(r)))} locale={{emptyText:"本项目暂无该方向已领取发票，可从下方待领取池勾选领取"}} columns={invoiceCols}/>
        {allowed("invoice")&&!allowedForPool(detail)&&<Alert type="warning" message="领取发票还需要系统中该经营主体的会务业务线领取权限。"/>}
        {allowedForPool(detail)&&<><h4 style={{marginTop:16}}>会务待领取发票池 · {poolDirection==="input"?"进项（取得）":"销项（开具）"} · 待领取 {pool.length} 张</h4><Space><Button disabled={!pick.length} type="primary" onClick={()=>open("claim")}>领取选中 {pick.length} 张到本项目</Button><Button disabled={!cursor} onClick={()=>setCursor(0)}>首页</Button><Button disabled={pool.length<100} onClick={()=>setCursor(pool[pool.length-1].id)}>下一批</Button></Space>
          <Table<Pool> size="small" rowKey="id" dataSource={pool} onRow={r=>detailRow(()=>setInvoicePreview(poolPath(r.id)))} rowSelection={{selectedRowKeys:pick,onChange:ids=>setPick(ids.map(Number))}} locale={{emptyText:"该方向暂无待领取发票"}} columns={[{title:"票号",dataIndex:"invoice_no"},{title:"日期",dataIndex:"issue_date"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"分配未税",dataIndex:"net"},{title:"分配税额",dataIndex:"tax"},{title:"操作",render:(_,r)=><Button size="small" onClick={()=>setInvoicePreview(poolPath(r.id))}>预览</Button>}]}/></>}
      </>:<>
        <Space style={{marginBottom:8}}><Button onClick={()=>void reload()}>刷新</Button>
        {tab==="contracts"&&allowed("contract")&&<Button type="primary" onClick={()=>open("contract",{contract_role:contracts.some(c=>c.contract_role==="income_main")?"expense":"income_main",status:"draft",budget_category:"other"})}>新增收入主合同 / 补充协议 / 支出合同</Button>}
        {tab==="payments"&&allowed("payment")&&<Button type="primary" onClick={()=>open("payment",{direction:"out",payer_type:"company"})}>登记待核对收付款</Button>}
        {tab==="fundings"&&allowed("funding")&&<Button type="primary" onClick={()=>open("funding")}>登记认缴投入</Button>}
        {tab==="expenses"&&allowed("expense")&&<Button type="primary" onClick={()=>open("expense",{payer_type:"company",reimbursement_status:"none",category:"other"})}>登记项目费用</Button>}
        {tab==="tasks"&&allowed("task")&&<Button type="primary" onClick={()=>open("task",{status:"todo"})}>新建任务</Button>}</Space>
        {["fundings","payments","expenses","budgets"].includes(tab)&&<Alert type="warning" message="业务登记与财务事实分列；只有有效过账的匹配流水和实际报销核销才进入核对状态，预算与费用登记不代表会计利润。"/>}
        {tab==="attachments"?<Table rowKey={r=>String(r.contract_id)+"-"+String(r.id)} size="small" loading={busy} dataSource={data} locale={{emptyText:"本项目暂无合同附件"}} columns={[{title:"文件名称",dataIndex:"original_filename",render:(v:string,r:Row)=><>{v} {r.primary&&<Tag>主原件</Tag>}</>},{title:"所属合同",render:(_:unknown,r:Row)=>String(r.contract_no??"")+" · "+String(r.contract_name??"")},{title:"大小",dataIndex:"byte_size",render:(v:unknown)=>Math.ceil(Number(v)/1024)+" KB"},{title:"SHA-256",dataIndex:"sha256",render:(v:unknown)=><span title={String(v)}>{String(v).slice(0,12)}…</span>},{title:"操作",render:(_:unknown,r:Row)=><Space><Button size="small" onClick={()=>setAttachment({id:Number(r.contract_id),name:String(r.contract_name??"")})}>合同附件</Button><Button size="small" href={base+"/contracts/"+r.contract_id+"/attachments/"+r.id}>下载原件</Button></Space>}]}/>:tab==="expenses"?<ExpenseTable rows={data} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>:<Table rowKey={r=>String(r.id??r.category??r.user_id)} size="small" loading={busy} dataSource={data} scroll={tab==="contracts"?{x:1550}:undefined} onRow={r=>tab==="contracts"?detailRow(()=>setAttachment(r)):tab==="fundings"?detailRow(()=>showFinance("funding",r)):tab==="payments"?detailRow(()=>showFinance("payment",r)):{}} columns={tab==="fundings"?financeColumns("funding"):tab==="payments"?financeColumns("payment"):tab==="budgets"?[...columns(fields.budgets).filter(c=>!["budget_total","remaining"].includes(c.dataIndex)),{title:"已设预算",render:(_:unknown,r:Row)=>r.budget_configured?String(r.budget_total):"未设置"},{title:"登记支出后余额",render:(_:unknown,r:Row)=>r.budget_configured?String(r.remaining):"—"},{title:"状态",render:(_:unknown,r:Row)=><Tag color={!r.budget_configured?"default":r.over_budget?"red":"green"}>{!r.budget_configured?"未设置":r.over_budget?"超预算":"正常"}</Tag>},{title:"操作",render:(_:unknown,r:Row)=>allowed("budget")?<Button size="small" onClick={()=>open("budget",{category:r.category,initial_amount:r.initial_amount,approved_adjustment:r.approved_adjustment,note:r.note})}>设置 / 调整</Button>:"—"}]:tab==="contracts"?[...columns(fields.contracts),{title:"收付款执行",render:(_:unknown,r:Row)=><ContractProgress row={r} kind="payment"/>},{title:"收付待处理",render:(_:unknown,r:Row)=><ContractGap row={r} kind="payment"/>},{title:"发票执行",render:(_:unknown,r:Row)=><ContractProgress row={r} kind="invoice"/>},{title:"票面待处理",render:(_:unknown,r:Row)=><ContractGap row={r} kind="invoice"/>},{title:"操作",render:(_:unknown,r:Row)=><Button size="small" onClick={()=>setAttachment(r)}>详情 / 附件</Button>} ]:columns(fields[tab]??[])}/>}
      </>}
    </>}
    {expenseReference&&<ExpenseReferences key={Number(expenseReference.id)} row={expenseReference} finance={canFinance} team={team} canWrite={expenseCanWrite} canFinance={canFinance&&!closed} onClose={()=>setExpenseReference(null)} onSaved={patchRow}/>}
    {financeDetail&&<FinanceRecordDetail key={financeDetail.kind+String(financeDetail.row.id)} kind={financeDetail.kind} row={financeDetail.row} entityId={detail?.entity_id??0} canWrite={canFinance&&!closed} close={()=>setFinanceDetail(null)} onUpdated={patchRow}/>}
    {invoicePreview&&<ScopedInvoicePreview key={invoicePreview} path={invoicePreview} close={()=>setInvoicePreview(null)}/>}
    {attachment&&detail&&<ContractAttachments key={Number(attachment.id)} contractId={Number(attachment.id)} name={String(attachment.name)} canWrite={allowed("contract")} onClose={()=>setAttachment(null)}/>}
    <Modal open={modal!==null} destroyOnClose title={({project:"新建会议项目","project-edit":"编辑项目信息",budget:"设置分类预算",claim:"确认领取",release:"撤回领取",link:"项目内归入合同",expense:"费用登记",contract:"新建合同","contract-edit":"编辑合同",funding:"登记认缴投入",payment:"登记待核对收付款",task:"新建任务"} as Record<string,string>)[modal??""]} onCancel={()=>{if(!busy)setModal(null)}} onOk={()=>void save()} confirmLoading={busy} okButtonProps={{disabled:modal==="claim"&&!claimReason.trim()}}>
      {failure&&<Alert type="error" message={failure}/>}
      <Form form={form} layout="vertical">
        {(modal==="project"||modal==="project-edit")&&<>{modal==="project"&&<><Form.Item name="entity_id" label="经营主体" rules={[{required:true}]}><Select options={scopes.filter(s=>owner||s.can_classify).map(s=>({value:s.entity_id,label:s.entity_name}))}/></Form.Item><Form.Item name="project_no" label="项目编号（留空自动生成）"><Input/></Form.Item></>}<Form.Item name="name" label="项目名称" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="project_type" label="类型"><Select options={options({meeting:"会议",activity:"活动"})}/></Form.Item><Form.Item name="city" label="城市"><Input/></Form.Item><Form.Item name="venue" label="酒店 / 会场"><Input/></Form.Item><Form.Item name="starts_on" label="开始日期"><Input type="date"/></Form.Item><Form.Item name="ends_on" label="结束日期"><Input type="date"/></Form.Item><Form.Item name="note" label="备注"><Input.TextArea/></Form.Item></>}
        {(modal==="claim"||modal==="release")&&<><Form.Item name="allocation_id" hidden><Input/></Form.Item><Form.Item name="reason" label="原因" rules={[{required:true}]}><Input.TextArea onChange={e=>setClaimReason(e.target.value)}/></Form.Item></>}
        {modal==="link"&&<><Form.Item name="claim_id" hidden><Input/></Form.Item><Form.Item name="invoice_direction" hidden><Input/></Form.Item>
          <Form.Item name="contract_id" label="本项目合同（开具发票选收入合同，取得发票选支出合同）"><Select allowClear options={contracts.filter(c=>c.direction===(form.getFieldValue("invoice_direction")==="output"?"income":"expense")).map(c=>({value:Number(c.id),label:String(c.name)+" · "+String(c.contract_role_label??"")}))} onChange={()=>form.setFieldsValue({expense_id:undefined})}/></Form.Item>
          <Form.Item name="expense_id" label="或本项目费用事项"><Select disabled={form.getFieldValue("invoice_direction")==="output"} allowClear options={expenses.map(e=>({value:Number(e.id),label:String(e.description)+" · "+String(e.amount)}))} onChange={()=>form.setFieldsValue({contract_id:undefined})}/></Form.Item>
          <Form.Item name="note" label="说明"><Input.TextArea/></Form.Item></>}
        {modal==="budget"&&<><Form.Item name="category" label="费用分类" rules={[{required:true}]}><Select disabled options={cats}/></Form.Item><Form.Item name="initial_amount" label="初始预算" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="approved_adjustment" label="已批准预算调整" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="note" label="预算调整依据"><Input.TextArea/></Form.Item></>}
        {(modal==="contract"||modal==="contract-edit")&&<><Form.Item name="id" hidden><Input/></Form.Item><Form.Item name="contract_no" label="合同编号（留空自动生成）"><Input disabled={modal==="contract-edit"}/></Form.Item><Form.Item name="party_id" label="合同往来单位"><Select allowClear showSearch optionFilterProp="label" options={contractParties.map(p=>({value:p.id,label:p.name}))}/></Form.Item><Form.Item name="signed_on" label="签署日期"><Input type="date"/></Form.Item><Form.Item name="name" label="会议内容 / 合同名称" rules={[{required:true}]}><Input/></Form.Item>
          <Form.Item name="contract_role" label="合同类型" rules={[{required:true}]}><Select disabled={modal==="contract-edit"} options={[
            {value:"income_main",label:"上游收入主合同",disabled:tab==="expense"||contracts.some(c=>c.contract_role==="income_main")},
            {value:"income_amendment",label:"收入补充协议",disabled:tab==="expense"||!contracts.some(c=>c.contract_role==="income_main")},
            {value:"expense",label:"支出合同",disabled:tab==="income"},
          ]}/></Form.Item>
          <Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue("contract_role")==="income_amendment"?<Form.Item name="parent_contract_id" label="所属上游收入主合同" rules={[{required:true}]}><Select options={contracts.filter(c=>c.contract_role==="income_main").map(c=>({value:Number(c.id),label:String(c.contract_no)+" · "+String(c.name)}))}/></Form.Item>:null}</Form.Item>
          <Form.Item name="gross_amount" label="合同含税金额" rules={[{required:true}]}><Input/></Form.Item>
          <Form.Item name="budget_category" label="费用分类"><Select options={cats}/></Form.Item>
          <Form.Item name="note" label="合同约定 / 会议内容"><Input.TextArea/></Form.Item><Form.Item name="status" label="状态"><Select options={options({draft:"草稿",signed:"已签订",performing:"履行中",completed:"完成",terminated:"终止"})}/></Form.Item></>}
        {modal==="funding"&&<><Alert type="info" message="认缴不代表收入或实际到账；登记后由财务匹配已审核过账银行流水。"/><Form.Item name="investor_name" label="出资人" rules={[{required:true}]}><Input/></Form.Item>{canFinance&&<Form.Item name="investor_party_id" label="对应真实往来单位（可随后由财务绑定）"><Select allowClear showSearch optionFilterProp="label" options={fundingParties.map(p=>({value:p.id,label:p.code+" · "+p.name}))}/></Form.Item>}<Form.Item name="committed_amount" label="承诺金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="share_note" label="投资协议 / 分配约定"><Input.TextArea/></Form.Item></>}
        {modal==="payment"&&<><Alert type="info" message="此处登记业务收付，不生成凭证。财务确认银行流水后再匹配。"/><Form.Item name="direction" label="方向" rules={[{required:true}]}><Select disabled={tab==="income"||tab==="expense"} options={options({in:"收款",out:"付款"})} onChange={()=>form.setFieldsValue({contract_id:undefined})}/></Form.Item><Form.Item name="amount" label="金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item noStyle shouldUpdate>{({getFieldValue})=><Form.Item name="contract_id" label="本项目合同（可选）"><Select allowClear options={contracts.filter(c=>c.direction===(getFieldValue("direction")==="in"?"income":"expense")).map(c=>({value:Number(c.id),label:String(c.name)}))}/></Form.Item>}</Form.Item><Form.Item name="paid_on" label="业务日期" rules={[{required:true}]}><Input type="date"/></Form.Item><Form.Item name="payer_type" label="资金来源"><Select options={payer.filter(p=>p.value!=="employee")}/></Form.Item><Form.Item name="counterparty" label="往来单位"><Input/></Form.Item><Form.Item name="note" label="用途说明"><Input.TextArea/></Form.Item></>}
        {modal==="expense"&&<><Form.Item name="description" label="费用用途" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="category" label="类别"><Select options={cats}/></Form.Item><Form.Item name="amount" label="金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="incurred_on" label="发生日期" rules={[{required:true}]}><Input type="date"/></Form.Item><Form.Item name="payer_type" label="付款来源"><Select options={payer} onChange={v=>form.setFieldsValue({payer_user_id:undefined,reimbursement_status:v==="employee"?undefined:"none"})}/></Form.Item><Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue("payer_type")==="employee"?<>
          <Form.Item name="payer_user_id" label="实际垫付人" rules={[{required:true}]}><Select showSearch optionFilterProp="label" options={expensePayers.map(p=>({value:p.id,label:p.name}))}/></Form.Item>
          <Form.Item name="reimbursement_status" label="是否报销" rules={[{required:true}]}><Select options={reimburse}/></Form.Item></>:null}</Form.Item></>}
        {modal==="task"&&<><Form.Item name="title" label="任务名称" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="due_on" label="期限"><Input type="date"/></Form.Item><Form.Item name="status" label="状态"><Select options={options({todo:"待处理",doing:"执行中",done:"完成",blocked:"阻塞"})}/></Form.Item></>}
      </Form>
    </Modal>
  </section>
}

