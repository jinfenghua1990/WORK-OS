import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Select, Space, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type UserProfile } from "../../shared/api/l1";

const base="/api/v1/business-bridge";
const get=<T,>(path:string)=>apiFetch<T>(base+path);
const put=<T,>(path:string,data:unknown)=>apiFetch<T>(base+path,{method:"PUT",body:JSON.stringify(data)});
const post=<T,>(path:string,data:unknown)=>apiFetch<T>(base+path,{method:"POST",body:JSON.stringify(data)});
const status:Record<string,string>={unassigned:"未归属",partial:"部分归属",assigned:"已归属"};
const canFinance=(u:UserProfile)=>u.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r));
const err=(e:unknown)=>e instanceof Error?e.message:"请求失败";
type Money={net:string;tax:string};
type Classification=Money&{target_id:number};
type Allocation=Money&{id:number;business_line_id:number;classification_status:string;classifications:Classification[]};
type Invoice=Money&{id:number;entity_id:number;invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;item_summary?:string;total:string;remaining_net:string;remaining_tax:string;version:number;assignment_status:string;legacy_business_line_id:number|null;allocations:Allocation[]};
type InboxRow=Allocation&{invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;version:number};
type Scope={entity_id:number;entity_name:string;business_line_id:number;business_line_code:string;business_line_name:string;can_classify:boolean};
type Target={id:number;code:string;name:string;kind:string};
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
    const [cursor,setCursor]=useState(0);
    const [edit,setEdit]=useState<Invoice|null>(null);
    const [failure,setFailure]=useState("");
    const [busy,setBusy]=useState(false);
    const reload=useCallback(async()=>{
        setBusy(true);setFailure("");setItems([]);
        try{const q=new URLSearchParams({direction,assignment:filter,after_id:String(cursor),limit:"100"});if(entity)q.set("entity_id",String(entity));
            setItems(await get<Invoice[]>("/finance/invoices?"+q.toString()));
        }catch(e){setFailure(err(e))}finally{setBusy(false)}
    },[direction,entity,cursor,filter]);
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
        <Select allowClear placeholder="经营主体" style={{width:220}} options={entities} value={entity} onChange={v=>{setEntity(v);setCursor(0)}}/>
        <Select value={filter} onChange={v=>{setFilter(v);setCursor(0)}} options={[{value:"all",label:"全部"},...Object.entries(status).map(([value,label])=>({value,label}))]}/>
        <Button onClick={()=>void reload()}>刷新</Button><Button disabled={cursor===0} onClick={()=>setCursor(0)}>首页</Button>
        <Button disabled={items.length!==100} onClick={()=>setCursor(items[items.length-1].id)}>下一批</Button>
        </Space>
        <Table rowKey="id" size="small" loading={busy} pagination={false} dataSource={items} columns={[
            {title:"发票号码",dataIndex:"invoice_no"},{title:"开票日期",dataIndex:"issue_date"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"开票内容",dataIndex:"item_summary",ellipsis:true},
            {title:"币种",dataIndex:"currency"},{title:"含税金额",dataIndex:"total"},{title:"待分未税",dataIndex:"remaining_net"},{title:"待分税额",dataIndex:"remaining_tax"},
            {title:"归属",render:(_,r)=><Space><Tag color={r.assignment_status==="unassigned"?"red":r.assignment_status==="partial"?"orange":"green"}>{status[r.assignment_status]}</Tag>{r.legacy_business_line_id&&!r.allocations.length?<Tag>旧字段待复核</Tag>:null}</Space>},
            {title:"项目",render:(_,r)=>r.allocations.map(a=><Tag key={a.id}>{lines.find(l=>l.value===a.business_line_id)?.label??a.business_line_id}: {a.net} + {a.tax}</Tag>)},
            {title:"操作",render:(_,r)=><Button size="small" disabled={!canFinance(currentUser)} onClick={()=>setEdit(r)}>分配 / 撤回</Button>}
        ]}/>
        {edit&&<SplitEditor key={edit.id} title={"财务归属："+edit.invoice_no+"（未税 "+edit.net+" / 税 "+edit.tax+"）"} options={lines}
          initial={edit.allocations.length?edit.allocations.map(a=>({target:a.business_line_id,net:a.net,tax:a.tax})):[{target:undefined,net:edit.net,tax:edit.tax}]}
          close={()=>setEdit(null)} save={async(rs,reason)=>{await put("/finance/invoices/"+edit.id+"/allocations",{version:edit.version,reason,splits:rs.map(r=>({business_line_id:r.target,net:r.net,tax:r.tax}))});await reload()}}/>}
    </section>
}
export function ProjectInvoiceInbox({businessCode,currentUser}:{businessCode:"coffee"|"exhibition"|"alsvid";currentUser:UserProfile}){
    const [scopes,setScopes]=useState<Scope[]>([]);
    const [entity,setEntity]=useState<number>();
    const [items,setItems]=useState<InboxRow[]>([]);
    const [targets,setTargets]=useState<Target[]>([]);
    const [edit,setEdit]=useState<InboxRow|null>(null);
    const [code,setCode]=useState("");const [name,setName]=useState("");const [kind,setKind]=useState("other");
    const [failure,setFailure]=useState("");const [busy,setBusy]=useState(false);
    const [cursor,setCursor]=useState(0);
    const selected=scopes.find(s=>s.entity_id===entity&&s.business_line_code===businessCode);
    const line=selected?.business_line_id;
    const query="entity_id="+entity+"&business_line_id="+line;
    const canWrite=currentUser.roles.includes("owner")||(currentUser.roles.includes("ops_clerk")&&selected?.can_classify===true);
    useEffect(()=>{setEntity(undefined);setScopes([]);get<Scope[]>("/project/scopes").then(s=>setScopes(s.filter(x=>x.business_line_code===businessCode))).catch(e=>setFailure(err(e)))},[businessCode]);
    const reload=useCallback(async()=>{
        setItems([]);setTargets([]);if(!entity||!line)return;
        setBusy(true);setFailure("");
        try{const [a,b]=await Promise.all([get<InboxRow[]>("/project/inbox?"+query+"&after_id="+cursor),get<Target[]>("/project/targets?"+query)]);setItems(a);setTargets(b)}
        catch(e){setFailure(err(e))}finally{setBusy(false)}
    },[entity,line,query,cursor]);
    useEffect(()=>{void reload()},[reload]);
    async function add(){try{await post("/project/targets",{entity_id:entity,business_line_id:line,code,name,kind});setCode("");setName("");await reload()}catch(e){setFailure(err(e))}}
    return <section><h2>项目发票收件箱</h2><Alert type="info" message="仅显示当前主体、当前项目获分配的金额；内部归类不会再次入账。"/>
      {failure&&<Alert type="error" message={failure}/>}
      <Space style={{margin:"12px 0"}} wrap><Select style={{width:260}} placeholder="选择已授权主体" value={entity} options={scopes.map(s=>({value:s.entity_id,label:s.entity_name}))} onChange={v=>{setEntity(v);setCursor(0)}}/>
      <Button onClick={()=>void reload()}>刷新</Button><Button disabled={cursor===0} onClick={()=>setCursor(0)}>首页</Button><Button disabled={items.length!==100} onClick={()=>setCursor(items[items.length-1].id)}>下一批</Button></Space>
      {entity&&canWrite&&<Space wrap style={{marginBottom:12}}><Input placeholder="内部编号，如 ZH-20261208-01" value={code} onChange={e=>setCode(e.target.value)}/><Input placeholder="分类名称 / 合同名称" value={name} onChange={e=>setName(e.target.value)}/>
      <Select value={kind} onChange={setKind} options={[["meeting","会议"],["contract","合同"],["procurement","采购"],["sales","销售"],["expense","费用"],["other","其他"]].map(([value,label])=>({value,label}))}/><Button disabled={!code.trim()||!name.trim()} onClick={()=>void add()}>新建内部分类</Button></Space>}
      <Table rowKey="id" size="small" loading={busy} pagination={false} dataSource={items} columns={[
      {title:"方向",render:(_,r)=>r.direction==="input"?"取得":"开具"},{title:"号码",dataIndex:"invoice_no"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"币种",dataIndex:"currency"},{title:"分配未税金额",dataIndex:"net"},{title:"分配税额",dataIndex:"tax"},
      {title:"内部归类",render:(_,r)=><Tag color={r.classification_status==="assigned"?"green":"orange"}>{r.classification_status==="unassigned"?"待项目确认":status[r.classification_status]}</Tag>},
      {title:"分类",render:(_,r)=>r.classifications.map(c=><Tag key={c.target_id}>{targets.find(t=>t.id===c.target_id)?.name??c.target_id}：{c.net} + {c.tax}</Tag>)},
      {title:"操作",render:(_,r)=><Button size="small" disabled={!canWrite} onClick={()=>setEdit(r)}>内部归类</Button>}
      ]}/>
      {edit&&<SplitEditor key={edit.id} title={"归类 "+edit.invoice_no+"（未税 "+edit.net+" / 税 "+edit.tax+"）"} initial={edit.classifications.length?edit.classifications.map(c=>({target:c.target_id,net:c.net,tax:c.tax})):[{target:undefined,net:edit.net,tax:edit.tax}]} options={targets.map(t=>({value:t.id,label:t.code+" "+t.name}))} close={()=>setEdit(null)} save={async(rs,reason)=>{await put("/project/allocations/"+edit.id+"/classifications",{version:edit.version,reason,splits:rs.map(r=>({target_id:r.target,net:r.net,tax:r.tax}))});await reload()}}/>}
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
