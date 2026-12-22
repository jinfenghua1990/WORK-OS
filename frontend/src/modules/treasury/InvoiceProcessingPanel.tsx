import {JournalVoucherPreviewModal} from "./JournalVoucherPreviewModal";
import {useEffect, useState, useRef} from "react";
import {Alert,AutoComplete,Button,Input,Select,Table,Tag} from "antd";
import {CoffeeInvoiceReceiptModal} from "../business_bridge/CoffeeInvoiceReceiptModal";
import {BatchDraft,InvoiceDraft} from "../business_bridge/InvoiceDraft";
import {apiFetch} from "../../shared/api/client";
import {l1Api,type BusinessLineItem,type PartyItem} from "../../shared/api/l1";
import {l2Api,type AccountItem} from "../../shared/api/l2";
import {l3Api,type InvoiceDTO} from "../../shared/api/l3";

type Detail={id:number;entity_id:number;invoice_no:string;direction:string;version:number;tax_status:string;
  is_red:boolean;journal_entry_id?:number;party_id?:number;counterparty_name:string;net:string;tax:string;
  voucher_ap_enabled?:boolean;voucher_batch_enabled?:boolean;business_line_name?:string;total:string;item_summary:string;issue_date:string;assignment_status:string;
  claimed_project_code?:string;claimed_project_name?:string;
  allocations:{id:number;coffee_available_amount?:string;business_line_id:number;net:string;tax:string;business_line_code:string}[]};
type Preview={description:string;entry_date:string;lines:{account_id:number;orig_debit:string;orig_credit:string}[]};
const base="/api/v1/business-bridge/finance/invoices/";
const errorText=(e:unknown)=>e instanceof Error?e.message:"操作失败";

