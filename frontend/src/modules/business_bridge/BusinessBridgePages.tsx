import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Alert, Button, Input, Modal, Select, Space, Table, Tag, Tooltip } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type UserProfile } from "../../shared/api/l1";
import { l2Api, type AccountItem } from "../../shared/api/l2";
import { l3Api, type InvoicePreviewDTO } from "../../shared/api/l3";
import { InvoicePreview } from "../treasury/InvoicePreview";

const base="/api/v1/business-bridge";
const get=<T,>(path:string)=>apiFetch<T>(base+path);
const put=<T,>(path:string,data:unknown)=>apiFetch<T>(base+path,{method:"PUT",body:JSON.stringify(data)});
const post=<T,>(path:string,data:unknown)=>apiFetch<T>(base+path,{method:"POST",body:JSON.stringify(data)});
const status:Record<string,string>={unassigned:"未归属",partial:"部分归属",assigned:"已归属"};
const claimLabel:Record<string,string>={unassigned_business:"待分配业务",available:"待项目领取",claimed:"已领取",blocked_red:"待关联原蓝票",not_required:"无需领取"};
const canFinance=(u:UserProfile)=>u.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r));
const err=(e:unknown)=>e instanceof Error?e.message:"请求失败";
// 与「发票税务 · 取得发票 / 开具发票」保持同一套税率与红冲展示口径。
const RATE_COLORS:Record<string,string>={"13":"blue","9":"cyan","6":"purple","3":"orange","1":"gold","0":"default"};
const rateText=(value:string)=>{const n=Number(value);if(!Number.isFinite(n))return value;return n<=1?`${Math.round(n*100)}%`:`${n}%`};
type Money={net:string;tax:string};
type Classification=Money&{target_id:number};
type Allocation=Money&{id:number;business_line_id:number;business_line_code?:string;business_line_name?:string;classification_status:string;classifications:Classification[];claim_status?:"claimed"|"unclaimed"|"blocked_red";claim_targets?:ClaimTarget[]};
type Invoice=Money&{id:number;entity_id:number;invoice_no:string;invoice_type?:string;direction:string;issue_date:string;counterparty_name:string;currency:string;item_summary?:string;raw_invoice_fields?:Record<string,string>;total:string;remaining_net:string;remaining_tax:string;version:number;assignment_status:string;legacy_business_line_id:number|null;allocations:Allocation[];is_red?:boolean;original_invoice_no?:string|null;red_offset_status?:"none"|"partial"|"full"|"red";red_offset_invoice_nos?:string[];business_line_name?:string|null;claim_status?:"unassigned_business"|"available"|"claimed"|"blocked_red"|"not_required";claimed_project_code?:string|null;claimed_project_name?:string|null;claimed_at?:string|null;claimed_by_name?:string|null};
type ClaimTarget={claim_id?:number;target_id:number;code:string|null;name:string|null;kind:string|null;net:string;tax:string;account_id?:number|null;payer_type?:string;payer_user_id?:number|null;payer_user_name?:string|null;reimbursement_intent?:string;claimed_at?:string|null;claimed_by_name?:string|null};
type InboxRow=Allocation&{invoice_id:number;invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;entity_id:number;entity_name?:string;item_summary:string;tax_rates:string[];tax_status?:string;red_offset_status?:"none"|"partial"|"full"|"red";red_flushed_amount?:string;red_offset_invoice_nos?:string[];assignment_status:string;version:number;claim_status:"claimed"|"unclaimed"|"blocked_red";claim_targets:ClaimTarget[];is_red?:boolean;original_invoice_no?:string|null};
type Scope={entity_id:number;entity_name:string;business_line_id:number;business_line_code:string;business_line_name:string;can_classify:boolean};
type Target={id:number;code:string;name:string;kind:string;meeting_address?:string};
type EditRow=Money&{target:number|undefined};

