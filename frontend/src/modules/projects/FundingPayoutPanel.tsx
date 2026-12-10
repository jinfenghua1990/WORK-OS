import { Alert, Button, Card, Form, Input, Modal, Select, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type PartyItem } from "../../shared/api/l1";
import { Details, detailRow, projectBase, type DetailRow } from "./DetailPreviews";
import { FinanceLinkCell } from "./FinanceLinkCell";

const types:Record<string,string>={principal_return:"投入本金退回",profit_distribution:"利润分配"};
const state:Record<string,string>={unmatched:"待核对付款",verified:"银行已核对",invalid:"来源失效，待复核",cancelled:"已取消"};
const msg=(e:unknown)=>e instanceof Error?e.message:String(e);
export function FundingPayoutPanel({row,entityId,canWrite,onUpdated}:{row:DetailRow;entityId:number;canWrite:boolean;onUpdated:()=>void}){
  const [dialog,setDialog]=useState<"bind"|"create"|"cancel"|null>(null);
  const [selected,setSelected]=useState<number|null>(null);
  const [form]=Form.useForm();
  const [parties,setParties]=useState<PartyItem[]>([]);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const payouts=(row.payouts??[]) as DetailRow[];
  const selectedRow=payouts.find(p=>p.id===selected);
  useEffect(()=>{
    if(dialog!=="bind")return;
    let active=true;
    l1Api.parties().then(p=>{if(active)setParties(p.filter(r=>r.is_active&&(r.entity_id===null||r.entity_id===entityId)))}).catch(e=>{if(active)setError(msg(e))});
    return()=>{active=false};
  },[dialog,entityId]);
  function open(kind:"bind"|"create"|"cancel"){
    setError("");form.resetFields();
    if(kind==="create")form.setFieldsValue({kind:"principal_return"});
    setDialog(kind);
  }
  async function save(){
    try{
      const v=await form.validateFields();setBusy(true);setError("");
      const path=dialog==="cancel"?projectBase+"/payouts/"+selected+"/cancel":projectBase+"/fundings/"+row.id+(dialog==="bind"?"/bind-party":"/payouts");
      await apiFetch(path,{method:"POST",body:JSON.stringify(v)});
      setDialog(null);onUpdated();
    }catch(e){setError(msg(e))}finally{setBusy(false)}
  }
  return <Card size="small" title="合作资金退回与分配" style={{marginTop:12}}>
    <Alert showIcon type="info" message="本金与利润分别登记；实际付款只来自财务已审核过账银行流水。请依据真实合作协议确认金额，系统不自动按出资比例分配、不生成凭证。"/>
    <Details row={row} fields={[["principal_return_planned","计划退回本金"],["principal_return_verified","实际退回本金"],["remaining_principal","尚未退回本金"],["profit_distribution_planned","约定利润分配"],["profit_distribution_verified","已核对分配"],["payout_pending_count","待核对笔数"]]}/>
    <Space style={{margin:"12px 0"}} wrap>
      {canWrite&&!row.investor_party_id&&<Button onClick={()=>open("bind")}>绑定合作往来单位</Button>}
      {canWrite&&<Button type="primary" disabled={!row.investor_party_id} onClick={()=>open("create")}>登记本金退回 / 利润分配</Button>}
      {!row.investor_party_id&&<Tag color="orange">未绑定合作往来单位</Tag>}
    </Space>
    <Table<DetailRow> rowKey="id" size="small" dataSource={payouts} onRow={r=>detailRow(()=>setSelected(Number(r.id)))} columns={[
      {title:"类型",dataIndex:"kind",render:v=>types[String(v)]??String(v)},
      {title:"计划金额",dataIndex:"amount"},{title:"计划日期",dataIndex:"planned_on"},
      {title:"核对金额",dataIndex:"verified_amount"},{title:"状态",dataIndex:"finance_state",render:v=><Tag color={v==="verified"?"green":v==="cancelled"?"default":"orange"}>{state[String(v)]??String(v)}</Tag>},
      {title:"操作",render:(_,r)=><Button size="small" onClick={()=>setSelected(Number(r.id))}>详情</Button>}
    ]}/>
    {selectedRow&&<Modal open width={900} title={types[String(selectedRow.kind)]??"合作款付款明细"} onCancel={()=>setSelected(null)} footer={<Button onClick={()=>setSelected(null)}>关闭</Button>}>
      <Details row={{...selectedRow,kind:types[String(selectedRow.kind)]}} fields={[["kind","类型"],["amount","计划金额"],["planned_on","计划日期"],["reason","协议及金额确认依据"],["cancel_reason","取消原因"]]}/>
      {!selectedRow.cancelled_at&&<Card size="small" title="真实付款流水" style={{marginTop:12}}>
        <FinanceLinkCell kind="payout" id={Number(selectedRow.id)} links={(selectedRow.finance_links??[]) as Parameters<typeof FinanceLinkCell>[0]["links"]} state={String(selectedRow.finance_state)} canWrite={canWrite} onUpdated={onUpdated}/>
        {canWrite&&!(selectedRow.finance_links as DetailRow[]|undefined)?.length&&<Button danger size="small" style={{marginTop:8}} onClick={()=>open("cancel")}>取消计划</Button>}
      </Card>}
    </Modal>}
    {dialog&&<Modal key={dialog} open title={dialog==="bind"?"确认合作往来单位":dialog==="create"?"登记合作付款计划":"取消付款计划"} onCancel={()=>{if(!busy)setDialog(null)}} onOk={()=>void save()} confirmLoading={busy}>
      {error&&<Alert type="error" showIcon message={error}/>}
      <Form form={form} layout="vertical">
        {dialog==="bind"?<>
          <Alert type="warning" message="如已有到账流水，其财务科目分配必须明确对应此往来单位。绑定后不能随意更换。"/>
          <Form.Item name="party_id" label="真实往来单位" rules={[{required:true}]}><Select showSearch optionFilterProp="label" options={parties.map(p=>({value:p.id,label:p.code+" · "+p.name}))}/></Form.Item>
        </>:<>
          {dialog==="create"&&<>
            <Form.Item name="kind" label="付款用途" rules={[{required:true}]}><Select options={Object.entries(types).map(([value,label])=>({value,label}))}/></Form.Item>
            <Form.Item name="amount" label="协议确认金额" rules={[{required:true}]}><Input inputMode="decimal" placeholder="0.00"/></Form.Item>
            <Form.Item name="planned_on" label="计划付款日期" rules={[{required:true}]}><Input type="date"/></Form.Item>
          </>}
          <Form.Item name="reason" label={dialog==="cancel"?"取消原因":"合作协议及财务确认依据"} rules={[{required:true,whitespace:true}]}><Input.TextArea rows={4} maxLength={500}/></Form.Item>
        </>}
      </Form>
    </Modal>}
  </Card>;
}
