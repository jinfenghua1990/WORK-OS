import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Button, Input, Modal, Select, Space, Table, Tabs, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type UserProfile } from "../../shared/api/l1";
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
type Money={net:string;tax:string};
type Classification=Money&{target_id:number};
type Allocation=Money&{id:number;business_line_id:number;business_line_code?:string;business_line_name?:string;classification_status:string;classifications:Classification[];claim_status?:"claimed"|"unclaimed"|"blocked_red";claim_targets?:ClaimTarget[]};
type Invoice=Money&{id:number;entity_id:number;invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;item_summary?:string;total:string;remaining_net:string;remaining_tax:string;version:number;assignment_status:string;legacy_business_line_id:number|null;allocations:Allocation[];is_red?:boolean;original_invoice_no?:string|null;business_line_name?:string|null;claim_status?:"unassigned_business"|"available"|"claimed"|"blocked_red"|"not_required";claimed_project_code?:string|null;claimed_project_name?:string|null;claimed_at?:string|null;claimed_by_name?:string|null};
type ClaimTarget={claim_id?:number;target_id:number;code:string|null;name:string|null;kind:string|null;net:string;tax:string;claimed_at?:string|null;claimed_by_name?:string|null};
type InboxRow=Allocation&{invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;version:number;claim_status:"claimed"|"unclaimed"|"blocked_red";claim_targets:ClaimTarget[];is_red?:boolean;original_invoice_no?:string|null};
type Scope={entity_id:number;entity_name:string;business_line_id:number;business_line_code:string;business_line_name:string;can_classify:boolean};
type Target={id:number;code:string;name:string;kind:string;claimed_count:number;claimed_net:string;claimed_tax:string};
type ArchiveItem={allocation_id:number;invoice_id:number;invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;net:string;tax:string;claimed_at:string|null;reason:string};
type Archive={target:Target;items:ArchiveItem[];count:number;total_net:string;total_tax:string};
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
            <Table rowKey="id" size="small" loading={loading} dataSource={data.items} style={{marginTop:10}} scroll={{x:1640}}
                pagination={{current:page,pageSize,total:data.total,showSizeChanger:true,pageSizeOptions:["20","50","100"],
                    showTotal:n=>`共 ${n} 张`}}
                onChange={p=>{setPage(p.current??1);setPageSize(p.pageSize??20)}}
                locale={{emptyText:failure?"读取失败":loading?"正在读取":"当前范围暂无公共分摊发票"}}
                onRow={r=>({onDoubleClick:()=>void openFace(r)})}
                columns={[
                    {title:"归属状态",width:110,fixed:"left",render:(_,r)=><Tag color={r.assignment_status==="unassigned"?"red":r.assignment_status==="partial"?"orange":"green"}>{status[r.assignment_status]??r.assignment_status}</Tag>},
                    {title:"发票号码",dataIndex:"invoice_no",width:170,ellipsis:true},
                    {title:"开票日期",dataIndex:"issue_date",width:110},
                    {title:"含税金额",dataIndex:"total",width:120,align:"right"},
                    {title:"未税",dataIndex:"net",width:110,align:"right"},
                    {title:"税额",dataIndex:"tax",width:100,align:"right"},
                    {title:"经营主体",width:150,ellipsis:true,render:(_,r)=>entityName(r.entity_id)},
                    {title:"往来单位",dataIndex:"counterparty_name",width:160,ellipsis:true},
                    {title:"开票内容",dataIndex:"item_summary",width:200,ellipsis:true},
                    {title:"公共分摊归属",width:200,render:(_,r)=>{
                        const own=r.allocations.filter(a=>a.business_line_code==="shared");
                        if(!own.length)return <span className="muted">—</span>;
                        return <Space size={4} wrap>{r.allocations.map(a=><Tag key={a.id} color={a.business_line_code==="shared"?"blue":undefined}>
                            {lineName(a.business_line_id)} {a.net}+{a.tax}</Tag>)}</Space>}},
                    {title:"领取",width:110,render:(_,r)=>r.claim_status==="not_required"?<Tag>无需领取</Tag>:<Tag color="orange">含项目部分</Tag>},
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

export function ProjectInvoiceInbox({businessCode,currentUser}:{businessCode:"coffee"|"exhibition"|"alsvid";currentUser:UserProfile}){
    const [scopes,setScopes]=useState<Scope[]>([]);
    const [entity,setEntity]=useState<number>();
    const [direction,setDirection]=useState<"input"|"output">("input");
    const [tab,setTab]=useState<"pool"|"archive">("pool");
    const [claimFilter,setClaimFilter]=useState<"unclaimed"|"claimed"|"all"|"blocked_red">("unclaimed");
    const [releaseRow,setReleaseRow]=useState<ArchiveItem|null>(null);
    const [releaseReason,setReleaseReason]=useState("");
    const [items,setItems]=useState<InboxRow[]>([]);
    const [targets,setTargets]=useState<Target[]>([]);
    const [targetId,setTargetId]=useState<number>();
    const [archive,setArchive]=useState<Archive|null>(null);
    const [claimOpen,setClaimOpen]=useState(false);
    const [claimRows,setClaimRows]=useState<InboxRow[]>([]);
    const [claimPick,setClaimPick]=useState<number[]>([]);
    const [claimReason,setClaimReason]=useState("");
    const [code,setCode]=useState("");const [name,setName]=useState("");const [kind,setKind]=useState("meeting");
    const [failure,setFailure]=useState("");const [busy,setBusy]=useState(false);const [notice,setNotice]=useState("");
    const [cursor,setCursor]=useState(0);
    const listGeneration=useRef(0),archiveGeneration=useRef(0),claimGeneration=useRef(0);
    const selected=scopes.find(s=>s.entity_id===entity&&s.business_line_code===businessCode);
    const line=selected?.business_line_id;
    const query="entity_id="+entity+"&business_line_id="+line;
    const invoiceQuery=query+"&direction="+(businessCode==="exhibition"?direction:"input");
    const canWrite=currentUser.roles.includes("owner")||(currentUser.roles.includes("ops_clerk")&&selected?.can_classify===true);
    const meetings=targets.filter(t=>businessCode==="exhibition"?t.kind==="meeting":t.kind!=="contract");
    const contracts=targets.filter(t=>t.kind==="contract");
    useEffect(()=>{setEntity(undefined);setScopes([]);get<Scope[]>("/project/scopes").then(s=>setScopes(s.filter(x=>x.business_line_code===businessCode))).catch(e=>setFailure(err(e)))},[businessCode]);
    const reload=useCallback(async()=>{
        const generation=++listGeneration.current;
        setItems([]);setTargets([]);if(!entity||!line){setBusy(false);return;}
        setBusy(true);setFailure("");
        try{const [a,b]=await Promise.all([get<InboxRow[]>("/project/inbox?"+invoiceQuery+"&claim="+(tab==="pool"?claimFilter:"all")+"&after_id="+cursor),get<Target[]>("/project/targets?"+query)]);if(generation===listGeneration.current){setItems(a);setTargets(b)}}
        catch(e){if(generation===listGeneration.current)setFailure(err(e))}finally{if(generation===listGeneration.current)setBusy(false)}
    },[entity,line,query,invoiceQuery,cursor,tab,claimFilter]);
    useEffect(()=>{void reload()},[reload]);
    const reloadArchive=useCallback(async()=>{
        const generation=++archiveGeneration.current;
        setArchive(null);if(!entity||!line||!targetId)return;
        try{const result=await get<Archive>("/project/archive?"+(businessCode==="exhibition"?invoiceQuery:query)+"&target_id="+targetId);if(generation===archiveGeneration.current)setArchive(result)}catch(e){if(generation===archiveGeneration.current)setFailure(err(e))}
    },[entity,line,query,invoiceQuery,targetId,businessCode]);
    useEffect(()=>{void reloadArchive()},[reloadArchive]);
    async function addTarget(){try{
        await post("/project/targets",{entity_id:entity,business_line_id:line,code:code.trim(),name:name.trim(),kind});
        setCode("");setName("");setNotice("已新建：" + name.trim());await reload();
    }catch(e){setFailure(err(e))}}
    async function openClaim(){
        if(!targetId){setFailure("请先选择要领取到的会议");return}
        const generation=++claimGeneration.current;
        setClaimReason("");setClaimPick([]);setClaimRows([]);setClaimOpen(true);
        try{const result=await get<InboxRow[]>("/project/inbox?"+invoiceQuery+"&claim=unclaimed");if(generation===claimGeneration.current)setClaimRows(result)}catch(e){if(generation===claimGeneration.current)setFailure(err(e))}
    }
    async function submitClaim(){
        if(!claimPick.length){setFailure("请勾选至少一张发票");return}
        if(!claimReason.trim()){setFailure("请填写领取原因");return}
        setBusy(true);setFailure("");
        try{
            const r=await post<{claimed:number;skipped:number;claimed_net:string;claimed_tax:string}>("/project/claims",
                {entity_id:entity,business_line_id:line,target_id:targetId,allocation_ids:claimPick,reason:claimReason.trim()});
            setClaimOpen(false);
            setNotice(`已领取 ${r.claimed} 张，未税 ${r.claimed_net} / 税额 ${r.claimed_tax}`+(r.skipped?`，${r.skipped} 张此前已在本会议`:""));
            await reload();await reloadArchive();
        }catch(e){setFailure(err(e))}finally{setBusy(false)}
    }
    async function submitRelease(){
        if(!releaseRow)return;
        if(!releaseReason.trim()){setFailure("请填写撤回原因");return}
        setBusy(true);setFailure("");
        try{
            await post("/project/allocations/"+releaseRow.allocation_id+"/release",
                {entity_id:entity,business_line_id:line,target_id:targetId,reason:releaseReason.trim()});
            setNotice(`已撤回 ${releaseRow.invoice_no}，发票回到本业务发票池，领取记录保留`);
            setReleaseRow(null);setReleaseReason("");
            await reload();await reloadArchive();
        }catch(e){setFailure(err(e))}finally{setBusy(false)}
    }
    const claimedNet=items.filter(r=>r.claim_status==="claimed").reduce((s,r)=>s+Number(r.net),0);
    return <section>
      <h2>{businessCode==="exhibition"?"会务发票池":"项目发票池"}</h2>
      <Alert type="info" showIcon message="财务分配业务线后发票进入本业务发票池；项目领取只建立业务归属，不代表已会计记账。未领取的发票始终留在池中。"/>
      {failure&&<Alert style={{marginTop:8}} closable onClose={()=>setFailure("")} type="error" message={failure}/>}
      {notice&&<Alert style={{marginTop:8}} closable onClose={()=>setNotice("")} type="success" message={notice}/>}
      <Space style={{margin:"12px 0"}} wrap>
        <Select style={{width:260}} placeholder="选择已授权主体" value={entity} options={scopes.map(s=>({value:s.entity_id,label:s.entity_name}))} onChange={v=>{++listGeneration.current;++archiveGeneration.current;++claimGeneration.current;setEntity(v);setCursor(0);setTargetId(undefined);setClaimOpen(false);setClaimPick([]);setReleaseRow(null)}}/>
        {businessCode==="exhibition"&&<Select<"input"|"output"> style={{width:145}} value={direction} onChange={v=>{++listGeneration.current;++archiveGeneration.current;++claimGeneration.current;setDirection(v);setCursor(0);setItems([]);setArchive(null);setClaimOpen(false);setClaimPick([])}} options={[{value:"input",label:"取得发票"},{value:"output",label:"开具发票"}]}/>}
        <Button onClick={()=>void reload()}>刷新</Button>
        <Button disabled={cursor===0} onClick={()=>setCursor(0)}>首页</Button>
        <Button disabled={items.length!==100} onClick={()=>setCursor(items[items.length-1].id)}>下一批</Button>
      </Space>
      <Tabs activeKey={tab} onChange={k=>{setTab(k as "pool"|"archive");setCursor(0)}} items={[
        {key:"pool",label:"发票池",children:<>
            <Space style={{marginBottom:10}} wrap>
              <Select value={claimFilter} style={{width:170}} onChange={v=>{setClaimFilter(v);setCursor(0)}}
                options={[{value:"unclaimed",label:"待领取"},{value:"claimed",label:"已领取"},{value:"blocked_red",label:"待关联原蓝票"},{value:"all",label:"全部"}]}/>
              <Tag color="orange">待领取 {items.filter(r=>r.claim_status==="unclaimed").length}</Tag>
              <Tag color="green">已领取 {items.filter(r=>r.claim_status==="claimed").length}</Tag>
              {claimFilter==="claimed"&&<span className="muted">已领取未税合计 {claimedNet.toFixed(2)}</span>}
              {claimFilter==="blocked_red"&&<span className="muted">红票需先关联原蓝票才能领取</span>}
            </Space>
            <Table rowKey="id" size="small" loading={busy} pagination={false} dataSource={items} columns={[
              {title:"方向",width:64,render:(_,r)=>r.is_red?<Tag color="red">红票</Tag>:r.direction==="input"?"取得":"开具"},
              {title:"发票号码",dataIndex:"invoice_no"},
              {title:"开票日期",dataIndex:"issue_date"},
              {title:"往来单位",dataIndex:"counterparty_name",ellipsis:true},
              {title:"原蓝票",width:130,render:(_,r)=>r.original_invoice_no??<span className="muted">—</span>},
              {title:"币种",dataIndex:"currency",width:70},
              {title:"分配未税",dataIndex:"net",align:"right"},
              {title:"分配税额",dataIndex:"tax",align:"right"},
              {title:"领取状态",width:120,render:(_,r)=>r.claim_status==="claimed"?<Tag color="green">已领取</Tag>
                :r.claim_status==="blocked_red"?<Tag color="volcano">待关联原蓝票</Tag>:<Tag color="orange">待领取</Tag>},
              {title:"领取到",render:(_,r)=>r.claim_targets.length
                ?r.claim_targets.map(c=><Tag key={c.claim_id??c.target_id} color="blue">{c.code} {c.name}</Tag>)
                :<span className="muted">—</span>},
            ]}/>
        </>},
        {key:"archive",label:"会议财务档案",children:<>
            <Space style={{marginBottom:10}} wrap>
              <Select style={{width:320}} placeholder="选择会议 / 项目事项" value={targetId} onChange={setTargetId}
                options={meetings.map(t=>({value:t.id,label:t.code+" "+t.name}))}/>
              {targetId&&canWrite&&<Button type="primary" disabled={!canWrite} onClick={()=>void openClaim()}>勾选领取发票</Button>}
            </Space>
            {archive&&<>
              <Space size={24} style={{margin:"10px 0"}} wrap>
                <span>已领取 <b>{archive.count}</b> 张</span>
                <span>未税合计 <b>{Number(archive.total_net).toFixed(2)}</b></span>
                <span>税额合计 <b>{Number(archive.total_tax).toFixed(2)}</b></span>
                <Tag color="blue">{archive.target.code} {archive.target.name}</Tag>
              </Space>
              <Table rowKey="allocation_id" size="small" pagination={false} dataSource={archive.items}
                locale={{emptyText:"该会议尚未领取发票，点击上方「勾选领取发票」从本业务发票池中领取"}} columns={[
                {title:"方向",render:(_,r)=>r.direction==="input"?"取得":"开具"},
                {title:"发票号码",dataIndex:"invoice_no"},
                {title:"开票日期",dataIndex:"issue_date"},
                {title:"往来单位",dataIndex:"counterparty_name",ellipsis:true},
                {title:"领取未税",dataIndex:"net",align:"right"},
                {title:"领取税额",dataIndex:"tax",align:"right"},
                {title:"领取时间",dataIndex:"claimed_at",render:(v:string)=>v?v.slice(0,19).replace("T"," "):"—"},
                {title:"操作",width:90,render:(_,r)=>(canWrite||canFinance(currentUser))
                  ?<Button size="small" onClick={()=>{setReleaseRow(r);setReleaseReason("")}}>撤回领取</Button>
                  :<span className="muted">—</span>},
              ]}/>
            </>}
            {!targetId&&<Alert type="warning" showIcon message="请先选择一个会议；会议通过会议管理建立。"/>}
            {businessCode!=="exhibition"&&<div style={{marginTop:18}}>
              <h4 style={{margin:"0 0 8px"}}>合同管理</h4>
              {canWrite&&<Space wrap style={{marginBottom:10}}>
                <Input placeholder="内部编号，如 ZH-20261208-01" style={{width:230}} value={code} onChange={e=>setCode(e.target.value)}/>
                <Input placeholder="会议 / 合同名称" style={{width:250}} value={name} onChange={e=>setName(e.target.value)}/>
                <Select value={kind} style={{width:130}} onChange={setKind} options={[["meeting","会议"],["contract","合同"],["procurement","采购"],["sales","销售"],["expense","费用"],["other","其他"]].map(([value,label])=>({value,label}))}/>
                <Button disabled={!code.trim()||!name.trim()} onClick={()=>void addTarget()}>新建</Button>
              </Space>}
              <Table rowKey="id" size="small" pagination={false} dataSource={contracts}
                locale={{emptyText:"暂无合同。可在上方选择「合同」类型新建后，把发票领取到该合同。"}} columns={[
                {title:"编号",dataIndex:"code"},{title:"名称",dataIndex:"name"},
                {title:"已领取张数",dataIndex:"claimed_count",width:120},
                {title:"已领取未税",dataIndex:"claimed_net",align:"right"},
                {title:"已领取税额",dataIndex:"claimed_tax",align:"right"},
              ]}/>
            </div>}
        </>},
      ]}/>
      <Modal open={claimOpen} title={"领取发票到 "+(targets.find(t=>t.id===targetId)?.code??"")+" "+(targets.find(t=>t.id===targetId)?.name??"")}
        width={980} onCancel={()=>setClaimOpen(false)} onOk={()=>void submitClaim()} okText="确认领取" cancelText="取消"
        confirmLoading={busy} okButtonProps={{disabled:!claimPick.length||!claimReason.trim()}} destroyOnClose>
        <Alert type="info" showIcon style={{marginBottom:10}}
          message="只列出本业务池中尚未领取的发票。一张发票只能被一个会议领取；领取后仍可从财务中心追溯原始发票，且不会生成会计凭证。"/>
        {failure&&<Alert type="error" showIcon message={failure} style={{marginBottom:10}}/>}
        <Table rowKey="id" size="small" pagination={false} dataSource={claimRows} scroll={{y:360}}
          locale={{emptyText:"本业务池已无待领取发票"}}
          rowSelection={{selectedRowKeys:claimPick,preserveSelectedRowKeys:true,onChange:k=>setClaimPick(k as number[])}}
          columns={[
            {title:"发票号码",dataIndex:"invoice_no"},{title:"开票日期",dataIndex:"issue_date"},
            {title:"往来单位",dataIndex:"counterparty_name",ellipsis:true},
            {title:"分配未税",dataIndex:"net",align:"right"},{title:"分配税额",dataIndex:"tax",align:"right"},
          ]}/>
        <div style={{margin:"10px 0"}}>
          已选 <b>{claimPick.length}</b> 张，未税合计{" "}
          <b>{claimRows.filter(r=>claimPick.includes(r.id)).reduce((s,r)=>s+Number(r.net),0).toFixed(2)}</b>
        </div>
        <Input.TextArea placeholder="领取原因（必填，例如：ZH-20261208-01 公立医院高质量发展会议费用归集）"
          value={claimReason} onChange={e=>setClaimReason(e.target.value)}/>
      </Modal>
      <Modal open={!!releaseRow} title={"撤回领取："+(releaseRow?.invoice_no??"")} width={560}
        onCancel={()=>{setReleaseRow(null);setReleaseReason("")}} onOk={()=>void submitRelease()}
        okText="确认撤回" cancelText="取消" confirmLoading={busy}
        okButtonProps={{disabled:!releaseReason.trim(),danger:true}} destroyOnClose>
        <Alert type="warning" showIcon style={{marginBottom:10}}
          message="撤回后发票回到本业务发票池，可由本业务其他会议重新领取。撤回不会删除领取记录，也不影响原发票金额、税额、凭证与认证状态。"/>
        <div style={{marginBottom:8}}>
          发票 <b>{releaseRow?.invoice_no}</b>，领取未税 <b>{releaseRow?Number(releaseRow.net).toFixed(2):""}</b>
        </div>
        <Input.TextArea placeholder="撤回原因（必填，例如：误领取，实际属于另一场会议）"
          value={releaseReason} onChange={e=>setReleaseReason(e.target.value)}/>
      </Modal>
    </section>
}

type Membership={user_id:number;entity_id:number;business_line_id:number;can_classify:boolean};
export function BusinessScopeAdmin(){
    const [data,setData]=useState<Membership[]>([]);
    const [users,setUsers]=useState<{value:number;label:string}[]>([]);
    const [scopes,setScopes]=useState<Scope[]>([]);
    const [user,setUser]=useState<number>();
    const [scopeKey,setScopeKey]=useState<string>();
    const [mode,setMode]=useState("read");
    const [failure,setFailure]=useState("");
    const reload=useCallback(async()=>{try{const a=await get<Membership[]>("/admin/memberships");setData(a)}catch(e){setFailure(err(e))}},[]);
    useEffect(()=>{void reload();Promise.all([l1Api.users(),get<Scope[]>("/project/scopes")]).then(([us,ss])=>{setUsers(us.filter(u=>u.is_active).map(u=>({value:u.id,label:u.display_name+" ("+u.username+")"})));setScopes(ss)}).catch(e=>setFailure(err(e)))},[reload]);
    async function save(){const s=scopes.find(x=>scopeKey===x.entity_id+":"+x.business_line_id);if(!user||!s)return;try{await put("/admin/memberships",{user_id:user,entity_id:s.entity_id,business_line_id:s.business_line_id,can_classify:mode==="write",enabled:mode!=="revoke"});await reload()}catch(e){setFailure(err(e))}}
    return <section><h2>项目人员权限</h2>{failure&&<Alert type="error" message={failure}/>}<Alert type="info" message="按经营主体与业务线授权。允许内部归类还需 ops_clerk 角色；仅查看不允许修改。"/>
      <Space wrap style={{margin:"12px 0"}}><Select style={{width:210}} placeholder="选择人员" value={user} options={users} onChange={setUser}/>
      <Select style={{width:280}} placeholder="经营主体 / 业务线" value={scopeKey} options={scopes.map(s=>({value:s.entity_id+":"+s.business_line_id,label:s.entity_name+" / "+s.business_line_name}))} onChange={setScopeKey}/>
      <Select value={mode} onChange={setMode} options={[{value:"read",label:"仅查看"},{value:"write",label:"查看及内部归类"},{value:"revoke",label:"撤销权限"}]}/><Button disabled={!user||!scopeKey} onClick={()=>void save()}>保存权限</Button></Space>
      <Table size="small" rowKey={r=>r.user_id+":"+r.entity_id+":"+r.business_line_id} dataSource={data} columns={[{title:"人员",render:(_,r)=>users.find(u=>u.value===r.user_id)?.label??r.user_id},{title:"授权范围",render:(_,r)=>{const s=scopes.find(x=>x.entity_id===r.entity_id&&x.business_line_id===r.business_line_id);return s?s.entity_name+" / "+s.business_line_name:r.entity_id+" / "+r.business_line_id}},{title:"权限",render:(_,r)=>r.can_classify?"查看及归类":"仅查看"}]}/>
    </section>
}