function SplitEditor({title,initial,options,save,close}:{title:string;initial:EditRow[];options:{value:number;label:string}[];save:(rows:EditRow[],reason:string)=>Promise<void>;close:()=>void}){
    const [rows,setRows]=useState<EditRow[]>(initial);
    const [reason,setReason]=useState("");
    const [failure,setFailure]=useState("");
    const [busy,setBusy]=useState(false);
    function change(idx:number,value:Partial<EditRow>){setRows(rs=>rs.map((r,i)=>i===idx?{...r,...value}:r))}
    async function submit(){setBusy(true);setFailure("");try{
        if(!reason.trim()||rows.some(r=>!r.target||!r.net.trim()||!r.tax.trim()))throw Error("请完整填写归属目标、金额和原因");
        await save(rows,reason.trim());close();
    }catch(e){setFailure(err(e))}finally{setBusy(false)}}
    return <Modal open title={title} onCancel={close} onOk={submit} confirmLoading={busy} okText="确认保存" width={760} destroyOnClose>
        <Alert type="info" message="填写有符号未税金额和税额；红票填负数。可部分分配，删除全部行并填写原因可撤回。保存后以服务端验证为准。" />
        {failure&&<Alert type="error" message={failure}/>}
        {rows.map((r,i)=><Space key={i} style={{display:"flex",marginTop:8}} wrap>
          <Select style={{width:230}} value={r.target} options={options} placeholder="归属目标" onChange={v=>change(i,{target:v})}/>
          <Input style={{width:130}} value={r.net} placeholder="未税金额" onChange={e=>change(i,{net:e.target.value})}/>
          <Input style={{width:110}} value={r.tax} placeholder="税额" onChange={e=>change(i,{tax:e.target.value})}/>
          <Button danger onClick={()=>setRows(rs=>rs.filter((_,j)=>j!==i))}>移除</Button>
        </Space>)}
        <Space style={{marginTop:12}}><Button onClick={()=>setRows(rs=>[...rs,{target:undefined,net:"",tax:"0"}])}>增加分配行</Button></Space>
        <Input.TextArea style={{marginTop:12}} placeholder="分配、修改或撤回原因（必填）" value={reason} onChange={e=>setReason(e.target.value)}/>
    </Modal>
}
export function FinanceAssignmentPage({currentUser,direction:fixedDirection}:{currentUser:UserProfile;direction?:"input"|"output"}){
    const [direction,setDirection]=useState(fixedDirection??"input");
    const [items,setItems]=useState<Invoice[]>([]);
    const [lines,setLines]=useState<{value:number;label:string}[]>([]);
    const [entities,setEntities]=useState<{value:number;label:string}[]>([]);
    const [entity,setEntity]=useState<number>();
    const [filter,setFilter]=useState("all");
    const [lineFilter,setLineFilter]=useState<number>();
    const [claimFilter,setClaimFilter]=useState("all");
    const [cursor,setCursor]=useState(0);
    const [edit,setEdit]=useState<Invoice|null>(null);
    const [failure,setFailure]=useState("");
    const [busy,setBusy]=useState(false);
    const reload=useCallback(async()=>{
        setBusy(true);setFailure("");setItems([]);
        try{const q=new URLSearchParams({direction,assignment:filter,after_id:String(cursor),limit:"100"});if(entity)q.set("entity_id",String(entity));
            if(lineFilter)q.set("business_line_id",String(lineFilter));if(claimFilter!=="all")q.set("claim_status",claimFilter);
            setItems(await get<Invoice[]>("/finance/invoices?"+q.toString()));
        }catch(e){setFailure(err(e))}finally{setBusy(false)}
    },[direction,entity,cursor,filter,lineFilter,claimFilter]);
    useEffect(()=>{void reload()},[reload]);
    useEffect(()=>{Promise.all([l1Api.entities(),l1Api.businessLines()]).then(([es,ls])=>{
        setEntities(es.filter(e=>e.is_active).map(e=>({value:e.id,label:e.name})));
        setLines(ls.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name})))
    }).catch(e=>setFailure(err(e)))},[]);
    return <section>
        <h2>发票业务归属</h2><Alert message="一级归属仅由财务维护；项目内部分类由项目自己完成。不生成会计凭证。" type="info"/>
        {failure&&<Alert type="error" message={failure}/>}
        <Space wrap style={{margin:"12px 0"}}>
        {!fixedDirection&&<Select value={direction} onChange={v=>{setDirection(v);setCursor(0)}} options={[{value:"input",label:"取得发票"},{value:"output",label:"开具发票"}]}/>}
        <Select allowClear placeholder="经营主体" style={{width:200}} options={entities} value={entity} onChange={v=>{setEntity(v);setCursor(0)}}/>
        <Select allowClear placeholder="业务线" style={{width:160}} options={lines} value={lineFilter} onChange={v=>{setLineFilter(v);setCursor(0)}}/>
        <Select value={filter} style={{width:130}} onChange={v=>{setFilter(v);setCursor(0)}} options={[{value:"all",label:"全部归属"},...Object.entries(status).map(([value,label])=>({value,label}))]}/>
        <Select value={claimFilter} style={{width:160}} onChange={v=>{setClaimFilter(v);setCursor(0)}}
          options={[{value:"all",label:"全部领取状态"},...Object.entries(claimLabel).map(([value,label])=>({value,label}))]}/>
        <Button onClick={()=>void reload()}>刷新</Button><Button disabled={cursor===0} onClick={()=>setCursor(0)}>首页</Button>
        <Button disabled={items.length!==100} onClick={()=>setCursor(items[items.length-1].id)}>下一批</Button>
        </Space>
        <Table rowKey="id" size="small" loading={busy} pagination={false} dataSource={items} columns={[
            {title:"发票号码",dataIndex:"invoice_no"},{title:"开票日期",dataIndex:"issue_date"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"开票内容",dataIndex:"item_summary",ellipsis:true},
            {title:"币种",dataIndex:"currency",width:64},{title:"含税金额",dataIndex:"total",align:"right"},{title:"待分未税",dataIndex:"remaining_net",align:"right"},{title:"待分税额",dataIndex:"remaining_tax",align:"right"},
            {title:"归属",width:110,render:(_,r)=><Space size={4}><Tag color={r.assignment_status==="unassigned"?"red":r.assignment_status==="partial"?"orange":"green"}>{status[r.assignment_status]}</Tag>{r.legacy_business_line_id&&!r.allocations.length?<Tag>旧字段</Tag>:null}</Space>},
            {title:"所属业务线",width:150,render:(_,r)=>r.business_line_name?<Space size={4} wrap>{r.business_line_name.split("/").map((n,i)=><Tag key={i}>{n}</Tag>)}</Space>:<span className="muted">—</span>},
            {title:"项目领取",width:180,render:(_,r)=>{
              const map:Record<string,{color:string;text:string}>={unassigned_business:{color:"red",text:"待分配业务"},available:{color:"orange",text:"待项目领取"},claimed:{color:"green",text:"已领取"},blocked_red:{color:"volcano",text:"待关联原蓝票"},not_required:{color:"default",text:"无需领取"}};
              const s=map[r.claim_status??""]??{color:"default",text:"—"};
              return <Space size={4} wrap><Tag color={s.color}>{s.text}</Tag>
                {r.claimed_project_code&&<Tag color="blue">{r.claimed_project_code}</Tag>}
                {r.claimed_at&&<span className="muted">{r.claimed_at.slice(0,10)}</span>}</Space>}},
            {title:"操作",width:110,render:(_,r)=><Button size="small" disabled={!canFinance(currentUser)} onClick={()=>setEdit(r)}>分配 / 撤回</Button>}
        ]}/>
        {edit&&<SplitEditor key={edit.id} title={"财务归属："+edit.invoice_no+"（未税 "+edit.net+" / 税 "+edit.tax+"）"} options={lines}
          initial={edit.allocations.length?edit.allocations.map(a=>({target:a.business_line_id,net:a.net,tax:a.tax})):[{target:undefined,net:edit.net,tax:edit.tax}]}
          close={()=>setEdit(null)} save={async(rs,reason)=>{await put("/finance/invoices/"+edit.id+"/allocations",{version:edit.version,reason,splits:rs.map(r=>({business_line_id:r.target,net:r.net,tax:r.tax}))});await reload()}}/>}
    </section>
}
type PagedInvoices={items:Invoice[];total:number;scope_total:number;page:number;page_size:number};

