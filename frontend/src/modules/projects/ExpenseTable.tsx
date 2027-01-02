import { Button, Card, Input, Select, Space, Table, Tag } from "antd";
import { useState } from "react";
import { VerificationTag } from "./VerificationTag";
import { detailRow } from "./DetailPreviews";
import { formatDecimalString } from "../../shared/utils/decimal";
import { downloadCsv } from "../../shared/utils/csv";
import { localTodayISO } from "../../shared/utils/date";

type Row=Record<string,unknown>;
const invoiceLabels:Record<string,string>={matched:"已到票",missing:"待到票",review:"需复核"};
const paymentLabels:Record<string,string>={paid:"已付款",unpaid:"待付款",partial:"部分付款",review:"需复核",batch_review:"批量报销待核验",self_paid:"个人承担"};
const followLabels:Record<string,string>={complete:"已核对",awaiting_invoice:"待补发票",awaiting_payment:"待付款",partial_payment:"部分付款",pending:"待票待款",review:"需复核",batch_review:"批量报销待核验",self_paid:"个人承担"};
export const expenseMoney=(v:unknown)=>formatDecimalString(String(v??"0"),String(v??"").split(".")[1]?.replace(/0+$/,"").length>2?4:2);
export function InvoiceStatus({state}:{state:unknown}){return <Tag color={state==="matched"?"green":state==="review"?"red":"orange"}>{invoiceLabels[String(state)]??"待到票"}</Tag>}
export function PaymentStatus({state}:{state:unknown}){return <Tag color={state==="paid"?"green":state==="review"?"red":state==="self_paid"?"default":state==="partial"?"blue":"orange"}>{paymentLabels[String(state)]??"待付款"}</Tag>}
function units(value:unknown){const s=String(value??"0");const [a,b=""]=s.replace(/^-/,"").split(".");return (BigInt(a||"0")*10000n+BigInt(b.padEnd(4,"0").slice(0,4)))*(s.startsWith("-")?-1n:1n)}
function sum(rows:Row[],key:string){const n=rows.reduce((a,r)=>a+units(r[key]),0n);const abs=n<0n?-n:n;return expenseMoney((n<0n?"-":"")+(abs/10000n)+"."+String(abs%10000n).padStart(4,"0"))}
const payer:Record<string,string>={company:"公司支付",project_fund:"项目资金",employee:"个人垫付",other:"其他"};
const reimbursement:Record<string,string>={awaiting_submission:"待提交报销",pending_approval:"待审核",awaiting_payment:"待支付报销",partial_settlement:"整单部分核销",reimbursed:"已报销",self_paid:"个人承担"};
function counterparty(r:Row){const names=[...((r.invoice_references??[]) as Row[]).map(i=>i.counterparty_name),...((r.finance_links??[]) as Row[]).map(i=>i.counterparty)].filter(Boolean);return [...new Set(names)].join(" / ")||"—"}
const filters=[["all","全部"],["invoice","待到票"],["unpaid","待付款"],["partial","部分付款"],["complete","已核对"],["review","需复核"],["self_paid","个人承担"]];
export function ExpenseTable({rows,loading,categories,onOpen}:{rows:Row[];loading:boolean;categories:{value:string;label:string}[];onOpen:(row:Row)=>void}){
  const [filter,setFilter]=useState("all");
  const [keyword,setKeyword]=useState("");
  const q = keyword.trim().toLowerCase();
  const filtered=rows.filter(r=>{
    const statusOk = filter==="all"||filter==="invoice"&&r.invoice_state==="missing"||filter==="unpaid"&&r.payment_state==="unpaid"||filter==="partial"&&r.payment_state==="partial"||filter==="complete"&&r.followup_state==="complete"||filter==="review"&&["review","batch_review"].includes(String(r.followup_state))||filter==="self_paid"&&r.payment_state==="self_paid";
    if (!statusOk) return false;
    if (!q) return true;
    const hay = [r.description, counterparty(r), r.contract_no, r.incurred_on, categories.find(c=>c.value===r.category)?.label].filter(Boolean).join(" ").toLowerCase();
    return hay.includes(q);
  });
  const currencies=[...new Set(rows.map(r=>String(r.payment_currency??"CNY")))];
  return <>
    {currencies.map(currency=>{const group=rows.filter(r=>String(r.payment_currency??"CNY")===currency);const cards=[["amount","支出登记总额"],["paid_amount","已核对付款"],["unpaid_amount","待付款金额"],["missing_invoice_amount","待到票金额"],["self_paid_amount","个人承担"]];return <Space key={currency} wrap style={{margin:"10px 0"}}>{cards.filter(([key])=>key!=="self_paid_amount"||group.some(r=>units(r[key])!==0n)).map(([key,label])=><Card size="small" key={key} style={{minWidth:155}}><div style={{fontSize:12,color:"var(--text-muted)"}}>{label}</div><strong className="mono-num" style={{fontSize:18}}>{currency} {sum(group,key)}</strong></Card>)}</Space>})}
    <Space style={{margin:"8px 0 12px"}} wrap>
      <Select value={filter} onChange={setFilter} style={{width:140}} options={filters.map(([value,label])=>({value,label}))}/>
      <Input allowClear placeholder="搜索用途 / 单位 / 合同号" value={keyword} onChange={e=>setKeyword(e.target.value)} style={{width:210}}/>
      <span style={{fontSize:12,color:"var(--text-muted)"}}>{filtered.length} / {rows.length} 条</span>
      <Button
        className="btn-export"
        size="small"
        disabled={filtered.length === 0}
        onClick={() => {
          downloadCsv(
            `会展费用明细-${localTodayISO()}.csv`,
            ["发生日期", "支出用途", "费用类别", "往来单位", "付款来源", "币种", "支出金额", "发票状态", "已付款", "待付款", "付款状态", "合同编号", "跟进状态"],
            filtered.map((r) => [
              String(r.incurred_on ?? ""),
              String(r.description ?? ""),
              categories.find((c) => c.value === r.category)?.label ?? String(r.category ?? ""),
              counterparty(r),
              [payer[String(r.payer_type)] ?? "", r.payer_user_name ? String(r.payer_user_name) : ""].filter(Boolean).join(" / "),
              String(r.payment_currency ?? "CNY"),
              expenseMoney(r.amount),
              invoiceLabels[String(r.invoice_state)] ?? "待到票",
              expenseMoney(r.paid_amount),
              expenseMoney(r.unpaid_amount),
              paymentLabels[String(r.payment_state)] ?? "待付款",
              String(r.contract_no ?? ""),
              followLabels[String(r.followup_state)] ?? "待完善",
            ]),
          );
        }}
      >
        导出 CSV ({filtered.length})
      </Button>
    </Space>
    <Table<Row> rowKey="id" size="small" loading={loading} dataSource={filtered} pagination={{pageSize:20,showSizeChanger:true}} scroll={{x:1560}} onRow={r=>detailRow(()=>onOpen(r))} columns={[
      {title:"发生日期",dataIndex:"incurred_on",width:110},{title:"支出用途",dataIndex:"description",width:180},{title:"费用类别",dataIndex:"category",width:130,render:v=>categories.find(c=>c.value===v)?.label??String(v??"—")},
      {title:"往来单位",width:150,render:(_,r)=>counterparty(r)},{title:"付款来源",width:130,render:(_,r)=><>{payer[String(r.payer_type)]??"—"}{r.payer_user_name!=null&&<div>{String(r.payer_user_name)}</div>}{r.payer_type==="employee"&&<div>{reimbursement[String(r.finance_state)]??"待核对"}</div>}</>},
      {title:"支出金额",dataIndex:"amount",align:"right",width:110,render:expenseMoney},{title:"发票状态",width:95,render:(_,r)=><InvoiceStatus state={r.invoice_state}/>},
      {title:"已付款",dataIndex:"paid_amount",align:"right",width:105,render:expenseMoney},{title:"待付款",dataIndex:"unpaid_amount",align:"right",width:105,render:expenseMoney},
      {title:"付款状态",width:140,render:(_,r)=><><PaymentStatus state={r.payment_state}/>{Boolean(r.bank_payment_count)&&<div>{String(r.bank_payment_count)} 笔流水</div>}</>},
      {title:"合同编号",dataIndex:"contract_no",width:110,render:v=>String(v??"—")},{title:"跟进状态",width:135,render:(_,r)=><Tag color={r.followup_state==="complete"?"green":r.followup_state==="review"?"red":"default"}>{followLabels[String(r.followup_state)]??"待完善"}</Tag>},
      {title:"票款校验",width:100,render:(_,r)=>r.payer_type==="employee"?<Tag>报销核对</Tag>:<VerificationTag value={r.verification}/>},
      {title:"操作",width:70,fixed:"right",render:(_,r)=><Button size="small" onClick={()=>onOpen(r)}>详情</Button>}
    ]}/>
  </>
}
