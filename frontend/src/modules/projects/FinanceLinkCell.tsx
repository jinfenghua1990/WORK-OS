import { Alert, Button, Input, Modal, Radio, Space, Table, Tag } from "antd";
import { useState } from "react";
import { detailRow, projectBase, ScopedBankPreview } from "./DetailPreviews";
import { apiFetch } from "../../shared/api/client";

const base="/api/v1/projects/exhibitions/finance-links";
export type FinanceKind="funding"|"payment"|"expense"|"payout";
type Account={code:string;name:string};
type Link={counterparty?:string;id:number;source_id:number;state:string;reference?:string;date?:string;amount:string;currency?:string;accounts?:Account[];invoice_no?:string;employee_name?:string;inherited_payment?:boolean;bank_tx_id?:number;bank_reference?:string;bank_batch?:boolean};
type Candidate={id:number;reference:string;date:string;amount:string;currency:string;counterparty:string;accounts?:Account[];invoice_no?:string;state?:string};
const label:Record<string,string>={verified:"银行已核对",partial_payment:"部分付款",unmatched:"待财务核对",not_requested:"无需报销",awaiting_submission:"待提交财务",needs_review:"需复核",invalid:"来源失效，待复核",pending_approval:"报销待审核",awaiting_payment:"已过账待支付",partial_settlement:"整单部分核销",reimbursed:"已核销报销",self_paid:"个人承担、不报销"};
const color=(state:string)=>["verified","reimbursed"].includes(state)?"green":state==="invalid"?"red":["not_requested","self_paid"].includes(state)?"default":"orange";
const accounts=(items?:Account[])=>items?.map(a=>a.code+" "+a.name).join(" / ")||"—";
export function FinanceLinkCell({kind,id,links,state,canWrite,onUpdated,bankExpense=false,canMatch=true,splitId}:{kind:FinanceKind;id:number;links:Link[];state:string;canWrite:boolean;onUpdated:()=>void;bankExpense?:boolean;canMatch?:boolean;splitId?:number}){
  const expenseAdvance=kind==="expense"&&!bankExpense;
  const [open,setOpen]=useState(false);
  const [bank,setBank]=useState<number|null>(null);
  const [release,setRelease]=useState<Link|null>(null);
  const [rows,setRows]=useState<Candidate[]>([]);
  const [next,setNext]=useState<number|null>(null);
  const [cursor,setCursor]=useState(0);
  const [selected,setSelected]=useState<number>();
  const [reason,setReason]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  async function load(after=0){
    setBusy(true);setError("");setRows([]);setSelected(undefined);setCursor(after);
    try{
      const result=await apiFetch<{items:Candidate[];next_after_id:number|null}>(base+"/candidates?kind="+kind+"&target_id="+id+"&after_id="+after+(splitId?"&split_id="+splitId:""));
      setRows(result.items);setNext(result.next_after_id);
    }catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  async function save(){
    if(!reason.trim()||(!release&&!selected))return;
    setBusy(true);setError("");
    try{
      await apiFetch(release?base+"/"+release.id+"/release":base,{method:"POST",body:JSON.stringify(release?{reason:reason.trim()}:{kind,target_id:id,source_id:selected,split_id:splitId,reason:reason.trim()})});
      setOpen(false);setRelease(null);onUpdated();
    }catch(e){setError(e instanceof Error?e.message:String(e))}finally{setBusy(false)}
  }
  return <>
    <Space direction="vertical" size={2}>
      <Tag color={color(state)}>{label[state]??state}</Tag>
      {kind==="expense"&&bankExpense?<Table<Link> size="small" rowKey="id" pagination={false} dataSource={links} locale={{emptyText:"尚未匹配银行付款"}} onRow={l=>l.bank_tx_id&&(l.state==="verified"||!l.inherited_payment)?detailRow(()=>setBank(l.bank_tx_id!)):{}}
        columns={[{title:"付款日期",dataIndex:"date"},{title:"银行流水",dataIndex:"reference"},{title:"往来方",dataIndex:"counterparty"},{title:"付款金额",render:(_,l)=>l.amount+" "+(l.currency??"")},{title:"核对状态",render:(_,l)=><><Tag color={color(l.state)}>{label[l.state]??l.state}</Tag>{l.inherited_payment&&<Tag>复用项目付款</Tag>}</>},{title:"操作",render:(_,l)=><Space>{l.bank_tx_id&&(l.state==="verified"||!l.inherited_payment)&&<Button type="link" size="small" onClick={()=>setBank(l.bank_tx_id!)}>预览</Button>}{canWrite&&!l.inherited_payment&&<Button type="link" size="small" onClick={()=>{setRelease(l);setReason("");setError("");setOpen(true)}}>解除关联</Button>}</Space>}]}/>:links.map(l=><div key={l.id} {...(l.bank_tx_id&&(["verified","reimbursed"].includes(l.state)||!l.inherited_payment)?detailRow(()=>setBank(l.bank_tx_id!)):{})}>
        <span>{l.reference??"来源 #"+l.source_id} · {l.amount} {l.currency}</span>
        <Tag color={color(l.state)}>{label[l.state]??l.state}</Tag>
        {l.accounts?.length?<div>{accounts(l.accounts)}</div>:null}
        {l.invoice_no&&<div>取得发票 {l.invoice_no} · {l.employee_name}</div>}
        {l.bank_reference&&<div>付款流水 {l.bank_reference}</div>}{l.bank_batch&&<Tag>批量或分次报销</Tag>}{l.inherited_payment&&<Tag>复用项目付款</Tag>}
        {l.bank_tx_id&&(["verified","reimbursed"].includes(l.state)||!l.inherited_payment)&&<Button type="link" size="small" onClick={()=>setBank(l.bank_tx_id!)}>查看流水</Button>}
      {canWrite&&!l.inherited_payment&&<Button type="link" size="small" onClick={()=>{setRelease(l);setReason("");setError("");setOpen(true)}}>解除关联</Button>}
      </div>)}
      {canWrite&&canMatch&&(kind==="funding"||kind==="expense"&&bankExpense||!links.length)&&<Button size="small" onClick={()=>{setRelease(null);setReason("");setOpen(true);void load()}}>匹配{expenseAdvance?"财务报销明细":"银行流水"}</Button>}
    </Space>
    {bank!==null&&<ScopedBankPreview path={projectBase+"/details/"+kind+"/"+id+"/bank-preview/"+bank} close={()=>setBank(null)}/>}
    <Modal open={open} width={900} title={release?"解除财务关联":"匹配真实财务记录"} onCancel={()=>{if(!busy)setOpen(false)}} onOk={()=>void save()} confirmLoading={busy} okButtonProps={{disabled:!reason.trim()||(!release&&!selected)}} destroyOnClose>
      <Alert type="info" showIcon message={release?"仅解除业务关联，不撤销原银行流水、报销单或会计凭证。":expenseAdvance?"确认实际垫付人与员工往来单位、取得发票及金额一致；整单未结清不能认定本明细已报销。":"仅选择已审核、有效过账的完整流水；分次付款逐笔匹配，累计不得超过支出金额。该操作不生成第二张凭证。"} />
      {error&&<Alert type="error" message={error} style={{marginTop:8}}/>}
      {!release&&<><Space style={{margin:"10px 0"}}><Button disabled={!cursor||busy} onClick={()=>void load(0)}>首页</Button><Button disabled={next===null||busy} onClick={()=>void load(next??0)}>下一批</Button></Space>
        <Table<Candidate> rowKey="id" size="small" loading={busy} dataSource={rows} locale={{emptyText:"本批次无满足主体、业务、项目、金额和核算条件的财务记录"}} columns={[
          {title:"选择",width:65,render:(_,r)=><Radio checked={selected===r.id} onChange={()=>setSelected(r.id)}/>},
          {title:"原始引用",dataIndex:"reference"},{title:"日期",dataIndex:"date"},{title:"往来方",dataIndex:"counterparty"},{title:"金额",render:(_,r)=>r.amount+" "+r.currency},
          {title:expenseAdvance?"发票号码 / 状态":"实际会计科目",render:(_,r)=>expenseAdvance?(r.invoice_no??"")+" / "+(label[r.state??""]??r.state??""):accounts(r.accounts)}
        ]}/></>}
      <Input.TextArea rows={3} value={reason} onChange={e=>setReason(e.target.value)} placeholder={expenseAdvance?"填写核对依据，包括垫付人与员工往来单位身份确认":"填写核对依据、合同或投资协议对应关系"} maxLength={500}/>
    </Modal>
  </>
}