/** 公共分摊发票：排版与「进项-取得发票」一致（页头 + 单卡片工具栏 + 分页表格 + 双击票据预览）。 */
export function SharedInvoicePage({currentUser,onNavigate}:{currentUser:UserProfile;onNavigate:(path:string)=>void}){
    const [entities,setEntities]=useState<{value:number;label:string}[]>([]);
    const [lines,setLines]=useState<{value:number;label:string}[]>([]);
    const [sharedId,setSharedId]=useState<number>();
    const [entity,setEntity]=useState<number>();
    const [year,setYear]=useState<number>();
    const [assignment,setAssignment]=useState("all");
    const [keyword,setKeyword]=useState("");
    const [search,setSearch]=useState("");
    const [page,setPage]=useState(1);
    const [pageSize,setPageSize]=useState(20);
    const [data,setData]=useState<PagedInvoices>({items:[],total:0,scope_total:0,page:1,page_size:20});
    const [loading,setLoading]=useState(false);
    const [failure,setFailure]=useState("");
    const [edit,setEdit]=useState<Invoice|null>(null);
    const [face,setFace]=useState<{row:Invoice;data:InvoicePreviewDTO|null;loading:boolean;error:string}|null>(null);

    useEffect(()=>{Promise.all([l1Api.entities(),l1Api.businessLines()]).then(([es,ls])=>{
        setEntities(es.filter(e=>e.is_active).map(e=>({value:e.id,label:e.name})));
        const allowed=ls.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code));
        setLines(allowed.map(l=>({value:l.id,label:l.name})));
        setSharedId(allowed.find(l=>l.code==="shared")?.id);
    }).catch(e=>setFailure(err(e)))},[]);

    const reload=useCallback(async()=>{
        if(!sharedId)return;
        setLoading(true);setFailure("");
        try{
            const q=new URLSearchParams({direction:"input",business_line_id:String(sharedId),
                page:String(page),page_size:String(pageSize)});
            if(entity)q.set("entity_id",String(entity));
            if(year)q.set("year",String(year));
            if(assignment!=="all")q.set("assignment",assignment);
            if(search)q.set("search",search);
            setData(await get<PagedInvoices>("/finance/invoices/page?"+q.toString()));
        }catch(e){setFailure(err(e))}finally{setLoading(false)}
    },[sharedId,entity,year,assignment,search,page,pageSize]);
    useEffect(()=>{void reload()},[reload]);

    const entityName=(id:number)=>entities.find(e=>e.value===id)?.label??`主体 #${id}`;
    const lineName=(id:number)=>lines.find(l=>l.value===id)?.label??`业务 #${id}`;

    async function openFace(row:Invoice){
        setFace({row,data:null,loading:true,error:""});
        try{setFace({row,data:await l3Api.invoiceFacePreview(row.id),loading:false,error:""})}
        catch(e){setFace({row,data:null,loading:false,error:e instanceof Error?e.message:"无法读取发票原件"})}
    }

    return <div>
        <div className="wos-page-header">
            <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
                <h1 className="wos-page-title" style={{margin:0}}>公共分摊发票</h1>
                {!loading&&!failure&&<Tag color="blue" style={{marginInlineEnd:0}}>共 {data.total}</Tag>}
            </div>
            <div className="wos-header-actions">
                <Button onClick={()=>void reload()}>刷新</Button>
                <Button onClick={()=>onNavigate("/treasury/invoices-assignment")}>多项目拆分归属</Button>
                <Button onClick={()=>onNavigate("/treasury/invoices-in")}>进项-取得发票</Button>
            </div>
        </div>
        <div className="card" style={{padding:"8px 12px",marginTop:10}}>
            <Space size={[6,6]} wrap align="center">
                <Select placeholder="全部主体" allowClear style={{width:155}} value={entity} options={entities}
                    onChange={v=>{setEntity(v);setPage(1)}}/>
                <Select placeholder="年份" allowClear style={{width:100}} value={year}
                    options={Array.from({length:10},(_,i)=>new Date().getFullYear()+1-i).map(y=>({value:y,label:`${y} 年`}))}
                    onChange={v=>{setYear(v);setPage(1)}}/>
                <Select style={{width:120}} value={assignment} onChange={v=>{setAssignment(v);setPage(1)}}
                    options={[{value:"all",label:"全部归属"},{value:"assigned",label:"已归属"},{value:"partial",label:"部分归属"},{value:"unassigned",label:"未归属"}]}/>
                <Input.Search allowClear value={keyword} placeholder="关键词：号码/单位/开票内容" style={{width:240}}
                    onChange={e=>{const v=e.target.value;setKeyword(v);if(!v){setSearch("");setPage(1)}}}
                    onSearch={v=>{setSearch(v.trim());setPage(1)}}/>
            </Space>
            {failure&&<Alert style={{marginTop:10}} showIcon type="error" message="发票加载失败" description={failure}
                action={<Button size="small" onClick={()=>void reload()}>重试</Button>}/>}
            <Table rowKey="id" size="small" loading={loading} dataSource={data.items} style={{marginTop:10}} scroll={{x:"max-content"}}
                pagination={{current:page,pageSize,total:data.total,showSizeChanger:true,pageSizeOptions:["20","50","100"],
                    showTotal:n=>`共 ${n} 张`}}
                onChange={p=>{setPage(p.current??1);setPageSize(p.pageSize??20)}}
                locale={{emptyText:failure?"读取失败":loading?"正在读取":"当前范围暂无公共分摊发票"}}
                onRow={r=>({onDoubleClick:()=>void openFace(r)})}
                columns={[
                    {title:"归属状态",width:110,fixed:"left",render:(_,r)=><Tag color={r.assignment_status==="unassigned"?"red":r.assignment_status==="partial"?"orange":"green"}>{status[r.assignment_status]??r.assignment_status}</Tag>},
                    {title:"发票号码",dataIndex:"invoice_no",width:170,ellipsis:true},
                    {title:"开票日期",dataIndex:"issue_date",width:110},
                    {title:"发票票种",width:120,render:(_,r)=><span>{r.raw_invoice_fields?.["发票票种"]||r.raw_invoice_fields?.["票种"]||r.raw_invoice_fields?.["发票类型"]||r.invoice_type||"—"}</span>},
                    {title:"红蓝字 / 对冲",width:130,render:(_,r)=>{
                        const offset=r.red_offset_status;
                        const label=r.is_red?"红字冲销":offset==="full"?"蓝字·已全额红冲":offset==="partial"?"蓝字·部分红冲":"蓝字";
                        const detail=r.is_red?(r.original_invoice_no?`原蓝票：${r.original_invoice_no}`:"红字发票"):r.red_offset_invoice_nos?.length?`关联红票：${r.red_offset_invoice_nos.join("、")}`:"蓝字发票";
                        return <Tooltip title={detail}><Tag color={r.is_red?"red":offset==="partial"?"orange":offset==="full"?"default":"blue"}>{label}</Tag></Tooltip>;
                    }},
                    {title:"价税合计",dataIndex:"total",width:120,align:"right"},
                    {title:"未税金额",dataIndex:"net",width:110,align:"right"},
                    {title:"税额",dataIndex:"tax",width:100,align:"right"},
                    {title:"经营主体",width:150,ellipsis:true,render:(_,r)=>entityName(r.entity_id)},
                    {title:"销售方",dataIndex:"counterparty_name",width:160,ellipsis:true},
                    ...(["数电发票号码","销方识别号","购买方名称","税收分类编码","货物或应税劳务名称"] as const).map(key=>({
                        title:key,width:key==="购买方名称"||key==="货物或应税劳务名称"?170:140,ellipsis:true,
                        render:(_:unknown,r:Invoice)=>{const value=r.raw_invoice_fields?.[key]||(key==="货物或应税劳务名称"?r.item_summary:"");return <Tooltip title={value||"该票种原始清单未提供此字段"}><span>{value||"—"}</span></Tooltip>}
                    })),
                    {title:"开票内容",dataIndex:"item_summary",width:200,ellipsis:true},
                    {title:"税率",width:90,render:(_,r)=><Tooltip title={r.raw_invoice_fields?.["税率"]||"该票种原始清单未提供此字段"}>{r.raw_invoice_fields?.["税率"]||"—"}</Tooltip>},
                    {title:"所属业务（可调整）",width:170,ellipsis:true,render:(_,r)=><Tooltip title={r.business_line_name||"暂无业务归属"}><span>{r.business_line_name||"—"}</span></Tooltip>},
                    {title:"公共分摊归属",width:200,render:(_,r)=>{
                        const own=r.allocations.filter(a=>a.business_line_code==="shared");
                        if(!own.length)return <span className="muted">—</span>;
                        return <Space size={4} wrap>{r.allocations.map(a=><Tag key={a.id} color={a.business_line_code==="shared"?"blue":undefined}>
                            {lineName(a.business_line_id)} {a.net}+{a.tax}</Tag>)}</Space>}},
                    {title:"项目领取",width:110,render:(_,r)=>r.claim_status==="not_required"?<Tag>无需领取</Tag>:<Tag color="orange">含项目部分</Tag>},
                    {title:"操作",width:140,fixed:"right",render:(_,r)=><Space size={0}>
                        <Button size="small" type="link" disabled={!canFinance(currentUser)} onClick={()=>setEdit(r)}>分配/撤回</Button>
                        <Button size="small" type="link" onClick={()=>void openFace(r)}>详情</Button>
                    </Space>},
                ]}/>
        </div>
        {edit&&<SplitEditor key={edit.id} title={"财务归属："+edit.invoice_no+"（未税 "+edit.net+" / 税 "+edit.tax+"）"} options={lines}
            initial={edit.allocations.length?edit.allocations.map(a=>({target:a.business_line_id,net:a.net,tax:a.tax})):[{target:undefined,net:edit.net,tax:edit.tax}]}
            close={()=>setEdit(null)} save={async(rs,reason)=>{
                await put("/finance/invoices/"+edit.id+"/allocations",{version:edit.version,reason,splits:rs.map(r=>({business_line_id:r.target,net:r.net,tax:r.tax}))});
                await reload()}}/>}
        {face&&<InvoicePreview data={face.data} loading={face.loading} error={face.error} close={()=>setFace(null)}
            project={"公共分摊 · 未税 "+face.row.net+" / 税 "+face.row.tax}
            actions={<Button size="small" type="primary" onClick={()=>setFace(null)}>关闭</Button>}/>}
    </div>;
}

