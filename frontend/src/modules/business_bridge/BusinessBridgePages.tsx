import { InvoiceDraft, BatchDraft } from "./InvoiceDraft";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Alert, Button, Input, Modal, Select, Space, Table, Tag, Tooltip } from "antd";
import { apiFetch, notifyCoffeeInvoiceLinksChanged } from "../../shared/api/client";
import { l1Api, type UserProfile } from "../../shared/api/l1";
import { l3Api, type InvoicePreviewDTO } from "../../shared/api/l3";
import { InvoicePreview } from "../treasury/InvoicePreview";
import { InvoiceProcessingPanel } from "../treasury/InvoiceProcessingPanel";
import { InvoiceVoucherSubjectModal } from "../treasury/InvoiceVoucherSubjectModal";
import { JournalVoucherPreviewModal } from "../treasury/JournalVoucherPreviewModal";
import { type InvoiceDTO } from "../../shared/api/l3";
import { l2Api, type AccountItem } from "../../shared/api/l2";
import { InvoiceClaimModal } from "../../shared/components/InvoiceClaimModal";
import { SharedInvoiceTable } from "../../shared/components/SharedInvoiceTable";
import { useLockedTableHeight } from "../../shared/hooks/useLockedTableHeight";
import { CoffeeInvoiceReceiptModal } from "./CoffeeInvoiceReceiptModal";
import { BalanceStatusBadge } from "../../shared/components/BalanceStatusBadge";
import { centsOf } from "../coffee/purchaseInvoiceAllocation";
import { centsToNumber, formatCents, sumCents } from "../../shared/utils/money";

const base="/api/v1/business-bridge";
const get=<T,>(path:string)=>apiFetch<T>(base+path);
const put=<T,>(path:string,data:unknown)=>apiFetch<T>(base+path,{method:"PUT",body:JSON.stringify(data)});
const status:Record<string,string>={unassigned:"未归属",partial:"部分归属",assigned:"已归属"};
const claimLabel:Record<string,string>={unassigned_business:"待分配业务",available:"待项目领取",claimed:"已领取",blocked_red:"待关联原蓝票",not_required:"无需领取"};
const canFinance=(u:UserProfile)=>u.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r));
const err=(e:unknown)=>e instanceof Error?e.message:"请求失败";

