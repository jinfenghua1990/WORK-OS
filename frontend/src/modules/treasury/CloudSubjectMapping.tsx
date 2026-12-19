import { useEffect, useState } from "react";
import { Alert, Button, Modal, Select, Space, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";

type Account = {id:number;code:string;name:string;active:boolean;category:string;side:"debit"|"credit";
  requires_party:boolean;requires_business_line:boolean;requires_project:boolean};
type Subject = {code:string;name:string;category:string;side:string;leaf:string;status:string;auxiliary:string;
  local:Account|null;mapped:Account|null;mapped_cloud_name:string|null};
type Result = {subjects:Subject[];accounts:Account[];local_count:number};

export default function CloudSubjectMapping({entity,canWrite}: {entity?:number;canWrite:boolean}) {
  const [data,setData]=useState<Result>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [selected,setSelected]=useState<Subject>();
  const [accountId,setAccountId]=useState<number>();
  useEffect(()=>{setData(undefined);setError("");},[entity]);
  async function load() {
    if (!entity) return;
    setBusy(true);setError("");setData(undefined);
    try {
      setData(await apiFetch<Result>("/api/v1/tax-integration/cloud-finance/subject-mapping-preview?entity_id="+entity));
    } catch(e) {setError(e instanceof Error?e.message:"科目核对失败");}
    finally {setBusy(false);}
  }
  async function save() {
    if (!entity || !selected || !accountId) return;
    const account=data?.accounts.find(a=>a.id===accountId);
    if (!account) return;
    setBusy(true);setError("");
    try {
      await apiFetch("/api/v1/tax-integration/cloud-finance/subject-mapping",{
        method:"POST",body:JSON.stringify({entity_id:entity,cloud_code:selected.code,cloud_name:selected.name,
          account_id:accountId,account_code:account.code,account_name:account.name,
          account_side:account.side,account_category:account.category,confirmed:true})});
      setSelected(undefined);
      await load();
    } catch(e) {setError(e instanceof Error?e.message:"保存失败");}
    finally {setBusy(false);}
  }
  const matched=data?.subjects.filter(s=>s.local).length ?? 0;
  const mapped=data?.subjects.filter(s=>s.mapped).length ?? 0;
  return <section>
    <Alert type="info" showIcon message="科目编码核对" description="同编码仅表示候选。确认映射前请核对科目名称、余额方向及辅助核算。映射不会生成或过账凭证。" style={{marginBottom:16}}/>
    <Button disabled={!entity||busy} loading={busy} onClick={()=>void load()}>读取并核对科目</Button>
    {error && <Alert type="error" showIcon message={error} style={{marginTop:12}}/>}
    {data && <>
      <p>云端 {data.subjects.length} 个科目，本地 {data.local_count} 个科目，编码相同 {matched} 个，已确认映射 {mapped} 个，待映射 {data.subjects.length-mapped} 个。</p>
      <Table<Subject> rowKey="code" dataSource={data.subjects} pagination={{pageSize:20,showSizeChanger:true}}
        columns={[
          {title:"云端编码",dataIndex:"code"},
          {title:"云端科目",dataIndex:"name"},
          {title:"科目类别",render:(_:unknown,r:Subject)=>({
            "1":"资产","2":"负债","3":"共同","4":"权益","5":"成本","6":"损益",
            "7":"净资产","8":"收入","9":"费用","10":"支出"
          } as Record<string,string>)[r.category] ?? "待核实"},
          {title:"余额方向",render:(_:unknown,r:Subject)=>r.side==="1"?"借":r.side==="2"?"贷":"待核实"},
          {title:"状态",render:(_:unknown,r:Subject)=>r.status==="0"?"启用":r.status==="1"?"停用":"待核实"},
          {title:"辅助核算",dataIndex:"auxiliary"},
          {title:"本地同编码科目",render:(_:unknown,r:Subject)=>r.local ? r.local.name : "—"},
          {title:"已确认映射",render:(_:unknown,r:Subject)=>r.mapped ?
            <Space>{r.mapped.code} {r.mapped.name}
              {(!r.mapped.active || r.mapped_cloud_name!==r.name) && <Tag color="orange">需复核</Tag>}</Space> : "—"},
          {title:"核对状态",render:(_:unknown,r:Subject)=>r.mapped ? <Tag color="green">已映射</Tag> :
            r.local ? <Tag color="blue">同编码，待确认</Tag> : <Tag color="orange">待映射</Tag>},
          {title:"操作",render:(_:unknown,r:Subject)=>canWrite ?
            <Button type="link" disabled={busy} onClick={()=>{setSelected(r);setAccountId(r.mapped?.id || r.local?.id);}}>确认映射</Button> : null}
        ]}/>
    </>}
    <Modal title="确认科目映射" open={!!selected} onCancel={()=>!busy&&setSelected(undefined)}
      onOk={()=>Modal.confirm({title:"确认保存映射？",content:"请确认科目含义、余额方向和辅助核算一致。映射不会自动过账。",onOk:save})}
      okButtonProps={{disabled:!accountId,loading:busy}}>
      <p>云端科目 {selected?.code} {selected?.name}</p>
      <p>云端余额方向 {selected?.side==="1"?"借":selected?.side==="2"?"贷":"待核实"}，辅助核算 {selected?.auxiliary || "未显示"}</p>
      <Select style={{width:"100%"}} showSearch optionFilterProp="label" placeholder="选择本地科目"
        value={accountId} onChange={setAccountId}
        options={(data?.accounts??[]).map(a=>({value:a.id,label:a.code+" "+a.name}))}/>
      {data?.accounts.filter(a=>a.id===accountId).map(a=><p key={a.id}>
        本地余额方向 {a.side==="debit"?"借":"贷"}，类别 {a.category}，
        辅助要求 {[a.requires_party?"往来对象":"",a.requires_business_line?"业务线":"",a.requires_project?"项目":""].filter(Boolean).join("、") || "无"}
      </p>)}
    </Modal>
  </section>;
}
