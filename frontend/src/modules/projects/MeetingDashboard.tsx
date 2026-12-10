import { Alert, Button, Card, Col, Progress, Row, Select, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { expenseMoney } from "./ExpenseTable";
import { detailRow, type DetailRow } from "./DetailPreviews";

type Money = string | null;
type Amounts = Record<string,string>;
type Totals = Amounts & {count:number};
export type MeetingIssue = {kind:string;record_type:string;record_id:number;reference:string;amount:Money;currency:string;direction?:string;date?:string;finance_link_id?:number};
type Dashboard = {
  currency:string;accounting:{currency:string;revenue:Money;expense:Money;profit:Money;line_count:number};
  contract_income:string;contract_expense:string;budget_total:Money;budget_surplus:Money;
  cash_in:string;cash_out:string;cash_net:string;employee_bank_reimbursed:string;
  contract_totals:{income:Totals;expense:Totals};expenses:Amounts;funding:Amounts;
  issue_counts:Record<string,number>;issue_details:MeetingIssue[];
};
const issueLabels:Record<string,string>={
  expense_missing_invoice:"支出待到票",expense_invoice_review:"支出发票需复核",expense_unpaid:"支出待付款 / 报销",expense_payment_review:"付款 / 批量报销需复核",
  contract_payment_remaining:"合同待收 / 待付",contract_invoice_remaining:"合同待开 / 待取得",contract_payment_excess:"合同超额收付",contract_invoice_excess:"合同超额票面",
  unverified_payment:"收付款待核对",unmatched_payment:"收付款未归合同 / 方向不符",unmatched_invoice:"发票待归纳 / 方向币种不符",inactive_contract:"未生效 / 终止合同仍有财务记录",void_claim:"作废发票需复核",
  funding_outstanding:"认缴款未到账",funding_review:"合作资金需复核"
};
export const issueLabel=(r:MeetingIssue)=>r.kind==="contract_payment_remaining"?(r.direction==="income"?"合同待收款":"合同待付款"):r.kind==="contract_invoice_remaining"?(r.direction==="income"?"合同待开票":"合同待取得发票"):issueLabels[r.kind]??r.kind;
const isReview=(kind:string)=>kind.includes("review")||kind.includes("excess")||(kind==="void_claim"||kind==="inactive_contract");
const money=(v:unknown,currency?:string)=>v==null?"未确认":(currency?currency+" ":"")+expenseMoney(v);
const progressStates:Record<string,string>={complete:"已完成",partial:"部分完成",pending:"待处理",excess:"超额",review:"需复核",inactive:"非执行合同"};
export function ContractProgress({row,kind}:{row:DetailRow;kind:"payment"|"invoice"}){
  const state=String(row[kind+"_state"]??"");
  const raw=row[kind+"_progress"];
  const amount=row[kind==="payment"?"verified_payment":"invoice_gross"];
  const percent=raw==null?null:Number(raw);
  if(amount==null)return <span>—</span>;
  return <div style={{minWidth:135}}>
    <div>{money(amount)} <Tag color={state==="complete"?"green":state==="review"||state==="excess"?"red":state==="inactive"?"default":"orange"}>{progressStates[state]??"—"}</Tag></div>
    {percent!==null&&Number.isFinite(percent)&&<Progress size="small" percent={Math.max(0,Math.min(100,percent))} format={()=>String(raw)+"%"} status={state==="excess"||state==="review"?"exception":state==="complete"?"success":"normal"}/>}
  </div>
}
export function ContractGap({row,kind}:{row:DetailRow;kind:"payment"|"invoice"}){
  const left=row[kind+"_remaining"],excess=row[kind+"_excess"];
  if(left==null||excess==null)return <span>—</span>;
  return Number(excess)>0?<span style={{color:"#cf1322"}}>超额 {money(excess)}</span>:<span>{money(left)}</span>;
}
function Metrics({values,currency}:{values:[string,Money][];currency:string}){
  return <Row gutter={[8,8]}>{values.map(([label,value])=><Col key={label} xs={12} sm={8} lg={6}><Card size="small"><div style={{color:"var(--text-muted, inherit)"}}>{label}</div><strong style={{fontSize:18,fontVariantNumeric:"tabular-nums"}}>{money(value,currency)}</strong></Card></Col>)}</Row>
}
function aggregateProgress(total:Totals,kind:"payment"|"invoice"){
  const numerator=Number(total[kind==="payment"?"verified_payment":"invoice_amount"]);
  const denom=Number(total.contract_amount);
  // Number is used solely for visual percentage; all money and differences are backend Decimal values.
  return denom>0?Math.round(numerator/denom*10000)/100:null;
}
export function MeetingDashboard({projectId,revision,onOpen,onTab}:{projectId:number;revision:number;onOpen:(issue:MeetingIssue)=>void;onTab:(tab:string)=>void}){
  const [data,setData]=useState<Dashboard|null>(null);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState("");
  const [filter,setFilter]=useState<string>();
  const [refresh,setRefresh]=useState(0);
  useEffect(()=>{
    const c=new AbortController();setLoading(true);setError("");setData(null);
    apiFetch<Dashboard>("/api/v1/projects/exhibitions/projects/"+projectId+"/dashboard",{signal:c.signal}).then(r=>{if(!c.signal.aborted)setData(r)})
      .catch(e=>{if(!c.signal.aborted)setError(e instanceof Error?e.message:String(e))}).finally(()=>{if(!c.signal.aborted)setLoading(false)});
    return()=>c.abort();
  },[projectId,revision,refresh]);
  const d=data;
  return <Space direction="vertical" size="middle" style={{width:"100%",marginBottom:12}}>
    <Space wrap><Button loading={loading} onClick={()=>setRefresh(n=>n+1)}>刷新项目概况</Button><Button onClick={()=>onTab("operating-report")}>项目结算</Button></Space>
    {error&&<Alert type="error" showIcon message={error}/>}
    {loading&&<Card size="small" loading/>}
    {d&&<>
      <Card size="small" title="合同及预算（累计业务口径）" extra={<Button type="link" onClick={()=>onTab("budgets")}>预算执行</Button>}>
        <Metrics currency={d.currency} values={[["有效收入合同",d.contract_income],["有效支出合同",d.contract_expense],["已设置预算",d.budget_total],["收入合同－预算差额",d.budget_surplus]]}/>
        <p style={{marginBottom:0}}>只包含已签订、履行中、已完成合同；预算未设置显示未确认。合同含税金额减已设预算仅为计划差额，不代表预计或实际会计利润。</p>
      </Card>
      <Card size="small" title="已核对项目收付（累计）" extra={<Button type="link" onClick={()=>onTab("payments")}>收付款</Button>}>
        <Metrics currency={d.currency} values={[["实际核对收款",d.cash_in],["实际核对付款",d.cash_out],["已核对收支净额",d.cash_net],["其中逐笔报销付款",d.employee_bank_reimbursed]]}/>
        <p style={{marginBottom:0}}>仅引用已核对的有效银行付款，含可以逐笔确认的报销。复用付款不重复计数；批量报销未逐笔核验和合作资金不计入。不是完整银行余额或现金流量表。</p>
      </Card>
      <Card size="small" title="总账损益（全部期间）" extra={<Button type="link" onClick={()=>onTab("operating-report")}>凭证核算</Button>}>
        <Metrics currency={d.accounting.currency} values={[["已归属收入",d.accounting.revenue],["已归属成本费用",d.accounting.expense],["已归属损益净额",d.accounting.profit]]}/>
        {!d.accounting.line_count&&<Alert style={{marginTop:8}} type="warning" message="暂无会计损益分录，不能认定利润为零。"/>}
      </Card>
      <Card size="small" title="合同执行进度" extra={<Button type="link" onClick={()=>onTab("contracts")}>合同管理</Button>}>
        <Row gutter={[12,12]}>{(["income","expense"] as const).map(direction=>{const t=d.contract_totals[direction];const incoming=direction==="income";return <Col xs={24} lg={12} key={direction}><Card size="small" title={incoming?"收入合同执行":"支出合同执行"}>
          {(["payment","invoice"] as const).map(kind=>{const p=aggregateProgress(t,kind);return <div key={kind} style={{marginBottom:8}}><strong>{kind==="payment"?(incoming?"收款":"付款"):(incoming?"开票":"取得发票")}</strong>
            {p==null?<div>无有效合同金额</div>:<Progress percent={Math.max(0,Math.min(100,p))} format={()=>p+"%"} status={Number(t[kind+"_excess"])>0||p<0?"exception":"normal"}/>}
            <Space wrap><span>已核对 {money(t[kind==="payment"?"verified_payment":"invoice_amount"],d.currency)}</span><Tag color={Number(t[kind+"_remaining"])>0?"orange":"default"}>待处理 {money(t[kind+"_remaining"])}</Tag>{Number(t[kind+"_excess"])>0&&<Tag color="red">超额 {money(t[kind+"_excess"])}</Tag>}</Space></div>})}
          <small>待处理与超额逐合同独立汇总，不相互抵消。</small></Card></Col>})}</Row>
      </Card>
      <Card size="small" title="支出跟进（累计业务明细）" extra={<Button type="link" onClick={()=>onTab("expenses")}>支出明细</Button>}>
        <Metrics currency={d.currency} values={[["已登记支出",d.expenses.amount],["已核对付款 / 报销",d.expenses.paid_amount],["待付款 / 报销",d.expenses.unpaid_amount],["待取得发票",d.expenses.missing_invoice_amount],["个人承担",d.expenses.self_paid_amount]]}/>
        <p style={{marginBottom:0}}>合同差额、支出明细与银行付款是不同的核对视角，不可相加。</p>
      </Card>
      <Card size="small" title="合作资金（独立于经营收支）" extra={<Button type="link" onClick={()=>onTab("fundings")}>合作资金</Button>}>
        <Metrics currency={d.currency} values={[["认缴投入",d.funding.committed_amount],["已核对到账",d.funding.verified_amount],["待到账认缴",d.funding.verified_outstanding],["已退本金",d.funding.principal_return_verified],["未退本金",d.funding.remaining_principal],["已核对利润分配",d.funding.profit_distribution_verified]]}/>
      </Card>
      <Card size="small" title="待办与异常核对">
        {d.issue_details.length===0?<Alert type="success" message="当前已登记记录未发现待核对事项；不代表业务已完整登记或已结清。"/>:<>
          <Space wrap style={{marginBottom:12}}>{Object.entries(d.issue_counts).map(([key,count])=><Button key={key} type={filter===key?"primary":"default"} danger={isReview(key)} onClick={()=>setFilter(filter===key?undefined:key)}>{issueLabels[key]??key} {count}</Button>)}</Space>
          <Space wrap style={{marginBottom:8}}><Select value={filter} allowClear placeholder="全部待办类型" onChange={setFilter} style={{minWidth:220}} options={Object.keys(d.issue_counts).map(value=>({value,label:issueLabels[value]??value}))}/><span>同一事项可能同时缺票和欠款，不合计异常金额。</span></Space>
          <Table<MeetingIssue> size="small" rowKey={v=>v.kind+":"+v.record_type+":"+v.record_id+":"+(v.finance_link_id??"")} dataSource={d.issue_details.filter(r=>!filter||r.kind===filter)}
            onRow={r=>detailRow(()=>onOpen(r))} pagination={{pageSize:10}} scroll={{x:760}} columns={[
              {title:"待办类型",render:(_,r)=><Tag color={isReview(r.kind)?"red":"orange"}>{issueLabel(r)}</Tag>},
              {title:"业务事项",dataIndex:"reference"},{title:"业务日期",dataIndex:"date",render:v=>v??"—"},
              {title:"涉及金额",render:(_,r)=>r.amount==null?"—":money(r.amount,r.currency)},
              {title:"操作",width:84,render:(_,r)=><Button size="small" onClick={()=>onOpen(r)}>处理</Button>}
            ]}/>
        </>}
      </Card>
    </>}
  </Space>
}
