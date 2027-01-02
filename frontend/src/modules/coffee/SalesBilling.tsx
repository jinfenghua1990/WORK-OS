import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Input, Modal, Radio, Select, Space, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { mergeSelectedOrderIds, parsePastedOrderNumbers } from "./salesBillingPaste";
import { formatCents, sumCents } from "../../shared/utils/money";

type MatchSkipped = { input_no:string; code:string; reason:string; order_id?:number; erp_no?:string };
type MatchResult = {
  matched_ids:number[]; matched_count:number; matched_amount:string;
  duplicate_input_count:number; skipped:MatchSkipped[];
};
type MatchSummary = {
  matchedCount:number; addedCount:number; totalSelected:number; matchedAmount:string;
  duplicateCount:number; skippedHeaders:number; skipped:MatchSkipped[];
};

function MatchSummaryAlert({summary,onClose}:{summary:MatchSummary;onClose:()=>void}) {
  const type = summary.skipped.length === 0 ? "success" : summary.matchedCount === 0 ? "error" : "warning";
  const head = summary.matchedCount === 0
    ? `未匹配到可开票订单，跳过 ${summary.skipped.length} 项`
    : `已匹配 ${summary.matchedCount} 单 · 新增选中 ${summary.addedCount} 单 · 当前共选 ${summary.totalSelected} 单 · 匹配金额 ¥${summary.matchedAmount}`;
  const extra = [
    summary.skipped.length ? `跳过 ${summary.skipped.length} 项` : "",
    summary.duplicateCount ? `重复 ${summary.duplicateCount} 个` : "",
    summary.skippedHeaders ? `忽略表头 ${summary.skippedHeaders} 行` : "",
  ].filter(Boolean).join(" · ");
  return <Alert type={type} showIcon closable onClose={onClose}
    message={head + (extra ? `（${extra}）` : "")}
    description={summary.skipped.length ? (
      <div style={{maxHeight:140,overflow:"auto",fontSize:"var(--wos-size-body)"}}>
        {summary.skipped.map((s,i)=><div key={i}>{s.input_no}：{s.reason}</div>)}
      </div>
    ) : undefined}/>;
}

type Part = {
  platform:string; channel:string; ids:number[]; amount:string; used:number; remark:string;
  items:{sku:string;name:string;amount:string}[];
  orders:{erp:string; no:string; amount:string; id:number}[];
};
type Batch = {buyer:string; taxId:string; note:string; parts:Part[]; token:string};
type Link = {state:string; code?:string; buyer:string; invoice_id?:string};
type Customer = {customerName?:string;name?:string;taxNo?:string;uscic?:string};
const key=(user:string,entityId=1)=>"coffee.billing."+entityId+"."+user;
export function readBatch(user:string,entityId=1):Batch|undefined {
  try {return JSON.parse(sessionStorage.getItem(key(user,entityId)) || "null") || undefined;} catch {return undefined;}
}
export function batchItem(user:string,entityId=1) {
  const batch=readBatch(user,entityId);
  const qs=new URLSearchParams(window.location.search);
  const index=Number(qs.get("part"));
  if(!batch || batch.token!==qs.get("salesBatch") || !batch.parts[index])return;
  return {...batch,part:batch.parts[index],index};
}
export function useBillingLinksState(ids:string,refresh=0,entityId=1) {
  const [links,setLinks]=useState<Record<number,Link>>({});
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>{
    const controller=new AbortController();
    if(!ids){
      setLinks({});
      setLoading(false);
      setError("");
      return ()=>controller.abort();
    }
    setLoading(true);
    setError("");
    void apiFetch<Record<number,Link>>("/api/v1/coffee/sales-orders/invoice-links",{
      method:"POST",signal:controller.signal,body:JSON.stringify({entity_id:entityId,ids:ids.split(",").map(Number)})
    }).then(res=>{
      if(!controller.signal.aborted){
        setLinks(res);
        setLoading(false);
      }
    }).catch(e=>{
      if(!controller.signal.aborted){
        setError(e instanceof Error?e.message:"无法核验订单已开票状态，已暂停开票入口");
        setLoading(false);
      }
    });
    return ()=>controller.abort();
  },[ids,refresh,entityId]);
  return {links,loading,error};
}
export function useBillingLinks(ids:string,refresh=0,entityId=1) {
  return useBillingLinksState(ids,refresh,entityId).links;
}
export function linkText(link?:Link){
  if(!link)return "—";
  return link.state==="issued"?"已开票 "+(link.code||link.invoice_id):link.state==="failed"?"开票失败":"开票待核对";
}

