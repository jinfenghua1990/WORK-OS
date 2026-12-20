import { useEffect, useState, type FormEvent } from "react";
import { apiFetch } from "../../shared/api/client";

type Link = {id:number; invoice_id:number; cohort_id:number; reconciliation_id:number; sales_reference:string; amount:string};
export function TaxSupplementPanel({entityId, onNotify}: {entityId?:number; onNotify:(s:string)=>void}) {
  const [links,setLinks]=useState<Link[]>([]);
  const [form,setForm]=useState({invoice_id:"",cohort_id:"",reconciliation_id:"",sales_reference:"",sales_order_id:"",amount:""});
  const [busy,setBusy]=useState(false);
  useEffect(()=>{
    let active=true;
    if (!entityId) {setLinks([]); return;}
    apiFetch<Link[]>("/api/v1/treasury/tax-supplement-links?entity_id="+entityId)
      .then(r=>{if(active)setLinks(r);}).catch(e=>{if(active)onNotify(String(e));});
    return ()=>{active=false;};
  },[entityId,onNotify]);
  async function submit(e:FormEvent) {
    e.preventDefault();
    if (!entityId) return;
    setBusy(true);
    try {
      await apiFetch("/api/v1/treasury/tax-supplement-links",{method:"POST",body:JSON.stringify({
        invoice_id:Number(form.invoice_id),cohort_id:Number(form.cohort_id),
        reconciliation_id:Number(form.reconciliation_id),sales_reference:form.sales_reference,
        sales_order_id:form.sales_order_id?Number(form.sales_order_id):null,amount:form.amount
      })});
      setLinks(await apiFetch<Link[]>("/api/v1/treasury/tax-supplement-links?entity_id="+entityId));
      setForm({invoice_id:"",cohort_id:"",reconciliation_id:"",sales_reference:"",sales_order_id:"",amount:""});
      onNotify("补票关联已保存");
    } catch(e) {onNotify(String(e));} finally {setBusy(false);}
  }
  return <details className="card" style={{padding:16,marginBottom:16}}>
    <summary>补开发票关联明细</summary>
    <p>填写已确认冲减的申报批次、原未开票批次及销项发票 ID。金额为不含税金额。</p>
    <form onSubmit={submit} style={{display:"flex",gap:8,flexWrap:"wrap"}}>
      {([["invoice_id","销项发票 ID"],["cohort_id","原未开票批次 ID"],["reconciliation_id","冲减申报期 ID"],
        ["sales_order_id","咖啡销售单 ID（选填）"],["sales_reference","原销售单号"],["amount","补票未税金额"]] as const).map(([key,label])=>
        <label key={key}>{label}<input className="input" value={form[key]} required={key!=="sales_order_id" && key!=="sales_reference"}
          onChange={e=>setForm({...form,[key]:e.target.value})}/></label>)}
      <button className="btn btn-primary" disabled={busy||!entityId}>保存关联</button>
    </form>
    <table><thead><tr><th>发票</th><th>销售单</th><th>原批次</th><th>申报期</th><th>未税金额</th></tr></thead>
      <tbody>{links.map(l=><tr key={l.id}><td>{l.invoice_id}</td><td>{l.sales_reference}</td><td>{l.cohort_id}</td>
        <td>{l.reconciliation_id}</td><td>{l.amount}</td></tr>)}</tbody></table>
  </details>;
}
