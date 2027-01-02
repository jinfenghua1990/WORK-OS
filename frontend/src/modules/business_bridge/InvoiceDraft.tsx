import { useState, useEffect, useRef } from "react";
import { l3Api } from "../../shared/api/l3";
import { Alert, Button, Input, Modal, Select, Space, Table } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type PartyItem } from "../../shared/api/l1";
import { l2Api, type AccountItem } from "../../shared/api/l2";

type InlineProps = { inline?:boolean; onDismiss?:()=>void; onBusy?:(value:boolean)=>void };
function DraftFrame({inline,onDismiss,onBusy,busy,...props}: InlineProps & {busy:boolean} & Omit<React.ComponentProps<typeof Modal>, "footer"> & {footer?:React.ReactNode}){
  useEffect(()=>{onBusy?.(busy);return ()=>onBusy?.(false)},[busy,onBusy]);
  if(!inline)return <Modal {...props}/>;
  return <div className="desk-history desk-wide">
    <div className="desk-actions"><strong>{props.title}</strong><Button size="small" disabled={busy} onClick={onDismiss}>收起</Button></div>
    {props.children}
    {props.footer===undefined?<Button type="primary" loading={busy} {...props.okButtonProps} onClick={props.onOk}>{props.okText}</Button>:props.footer}
  </div>;
}

type Row = {
  id:number; voucher_batch_enabled?:boolean; voucher_ap_enabled?:boolean; version:number; is_red?:boolean; tax_status?:string; tax:string; issue_date:string; entity_id:number; direction:string; invoice_no:string;
  counterparty_name:string; party_id?:number; journal_entry_id?:number;
  allocations:{business_line_code?:string}[];
};
type Line = {party_id?:number;account_id:number; project_id?:number; orig_debit:string; orig_credit:string};
type Payable = {id:number;number:string;remaining:string;status:string;pending:number;
  candidates:{id:number;date:string;name:string;ref:string;amount:string}[]};
type Result = {sources?:Source[];payable?:Payable;preview?:{description:string; entry_date:string; lines:Line[]}; coffee?:string[]; entry?:string; status?:string};
const labels:Record<string,string> = {draft:"草稿",posted:"已过账",reversed:"已冲销"};