export function InvoiceProcessingPanel({direction="input",unified=false,initialRow,initialAccounts,onBank,onGuard,id,entityId,invoiceNo,canWrite,onChanged,onPurchase,onCloud,onVoucher}:{
  initialRow?:InvoiceDTO;initialAccounts?:AccountItem[];
  direction?:"input"|"output";unified?:boolean;onBank?:()=>void;onGuard?:(busy:boolean,dirty:boolean)=>void;
  id:number;entityId:number;invoiceNo:string;canWrite:boolean;onChanged:()=>void;
  onPurchase?:()=>void;onCloud?:(r:InvoiceDTO)=>void;onVoucher?:(id:number,entity:number,period?:string|null)=>void;
}){
  const [detail,setDetail]=useState<Detail>();
  const [lines,setLines]=useState<BusinessLineItem[]>([]);
  const [accounts,setAccounts]=useState<AccountItem[]>([]);
  const [parties,setParties]=useState<PartyItem[]>([]);
  const [register,setRegister]=useState<InvoiceDTO>();
  const [line,setLine]=useState<number>();
  const [account,setAccount]=useState<number>();
  const [party,setParty]=useState<number>();
  const [summary,setSummary]=useState("");
  const [preview,setPreview]=useState<Preview>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [revision,setRevision]=useState(0);
  const [receipt,setReceipt]=useState(false);
  const edited=useRef(false);
  type Share={business_line_id?:number; net:string; tax:string};
  const [shares,setShares]=useState<Share[]>();
  const [reason,setReason]=useState("");
  const [draftMode,setDraftMode]=useState<"tax"|"settle">();
  const [childBusy,setChildBusy]=useState(false);
  const [retry,setRetry]=useState(0);
  const input=direction==="input";
  // The register keys the desk by invoice. Reuse its snapshot only on the first read.
  const initial=useRef({row:initialRow,accounts:initialAccounts});
  useEffect(()=>{
    let active=true;
    const timer=window.setTimeout(()=>{
    const cached=initial.current;
    const snapshot=!revision&&!retry&&cached.row?.id===id?cached.row:undefined;
    Promise.all([apiFetch<Detail>(base+id),l1Api.businessLines(),
      cached.accounts?.length&&!retry?cached.accounts:l2Api.accounts(),
      input&&canWrite&&!snapshot?.is_red&&snapshot?.tax_status!=="void"?l1Api.parties():[],
      snapshot?{items:[snapshot]}:l3Api.invoiceRegister(direction,{entity_id:entityId,search:invoiceNo,assignment:"all",page:1,page_size:20})]).then(([d,b,a,p,r])=>{
      if(!active)return;
      const reg=r.items.find(x=>x.id===id);
      if(d.id!==id||d.entity_id!==entityId||d.direction!==direction||!reg||reg.invoice_no!==d.invoice_no||reg.entity_id!==entityId) throw Error("未能核对发票和主体，请关闭后重新打开");
      setDetail(d);setLines(b);setAccounts(a);setParties(p);setRegister(reg);
      setLine(d.allocations.length===1?d.allocations[0].business_line_id:undefined);
      setAccount(reg?.accounting_account_id??undefined);
      const matches=p.filter(x=>x.is_active&&x.party_roles.includes("supplier")&&(!x.entity_id||x.entity_id===entityId)&&x.name===d.counterparty_name);
      if(!edited.current)setParty(d.party_id??(matches.length===1?matches[0].id:undefined));
      if(!edited.current)setSummary(d.item_summary==="—"?"":[...new Set((d.item_summary||"").split(/[;；]/).map(x=>x.trim()).filter(Boolean))].join("；").slice(0,255));
    }).catch(e=>{if(active)setError(errorText(e))});
    },unified?130:0);
    return ()=>{active=false;clearTimeout(timer)};
  },[id,entityId,invoiceNo,revision,direction,input,unified,retry,canWrite]);
  const parents=new Set(accounts.map(a=>a.parent_code));
  const selectedLine=lines.find(l=>l.id===line);
  const locked=!canWrite||!detail||!!register?.journal_entry_id||!!detail.journal_entry_id||detail.tax_status==="void"||detail.is_red;
  const subjectLocked=locked;
  const split=(detail?.allocations.length??0)>1;
  const suggestions=[detail?.item_summary, input?"采购包装材料":"商品销售",...(input?["ERP 软件服务费","平台服务费","会务项目差旅费","采购商品"]:["会务服务收入","平台合作收入"])].filter((s):s is string=>!!s);
  function reset(){setPreview(undefined);setNotice("");setError("")}
  async function save(){
    if(!detail||busy||locked||childBusy||draftMode||receipt)return;
    if(shares && (!reason.trim()||shares.some(x=>!x.business_line_id||!x.net.trim()||!x.tax.trim()))){
      setError("请填写业务、未税金额、税额和调整原因");return;
    }
    setBusy(true);reset();
    let savedLine=false;
    try{
      if(shares||(changed&&line)){
        await apiFetch(base+id+"/allocations",{method:"PUT",body:JSON.stringify({version:detail.version,
          reason:shares?reason.trim():"发票处理调整业务归属",splits:shares??[{business_line_id:line,net:detail.net,tax:detail.tax}]})});
        savedLine=true;setShares(undefined);setReason("");
      }
      if(accountChanged&&!subjectLocked){
        await apiFetch("/api/v1/treasury/account-selection",{method:"PATCH",body:JSON.stringify({
          kind:"invoice",ids:[id],account_id:account??null})});
      }
      setNotice(shares?.length===0?"已撤回业务归属":"已保存本次调整，尚未生成凭证");
      setDetail(undefined);setRevision(x=>x+1);onChanged();
    }catch(e){
      setError((savedLine?"归属已保存，科目未保存。请重新核对。":"")+errorText(e));
      if(savedLine){setDetail(undefined);setRevision(x=>x+1);onChanged()}
    }finally{setBusy(false)}
  }
  async function draft(confirm:boolean){
    if(!detail||busy||locked||dirty||hasHistory||pendingChild||taxPending||(confirm&&!preview))return;
    setBusy(true);setError("");
    try{
      const result=await apiFetch<{preview?:Preview;entry?:string}>(base+id+"/draft",{method:"POST",
        body:JSON.stringify({version:detail.version,prepare_purchase:purchase,account_id:account,party_id:party,summary:summary.trim(),
          confirm,preview:confirm?preview:undefined})});
      if(!result.preview&&!result.entry)throw Error("请先核对采购入库与关联凭证");
      if(result.preview)setPreview(result.preview);
      if(result.entry){edited.current=false;setDetail(undefined);setNotice("已生成凭证草稿 "+result.entry);setPreview(undefined);setRevision(x=>x+1);onChanged()}
    }catch(e){setError(errorText(e));setPreview(undefined)}finally{setBusy(false)}
  }
  const unsaved=!!detail&&(!!shares||!!draftMode||(line!==undefined&&line!==detail.allocations[0]?.business_line_id)||(account??null)!==(register?.accounting_account_id??null)||!!preview||receipt||edited.current);
  useEffect(()=>{onGuard?.(busy||childBusy,unsaved)},[busy,childBusy,unsaved,onGuard]);
  if(!detail)return <div>{error?<Alert type="error" message={error} action={<Button onClick={()=>{setError("");setRetry(v=>v+1)}}>重试</Button>}/>:"正在读取财务处理信息…"}</div>;
  const cloud=register?.cloud_subject_snapshot;
  const cloudRefs=cloud?.voucher_context??[];
  const changed=line!==undefined&&line!==(detail.allocations.length===1?detail.allocations[0].business_line_id:undefined);
  const accountChanged=(account??null)!==(register?.accounting_account_id??null);
  const hasHistory=!!cloudRefs.length||!!cloud?.group_match;
  const selectedAccount=accounts.find(a=>a.id===account);
  const purchase=input&&selectedLine?.code==="coffee"&&!!selectedAccount&&/^140[1356]/.test(selectedAccount.code);
  const allocation=detail.allocations[0];
  const allowPurchase=purchase&&!shares&&!locked&&!changed&&!accountChanged&&!hasHistory&&!split&&Number(allocation?.coffee_available_amount)>0;
  const dirty=changed||accountChanged||!!shares;
  const taxPending=detail.tax_status==="pending"&&Number(detail.tax)>0;
  const refresh=async()=>{setDraftMode(undefined);setChildBusy(false);edited.current=false;setDetail(undefined);setRevision(x=>x+1);onChanged()};
  const historical=cloud?.subjects??[];
  const actual=register?.booked_account_code?[register.booked_account_code,register.booked_account_name].join(" "):"";
  const linked=register?.journal_entry_id??detail.journal_entry_id;
  const posted=register?.journal_entry_status==="posted";
  const status=linked?(posted?"已过账 · 只读":register?.journal_entry_status==="reversed"?"已冲销":"已关联凭证 · 只读"):hasHistory?"历史凭证待核对":detail.tax_status==="void"?"已作废":"未关联凭证";
  const choices=lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name}));
  const selectable=accounts.filter(a=>a.is_active&&!parents.has(a.code)&&(input?["expense","asset","cost"]:["revenue"]).includes(a.category)&&!/^100[12]/.test(a.code));
  const suggested=selectable.find(a=>a.code===register?.suggested_account_code);
  const pendingChild=!!draftMode||receipt;
  const changeShare=(index:number,patch:Partial<Share>)=>setShares(rows=>rows?.map((x,i)=>i===index?{...x,...patch}:x));
  const money=(v:string)=>Number(v).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:4});
  const cloudLines=cloud?.linked_voucher_lines?.length?cloud.linked_voucher_lines:historical;
  const diff=cloud?.line_comparison;
  return <div className="finance-form">
    <div className="desk-actions"><strong>{input?"取得发票":"开具发票"}　¥{money(detail.total)}</strong>
      <span>{detail.issue_date}　{detail.invoice_no}</span>
      {linked&&register?.journal_entry_no&&<span>凭证 {register.journal_entry_no}</span>}
      <Tag color={posted?"green":hasHistory?"orange":"blue"}>{status}</Tag>
      {!unified&&register&&onCloud&&<Button size="small" disabled={busy||dirty} onClick={()=>onCloud(register)}>科目依据</Button>}
      {!unified&&linked&&onVoucher&&<Button size="small" onClick={()=>onVoucher(linked,entityId,register?.journal_entry_period_ym)}>查看凭证</Button>}
    </div>
    {error&&<Alert type="error" message={error} showIcon/>}{notice&&<Alert type="success" message={notice}/>}
    <div className="desk-actions desk-section"><strong>业务归属与核算</strong>
      {unified&&!locked&&!shares&&<Button size="small" disabled={busy||pendingChild} onClick={()=>{
        setReason("");reset();setShares(detail.allocations.length?detail.allocations.map(a=>({business_line_id:a.business_line_id,net:a.net,tax:a.tax})):[{business_line_id:line,net:detail.net,tax:detail.tax}]);
      }}>拆分 / 撤回归属</Button>}
      {allowPurchase&&!pendingChild&&<Button disabled={busy} size="small" onClick={onPurchase??(()=>setReceipt(true))}>匹配 / 新建入库单</Button>}
    </div>
    {(detail.claimed_project_code||detail.claimed_project_name)&&<div>已关联　{detail.claimed_project_code} {detail.claimed_project_name}</div>}
    {receipt&&allowPurchase&&<CoffeeInvoiceReceiptModal embedded={unified} onBusy={setChildBusy} entityId={entityId} lineId={allocation.business_line_id} allocationId={allocation.id}
      available={allocation.coffee_available_amount!} onClose={()=>setReceipt(false)} onSaved={msg=>{setReceipt(false);setNotice(msg);void refresh()}}/>}
    <div className="desk-fields">
      {shares?<div className="desk-field desk-wide" inert={busy}>
        <strong>业务分配 · 未税金额 / 税额</strong>
        {shares.map((item,i)=><div key={i} className="desk-share">
          <Select options={choices} value={item.business_line_id} placeholder="所属业务" onChange={v=>changeShare(i,{business_line_id:v})}/>
          <Input aria-label="未税金额" value={item.net} onChange={e=>changeShare(i,{net:e.target.value})}/>
          <Input aria-label="税额" value={item.tax} onChange={e=>changeShare(i,{tax:e.target.value})}/>
          <Button danger type="text" onClick={()=>setShares(shares.filter((_,n)=>n!==i))}>移除</Button>
        </div>)}
        {!shares.length&&<Alert type="warning" message="保存后将撤回本张发票的全部业务归属"/>}
        <div className="desk-actions"><Button size="small" onClick={()=>setShares([...shares,{net:"",tax:"0"}])}>新增分配行</Button>
          <Button size="small" danger onClick={()=>setShares([])}>撤回全部</Button>
          <Button size="small" onClick={()=>{setShares(undefined);reset()}}>取消拆分</Button></div>
        <Input value={reason} onChange={e=>setReason(e.target.value)} placeholder="请填写分配或撤回原因"/>
      </div>:<div className="desk-field">所属业务
        {(split||locked)?<strong>{detail.allocations.map(a=>(lines.find(l=>l.id===a.business_line_id)?.name||a.business_line_code)+(split?" ¥"+money(String(Number(a.net)+Number(a.tax))):"")).join("、")||detail.business_line_name||"未归属"}</strong>:<Select value={line} placeholder={detail.business_line_name||"选择所属业务"} disabled={locked||busy||pendingChild} onChange={v=>{setLine(v);reset()}}
          options={choices}/>}
      </div>}
      <div className="desk-field">税务状态
        <span>{({verified_deductible:"已确认可抵扣",non_deductible:"不可抵扣",pending:"待确认",void:"已作废"} as Record<string,string>)[detail.tax_status]||detail.tax_status}
          {input&&taxPending&&!locked&&!hasHistory&&!dirty&&detail.allocations.length>0&&!pendingChild&&!busy&&<Button type="link" size="small" onClick={()=>setDraftMode("tax")}>确认税务</Button>}
        </span>
      </div>
      {draftMode==="tax"&&<div className="desk-wide"><InvoiceDraft row={detail} reload={refresh} inline onBusy={setChildBusy} onDismiss={()=>setDraftMode(undefined)}/></div>}
      {register?.project_claims?.length?<div className="desk-wide">已认领项目　{register.project_claims.map(c=>c.name||c.code).join("、")}</div>:null}
      {subjectLocked?<div className="desk-field desk-wide">凭证科目<strong>{actual||Object.entries(register?.booked_subjects??{}).map(([c,n])=>c+" "+n).join("、")||register?.accounting_account_name||"请核对下方凭证分录"}</strong></div>:<div className="desk-field desk-wide">会计科目
        {suggested&&!account&&<div>推荐 {suggested.code} {suggested.name} <Button type="link" size="small" disabled={busy||pendingChild} onClick={()=>{setAccount(suggested.id);reset()}}>采纳</Button></div>}
        <Select disabled={busy||pendingChild} allowClear showSearch optionFilterProp="label" value={account} placeholder="搜索科目编码或名称"
          onChange={v=>{setAccount(v);reset()}} options={selectable.map(a=>({value:a.id,label:a.code+" "+a.name}))}/>
      </div>}
      {input&&!locked&&!hasHistory&&!split&&!shares&&draftMode!=="settle"&&<>
        <div className="desk-field">供应商
          <Select showSearch optionFilterProp="label" value={party} disabled={!!detail.party_id||busy||pendingChild}
            placeholder="核对并选择供应商" onChange={v=>{edited.current=true;setParty(v);reset()}}
            options={parties.filter(p=>p.is_active&&p.party_roles.includes("supplier")&&(!p.entity_id||p.entity_id===entityId)).map(p=>({value:p.id,label:p.name}))}/>
        </div>
        <div className="desk-field">制单摘要
          <AutoComplete disabled={busy||pendingChild} value={summary} placeholder="选择或输入摘要" onChange={v=>{edited.current=true;setSummary(v.slice(0,255));reset()}} options={[...new Set(suggestions)].map(value=>({value}))}/>
        </div>
      </>}
    </div>
    {(dirty||busy||(edited.current&&!preview))&&<div className="desk-actions desk-section desk-save">
      {edited.current&&!preview&&<small className="muted">供应商和摘要随应付草稿保存</small>}
      {busy&&<span>正在处理…</span>}
      {dirty&&<Button type="primary" loading={busy} onClick={()=>void save()}>保存归属 / 科目</Button>}
    </div>}
    <div className="desk-actions desk-section"><strong>资金与往来</strong>
      <span>账务关联 {register?.currency_code} {money(register?.linked_subledger_total||"0")}（非实付金额）</span>
      {onBank&&<Button size="small" disabled={busy||childBusy} onClick={onBank}>联查银行流水</Button>}
    </div>
    <div className="desk-actions desk-section"><strong>记账凭证</strong>
      {cloudRefs.map(v=><Tag key={v.period+v.number}>柠檬云 {v.period} · {v.number}</Tag>)}
      {cloud?.group_match&&<span>汇总凭证 {cloud.group_match.voucher_no} · {cloud.group_match.count} 张合计 ¥{cloud.group_match.gross}</span>}
      {input&&!locked&&!hasHistory&&!pendingChild&&!preview&&
        (dirty||!detail.allocations.length||taxPending)&&<span className="muted">{dirty?"保存归属和科目后可继续制单":!detail.allocations.length?"请先分配业务归属":"税务状态确认后可制单"}</span>}
      {input&&!locked&&!hasHistory&&!dirty&&!taxPending&&detail.allocations.length>0&&!busy&&!preview&&!pendingChild&&<>
        {detail.voucher_batch_enabled&&<Button onClick={()=>setDraftMode("settle")}>付款 / 垫付 / 按明细制单</Button>}
        {!split&&<Button type="primary" disabled={!account||!party||!line||!summary.trim()} onClick={()=>void draft(false)}>预览应付凭证</Button>}
      </>}
      {!input&&!locked&&!hasHistory&&<span className="muted">销项凭证由月度做账统一生成</span>}
      {locked&&!linked&&<span className="muted">当前发票只读或需复核</span>}
    </div>
    {draftMode==="settle"&&<BatchDraft inline onBusy={setChildBusy} onDismiss={()=>setDraftMode(undefined)} single={{account,party}} rows={[detail]} reload={refresh}/>}
    {linked&&unified&&<JournalVoucherPreviewModal embedded entryId={linked} entityId={entityId} period={register?.journal_entry_period_ym}/>}
    {!linked&&hasHistory&&<Alert type="info" message="已匹配历史凭证，请先核对，避免重复制单。"/>}
    {unified&&cloudLines.length>0&&<details open={!linked}><summary>柠檬云凭证依据</summary>
      <Table size="small" pagination={false} rowKey={(_,i)=>String(i)} dataSource={cloudLines} columns={[
        {title:"科目",render:(_,r)=>r.subject_code+" "+r.subject_name},{title:"借方",dataIndex:"debit",align:"right"},{title:"贷方",dataIndex:"credit",align:"right"}]}/>
    </details>}
    {!!cloud?.memo_vouchers?.length&&<div>候选凭证（待核对）　{cloud.memo_vouchers.map(v=>v.period+" · "+v.number).join("、")}</div>}
    {diff&&!!(diff.cloud_only.length||diff.local_only.length)&&<Alert type="warning" message="柠檬云与本地明细存在差异" description={[...diff.cloud_only.map(v=>({...v,source:"柠檬云"})),...diff.local_only.map(v=>({...v,source:"本地"}))].map((v,i)=><div key={i}>{v.source} · {v.name} · {v.net} + 税 {v.tax} · 税率 {v.rate==="None"?"未标明":Number((Number(v.rate)*100).toFixed(4))+"%"}</div>)}/>}
    {unified&&register&&<details><summary>台账明细 · {register.lines.length} 行</summary>
      <p>{register.counterparty_name}　{register.remark}</p>
      <Table size="small" rowKey="id" pagination={false} dataSource={register.lines} columns={[
        {title:"商品或服务",dataIndex:"item_name"},{title:"未税",dataIndex:"amount_excl_tax"},{title:"税额",dataIndex:"tax_amount"},{title:"价税合计",dataIndex:"total_amount"}]}/>
    </details>}
    {preview&&<><div>{preview.entry_date} · {preview.description}</div>
      <Table size="small" pagination={false} rowKey={(_,i)=>String(i)} dataSource={preview.lines} columns={[
        {title:"科目",render:(_,r)=>{const a=accounts.find(x=>x.id===r.account_id);return a?a.code+" "+a.name:r.account_id}},
        {title:"借方",dataIndex:"orig_debit"},{title:"贷方",dataIndex:"orig_credit"}]}/>
      <Button type="primary" loading={busy} onClick={()=>void draft(true)}>确认生成草稿</Button></>}
  </div>;
}
