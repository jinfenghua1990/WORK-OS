import { useEffect, useState } from "react";
import { Alert, Button, Input, Modal, Select, Space, Table, Tabs } from "antd";
import { apiFetch, notifyCoffeeInvoiceLinksChanged } from "../../shared/api/client";
import { BalanceStatusBadge } from "../../shared/components/BalanceStatusBadge";
import { centsOf } from "../coffee/purchaseInvoiceAllocation";

const base="/api/v1/business-bridge/project";
type Line={line_no:number;name:string;spec:string|null;unit:string|null;quantity:string|null;net:string;suggested_item_id:number|null};
type Item={id:number;sku:string;name:string;unit:string};
type Receipt={id:number;source_id:number;number:string;order_no:string;platform:string;supplier:string;status:string;amount:string;items:string[]};
type Options={invoice:{number:string;supplier:string;total:string;lines:Line[]};items:Item[];
  warehouses:{id:number;name:string}[];receipts:Receipt[]};
type DraftLine={line_no:number;item_id?:number;qty:string;cost:string};
const message=(e:unknown)=>e instanceof Error?e.message:"操作失败";

export function CoffeeInvoiceReceiptModal({entityId,lineId,allocationId,available,onClose,onSaved,onBusy,embedded=false}:{
  entityId:number;lineId:number;allocationId:number;available:string;
  onClose:()=>void;onSaved:(message:string)=>void;onBusy?:(value:boolean)=>void;embedded?:boolean;
}){
  const [data,setData]=useState<Options>();
  const [search,setSearch]=useState("");
  const [query,setQuery]=useState("");
  const [loading,setLoading]=useState(false);
  const [busy,setBusy]=useState(false);
  useEffect(()=>{onBusy?.(busy);return ()=>onBusy?.(false)},[busy,onBusy]);
  const [error,setError]=useState("");
  const [tab,setTab]=useState("match");
  const [source,setSource]=useState<number>();
  const [receiptId,setReceiptId]=useState<number>();
  const [amount,setAmount]=useState(available);
  const [platform,setPlatform]=useState("");
  const [order,setOrder]=useState("");
  const [supplier,setSupplier]=useState("");
  const [warehouse,setWarehouse]=useState<number>();
  const [date,setDate]=useState("");
  const [lines,setLines]=useState<DraftLine[]>([]);
  useEffect(()=>{
    let active=true;
    setLoading(true);
    const qs=new URLSearchParams({entity_id:String(entityId),business_line_id:String(lineId),
      allocation_id:String(allocationId),search:query});
    apiFetch<Options>(base+"/coffee-invoice-receipt-options?"+qs).then(result=>{
      if(!active)return;
      setData(result);
      setSupplier(old=>old||result.invoice.supplier);
      setLines(old=>old.length?old:result.invoice.lines.map(l=>{
        const qty=l.quantity??"";
        return {line_no:l.line_no,item_id:l.suggested_item_id??undefined,qty,cost:Number(qty)>0?(Number(l.net)/Number(qty)).toFixed(6):""};
      }));
    }).catch(e=>{if(active)setError(message(e))}).finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[entityId,lineId,allocationId,query]);
  function editLine(n:number,patch:Partial<DraftLine>){
    setLines(old=>old.map(l=>l.line_no===n?{...l,...patch}:l));
  }
  async function submit(){
    if(!data)return;
    setError("");setBusy(true);
    try{
      if(tab==="match"){
        if(!source)throw new Error("请选择已有入库单");
        await apiFetch(base+"/coffee-purchase-claims",{method:"POST",body:JSON.stringify({
          entity_id:entityId,business_line_id:lineId,allocation_id:allocationId,purchase_source_id:source,goods_receipt_id:receiptId,
          amount,reason:"从发票预览核对已有采购入库单"})});
        notifyCoffeeInvoiceLinksChanged();
        onSaved("已关联已有采购入库单");
      }else{
        if(!platform.trim()||!order.trim()||!supplier.trim()||!warehouse||!date||
          !lines.length||lines.some(l=>!l.item_id||Number(l.qty)<=0||!l.qty||!l.cost||Number(l.cost)<0))
          throw new Error("请填写真实平台订单、供应商、仓库、到货日期，并核对每行货品、数量和成本");
        const result=await apiFetch<{receipt_no:string}>(base+"/coffee-invoice-receipt-draft",{method:"POST",
          body:JSON.stringify({entity_id:entityId,business_line_id:lineId,allocation_id:allocationId,amount,
            receipt:{entity_id:entityId,warehouse_id:warehouse,receipt_date:date,
              source:{platform_code:platform.trim(),platform_order_no:order.trim(),supplier_name:supplier.trim()},
              note:"从发票 "+data.invoice.number+" 核对创建草稿",
              lines:lines.map(l=>({item_id:l.item_id,qty_received:l.qty,unit_cost:l.cost}))}})});
        notifyCoffeeInvoiceLinksChanged();
        onSaved("已创建入库草稿 "+result.receipt_no+" 并关联发票");
      }
    }catch(e){setError(message(e))}finally{setBusy(false)}
  }
  const selected=data?.receipts.find(r=>r.id===receiptId);
  const availCents=centsOf(Number(available||0));
  const inputCents=/^\d+(\.\d{1,2})?$/.test(amount.trim())?centsOf(Number(amount.trim())):0;
  const remainingInvoiceCents=availCents-inputCents;
  const disabled=loading||!data||(tab==="match"?!source:!warehouse||!date||!order||!platform);
  const content=<>
    {error&&<Alert type="error" showIcon message={error} style={{marginBottom:10}}/>}
    {data&&<>
      <div>发票 {data.invoice.number} · {data.invoice.supplier} · 价税合计 ¥{data.invoice.total}</div>
      <Space wrap align="center" style={{margin:"10px 0"}}>
        <span>本次关联含税金额</span>
        <Input style={{width:160}} value={amount} onChange={e=>setAmount(e.target.value)}/>
        <BalanceStatusBadge
          size="large"
          isZero={remainingInvoiceCents===0&&inputCents>0}
          label={
            remainingInvoiceCents===0&&inputCents>0
              ? "关联后发票余额 ¥0.00"
              : remainingInvoiceCents>0
                ? `关联后发票余额 ¥${(remainingInvoiceCents/100).toFixed(2)}`
                : `超出发票可用余额 ¥${(Math.abs(remainingInvoiceCents)/100).toFixed(2)}`
          }
        />
      </Space>
      <Tabs activeKey={tab} onChange={setTab} items={[
        {key:"match",label:"匹配已有入库单",children:<>
          <Input.Search value={search} onChange={e=>setSearch(e.target.value)} onSearch={setQuery}
            placeholder="搜索入库单号、平台订单号或供应商" style={{marginBottom:8}}/>
          <div className="muted">默认查找同供应商或货品名称一致的单据。平台与开票名称不同可手动搜索，核对货品和金额后选择。</div>
          <Table<Receipt> size="small" rowKey="id" loading={loading} dataSource={data.receipts} pagination={{pageSize:6}}
            rowSelection={{type:"radio",selectedRowKeys:selected?[selected.id]:[],
              onChange:(_,rows)=>{setSource(rows[0]?.source_id);setReceiptId(rows[0]?.id)}}}
            columns={[{title:"入库单",dataIndex:"number"},{title:"平台订单",render:(_,r)=>r.platform+" · "+r.order_no},
              {title:"供应商",dataIndex:"supplier"},{title:"货品",render:(_,r)=>r.items.join("、")},
              {title:"入库金额",dataIndex:"amount"},{title:"状态",render:(_,r)=>r.status==="draft"?"草稿":"已入库"}]}/>
        </>},
        {key:"new",label:"新建入库草稿",children:<>
          <Alert type="info" showIcon message="发票仅提供建议数量和未税单价。请核实实际到货、计量单位和成本，草稿不会增加库存。"/>
          <Space wrap style={{margin:"10px 0"}}>
            <Input style={{width:135}} placeholder="采购平台" value={platform} onChange={e=>setPlatform(e.target.value)}/>
            <Input style={{width:215}} placeholder="真实平台订单号" value={order} onChange={e=>setOrder(e.target.value)}/>
            <Input style={{width:210}} placeholder="实际供应商" value={supplier} onChange={e=>setSupplier(e.target.value)}/>
            <Select style={{width:180}} placeholder="收货仓库" value={warehouse} onChange={setWarehouse}
              options={data.warehouses.map(w=>({value:w.id,label:w.name}))}/>
            <Input type="date" style={{width:155}} value={date} onChange={e=>setDate(e.target.value)}/>
          </Space>
          <Table<Line> size="small" rowKey="line_no" pagination={false} dataSource={data.invoice.lines}
            columns={[{title:"发票货物",render:(_,r)=>[r.name,r.spec,r.unit].filter(Boolean).join(" · ")},
              {title:"对应货品",width:210,render:(_,r)=><Select showSearch optionFilterProp="label" style={{width:"100%"}}
                placeholder="选择货品档案" value={lines.find(l=>l.line_no===r.line_no)?.item_id}
                onChange={v=>editLine(r.line_no,{item_id:v})}
                options={data.items.map(i=>({value:i.id,label:i.sku+" · "+i.name+" · "+i.unit}))}/>},
              {title:"实收数量",width:100,render:(_,r)=><Input value={lines.find(l=>l.line_no===r.line_no)?.qty??""}
                onChange={e=>editLine(r.line_no,{qty:e.target.value})}/>},
              {title:"单位成本",width:110,render:(_,r)=><Input value={lines.find(l=>l.line_no===r.line_no)?.cost??""}
                onChange={e=>editLine(r.line_no,{cost:e.target.value})}/>} ]}/>
        </>},
      ]}/>
    </>}
  </>;
  if(embedded)return <div className="invoice-claim-inline"><strong>匹配或建立采购入库单</strong>{content}
    <Space><Button disabled={busy} onClick={onClose}>收起</Button><Button type="primary" loading={busy} disabled={disabled} onClick={()=>void submit()}>
      {tab==="match"?"确认关联":"创建草稿并关联"}</Button></Space></div>;
  return <Modal open width={900} title="根据发票匹配或建立采购入库单" onCancel={onClose}
    onOk={()=>void submit()} confirmLoading={busy} okText={tab==="match"?"确认关联":"创建草稿并关联"}
    okButtonProps={{disabled}}>{content}</Modal>;
}