export function InvoiceDraft({row, reload, ...frame}:InlineProps & {row:Row;reload:()=>Promise<void>}) {
  const [open,setOpen]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [accounts,setAccounts]=useState<AccountItem[]>([]);
  const [parties,setParties]=useState<PartyItem[]>([]);
  const [account,setAccount]=useState<number>();
  const [party,setParty]=useState<number>();
  const [result,setResult]=useState<Result>({});
  const [tax,setTax]=useState<"verified_deductible"|"non_deductible">();
  const [date,setDate]=useState("");
  const [submitted,setSubmitted]=useState<"approved"|"pending"|false>(false);
  const pending=row.tax_status==="pending"&&Number(row.tax)>0;
  async function submitTax(){
    if(!tax||!date)return;
    setBusy(true);setError("");
    try{
      const req = await l3Api.submitInvoiceTaxCertChange(row.id,{to_status:tax,event_date:date,tax_period_ym:date.slice(0,7),auto_approve:true});
      setSubmitted(req.status==="approved"?"approved":"pending");
      if(req.status==="approved") await reload();
    }catch(e){setError(e instanceof Error?e.message:"送审失败")}
    finally{setBusy(false)}
  }
  async function addSupplier(){
    setBusy(true);setError("");
    try{
      const p=await l1Api.createParty({entity_id:row.entity_id,code:"INV-S-"+row.id,name:row.counterparty_name,
        party_roles:["supplier"],default_currency:"CNY"});
      setParties(prev=>[...prev,p]);setParty(p.id);setResult({});
    }catch(e){setError(e instanceof Error?e.message:"建档失败")}
    finally{setBusy(false)}
  }
  const [txId,setTxId]=useState<number>();
  const [sent,setSent]=useState<"settled"|"pending"|false>(false);
  const ap=result.payable;
  async function settle(){
    if(!txId||!ap)return;
    setBusy(true);setError("");
    try{
      const res = await apiFetch<{status?:string}>("/api/v1/business-bridge/finance/invoices/"+row.id+"/settlement/"+txId+"?auto_approve=true",{method:"POST"});
      const directDone = res?.status !== undefined && res.status !== "pending_approval";
      setSent(directDone?"settled":"pending");setTxId(undefined);
      if(directDone) await reload();
    }catch(e){setError(e instanceof Error?e.message:"提交失败")}
    finally{setBusy(false)}
  }
  const coffee=row.allocations.length===1&&row.allocations.some(a=>a.business_line_code==="coffee");
  const shared=row.allocations.some(a=>a.business_line_code==="shared");
  const started=useRef(false);
  useEffect(()=>{if(frame.inline&&!started.current){started.current=true;void run(true)}},[frame.inline]);
  if(row.direction!=="input" || !row.allocations.length) return null;
  if((!coffee||pending)&&!row.journal_entry_id){
    if(row.is_red||row.tax_status==="void")return <span>需复核</span>;
    if((!pending&&row.allocations.length!==1)||(!shared&&!pending&&row.allocations[0].business_line_code!=="exhibition"))return <span>{row.allocations.length>1?"用合并制单":"人工核对"}</span>;
  }
  async function run(start=false,confirm=false,prepare=false){
    setBusy(true);setError("");
    try {
      if(start){
        setSent(false);setTxId(undefined);setParties([]);setAccounts([]);setOpen(true);setTax(undefined);setDate(row.issue_date);setResult({});setAccount(undefined);setParty(row.party_id);
        if(frame.inline&&pending&&!row.journal_entry_id)return;
        if((!coffee||prepare||pending)&&!row.journal_entry_id){
          const [a,p]=await Promise.all([l2Api.accounts(),l1Api.parties()]);
          setAccounts(a);const suppliers=p.filter(x=>x.is_active&&x.party_roles.includes("supplier")&&(!x.entity_id||x.entity_id===row.entity_id));
          setParties(suppliers);
          const matches=suppliers.filter(x=>x.name===row.counterparty_name);
          if(!row.party_id&&matches.length===1)setParty(matches[0].id);
          return;
        }
      }
      const data=await apiFetch<Result>("/api/v1/business-bridge/finance/invoices/"+row.id+"/draft",{
        method:"POST",body:JSON.stringify({prepare_purchase:coffee&&!start,version:row.version,account_id:account,party_id:party,confirm,preview:result.preview})
      });
      setResult(data);
      if(confirm&&data.entry) await reload();
    }catch(e){setError(e instanceof Error?e.message:"凭证读取失败");setResult({})}
    finally{setBusy(false)}
  }
  const parents=new Set(accounts.map(a=>a.parent_code));
  const name=(a:AccountItem)=>a.code+" "+a.name;
  return <span onClick={e=>e.stopPropagation()} onDoubleClick={e=>e.stopPropagation()}>
    {!frame.inline&&<Button type="link" size="small" onClick={()=>run(true)}>{row.journal_entry_id?(row.voucher_ap_enabled?"凭证/核销":"查凭证"):pending?"待确认":coffee?(row.voucher_ap_enabled?"采购制单":"查凭证"):"制单"}</Button>}
    <DraftFrame {...frame} busy={busy} open={open} title={frame.inline&&pending?"税务复核":"进项凭证 · "+row.invoice_no} onCancel={()=>!busy&&setOpen(false)}
      footer={result.entry||result.coffee||pending||(coffee&&!accounts.length)||row.journal_entry_id?null:<Button type="primary" loading={busy} onClick={()=>run(false,!!result.preview)}>
        {result.preview?"确认生成草稿":"预览分录"}</Button>}>
      <Space direction="vertical" style={{width:"100%"}}>
        {error&&<Alert type="error" message={error}/>}
        {result.sources&&<Sources sources={result.sources}/>}
        {ap&&<Space direction="vertical" style={{width:"100%"}}>
          <strong>应付单 {ap.number} · 未付 ¥{ap.remaining}</strong>
          {ap.pending>0&&<div>待审批流水 {ap.pending} 笔，已从匹配额度扣除。</div>}
          {sent?<Alert type="success" message={sent==="settled"?"应付已直接核销并过账。":"已送审批，通过后核销应付。"}/>:
            ap.status==="settled"?<Alert type="success" message="应付已核销"/>:
            ap.candidates.length?<><Select style={{width:"100%"}} placeholder="核对并选择付款流水" value={txId}
              onChange={setTxId} options={ap.candidates.map(t=>({value:t.id,label:t.date+" · ¥"+t.amount+" · "+t.name+" · "+t.ref}))}/>
              <Button loading={busy} disabled={!txId} onClick={settle}>确认付款核销</Button></>:
            <Alert type="info" message="没有匹配的未认领付款，请到银行流水认领核对。"/>}
        </Space>}
        {result.entry?<Alert type="success" message={result.entry+" · "+(labels[result.status??""]??result.status)}
          description={result.status==="draft"?"请到「凭证与总分类账」核对并过账。":undefined}/>:
        result.coffee?<><Alert type="info" message="采购入库凭证" description={result.coffee.join("，")||"未找到已有凭证。请先完成采购领取并核对入库成本。"}/>
          {row.voucher_ap_enabled&&!result.coffee.length&&!row.is_red&&row.tax_status!=="void"&&<Button onClick={()=>run(true,false,true)}>核对入库并制单</Button>}</>:
        (!coffee||pending||accounts.length>0)&&!row.journal_entry_id&&<>
          {!(frame.inline&&pending)&&<>
          <Alert type="info" message={row.voucher_ap_enabled?"复核过账后自动登记应付账款并关联此发票。已付款、已入账或个人垫付请勿重复制单。":"当前后端版本制单不会自动建立应付，请先更新后端。"}/>
          <div>票面往来单位 · {row.counterparty_name}</div></>}
          {pending&&(submitted?<Alert type="success" message={submitted==="approved"?"税务认证状态已直接确认生效。":"税务状态已送审，复核通过后请刷新发票列表。"}/>:<>
            <div>抵扣状态待确认 · 选择处理方式与确认日期</div>
            <Select style={{width:"100%"}} placeholder="请选择抵扣状态" value={tax} onChange={setTax}
              options={[{value:"non_deductible",label:"不可抵扣"},{value:"verified_deductible",label:"已确认可抵扣"}]}/>
            <Space><Input type="date" min={row.issue_date} value={date} onChange={e=>setDate(e.target.value)}/>
              <Button disabled={!date||!tax||busy||date<row.issue_date} onClick={submitTax}>确认税务状态</Button></Space>
          </>)}
          {!(frame.inline&&pending)&&<>
          {!row.party_id&&row.counterparty_name&&!parties.some(p=>p.name===row.counterparty_name)&&
            <Button disabled={busy||!accounts.length} onClick={addSupplier}>按票面名称新建供应商</Button>}
          <Select style={{width:"100%"}} showSearch optionFilterProp="label" placeholder="确认供应商"
            value={party} disabled={!!row.party_id} options={parties.map(p=>({value:p.id,label:p.name}))}
            onChange={v=>{setParty(v);setResult({})}}/>
          {shared?<Select style={{width:"100%"}} showSearch optionFilterProp="label" placeholder="选择费用明细科目，如福利费"
            value={account} options={accounts.filter(a=>a.is_active&&a.category==="expense"&&!parents.has(a.code)).map(a=>({value:a.id,label:name(a)}))}
            onChange={v=>{setAccount(v);setResult({})}}/>:<div>{coffee?"依据已确认入库单区分成品和耗材":"会务项目和科目沿用领取记录"}</div>}
          </>}
          {result.preview&&<>
            <div>{result.preview.entry_date} · {result.preview.description}</div>
            <Table<Line> size="small" pagination={false} rowKey="account_id" dataSource={result.preview.lines}
              columns={[{title:"科目",render:(_,r)=>{const a=accounts.find(x=>x.id===r.account_id);return a?name(a):r.account_id}},
                {title:"项目ID",dataIndex:"project_id"},{title:"借方",dataIndex:"orig_debit"},{title:"贷方",dataIndex:"orig_credit"}]}/>
          </>}
        </>}
      </Space>
    </DraftFrame>
  </span>
}

