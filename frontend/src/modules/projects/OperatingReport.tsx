import { Alert, Button, Card, Input, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";

type Row=Record<string,string|number|null>;
type Report={
  accounting:{period:string|null;currency:string;revenue:string|null;expense:string|null;profit:string|null;line_count:number;accounts:Row[]};
  reconciliation:{currency:string;contracts:Row[];invoices:Row[];expense_invoices?:Row[];unmatched_verified_payments:{in:string;out:string};issues:Record<string,number>};
};
const fields=(pairs:[string,string][])=>pairs.map(([dataIndex,title])=>({dataIndex,title,render:(v:unknown)=>v===null||v===undefined?"—":String(v)}));
const status:Record<string,string>={draft:"草稿",signed:"已签订",performing:"履行中",completed:"已完成",terminated:"已终止"};
const labels:Record<string,string>={unverified_payment:"未核对收付款",unmatched_payment:"未归合同或方向不符的已核对收付款",unmatched_invoice:"未归合同或方向/币种不符的发票领取",void_claim:"作废票领取（已排除）"};

export function OperatingReport({projectId}:{projectId:number}){
  const [period,setPeriod]=useState("");
  const [query,setQuery]=useState("");
  const [revision,refresh]=useState(0);
  const [report,setReport]=useState<Report|null>(null);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    setReport(null);setError("");setLoading(true);
    apiFetch<Report>("/api/v1/projects/exhibitions/projects/"+projectId+"/operating-report"+(query?"?period="+encodeURIComponent(query):""),{signal:controller.signal})
      .then(r=>{if(!controller.signal.aborted)setReport(r)})
      .catch(e=>{if(!controller.signal.aborted)setError(e instanceof Error?e.message:String(e))})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false)});
    return()=>controller.abort();
  },[projectId,query,revision]);
  const a=report?.accounting,r=report?.reconciliation;
  return <Space direction="vertical" size="middle" style={{width:"100%"}}>
    <Space wrap><Input type="month" value={period} onChange={e=>setPeriod(e.target.value)} aria-label="总账期间" style={{width:170}}/>
      <Button onClick={()=>{setQuery(period);refresh(n=>n+1)}} loading={loading}>查询总账期间</Button>
      <Button onClick={()=>{setPeriod("");setQuery("");refresh(n=>n+1)}}>全部期间</Button></Space>
    {error&&<Alert type="error" message={error} showIcon/>}
    <Card title={"总账项目核算 · "+(query||"全部期间")} loading={loading} size="small">
      <Alert type={a?.line_count?"info":"warning"} showIcon message={a?.line_count?"仅汇总本主体、本业务线、本项目已过账损益行，含原凭证及跨期冲销。":"暂无已过账项目损益行；不能据此认定项目利润为零。"} description="合同、投入款、票面金额、手工费用及资金流水均不直接成为利润。未注明项目的总账行不自动归集。"/>
      {a&&<><Space wrap style={{margin:"12px 0"}}>{[["已确认收入",a.revenue],["已确认成本费用",a.expense],["已归属损益净额",a.profit]].map(([title,value])=><Card key={title} size="small"><div>{title}</div><strong>{value??"未确认"} {value!==null?a.currency:""}</strong></Card>)}</Space>
      <Table rowKey="code" size="small" dataSource={a.accounts} columns={[...fields([["code","科目编号"],["name","会计科目"]]),{title:"性质",dataIndex:"category",render:v=>v==="revenue"?"收入":"成本费用"},...fields([["debit","借方"],["credit","贷方"],["net","净额"]])]} /></>}
    </Card>
    {r&&<>
      <Card title={"合同累计执行核对（"+r.currency+"）"} size="small">
        <Alert type="info" message="合同金额为业务含税约定；只统计有效财务关联的实际收付款及已领取并归入合同的同币种发票。差额不是会计应收应付余额，负值表示超额。草稿/终止合同不计算差额。"/>
        <Table size="small" rowKey="id" scroll={{x:1200}} dataSource={r.contracts} columns={[...fields([["contract_no","合同编号"],["name","合同名称"]]),{title:"合同类型",dataIndex:"contract_role_label"},{title:"补充协议归属",dataIndex:"parent_contract_no"},{title:"方向",dataIndex:"direction",render:v=>v==="income"?"收入":"支出"},{title:"状态",dataIndex:"status",render:v=><Tag>{status[String(v)]??String(v)}</Tag>},...fields([["gross_amount","合同金额"],["invoice_gross","已归合同含税票额"],["verified_payment","已核对收付"],["contract_invoice_gap","合同开票差额"],["contract_payment_gap","合同收付差额"]])]} />
      </Card>
      <Card title="项目累计发票与待核对事项" size="small">
        <Table size="small" rowKey={v=>String(v.direction)+String(v.currency)} dataSource={r.invoices} pagination={false} columns={[{title:"发票方向",dataIndex:"direction",render:v=>v==="input"?"取得":"开具"},...fields([["currency","币种"],["count","领取笔数"],["net","未税净额"],["tax","税额"],["gross","含税净额"]])]} />
        {r.expense_invoices?.length? <><h4>已关联费用事项的取得发票</h4><Table size="small" rowKey="expense_id" dataSource={r.expense_invoices} columns={fields([["description","费用事项"],["count","发票张数"],["net","未税"],["tax","税额"],["gross","含税"]])}/></>:null}
        <p>未归合同或方向不符的已核对收款：{r.unmatched_verified_payments.in} {r.currency}；付款：{r.unmatched_verified_payments.out} {r.currency}</p>
        <Space wrap>{Object.entries(r.issues).map(([key,value])=><Tag key={key} color={value?"orange":"default"}>{labels[key]??key}：{value}</Tag>)}</Space>
      </Card>
    </>}
  </Space>
}
