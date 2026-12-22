import {useEffect, useState, useRef} from "react";
import {Alert,AutoComplete,Button,Select,Table,Tag} from "antd";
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

export function InvoiceProcessingPanel({direction="input",onSplit,onGuard,id,entityId,invoiceNo,canWrite,onChanged,onPurchase,onCloud,onVoucher}:{
  direction?:"input"|"output";onSplit?:()=>void;onGuard?:(busy:boolean,dirty:boolean)=>void;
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
  const input=direction==="input";
  useEffect(()=>{
    let active=true;
    Promise.all([apiFetch<Detail>(base+id),l1Api.businessLines(),l2Api.accounts(),input?l1Api.parties():Promise.resolve([]),
      l3Api.invoiceRegister(direction,{entity_id:entityId,search:invoiceNo,assignment:"all",page:1,page_size:20})]).then(([d,b,a,p,r])=>{
      if(!active)return;
      const reg=r.items.find(x=>x.id===id);
      if(d.id!==id||d.entity_id!==entityId||d.direction!==direction||!reg) throw Error("未能核对发票和主体，请关闭后重新打开");
      setDetail(d);setLines(b);setAccounts(a);setParties(p);setRegister(reg);
      setLine(d.allocations.length===1?d.allocations[0].business_line_id:undefined);
      setAccount(reg?.accounting_account_id??undefined);
      const matches=p.filter(x=>x.is_active&&x.party_roles.includes("supplier")&&(!x.entity_id||x.entity_id===entityId)&&x.name===d.counterparty_name);
      if(!edited.current)setParty(d.party_id??(matches.length===1?matches[0].id:undefined));
      if(!edited.current)setSummary(d.item_summary==="—"?"":[...new Set((d.item_summary||"").split(/[;；]/).map(x=>x.trim()).filter(Boolean))].join("；").slice(0,255));
    }).catch(e=>{if(active)setError(errorText(e))});
    return ()=>{active=false};
  },[id,entityId,invoiceNo,revision,direction,input]);
  const parents=new Set(accounts.map(a=>a.parent_code));
  const selectedLine=lines.find(l=>l.id===line);
  const locked=!canWrite||!detail||!!register?.journal_entry_id||!!detail.journal_entry_id||detail.tax_status==="void"||detail.is_red;
  const subjectLocked=locked;
  const split=(detail?.allocations.length??0)>1;
  const suggestions=[detail?.item_summary, input?"采购包装材料":"商品销售",...(input?["ERP 软件服务费","平台服务费","会务项目差旅费","采购商品"]:["会务服务收入","平台合作收入"])].filter((s):s is string=>!!s);
  function reset(){setPreview(undefined);setNotice("");setError("")}
  async function save(){
    if(!detail||busy||split)return;
    setBusy(true);reset();
    let savedLine=false;
    try{
      if(changed&&!locked&&line){
        await apiFetch(base+id+"/allocations",{method:"PUT",body:JSON.stringify({version:detail.version,
          reason:"发票预览调整业务归属",splits:[{business_line_id:line,net:detail.net,tax:detail.tax}]})});
        savedLine=true;
      }
      if(accountChanged&&!subjectLocked){
        await apiFetch("/api/v1/treasury/account-selection",{method:"PATCH",body:JSON.stringify({
          kind:"invoice",ids:[id],account_id:account??null})});
      }
      setNotice("归属与科目已更新，尚未生成凭证");
      setDetail(undefined);setRevision(x=>x+1);onChanged();
    }catch(e){
      setError((savedLine?"归属已保存，科目未保存。请重新核对。":"")+errorText(e));
      if(savedLine){setRevision(x=>x+1);onChanged()}
    }finally{setBusy(false)}
  }
  async function draft(confirm:boolean){
    if(!detail||busy||locked||changed||accountChanged||hasHistory)return;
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
  const unsaved=!!detail&&((line!==undefined&&line!==detail.allocations[0]?.business_line_id)||(account??null)!==(register?.accounting_account_id??null)||!!preview||receipt||edited.current);
  useEffect(()=>{onGuard?.(busy,unsaved)},[busy,unsaved,onGuard]);
  if(!detail)return <div>{error?<Alert type="error" message={error}/>:"正在读取财务处理信息…"}</div>;
  const cloud=register?.cloud_subject_snapshot;
  const cloudRefs=cloud?.voucher_context??[];
  const changed=line!==undefined&&line!==(detail.allocations.length===1?detail.allocations[0].business_line_id:undefined);
  const accountChanged=(account??null)!==(register?.accounting_account_id??null);
  const hasHistory=!!cloudRefs.length||!!cloud?.group_match;
  const selectedAccount=accounts.find(a=>a.id===account);
  const purchase=input&&selectedLine?.code==="coffee"&&!!selectedAccount&&/^140[1356]/.test(selectedAccount.code);
  const allocation=detail.allocations[0];
  const allowPurchase=purchase&&!locked&&!changed&&!accountChanged&&!hasHistory&&!split&&Number(allocation?.coffee_available_amount)>0;
  const dirty=changed||accountChanged;
  const taxPending=detail.tax_status==="pending"&&Number(detail.tax)>0;
  const refresh=async()=>{edited.current=false;setDetail(undefined);setRevision(x=>x+1);onChanged()};
  const historical=cloud?.subjects??[];
  const actual=register?.booked_account_code?[register.booked_account_code,register.booked_account_name].join(" "):"";
  return <div className="finance-form">
    <div className="desk-actions"><strong>{input?"取得发票":"开具发票"}　¥{detail.total}</strong>
      <Tag color={detail.journal_entry_id?"green":hasHistory?"blue":"default"}>{detail.journal_entry_id?(register?.journal_entry_status==="posted"?"已过账":"已关联凭证"):hasHistory?"历史凭证待核对":"未关联凭证"}</Tag>
      {register?.journal_entry_id&&onVoucher&&<Button size="small" onClick={()=>onVoucher(register.journal_entry_id!,entityId,register.journal_entry_period_ym)}>查看 {register.journal_entry_no}</Button>}
      {register&&onCloud&&<Button size="small" disabled={busy||dirty} onClick={()=>{if(!edited.current||window.confirm("如采纳新科目，未生成草稿的供应商和摘要将重置。继续吗？"))onCloud(register)}}>AI 推荐科目</Button>}
    </div>
    {(hasHistory||!!actual||historical.length>0||!!cloud?.memo_vouchers?.length)&&<div className="desk-history">
      {actual&&<div>凭证科目　<strong>{actual}</strong></div>}
      {register&&onCloud&&<Button type="link" size="small" disabled={busy||dirty} onClick={()=>{if(!edited.current||window.confirm("如采纳新科目，未生成草稿的供应商和摘要将重置。继续吗？"))onCloud(register)}}>
        {cloudRefs.length?"柠檬云 "+cloudRefs.map(v=>v.period+" · "+v.number).join("、"):cloud?.group_match?"核对汇总凭证 "+cloud.group_match.voucher_no:actual?"科目与凭证依据":"核对候选凭证"}
      </Button>}
      {historical.map((a,i)=><div key={i}>{a.subject_code} {a.subject_name}　{Number(a.debit)!==0?"借 "+a.debit:"贷 "+a.credit}</div>)}
      {hasHistory&&!detail.journal_entry_id&&<div className="muted">请核对历史凭证，已暂停重复制单。</div>}
    </div>}
    {error&&<Alert type="error" message={error} showIcon/>}{notice&&<Alert type="success" message={notice}/>}
    <div className="desk-actions desk-section"><strong>业务归属与核算</strong>
      {onSplit&&!locked&&<Button size="small" disabled={busy||dirty} onClick={()=>{if(!edited.current||window.confirm("重新拆分后将重置未保存的摘要和供应商，继续吗？"))onSplit()}}>拆分 / 撤回归属</Button>}
      {allowPurchase&&<Button size="small" onClick={onPurchase??(()=>setReceipt(true))}>匹配 / 新建入库单</Button>}
    </div>
    {(detail.claimed_project_code||detail.claimed_project_name)&&<div>已关联　{detail.claimed_project_code} {detail.claimed_project_name}</div>}
    {receipt&&allowPurchase&&<CoffeeInvoiceReceiptModal entityId={entityId} lineId={allocation.business_line_id} allocationId={allocation.id}
      available={allocation.coffee_available_amount!} onClose={()=>setReceipt(false)} onSaved={msg=>{setReceipt(false);setNotice(msg);void refresh()}}/>}
    <div className="desk-fields">
      <div className="desk-field">所属业务
        {split?<strong>{detail.business_line_name||"多业务拆分"}</strong>:<Select value={line} placeholder={detail.business_line_name||"选择所属业务"} disabled={locked||busy} onChange={v=>{setLine(v);reset()}}
          options={lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name}))}/>}
      </div>
      <div className="desk-field">税务状态
        <span>{({verified_deductible:"已确认可抵扣",non_deductible:"不可抵扣",pending:"待确认",void:"已作废"} as Record<string,string>)[detail.tax_status]||detail.tax_status}
          {input&&taxPending&&!locked&&!hasHistory&&!dirty&&line&&<InvoiceDraft row={detail} reload={refresh}/>}
        </span>
      </div>
      {!subjectLocked&&!split&&<div className="desk-field desk-wide">会计科目
        <Select disabled={busy} allowClear showSearch optionFilterProp="label" value={account} placeholder="搜索科目编码或名称"
          onChange={v=>{setAccount(v);reset()}} options={accounts.filter(a=>a.is_active&&!parents.has(a.code)&&(input?["expense","asset","cost"]:["revenue"]).includes(a.category)&&!/^100[12]/.test(a.code)).map(a=>({value:a.id,label:a.code+" "+a.name}))}/>
      </div>}
      {input&&!locked&&!hasHistory&&!split&&<>
        <div className="desk-field desk-wide">供应商
          <Select showSearch optionFilterProp="label" value={party} disabled={!!detail.party_id||busy}
            placeholder="核对并选择供应商" onChange={v=>{edited.current=true;setParty(v);reset()}}
            options={parties.filter(p=>p.is_active&&p.party_roles.includes("supplier")&&(!p.entity_id||p.entity_id===entityId)).map(p=>({value:p.id,label:p.name}))}/>
        </div>
        <div className="desk-field desk-wide">制单摘要
          <AutoComplete disabled={busy} value={summary} placeholder="选择或输入摘要" onChange={v=>{edited.current=true;setSummary(v.slice(0,255));reset()}} options={[...new Set(suggestions)].map(value=>({value}))}/>
        </div>
      </>}
    </div>
    <div className="desk-actions desk-section">
      {edited.current&&!preview&&<small className="muted">供应商和摘要随应付草稿保存</small>}
      {busy&&<span>正在处理…</span>}
      {dirty&&<Button type="primary" loading={busy} onClick={()=>void save()}>保存归属 / 科目</Button>}
      {input&&register?.journal_entry_status==="posted"&&detail.journal_entry_id&&canWrite&&<InvoiceDraft row={detail} reload={refresh}/>}
      {input&&!locked&&!hasHistory&&!dirty&&!taxPending&&detail.allocations.length>0&&!busy&&!preview&&<>
        {detail.voucher_batch_enabled&&<BatchDraft single={{account,party}} rows={[detail]} reload={refresh}/>}
        {!split&&<Button type="primary" disabled={!account||!party||!line||!summary.trim()} onClick={()=>void draft(false)}>预览应付凭证</Button>}
      </>}
      {!input&&!locked&&!hasHistory&&<span className="muted">销项凭证由月度做账统一生成</span>}
      {locked&&!detail.journal_entry_id&&<span className="muted">当前发票只读或需复核</span>}
    </div>
    {preview&&<><div>{preview.entry_date} · {preview.description}</div>
      <Table size="small" pagination={false} rowKey={(_,i)=>String(i)} dataSource={preview.lines} columns={[
        {title:"科目",render:(_,r)=>{const a=accounts.find(x=>x.id===r.account_id);return a?a.code+" "+a.name:r.account_id}},
        {title:"借方",dataIndex:"orig_debit"},{title:"贷方",dataIndex:"orig_credit"}]}/>
      <Button type="primary" loading={busy} onClick={()=>void draft(true)}>确认生成草稿</Button></>}
  </div>;
}
