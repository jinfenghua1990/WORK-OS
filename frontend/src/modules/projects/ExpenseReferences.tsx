import { Alert, Button, Card, Form, Modal, Select, Space, Tag, Table, InputNumber } from "antd";
import { useEffect, useState } from "react";
import { Details, detailRow, ScopedInvoicePreview, projectBase } from "./DetailPreviews";
import { InvoiceStatus, PaymentStatus, expenseMoney } from "./ExpenseTable";
import { FinanceLinkCell } from "./FinanceLinkCell";
import { ContractAttachments } from "./ContractAttachments";
import { VerificationTag } from "./VerificationTag";
import { apiFetch } from "../../shared/api/client";

type Row=Record<string,unknown>;
type Invoice={claim_id:number;invoice_no:string;counterparty_name:string;issue_date:string;total:string;contract_id:number|null};
type Contract={id:number;contract_no:string;name:string};
type Payment={id:number;contract_id:number|null;date:string;counterparty:string;bank_reference:string;amount:string;state:string};
type Candidates={invoices:Invoice[];contracts:Contract[];payments:Payment[]};
type Split={id?:number;payer_type:string;payer_user_id?:number;amount:string|number;reimbursement_intent:string;note?:string};
const root="/api/v1/projects/exhibitions/expenses/";
const text=(e:unknown)=>e instanceof Error?e.message:String(e);

