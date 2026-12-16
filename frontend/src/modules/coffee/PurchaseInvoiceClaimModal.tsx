import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Space, Table, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api } from "../../shared/api/l1";
import type { DirectGoodsReceiptDTO } from "../../shared/api/coffee";

type PoolRow = {
  id:number; invoice_id:number; invoice_no:string; issue_date:string; counterparty_name:string;
  item_summary:string; coffee_allocated_amount?:string; coffee_available_amount?:string;
  coffee_purchase_links?:{source_id:number;amount:string}[];
};
const root="/api/v1/business-bridge/project";
const msg=(e:unknown)=>e instanceof Error?e.message:"操作失败";

export default function PurchaseInvoiceClaimModal({receipt,onClose,onSaved}:{
  receipt:DirectGoodsReceiptDTO; onClose:()=>void; onSaved:()=>void;
}){
  const [line,setLine]=useState<number>();
  const [rows,setRows]=useState<PoolRow[]>([]);
  const [next,setNext]=useState<number|null>(null);
  const [picked,setPicked]=useState<number[]>([]);
  const [amounts,setAmounts]=useState<Record<number,string>>({});
  const [search,setSearch]=useState("");
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [results,setResults]=useState<{id:number;no:string;ok:boolean;message:string}[]>([]);
  const source=receipt.purchase_source_id;
  const pageSize=100;
  async function fetchRows(lineId:number,after:number){
    const q=new URLSearchParams({entity_id:String(receipt.entity_id),business_line_id:String(lineId),
      direction:"input",claim:"unclaimed",after_id:String(after),limit:String(pageSize)});
    return apiFetch<PoolRow[]>(root+"/inbox?"+q.toString());
  }
  useEffect(()=>{
    let active=true;
    l1Api.projectScopes().then(async scopes=>{
      const scope=scopes.find(x=>x.entity_id===receipt.entity_id&&x.business_line_code==="coffee"&&x.can_classify);
      if(!scope)throw new Error("当前账号没有该主体咖啡项目的发票领取权限");
      const data=await fetchRows(scope.business_line_id,0);
      if(active){setLine(scope.business_line_id);setRows(data);setNext(data.length===pageSize?data[data.length-1].id:null);}
    }).catch(e=>{if(active)setError(msg(e));}).finally(()=>{if(active)setLoading(false);});
    return ()=>{active=false;};
  },[receipt.entity_id]);
  async function more(){
    if(!line||next===null)return;
    setLoading(true);setError("");
    try{
      const data=await fetchRows(line,next);
      setRows(old=>[...old,...data.filter(r=>!old.some(x=>x.id===r.id))]);
      setNext(data.length===pageSize?data[data.length-1].id:null);
    }catch(e){setError(msg(e));}finally{setLoading(false);}
  }
  function amountFor(row:PoolRow){return amounts[row.id]??row.coffee_purchase_links?.find(x=>x.source_id===source)?.amount??row.coffee_available_amount??"";}
  const selected=rows.filter(r=>picked.includes(r.id));
  const validAmount=(s:string)=>/^\d+(\.\d{1,2})?$/.test(s)&&Number(s)>0;
  async function submit(){
    if(!line||!source||!selected.length||selected.some(r=>!validAmount(amountFor(r))))return;
    setSaving(true);setError("");const outcomes:typeof results=[];
    // Each server call checks allocation, red offsets, and remaining balance.
    // Absolute amounts, not increments; a retry does not double-count.
    for(const row of selected){
      try{
        await apiFetch(root+"/coffee-purchase-claims",{method:"POST",body:JSON.stringify({
          entity_id:receipt.entity_id,business_line_id:line,allocation_id:row.id,
          purchase_source_id:source,amount:amountFor(row),
          reason:"采购入库人工认领发票："+(receipt.erp_receipt_no||receipt.receipt_no)})});
        outcomes.push({id:row.id,no:row.invoice_no,ok:true,message:"已认领"});
      }catch(e){outcomes.push({id:row.id,no:row.invoice_no,ok:false,message:msg(e)});}
    }
    const successes=outcomes.filter(x=>x.ok);
    setResults(old=>[...old.filter(x=>!outcomes.some(y=>y.id===x.id)),...outcomes]);
    setPicked(outcomes.filter(x=>!x.ok).map(x=>x.id));
    setRows(old=>old.filter(x=>!successes.some(y=>y.id===x.id)));
    if(successes.length)onSaved();
    setSaving(false);
  }
  const visible=rows.filter(r=>[r.invoice_no,r.counterparty_name,r.item_summary].join(" ").includes(search.trim()));
  return <Modal open title="认领取得发票" width={980} onCancel={()=>{if(!saving)onClose();}} cancelButtonProps={{disabled:saving}} closable={!saving} maskClosable={false}
    keyboard={!saving} onOk={()=>void submit()} okText="确认认领所选发票" cancelText="关闭" confirmLoading={saving}
    okButtonProps={{disabled:saving||loading||!line||!selected.length||selected.some(r=>!validAmount(amountFor(r)))}}>
    <Space direction="vertical" size={10} style={{width:"100%"}}>
      <Typography.Text strong>采购订单：{receipt.platform_order_no||receipt.receipt_no} · {receipt.item_summary}</Typography.Text>
      <Alert type="info" showIcon message="仅显示财务已分配给咖啡项目、尚有可领取金额的取得发票。可勾选多张，分别核对含税金额。"
        description="同一发票与采购订单的关联金额为本次确认后的总金额，并非追加。认领不会自动修改采购成本或支付记录。"/>
      {error&&<Alert type="error" showIcon message={error}/>}
      <Input.Search placeholder="筛选已加载的发票号码、供应商、商品" value={search} onChange={e=>setSearch(e.target.value)} disabled={saving}/>
      <Table<PoolRow> size="small" rowKey="id" loading={loading} dataSource={visible} pagination={{pageSize:8,showSizeChanger:false}}
        rowSelection={{selectedRowKeys:picked,preserveSelectedRowKeys:true,getCheckboxProps:()=>({disabled:saving}),onChange:keys=>setPicked(keys.map(Number))}}
        columns={[
          {title:"发票号码",dataIndex:"invoice_no",width:170},
          {title:"开票日期",dataIndex:"issue_date",width:100},
          {title:"供应商",dataIndex:"counterparty_name",width:160,ellipsis:true},
          {title:"商品",dataIndex:"item_summary",ellipsis:true},
          {title:"可领含税",dataIndex:"coffee_available_amount",width:105,align:"right"},
          {title:"本订单认领金额",width:145,render:(_,row)=><Input size="small" value={amountFor(row)} disabled={saving}
            onChange={e=>setAmounts(old=>({...old,[row.id]:e.target.value}))}/>},
        ]}/>
      <Space><span>已选 {picked.length} 张发票</span>{next!==null&&<Button disabled={saving||loading} onClick={()=>void more()}>加载更多发票</Button>}</Space>
      {results.length>0&&<Alert showIcon type={results.every(x=>x.ok)?"success":"warning"}
        message={`已认领 ${results.filter(x=>x.ok).length} 张，未完成 ${results.filter(x=>!x.ok).length} 张`}
        description={<div>{results.map(r=><div key={r.id}>{r.no}：{r.message}</div>)}</div>}/>}
    </Space>
  </Modal>;
}
