import { Alert, Form, Modal, Select, Space, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";

type Row=Record<string,unknown>;
type Invoice={claim_id:number;invoice_no:string;counterparty_name:string;issue_date:string;total:string;contract_id:number|null};
type Contract={id:number;contract_no:string;name:string};
type Payment={id:number;contract_id:number|null;date:string;counterparty:string;bank_reference:string};
type Candidates={invoices:Invoice[];contracts:Contract[];payments:Payment[]};
const root="/api/v1/projects/exhibitions/expenses/";
const text=(e:unknown)=>e instanceof Error?e.message:String(e);

export function ExpenseReferences({row,finance,team,onClose,onSaved}:{row:Row;finance:boolean;team:boolean;onClose:()=>void;onSaved:()=>void}){
  const [form]=Form.useForm();
  const [data,setData]=useState<Candidates>({invoices:[],contracts:[],payments:[]});
  const [changed,setChanged]=useState<Record<string,unknown>>({});
  const [loading,setLoading]=useState(true);
  const [error,setError]=useState("");
  const invoiceRefs=(row.invoice_references??[]) as Invoice[];
  useEffect(()=>{
    const controller=new AbortController();
    form.setFieldsValue({claim_id:invoiceRefs.length===1?invoiceRefs[0].claim_id:undefined,
      contract_id:row.contract_id??undefined,payment_id:row.payment_id??undefined});
    apiFetch<Candidates>(root+row.id+"/reference-candidates",{signal:controller.signal})
      .then(setData).catch(e=>{if(!controller.signal.aborted)setError(text(e))})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false)});
    return()=>controller.abort();
  },[row.id]); // one modal per expense
  function choose(name:string,value:unknown){
    setChanged(old=>({...old,[name]:value??null}));
  }
  async function save(){
    if(!Object.keys(changed).length){onClose();return}
    setLoading(true);setError("");
    try{
      await apiFetch(root+row.id+"/references",{method:"PUT",body:JSON.stringify(changed)});
      onSaved();onClose();
    }catch(e){setError(text(e))}finally{setLoading(false)}
  }
  const contract=Form.useWatch("contract_id",form);
  const directFinance=(row.finance_links as Row[]|undefined)?.some(x=>!x.inherited_payment);
  const noEmployee=row.payer_type!=="employee";
  return <Modal open title={"支出明细关联 · "+String(row.description??"")} width={760}
    onCancel={onClose} onOk={()=>void save()} confirmLoading={loading}>
    <Alert type="info" showIcon message="一条支出只关联一张有效取得发票、一笔等额付款流水，合同选填。发票来自已领取档案；银行流水只引用财务真实记录，不生成第二笔流水。"/>
    {row.invoice_state==="review"&&<Alert type="warning" message="存在历史多票、失效或不等额关联，请人工选择一张正确发票；已核对款项需先解除财务关联。"/>}
    {error&&<Alert type="error" message={error}/>}
    <Space style={{margin:"12px 0"}}><Tag>支出金额 {String(row.amount)}</Tag>{row.bank_reference!=null&&<Tag color="green">{String(row.bank_reference)}</Tag>}</Space>
    <Form form={form} layout="vertical">
      {!team&&<Form.Item name="contract_id" label="所属支出合同（选填）"><Select showSearch optionFilterProp="label" allowClear disabled={loading}
        options={data.contracts.map(c=>({value:c.id,label:c.contract_no+" · "+c.name}))} onChange={v=>choose("contract_id",v)}/></Form.Item>}
      <Form.Item name="claim_id" label="取得发票（同主体、同归属、等额）"><Select allowClear showSearch optionFilterProp="label" disabled={loading}
        options={data.invoices.map(i=>({value:i.claim_id,label:i.invoice_no+" · "+i.counterparty_name+" · "+i.total+" · "+i.issue_date}))}
        onChange={v=>{
          choose("claim_id",v);
          const invoice=data.invoices.find(i=>i.claim_id===v);
          if(invoice?.contract_id!=null&&!team){form.setFieldValue("contract_id",invoice.contract_id);choose("contract_id",invoice.contract_id)}
        }}/></Form.Item>
      {!team&&noEmployee&&finance&&<Form.Item name="payment_id" label="复用已财务核对的项目付款（如已有）">
        <Select allowClear showSearch optionFilterProp="label" disabled={loading||!!directFinance}
          options={data.payments.filter(p=>(p.contract_id??null)===(contract??null)).map(p=>({value:p.id,label:p.date+" · "+p.counterparty+" · "+p.bank_reference}))}
          onChange={v=>choose("payment_id",v)}/>
      </Form.Item>}
    </Form>
    <Alert type="info" message={noEmployee?"尚未登记项目付款时，在支出明细的「财务核对」中直接匹配银行流水。":"个人垫付请关联财务报销明细；批量报销不能强行认定为单笔支出的独立银行流水。"} />
  </Modal>
}
