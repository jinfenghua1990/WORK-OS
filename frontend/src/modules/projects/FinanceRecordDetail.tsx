import { Alert, Button, Card, Modal, Table } from "antd";
import { useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { Details, projectBase, type DetailRow } from "./DetailPreviews";
import { FinanceLinkCell } from "./FinanceLinkCell";
import { FundingPayoutPanel } from "./FundingPayoutPanel";
import { ContractAttachments } from "./ContractAttachments";

export function FinanceRecordDetail({kind,row:initial,entityId,canWrite,close,onUpdated}:{kind:"funding"|"payment";row:DetailRow;entityId:number;canWrite:boolean;close:()=>void;onUpdated:(row:DetailRow)=>void}){
  const [row,setRow]=useState(initial);
  const [error,setError]=useState("");
  const [contract,setContract]=useState(false);
  const funding=kind==="funding";
  async function refresh(){
    try{const next=await apiFetch<DetailRow>(projectBase+"/"+(funding?"fundings":"payments")+"/"+row.id+"/detail");setRow(next);onUpdated(next)}
    catch(e){setError(e instanceof Error?e.message:String(e))}
  }
  return <>
    <Modal open width={1000} title={funding?"合作人 / 投入资金明细":"收付款明细"} onCancel={close} footer={<Button onClick={close}>关闭</Button>}>
      {error&&<Alert type="error" message={error}/>}
      <Details row={row} fields={funding?[["investor_name","合作人"],["investor_party_name","往来单位"],["committed_amount","承诺投入"],["verified_amount","真实流水已核对"],["verified_outstanding","未核对投入"],["share_note","协议及分配约定"]]:[["paid_on","业务日期"],["direction","收付方向"],["counterparty","往来单位"],["amount","金额"],["payer_type","付款来源"],["note","用途说明"],["contract_no","合同编号"],["contract_name","合同名称"]]}/>
      <Card size="small" title="真实银行流水" style={{marginTop:12}}>
        <FinanceLinkCell kind={kind} id={Number(row.id)} links={(row.finance_links??[]) as Parameters<typeof FinanceLinkCell>[0]["links"]} state={String(row.finance_state??"unmatched")} canWrite={canWrite} onUpdated={()=>void refresh()}/>
      </Card>
      {funding&&<Card size="small" title="历史手工到账登记（非财务核对）" style={{marginTop:12}}>
        <Table size="small" rowKey="id" pagination={false} dataSource={(row.receipts??[]) as DetailRow[]} columns={[{title:"登记日期",dataIndex:"received_on"},{title:"金额",dataIndex:"amount"},{title:"备注",dataIndex:"note"}]}/>
      </Card>}
      {funding&&<FundingPayoutPanel row={row} entityId={entityId} canWrite={canWrite} onUpdated={()=>void refresh()}/>}
      {!funding&&row.contract_id!=null&&<Button style={{marginTop:12}} onClick={()=>setContract(true)}>合同详情及附件预览</Button>}
    </Modal>
    {contract&&<ContractAttachments contractId={Number(row.contract_id)} name={String(row.contract_name??"")} canWrite={false} onClose={()=>setContract(false)}/>}
  </>;
}
