import { Alert, Button, Card, Checkbox, Input, Modal, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { Details, projectBase, type DetailRow } from "./DetailPreviews";

type Summary=DetailRow&{fundings:DetailRow[];issues:string[];funding_count:number};
const msg=(e:unknown)=>e instanceof Error?e.message:String(e);
const fields:[string,string][]=[
  ["committed_amount","认缴投入"],["verified_amount","真实到账"],["verified_outstanding","未到账认缴"],["principal_return_planned","计划退回本金"],
  ["principal_return_verified","实际退回本金"],["remaining_principal","尚未退回本金"],["profit_distribution_planned","约定利润分配"],["profit_distribution_verified","实际利润分配"],
];
export function FundingSettlement({projectId,canConfirm,onConfirmed,title="会议最终结算",showFundingTable=true}:{projectId:number;canConfirm:boolean;onConfirmed:()=>void;title?:string;showFundingTable?:boolean}){
  const [data,setData]=useState<Summary|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [revision,refresh]=useState(0);
  const [open,setOpen]=useState(false);
  const [reason,setReason]=useState("");
  const [accept,setAccept]=useState(false);
  useEffect(()=>{
    const c=new AbortController();setBusy(true);setError("");
    apiFetch<Summary>(projectBase+"/projects/"+projectId+"/funding-settlement",{signal:c.signal}).then(v=>{if(!c.signal.aborted)setData(v)})
      .catch(e=>{if(!c.signal.aborted)setError(msg(e))}).finally(()=>{if(!c.signal.aborted)setBusy(false)});
    return()=>c.abort();
  },[projectId,revision]);
  async function confirm(){
    setBusy(true);setError("");
    try{
      await apiFetch(projectBase+"/projects/"+projectId+(data?.funding_count?"/funding-settlement/confirm":"/settlement/confirm"),{method:"POST",body:JSON.stringify({reason:reason.trim(),accept_remaining:accept})});
      setOpen(false);refresh(n=>n+1);onConfirmed();
    }catch(e){setError(msg(e))}finally{setBusy(false)}
  }
  return <Card title={title} size="small" loading={busy&&!open} style={{marginBottom:12}}>
    {error&&<Alert type="error" showIcon message={error}/>}
    <Alert type="info" showIcon message="总账损益不等于可直接分配的现金；按合作协议和实际财务核对确认，资金退回及利润分配不计入项目经营收入或费用。"/>
    {data&&(data.funding_count===0?<><p>本会议没有合作资金记录，按普通会议结算。</p><Space><Button onClick={()=>refresh(x=>x+1)}>刷新结算数据</Button>{["settled","archived","cancelled"].includes(String(data.project_status))?<Tag>{data.project_status==="cancelled"?"已取消":"已结清 / 归档"}</Tag>:canConfirm&&<Button type="primary" onClick={()=>{setReason("");setAccept(false);setError("");setOpen(true)}}>最终确认并结清项目</Button>}</Space></>:<>
      <Details row={data} fields={[["currency","业务币种"],["accounting_profit","累计账面利润（总账）"],["accounting_currency","总账币种"],["unallocated_profit_limit","账面利润尚未列入分配计划的上限"],["verified_cooperation_net_cash","合作资金净流入"],...fields]}/>
      {showFundingTable&&<Table<DetailRow> size="small" rowKey="id" dataSource={data.fundings} scroll={{x:1200}} columns={[{title:"合作人",dataIndex:"investor_name"},...fields.map(([dataIndex,title])=>({dataIndex,title})),{title:"待核对付款",dataIndex:"payout_pending_count"}]}/>}
      {data.issues.length>0&&<Alert type="warning" showIcon message="结算待处理事项" description={<ul>{data.issues.map((x,i)=><li key={i}>{x}</li>)}</ul>}/>}
      <Space style={{marginTop:12}}>
        <Button onClick={()=>refresh(x=>x+1)}>刷新结算数据</Button>
        {["settled","archived"].includes(String(data.project_status))?<Tag color={data.issues.length?"orange":"green"}>{data.issues.length?"已结清，来源变更待财务复核":"已结清 / 归档"}</Tag>:canConfirm&&<Button type="primary" disabled={!!data.issues.length} onClick={()=>{setReason("");setAccept(false);setError("");setOpen(true)}}>最终确认并结清项目</Button>}
      </Space>
    </>)}
    <Modal open={open} title="财务最终结算确认" onCancel={()=>{if(!busy)setOpen(false)}} onOk={()=>void confirm()} confirmLoading={busy} okButtonProps={{disabled:!reason.trim()}}>
      <Alert type="warning" message="结清前系统再次检查真实到账、退回及利润分配、项目发票和支出关联。确认后锁定项目，不能直接重开。普通会议同样检查有效收入主合同、总账损益及发票、收付款。"/>
      {error&&<Alert type="error" message={error}/>}
      <Input.TextArea style={{margin:"12px 0"}} value={reason} onChange={e=>setReason(e.target.value)} rows={4} maxLength={500} placeholder="填写最终结算协议、利润分配及未退本金/合同差额处理依据"/>
      <Checkbox checked={accept} onChange={e=>setAccept(e.target.checked)}>如存在未退本金、未到账认缴或合同差额，已依据协议确认其最终处理（不视为实际已付款）。</Checkbox>
    </Modal>
  </Card>;
}