function HistoricalCategoryTag({id,category}:{id:number;category:string}) {
    const [open,setOpen]=useState(false);
    const [rows,setRows]=useState<{id:number;period_ym:string;voucher_no:string;voucher_date:string;status:string;attributed_lines:{subject_code:string;subject_name:string}[];voucher_lines:{subject_code:string;subject_name:string;memo:string;debit:string;credit:string}[]}[]>([]);
    const [loading,setLoading]=useState(false);
    const [error,setError]=useState("");
    useEffect(()=>{
        if(!open)return;
        let active=true;setLoading(true);setError("");setRows([]);
        apiFetch<typeof rows>("/api/v1/ledger/historical/invoice-categories/"+id+"/voucher-references")
          .then(r=>{if(active)setRows(r)}).catch(e=>{if(active)setError(err(e))})
          .finally(()=>{if(active)setLoading(false)});
        return ()=>{active=false};
    },[open,id]);
    return <>
      <Button type="link" size="small" onClick={()=>setOpen(true)}><Tag color="blue">{category}</Tag></Button>
      <Modal width={900} open={open} title={"柠檬云历史分类 · "+category} onCancel={()=>setOpen(false)} footer={null}>
        <p>按凭证摘要中的完整发票号码查找来源引用。</p>
        {error&&<Alert type="error" message={error}/>}
        <Table size="small" rowKey="id" loading={loading} dataSource={rows} pagination={false}
          locale={{emptyText:"凭证摘要未发现完整发票号码"}}
          columns={[{title:"期间",dataIndex:"period_ym"},{title:"凭证号",dataIndex:"voucher_no"},{title:"日期",dataIndex:"voucher_date"},
            {title:"摘要引用科目",render:(_,r)=>r.attributed_lines.map(l=>l.subject_code+" "+l.subject_name).join("、")||r.status}]}
          expandable={{expandedRowRender:r=><Table size="small" rowKey={(_,i)=>String(i)} pagination={false}
            dataSource={r.voucher_lines} columns={[{title:"科目",render:(_,l)=>l.subject_code+" "+l.subject_name},
              {title:"摘要",dataIndex:"memo"},{title:"借方",dataIndex:"debit"},{title:"贷方",dataIndex:"credit"}]}/>}}/>
      </Modal>
    </>;
}
type Money={net:string;tax:string};
type Classification=Money&{target_id:number};
type Allocation=Money&{id:number;business_line_id:number;business_line_code?:string;business_line_name?:string;classification_status:string;classifications:Classification[];claim_status?:"claimed"|"unclaimed"|"blocked_red"|"not_required";claim_targets?:ClaimTarget[]};
type Invoice=Money&{historical_category?:{category:string;source_voucher:string;source_sha256:string}|null;voucher_ap_enabled?:boolean;id:number;entity_id:number;invoice_no:string;invoice_type?:string;direction:string;issue_date:string;counterparty_name:string;currency:string;item_summary?:string;raw_invoice_fields?:Record<string,string>;total:string;remaining_net:string;remaining_tax:string;version:number;assignment_status:string;legacy_business_line_id:number|null;allocations:Allocation[];is_red?:boolean;original_invoice_no?:string|null;red_offset_status?:"none"|"partial"|"full"|"red";red_offset_invoice_nos?:string[];business_line_name?:string|null;claim_status?:"unassigned_business"|"available"|"claimed"|"blocked_red"|"not_required";claimed_project_code?:string|null;claimed_project_name?:string|null;claimed_at?:string|null;claimed_by_name?:string|null};
type ClaimTarget={claim_id?:number;target_id:number;code:string|null;name:string|null;kind:string|null;net:string;tax:string;account_id?:number|null;payer_type?:string;payer_user_id?:number|null;payer_user_name?:string|null;reimbursement_intent?:string;claimed_at?:string|null;claimed_by_name?:string|null};
type CoffeePurchaseLink={link_id:number;source_id:number;order_no:string;platform_code:string;amount:string};
type CoffeePurchaseSource={id:number;order_no:string;platform_code:string;supplier_name:string;paid_amount:string|null};
type InboxRow=Allocation&{coffee_allocated_amount?:string;coffee_linked_amount?:string;coffee_available_amount?:string;coffee_purchase_links?:CoffeePurchaseLink[];invoice_id:number;invoice_no:string;direction:string;issue_date:string;counterparty_name:string;currency:string;entity_id:number;entity_name?:string;item_summary:string;tax_rates:string[];tax_status?:string;red_offset_status?:"none"|"partial"|"full"|"red";red_flushed_amount?:string;red_offset_invoice_nos?:string[];assignment_status:string;version:number;claim_status:"claimed"|"unclaimed"|"blocked_red"|"not_required";claim_targets:ClaimTarget[];is_red?:boolean;original_invoice_no?:string|null;accounting_account_id?:number|null;accounting_account_code?:string|null;accounting_account_name?:string|null;journal_entry_id?:number|null;journal_entry_no?:string|null;journal_entry_status?:string|null;journal_entry_period_ym?:string|null;cloud_subject_label?:string|null;cloud_voucher_ref?:string|null};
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
        <h2>发票业务归属</h2>
        {items.length>0&&direction==="input"&&!items[0].voucher_ap_enabled&&<Alert type="warning" message="后端尚未更新，当前版本制单不会自动建立应付。请重启后端后刷新。"/>}<Alert message="财务分配业务归属后，会务和咖啡先在项目内领取。进项凭证复核过账后，在「凭证/核销」选择付款流水。" type="info"/>
        {failure&&<Alert type="error" message={failure}/>}
        <Space wrap style={{margin:"12px 0"}}>
        {!fixedDirection&&<Select value={direction} onChange={v=>{setDirection(v);setCursor(0)}} options={[{value:"input",label:"取得发票"},{value:"output",label:"开具发票"}]}/>}
        <Select allowClear placeholder="经营主体" style={{width:200}} options={entities} value={entity} onChange={v=>{setEntity(v);setCursor(0)}}/>
        <Select allowClear placeholder="业务线" style={{width:160}} options={lines} value={lineFilter} onChange={v=>{setLineFilter(v);setCursor(0)}}/>
        <Select value={filter} style={{width:130}} onChange={v=>{setFilter(v);setCursor(0)}} options={[{value:"all",label:"全部归属"},...Object.entries(status).map(([value,label])=>({value,label}))]}/>
        <Select value={claimFilter} style={{width:160}} onChange={v=>{setClaimFilter(v);setCursor(0)}}
          options={[{value:"all",label:"全部领取状态"},...Object.entries(claimLabel).map(([value,label])=>({value,label}))]}/>
        <Button onClick={()=>void reload()}>刷新</Button><Button disabled={cursor===0} onClick={()=>setCursor(0)}>首页</Button>
        {direction==="input"&&canFinance(currentUser)&&<BatchDraft rows={items} reload={reload}/>}
        <Button disabled={items.length!==100} onClick={()=>setCursor(items[items.length-1].id)}>下一批</Button>
        </Space>
        <Table rowKey="id" size="small" loading={busy} pagination={false} dataSource={items} columns={[
            {title:"发票号码",dataIndex:"invoice_no"},{title:"开票日期",dataIndex:"issue_date"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"开票内容",dataIndex:"item_summary",ellipsis:true},
            {title:"柠檬云历史分类",width:150,render:(_,r)=>r.historical_category?<HistoricalCategoryTag id={r.id} category={r.historical_category.category}/>:"—"},
            {title:"币种",dataIndex:"currency",width:64},{title:"含税金额",dataIndex:"total",align:"right"},{title:"待分未税",dataIndex:"remaining_net",align:"right"},{title:"待分税额",dataIndex:"remaining_tax",align:"right"},
            {title:"归属",width:110,render:(_,r)=><Space size={4}><Tag color={r.assignment_status==="unassigned"?"red":r.assignment_status==="partial"?"orange":"green"}>{status[r.assignment_status]}</Tag>{r.legacy_business_line_id&&!r.allocations.length?<Tag>旧字段</Tag>:null}</Space>},
            {title:"所属业务线",width:150,render:(_,r)=>r.business_line_name?<Space size={4} wrap>{r.business_line_name.split("/").map((n,i)=><Tag key={i}>{n}</Tag>)}</Space>:<span className="muted">—</span>},
            {title:"项目领取",width:180,render:(_,r)=>{
              const map:Record<string,{color:string;text:string}>={unassigned_business:{color:"red",text:"待分配业务"},available:{color:"orange",text:"待项目领取"},claimed:{color:"green",text:"已领取"},blocked_red:{color:"volcano",text:"待关联原蓝票"},not_required:{color:"default",text:"无需领取"}};
              const s=map[r.claim_status??""]??{color:"default",text:"—"};
              return <Space size={4} wrap><Tag color={s.color}>{s.text}</Tag>
                {r.claimed_project_code&&<Tag color="blue">{r.claimed_project_code}</Tag>}
                {r.claimed_at&&<span className="muted">{r.claimed_at.slice(0,10)}</span>}</Space>}},
            {title:"凭证",width:104,render:(_,r)=>canFinance(currentUser)?<InvoiceDraft row={r} reload={reload}/>:null},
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

    const { wrapRef, tableWrapRef, modH, tableBodyH } = useLockedTableHeight();
    const entityName=(id:number)=>entities.find(e=>e.value===id)?.label??`主体 #${id}`;
    const lineName=(id:number)=>lines.find(l=>l.value===id)?.label??`业务 #${id}`;

    async function openFace(row:Invoice){
        setFace({row,data:null,loading:true,error:""});
        try{setFace({row,data:await l3Api.invoiceFacePreview(row.id),loading:false,error:""})}
        catch(e){setFace({row,data:null,loading:false,error:e instanceof Error?e.message:"无法读取发票原件"})}
    }

    return <div ref={wrapRef} className="wos-locked-page" style={{height:modH}}>
        <div className="wos-page-header">
            <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
                <h1 className="wos-page-title" style={{margin:0}}>公共分摊发票</h1>
                {data.items.length>0&&!data.items[0].voucher_ap_enabled&&<Tag color="orange">后端待更新 · 暂不自动建立应付</Tag>}
                {!loading&&!failure&&<Tag color="blue" style={{marginInlineEnd:0}}>共 {data.total}</Tag>}
            </div>
            <div className="wos-header-actions">
                <Button onClick={()=>void reload()}>刷新</Button>
                <Button onClick={()=>onNavigate("/treasury/invoices-assignment")}>多项目拆分归属</Button>
                {canFinance(currentUser)&&<BatchDraft rows={data.items} reload={reload}/>}
                <Button onClick={()=>onNavigate("/treasury/invoices-in")}>进项-取得发票</Button>
            </div>
        </div>
        <div className="card wos-locked-card" style={{padding:"8px 12px",marginTop:10}}>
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
            <div ref={tableWrapRef} className="wos-locked-table-wrap" style={{marginTop:10}}>
            <Table className="wos-table-compact" rowKey="id" size="small" loading={loading} dataSource={data.items} scroll={{x:"max-content",y:tableBodyH}}
                pagination={{current:page,pageSize,total:data.total,showSizeChanger:true,pageSizeOptions:["20","50","100"],
                    showTotal:n=>`共 ${n} 张`}}
                onChange={p=>{setPage(p.current??1);setPageSize(p.pageSize??20)}}
                locale={{emptyText:failure?"读取失败":loading?"正在读取":"当前范围暂无公共分摊发票"}}
                onRow={r=>({onDoubleClick:()=>void openFace(r)})}
                columns={[
                    {title:"凭证",width:104,fixed:"left",render:(_,r)=>canFinance(currentUser)?<InvoiceDraft row={r} reload={reload}/>:null},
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
                    {title:"柠檬云历史分类",width:145,render:(_,r)=>r.historical_category?<HistoricalCategoryTag id={r.id} category={r.historical_category.category}/>:"—"},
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

function CoffeePurchaseClaimModal({row,query,entityId,lineId,onClose,onSaved,embedded=false}:{row:InboxRow;query:string;entityId:number;lineId:number;onClose:()=>void;onSaved:(message:string)=>void;embedded?:boolean}){
    const [sources,setSources]=useState<CoffeePurchaseSource[]>([]);
    const [sourceId,setSourceId]=useState<number>();
    const [amount,setAmount]=useState(row.coffee_available_amount??"");
    const [reason,setReason]=useState("采购取得发票核对");
    const [search,setSearch]=useState("");
    const [loading,setLoading]=useState(false);
    const [busy,setBusy]=useState(false);
    const [failure,setFailure]=useState("");
    const generation=useRef(0);
    useEffect(()=>{
      const id=++generation.current;
      setLoading(true);
      const timeout=window.setTimeout(()=>{get<CoffeePurchaseSource[]>("/project/coffee-purchase-sources?"+query+"&search="+encodeURIComponent(search))
        .then(result=>{if(id===generation.current)setSources(result)})
        .catch(e=>{if(id===generation.current)setFailure(err(e))})
        .finally(()=>{if(id===generation.current)setLoading(false)})},200);
      return ()=>{window.clearTimeout(timeout);generation.current++};
    },[query,search]);
    const known=row.coffee_purchase_links?.find(x=>x.source_id===sourceId);
    // Exact monetary bounds are always enforced on the server; UI only displays the available amount.
    async function submit(){
      if(!sourceId||!amount.trim()||!reason.trim())return;
      setBusy(true);setFailure("");
      try{
        const result=await apiFetch<{order_no:string;amount:string}>(base+"/project/coffee-purchase-claims",{method:"POST",body:JSON.stringify({
          entity_id:entityId,business_line_id:lineId,allocation_id:row.id,purchase_source_id:sourceId,
          amount:amount.trim(),reason:reason.trim()})});
        notifyCoffeeInvoiceLinksChanged();
        onSaved("已领取至采购订单 "+result.order_no+"（含税 "+result.amount+" 元）");
      }catch(e){setFailure(err(e))}
      finally{setBusy(false)}
    }
    const availCents=centsOf(Number(row.coffee_available_amount??0));
    const existingPairCents=centsOf(Number(known?.amount??0));
    const inputCents=/^\d+(\.\d{1,2})?$/.test(amount.trim())?centsOf(Number(amount.trim())):0;
    const afterInvoiceBalanceCents=availCents+existingPairCents-inputCents;
    const content=<>
      <Space direction="vertical" style={{width:"100%"}} size={10}>
        <div>发票：{row.invoice_no} · {row.counterparty_name}</div>
        <Alert type="info" message={`咖啡归属有效金额 ¥${row.coffee_allocated_amount??"—"}，已领取 ¥${row.coffee_linked_amount??"—"}，剩余可领取 ¥${row.coffee_available_amount??"—"}`} />
        {failure&&<Alert type="error" message={failure}/>}
        <Select showSearch filterOption={false} loading={loading} onSearch={setSearch} style={{width:"100%"}} placeholder="按采购订单号或供应商搜索已入库订单"
          value={sourceId} options={sources.map(x=>({value:x.id,label:[x.platform_code,x.order_no,x.supplier_name,x.paid_amount!=null?"采购金额 ¥"+x.paid_amount:""].filter(Boolean).join(" · ")}))}
          onChange={id=>{setSourceId(id);setAmount(row.coffee_purchase_links?.find(x=>x.source_id===id)?.amount??row.coffee_available_amount??"")}}/>
        <div>本订单关联含税金额{known?"（修改已有领取金额，不重复累计）":""}</div>
        <Space wrap align="center">
          <Input style={{width:180}} value={amount} onChange={e=>setAmount(e.target.value)} placeholder="金额，精确至分"/>
          <BalanceStatusBadge
            size="large"
            isZero={afterInvoiceBalanceCents===0&&inputCents>0}
            label={
              afterInvoiceBalanceCents===0&&inputCents>0
                ? "关联后发票余额 ¥0.00"
                : afterInvoiceBalanceCents>0
                  ? `关联后发票余额 ¥${(afterInvoiceBalanceCents/100).toFixed(2)}`
                  : `超出发票可用余额 ¥${(Math.abs(afterInvoiceBalanceCents)/100).toFixed(2)}`
            }
          />
        </Space>
        <Input.TextArea value={reason} onChange={e=>setReason(e.target.value)} placeholder="核对依据（必填）" rows={2}/>
        <span className="muted">仅建立采购单与原发票的核对关系，不新增发票、银行付款或会计凭证。个人报销仍以实际付款为准。</span>
      </Space>
    </>;
    if(embedded)return <div className="invoice-claim-inline">
      <strong>领取到采购订单</strong>{content}
      <Space style={{marginTop:10}}><Button onClick={onClose}>收起</Button>
        <Button type="primary" loading={busy} disabled={!sourceId||!amount.trim()||!reason.trim()} onClick={()=>void submit()}>确认领取</Button></Space>
    </div>;
    return <Modal open title="领取到采购订单" onCancel={onClose} onOk={()=>void submit()} okText="确认领取" confirmLoading={busy}
      okButtonProps={{disabled:!sourceId||!amount.trim()||!reason.trim()}} destroyOnClose>{content}</Modal>;
}

export function ProjectInvoiceInbox({businessCode,initialDirection}:{businessCode:"coffee"|"exhibition"|"alsvid";initialDirection?:"input"|"output"}){
    const navigate = useNavigate();
    const [scopes,setScopes]=useState<Scope[]>([]);
    const [entity,setEntity]=useState<number>();
    const direction:"input"|"output"=businessCode==="alsvid"?"input":(initialDirection??"input");
    const salesReadOnly=businessCode==="coffee"&&direction==="output";
    const coffeeInput=businessCode==="coffee"&&direction==="input";
    const [coffeeRow,setCoffeeRow]=useState<InboxRow|null>(null);
    const [claimFilter,setClaimFilter]=useState<"unclaimed"|"claimed"|"all"|"blocked_red">(coffeeInput?"all":"unclaimed");
    const [items,setItems]=useState<InboxRow[]>([]);
    const [targets,setTargets]=useState<Target[]>([]);
    const [targetId,setTargetId]=useState<number>();
    const [pick,setPick]=useState<number[]>([]);
    const [claimOpen,setClaimOpen]=useState(false);
    const [editingClaim,setEditingClaim]=useState<{row:InboxRow;claim:ClaimTarget}|null>(null);
    const [face,setFace]=useState<{row:InboxRow;data:InvoicePreviewDTO|null;loading:boolean;error:string}|null>(null);
    const [receiptInvoice,setReceiptInvoice]=useState<InboxRow|null>(null);
    const [cloudRow,setCloudRow]=useState<InvoiceDTO|null>(null);
    const [cloudAccounts,setCloudAccounts]=useState<AccountItem[]>([]);
    const [voucher,setVoucher]=useState<{id:number;entity:number;period?:string|null}|null>(null);
    const [failure,setFailure]=useState("");const [busy,setBusy]=useState(false);const [notice,setNotice]=useState("");
    const [cursor,setCursor]=useState(0);
    const listGeneration=useRef(0);
    const selected=scopes.find(s=>s.entity_id===entity&&s.business_line_code===businessCode);
    const line=selected?.business_line_id;
    const query="entity_id="+entity+"&business_line_id="+line;
    const invoiceQuery=query+"&direction="+direction;
    useEffect(()=>{setEntity(undefined);setScopes([]);setTargetId(undefined);setPick([]);
        get<Scope[]>("/project/scopes").then(s=>{const list=s.filter(x=>x.business_line_code===businessCode);setScopes(list);setEntity(list[0]?.entity_id)}).catch(e=>setFailure(err(e)))},[businessCode]);
    const reload=useCallback(async(claimOverride?:string)=>{
        const generation=++listGeneration.current;
        setItems([]);setPick([]);if(!entity||!line){setBusy(false);return;}
        setBusy(true);setFailure("");
        try{const [rows,targetRows]=await Promise.all([
            get<InboxRow[]>("/project/inbox?"+invoiceQuery+"&claim="+(salesReadOnly?"all":(claimOverride??claimFilter))+"&after_id="+cursor),
            (salesReadOnly||coffeeInput)?Promise.resolve([] as Target[]):get<Target[]>("/project/targets?"+query),
        ]);
            if(generation===listGeneration.current){setItems(rows);setTargets(targetRows)}}
        catch(e){if(generation===listGeneration.current)setFailure(err(e))}
        finally{if(generation===listGeneration.current)setBusy(false)}
    },[entity,line,invoiceQuery,cursor,claimFilter,query,salesReadOnly,coffeeInput]);
    useEffect(()=>{void reload()},[reload]);
    const meetings=targets.filter(t=>businessCode==="exhibition"?t.kind==="meeting":t.kind!=="contract");
    const meetingLabel=(t:Target)=>[t.code,t.name,t.meeting_address?`地点：${t.meeting_address}`:""].filter(Boolean).join(" · ");
    const picked=items.filter(r=>pick.includes(r.id));
    const entityName=(id:number)=>scopes.find(s=>s.entity_id===id)?.entity_name??`主体 #${id}`;
    async function openFace(row:InboxRow){
        setReceiptInvoice(null);
        if(coffeeInput)setCoffeeRow(null);
        setFace({row,data:null,loading:true,error:""});
        try{setFace({row,data:await l3Api.invoiceFacePreview(row.invoice_id),loading:false,error:""})}
        catch(e){setFace({row,data:null,loading:false,error:e instanceof Error?e.message:"无法读取发票原件"})}
    }
    const claimedNetCents=sumCents(items.filter(r=>r.claim_status==="claimed").map(r=>r.net));
    const pickedNetCents=sumCents(picked.map(r=>r.net));
    const pool=<>
        <Space className="wos-invoice-claim-toolbar" style={{marginBottom:6}} wrap>
          {!salesReadOnly&&<><Select value={claimFilter} style={{width:170}} onChange={v=>{setClaimFilter(v);setCursor(0)}}
            options={[{value:"unclaimed",label:"待领取"},{value:"claimed",label:"已领取"},{value:"blocked_red",label:"待关联原蓝票"},{value:"all",label:"全部"}]}/>
          {!coffeeInput&&<>
            <Button disabled={!items.some(r=>r.claim_status==="unclaimed")} onClick={()=>setPick(prev=>Array.from(new Set([...prev,...items.filter(r=>r.claim_status==="unclaimed").map(r=>r.id)])))}>全选本页</Button>
            {pick.length>0&&<Button onClick={()=>setPick([])}>取消选择</Button>}
          </>}
          {!coffeeInput&&claimFilter==="claimed"&&<span className="muted" style={{fontVariantNumeric:"tabular-nums"}}>已领取未税合计 {formatCents(claimedNetCents)}</span>}
          {claimFilter==="blocked_red"&&<span className="muted">红票需先关联原蓝票才能领取</span>}
          {coffeeInput?<span className="muted">仅接收会计已分配的取得发票；点击领取选择实际采购订单，可分次核对，红票跟随原蓝票冲减。</span>:<>
          <Select showSearch optionFilterProp="label" style={{width:280}} placeholder="选择领取到的会议 / 项目" value={targetId} onChange={setTargetId}
            options={meetings.map(t=>({value:t.id,label:meetingLabel(t)}))}
            notFoundContent={businessCode==="exhibition"&&meetings.length===0?<span>暂无会议项目，请先新建会议 <Button type="link" size="small" style={{padding:0}} onClick={()=>navigate("/projects/exhibitions")}>去新建会议</Button></span>:"暂无匹配的会议 / 项目"}/>
          {!busy&&businessCode==="exhibition"&&meetings.length===0&&<span className="muted">暂无会议项目，<Button type="link" size="small" style={{padding:0}} onClick={()=>navigate("/projects/exhibitions")}>去新建会议</Button></span>}
          <Button type="primary" disabled={!targetId||!pick.length} onClick={()=>{setEditingClaim(null);setFailure("");setClaimOpen(true)}}>领取选中到项目</Button>
          {!!pick.length&&<span className="muted" style={{fontVariantNumeric:"tabular-nums"}}>已选 {pick.length} 张，未税 {formatCents(pickedNetCents)}</span>}
          <span className="muted">来源：发票税务的业务归属状态；项目领取只建立业务归属，不生成会计凭证</span></>}</>}
          {salesReadOnly&&<span className="muted">仅查看财务已归属咖啡业务的销项发票（归属金额）；无需领取，不关联或修改销售出库单。</span>}
        </Space>
        <SharedInvoiceTable<InboxRow>
          rowKey="id"
          loading={busy}
          dataSource={items}
          emptyText="当前范围暂无发票"
          counterpartyTitle={direction==="input"?"销售方":"购买方"}
          resolveEntityName={r=>r.entity_name||entityName(r.entity_id)}
          rowSelection={(salesReadOnly||coffeeInput)?undefined:{selectedRowKeys:pick,preserveSelectedRowKeys:true,onChange:k=>setPick(k as number[]),
            getCheckboxProps:r=>({disabled:r.claim_status!=="unclaimed",name:r.invoice_no})}}
          onRowDoubleClick={r=>void openFace(r)}
          leadingColumns={salesReadOnly?[]:coffeeInput?[
            {title:"领取状态",width:110,fixed:"left",render:(_,r)=>r.claim_status==="blocked_red"?<Tag color="volcano">待关联蓝票</Tag>:r.claim_status==="not_required"?<Tag color="default">{r.is_red?"随蓝票冲减":"无需领取"}</Tag>:r.claim_status==="claimed"?<Tag color="green">已领取</Tag>:Number(r.coffee_linked_amount??0)>0?<Tag color="orange">部分领取</Tag>:<Tag color="orange">待领取</Tag>},
            {title:"已领取含税",width:108,align:"right",render:(_,r)=>r.coffee_linked_amount??"—"},
            {title:"待领取含税",width:132,align:"right",render:(_,r)=>{
              if(r.coffee_available_amount==null||r.claim_status==="not_required"||r.claim_status==="blocked_red")return r.coffee_available_amount??"—";
              const c=centsOf(Number(r.coffee_available_amount));
              return <BalanceStatusBadge size="compact" isZero={c===0} label={c===0?"¥0.00 已领清":`¥${(c/100).toFixed(2)}`}/>;
            }},
            {title:"采购订单",width:180,render:(_,r)=><Space wrap size={[2,2]}>{(r.coffee_purchase_links??[]).map(p=><Tooltip key={p.link_id} title={p.platform_code+" "+p.order_no+" · ¥"+p.amount}><Tag color="blue">{p.order_no}</Tag></Tooltip>)}{!r.coffee_purchase_links?.length&&<span className="muted">—</span>}</Space>},
            {title:"会计科目 / 凭证",width:210,ellipsis:{showTitle:false},render:(_,r)=>{
              if(r.journal_entry_id&&r.journal_entry_no){
                const st=r.journal_entry_status==="posted"?"已过账":r.journal_entry_status==="reversed"?"已冲销":"草稿";
                return <Tag color={r.journal_entry_status==="posted"?"green":"blue"} style={{cursor:"pointer"}}
                  onClick={()=>setVoucher({id:r.journal_entry_id!,entity:r.entity_id,period:r.journal_entry_period_ym})}>{r.journal_entry_no} · {st}</Tag>;
              }
              if(r.accounting_account_code){
                const txt=`指定 · ${r.accounting_account_code} ${r.accounting_account_name??""}`.trim();
                return <Tooltip title={txt}><Tag color="blue" style={{maxWidth:196,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",cursor:"pointer"}} onClick={()=>void openFace(r)}>{txt}</Tag></Tooltip>;
              }
              if(r.cloud_subject_label){
                return <Tooltip title={[r.cloud_subject_label,r.cloud_voucher_ref].filter(Boolean).join(" · ")}>
                  <Button size="small" type="link" style={{padding:0,maxWidth:196,overflow:"hidden",textOverflow:"ellipsis"}} onClick={()=>void openFace(r)}>{r.cloud_subject_label}</Button>
                </Tooltip>;
              }
              return <span className="muted">待设置</span>;
            }},
            {title:"操作",width:88,render:(_,r)=><Button size="small" type="link" disabled={!selected?.can_classify||r.claim_status==="blocked_red"||r.claim_status==="not_required"||r.is_red} onClick={()=>void openFace(r)}>{r.claim_status==="claimed"?"核对领取":"领取"}</Button>},
          ]:[
            {title:"领取状态",width:92,fixed:"left",render:(_,r)=>r.claim_status==="claimed"?<Tag color="green">已领取</Tag>
              :r.claim_status==="blocked_red"?<Tag color="volcano">待关联原蓝票</Tag>:<Tag color="orange">待领取</Tag>},
            {title:"领取到",width:145,ellipsis:{showTitle:false},render:(_,r)=>r.claim_targets.length
              ?<Space size={[2,2]} wrap>{r.claim_targets.map(c=><Tooltip key={c.claim_id??c.target_id} title={`${c.code??""} ${c.name??""}`.trim()}><Tag color="blue" style={{maxWidth:130,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",marginInlineEnd:0}}>{c.code} {c.name}</Tag></Tooltip>)}</Space>
              :<span className="muted">—</span>},
            ...(businessCode==="exhibition"&&direction==="input"?[{title:"付款 / 报销人",width:128,render:(_:unknown,r:InboxRow)=>r.claim_targets.length
              ?<Space size={[2,2]} wrap>{r.claim_targets.map(c=>{const personal=c.payer_type==="employee";const intent=c.reimbursement_intent;const label=personal?`${c.payer_user_name||"未指定人员"} · ${intent==="self_paid"?"个人承担":"待报销"}`:"公司付款";return <Tag key={c.claim_id??c.target_id} color={personal?"gold":"default"}>{label}</Tag>})}</Space>
              :<span className="muted">—</span>}] :[]),
            {title:"操作",width:88,render:(_,r)=><Space size={0}>
              {businessCode==="exhibition"&&r.claim_status==="unclaimed"&&<Button size="small" type="link" onClick={()=>{setEditingClaim(null);setPick([r.id]);setFailure("");setClaimOpen(true)}}>领取</Button>}
              {businessCode==="exhibition"&&r.claim_status==="claimed"&&r.claim_targets.length===1&&r.claim_targets[0].claim_id&&<Button size="small" type="link" onClick={()=>{const claim=r.claim_targets[0];setEditingClaim({row:r,claim});setPick([r.id]);setTargetId(claim.target_id);setFailure("");setClaimOpen(true)}}>修改领取</Button>}
            </Space>},
          ]}
        />
    </>;
    return <div className="wos-project-invoice-inbox">
      <div className="wos-page-header">
        <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
          <h1 className="wos-page-title" style={{margin:0}}>{businessCode==="coffee"?(direction==="input"?"取得发票（采购进项）":"开具发票（销售销项）"):businessCode==="exhibition"?(direction==="input"?"取得发票":"开具发票"):"发票池"}</h1>
          <Space size={4} wrap>
            <Tag color="default" style={{marginInlineEnd:0}}>{businessCode==="coffee"?"咖啡发票收件箱":businessCode==="exhibition"?"会务项目发票池":"自行车项目发票池"}</Tag>
            <Tooltip title={cursor>0||items.length===100?"统计范围为当前批次（最多 100 张）":undefined}><Tag color="blue" style={{marginInlineEnd:0}}>共 {items.length}</Tag></Tooltip>
            {!salesReadOnly&&<><Tooltip title={cursor>0||items.length===100?"统计范围为当前批次（最多 100 张）":undefined}><Tag color="orange" style={{marginInlineEnd:0}}>待领取 {items.filter(r=>r.claim_status==="unclaimed").length}</Tag></Tooltip>
            <Tooltip title={cursor>0||items.length===100?"统计范围为当前批次（最多 100 张）":undefined}><Tag color="green" style={{marginInlineEnd:0}}>已领取 {items.filter(r=>r.claim_status==="claimed").length}</Tag></Tooltip>
            {!coffeeInput&&<Tag color={pick.length?"blue":"default"} style={{marginInlineEnd:0}}>选 {pick.length}</Tag>}</>}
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
      {!salesReadOnly&&!coffeeInput&&<InvoiceClaimModal
        open={claimOpen}
        entityId={entity}
        businessLineId={line}
        businessCode={businessCode}
        direction={direction}
        initialTargetId={targetId}
        editingClaim={editingClaim?.claim.claim_id?{
          claimId:editingClaim.claim.claim_id,
          targetId:editingClaim.claim.target_id,
          accountId:editingClaim.claim.account_id??undefined,
          payerType:editingClaim.claim.payer_type,
          payerUserId:editingClaim.claim.payer_user_id??undefined,
          reimbursementIntent:editingClaim.claim.reimbursement_intent,
        }:null}
        allocationIds={pick}
        selectedCount={pick.length}
        selectedNetSum={centsToNumber(pickedNetCents)}
        onCancel={()=>{setClaimOpen(false);setEditingClaim(null)}}
        onSuccess={async(msg,usedTargetId)=>{
          setClaimOpen(false);setEditingClaim(null);
          if(usedTargetId)setTargetId(usedTargetId);
          setNotice(msg);setClaimFilter("claimed");setCursor(0);
          await reload("claimed");
        }}
      />}
      {face&&<InvoicePreview data={face.data} loading={face.loading} error={face.error} close={()=>{setFace(null);setCoffeeRow(null);setReceiptInvoice(null)}}
        processing={coffeeInput&&entity&&line?(receiptInvoice?.id===face.row.id?<CoffeeInvoiceReceiptModal embedded key={receiptInvoice.id} entityId={entity} lineId={line}
          allocationId={receiptInvoice.id} available={receiptInvoice.coffee_available_amount??""} onClose={()=>setReceiptInvoice(null)}
          onSaved={msg=>{setReceiptInvoice(null);setFace(null);setCoffeeRow(null);setNotice(msg);void reload()}}/>
          :coffeeRow?.id===face.row.id?<CoffeePurchaseClaimModal embedded key={coffeeRow.id} row={coffeeRow} entityId={entity} lineId={line} query={query}
          onClose={()=>setCoffeeRow(null)} onSaved={msg=>{setCoffeeRow(null);setFace(null);setNotice(msg);setClaimFilter("all");setCursor(0);void reload("all")}}/>
          :<InvoiceProcessingPanel key={face.row.invoice_id} id={face.row.invoice_id} entityId={face.row.entity_id} invoiceNo={face.row.invoice_no}
            canWrite={!!selected?.can_classify} onChanged={()=>void reload()}
            onPurchase={selected?.can_classify&&!face.row.is_red&&face.row.claim_status!=="blocked_red"?()=>setCoffeeRow(face.row):undefined}
            onCloud={r=>{setCloudRow(r);void l2Api.accounts().then(setCloudAccounts)}}
            onVoucher={(id,entity,period)=>setVoucher({id,entity,period})}/>):undefined}
        project={coffeeInput?(face.row.coffee_purchase_links??[]).map(p=>p.order_no).join("、")||"未领取":face.row.claim_targets.map(c=>`${c.code??""} ${c.name??""}`.trim()).filter(Boolean).join("、")||(salesReadOnly?"无需领取":"未领取")}
        actions={<Space>
          {coffeeRow&&<Button size="small" onClick={()=>setReceiptInvoice(coffeeRow)}>匹配 / 新建入库单</Button>}
          <Button size="small" type="primary" onClick={()=>setFace(null)}>关闭</Button>
        </Space>}/>}
      <InvoiceVoucherSubjectModal invoice={cloudRow} direction="input" canWrite={!!selected?.can_classify}
        accountOptions={cloudAccounts.map(a=>({value:a.id,code:a.code,label:a.code+" "+a.name}))}
        onClose={()=>setCloudRow(null)} onSaved={()=>void reload()} onNotify={setNotice}/>
      <JournalVoucherPreviewModal entryId={voucher?.id??null} entityId={voucher?.entity} period={voucher?.period} onClose={()=>setVoucher(null)}/>
    </div>
}