export function ProjectInvoiceInbox({businessCode,initialDirection}:{businessCode:"coffee"|"exhibition"|"alsvid";initialDirection?:"input"|"output"}){
    const [scopes,setScopes]=useState<Scope[]>([]);
    const [entity,setEntity]=useState<number>();
    const direction:"input"|"output"=businessCode==="exhibition"?(initialDirection??"input"):"input";
    const [claimFilter,setClaimFilter]=useState<"unclaimed"|"claimed"|"all"|"blocked_red">("unclaimed");
    const [items,setItems]=useState<InboxRow[]>([]);
    const [targets,setTargets]=useState<Target[]>([]);
    const [targetId,setTargetId]=useState<number>();
    const [pick,setPick]=useState<number[]>([]);
    const [claimOpen,setClaimOpen]=useState(false);
    const [editingClaim,setEditingClaim]=useState<{row:InboxRow;claim:ClaimTarget}|null>(null);
    const [claimReason,setClaimReason]=useState("");
    const [accounts,setAccounts]=useState<AccountItem[]>([]);
    const [accountId,setAccountId]=useState<number>();
    const [accountsLoading,setAccountsLoading]=useState(false);
    const [accountsError,setAccountsError]=useState("");
    const [payerType,setPayerType]=useState<"company"|"employee">("company");
    const [payerUserId,setPayerUserId]=useState<number>();
    const [reimbursementIntent,setReimbursementIntent]=useState<"pending"|"self_paid">("pending");
    const [payers,setPayers]=useState<{id:number;name:string}[]>([]);
    const [payersLoading,setPayersLoading]=useState(false);
    const [payersError,setPayersError]=useState("");
    const [face,setFace]=useState<{row:InboxRow;data:InvoicePreviewDTO|null;loading:boolean;error:string}|null>(null);
    const [failure,setFailure]=useState("");const [busy,setBusy]=useState(false);const [notice,setNotice]=useState("");
    const [cursor,setCursor]=useState(0);
    const listGeneration=useRef(0);
    const selected=scopes.find(s=>s.entity_id===entity&&s.business_line_code===businessCode);
    const line=selected?.business_line_id;
    const query="entity_id="+entity+"&business_line_id="+line;
    const invoiceQuery=query+"&direction="+(businessCode==="exhibition"?direction:"input");
    useEffect(()=>{setEntity(undefined);setScopes([]);setTargetId(undefined);setPick([]);
        get<Scope[]>("/project/scopes").then(s=>{const list=s.filter(x=>x.business_line_code===businessCode);setScopes(list);setEntity(list.length===1?list[0].entity_id:undefined)}).catch(e=>setFailure(err(e)))},[businessCode]);
    const reload=useCallback(async(claimOverride?:string)=>{
        const generation=++listGeneration.current;
        setItems([]);setPick([]);if(!entity||!line){setBusy(false);return;}
        setBusy(true);setFailure("");
        try{const [rows,targetRows]=await Promise.all([
            get<InboxRow[]>("/project/inbox?"+invoiceQuery+"&claim="+(claimOverride??claimFilter)+"&after_id="+cursor),
            get<Target[]>("/project/targets?"+query),
        ]);
            if(generation===listGeneration.current){setItems(rows);setTargets(targetRows)}}
        catch(e){if(generation===listGeneration.current)setFailure(err(e))}
        finally{if(generation===listGeneration.current)setBusy(false)}
    },[entity,line,invoiceQuery,cursor,claimFilter,query]);
    useEffect(()=>{void reload()},[reload]);
    const meetings=targets.filter(t=>businessCode==="exhibition"?t.kind==="meeting":t.kind!=="contract");
    const meetingLabel=(t:Target)=>[t.code,t.name,t.meeting_address?`地点：${t.meeting_address}`:""].filter(Boolean).join(" · ");
    const renderMeetingOption=(option:{value?:unknown;label?:ReactNode})=>{
        const target=meetings.find(t=>t.id===Number(option.value));
        if(!target)return option.label;
        return <div style={{lineHeight:1.5,padding:"2px 0"}}>
          <div>{target.code} · {target.name}</div>
          <div style={{fontSize:12,color:"#718096",whiteSpace:"normal"}}>地点：{target.meeting_address||"暂无地点"}</div>
        </div>;
    };
    const picked=items.filter(r=>pick.includes(r.id));
    // 表格其余列与「发票税务」台账一字不差，仅领取相关列按会务口径替换。
    const isOffsetRow=(r:InboxRow)=>r.red_offset_status==="full"||r.red_offset_status==="red";
    const strike=(r:InboxRow,text:string)=><span className={isOffsetRow(r)?"wos-strike":undefined}>{text}</span>;
    const entityName=(id:number)=>scopes.find(s=>s.entity_id===id)?.entity_name??`主体 #${id}`;
    async function openFace(row:InboxRow){
        setFace({row,data:null,loading:true,error:""});
        try{setFace({row,data:await l3Api.invoiceFacePreview(row.invoice_id),loading:false,error:""})}
        catch(e){setFace({row,data:null,loading:false,error:e instanceof Error?e.message:"无法读取发票原件"})}
    }
    useEffect(()=>{
        if(!editingClaim)setAccountId(undefined);setAccounts([]);setAccountsError("");
        if(!claimOpen||businessCode!=="exhibition")return;
        let active=true;setAccountsLoading(true);
        l2Api.accounts()
          .then(rows=>{if(active){setAccounts(rows);if(editingClaim)setAccountId(editingClaim.claim.account_id??undefined)}})
          .catch(e=>{if(active)setAccountsError(err(e))})
          .finally(()=>{if(active)setAccountsLoading(false)});
        return ()=>{active=false};
    },[claimOpen,businessCode,direction,editingClaim]);
    useEffect(()=>{
        setPayers([]);setPayersError("");if(!editingClaim)setPayerUserId(undefined);setPayersLoading(false);
        if(!claimOpen||businessCode!=="exhibition"||direction!=="input"||!targetId||!entity||!line)return;
        let active=true;setPayersLoading(true);
        get<{id:number;name:string}[]>(`/project/targets/${targetId}/expense-payers?entity_id=${entity}&business_line_id=${line}`)
          .then(rows=>{if(active)setPayers(rows)})
          .catch(e=>{if(active)setPayersError(err(e))})
          .finally(()=>{if(active)setPayersLoading(false)});
        return()=>{active=false}
    },[claimOpen,businessCode,direction,targetId,entity,line,editingClaim]);
    useEffect(()=>{
        if(!claimOpen||payerType!=="employee"||payerUserId||payersLoading||payers.length===0)return;
        const preferred=payers.length===1?payers[0]:undefined;
        if(preferred)setPayerUserId(preferred.id);
    },[claimOpen,payerType,payerUserId,payers,payersLoading]);
    const accountOptions=accounts.filter(a=>a.is_active&&(direction==="input"?["cost","expense"].includes(a.category):a.category==="revenue")&&!accounts.some(child=>child.parent_code===a.code))
      .map(a=>({value:a.id,label:`${a.code} · ${a.name}`}));
    const payerChoice=payerType==="employee"&&payerUserId?`employee:${payerUserId}`:"company";
    const payerOptions=[{value:"company",label:"公司付款（无需个人报销）"},...payers.map(p=>({value:`employee:${p.id}`,label:p.name}))];
    async function submitClaim(){
        if(!targetId){setFailure("请先选择要领取到的会议");return}
        if(!editingClaim&&!pick.length){setFailure("请先勾选待领取发票");return}
        if(businessCode!=="exhibition"&&!claimReason.trim()){setFailure("请填写领取原因");return}
        if(businessCode==="exhibition"&&!accountId){setFailure("请选择标准会计科目");return}
        if(businessCode==="exhibition"&&direction==="input"&&payerType==="employee"&&!payerUserId){setFailure("请选择报销人");return}
        setBusy(true);setFailure("");
        try{
            if(editingClaim?.claim.claim_id){
                await post(`/project/claims/${editingClaim.claim.claim_id}/target`,{
                    target_id:targetId,account_id:accountId,payer_type:direction==="input"?payerType:"company",
                    payer_user_id:direction==="input"&&payerType==="employee"?payerUserId:null,
                    reimbursement_intent:direction==="input"&&payerType==="employee"?reimbursementIntent:"none",
                    reason:"从领取窗口保存修改",
                });
                setClaimOpen(false);setEditingClaim(null);
                setNotice("已保存发票领取信息修改。");setClaimFilter("claimed");setCursor(0);await reload("claimed");return;
            }
            const result=await post<{claimed:number;skipped:number;claimed_net:string;claimed_tax:string}>(businessCode==="exhibition"?"/project/contract-claims":"/project/claims",
                {entity_id:entity,business_line_id:line,target_id:targetId,allocation_ids:pick,...(businessCode==="exhibition"?{
                    account_id:accountId,
                    ...(direction==="input"?{payer_type:payerType,payer_user_id:payerType==="employee"?payerUserId:null,
                      reimbursement_intent:payerType==="employee"?reimbursementIntent:"none"}:{})
                }:{reason:claimReason.trim()})});
            setClaimOpen(false);setEditingClaim(null);
            const target=meetings.find(t=>t.id===targetId);
            setNotice(`已领取 ${result.claimed} 张到 ${target?.code??""} ${target?.name??""}，未税 ${result.claimed_net} / 税额 ${result.claimed_tax}`+(result.skipped?`，${result.skipped} 张此前已在本会议`:""));
            setClaimFilter("claimed");setCursor(0);
            await reload("claimed");
        }catch(e){setFailure(err(e))}finally{setBusy(false)}
    }
    const claimedNet=items.filter(r=>r.claim_status==="claimed").reduce((s,r)=>s+Number(r.net),0);
    const pool=<>
        <Space className="wos-invoice-claim-toolbar" style={{marginBottom:6}} wrap>
          {scopes.length>1&&<Select placeholder="选择经营主体" style={{width:200}} value={entity} options={scopes.map(s=>({value:s.entity_id,label:s.entity_name}))} onChange={v=>{setEntity(v);setTargetId(undefined);setCursor(0)}}/>}
          <Select value={claimFilter} style={{width:170}} onChange={v=>{setClaimFilter(v);setCursor(0)}}
            options={[{value:"unclaimed",label:"待领取"},{value:"claimed",label:"已领取"},{value:"blocked_red",label:"待关联原蓝票"},{value:"all",label:"全部"}]}/>
          <Tag color="orange">待领取 {items.filter(r=>r.claim_status==="unclaimed").length}</Tag>
          <Tag color="green">已领取 {items.filter(r=>r.claim_status==="claimed").length}</Tag>
          {claimFilter==="claimed"&&<span className="muted">已领取未税合计 {claimedNet.toFixed(2)}</span>}
          {claimFilter==="blocked_red"&&<span className="muted">红票需先关联原蓝票才能领取</span>}
          <Select style={{width:280}} placeholder="选择领取到的会议 / 项目" value={targetId} onChange={setTargetId}
            options={meetings.map(t=>({value:t.id,label:meetingLabel(t)}))}/>
          <Button type="primary" disabled={!targetId||!pick.length} onClick={()=>{setEditingClaim(null);setClaimReason("");setAccountId(undefined);setPayerType("company");setPayerUserId(undefined);setReimbursementIntent("pending");setFailure("");setClaimOpen(true)}}>领取选中到项目</Button>
          {!!pick.length&&<span className="muted">已选 {pick.length} 张，未税 {picked.reduce((s,r)=>s+Number(r.net),0).toFixed(2)}</span>}
          <span className="muted">来源：发票税务的业务归属状态；项目领取只建立业务归属，不生成会计凭证</span>
        </Space>
        <Table<InboxRow> className="wos-invoice-claim-table" rowKey="id" size="small" tableLayout="fixed" loading={busy} pagination={false} dataSource={items}
          style={{marginTop:6}} scroll={{x:"max-content"}}
          locale={{emptyText:"当前范围暂无发票"}}
          rowSelection={{selectedRowKeys:pick,preserveSelectedRowKeys:true,onChange:k=>setPick(k as number[]),
            getCheckboxProps:r=>({disabled:r.claim_status!=="unclaimed",name:r.invoice_no})}}
          onRow={r=>({onDoubleClick:()=>void openFace(r)})}
          rowClassName={r=>isOffsetRow(r)?"wos-row-red-offset":r.red_offset_status==="partial"?"wos-row-red-partial":""}
          columns={[
          {title:"领取状态",width:92,fixed:"left",render:(_,r)=>r.claim_status==="claimed"?<Tag color="green">已领取</Tag>
            :r.claim_status==="blocked_red"?<Tag color="volcano">待关联原蓝票</Tag>:<Tag color="orange">待领取</Tag>},
          {title:"领取到",width:145,ellipsis:{showTitle:false},render:(_,r)=>r.claim_targets.length
            ?<Space size={[2,2]} wrap>{r.claim_targets.map(c=><Tooltip key={c.claim_id??c.target_id} title={`${c.code??""} ${c.name??""}`.trim()}><Tag color="blue" style={{maxWidth:130,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",marginInlineEnd:0}}>{c.code} {c.name}</Tag></Tooltip>)}</Space>
            :<span className="muted">—</span>},
          ...(businessCode==="exhibition"&&direction==="input"?[{title:"付款 / 报销人",width:128,render:(_:unknown,r:InboxRow)=>r.claim_targets.length
            ?<Space size={[2,2]} wrap>{r.claim_targets.map(c=>{const personal=c.payer_type==="employee";const intent=c.reimbursement_intent;const label=personal?`${c.payer_user_name||"未指定人员"} · ${intent==="self_paid"?"个人承担":"待报销"}`:"公司付款";return <Tag key={c.claim_id??c.target_id} color={personal?"gold":"default"}>{label}</Tag>})}</Space>
            :<span className="muted">—</span>}] :[]),
          {title:"操作",width:88,render:(_,r)=><Space size={0}>
            {businessCode==="exhibition"&&r.claim_status==="unclaimed"&&<Button size="small" type="link" onClick={()=>{setEditingClaim(null);setPick([r.id]);setClaimReason("");setAccountId(undefined);setPayerType("company");setPayerUserId(undefined);setReimbursementIntent("pending");setFailure("");setClaimOpen(true)}}>领取</Button>}
            {businessCode==="exhibition"&&r.claim_status==="claimed"&&r.claim_targets.length===1&&r.claim_targets[0].claim_id&&<Button size="small" type="link" onClick={()=>{const claim=r.claim_targets[0];setEditingClaim({row:r,claim});setPick([r.id]);setTargetId(claim.target_id);setAccountId(claim.account_id??undefined);setPayerType(claim.payer_type==="employee"?"employee":"company");setPayerUserId(claim.payer_user_id??undefined);setReimbursementIntent(claim.reimbursement_intent==="self_paid"?"self_paid":"pending");setFailure("");setClaimOpen(true)}}>修改领取</Button>}
          </Space>},
          {title:"红蓝字 / 对冲",width:125,ellipsis:{showTitle:false},render:(_,r)=>{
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
          {title:"经营主体",width:150,ellipsis:{showTitle:false},render:(_,r)=>{const n=r.entity_name||entityName(r.entity_id);return <Tooltip title={n}><span>{n}</span></Tooltip>}},
          {title:"发票号码",dataIndex:"invoice_no",width:170,ellipsis:true,render:(v:string,r)=>strike(r,v)},
          {title:"开票日期",dataIndex:"issue_date",width:96},
          {title:direction==="input"?"销售方":"购买方",dataIndex:"counterparty_name",width:170,ellipsis:{showTitle:false},render:(v:string)=><Tooltip title={v}><span>{v||"—"}</span></Tooltip>},
          {title:"开票内容",width:190,ellipsis:{showTitle:false},render:(_,r)=>{const s=r.item_summary||"—";return <Tooltip title={s}><span className={isOffsetRow(r)?"wos-strike":undefined}>{s}</span></Tooltip>}},
          {title:"税率",width:78,render:(_,r)=>{
            const rates=[...new Set((r.tax_rates||[]).filter(Boolean))];
            if(!rates.length) return "—";
            return <Space size={4} wrap>{rates.map(v=><Tag key={v} color={RATE_COLORS[rateText(v).replace("%","")]??"default"}>{rateText(v)}</Tag>)}</Space>;
          }},
          {title:"未税金额",align:"right",width:92,render:(_,r)=>strike(r,Number(r.net).toFixed(2))},
          {title:"税额",align:"right",width:82,render:(_,r)=>strike(r,Number(r.tax).toFixed(2))},
          {title:"价税合计",align:"right",width:98,render:(_,r)=>strike(r,(Number(r.net)+Number(r.tax)).toFixed(2))},
        ]}/>
    </>;
    return <div className="wos-project-invoice-inbox">
      <div className="wos-page-header">
        <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
          <h1 className="wos-page-title" style={{margin:0}}>{businessCode==="exhibition"?(direction==="input"?"取得发票":"开具发票"):"发票池"}</h1>
          <Space size={4} wrap>
            <Tag color="default" style={{marginInlineEnd:0}}>会务项目发票池</Tag>
            <Tag color="blue" style={{marginInlineEnd:0}}>共 {items.length}</Tag>
            <Tag color="orange" style={{marginInlineEnd:0}}>待领取 {items.filter(r=>r.claim_status==="unclaimed").length}</Tag>
            <Tag color="green" style={{marginInlineEnd:0}}>已领取 {items.filter(r=>r.claim_status==="claimed").length}</Tag>
            <Tag color={pick.length?"blue":"default"} style={{marginInlineEnd:0}}>选 {pick.length}</Tag>
            {scopes.length>1&&selected&&<Tag color="blue" style={{marginInlineEnd:0}}>{selected.entity_name}</Tag>}
          </Space>
        </div>
        <div className="wos-header-actions">
          <Button onClick={()=>void reload()}>刷新</Button>
          <Button disabled={cursor===0} onClick={()=>setCursor(0)}>首页</Button>
          <Button disabled={items.length!==100} onClick={()=>setCursor(items[items.length-1].id)}>下一批</Button>
        </div>
      </div>
      {failure&&<Alert style={{marginTop:10}} closable onClose={()=>setFailure("")} showIcon type="error" message="发票加载失败" description={failure} action={<Button size="small" onClick={()=>void reload()}>重试</Button>}/>}
      {notice&&<Alert style={{marginTop:10}} closable onClose={()=>setNotice("")} type="success" message={notice}/>}
      <div className="card" style={{padding:"6px 8px",marginTop:8}}>
        {pool}
      </div>
      <Modal open={claimOpen} title="领取发票到项目"
        onCancel={()=>{if(!busy){setClaimOpen(false);setEditingClaim(null);setFailure("")}}} onOk={()=>void submitClaim()} okText={editingClaim?"确认保存":"确认领取"} cancelText="取消"
        confirmLoading={busy} okButtonProps={{disabled:!targetId||(businessCode==="exhibition"?(!accountId||(direction==="input"&&payerType==="employee"&&!payerUserId)):!claimReason.trim())}} destroyOnClose>
        <Select showSearch optionFilterProp="label" optionRender={renderMeetingOption} style={{width:"100%",marginBottom:10}} placeholder="选择会议 / 项目" value={targetId} onChange={setTargetId} options={meetings.map(t=>({value:t.id,label:meetingLabel(t)}))}/>
        {businessCode==="exhibition"&&<>
          <Select showSearch optionFilterProp="label" style={{width:"100%",marginBottom:10}} placeholder={direction==="input"?"选择项目成本或费用科目":"选择收入科目"} value={accountId} onChange={setAccountId} loading={accountsLoading} disabled={!targetId||accountsLoading} options={accountOptions} notFoundContent={accountsError?"科目加载失败":"该类别暂无可记账末级科目"}/>
          {direction==="input"&&<>
            <Select showSearch optionFilterProp="label" style={{width:"100%",marginBottom:10}} value={payerChoice} onChange={v=>{if(v==="company"){setPayerType("company");setPayerUserId(undefined)}else{setPayerType("employee");setPayerUserId(Number(v.split(":")[1]))}}} loading={payersLoading} disabled={!targetId||payersLoading} options={payerOptions} placeholder="付款 / 报销人" notFoundContent={payersLoading?"人员加载中":payersError?"人员加载失败":"没有可选具名账号"}/>
            {payersError&&<Alert type="error" showIcon message="付款 / 报销人加载失败" description={payersError} style={{marginBottom:10}}/>}
            {payerType==="employee"&&<>
              <Select style={{width:"100%",marginBottom:10}} value={reimbursementIntent} onChange={setReimbursementIntent} options={[{value:"pending",label:"待报销"},{value:"self_paid",label:"个人承担，不申请报销"}]}/>
            </>}
          </>}
          {accountsError&&<Alert type="error" showIcon message="标准会计科目加载失败" description={accountsError} style={{marginBottom:10}}/>}
        </>}
        <div style={{marginBottom:10}}>已选 <b>{pick.length}</b> 张，未税合计 <b>{picked.reduce((s,r)=>s+Number(r.net),0).toFixed(2)}</b></div>
        {businessCode!=="exhibition"&&<Input.TextArea placeholder="领取原因" value={claimReason} onChange={e=>setClaimReason(e.target.value)}/>}
      </Modal>
      {face&&<InvoicePreview data={face.data} loading={face.loading} error={face.error} close={()=>setFace(null)}
        project={face.row.claim_targets.map(c=>`${c.code??""} ${c.name??""}`.trim()).filter(Boolean).join("、")||"未领取"}
        actions={<Button size="small" type="primary" onClick={()=>setFace(null)}>关闭</Button>}/>}
    </div>
}
