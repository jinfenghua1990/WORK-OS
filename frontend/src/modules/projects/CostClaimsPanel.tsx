import { Alert, Button, Form, Input, Modal, Select, Space, Table, Tag, Tabs } from "antd";
import { useEffect, useState } from "react";
import { detailRow, projectBase, ScopedInvoicePreview } from "./DetailPreviews";
import { apiFetch } from "../../shared/api/client";
import type { UserProfile } from "../../shared/api/l1";

const base="/api/v1/projects/exhibitions/cost-claims";
const bridge="/api/v1/business-bridge";
type Kind="team"|"personal";
type Person={id:number;name:string;can_receive:boolean};
type Pool={id:number;invoice_no:string;issue_date:string;counterparty_name:string;net:string;tax:string;currency:string;is_red:boolean};
type Claimed={claim_id:number;allocation_id:number;target_id:number;invoice_no:string;issue_date:string;counterparty_name:string;net:string;tax:string;total:string;currency:string;purpose:string|null;payer_type:string|null;payer_user_name:string|null;reimbursement_intent:string|null;reimbursement_state:string;reimbursement_amount?:string;advance_no?:string;is_red:boolean};
const message=(e:unknown)=>e instanceof Error?e.message:String(e);
const payerNames:Record<string,string>={company:"公司支付",project_fund:"项目资金支付",employee:"个人垫付",other:"其他支付"};
const intentNames:Record<string,string>={none:"无需报销",pending:"待报销",self_paid:"个人承担、不报销"};
const stateNames:Record<string,string>={not_requested:"无需报销",self_paid:"个人承担、不报销",needs_payer_review:"待财务确认垫付人",awaiting_submission:"待提交财务",pending_approval:"财务待审核",awaiting_payment:"已过账待支付",partial_settlement:"整单部分核销",partial_invoice:"发票部分金额已报销",reimbursed:"已核销报销",invalid:"来源异常，待核验",red_offset:"红字冲减"};
const opts=(r:Record<string,string>)=>Object.entries(r).map(([value,label])=>({value,label}));

