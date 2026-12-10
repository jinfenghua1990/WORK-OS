import { Alert, Button, Card, Form, Input, Modal, Select, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { detailRow, projectBase } from "./DetailPreviews";
import { FundingSettlement } from "./FundingSettlement";

type Base={id:number;entity_id:number;entity_name:string;currency:string;project_no:string;name:string;status:string};
type Money={committed_amount:string;verified_amount:string;verified_outstanding:string;principal_return_verified:string;remaining_principal:string;profit_distribution_planned:string;profit_distribution_verified:string;verified_cooperation_net_cash:string;funding_count:number;issue_count:number};
type Project=Base&Money&{accounting_profit:string|null;accounting_currency:string;unallocated_profit_limit:string|null;can_confirm:boolean};
type Total=Money&{entity_id:number;entity_name:string;currency:string;project_count:number};
type Report={projects:Project[];totals:Total[];creatable_projects:Base[]};
const moneyCols=[["committed_amount","认缴投入"],["verified_amount","真实到账"],["verified_outstanding","未到账认缴"],["principal_return_verified","已退本金"],["remaining_principal","未退本金"],["profit_distribution_planned","约定利润分配"],["profit_distribution_verified","已核对利润分配"],["verified_cooperation_net_cash","合作资金净流入"]].map(([dataIndex,title])=>({dataIndex,title}));
const states:Record<string,string>={preparing:"筹备",executing:"执行中",closing:"结算中",settled:"已结清",archived:"已归档",cancelled:"取消"};
const msg=(e:unknown)=>e instanceof Error?e.message:String(e);

export function CooperationOverview(){
  const [report,setReport]=useState<Report|null>(null);
  const [revision,refresh]=useState(0);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  const [selected,setSelected]=useState<Project|null>(null);
  const [creating,setCreating]=useState(false);
  const [saving,setSaving]=useState(false);
  const [createError,setCreateError]=useState("");
  const [form]=Form.useForm();
  useEffect(()=>{
    const c=new AbortController();setError("");setLoading(true);
    apiFetch<Report>(projectBase+"/cooperation-overview",{signal:c.signal})
      .then(r=>{if(!c.signal.aborted)setReport(r)})
      .catch(e=>{if(!c.signal.aborted)setError(msg(e))})
      .finally(()=>{if(!c.signal.aborted)setLoading(false)});
    return()=>c.abort();
  },[revision]);
  async function create(){
    try{
      const {project_id,...v}=await form.validateFields();setSaving(true);setCreateError("");
      await apiFetch(projectBase+"/projects/"+project_id+"/fundings",{method:"POST",body:JSON.stringify({...v,receipts:[]})});
      setCreating(false);refresh(n=>n+1);
    }catch(e){setCreateError(msg(e))}finally{setSaving(false)}
  }
  return <Card size="small" title="合作资金总览 · 累计" style={{marginTop:12}}>
    <Alert type="info" showIcon message="独立于上方损益期间筛选。只汇总真实核对资金，按经营主体和业务币种分列，不和经营收入费用混算。"/>
    {error&&<Alert type="error" message={error}/>}
    <Space wrap style={{margin:"12px 0"}}>
      {!!report?.creatable_projects.length&&<Button type="primary" onClick={()=>{form.resetFields();setCreateError("");setCreating(true)}}>新建合作资金</Button>}
      <Button loading={loading} onClick={()=>refresh(n=>n+1)}>刷新合作资金</Button>
    </Space>
    <Table<Total> size="small" loading={loading} pagination={false} rowKey={r=>r.entity_id+":"+r.currency} dataSource={report?.totals??[]} scroll={{x:1200}}
      columns={[{title:"经营主体",dataIndex:"entity_name"},{title:"币种",dataIndex:"currency"},{title:"会议数",dataIndex:"project_count"},...moneyCols,{title:"待复核事项",dataIndex:"issue_count"}]}/>
    <h4 style={{marginTop:16}}>合作会议明细</h4>
    <Table<Project> size="small" loading={loading} rowKey="id" dataSource={report?.projects??[]} onRow={r=>detailRow(()=>setSelected(r))} scroll={{x:1820}}
      columns={[{title:"经营主体",dataIndex:"entity_name"},{title:"会议编号",dataIndex:"project_no"},{title:"会议名称",dataIndex:"name"},{title:"币种",dataIndex:"currency"},
        ...moneyCols,{title:"账面利润（累计）",render:(_,r)=>r.accounting_profit===null?"未确认":r.accounting_profit+" "+r.accounting_currency},
        {title:"账面未列入计划利润上限",render:(_,r)=>r.unallocated_profit_limit??"未确认"},
        {title:"结算状态",render:(_,r)=><Tag color={r.issue_count?"orange":r.status==="settled"?"green":"default"}>{r.issue_count?states[r.status]+" · 待复核":states[r.status]??r.status}</Tag>},
        {title:"操作",fixed:"right",render:(_,r)=><Button size="small" onClick={()=>setSelected(r)}>详情</Button>}]}/>
    {selected&&<Modal open title={selected.project_no+" · "+selected.name} width={1150} footer={<Button onClick={()=>setSelected(null)}>关闭</Button>} onCancel={()=>setSelected(null)}>
      <FundingSettlement key={selected.id} projectId={selected.id} canConfirm={selected.can_confirm} onConfirmed={()=>refresh(n=>n+1)}/>
    </Modal>}
    {creating&&<Modal open title="新建会议合作资金" onCancel={()=>{if(!saving)setCreating(false)}} onOk={()=>void create()} confirmLoading={saving}>
      <Alert type="info" message="这里只登记认缴，真实到账随后由财务核对银行流水。"/>
      {createError&&<Alert type="error" message={createError}/>}
      <Form form={form} layout="vertical">
        <Form.Item name="project_id" label="所属会议" rules={[{required:true}]}><Select showSearch optionFilterProp="label" options={(report?.creatable_projects??[]).map(p=>({value:p.id,label:p.entity_name+" · "+p.project_no+" · "+p.name}))}/></Form.Item>
        <Form.Item name="investor_name" label="合作人" rules={[{required:true,whitespace:true}]}><Input maxLength={128}/></Form.Item>
        <Form.Item name="committed_amount" label="认缴投入金额" rules={[{required:true,validator:(_,v)=>Number(v)>0?Promise.resolve():Promise.reject(new Error("金额必须大于零"))}]}><Input inputMode="decimal"/></Form.Item>
        <Form.Item name="share_note" label="合作协议 / 分配约定"><Input.TextArea rows={3}/></Form.Item>
      </Form>
    </Modal>}
  </Card>;
}