export function ExpenseReferences({row:initial,finance,team,canWrite,canFinance,onClose,onSaved}:{row:Row;finance:boolean;team:boolean;canWrite:boolean;canFinance:boolean;onClose:()=>void;onSaved:(row:Row)=>void}){
  const [row,setRow]=useState(initial);
  const [preview,setPreview]=useState<number|null>(null);
  const [contractOpen,setContractOpen]=useState(false);
  const [form]=Form.useForm();
  const [splitForm]=Form.useForm();
  const [data,setData]=useState<Candidates>({invoices:[],contracts:[],payments:[]});
  const [changed,setChanged]=useState<Record<string,unknown>>({});
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState("");
  const [splits,setSplits]=useState<Split[]>([]);
  const [payers,setPayers]=useState<{id:number;name:string}[]>([]);
  const [splitLoading,setSplitLoading]=useState(false);
  const invoiceRefs=(row.invoice_references??[]) as Invoice[];
  useEffect(()=>{
    const controller=new AbortController();
    form.setFieldsValue({claim_id:invoiceRefs.length===1?invoiceRefs[0].claim_id:undefined,
      contract_id:row.contract_id??undefined,payment_ids:row.payment_ids??(row.payment_id==null?[]:[row.payment_id])});
    (canWrite?apiFetch<Candidates>(root+row.id+"/reference-candidates",{signal:controller.signal}):Promise.resolve({invoices:[],contracts:[],payments:[]}))
      .then(setData).catch(e=>{if(!controller.signal.aborted)setError(text(e))})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false)});
    apiFetch<Split[]>(root+row.id+"/payer-splits",{signal:controller.signal}).then(v=>{setSplits(v);splitForm.setFieldsValue({payer_splits:v.length?v:[{payer_type:"company",amount:Number(row.amount),reimbursement_intent:"none"}]})}).catch(e=>{if(!controller.signal.aborted)setError(text(e))});
    if(!team&&row.project_id)apiFetch<{id:number;name:string}[]>("/api/v1/projects/exhibitions/projects/"+row.project_id+"/expense-payers",{signal:controller.signal}).then(setPayers).catch(()=>{});
    return()=>controller.abort();
  },[row.id]); // one modal per expense
  function choose(name:string,value:unknown){
    setChanged(old=>({...old,[name]:value??null}));
  }
  async function refresh(){
    try{const next=await apiFetch<Row>(root+row.id+"/detail");setRow(next);onSaved(next)}catch(e){setError(text(e))}
  }
  async function save(){
    if(!Object.keys(changed).length){onClose();return}
    setLoading(true);setError("");
    try{
      await apiFetch(root+row.id+"/references",{method:"PUT",body:JSON.stringify(changed)});
      setChanged({});await refresh();
    }catch(e){setError(text(e))}finally{setLoading(false)}
  }
  const contract=Form.useWatch("contract_id",form);
  const noEmployee=row.payer_type!=="employee"&&row.payer_type!=="mixed";
  async function saveSplits(){
    setSplitLoading(true);setError("");
    try{const values=await splitForm.validateFields();const next=(values.payer_splits??[]) as Split[];const saved=await apiFetch<Split[]>(root+row.id+"/payer-splits",{method:"PUT",body:JSON.stringify({splits:next.map(s=>({...s,amount:String(s.amount)}))})});setSplits(saved);splitForm.setFieldsValue({payer_splits:saved});await refresh();}
    catch(e){setError(text(e))}finally{setSplitLoading(false)}
  }
  return <><Modal open title={"支出明细 · "+String(row.description??"")} width={1080}
    onCancel={onClose} footer={<Space><Button onClick={onClose}>关闭</Button>{canWrite&&<Button type="primary" loading={loading} disabled={!Object.keys(changed).length} onClick={()=>void save()}>保存关联</Button>}</Space>}>
    <Alert type="info" showIcon message="一条支出关联一张有效取得发票、零至多笔真实银行付款，合同选填。发票与付款独立核对，累计付款不得超过支出金额；不生成第二笔流水。"/>
    {row.payer_type!=="mixed"&&<Alert type="info" showIcon message="同一张发票和费用支持公司与个人共同承担：在下方设置付款份额后，逐份匹配银行流水或报销记录。"/>}
    {row.invoice_state==="review"&&<Alert type="warning" message="存在历史多票、失效或不等额关联，请人工选择一张正确发票；已核对款项需先解除财务关联。"/>}
    {error&&<Alert type="error" message={error}/>}
    <Space style={{margin:"12px 0"}}><Tag>支出金额 {expenseMoney(row.amount)}</Tag><Tag color="green">已付款 {expenseMoney(row.paid_amount)}</Tag><Tag color="orange">待付款 {expenseMoney(row.unpaid_amount)}</Tag><InvoiceStatus state={row.invoice_state}/><PaymentStatus state={row.payment_state}/>{row.payer_type!=="employee"&&<VerificationTag value={row.verification}/>}</Space>
    <Details row={{...row,payer_type:({company:"公司支付",project_fund:"项目资金",employee:"个人垫付",other:"其他"} as Record<string,string>)[String(row.payer_type)]??row.payer_type}} fields={[["description","支出用途"],["amount","支出金额"],["incurred_on","发生日期"],["payer_type","付款来源"],["payer_user_name","实际垫付人"],["verified_amount","实际核销金额"]]}/>
    <Card size="small" title="取得发票" style={{marginTop:12}}>
      <Table<Invoice> size="small" rowKey="claim_id" pagination={false} dataSource={invoiceRefs} locale={{emptyText:"待关联发票"}} onRow={r=>detailRow(()=>setPreview(r.claim_id))} columns={[{title:"发票号码",dataIndex:"invoice_no"},{title:"开票日期",dataIndex:"issue_date"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"含税金额",dataIndex:"total"},{title:"操作",render:(_,r)=><Button size="small" onClick={()=>setPreview(r.claim_id)}>预览</Button>}]}/>
    </Card>
    <Card size="small" title="付款承担份额" style={{marginTop:12}}>
      <Alert type="info" message="发票仍只关联一次。公司付款份额匹配银行流水；个人垫付份额匹配对应报销明细；个人承担份额无需报销。分摊金额合计必须等于费用金额。"/>
      <Form form={splitForm} layout="vertical"><Form.List name="payer_splits">{(fields,{add,remove})=><>{fields.map(({key,name,...rest})=><Space key={key} align="start" wrap style={{display:"flex",marginTop:10}}>
        <Form.Item {...rest} name={[name,"payer_type"]} label="承担方" rules={[{required:true}]}><Select style={{width:150}} options={[{value:"company",label:"公司支付"},{value:"project_fund",label:"项目资金"},{value:"employee",label:"个人垫付"},{value:"other",label:"其他"}]}/></Form.Item>
        <Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue(["payer_splits",name,"payer_type"])==="employee"?<Form.Item {...rest} name={[name,"payer_user_id"]} label="垫付人" rules={[{required:true}]}><Select showSearch optionFilterProp="label" style={{width:180}} options={payers.map(p=>({value:p.id,label:p.name}))}/></Form.Item>:null}</Form.Item>
        <Form.Item {...rest} name={[name,"amount"]} label="金额" rules={[{required:true}]}><InputNumber min={0.0001} precision={4} style={{width:150}}/></Form.Item>
        <Form.Item noStyle shouldUpdate>{({getFieldValue})=>getFieldValue(["payer_splits",name,"payer_type"])==="employee"?<Form.Item {...rest} name={[name,"reimbursement_intent"]} label="报销" initialValue="pending"><Select style={{width:140}} options={[{value:"pending",label:"待报销"},{value:"self_paid",label:"个人承担"}]}/></Form.Item>:null}</Form.Item>
        <Button danger style={{marginTop:30}} onClick={()=>remove(name)}>删除</Button>
      </Space>)}<Button onClick={()=>add({payer_type:"company",amount:0,reimbursement_intent:"none"})}>增加承担方</Button></>}</Form.List></Form>
      <Button type="primary" style={{marginTop:10}} loading={splitLoading} onClick={()=>void saveSplits()}>保存分摊</Button>
      {row.payer_type==="mixed"&&splits.length>0&&splits.map(s=><Card size="small" key={s.id} title={`${({company:"公司支付",project_fund:"项目资金",employee:"个人垫付",other:"其他"} as Record<string,string>)[s.payer_type]??s.payer_type}${s.payer_user_id?" · "+(payers.find(p=>p.id===s.payer_user_id)?.name??""):""} · ¥${s.amount}`} style={{marginTop:8}}>
        <FinanceLinkCell kind="expense" id={Number(row.id)} splitId={s.id} links={((row.finance_links??[]) as Parameters<typeof FinanceLinkCell>[0]["links"]).filter(l=>(l as {split_id?:number}).split_id===s.id)} state={String(row.finance_state??"unmatched")} bankExpense={s.payer_type!=="employee"} canWrite={canFinance&&s.reimbursement_intent!=="self_paid"} onUpdated={()=>void refresh()}/>
      </Card>)}
    </Card>
    <Card size="small" title="原有付款 / 报销核对" style={{marginTop:12}}>
      {row.payer_type==="mixed"?<span>请在上方各付款份额中分别核对。</span>:<FinanceLinkCell kind="expense" id={Number(row.id)} links={(row.finance_links??[]) as Parameters<typeof FinanceLinkCell>[0]["links"]} state={String(row.finance_state??"unmatched")} bankExpense={noEmployee} canWrite={canFinance&&row.reimbursement_status!=="self_paid"} canMatch={!noEmployee||["unpaid","partial"].includes(String(row.payment_state))} onUpdated={()=>void refresh()}/>}
    </Card>
    {!team&&<Card size="small" title="合同（选填）" style={{marginTop:12}}>
      {row.contract_id!=null?<Space><span>{String(row.contract_no??"")} · {String(row.contract_name??"")}</span><Button size="small" onClick={()=>setContractOpen(true)}>详情 / 附件预览</Button></Space>:"未关联合同"}
    </Card>}
    {canWrite&&<Card size="small" title="维护支出归集关系" style={{marginTop:12}}><Form form={form} layout="vertical">
      {!team&&<Form.Item name="contract_id" label="所属支出合同（选填）"><Select showSearch optionFilterProp="label" allowClear disabled={loading}
        options={data.contracts.map(c=>({value:c.id,label:c.contract_no+" · "+c.name}))} onChange={v=>choose("contract_id",v)}/></Form.Item>}
      <Form.Item name="claim_id" label="取得发票（同主体、同归属、等额）"><Select allowClear showSearch optionFilterProp="label" disabled={loading}
        options={data.invoices.map(i=>({value:i.claim_id,label:i.invoice_no+" · "+i.counterparty_name+" · "+i.total+" · "+i.issue_date}))}
        onChange={v=>{
          choose("claim_id",v);
          const invoice=data.invoices.find(i=>i.claim_id===v);
          if(invoice?.contract_id!=null&&!team){form.setFieldValue("contract_id",invoice.contract_id);choose("contract_id",invoice.contract_id)}
        }}/></Form.Item>
      {!team&&noEmployee&&finance&&<Form.Item name="payment_ids" label="复用已财务核对的项目付款（可多选）">
        <Select mode="multiple" allowClear showSearch optionFilterProp="label" disabled={loading}
          options={data.payments.filter(p=>(p.contract_id??null)===(contract??null)).map(p=>({value:p.id,label:p.date+" · "+p.counterparty+" · "+p.amount+" · "+p.bank_reference+(p.state==="verified"?"":" · 需复核")}))}
          onChange={v=>choose("payment_ids",v)}/>
      </Form.Item>}
    </Form></Card>}
    <Alert type="info" message={noEmployee?"尚未登记项目付款时，在支出明细的「财务核对」中直接匹配银行流水。":"个人垫付请关联财务报销明细；批量报销不能强行认定为单笔支出的独立银行流水。"} />
  </Modal>
    {preview!==null&&<ScopedInvoicePreview path={projectBase+"/expenses/"+row.id+"/invoice-preview/"+preview} close={()=>setPreview(null)}/>}
    {contractOpen&&row.contract_id!=null&&<ContractAttachments contractId={Number(row.contract_id)} name={String(row.contract_name??row.contract_no??"")} canWrite={false} onClose={()=>setContractOpen(false)}/>}
  </>
}