type Detail={line:number;name:string;spec?:string;total:string;tax:string};
type Source={id:number;number:string;mode:string;items:Detail[];bank?:string;description:string;lines:Line[]};
type Option={value:number;label:string};
type Share={project?:number;net:string;tax:string};
type Choice={shares?:Share[];id:number;version:number;account_id?:number;party_id?:number;mode:string;creditor?:number;tx_id?:number;detail:Record<number,number>};
type Preview={sources:Source[];journal:{entry_date:string;lines:Line[]}};
const modes:Record<string,string>={supplier:"供应商应付",employee:"员工垫付",other:"单位代付",cash:"现金已付",bank:"银行付款 · 余款挂应付"};
const route="/api/v1/business-bridge/finance/";
function Sources({sources}:{sources:Source[]}){
  return <>{sources.map(s=><details key={s.id}>
    <summary style={{cursor:"pointer"}}>{s.number} · {modes[s.mode]} {s.bank} · {s.items.length} 行</summary>
    <div>{s.description}</div>
    {s.items.map(i=><div key={i.line}>{i.line}. {i.name} {i.spec} ¥{i.total}（税额 {i.tax}）</div>)}
    {s.lines.map((l,n)=><div key={n}>科目 ID {l.account_id} {l.project_id?"· 项目 "+l.project_id:""} · 借 {l.orig_debit} · 贷 {l.orig_credit}</div>)}
  </details>)}</>
}