export function CostClaimsPanel({entity,line,canWrite,user}:{entity:number;line:number;canWrite:boolean;user:UserProfile}){
  const [kind,setKind]=useState<Kind>("team");
  const [person,setPerson]=useState(user.id);
  const [people,setPeople]=useState<Person[]>([]);
  const [pool,setPool]=useState<Pool[]>([]);
  const [records,setRecords]=useState<Claimed[]>([]);
  const [pick,setPick]=useState<number[]>([]);
  const [cursor,setCursor]=useState(0);
  const [archiveCursor,setArchiveCursor]=useState(0);
  const [revision,setRevision]=useState(0);
  const [busy,setBusy]=useState(false);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [preview,setPreview]=useState<string|null>(null);
  const [claimOpen,setClaimOpen]=useState(false);
  const [release,setRelease]=useState<Claimed|null>(null);
  const [releaseReason,setReleaseReason]=useState("");
  const [form]=Form.useForm();
  const payer=Form.useWatch("payer_type",form);
  const finance=user.roles.some(r=>["owner","finance_approver","finance_clerk"].includes(r));
  const canReceive=canWrite&&(kind==="team"||person===user.id||user.roles.includes("owner"));
  useEffect(()=>{
    let alive=true;
    apiFetch<Person[]>(base+"/people?entity_id="+entity).then(x=>{if(alive)setPeople(x)}).catch(e=>{if(alive)setError(message(e))});
    return()=>{alive=false};
  },[entity]);
  useEffect(()=>{
    let alive=true;setBusy(true);setError("");setPick([]);setPool([]);setRecords([]);
    const q="entity_id="+entity+"&kind="+kind+"&after_id="+archiveCursor+(kind==="personal"?"&person_user_id="+person:"");
    Promise.all([
      apiFetch<Claimed[]>(base+"?"+q),
      canReceive?apiFetch<Pool[]>(bridge+"/project/inbox?entity_id="+entity+"&business_line_id="+line+"&claim=unclaimed&after_id="+cursor):Promise.resolve([] as Pool[])
    ]).then(([a,b])=>{if(alive){setRecords(a);setPool(b)}}).catch(e=>{if(alive)setError(message(e))}).finally(()=>{if(alive)setBusy(false)});
    return()=>{alive=false};
  },[entity,line,kind,person,cursor,archiveCursor,revision,canReceive]);
  function refresh(){setRevision(x=>x+1)}
  async function claim(){
    try{
      const v=await form.validateFields();
      setSaving(true);setError("");
      await apiFetch(base,{method:"POST",body:JSON.stringify({entity_id:entity,kind,person_user_id:kind==="personal"?person:null,
        allocation_ids:pick,purpose:v.purpose,reason:v.reason,payer_type:v.payer_type,
        payer_user_id:v.payer_type==="employee"?v.payer_user_id:null,reimbursement_intent:v.payer_type==="employee"?v.reimbursement_intent:"none"})});
      setClaimOpen(false);setPick([]);refresh();
    }catch(e){setError(message(e))}finally{setSaving(false)}
  }
  async function releaseClaim(){
    if(!release||!releaseReason.trim())return;
    setSaving(true);setError("");
    try{
      await apiFetch(bridge+"/project/allocations/"+release.allocation_id+"/release",{method:"POST",body:JSON.stringify({entity_id:entity,business_line_id:line,target_id:release.target_id,reason:releaseReason.trim()})});
      setRelease(null);refresh();
    }catch(e){setError(message(e))}finally{setSaving(false)}
  }
  const archivePath=(r:Claimed)=>base+"/"+r.claim_id+"/preview";
  const poolPath=(r:Pool)=>projectBase+"/invoice-pool/"+r.id+"/preview";
  const common=[{title:"发票号码",dataIndex:"invoice_no"},{title:"日期",dataIndex:"issue_date"},{title:"往来单位",dataIndex:"counterparty_name"},{title:"币种",dataIndex:"currency"},{title:"未税",dataIndex:"net"},{title:"税额",dataIndex:"tax"}];
  return <section>
    <Alert type="info" showIcon message="会议、团队公共和个人归属共用会务发票池，同一分配只能领取一次。个人归属与付款人独立；领取仅登记业务用途，不生成会计凭证或费用账。"/>
    <Tabs activeKey={kind} onChange={k=>{setKind(k as Kind);setCursor(0);setArchiveCursor(0)}} items={[{key:"team",label:"团队公共发票"},{key:"personal",label:"个人发票档案"}]}/>
    {error&&<Alert type="error" message={error} closable onClose={()=>setError("")}/>}
    <Space style={{margin:"8px 0"}} wrap>
      {kind==="personal"&&<Select style={{width:200}} value={person} onChange={v=>{setPerson(v);setArchiveCursor(0)}} options={people.filter(p=>finance||p.id===user.id).map(p=>({value:p.id,label:p.name+(p.id===user.id?"（本人）":"")}))}/>}
      <Button onClick={refresh}>刷新</Button>
      <Button disabled={!archiveCursor||busy} onClick={()=>setArchiveCursor(0)}>档案首页</Button>
      <Button disabled={records.length<100||busy} onClick={()=>setArchiveCursor(records[records.length-1].claim_id)}>下一批档案</Button>
    </Space>
    <Alert type="info" message="个人垫付需报销的发票，财务在资金费用中办理个人预支报销，并在团队费用登记中核对垫付人与报销明细；仅有同票报销单不自动认定该人员已报销。" style={{marginBottom:8}}/>
    <Table<Claimed> rowKey="claim_id" size="small" loading={busy} dataSource={records} onRow={r=>detailRow(()=>setPreview(archivePath(r)))} columns={[
      ...common,{title:"含税领取",dataIndex:"total"},{title:"费用用途",dataIndex:"purpose"},
      {title:"付款来源",render:(_,r)=>payerNames[r.payer_type??""]??"待核验"},{title:"付款人",dataIndex:"payer_user_name"},
      {title:"是否报销",render:(_,r)=>intentNames[r.reimbursement_intent??""]??"待核验"},
      {title:"财务实际状态",render:(_,r)=><><Tag color={r.reimbursement_state==="reimbursed"?"green":r.reimbursement_state==="invalid"?"red":"default"}>{stateNames[r.reimbursement_state]??r.reimbursement_state}</Tag>{r.reimbursement_amount&&<span>{r.reimbursement_amount} {r.currency}</span>}{r.advance_no&&<div>报销单 {r.advance_no}</div>}</>},
      {title:"操作",render:(_,r)=><Space><Button size="small" onClick={()=>setPreview(archivePath(r))}>预览</Button>{(canReceive||finance)&&<Button size="small" onClick={()=>{setRelease(r);setReleaseReason("");setError("")}}>撤回领取</Button>}</Space>}
    ]}/>
    {canReceive&&<><h4>会务待领取发票池</h4>
      <Space style={{marginBottom:8}}><Button type="primary" disabled={!pick.length||busy} onClick={()=>{form.resetFields();form.setFieldsValue({payer_type:"company",reimbursement_intent:"none"});setClaimOpen(true)}}>领取选中 {pick.length} 张</Button><Button disabled={!cursor||busy} onClick={()=>setCursor(0)}>首页</Button><Button disabled={pool.length<100||busy} onClick={()=>setCursor(pool[pool.length-1].id)}>下一批</Button></Space>
      <Table<Pool> rowKey="id" size="small" loading={busy} dataSource={pool} onRow={r=>detailRow(()=>setPreview(poolPath(r)))} rowSelection={{selectedRowKeys:pick,onChange:keys=>setPick(keys.map(Number))}} columns={[...common,{title:"票据类型",render:(_,r)=>r.is_red?<Tag color="red">红冲</Tag>:"蓝票"},{title:"操作",render:(_,r)=><Button size="small" onClick={()=>setPreview(poolPath(r))}>预览</Button>}]}/>
    </>}
    {preview&&<ScopedInvoicePreview key={preview} path={preview} close={()=>setPreview(null)}/>}
    <Modal open={claimOpen} title={kind==="team"?"领取至会务团队公共费用":"领取至个人费用档案"} onCancel={()=>{if(!saving)setClaimOpen(false)}} onOk={()=>void claim()} confirmLoading={saving} destroyOnClose>
      <Alert type="info" message="本批发票使用同一付款信息；红票继承原蓝票用途，不允许另设归属。"/>
      {error&&<Alert type="error" message={error}/>}
      <Form form={form} layout="vertical">
        <Form.Item name="purpose" label="费用用途" rules={[{required:true}]}><Input maxLength={300}/></Form.Item>
        <Form.Item name="payer_type" label="实际付款来源" rules={[{required:true}]}><Select options={opts(payerNames)}/></Form.Item>
        {payer==="employee"&&<>
          <Form.Item name="payer_user_id" label="真实垫付人（不一定是归属人员）" rules={[{required:true}]}><Select options={people.map(p=>({value:p.id,label:p.name}))}/></Form.Item>
          <Form.Item name="reimbursement_intent" label="报销要求" rules={[{required:true,validator:(_,v)=>["pending","self_paid"].includes(v)?Promise.resolve():Promise.reject(new Error("请选择是否报销"))}]}><Select options={opts({pending:"需要报销",self_paid:"个人承担、不报销"})}/></Form.Item>
        </>}
        <Form.Item name="reason" label="领取依据" rules={[{required:true}]}><Input.TextArea maxLength={500}/></Form.Item>
      </Form>
    </Modal>
    <Modal open={!!release} title="撤回发票领取" onCancel={()=>{if(!saving)setRelease(null)}} onOk={()=>void releaseClaim()} confirmLoading={saving} okButtonProps={{disabled:!releaseReason.trim()}}>
      <Alert type="warning" message="发票回到会务待领取池，历史保留；已报销或已关账票据不得直接撤回。"/>
      {error&&<Alert type="error" message={error}/>}<Input.TextArea value={releaseReason} onChange={e=>setReleaseReason(e.target.value)} placeholder="撤回原因" maxLength={500}/>
    </Modal>
  </section>
}
