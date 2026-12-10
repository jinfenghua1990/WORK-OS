import { Alert, Button, Form, Input, Modal, Select, Space, Table, Tabs, Tag } from "antd";
import { useCallback, useEffect, useRef, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { ContractGap, ContractProgress, MeetingDashboard, type MeetingIssue } from "./MeetingDashboard";
import { ExpenseTable } from "./ExpenseTable";
import { ExpenseReferences } from "./ExpenseReferences";
import { ContractAttachments } from "./ContractAttachments";
import { OperatingReport } from "./OperatingReport";
import { CostClaimsPanel } from "./CostClaimsPanel";
import type { FinanceKind } from "./FinanceLinkCell";
import { detailRow, ScopedInvoicePreview } from "./DetailPreviews";
import { FinanceRecordDetail } from "./FinanceRecordDetail";
import { FundingSettlement } from "./FundingSettlement";
import { l1Api, type PartyItem, type UserProfile } from "../../shared/api/l1";

const base="/api/v1/projects/exhibitions";
const bridge="/api/v1/business-bridge";
const read=<T,>(path:string)=>apiFetch<T>(path);
const write=<T,>(path:string,data:unknown,method="POST")=>apiFetch<T>(path,{method,body:JSON.stringify(data)});
type Row=Record<string,unknown>;
type Project={id:number;entity_id:number;business_line_id:number;project_no:string;name:string;status:string;city:string;venue:string;project_type:string;note:string;starts_on:string|null;ends_on:string|null;target_id:number|null;permissions:Record<string,boolean>};
type Scope={entity_id:number;entity_name:string;business_line_code:string;business_line_id:number;can_classify:boolean};
type Pool={direction:"input"|"output";id:number;invoice_no:string;issue_date:string;counterparty_name:string;net:string;tax:string};
const statuses:Record<string,string>={preparing:"筹备",executing:"执行中",closing:"结算中",settled:"已结清",archived:"已归档",cancelled:"取消"};
const cats=[["accommodation","酒店住宿费"],["venue","会议场地费"],["catering","餐饮及茶歇费"],["booth","会场布置费（含历史搭建）"],["equipment","音响及设备费"],["materials","会议资料及物料费"],["travel","交通及差旅费"],["logistics","运输及物流费"],["personnel","人员及劳务费"],["photography","摄影摄像费"],["other","其他费用"]].map(([value,label])=>({value,label}));
const msg=(e:unknown)=>e instanceof Error?e.message:String(e);
const payer=[{value:"company",label:"公司支付"},{value:"project_fund",label:"项目资金支付"},{value:"employee",label:"个人垫付"},{value:"other",label:"其他"}];
const reimburse=[{value:"pending",label:"需要报销"},{value:"self_paid",label:"个人承担、不报销"}];
const options=(xs:Record<string,string>)=>Object.entries(xs).map(([value,label])=>({value,label}));
const columns=(fields:[string,string][])=>fields.map(([dataIndex,title])=>({dataIndex,title,render:(v:unknown)=>v==null?"—":dataIndex==="category"?(cats.find(c=>c.value===v)?.label??String(v)):String(v)}));

export function ExhibitionWorkspace({currentUser,team=false,mode="management"}:{currentUser:UserProfile;team?:boolean;mode?:"management"|"funding"|"settlement"}){
  const [projects,setProjects]=useState<Project[]>([]);
  const [scopes,setScopes]=useState<Scope[]>([]);
  const [selected,setSelected]=useState<number>();
  const [entity,setEntity]=useState<number>();
  const [detail,setDetail]=useState<Project|null>(null);
  const [dashboardRevision,setDashboardRevision]=useState(0);
  const issueRequest=useRef<AbortController|null>(null);
  const loadVersion=useRef(0);
  const [tab,setTab]=useState(mode==="funding"?"fundings":mode==="settlement"?"operating-report":"overview");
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
  useEffect(()=>{loadVersion.current++;issueRequest.current?.abort();setDetail(null);setAttachment(null);setExpenseReference(null);setFinanceDetail(null);setInvoicePreview(null);setData([]);setPool([]);setPick([]);setCursor(0);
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
      if(!detail||tab==="operating-report"||tab==="overview")return;
      const path=base+"/projects/"+detail.id;
      const rows=await read<Row[]>(tab==="expenses"?base+"/expenses?project_id="+detail.id:path+"/"+tab);
      if(!current())return;
      setData(rows);
      if(tab==="contracts"){setContracts(rows);}
      if(tab==="invoices"||tab==="payments"){
        const list=await read<Row[]>(path+"/contracts");
        if(!current())return;
        setContracts(list);
      }
      if(tab==="invoices"){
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
        const p=await write<Project>(base+"/projects",{...v,starts_on:v.starts_on||null,ends_on:v.ends_on||null});await loadProjects();setSelected(p.id);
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
      }else if(detail&&modal==="contract"){
        const role=String(v.contract_role);
        await write(base+"/projects/"+detail.id+"/contracts",{...v,direction:role==="expense"?"expense":"income",
          parent_contract_id:role==="income_amendment"?Number(v.parent_contract_id):null});
      }else if(detail&&modal==="payment"){
        await write(base+"/projects/"+detail.id+"/payments",v);
      }else if(detail&&modal==="funding"){
        await write(base+"/projects/"+detail.id+"/fundings",{...v,receipts:[]});
      }else if(detail&&modal==="task"){
        await write(base+"/projects/"+detail.id+"/tasks",v);
      }
      setModal(null);setClaimReason("");setDashboardRevision(n=>n+1);await reload();await loadProjects();
    }catch(e){setFailure(msg(e))}finally{setBusy(false)}
  }
  const expenseCanWrite=team?(owner||canFinance||scopes.some(s=>s.entity_id===entity&&s.can_classify)):allowed("expense");
  function showFinance(kind:Exclude<FinanceKind,"payout">,row:Row){if(kind==="expense")setExpenseReference(row);else setFinanceDetail({kind,row})}
  function patchRow(row:Row){setData(old=>old.map(r=>r.id===row.id?row:r));setDashboardRevision(n=>n+1)}
  function changeTab(value:string){setTab(value);setCursor(0)}
  async function openIssue(issue:MeetingIssue){
    if(!detail)return;
    issueRequest.current?.abort();const c=new AbortController();issueRequest.current=c;
    setFailure("");
    try{
      if(issue.record_type==="invoice_claim"){changeTab("invoices");setInvoicePreview(base+"/projects/"+detail.id+"/invoice-preview/"+issue.record_id);return}
      if(issue.record_type==="contract"){setAttachment({id:issue.record_id,name:issue.reference});return}
      if(!["expense","payment","funding"].includes(issue.record_type))return;
      const kind=issue.record_type as "expense"|"payment"|"funding";
      const r=await apiFetch<Row>(base+"/"+({expense:"expenses",payment:"payments",funding:"fundings"}[kind])+"/"+issue.record_id+"/detail",{signal:c.signal});
      if(!c.signal.aborted)showFinance(kind,r);
    }catch(e){if(!c.signal.aborted)setFailure(msg(e))}
  }
  const claimPath=(row:Row)=>base+"/projects/"+detail?.id+"/invoice-preview/"+row.claim_id;
  const poolPath=(id:number)=>base+"/invoice-pool/"+id+"/preview";
  const invoiceCols=[...columns([["claim_id","领取 ID"],["invoice_no","发票号"],["direction","发票方向"],["issue_date","开票日"],["counterparty_name","往来单位"],["net","领取未税"],["tax","税额"],["currency","币种"]]).map(c=>c.dataIndex==="direction"?{...c,render:(v:unknown)=>v==="input"?"进项（取得）":"销项（开具）"}:c),
    {title:"项目内归属",render:(_:unknown,r:Row)=>{
      const contract=contracts.find(c=>Number(c.id)===Number(r.contract_id));
      const expense=expenses.find(e=>Number(e.id)===Number(r.expense_id));
      return [contract&&String(contract.name),expense&&String(expense.description)].filter(Boolean).join(" / ")||"待归纳";
    }},
    {title:"操作",render:(_:unknown,r:Row)=><Space><Button size="small" onClick={()=>setInvoicePreview(claimPath(r))}>预览</Button>{allowed("invoice")&&<>{r.expense_id!=null?<Tag>支出明细内维护</Tag>:<Button size="small" onClick={()=>open("link",{claim_id:r.claim_id,invoice_direction:r.direction,contract_id:r.contract_id,expense_id:r.expense_id,note:r.link_note})}>归入合同 / 费用</Button>}<Button size="small" onClick={()=>open("release",{allocation_id:r.allocation_id})}>撤回领取</Button></>}</Space>}];
  const invoiceRows=data.filter(r=>String(r.direction)===poolDirection);
  const invoiceCounts={input:data.filter(r=>String(r.direction)==="input").length,output:data.filter(r=>String(r.direction)==="output").length};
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
  const label=team?"团队与个人费用":mode==="funding"?"合作资金":mode==="settlement"?"项目结算":"会议管理";
  return <section><h2>{label}</h2>
    <Alert showIcon type="info" message={team?"团队公共费用与具体会议分开；个人垫付不等于已报销，以下为业务登记，正式凭证仍由财务处理。":"财务只分配业务线。进入具体会议后从会务发票池领取，合同关联在会议内部完成；领取不产生会计凭证。"} />
    {failure&&<Alert style={{marginTop:8}} type="error" showIcon closable onClose={()=>setFailure("")} message={failure}/>}
    {team?<Space style={{margin:"12px 0"}}><Select style={{width:280}} placeholder="选择经营主体" value={entity} onChange={setEntity} options={scopes.map(s=>({value:s.entity_id,label:s.entity_name}))}/><Button onClick={()=>void reload()}>刷新</Button>{entity&&teamTab==="expenses"&&(owner||scopes.some(s=>s.entity_id===entity&&s.can_classify))&&<Button type="primary" onClick={()=>open("expense",{payer_type:"company",reimbursement_status:"none",category:"other"})}>登记团队费用</Button>}</Space>:<>
      <Space style={{margin:"12px 0"}}>{mode==="management"&&canCreate&&<Button type="primary" onClick={()=>open("project",{project_type:"meeting"})}>新建会议</Button>}<Button onClick={()=>void loadProjects()}>刷新项目</Button></Space>
      <Table<Project> size="small" rowKey="id" dataSource={projects} pagination={{pageSize:8}} columns={[
        {title:"项目编号",dataIndex:"project_no",render:(v:string,r)=><Button type="link" onClick={()=>setSelected(r.id)}>{v}</Button>},{title:"名称",dataIndex:"name"},{title:"状态",dataIndex:"status",render:(v:string)=><Tag>{statuses[v]??v}</Tag>},{title:"城市",dataIndex:"city"},{title:"酒店 / 会场",dataIndex:"venue"},{title:"日期",render:(_,r)=>[r.starts_on,r.ends_on].filter(Boolean).join(" ~ ")},{title:"操作",render:(_,r)=><Button onClick={()=>setSelected(r.id)}>进入项目</Button>}]} />
    </>}
    {team?<><Tabs activeKey={teamTab} onChange={setTeamTab} items={[{key:"claims",label:"团队 / 个人发票领取"},{key:"expenses",label:"团队费用登记与报销核对"}]}/>
      {teamTab==="claims"?entity&&scopes.find(s=>s.entity_id===entity)&&<CostClaimsPanel key={entity} entity={entity}
        line={scopes.find(s=>s.entity_id===entity)!.business_line_id} canWrite={owner||scopes.some(s=>s.entity_id===entity&&s.can_classify&&currentUser.roles.includes("ops_clerk"))} user={currentUser}/>
        :<ExpenseTable rows={data} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>}</>:detail&&<>
      <h3>{detail.project_no} · {detail.name}</h3>
      {mode==="management"&&<Tabs activeKey={tab} onChange={changeTab} items={[["overview","项目概况"],["contracts","合同管理"],["budgets","预算执行"],["invoices","发票档案"],["payments","收付款"],["expenses","项目费用"],["fundings","投入资金"],["tasks","任务管理"],["members","项目成员"],["operating-report","经营核算"]].map(([key,label])=>({key,label}))}/>}
      {tab==="overview"?<><MeetingDashboard key={detail.id} projectId={detail.id} revision={dashboardRevision} onOpen={r=>void openIssue(r)} onTab={changeTab}/><Table rowKey="field" pagination={false} size="small" columns={[{title:"项目资料",dataIndex:"field"},{title:"内容",dataIndex:"value"}]} dataSource={[{field:"编号",value:detail.project_no},{field:"名称",value:detail.name},{field:"类型",value:detail.project_type==="activity"?"活动":detail.project_type==="exhibition"?"历史会务项目":"会议"},{field:"状态",value:statuses[detail.status]??detail.status},{field:"城市",value:detail.city||"—"},{field:"酒店 / 会场",value:detail.venue||"—"},{field:"开始日期",value:detail.starts_on||"—"},{field:"结束日期",value:detail.ends_on||"—"},{field:"备注",value:detail.note||"—"}]}/></>:tab==="operating-report"?<>{mode==="settlement"&&<FundingSettlement key={detail.id} projectId={detail.id} canConfirm={canFinance&&allowed("funding")} onConfirmed={()=>{void loadProjects();void read<Project>(base+"/projects/"+detail.id).then(setDetail).catch(e=>setFailure(msg(e)))}}/>}<OperatingReport key={detail.id} projectId={detail.id}/></>:tab==="invoices"?<>
        <Tabs activeKey={poolDirection} onChange={v=>{loadVersion.current++;setPoolDirection(v as "input"|"output");setCursor(0);setPool([]);setPick([])}} items={[
          {key:"input",label:`进项发票（取得） · 已领取 ${invoiceCounts.input}`},
          {key:"output",label:`销项发票（开具） · 已领取 ${invoiceCounts.output}`},
        ]}/>
        <Alert showIcon type="info" message="进项、销项按方向一比一归入对应档案；财务分配到会务业务线的发票先进入待领取池，领取后才计入本项目，未领取的仍留在池中。"/>
        <Table rowKey="claim_id" size="small" loading={busy} dataSource={invoiceRows} onRow={r=>detailRow(()=>setInvoicePreview(claimPath(r)))} locale={{emptyText:"本项目暂无该方向已领取发票，可从下方待领取池勾选领取"}} columns={invoiceCols}/>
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
        {tab==="expenses"?<ExpenseTable rows={data} loading={busy} categories={cats} onOpen={r=>showFinance("expense",r)}/>:<Table rowKey={r=>String(r.id??r.category??r.user_id)} size="small" loading={busy} dataSource={data} scroll={tab==="contracts"?{x:1550}:undefined} onRow={r=>tab==="contracts"?detailRow(()=>setAttachment(r)):tab==="fundings"?detailRow(()=>showFinance("funding",r)):tab==="payments"?detailRow(()=>showFinance("payment",r)):{}} columns={tab==="fundings"?financeColumns("funding"):tab==="payments"?financeColumns("payment"):tab==="budgets"?[...columns(fields.budgets).filter(c=>!["budget_total","remaining"].includes(c.dataIndex)),{title:"已设预算",render:(_:unknown,r:Row)=>r.budget_configured?String(r.budget_total):"未设置"},{title:"登记支出后余额",render:(_:unknown,r:Row)=>r.budget_configured?String(r.remaining):"—"},{title:"状态",render:(_:unknown,r:Row)=><Tag color={!r.budget_configured?"default":r.over_budget?"red":"green"}>{!r.budget_configured?"未设置":r.over_budget?"超预算":"正常"}</Tag>},{title:"操作",render:(_:unknown,r:Row)=>allowed("budget")?<Button size="small" onClick={()=>open("budget",{category:r.category,initial_amount:r.initial_amount,approved_adjustment:r.approved_adjustment,note:r.note})}>设置 / 调整</Button>:"—"}]:tab==="contracts"?[...columns(fields.contracts),{title:"收付款执行",render:(_:unknown,r:Row)=><ContractProgress row={r} kind="payment"/>},{title:"收付待处理",render:(_:unknown,r:Row)=><ContractGap row={r} kind="payment"/>},{title:"发票执行",render:(_:unknown,r:Row)=><ContractProgress row={r} kind="invoice"/>},{title:"票面待处理",render:(_:unknown,r:Row)=><ContractGap row={r} kind="invoice"/>},{title:"操作",render:(_:unknown,r:Row)=><Button size="small" onClick={()=>setAttachment(r)}>详情 / 附件</Button>} ]:columns(fields[tab]??[])}/>}
      </>}
    </>}
    {expenseReference&&<ExpenseReferences key={Number(expenseReference.id)} row={expenseReference} finance={canFinance} team={team} canWrite={expenseCanWrite} canFinance={canFinance&&!closed} onClose={()=>setExpenseReference(null)} onSaved={patchRow}/>}
    {financeDetail&&<FinanceRecordDetail key={financeDetail.kind+String(financeDetail.row.id)} kind={financeDetail.kind} row={financeDetail.row} entityId={detail?.entity_id??0} canWrite={canFinance&&!closed} close={()=>setFinanceDetail(null)} onUpdated={patchRow}/>}
    {invoicePreview&&<ScopedInvoicePreview key={invoicePreview} path={invoicePreview} close={()=>setInvoicePreview(null)}/>}
    {attachment&&detail&&<ContractAttachments key={Number(attachment.id)} contractId={Number(attachment.id)} name={String(attachment.name)} canWrite={allowed("contract")} onClose={()=>setAttachment(null)}/>}
    <Modal open={modal!==null} destroyOnClose title={({project:"新建会议项目",budget:"设置分类预算",claim:"确认领取",release:"撤回领取",link:"项目内归入合同",expense:"费用登记",contract:"新建合同",funding:"登记认缴投入",payment:"登记待核对收付款",task:"新建任务"} as Record<string,string>)[modal??""]} onCancel={()=>{if(!busy)setModal(null)}} onOk={()=>void save()} confirmLoading={busy} okButtonProps={{disabled:modal==="claim"&&!claimReason.trim()}}>
      {failure&&<Alert type="error" message={failure}/>}
      <Form form={form} layout="vertical">
        {modal==="project"&&<><Form.Item name="entity_id" label="经营主体" rules={[{required:true}]}><Select options={scopes.filter(s=>owner||s.can_classify).map(s=>({value:s.entity_id,label:s.entity_name}))}/></Form.Item><Form.Item name="name" label="项目名称" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="project_no" label="项目编号（留空自动生成）"><Input/></Form.Item><Form.Item name="project_type" label="类型"><Select options={options({meeting:"会议",activity:"活动"})}/></Form.Item><Form.Item name="city" label="城市"><Input/></Form.Item><Form.Item name="venue" label="酒店 / 会场"><Input/></Form.Item><Form.Item name="starts_on" label="开始日期"><Input type="date"/></Form.Item><Form.Item name="ends_on" label="结束日期"><Input type="date"/></Form.Item><Form.Item name="note" label="备注"><Input.TextArea/></Form.Item></>}
        {(modal==="claim"||modal==="release")&&<><Form.Item name="allocation_id" hidden><Input/></Form.Item><Form.Item name="reason" label="原因" rules={[{required:true}]}><Input.TextArea onChange={e=>setClaimReason(e.target.value)}/></Form.Item></>}
        {modal==="link"&&<><Form.Item name="claim_id" hidden><Input/></Form.Item><Form.Item name="invoice_direction" hidden><Input/></Form.Item>
          <Form.Item name="contract_id" label="本项目合同（开具发票选收入合同，取得发票选支出合同）"><Select allowClear options={contracts.filter(c=>c.direction===(form.getFieldValue("invoice_direction")==="output"?"income":"expense")).map(c=>({value:Number(c.id),label:String(c.name)+" · "+String(c.contract_role_label??"")}))} onChange={()=>form.setFieldsValue({expense_id:undefined})}/></Form.Item>
          <Form.Item name="expense_id" label="或本项目费用事项"><Select disabled={form.getFieldValue("invoice_direction")==="output"} allowClear options={expenses.map(e=>({value:Number(e.id),label:String(e.description)+" · "+String(e.amount)}))} onChange={()=>form.setFieldsValue({contract_id:undefined})}/></Form.Item>
          <Form.Item name="note" label="说明"><Input.TextArea/></Form.Item></>}
        {modal==="budget"&&<><Form.Item name="category" label="费用分类" rules={[{required:true}]}><Select disabled options={cats}/></Form.Item><Form.Item name="initial_amount" label="初始预算" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="approved_adjustment" label="已批准预算调整" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="note" label="预算调整依据"><Input.TextArea/></Form.Item></>}
        {modal==="contract"&&<><Form.Item name="name" label="合同名称" rules={[{required:true}]}><Input/></Form.Item>
          <Form.Item name="contract_role" label="合同类型" rules={[{required:true}]}><Select options={[
            {value:"income_main",label:"上游收入主合同",disabled:contracts.some(c=>c.contract_role==="income_main")},
            {value:"income_amendment",label:"收入补充协议",disabled:!contracts.some(c=>c.contract_role==="income_main")},
            {value:"expense",label:"支出合同"},
          ]}/></Form.Item>
          <Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue("contract_role")==="income_amendment"?<Form.Item name="parent_contract_id" label="所属上游收入主合同" rules={[{required:true}]}><Select options={contracts.filter(c=>c.contract_role==="income_main").map(c=>({value:Number(c.id),label:String(c.contract_no)+" · "+String(c.name)}))}/></Form.Item>:null}</Form.Item>
          <Form.Item name="gross_amount" label="合同含税金额" rules={[{required:true}]}><Input/></Form.Item>
          <Form.Item name="budget_category" label="费用分类"><Select options={cats}/></Form.Item>
          <Form.Item name="status" label="状态"><Select options={options({draft:"草稿",signed:"已签订",performing:"履行中",completed:"完成",terminated:"终止"})}/></Form.Item></>}
        {modal==="funding"&&<><Alert type="info" message="认缴不代表收入或实际到账；登记后由财务匹配已审核过账银行流水。"/><Form.Item name="investor_name" label="出资人" rules={[{required:true}]}><Input/></Form.Item>{canFinance&&<Form.Item name="investor_party_id" label="对应真实往来单位（可随后由财务绑定）"><Select allowClear showSearch optionFilterProp="label" options={fundingParties.map(p=>({value:p.id,label:p.code+" · "+p.name}))}/></Form.Item>}<Form.Item name="committed_amount" label="承诺金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="share_note" label="投资协议 / 分配约定"><Input.TextArea/></Form.Item></>}
        {modal==="payment"&&<><Alert type="info" message="此处登记业务收付，不生成凭证。财务确认银行流水后再匹配。"/><Form.Item name="direction" label="方向" rules={[{required:true}]}><Select options={options({in:"收款",out:"付款"})} onChange={()=>form.setFieldsValue({contract_id:undefined})}/></Form.Item><Form.Item name="amount" label="金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item noStyle shouldUpdate>{({getFieldValue})=><Form.Item name="contract_id" label="本项目合同（可选）"><Select allowClear options={contracts.filter(c=>c.direction===(getFieldValue("direction")==="in"?"income":"expense")).map(c=>({value:Number(c.id),label:String(c.name)}))}/></Form.Item>}</Form.Item><Form.Item name="paid_on" label="业务日期" rules={[{required:true}]}><Input type="date"/></Form.Item><Form.Item name="payer_type" label="资金来源"><Select options={payer.filter(p=>p.value!=="employee")}/></Form.Item><Form.Item name="counterparty" label="往来单位"><Input/></Form.Item><Form.Item name="note" label="用途说明"><Input.TextArea/></Form.Item></>}
        {modal==="expense"&&<><Form.Item name="description" label="费用用途" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="category" label="类别"><Select options={cats}/></Form.Item><Form.Item name="amount" label="金额" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="incurred_on" label="发生日期" rules={[{required:true}]}><Input type="date"/></Form.Item><Form.Item name="payer_type" label="付款来源"><Select options={payer} onChange={v=>form.setFieldsValue({payer_user_id:undefined,reimbursement_status:v==="employee"?undefined:"none"})}/></Form.Item><Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue("payer_type")==="employee"?<>
          <Form.Item name="payer_user_id" label="实际垫付人" rules={[{required:true}]}><Select showSearch optionFilterProp="label" options={expensePayers.map(p=>({value:p.id,label:p.name}))}/></Form.Item>
          <Form.Item name="reimbursement_status" label="是否报销" rules={[{required:true}]}><Select options={reimburse}/></Form.Item></>:null}</Form.Item></>}
        {modal==="task"&&<><Form.Item name="title" label="任务名称" rules={[{required:true}]}><Input/></Form.Item><Form.Item name="due_on" label="期限"><Input type="date"/></Form.Item><Form.Item name="status" label="状态"><Select options={options({todo:"待处理",doing:"执行中",done:"完成",blocked:"阻塞"})}/></Form.Item></>}
      </Form>
    </Modal>
  </section>
}