export function BatchDraft({rows,reload,single,...frame}:InlineProps & {single?:{account?:number;party?:number};rows:(Row&{total:string})[];reload:()=>Promise<void>}){
  const [open,setOpen]=useState(false),[busy,setBusy]=useState(false),[err,setErr]=useState("");
  const [choices,setChoices]=useState<Choice[]>([]);
  const [info,setInfo]=useState<Record<number,{items:Detail[];projects:Option[];bank:Option[]}>>({});
  const [accounts,setAccounts]=useState<AccountItem[]>([]),[parties,setParties]=useState<PartyItem[]>([]);
  const [preview,setPreview]=useState<Preview>();
  const eligible=rows.filter(r=>r.direction==="input"&&!r.is_red&&!r.journal_entry_id&&r.tax_status!=="void"&&r.allocations.length>0);
  const parents=new Set(accounts.map(a=>a.parent_code));
  const costs=accounts.filter(a=>a.is_active&&a.category==="expense"&&!parents.has(a.code)).map(a=>({value:a.id,label:a.code+" "+a.name}));
  const partyOptions=(role:string,entity:number)=>parties.filter(p=>p.is_active&&(!p.entity_id||p.entity_id===entity)&&
    (role==="other"?!p.party_roles.includes("employee"):p.party_roles.includes(role))).map(p=>({value:p.id,label:p.name}));
  function change(c:Choice,patch:Partial<Choice>){
    setPreview(undefined);setErr("");setChoices(old=>old.map(x=>x.id===c.id?{...x,...patch}:x));
  }
  async function run(fn:()=>Promise<void>){
    setBusy(true);setErr("");
    try{await fn()}catch(e){setErr(e instanceof Error?e.message:"读取失败");setPreview(undefined)}
    finally{setBusy(false)}
  }
  async function pick(ids:number[]){
    if(ids.length>50)throw Error("每次最多合并 50 张发票");
    const next:typeof info=single?{}:{...info};
    for(const id of ids)if(!next[id])next[id]=await apiFetch<typeof info[number]>(route+"input-details/"+id);
    setInfo(next);setPreview(undefined);
    setChoices(ids.map(id=>{
      const r=eligible.find(x=>x.id===id)!;
      const supplier=partyOptions("supplier",r.entity_id).filter(x=>x.label===r.counterparty_name);
      return (single?undefined:choices.find(c=>c.id===id))??{id,version:r.version,mode:"supplier",detail:{},account_id:single?.account,party_id:r.party_id??single?.party??(supplier.length===1?supplier[0].value:undefined)};
    }));
  }
  async function save(){
    const res=await apiFetch<{entry?:string;preview?:Preview}>(route+"input-batch",{method:"POST",body:JSON.stringify({rows:choices,preview})});
    setPreview(res.preview);
    if(res.entry){setOpen(false);if(!frame.inline)Modal.success({title:"已生成草稿 "+res.entry,content:"请到「凭证与总分类账」核对并过账。"});await reload()}
  }
  const begin=()=>run(async()=>{
      setOpen(true);setPreview(undefined);setChoices([]);setInfo({});setAccounts([]);setParties([]);
      const [a,p]=await Promise.all([l2Api.accounts(),l1Api.parties()]);setAccounts(a);setParties(p)
      if(single) await pick([eligible[0].id]);
    });
  const started=useRef(false);
  useEffect(()=>{if(frame.inline&&!started.current){started.current=true;void begin()}},[frame.inline]);
  const selectProps={showSearch:true,optionFilterProp:"label",style:{width:240},disabled:busy};
  return <>
    {!frame.inline&&(rows.length>0&&!rows[0].voucher_batch_enabled?<Alert type="warning" showIcon message="后端尚未更新，重启服务后可按品目或合并制单"/>:
    <Button type={single?"default":"primary"} disabled={!eligible.length||busy} onClick={begin}>{single?"付款 / 垫付 / 按明细制单":"按品目 / 合并制单"}</Button>)}
    <DraftFrame {...frame} busy={busy} width={960} open={open} title={single?"结算方式与明细制单":"进项制单 · 同主体同月份"} onCancel={()=>!busy&&setOpen(false)}
      confirmLoading={busy} okButtonProps={{disabled:busy||!choices.length}} okText={preview?"确认生成草稿":single?"预览分录":"预览合并分录"} onOk={()=>run(save)}>
      <Space direction="vertical" style={{width:"100%"}}>
        {single&&<span className="muted">此方式按明细生成摘要，请在分录预览中核对。已报销或已记账的费用请勿重复制单。</span>}
        {!single&&<><Alert type="info" message="从当前列表选票。先确认抵扣状态和供应商，已报销或已记账的费用请勿重复制单。"/>
        <Select mode="multiple" showSearch optionFilterProp="label" style={{width:"100%"}} disabled={busy} placeholder="选择已完整分配的进项发票"
          value={choices.map(c=>c.id)} onChange={ids=>run(()=>pick(ids))} options={eligible.map(r=>({value:r.id,label:r.issue_date+" · "+r.invoice_no+" · "+r.counterparty_name+" · ¥"+r.total}))}/></>}
        {choices.map(c=>{
          const r=rows.find(x=>x.id===c.id);
          if(!r)return null;
          const shared=r.allocations.some(a=>a.business_line_code==="shared");
          const shares=c.shares??[];
          const patchShare=(i:number,patch:Partial<Share>)=>change(c,{shares:shares.map((s,n)=>n===i?{...s,...patch}:s)});
          const projects=info[c.id].projects??[];
          return <div key={c.id} style={{borderBottom:"1px solid #dde4ee",padding:"10px 0"}}>
            <strong>{r.invoice_no} · {r.counterparty_name} · ¥{r.total}</strong>
            <div style={{margin:"8px 0"}}><Space wrap>
              <Select {...selectProps} placeholder="供应商" disabled={busy||!!r.party_id} options={partyOptions("supplier",r.entity_id)} value={c.party_id} onChange={party_id=>change(c,{party_id})}/>
              <Select {...selectProps} value={c.mode} options={Object.entries(modes).map(([value,label])=>({value,label}))} onChange={mode=>change(c,{mode,creditor:undefined,tx_id:undefined})}/>
              {["employee","other"].includes(c.mode)&&<Select {...selectProps} placeholder="选择垫付方" value={c.creditor} options={partyOptions(c.mode,r.entity_id)} onChange={creditor=>change(c,{creditor})}/>}
              {c.mode==="bank"&&<Select {...selectProps} placeholder="选择已上传的付款流水" options={info[c.id].bank} value={c.tx_id} onChange={tx_id=>change(c,{tx_id})}/>}
              {shared?<Select {...selectProps} placeholder={r.allocations.length>1?"公共分摊部分科目":"整票费用科目"} options={costs} value={c.account_id} onChange={account_id=>change(c,{account_id,detail:{}})}/>:<span>{c.account_id?"已选科目 · "+accounts.find(a=>a.id===c.account_id)?.name:"沿用项目领取或采购入库科目"}</span>}
            </Space></div>
            {projects.length>=2&&<div style={{marginBottom:10}}>
              <Button size="small" disabled={busy||shares.length>=30}
                onClick={()=>change(c,{shares:[...shares,...Array.from({length:shares.length?1:2},()=>({net:"",tax:"0"}))]})}>
                {shares.length?"添加项目":"按会务项目拆分"}</Button>
              {shares.length>0&&<><Button size="small" type="link" disabled={busy} onClick={()=>change(c,{shares:[]})}>取消拆分</Button>
              <div>保留原票领取记录。请包含原领取项目，未税金额与税额分别合计到会务归属金额。</div></>}
              {shares.map((s,i)=><Space key={i} style={{display:"flex",marginTop:4}}>
                <Select {...selectProps} placeholder="会务项目" options={projects} value={s.project} onChange={project=>patchShare(i,{project})}/>
                <Input disabled={busy} prefix="未税 ¥" value={s.net} onChange={e=>patchShare(i,{net:e.target.value})}/>
                <Input disabled={busy} prefix="税额 ¥" value={s.tax} onChange={e=>patchShare(i,{tax:e.target.value})}/>
                {shares.length>2&&<Button disabled={busy} onClick={()=>change(c,{shares:shares.filter((_,n)=>n!==i)})}>移除</Button>}
              </Space>)}
            </div>}
            {info[c.id].items.map(i=><div key={i.line} style={{display:"flex",justifyContent:"space-between",gap:8,marginBottom:4}}>
              <span>{i.line}. {i.name} {i.spec} · ¥{i.total}</span>
              {shared&&r.allocations.length===1&&<Select {...selectProps} size="small" placeholder="按品目选择科目" options={costs} value={c.detail[i.line]??c.account_id}
                onChange={v=>change(c,{detail:{...Object.fromEntries(info[c.id].items.filter(()=>c.account_id).map(x=>[x.line,c.account_id!])),...c.detail,[i.line]:v}})}/>}
            </div>)}
          </div>
        })}
        {err&&<Alert type="error" message={err}/>}
        {preview&&<><strong>{preview.journal.entry_date} · 分录预览</strong>
          <Table size="small" pagination={false} dataSource={preview.journal.lines.map((l,key)=>({...l,key}))}
            columns={[{title:"科目",render:(_,l)=>{const a=accounts.find(x=>x.id===l.account_id);return a?a.code+" "+a.name:l.account_id}},
            {title:"往来",render:(_,l)=>parties.find(p=>p.id===l.party_id)?.name},
            {title:"项目 ID",dataIndex:"project_id"},{title:"借方",dataIndex:"orig_debit"},{title:"贷方",dataIndex:"orig_credit"}]}/>
          <Sources sources={preview.sources}/></>}
      </Space>
    </DraftFrame>
  </>
}
