import { Alert, Button, Card, Col, Input, Row as AntRow, Select, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { FundingSettlement } from "./FundingSettlement";

type Row=Record<string,string|number|null>;
type Report={
  accounting:{period:string|null;currency:string;revenue:string|null;expense:string|null;profit:string|null;line_count:number;accounts:Row[]};
  reconciliation:{currency:string;contracts:Row[];invoices:Row[];expense_invoices?:Row[];unmatched_verified_payments:{in:string;out:string};issues:Record<string,number>;contract_totals?:Record<string,Row>;issue_details?:Row[]};
};
type Settlement={project:{budget_currency?:string};figures:Record<string,string|null>;expense_followup:{total:string;company_paid:string;company_due:string;personal_advance:string;personal_reimbursed:string;personal_due:string;pending_people_count:number;pending_reimbursements:Row[];categories:Row[]}};
const fields=(pairs:[string,string][])=>pairs.map(([dataIndex,title])=>({dataIndex,title,render:(v:unknown)=>v===null||v===undefined?"—":String(v)}));
const status:Record<string,string>={draft:"草稿",signed:"已签订",performing:"履行中",completed:"已完成",terminated:"已终止"};
const labels:Record<string,string>={unverified_payment:"未核对收付款",unmatched_payment:"未归合同或方向不符的已核对收付款",unmatched_invoice:"未归合同或方向/币种不符的发票领取",inactive_contract:"未生效 / 终止合同仍有财务记录",void_claim:"作废票领取（已排除）"};

export function OperatingReport({projectId,canConfirm=false,onConfirmed=()=>{}}:{projectId:number;canConfirm?:boolean;onConfirmed?:()=>void}){
  const [period,setPeriod]=useState("");
  const [query,setQuery]=useState("");
  const [revision,refresh]=useState(0);
  const [report,setReport]=useState<Report|null>(null);
  const [settlement,setSettlement]=useState<Settlement|null>(null);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  const [issueFilter,setIssueFilter]=useState<string>();
  useEffect(()=>{
    const controller=new AbortController();
    setReport(null);setSettlement(null);setError("");setLoading(true);
    Promise.all([
      apiFetch<Report>("/api/v1/projects/exhibitions/projects/"+projectId+"/operating-report"+(query?"?period="+encodeURIComponent(query):""),{signal:controller.signal}),
      apiFetch<Settlement>("/api/v1/projects/exhibitions/projects/"+projectId+"/settlement",{signal:controller.signal}),
    ])
      .then(([r,s])=>{if(!controller.signal.aborted){setReport(r);setSettlement(s)}})
      .catch(e=>{if(!controller.signal.aborted)setError(e instanceof Error?e.message:String(e))})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false)});
    return()=>controller.abort();
  },[projectId,query,revision]);
  const a=report?.accounting,r=report?.reconciliation, f=settlement?.expense_followup;
  const m=(value:unknown)=>value==null?"未确认":String(value);
  return <Space direction="vertical" size="middle" style={{width:"100%"}}>
    <Space wrap><Input type="month" value={period} onChange={e=>setPeriod(e.target.value)} aria-label="总账期间" style={{width:170}}/>
      <Button onClick={()=>{setQuery(period);refresh(n=>n+1)}} loading={loading}>查询总账期间</Button>
      <Button onClick={()=>{setPeriod("");setQuery("");refresh(n=>n+1)}}>全部期间</Button></Space>
    {error&&<Alert type="error" message={error} showIcon/>}
    {settlement&&<Card title="项目收支与待办核对" size="small" loading={loading}>
      <AntRow gutter={[8,8]}>{[
        ["收入合同总额",settlement.figures.contract_income],["已收款",settlement.figures.payments_in],["待收款",settlement.figures.receivables],
        ["支出总额",f?.total],["公司已付款",f?.company_paid],["待公司付款",f?.company_due],
        ["个人垫付",f?.personal_advance],["已报销",f?.personal_reimbursed],["待个人报销",f?.personal_due],
        ["未完成报销人数",String(f?.pending_people_count??0)+" 人"],
      ].map(([title,value])=><Col key={title} xs={12} sm={8} lg={4}><Card size="small"><div>{title}</div><strong>{title==="未完成报销人数"?String(value):m(value)+(value==null?"":" "+String(settlement.project.budget_currency??r?.currency??"CNY"))}</strong></Card></Col>)}</AntRow>
      <Alert style={{marginTop:10}} type="info" showIcon message="金额按合同、登记支出和已核对资金分别统计；个人报销是支出的结算，不会再次计入费用。会计利润只以下方总账已过账损益为准。"/>
      {!!f?.categories.length&&<><h4>费用类别汇总</h4><Table<Row> size="small" pagination={false} rowKey="category" dataSource={f.categories} columns={fields([["category","费用类别"],["amount","支出合计"],["company_amount","非个人垫付"],["personal_amount","个人垫付"]])}/></>}
      {!!f?.pending_reimbursements.length&&<><h4>待报销明细（{f.pending_people_count} 人）</h4><Table<Row> size="small" rowKey="expense_id" pagination={{pageSize:8}} dataSource={f.pending_reimbursements} columns={fields([["incurred_on","发生日期"],["description","费用事项"],["payer_user_name","垫付人"],["amount","费用金额"],["pending_amount","待报销金额"],["finance_state","处理状态"]])}/></>}
      {!f?.pending_reimbursements.length&&<Alert style={{marginTop:10}} type="success" message="当前没有未完成的个人报销事项。"/>}
    </Card>}
    <Card title={"总账项目核算 · "+(query||"全部期间")} loading={loading} size="small">
      <Alert type={a?.line_count?"info":"warning"} showIcon message={a?.line_count?"仅汇总本主体、本业务线、本项目已过账损益行，含原凭证及跨期冲销。":"暂无已过账项目损益行；不能据此认定项目利润为零。"} description="合同、投入款、票面金额、手工费用及资金流水均不直接成为利润。未注明项目的总账行不自动归集。"/>
      {a&&<><Space wrap style={{margin:"12px 0"}}>{[["已确认收入",a.revenue],["已确认成本费用",a.expense],["已归属损益净额",a.profit]].map(([title,value])=><Card key={title} size="small"><div>{title}</div><strong>{value??"未确认"} {value!==null?a.currency:""}</strong></Card>)}</Space>
      <Table rowKey="code" size="small" dataSource={a.accounts} columns={[...fields([["code","科目编号"],["name","会计科目"]]),{title:"性质",dataIndex:"category",render:v=>v==="revenue"?"收入":"成本费用"},...fields([["debit","借方"],["credit","贷方"],["net","净额"]])]} /></>}
    </Card>
    {r&&<>
      <Card title={"合同累计执行核对（"+r.currency+"）"} size="small">
        <Alert type="info" message="合同金额为业务含税约定；只统计有效财务关联的实际收付款及已领取并归入合同的同币种发票。差额不是会计应收应付余额，负值表示超额。草稿/终止合同不计算差额。"/>
        {r.contract_totals&&<Table size="small" pagination={false} rowKey="direction" scroll={{x:1000}}
          dataSource={Object.entries(r.contract_totals).map(([key,value])=>({...value,direction:key}))}
          columns={[{title:"合同方向",dataIndex:"direction",render:v=>v==="income"?"收入合同":"支出合同"},
            ...fields([["count","有效合同数"],["contract_amount","合同金额"],["invoice_amount","已归合同票额"],["verified_payment","已核对收付"],["payment_remaining","待收 / 待付"],["payment_excess","超收 / 超付"],["invoice_remaining","待开 / 待取得"],["invoice_excess","超额票面"]])]} />}
        <p>汇总仅含已签订、履行中、已完成合同；逐合同累计待收、待付和超额，互不抵消。</p>
        <Table size="small" rowKey="id" scroll={{x:1200}} dataSource={r.contracts} columns={[...fields([["contract_no","合同编号"],["name","合同名称"]]),{title:"合同类型",dataIndex:"contract_role_label"},{title:"补充协议归属",dataIndex:"parent_contract_no"},{title:"方向",dataIndex:"direction",render:v=>v==="income"?"收入":"支出"},{title:"状态",dataIndex:"status",render:v=><Tag>{status[String(v)]??String(v)}</Tag>},...fields([["gross_amount","合同金额"],["invoice_gross","已归合同含税票额"],["verified_payment","已核对收付"],["contract_invoice_gap","合同开票差额"],["contract_payment_gap","合同收付差额"]])]} />
      </Card>
      <Card title="项目累计发票与待核对事项" size="small">
        <Table size="small" rowKey={v=>String(v.direction)+String(v.currency)} dataSource={r.invoices} pagination={false} columns={[{title:"发票方向",dataIndex:"direction",render:v=>v==="input"?"取得":"开具"},...fields([["currency","币种"],["count","领取笔数"],["net","未税净额"],["tax","税额"],["gross","含税净额"]])]} />
        {r.expense_invoices?.length? <><h4>已关联费用事项的取得发票</h4><Table size="small" rowKey="expense_id" dataSource={r.expense_invoices} columns={fields([["description","费用事项"],["count","发票张数"],["net","未税"],["tax","税额"],["gross","含税"]])}/></>:null}
        <p>未归合同或方向不符的已核对收款：{r.unmatched_verified_payments.in} {r.currency}；付款：{r.unmatched_verified_payments.out} {r.currency}</p>
        <Space wrap>{Object.entries(r.issues).map(([key,value])=><Tag key={key} color={value?"orange":"default"}>{labels[key]??key}：{value}</Tag>)}</Space>
        {r.issue_details&&<>
          <Space wrap style={{margin:"12px 0"}}><strong>待核对明细</strong><Select allowClear placeholder="全部异常类型" value={issueFilter}
            style={{minWidth:260}} onChange={setIssueFilter} options={Object.entries(labels).map(([value,label])=>({value,label}))}/></Space>
          <Table size="small" rowKey={v=>String(v.kind)+":"+String(v.record_type)+":"+String(v.record_id)+":"+String(v.finance_link_id??"")} scroll={{x:1000}}
            dataSource={r.issue_details.filter(v=>!issueFilter||v.kind===issueFilter)} pagination={{pageSize:10}}
            columns={[{title:"异常类型",dataIndex:"kind",render:v=><Tag color="orange">{labels[String(v)]??String(v)}</Tag>},
              ...fields([["record_id","记录 ID"],["reference","票号 / 往来单位"],["date","业务日期"]]),
              {title:"方向",dataIndex:"direction",render:v=>({in:"收款",out:"付款",input:"取得",output:"开具"} as Record<string,string>)[String(v)]??String(v)},
              ...fields([["amount","金额"],["currency","币种"],["contract_id","合同 ID"]]),
              {title:"处理位置",render:(_,v)=>v.record_type==="payment"?"会议管理 / 收付款":v.record_type==="expense"?"会议管理 / 项目费用":"会议管理 / 发票档案"}]}/>
        </>}
      </Card>
    </>}
    <FundingSettlement projectId={projectId} canConfirm={canConfirm} onConfirmed={onConfirmed} showFundingTable={false}/>
  </Space>
}

