import {useEffect, useState} from "react";
import {Alert,AutoComplete,Button,Select,Space,Table,Tag} from "antd";
import {apiFetch} from "../../shared/api/client";
import {l1Api,type BusinessLineItem,type PartyItem} from "../../shared/api/l1";
import {l2Api,type AccountItem} from "../../shared/api/l2";
import {l3Api,type InvoiceDTO} from "../../shared/api/l3";

type Detail={id:number;entity_id:number;invoice_no:string;direction:string;version:number;tax_status:string;
  is_red:boolean;journal_entry_id:number|null;party_id:number|null;counterparty_name:string;net:string;tax:string;
  total:string;item_summary:string;issue_date:string;assignment_status:string;
  allocations:{business_line_id:number;net:string;tax:string;business_line_code:string}[]};
type Preview={description:string;entry_date:string;lines:{account_id:number;orig_debit:string;orig_credit:string}[]};
const base="/api/v1/business-bridge/finance/invoices/";
const errorText=(e:unknown)=>e instanceof Error?e.message:"操作失败";

export function InvoiceProcessingPanel({id,entityId,invoiceNo,canWrite,onChanged,onPurchase,onCloud,onVoucher}:{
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
  useEffect(()=>{
    let active=true;
    Promise.all([apiFetch<Detail>(base+id),l1Api.businessLines(),l2Api.accounts(),l1Api.parties(),
      l3Api.invoiceRegister("input",{entity_id:entityId,search:invoiceNo,assignment:"all",page:1,page_size:20})]).then(([d,b,a,p,r])=>{
      if(!active)return;
      const reg=r.items.find(x=>x.id===id);
      setDetail(d);setLines(b);setAccounts(a);setParties(p);setRegister(reg);
      setLine(d.allocations.length===1?d.allocations[0].business_line_id:undefined);
      setAccount(reg?.accounting_account_id??undefined);
      const matches=p.filter(x=>x.is_active&&x.party_roles.includes("supplier")&&(!x.entity_id||x.entity_id===entityId)&&x.name===d.counterparty_name);
      setParty(d.party_id??(matches.length===1?matches[0].id:undefined));
      setSummary(d.item_summary==="—"?"":d.item_summary.slice(0,255));
    }).catch(e=>{if(active)setError(errorText(e))});
    return ()=>{active=false};
  },[id,entityId,invoiceNo,revision]);
  const parents=new Set(accounts.map(a=>a.parent_code));
  const selectedLine=lines.find(l=>l.id===line);
  const locked=!canWrite||!detail||!!detail.journal_entry_id||detail.tax_status==="void"||detail.is_red;
  const subjectLocked=!canWrite||!detail||!!detail.journal_entry_id||detail.tax_status==="void";
  const split=(detail?.allocations.length??0)>1;
  const suggestions=[summary,detail?.counterparty_name?detail.counterparty_name+" 服务费":"",
    "ERP 软件服务费","平台服务费","办公软件服务费"].filter((s):s is string=>!!s);
  function reset(){setPreview(undefined);setNotice("");setError("")}
  async function saveLine(){
    if(!detail||!line||locked||split)return;
    setBusy(true);setError("");
    try{
      await apiFetch(base+id+"/allocations",{method:"PUT",body:JSON.stringify({version:detail.version,
        reason:"发票预览调整业务归属",splits:[{business_line_id:line,net:detail.net,tax:detail.tax}]})});
      setNotice("归属已保存");setPreview(undefined);setRevision(x=>x+1);onChanged();
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  async function saveAccount(){
    if(!detail||subjectLocked)return;
    setBusy(true);setError("");
    try{
      await apiFetch("/api/v1/treasury/account-selection",{method:"PATCH",body:JSON.stringify({
        kind:"invoice",ids:[id],account_id:account??null})});
      setNotice(account?"已保存会计科目选择（未生成凭证）":"已清除指定科目，恢复规则判断");
      setPreview(undefined);setRevision(x=>x+1);onChanged();
    }catch(e){setError(errorText(e))}finally{setBusy(false)}
  }
  async function draft(confirm:boolean){
    if(!detail)return;
    setBusy(true);setError("");
    try{
      const result=await apiFetch<{preview?:Preview;entry?:string}>(base+id+"/draft",{method:"POST",
        body:JSON.stringify({version:detail.version,account_id:account,party_id:party,summary:summary.trim(),
          confirm,preview:confirm?preview:undefined})});
      if(result.preview)setPreview(result.preview);
      if(result.entry){setNotice("已生成凭证草稿 "+result.entry);setPreview(undefined);setRevision(x=>x+1);onChanged()}
    }catch(e){setError(errorText(e));setPreview(undefined)}finally{setBusy(false)}
  }
  if(!detail)return <div>{error?<Alert type="error" message={error}/>:"正在读取财务处理信息…"}</div>;
  const cloud=register?.cloud_subject_snapshot;
  const cloudRefs=cloud?.voucher_context??[];
  const changed=line!==undefined&&line!==(detail.allocations.length===1?detail.allocations[0].business_line_id:undefined);
  const accountChanged=(account??null)!==(register?.accounting_account_id??null);
  return <div className="invoice-claim-inline" style={{display:"grid",gap:8}}>
    <Space wrap size={8}><strong>发票财务处理</strong>
      {detail.journal_entry_id&&<Tag color="green">已关联凭证</Tag>}
      {register?.journal_entry_id&&onVoucher&&<Button size="small" onClick={()=>onVoucher(register.journal_entry_id!,entityId,register.journal_entry_period_ym)}>查看 {register.journal_entry_no}</Button>}
      {cloudRefs.map(v=><Button key={v.period+v.number} size="small" onClick={()=>register&&onCloud?.(register)}>柠檬云 {v.period} · {v.number}</Button>)}
      {cloud?.group_match&&<Tag color="orange">{cloud.group_match.count} 张合并凭证 · 待核对</Tag>}
      {!cloudRefs.length&&cloud?.group_match&&<Button size="small" onClick={()=>register&&onCloud?.(register)}>柠檬云 {cloud.group_match.voucher_no} · 汇总匹配</Button>}
      {!cloudRefs.length&&!cloud?.group_match&&<span className="muted">{cloud?.memo_vouchers?.length?"柠檬云有候选凭证，待核实":"暂无已匹配的柠檬云凭证"}</span>}
    </Space>
    {error&&<Alert type="error" message={error} showIcon/>}{notice&&<Alert type="success" message={notice}/>}
    <div style={{display:"flex",gap:8,alignItems:"center",flexWrap:"wrap"}}>
      <span>所属业务</span>
      <Select style={{width:150}} value={line} disabled={locked||split} onChange={v=>{setLine(v);reset()}}
        options={lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name}))}/>
      {changed&&<Button loading={busy} onClick={()=>void saveLine()}>保存归属</Button>}
      {split&&<span className="muted">多业务拆分请在发票分配中核对</span>}
      {onPurchase&&selectedLine?.code==="coffee"&&!locked&&!changed&&<Button size="small" onClick={onPurchase}>关联采购</Button>}
    </div>
    {!subjectLocked&&!split&&<div style={{display:"flex",gap:8,alignItems:"center",flexWrap:"wrap"}}>
      <span>会计科目</span><Select allowClear showSearch optionFilterProp="label" style={{width:260}} value={account} placeholder="选择费用、成本或资产科目"
        onChange={v=>{setAccount(v);reset()}} options={accounts.filter(a=>a.is_active&&!parents.has(a.code)&&["expense","asset","cost"].includes(a.category)&&!/^100[12]/.test(a.code)).map(a=>({value:a.id,label:a.code+" "+a.name}))}/>
      <Button size="small" type={accountChanged?"primary":"default"} loading={busy} disabled={!accountChanged} onClick={()=>void saveAccount()}>保存科目</Button>
      {register?.accounting_account_code&&!accountChanged&&<Tag color="green">已指定 {register.accounting_account_code} {register.accounting_account_name}</Tag>}
      {!locked&&<><span>摘要</span><AutoComplete style={{flex:1,minWidth:180}} value={summary} placeholder="选择或输入摘要"
        onChange={v=>{setSummary(v.slice(0,255));reset()}} options={[...new Set(suggestions)].map(s=>({value:s,label:s}))}/></>}
    </div>}
    {!locked&&!split&&<div style={{display:"flex",gap:8,alignItems:"center",flexWrap:"wrap"}}>
      <span>供应商</span><Select showSearch optionFilterProp="label" style={{width:230}} value={party} disabled={!!detail.party_id}
        placeholder="确认供应商" onChange={v=>{setParty(v);reset()}}
        options={parties.filter(p=>p.is_active&&p.party_roles.includes("supplier")&&(!p.entity_id||p.entity_id===entityId)).map(p=>({value:p.id,label:p.name}))}/>
      <span className="muted">税务状态：{detail.tax_status==="verified_deductible"?"已确认可抵扣":detail.tax_status==="non_deductible"?"不可抵扣":"待确认"}</span>
      {(cloudRefs.length>0||cloud?.group_match)&&<span className="muted">已有柠檬云凭证依据，请先核对，避免重复制单。</span>}
      {detail.direction==="input"&&<Button type="primary" loading={busy} disabled={changed||!account||!party||!line||!summary.trim()||!!cloudRefs.length||!!cloud?.group_match}
        onClick={()=>void draft(false)}>预览凭证</Button>}
    </div>}
    {preview&&<><div>{preview.entry_date} · {preview.description}</div>
      <Table size="small" pagination={false} rowKey={(_,i)=>String(i)} dataSource={preview.lines} columns={[
        {title:"科目",render:(_,r)=>{const a=accounts.find(x=>x.id===r.account_id);return a?a.code+" "+a.name:r.account_id}},
        {title:"借方",dataIndex:"orig_debit"},{title:"贷方",dataIndex:"orig_credit"}]}/>
      <Button type="primary" loading={busy} onClick={()=>void draft(true)}>确认生成草稿</Button></>}
  </div>;
}
