import {JournalVoucherPreviewModal} from "./JournalVoucherPreviewModal";
import {useEffect, useState, useRef} from "react";
import {Alert,AutoComplete,Button,Input,Select,Table,Tag} from "antd";
import {CoffeeInvoiceReceiptModal} from "../business_bridge/CoffeeInvoiceReceiptModal";
import {BatchDraft,InvoiceDraft} from "../business_bridge/InvoiceDraft";
import {apiFetch} from "../../shared/api/client";
import {l1Api,type BusinessLineItem,type PartyItem} from "../../shared/api/l1";
import {l2Api,type AccountItem} from "../../shared/api/l2";
import {l3Api,type InvoiceDTO} from "../../shared/api/l3";

type Detail={id:number;entity_id:number;invoice_no:string;direction:string;version:number;tax_status:string;tax_cert_period_ym?:string|null;tax_cert_note?:string;
  archive_readonly?:boolean;can_add_owner?:boolean;original_lines?:number[];original_invoice_id?:number;original_invoice_no?:string;blue_candidates?:string[];is_red:boolean;journal_entry_id?:number;party_id?:number;counterparty_name:string;net:string;tax:string;
  voucher_ap_enabled?:boolean;voucher_batch_enabled?:boolean;business_line_name?:string;total:string;item_summary:string;issue_date:string;assignment_status:string;
  claimed_project_code?:string;claimed_project_name?:string;
  allocations:{id:number;claim_targets?:{target_id:number;account_id?:number|null;name?:string;code?:string;payer_type?:string;payer_user_id?:number|null;payer_user_name?:string|null;reimbursement_intent?:string}[];coffee_available_amount?:string;business_line_id:number;net:string;tax:string;business_line_code:string}[]};
type Preview={description:string;entry_date:string;lines:{account_id:number;orig_debit:string;orig_credit:string}[]};
const base="/api/v1/business-bridge/finance/invoices/";
const errorText=(e:unknown)=>e instanceof Error?e.message:"操作失败";

