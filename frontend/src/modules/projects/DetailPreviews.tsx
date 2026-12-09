import { Alert, Button, Descriptions, Modal, Spin, Table } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import type { BankTransactionDTO, InvoicePreviewDTO } from "../../shared/api/l3";
import { InvoicePreview } from "../treasury/InvoicePreview";

export type DetailRow=Record<string,unknown>;
export const projectBase="/api/v1/projects/exhibitions";
export const display=(v:unknown)=>v==null||v===""?"—":String(v);
export const detailRow=(open:()=>void)=>({style:{cursor:"pointer"},onDoubleClick:(e:React.MouseEvent)=>{
  if(e.target instanceof Element&&e.target.closest("button,a,input,select,textarea,[role=button],.ant-checkbox-wrapper,.ant-select"))return;
  open();
}});
export function useDetail<T>(path:string){
  const [data,setData]=useState<T|null>(null);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(true);
  useEffect(()=>{
    const c=new AbortController();setLoading(true);setData(null);setError("");
    apiFetch<T>(path,{signal:c.signal}).then(d=>{if(!c.signal.aborted)setData(d)})
      .catch(e=>{if(!c.signal.aborted)setError(e instanceof Error?e.message:String(e))})
      .finally(()=>{if(!c.signal.aborted)setLoading(false)});
    return()=>c.abort();
  },[path]);
  return {data,error,loading};
}
export function Details({row,fields}:{row:DetailRow;fields:[string,string][]}){
  return <Descriptions bordered size="small" column={2} items={fields.map(([key,label])=>({key,label,children:display(row[key])}))}/>;
}
type InvoiceResult=({scope_only:false;preview:InvoicePreviewDTO}|({scope_only:true}&DetailRow));
export function ScopedInvoicePreview({path,close}:{path:string;close:()=>void}){
  const {data,error,loading}=useDetail<InvoiceResult>(path);
  if(data?.scope_only)return <Modal open title="发票归属明细" width={760} onCancel={close} footer={<Button onClick={close}>关闭</Button>}>
    <Alert type="info" showIcon message="此票仅部分金额归属当前业务，只展示已授权份额，不展示其他业务的整张票面。"/>
    <Details row={data} fields={[["invoice_no","发票号"],["issue_date","日期"],["counterparty_name","往来单位"],["currency","币种"],["net","未税金额"],["tax","税额"],["total","含税金额"]]}/>
  </Modal>;
  return <InvoicePreview data={data&&!data.scope_only?data.preview:null} loading={loading} error={error} close={close} project="当前会务归属"/>;
}
export function ScopedBankPreview({path,close}:{path:string;close:()=>void}){
  const {data,error,loading}=useDetail<BankTransactionDTO>(path);
  return <Modal open title="已关联银行流水 · 原始记录" width={900} onCancel={close} footer={<Button onClick={close}>关闭</Button>}>
    {error&&<Alert type="error" message={error}/>}
    <Spin spinning={loading}>
    {data&&<>
      <Alert type="info" message="只读展示财务原始流水及核算记录，不复制流水或提供整份银行对账单。"/>
      <Details row={{...data,direction:data.direction==="in"?"收款":"付款"}} fields={[["source_key","流水引用"],["tx_date","交易日期"],["bank_account_name","银行账户"],["direction","方向"],["amount","金额"],["currency_code","币种"],["counterparty_raw","原始对方户名"],["raw_account_ref","原始对方账号"],["raw_summary","原始摘要"],["claim_status","财务状态"],["journal_entry_id","会计凭证 ID"],["processing_memo","财务备注"]]}/>
      <h4>实际科目分配</h4>
      <Table size="small" rowKey="id" pagination={false} dataSource={data.allocations} columns={[{title:"科目代码",dataIndex:"account_code"},{title:"科目",dataIndex:"account_name"},{title:"金额",dataIndex:"amount"},{title:"备注",dataIndex:"memo"}]}/>
    </>}
    </Spin>
  </Modal>;
}
