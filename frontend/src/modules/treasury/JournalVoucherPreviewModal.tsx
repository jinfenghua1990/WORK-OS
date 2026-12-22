import { Alert, Descriptions, Modal, Spin, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch, ApiError } from "../../shared/api/client";
import type { JournalEntryItem, JournalLineItem } from "../../shared/api/l2";

export function JournalVoucherPreviewModal({ entryId, entityId, period, onClose, embedded=false }: {
  entryId:number|null; entityId?:number; period?:string|null; onClose?:()=>void; embedded?:boolean
}) {
  const [entry,setEntry] = useState<JournalEntryItem|null>(null);
  const [error,setError] = useState("");
  const [loading,setLoading] = useState(false);
  useEffect(()=>{
    let active=true;
    setEntry(null); setError("");
    if(entryId===null){setLoading(false);return;}
    setLoading(true);
    const qs = entityId ? `?entity_id=${entityId}` : "";
    apiFetch<JournalEntryItem>(`/api/v1/ledger/journals/${entryId}${qs}`)
      .catch(async e=>{
        if(!(e instanceof ApiError)||![404,405].includes(e.status)||!entityId||!period)throw e;
        const entries=await apiFetch<JournalEntryItem[]>(`/api/v1/ledger/journals?entity_id=${entityId}&period_ym=${encodeURIComponent(period)}&limit=500`);
        const found=entries.find(v=>v.id===entryId);
        if(!found)throw e;
        return found;
      })
      .then(r=>{if(active)setEntry(r);})
      .catch(e=>{if(active)setError(e instanceof Error?e.message:"凭证加载失败");})
      .finally(()=>{if(active)setLoading(false);});
    return ()=>{active=false;};
  },[entryId,entityId,period]);
  const status=entry?.status;
  const content=<div style={{overflowX:"auto"}}>
    {loading?<Spin/>:error?<Alert type="error" showIcon message={error}/>:entry&&<>
      <Descriptions size="small" bordered column={2} items={[
        {key:"no",label:"凭证号",children:entry.entry_no},
        {key:"date",label:"日期",children:entry.entry_date},
        {key:"status",label:"状态",children:<Tag color={status==="posted"?"green":"blue"}>{status==="posted"?"已过账":status==="reversed"?"已冲销":"草稿"}</Tag>},
        {key:"period",label:"期间",children:entry.period_ym},
        {key:"memo",label:"摘要",span:2,children:entry.description},
      ]}/>
      <Table<JournalLineItem> style={{marginTop:16}} size="small" rowKey="id" pagination={false}
        dataSource={entry.lines} columns={[
          {title:"序号",dataIndex:"line_no",width:60},
          {title:"摘要",dataIndex:"memo"},
          {title:"会计科目",render:(_,l)=>`${l.account_code??""} ${l.account_name??""}`},
          {title:"借方",dataIndex:"base_debit",align:"right"},
          {title:"贷方",dataIndex:"base_credit",align:"right"},
        ]} summary={()=> <Table.Summary.Row>
          <Table.Summary.Cell index={0} colSpan={3}>合计</Table.Summary.Cell>
          <Table.Summary.Cell index={3} align="right">{entry.total_base_debit}</Table.Summary.Cell>
          <Table.Summary.Cell index={4} align="right">{entry.total_base_credit}</Table.Summary.Cell>
        </Table.Summary.Row>}/>
    </>}
  </div>;
  return embedded?content:<Modal open={entryId!==null} onCancel={onClose} title="关联记账凭证" width={850} centered footer={null} destroyOnClose>{content}</Modal>;
}