export function SalesBilling({user,entityId=1,ids,setIds,navigate,all,selecting,setSelecting,openRequest}:{
  user:string;entityId?:number;ids:number[];setIds:(v:number[])=>void;navigate:(url:string)=>void;
  all:()=>Promise<number[]>;selecting:boolean;setSelecting:(v:boolean)=>void;openRequest?:number;
}){
  const [saved,setSaved]=useState(()=>readBatch(user,entityId));
  const [open,setOpen]=useState(!!saved && new URLSearchParams(location.search).has("billing"));
  const [buyer,setBuyer]=useState(saved?.buyer||"");
  const [tax,setTax]=useState(saved?.taxId||"");
  const [customers,setCustomers]=useState<Customer[]>([]);
  const [numbers,setNumbers]=useState("");
  const [note,setNote]=useState(saved?.note||"");
  const [separate,setSeparate]=useState(false);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [refresh,setRefresh]=useState(0);
  const [matchSummary,setMatchSummary]=useState<MatchSummary>();
  const pasteRef=useRef<HTMLTextAreaElement|null>(null);
  const parsed=useMemo(()=>parsePastedOrderNumbers(numbers),[numbers]);
  const {links,loading:linksLoading,error:linksError}=useBillingLinksState(open && saved?saved.parts.flatMap(p=>p.ids).join(","):"",refresh,entityId);
  useEffect(()=>{
    if(!openRequest)return;
    setOpen(true);
    if(ids.length===0)setTimeout(()=>pasteRef.current?.focus(),0);
  },[openRequest]);
  async function run(fn:()=>Promise<void>){
    setBusy(true);setError("");
    try{await fn()}catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  async function matchNumbers(){
    if(!parsed.numbers.length)return;
    await run(async()=>{
      const res=await apiFetch<MatchResult>("/api/v1/coffee/sales-orders/invoice-match",{
        method:"POST",body:JSON.stringify({entity_id:entityId,numbers:parsed.numbers})
      });
      const merged=mergeSelectedOrderIds(ids,res.matched_ids);
      setIds(merged.nextIds);
      if(res.matched_count>0)setSelecting(true);
      setMatchSummary({
        matchedCount:res.matched_count,addedCount:merged.addedCount,totalSelected:merged.nextIds.length,
        matchedAmount:res.matched_amount,
        duplicateCount:res.duplicate_input_count+parsed.duplicateCount,
        skippedHeaders:parsed.skippedHeaders,skipped:res.skipped,
      });
      if(res.matched_count>0)setNumbers("");
    });
  }
  async function generate(){
    if(!buyer.trim())throw Error("请填写统一购方抬头");
    const nos=parsed.numbers;
    if(!nos.length&&!ids.length)throw Error("请勾选销售单或粘贴订单号");
    const parts=await apiFetch<Part[]>("/api/v1/coffee/sales-orders/invoice-plan",{
      method:"POST",body:JSON.stringify({entity_id:entityId,ids,numbers:nos,extra:note.trim(),separate})
    });
    const batch={parts,buyer:buyer.trim(),taxId:tax.trim(),note:note.trim(),token:crypto.randomUUID()};
    sessionStorage.setItem(key(user,entityId),JSON.stringify(batch));
    setSaved(batch);setIds(parts.flatMap(p=>p.ids));setNumbers("");
  }
  const count=saved?.parts.reduce((n,p)=>n+p.ids.length,0);
  const totalCents=sumCents((saved?.parts??[]).map(p=>p.amount));
  return <>
    <Button type="primary" onClick={()=>setOpen(true)}>批量开票{selecting?" ("+ids.length+")":saved?" · 继续":""}</Button>
    {selecting&&<Button onClick={()=>{setIds([]);setSelecting(false)}}>退出开票勾选</Button>}
    <Modal title="销售单批量开票" open={open} width={840} onCancel={()=>setOpen(false)} footer={null} closable={!busy} maskClosable={!busy}>
      <Space direction="vertical" style={{width:"100%"}} size="middle">
        <Alert type="info" showIcon message="按平台和销售渠道分别开票，每张备注最多 200 字节。请确认所选订单属于同一购方。" />
        {error&&<Alert type="error" message={error}/>}
        {linksError&&<Alert type="error" showIcon message={`开票状态核验失败：${linksError}`} action={<Button size="small" onClick={()=>setRefresh(n=>n+1)}>重试核验</Button>}/>}
        {saved?<>
          <strong>{saved.buyer}　{saved.taxId}　{count} 单 · {saved.parts.length} 张 · ¥{formatCents(totalCents, { grouped: false })}</strong>
          <div style={{maxHeight:"50vh",overflow:"auto"}}>
            {saved.parts.map((p,i)=>{
              const linked=p.ids.map(id=>links[id]).find(l=>l && l.state!=="failed");
              return <div key={i} style={{padding:"12px 0",borderTop:"1px solid #ddd"}}>
                <Space wrap><Tag color="blue">第 {i+1} 张 · {p.platform}</Tag>{p.channel}　{p.ids.length} 单　<b>¥{p.amount}</b>
                <span>备注 {p.used}/200，剩余 {200-p.used}</span>
                <Button loading={linksLoading} disabled={!!linked || linksLoading || !!linksError} onClick={()=>navigate("/lemon/invoice/issue?salesBatch="+saved.token+"&part="+i)}>{linked?linkText(linked):linksError?"待重新核验":"核对并开票"}</Button></Space>
                {linked?.state==="pending" && linked.invoice_id && <Button loading={busy} size="small" onClick={()=>run(async()=>{
                  const r=await apiFetch<{ok:boolean;message?:string}>(`/api/v1/tax-integration/cloud-invoice/issue-result?entity_id=${entityId}&invoice_id=`+encodeURIComponent(linked.invoice_id||""));
                  if(!r.ok)throw Error(r.message||"暂时无法获取开票结果");
                  setRefresh(n=>n+1)
                })}>查询开票结果</Button>}
                <div style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere",margin:"6px 0"}}>{p.remark}</div>
                <details><summary>查看 ERP 单号、网店订单号和金额</summary>
                  {p.orders.map(o=><div key={o.id}>{o.erp}　{o.no}　¥{o.amount}</div>)}
                </details>
              </div>
            })}
          </div>
          <Space><Button onClick={()=>{
            setIds(saved.parts.flatMap(p=>p.ids).filter(id=>!links[id]||links[id].state==="failed"));
            setSelecting(true);sessionStorage.removeItem(key(user,entityId));setSaved(undefined)
          }}>调整未开票订单及备注</Button>
          <Button onClick={()=>{sessionStorage.removeItem(key(user,entityId));setSaved(undefined);setIds([]);setSelecting(false);setBuyer("");setTax("");setNote("")}}>清空本页方案</Button></Space>
          <small>方案暂存在当前浏览器标签页。清空方案不撤销已提交的发票。</small>
        </>:<>
          <Space wrap>
            <Button onClick={()=>{setSelecting(true);setOpen(false)}}>返回列表跨页勾选（已选 {ids.length} 单）</Button>
            <Button loading={busy} onClick={()=>run(async()=>{setIds(await all());setSelecting(true)})}>选择全部筛选结果</Button>
            <Button onClick={()=>{setIds([]);setMatchSummary(undefined)}}>清空勾选</Button>
          </Space>
          <Input.TextArea ref={pasteRef} rows={4} value={numbers} onChange={e=>setNumbers(e.target.value)} placeholder="可追加粘贴网店订单号或 ERP 单号，支持 Excel 多列粘贴（自动取首列订单号）并忽略表头，重复订单自动去重"/>
          <Space wrap>
            <Button disabled={!parsed.numbers.length||busy} loading={busy} onClick={matchNumbers}>
              匹配并选中订单{parsed.numbers.length?` (${parsed.numbers.length})`:""}
            </Button>
            {parsed.skippedHeaders>0&&<span style={{color:"var(--text-muted)"}}>已忽略表头 {parsed.skippedHeaders} 行</span>}
            {parsed.duplicateCount>0&&<span style={{color:"var(--text-muted)"}}>已去重 {parsed.duplicateCount} 个</span>}
          </Space>
          {matchSummary&&<MatchSummaryAlert summary={matchSummary} onClose={()=>setMatchSummary(undefined)}/>}
          <Space wrap>
            <Input style={{width:280}} value={buyer} maxLength={150} placeholder="统一购方抬头" onChange={e=>{setBuyer(e.target.value);setTax("");setCustomers([])}}/>
            <Button disabled={!buyer.trim()} loading={busy} onClick={()=>run(async()=>{
              const r=await apiFetch<{items:Customer[]}>(`/api/v1/tax-integration/cloud-invoice/customers?entity_id=${entityId}&keyword=`+encodeURIComponent(buyer.trim()));
              if(!r.items.length)throw Error("未找到客户，可手动填写抬头及税号");
              setCustomers(r.items)
            })}>查询客户</Button>
            <Input value={tax} maxLength={32} placeholder="购方税号" onChange={e=>setTax(e.target.value)}/>
          </Space>
          {!!customers.length&&<Select style={{width:"100%"}} placeholder="选择客户档案" options={customers.map((c,i)=>({value:i,label:[c.customerName||c.name,c.taxNo||c.uscic].join("　")}))} onChange={i=>{const c=customers[i];setBuyer(c.customerName||c.name||"");setTax(c.taxNo||c.uscic||"");setCustomers([])}}/>}
          <Input value={note} maxLength={200} onChange={e=>setNote(e.target.value)} placeholder="可选，每张票的补充备注" suffix={new TextEncoder().encode(note.trim()).length+"/200 字节"}/>
          <Radio.Group value={separate} onChange={e=>setSeparate(e.target.value)} options={[{value:false,label:"同渠道合并，超长自动拆分"},{value:true,label:"一单一票"}]}/>
          <Button type="primary" loading={busy} onClick={()=>run(generate)}>生成拆票预览</Button>
        </>}
      </Space>
    </Modal>
  </>
}

export function SalesBillingBatchBar({entityId=1,ids,setIds,setBillingMode,onOpenBilling}:{
  entityId?:number;ids:number[];setIds:(v:number[])=>void;setBillingMode:(v:boolean)=>void;onOpenBilling:()=>void;
}){
  const [pasteOpen,setPasteOpen]=useState(false);
  const [numbers,setNumbers]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [summary,setSummary]=useState<MatchSummary>();
  const parsed=useMemo(()=>parsePastedOrderNumbers(numbers),[numbers]);
  async function match(){
    if(!parsed.numbers.length)return;
    setBusy(true);setError("");
    try{
      const res=await apiFetch<MatchResult>("/api/v1/coffee/sales-orders/invoice-match",{
        method:"POST",body:JSON.stringify({entity_id:entityId,numbers:parsed.numbers})
      });
      const merged=mergeSelectedOrderIds(ids,res.matched_ids);
      setIds(merged.nextIds);
      setSummary({
        matchedCount:res.matched_count,addedCount:merged.addedCount,totalSelected:merged.nextIds.length,
        matchedAmount:res.matched_amount,
        duplicateCount:res.duplicate_input_count+parsed.duplicateCount,
        skippedHeaders:parsed.skippedHeaders,skipped:res.skipped,
      });
      if(res.matched_count>0)setNumbers("");
    }catch(e){setError(e instanceof Error?e.message:String(e))}
    finally{setBusy(false)}
  }
  return <div style={{
    padding:"6px 14px",background:"#eff6ff",borderBottom:"1px solid var(--border-hairline)",
    fontSize:"var(--wos-size-body)",display:"flex",flexDirection:"column",gap:8,
  }}>
    <div style={{display:"flex",alignItems:"center",justifyContent:"space-between",gap:12,flexWrap:"wrap"}}>
      <div style={{display:"flex",alignItems:"center",gap:12,flexWrap:"wrap"}}>
        <span>批量开票已选 <b>{ids.length}</b> 单</span>
        <Button size="small" type="link" style={{padding:0}} onClick={()=>setPasteOpen(v=>!v)}>
          {pasteOpen?"收起粘贴单号":"粘贴单号选中"}
        </Button>
        {ids.length>0&&<Button size="small" type="link" style={{padding:0}} onClick={()=>{setIds([]);setSummary(undefined)}}>清空勾选</Button>}
      </div>
      <Space wrap>
        <Button type="primary" size="small" onClick={onOpenBilling}>去生成开票预览 ({ids.length} 单)</Button>
        <Button size="small" onClick={()=>{setIds([]);setBillingMode(false)}}>退出开票勾选</Button>
      </Space>
    </div>
    {pasteOpen&&<>
      <Input.TextArea rows={3} value={numbers} onChange={e=>setNumbers(e.target.value)}
        placeholder="粘贴网店订单号或 ERP 单号，支持 Excel 多列粘贴（自动取首列）并忽略表头，换行/空格/逗号分隔"/>
      <Space wrap>
        <Button size="small" type="primary" disabled={!parsed.numbers.length||busy} loading={busy} onClick={match}>
          匹配并选中{parsed.numbers.length?` (${parsed.numbers.length})`:""}
        </Button>
        {parsed.skippedHeaders>0&&<span style={{color:"var(--text-muted)"}}>已忽略表头 {parsed.skippedHeaders} 行</span>}
        {parsed.duplicateCount>0&&<span style={{color:"var(--text-muted)"}}>已去重 {parsed.duplicateCount} 个</span>}
      </Space>
    </>}
    {error&&<Alert type="error" showIcon closable message={error} onClose={()=>setError("")}/>}
    {summary&&<MatchSummaryAlert summary={summary} onClose={()=>setSummary(undefined)}/>}
  </div>;
}

export function InvoiceOrders({entity,code}:{entity:number;code:string}){
  const [orders,setOrders]=useState<{erp:string;no:string;amount:string}[]>([]);
  const [open,setOpen]=useState(false);
  const [error,setError]=useState("");
  return <>
    <Button size="small" onClick={async()=>{
      try{
        const rows=await apiFetch<typeof orders>("/api/v1/coffee/sales-orders/by-invoice?entity_id="+entity+"&code="+encodeURIComponent(code));
        setOrders(rows);setError("");
      }catch{setError("查询失败，请重试")}
      setOpen(true)
    }}>关联销售单</Button>
    <Modal title={"批量开票关联销售单 · "+code} open={open} footer={null} onCancel={()=>setOpen(false)}>
      {error || (orders.length?orders.map(o=><p key={o.erp}>ERP {o.erp}　网店 {o.no}　¥{Number(o.amount).toFixed(2)}</p>):"无批量开票关联记录")}
    </Modal>
  </>
}