export function InvoiceProcessingPanel({direction="input",unified=false,initialRow,initialAccounts,sellerTaxId,onNext,onBank,onGuard,id,entityId,invoiceNo,canWrite,onChanged,onPurchase,onCloud,onVoucher}:{
  initialRow?:InvoiceDTO;initialAccounts?:AccountItem[];sellerTaxId?:string;onNext?:()=>void;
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
  const [target,setTarget]=useState<number>();
  const [meetings,setMeetings]=useState<{value:number;label:string}[]>([]);
  const [meetingError,setMeetingError]=useState("");
  const [loadingMeetings,setLoadingMeetings]=useState(false);
  const [payerType,setPayerType]=useState<"company"|"employee">("company");
  const [payerUserId,setPayerUserId]=useState<number>();
  const [reimbursementIntent,setReimbursementIntent]=useState<"pending"|"self_paid">("pending");
  const [payers,setPayers]=useState<{id:number;name:string}[]>([]);
  const [payersLoading,setPayersLoading]=useState(false);
  const [payersError,setPayersError]=useState("");
  const [account,setAccount]=useState<number>();
  const [party,setParty]=useState<number>();
  const [creatingParty,setCreatingParty]=useState(false);
  const [bankOpen,setBankOpen]=useState(false);
  const [bankKeyword,setBankKeyword]=useState("");
  const [bankQuery,setBankQuery]=useState("");
  const [bankRows,setBankRows]=useState<Awaited<ReturnType<typeof l3Api.bankTransactions>>>([]);
  const [bankError,setBankError]=useState("");
  const [bankLoading,setBankLoading]=useState(false);
  const partyTouched=useRef(false);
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
  const [draftMode,setDraftMode]=useState<"tax"|"settle"|"payable">();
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
      const part=d.allocations.length===1?d.allocations[0]:undefined;
      const existing=unified&&input&&part?.business_line_code==="exhibition"&&part.claim_targets?.length===1?part.claim_targets[0]:undefined;
      setTarget(existing?.target_id);
      setPayerType(existing?.payer_type==="employee"?"employee":"company");
      setPayerUserId(existing?.payer_user_id??undefined);
      setReimbursementIntent(existing?.reimbursement_intent==="self_paid"?"self_paid":"pending");
      setAccount((d.archive_readonly?undefined:existing?.account_id)??reg.accounting_account_id??undefined);
      if(!edited.current)setSummary(d.item_summary==="—"?"":[...new Set((d.item_summary||"").split(/[;；]/).map(x=>x.trim()).filter(Boolean))].join("；").slice(0,255));
    }).catch(e=>{if(active)setError(errorText(e))});
    },unified?130:0);
    return ()=>{active=false;clearTimeout(timer)};
  },[id,entityId,invoiceNo,revision,direction,input,unified,retry,canWrite]);
  const parents=new Set(accounts.map(a=>a.parent_code));
  const selectedLine=lines.find(l=>l.id===line);
  const locked=!canWrite||!detail||!!register?.journal_entry_id||!!detail.journal_entry_id||detail.tax_status==="void"||detail.is_red||!!detail.archive_readonly;
  const archiveEdit=!!(canWrite&&detail?.archive_readonly&&detail.tax_status!=="void");
  const ownerOnly=!!(canWrite&&detail&&locked);
  const subjectLocked=locked&&!archiveEdit;
  const split=(detail?.allocations.length??0)>1;
  const suggestions=[detail?.item_summary, input?"采购包装材料":"商品销售",...(input?["ERP 软件服务费","平台服务费","会务项目差旅费","采购商品"]:["会务服务收入","平台合作收入"])].filter((s):s is string=>!!s);
  const meeting=unified&&input&&selectedLine?.code==="exhibition"&&!split;
  const claims=meeting?detail?.allocations[0]?.claim_targets??[]:[];
  const current=claims.length===1?claims[0]:undefined;
  const needsMeeting=meeting&&claims.length===0;
  const targetChanged=meeting&&(target!==current?.target_id||(!locked&&!!current&&!current.account_id&&!!account));
  const payerChanged=meeting&&(payerType!==(current?.payer_type==="employee"?"employee":"company")||
    (payerType==="employee"&&(payerUserId!==(current?.payer_user_id??undefined)||reimbursementIntent!==(current?.reimbursement_intent==="self_paid"?"self_paid":"pending"))));
  useEffect(()=>{
    if(!needsMeeting||locked||!line)return;
    let active=true;
    setMeetings([]);setMeetingError("");setLoadingMeetings(true);
    apiFetch<{value:number;label:string}[]>(base+id+"/meetings?business_line_id="+line)
      .then(list=>{if(active)setMeetings(list)})
      .catch(e=>{if(active)setMeetingError(errorText(e))})
      .finally(()=>{if(active)setLoadingMeetings(false)});
    return ()=>{active=false};
  },[id,line,needsMeeting,locked]);
  useEffect(()=>{
    setPayers([]);setPayersError("");
    if(!meeting||locked||!target||!line){setPayersLoading(false);return;}
    let active=true;
    setPayersLoading(true);
    apiFetch<{id:number;name:string}[]>(`/api/v1/business-bridge/project/targets/${target}/expense-payers?entity_id=${entityId}&business_line_id=${line}`)
      .then(rows=>{if(active)setPayers(rows)})
      .catch(e=>{if(active)setPayersError(errorText(e))})
      .finally(()=>{if(active)setPayersLoading(false)});
    return ()=>{active=false};
  },[meeting,locked,target,line,entityId]);
  useEffect(()=>{
    if(payerType!=="employee"||payerUserId||payersLoading||payers.length!==1)return;
    setPayerUserId(payers[0].id);
  },[payerType,payerUserId,payers,payersLoading]);
  const [adjustParty,setAdjustParty]=useState(false);
  const normParty=(v?:string|null)=>(v||"").replace(/\s/g,"").toUpperCase();
  const seller=detail?.counterparty_name?.trim()||"";
  const taxKey=normParty(sellerTaxId);
  const suppliers=parties.filter(p=>p.is_active&&p.party_roles.includes("supplier")&&(!p.entity_id||p.entity_id===entityId));
  const taxMatches=taxKey?suppliers.filter(p=>normParty(p.normalized_tax_id||p.tax_id)===taxKey):[];
  const byName=suppliers.filter(p=>seller&&normParty(p.name)===normParty(seller));
  const matches=taxMatches.length?taxMatches:byName.filter(p=>!taxKey||!normParty(p.normalized_tax_id||p.tax_id));
  const matchedId=detail?.party_id??(matches.length===1?matches[0].id:undefined);
  const conflict=!matchedId&&(taxMatches.length>0||byName.length>0);
  useEffect(()=>{
    if(!partyTouched.current)setParty(matchedId);
  },[matchedId,id]);
  useEffect(()=>{
    if(!bankOpen)return;
    let active=true;setBankLoading(true);setBankError("");
    l3Api.bankTransactions({entity_id:entityId,direction:input?"out":"in",keyword:bankQuery||undefined,limit:100})
      .then(rows=>{if(active)setBankRows(rows)}).catch(e=>{if(active)setBankError(errorText(e))})
      .finally(()=>{if(active)setBankLoading(false)});
    return ()=>{active=false};
  },[bankOpen,bankQuery,entityId,input]);
  function reset(){setPreview(undefined);setNotice("");setError("")}
  async function createInvoiceSupplier(){
    if(!detail||locked||creatingParty||!detail.counterparty_name?.trim())return;
    setCreatingParty(true);setError("");
    try{
      const created=await l1Api.createParty({entity_id:entityId,code:"INV-S-"+id,
        name:detail.counterparty_name.trim(),tax_id:sellerTaxId?.trim()||undefined,
        party_roles:["supplier"],default_currency:"CNY"});
      setParties(old=>[...old,created]);setParty(created.id);partyTouched.current=true;edited.current=true;
      return created.id;
    }catch(e){setError(errorText(e))}
    finally{setCreatingParty(false)}
  }
  async function save(next=false){
    if(!detail||busy||(locked&&!ownerOnly)||childBusy||creatingParty||draftMode||receipt)return;
    if(next&&edited.current){setError("供应商和摘要需随凭证草稿保存，请先完成制单或恢复原值");return;}
    if(shares && shares.some(x=>!x.business_line_id||!x.net.trim()||!x.tax.trim())){
      setError("请填写业务、未税金额和税额");return;
    }
    setBusy(true);reset();
    let savedLine=false;
    try{
      if(!locked&&unified&&input&&!shares&&!split&&line&&(meeting?target:account)){
        if(meeting&&(!target||claims.length>1||!account||!selectable.some(a=>a.id===account)))
          throw Error("请选择具体会议和有效的成本或费用明细科目");
        const body:Record<string,unknown>={version:detail.version,business_line_id:line,target_id:meeting?target:undefined,account_id:account};
        if(meeting){
          if(payerType==="employee"&&!payerUserId)throw Error("请选择报销人");
          body.payer_type=payerType;
          body.payer_user_id=payerType==="employee"?payerUserId:null;
          body.reimbursement_intent=payerType==="employee"?reimbursementIntent:"none";
        }
        await apiFetch(base+id+"/assignment",{method:"PUT",body:JSON.stringify(body)});
      }else{
      if(shares||(changed&&line)){
        await apiFetch(base+id+"/allocations",{method:"PUT",body:JSON.stringify({version:detail.version,
          reason:shares?(reason.trim()||(shares.length?"手动拆分业务归属":"手动撤回业务归属")):"发票处理调整业务归属",splits:shares??[{business_line_id:line,net:detail.net,tax:detail.tax}]})});
        savedLine=true;setShares(undefined);setReason("");
      }
      if(accountChanged&&!subjectLocked){
        await apiFetch("/api/v1/treasury/account-selection",{method:"PATCH",body:JSON.stringify({
          kind:"invoice",ids:[id],account_id:account??null})});
      }
      }
      setNotice(ownerOnly?"已保存本系统标记，原凭证未变动":shares?.length===0?"已撤回业务归属":"已保存本次调整，尚未生成凭证");
      setDetail(undefined);setRevision(x=>x+1);onChanged();
      if(next)onNext?.();
    }catch(e){
      setError((savedLine?"归属已保存，科目未保存。请重新核对。":"")+errorText(e));
      if(savedLine){setDetail(undefined);setRevision(x=>x+1);onChanged()}
    }finally{setBusy(false)}
  }
  async function draft(confirm:boolean){
    if(!detail||busy||locked||dirty||hasHistory||pendingChild||taxPending||(confirm&&!preview))return;
    setBusy(true);setError("");
    try{
      const supplierId=party??(!confirm&&seller&&!conflict?await createInvoiceSupplier():undefined);
      if(!supplierId)return;
      const result=await apiFetch<{preview?:Preview;entry?:string}>(base+id+"/draft",{method:"POST",
        body:JSON.stringify({version:detail.version,prepare_purchase:purchase,account_id:account,party_id:supplierId,summary:summary.trim(),
          confirm,preview:confirm?preview:undefined})});
      if(!result.preview&&!result.entry)throw Error("请先核对采购入库与关联凭证");
      if(result.preview){
        if(meeting&&!result.preview.lines.some(l=>l.account_id===account&&Number(l.orig_debit)>0))
          throw Error("分录与会议科目不一致，请刷新核对");
        setPreview(result.preview);
      }
      if(result.entry){edited.current=false;setDetail(undefined);setNotice("已生成凭证草稿 "+result.entry);setPreview(undefined);setRevision(x=>x+1);onChanged()}
    }catch(e){setError(errorText(e));setPreview(undefined)}finally{setBusy(false)}
  }
  const unsaved=!!detail&&(!!draftMode||(ownerOnly&&(!!shares||(line!==undefined&&line!==detail.allocations[0]?.business_line_id)||(archiveEdit&&(account??null)!==(register?.accounting_account_id??null))))||(!locked&&(targetChanged||payerChanged||!!shares||(line!==undefined&&line!==detail.allocations[0]?.business_line_id)||(account??null)!==(register?.accounting_account_id??null)||!!preview||receipt||edited.current)));
  useEffect(()=>{onGuard?.(busy||childBusy||creatingParty,unsaved)},[busy,childBusy,creatingParty,unsaved,onGuard]);
  if(!detail)return <div>{error?<Alert type="error" message={error} action={<Button onClick={()=>{setError("");setRetry(v=>v+1)}}>重试</Button>}/>:"正在读取财务处理信息…"}</div>;
  const cloud=register?.cloud_subject_snapshot;
  const cloudRefs=cloud?.voucher_context??[];
  const changed=line!==undefined&&line!==(detail.allocations.length===1?detail.allocations[0].business_line_id:undefined);
  const accountChanged=!subjectLocked&&(account??null)!==(register?.accounting_account_id??null);
  const hasHistory=!!cloudRefs.length||!!cloud?.group_match;
  const selectedAccount=accounts.find(a=>a.id===account);
  const purchase=input&&selectedLine?.code==="coffee"&&!!selectedAccount&&/^140[1356]/.test(selectedAccount.code);
  const allocation=detail.allocations[0];
  const allowPurchase=purchase&&!shares&&!locked&&!changed&&!accountChanged&&!hasHistory&&!split&&Number(allocation?.coffee_available_amount)>0;
  const dirty=changed||accountChanged||targetChanged||payerChanged||!!shares;
  const taxPending=detail.tax_status==="pending"&&Number(detail.tax)>0;
  const certPeriod=detail.tax_cert_period_ym||register?.tax_cert_period_ym||null;
  const isCrossPeriodCert=Boolean(certPeriod&&detail.issue_date&&certPeriod!==detail.issue_date.slice(0,7));
  const refresh=async()=>{setDraftMode(undefined);setChildBusy(false);edited.current=false;setDetail(undefined);setRevision(x=>x+1);onChanged()};
  const historical=cloud?.subjects??[];
  const actual=register?.booked_account_code?[register.booked_account_code,register.booked_account_name].join(" "):"";
  const linked=register?.journal_entry_id??detail.journal_entry_id;
  const posted=register?.journal_entry_status==="posted";
  const status=linked?(posted?"凭证已过账":register?.journal_entry_status==="reversed"?"已冲销":"已关联凭证"):hasHistory?"历史凭证待核对":detail.tax_status==="void"?"已作废":"未关联凭证";
  const choices=lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name}));
  const selectable=accounts.filter(a=>a.is_active&&!parents.has(a.code)&&(!meeting||["expense","cost"].includes(a.category))&&(input?["expense","asset","cost"]:["revenue"]).includes(a.category)&&!/^100[12]/.test(a.code));
  const suggested=selectable.find(a=>a.code===register?.suggested_account_code);
  const pendingChild=!!draftMode||receipt;
  const changeShare=(index:number,patch:Partial<Share>)=>setShares(rows=>rows?.map((x,i)=>i===index?{...x,...patch}:x));
  const money=(v:string)=>Number(v).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:4});
  const cloudLines=cloud?.linked_voucher_lines?.length?cloud.linked_voucher_lines:historical;
  const diff=cloud?.line_comparison;
  return <div className="finance-form">
    <div className="desk-actions"><strong>{input?"取得发票":"开具发票"}　¥{money(detail.total)}</strong>
      {!unified&&<span>{detail.issue_date}　{detail.invoice_no}</span>}
      {linked&&register?.journal_entry_no&&<span>{detail.journal_entry_id?"关联凭证":"历史匹配凭证"} {register.journal_entry_no}</span>}
      <Tag color={posted?"green":hasHistory?"orange":"blue"}>{status}</Tag>
      {!unified&&register&&onCloud&&<Button size="small" disabled={busy||dirty} onClick={()=>onCloud(register)}>科目依据</Button>}
      {!unified&&linked&&onVoucher&&<Button size="small" onClick={()=>onVoucher(linked,entityId,register?.journal_entry_period_ym)}>查看凭证</Button>}
    </div>
    {unified&&<div className="desk-actions"><Tag color={detail.assignment_status==="assigned"?"green":"orange"}>{detail.assignment_status==="assigned"?"已归属":detail.allocations.length?"部分归属":"待归属"}</Tag>
      {meeting&&!posted&&<Tag color={current?.account_id?"green":"orange"}>{current?.account_id?"会议已认领":"会议待确认"}</Tag>}
      {posted?<Tag color="green">科目见已过账凭证</Tag>:subjectLocked?<Tag>{detail.is_red?"红票科目只读":detail.tax_status==="void"?"作废票科目只读":"科目只读"}</Tag>:<Tag color={!account?"orange":accountChanged?"blue":"green"}>{!account?"科目待选择":accountChanged?"科目待保存":"科目已保存"}</Tag>}
      <Tag color={taxPending?"orange":"green"}>{taxPending?(posted?"抵扣认证待核实":"税务待确认"):detail.tax_status==="void"?"已作废":detail.tax_status==="verified_deductible"?"已确认可抵扣":detail.tax_status==="non_deductible"?"不可抵扣":"无需确认税额"}{input&&certPeriod?(isCrossPeriodCert?` · 跨期 ${certPeriod}`:` · ${certPeriod}`):""}</Tag>
      {!linked&&<Tag>{hasHistory?"历史凭证待核对":"未关联凭证"}</Tag>}</div>}
    {error&&<Alert type="error" message={error} showIcon/>}{notice&&<Alert type="success" message={notice}/>}
    {ownerOnly&&!archiveEdit&&(linked||detail.tax_status==="void")&&<Alert type="info" message="可调整业务归属，原凭证、税务状态和核销金额不变。"/>}
    {detail.archive_readonly&&detail.tax_status!=="void"&&<Alert type="info" message={archiveEdit?"柠檬云历史票 · 可调整业务归属和本系统科目标记，原账不变":"柠檬云历史票 · 只读"}/>}
    {input&&locked&&<div className="desk-field">票面供应商　{detail.counterparty_name||"未提供"}</div>}
    {!!detail.original_lines?.length&&line&&!detail.original_lines.includes(line)&&<Alert type="warning" message={"原蓝票归属"+detail.original_lines.map(id=>lines.find(l=>l.id===id)?.name??id).join("、")+"，红票将按你的选择保存"}/>}
    {detail.is_red&&<Alert type="info" message={detail.original_invoice_no?(detail.original_invoice_id?"已关联原蓝票 ":"原备注指定蓝票，尚未关联 ")+detail.original_invoice_no:
      "待关联原蓝票"+(detail.blue_candidates?.length?" · 同销购方同额候选（待核实） "+detail.blue_candidates.join("、"):" · 暂无同额候选")}
      description={ownerOnly&&!detail.original_invoice_id?"可单独补录业务归属，保存不会改变红冲关系。":undefined}/>}
    <div className="desk-actions desk-section desk-section-business"><strong>业务归属与核算</strong>
      {unified&&(!locked||ownerOnly)&&!shares&&!claims.length&&<Button size="small" disabled={busy||pendingChild} onClick={()=>{
        setReason("");reset();setShares(detail.allocations.length?detail.allocations.map(a=>({business_line_id:a.business_line_id,net:a.net,tax:a.tax})):[{business_line_id:line,net:detail.net,tax:detail.tax}]);
      }}>拆分 / 撤回归属</Button>}
      {allowPurchase&&!pendingChild&&<Button disabled={busy} size="small" onClick={onPurchase??(()=>setReceipt(true))}>匹配 / 新建入库单</Button>}
    </div>
    {posted&&!detail.journal_entry_id&&<Alert type="info" showIcon message="凭证由历史记录匹配展示，已过账只读。"/>}
    {posted&&taxPending&&input&&<Alert type="info" showIcon message="本地尚无抵扣认证记录。凭证已过账不代表已完成抵扣认证，请核对税务依据。"/>}
    {!meeting&&(detail.claimed_project_code||detail.claimed_project_name)&&<div>已关联　{detail.claimed_project_code} {detail.claimed_project_name}</div>}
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
        <Input value={reason} onChange={e=>setReason(e.target.value)} placeholder="分配或撤回原因（选填）"/>
      </div>:<div className="desk-field">所属业务
        {(split||(locked&&!ownerOnly))?<strong>{detail.allocations.map(a=>(lines.find(l=>l.id===a.business_line_id)?.name||a.business_line_code)+(split?" ¥"+money(String(Number(a.net)+Number(a.tax))):"")).join("、")||detail.business_line_name||"未归属"}</strong>:<Select value={line} placeholder={detail.business_line_name||"选择所属业务"} disabled={(locked&&!ownerOnly)||busy||pendingChild||!!claims.length} onChange={v=>{
          setLine(v);setTarget(undefined);reset();
          if(lines.find(x=>x.id===v)?.code==="exhibition"&&selectedAccount?.category==="asset")setAccount(undefined);
        }}
          options={choices}/>}
      </div>}
      <div className="desk-field">税务状态
        <span>{taxPending&&posted?"抵扣认证待核实":({verified_deductible:"已确认可抵扣",non_deductible:"不可抵扣",pending:"待确认",void:"已作废"} as Record<string,string>)[detail.tax_status]||detail.tax_status}
          {input&&certPeriod&&<span>{isCrossPeriodCert?` · 跨期认证 ${certPeriod}`:` · 所属期 ${certPeriod}`}</span>}
          {input&&taxPending&&!locked&&!hasHistory&&!dirty&&detail.allocations.length>0&&!pendingChild&&!busy&&<Button type="link" size="small" onClick={()=>setDraftMode("tax")}>确认税务</Button>}
        </span>
      </div>
      {meeting&&!shares&&<div className="desk-field desk-wide">具体会议
        {claims.length?<strong>{claims.map(c=>[c.code,c.name].filter(Boolean).join(" ")||"已认领").join("、")}</strong>:locked?<span>未认领</span>:
          <Select showSearch optionFilterProp="label" allowClear placeholder="可稍后关联会议，支持编号、名称或地点" loading={loadingMeetings}
            disabled={busy||pendingChild} options={meetings} value={target} onChange={v=>{setTarget(v);reset()}}/>}
        {needsMeeting&&!locked&&!loadingMeetings&&!meetings.length&&<span role="alert">{meetingError||"没有可认领的会议，请核对主体、项目状态和权限"}</span>}
        {current?.account_id&&current.account_id!==register?.accounting_account_id&&!locked&&<span>已带出会议认领科目，保存后同步到发票台账。</span>}
      </div>}
      {meeting&&!shares&&<div className="desk-field desk-wide">付款 / 报销人
        {locked?<span>{current?.payer_type==="employee"?`${current.payer_user_name||"未指定人员"} · ${current.reimbursement_intent==="self_paid"?"个人承担":"待报销"}`:"公司付款"}</span>:<>
          <Select style={{width:220}} value={payerType==="employee"&&payerUserId?`employee:${payerUserId}`:"company"} loading={payersLoading}
            disabled={busy||pendingChild} onChange={v=>{
              if(v==="company"){setPayerType("company");setPayerUserId(undefined)}else{setPayerType("employee");setPayerUserId(Number(String(v).slice("employee:".length)))}
              reset();
            }}
            options={[{value:"company",label:"公司付款（无需个人报销）"},...payers.map(p=>({value:`employee:${p.id}`,label:p.name}))]}/>
          {payerType==="employee"&&<Select style={{width:140}} value={reimbursementIntent} disabled={busy||pendingChild}
            onChange={v=>{setReimbursementIntent(v);reset()}}
            options={[{value:"pending",label:"需要报销"},{value:"self_paid",label:"个人承担"}]}/>}
          {payersError&&<span role="alert">{payersError}</span>}
          {payerType==="employee"&&!payersLoading&&!payers.length&&!payersError&&<span role="alert">暂无可选报销人</span>}
        </>}
      </div>}
      {draftMode==="tax"&&<div className="desk-wide"><InvoiceDraft row={detail} reload={refresh} inline onBusy={setChildBusy} onDismiss={()=>setDraftMode(undefined)}/></div>}
      {!meeting&&register?.project_claims?.length?<div className="desk-wide">已认领项目　{register.project_claims.map(c=>c.name||c.code).join("、")}</div>:null}
      {archiveEdit&&<div className="desk-field">原凭证科目<strong>{actual||Object.entries(register?.booked_subjects??{}).map(([c,n])=>c+" "+n).join("、")||"未关联凭证"}</strong></div>}
      {subjectLocked?<div className="desk-field desk-wide">凭证科目<strong>{actual||Object.entries(register?.booked_subjects??{}).map(([c,n])=>c+" "+n).join("、")||register?.accounting_account_name||(linked?"请核对下方凭证分录":"未关联凭证")}</strong></div>:<div className="desk-field desk-wide">{archiveEdit?"本系统科目标记":"会计科目"}
        {suggested&&!account&&<div>推荐 {suggested.code} {suggested.name} <Button type="link" size="small" disabled={busy||pendingChild} onClick={()=>{setAccount(suggested.id);reset()}}>采纳</Button></div>}
        <Select disabled={busy||pendingChild||claims.length>1} allowClear={!meeting} showSearch optionFilterProp="label" value={account} placeholder="搜索科目编码或名称"
          onChange={v=>{setAccount(v);reset()}} options={selectable.map(a=>({value:a.id,label:a.code+" "+a.name}))}/>
      </div>}
      {input&&!locked&&!hasHistory&&!split&&!shares&&draftMode!=="settle"&&<>
        <div className="desk-field">供应商
          {(!adjustParty&&seller&&!conflict)||detail.party_id?<div>
            <strong>{suppliers.find(p=>p.id===party)?.name||seller}</strong>
            {!detail.party_id&&<Button size="small" type="link" disabled={busy||pendingChild||creatingParty} onClick={()=>setAdjustParty(true)}>调整</Button>}
          </div>:<Select showSearch optionFilterProp="label" value={party} disabled={busy||pendingChild||creatingParty}
            placeholder={conflict?"供应商档案重名或税号冲突，请核对":"选择供应商"} onChange={v=>{partyTouched.current=true;edited.current=true;setParty(v);reset();setAdjustParty(false)}}
            options={suppliers.map(p=>({value:p.id,label:p.name+(p.tax_id?" · "+p.tax_id:"")}))}/>}
          {!party&&seller&&!conflict&&<small>将按票面建档，无需另选供应商</small>}
        </div>
        <div className="desk-field">制单摘要
          <AutoComplete disabled={busy||pendingChild} value={summary} placeholder="选择或输入摘要" onChange={v=>{edited.current=true;setSummary(v.slice(0,255));reset()}} options={[...new Set(suggestions)].map(value=>({value}))}/>
        </div>
      </>}
    </div>
    {(dirty||busy||(edited.current&&!preview))&&<div className="desk-actions desk-section desk-save">
      {edited.current&&!preview&&<small className="muted">供应商和摘要随应付草稿保存</small>}
      {busy&&<span>正在处理…</span>}
      {dirty&&<Button type="primary" disabled={!locked&&meeting&&!shares&&!!target&&!account} loading={busy} onClick={()=>void save()}>{archiveEdit?"保存归属 / 科目标记":ownerOnly?"保存业务归属":meeting&&target&&!shares?"保存业务、会议和科目":!account?"保存归属":"保存归属 / 科目"}</Button>}
      {dirty&&onNext&&<Button disabled={busy||!!draftMode||receipt||!!edited.current||(!locked&&meeting&&!shares&&!!target&&!account)} onClick={()=>void save(true)}>保存并下一张</Button>}
    </div>}
    <div className="desk-actions desk-section desk-section-funds"><strong>资金与往来</strong>
      <span>账务关联 {register?.currency_code} {money(register?.linked_subledger_total||"0")}（非实付金额）</span>
      {input&&posted&&detail.voucher_ap_enabled&&!pendingChild&&<Button size="small" disabled={busy} onClick={()=>setDraftMode("payable")}>查看应付与匹配付款</Button>}
      {unified?<Button size="small" onClick={()=>setBankOpen(v=>!v)}>{bankOpen?"收起银行流水":"查看银行流水"}</Button>:onBank&&<Button size="small" disabled={busy||childBusy} onClick={onBank}>联查银行流水</Button>}
    </div>
    {unified&&bankOpen&&<div className="desk-history"><Input.Search placeholder="搜索对方名称或摘要" value={bankKeyword} onChange={e=>setBankKeyword(e.target.value)} onSearch={setBankQuery} allowClear/>
      {bankError&&<Alert type="error" message={bankError}/>}
      <Table size="small" rowKey="id" loading={bankLoading} dataSource={bankRows} pagination={{pageSize:5}} scroll={{x:580}} columns={[
        {title:"日期",dataIndex:"tx_date"},{title:"对方",dataIndex:"counterparty_raw",ellipsis:true},{title:"摘要",dataIndex:"raw_summary",ellipsis:true},
        {title:"金额",dataIndex:"amount",align:"right"},{title:"处理状态",dataIndex:"claim_status"}]}/>
      <small>最多显示 100 条查询结果。付款匹配请使用“付款 / 垫付 / 按明细制单”或“查看应付与匹配付款”。</small>
    </div>}
    {draftMode==="payable"&&<InvoiceDraft row={detail} reload={refresh} inline onBusy={setChildBusy} onDismiss={()=>setDraftMode(undefined)}/>}
    <div className="desk-actions desk-section desk-section-journal"><strong>记账凭证</strong>
      {cloudRefs.map(v=><Tag key={v.period+v.number}>柠檬云 {v.period} · {v.number}</Tag>)}
      {cloud?.group_match&&<span>汇总凭证 {cloud.group_match.voucher_no} · {cloud.group_match.count} 张合计 ¥{cloud.group_match.gross}</span>}
      {input&&!locked&&!hasHistory&&!pendingChild&&!preview&&
        (dirty||!detail.allocations.length||taxPending)&&<span className="muted">{dirty?"保存归属和科目后可继续制单":!detail.allocations.length?"请先分配业务归属":"税务状态确认后可制单"}</span>}
      {meeting&&!locked&&!hasHistory&&!dirty&&(!current?.account_id||!target)&&<span>已归属会务，制单前再关联具体会议和科目</span>}
      {input&&!locked&&!hasHistory&&!dirty&&!taxPending&&(!meeting||!!current?.account_id)&&detail.allocations.length>0&&!busy&&!preview&&!pendingChild&&<>
        {detail.voucher_batch_enabled&&<Button onClick={()=>setDraftMode("settle")}>付款 / 垫付 / 按明细制单</Button>}
        {!split&&((!party&&(!seller||conflict))||!summary.trim()||!account)&&<span className="muted">请补全{[!account&&"科目",!party&&(!seller||conflict)&&"供应商",!summary.trim()&&"摘要"].filter(Boolean).join("、")}</span>}
        {!split&&<Button type="primary" disabled={!account||(!party&&(!seller||conflict))||!line||!summary.trim()} onClick={()=>void draft(false)}>{!party&&seller&&!conflict?"按票面建档并预览应付凭证":"预览应付凭证"}</Button>}
      </>}
      {!input&&!locked&&!hasHistory&&<span className="muted">销项凭证由月度做账统一生成</span>}
      {locked&&!ownerOnly&&!linked&&<span className="muted">当前发票只读或需复核</span>}
    </div>
    {draftMode==="settle"&&<BatchDraft inline onBusy={setChildBusy} onDismiss={()=>setDraftMode(undefined)} single={{account,party}} rows={[detail]} reload={refresh}/>}
    {linked&&unified&&<JournalVoucherPreviewModal embedded entryId={linked} entityId={entityId} period={register?.journal_entry_period_ym}/>}
    {!linked&&hasHistory&&<Alert type="info" message="已匹配历史凭证，请先核对，避免重复制单。"/>}
    {unified&&cloudLines.length>0&&<details><summary>柠檬云凭证依据</summary>
      <Table size="small" pagination={false} rowKey={(_,i)=>String(i)} dataSource={cloudLines} columns={[
        {title:"科目",render:(_,r)=>r.subject_name?.startsWith(r.subject_code+" ")?r.subject_name:r.subject_code+" "+r.subject_name},{title:"借方",dataIndex:"debit",align:"right"},{title:"贷方",dataIndex:"credit",align:"right"}]}/>
    </details>}
    {!!cloud?.memo_vouchers?.length&&<div>候选凭证（待核对）　{cloud.memo_vouchers.map(v=>v.period+" · "+v.number).join("、")}</div>}
    {diff&&!!(diff.cloud_only.length||diff.local_only.length)&&<Alert type="warning" message="柠檬云与本地明细存在差异" description={[...diff.cloud_only.map(v=>({...v,source:"柠檬云"})),...diff.local_only.map(v=>({...v,source:"本地"}))].map((v,i)=><div key={i}>{v.source} · {v.name} · {v.net} + 税 {v.tax} · 税率 {v.rate==="None"?"未标明":Number((Number(v.rate)*100).toFixed(4))+"%"}</div>)}/>}
    {unified&&register&&<details open><summary>台账明细 · {register.lines.length} 行</summary>
      <p>{register.counterparty_name}　{register.remark}</p>
      <Table size="small" rowKey="id" pagination={false} dataSource={register.lines} columns={[
        {title:"商品或服务",dataIndex:"item_name"},{title:"未税",dataIndex:"amount_excl_tax"},{title:"税额",dataIndex:"tax_amount"},{title:"价税合计",dataIndex:"total_amount"}]}/>
    </details>}
    {preview&&<><div>{current&&<strong>{current.code} {current.name} · </strong>}{preview.entry_date} · {preview.description}</div>
      <Table size="small" pagination={false} rowKey={(_,i)=>String(i)} dataSource={preview.lines} columns={[
        {title:"科目",render:(_,r)=>{const a=accounts.find(x=>x.id===r.account_id);return a?a.code+" "+a.name:r.account_id}},
        {title:"借方",dataIndex:"orig_debit"},{title:"贷方",dataIndex:"orig_credit"}]}/>
      <Button type="primary" loading={busy} onClick={()=>void draft(true)}>确认生成草稿</Button></>}
  </div>;
}
