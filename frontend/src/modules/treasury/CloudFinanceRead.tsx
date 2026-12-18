import { useEffect, useState } from "react";
import { Alert, Button, Modal, Select, Space, Table } from "antd";
import { apiFetch } from "../../shared/api/client";

type Period = { id: number; year: string | number; month: string | number };
type Row = Record<string, string>;
type Report = "balance" | "vouchers" | "bank" | "purchase" | "sales" | "general" | "detail";
type ReportResult = {rows: Row[]; total: number; accounts: {id:string; name:string}[]; truncated?:boolean};
type BankMappings = {cloud:{id:string;name:string}[]; local:{id:number;name:string;currency:string}[];
  mappings:{cloud_id:string;local_id:number}[]};
type InvoicePreview = {snapshot:{invoice_no:string; invoice_type:string; issue_date:string;
  counterparty_name:string; total:string; lines:{item_name:string; tax_rate:string;
    amount_excl_tax:string; tax_amount:string}[]}; digest:string; existing_id:number|null};
const reports: {value:Report; label:string}[] = [
  {value:"balance",label:"科目余额表"},{value:"vouchers",label:"凭证列表"},
  {value:"purchase",label:"进项发票"},
  {value:"sales",label:"销项发票"},{value:"general",label:"总账"},{value:"detail",label:"明细账"}
];
const base = "/api/v1/tax-integration/cloud-finance";
const bankLabels: Record<string,string> = {cd_date:"日期",fc_name:"币别",description:"摘要",
  ie_type_name:"收支类别",opposite_party:"往来单位",income:"收入",expenditure:"支出",
  amount:"余额",ac_name:"银行账户",v_num:"关联凭证",line_sn_name:"日记账序号",tran_no:"交易流水号"};
const fields = ["科目编码","科目名称","期初余额-借方","期初余额-贷方","本期发生-借方","本期发生-贷方","期末余额-借方","期末余额-贷方"];

export default function CloudFinanceRead({entity,canWrite,onNavigate}: {entity?: number; canWrite:boolean; onNavigate:(path:string)=>void}) {
  const [periods,setPeriods] = useState<Period[]>([]);
  const [period,setPeriod] = useState<number>();
  const [rows,setRows] = useState<Row[]>([]);
  const [report,setReport] = useState<Report>("balance");
  const [accounts,setAccounts] = useState<ReportResult["accounts"]>([]);
  const [bank,setBank] = useState<string>();
  const [mappings,setMappings] = useState<BankMappings>();
  const [localBank,setLocalBank] = useState<number>();
  const [recon,setRecon] = useState(false);
  const [page,setPage] = useState(1);
  const [total,setTotal] = useState(0);
  const [truncated,setTruncated] = useState(false);
  const [detail,setDetail] = useState<Row[] | null>(null);
  const [invoice,setInvoice] = useState<InvoicePreview>();
  const [busy,setBusy] = useState(false);
  const [selectedInvoices,setSelectedInvoices] = useState<string[]>([]);
  const [batchProgress,setBatchProgress] = useState("");
  const [batchResults,setBatchResults] = useState<string[]>([]);
  const [error,setError] = useState("");
  useEffect(()=>{setPeriods([]);setPeriod(undefined);setRows([]);setError("");setAccounts([]);setBank(undefined);setMappings(undefined);setLocalBank(undefined);setRecon(false);setSelectedInvoices([]);setBatchResults([]);setPage(1);setTotal(0);},[entity]);
  async function voucherDetail(id:string) {
    if (!entity || period===undefined) return;
    setBusy(true);setError("");
    try {
      const q=new URLSearchParams({entity_id:String(entity),period_id:String(period),voucher_id:id,page:String(page)});
      setDetail(await apiFetch<Row[]>(base+"/voucher-detail?"+q));
    } catch(e) {setError(e instanceof Error ? e.message : "凭证明细查询失败");}
    finally {setBusy(false);}
  }
  async function previewInvoice(number:string) {
    if(!entity || period===undefined || (report!=="purchase" && report!=="sales")) return;
    setBusy(true);setError("");
    try {
      const q=new URLSearchParams({entity_id:String(entity),period_id:String(period),number,
        direction:report==="purchase"?"input":"output"});
      setInvoice(await apiFetch<InvoicePreview>(base+"/invoice-preview?"+q));
    } catch(e) {setError(e instanceof Error ? e.message : "发票预览失败");}
    finally {setBusy(false);}
  }
  async function confirmInvoice() {
    if(!invoice || !entity || period===undefined || (report!=="purchase" && report!=="sales")) return;
    setBusy(true);setError("");
    try {
      await apiFetch(base+"/invoice-confirm",{method:"POST",body:JSON.stringify({
        entity_id:entity,period_id:period,direction:report==="purchase"?"input":"output",
        number:invoice.snapshot.invoice_no,digest:invoice.digest,confirmed:true
      })});
      setInvoice(undefined);
      await loadReport(page);
    } catch(e) {setError(e instanceof Error ? e.message : "本地入账失败");}
    finally {setBusy(false);}
  }
  async function importSelectedInvoices() {
    if (!entity || period===undefined || (report!=="purchase" && report!=="sales")) return;
    const direction = report==="purchase" ? "input" : "output";
    const chosen = [...selectedInvoices];
    const results:string[] = [];
    setBusy(true);setError("");setBatchResults([]);
    try {
      for (let i=0; i<chosen.length; i++) {
        const number=chosen[i];
        setBatchProgress(`正在处理 ${i+1} / ${chosen.length}`);
        try {
          const q=new URLSearchParams({entity_id:String(entity),period_id:String(period),number,direction});
          const preview=await apiFetch<InvoicePreview>(base+"/invoice-preview?"+q);
          if (preview.existing_id) {
            results.push(number+" 已存在，跳过");
          } else {
            await apiFetch(base+"/invoice-confirm",{method:"POST",body:JSON.stringify({
              entity_id:entity,period_id:period,direction,number,digest:preview.digest,confirmed:true
            })});
            results.push(number+" 登记成功，PDF 待补充");
          }
        } catch(e) {
          results.push(number+" 未登记，请重新查询并核对");
        }
        setBatchResults([...results]);
      }
      setSelectedInvoices([]);
    } finally {
      setBatchProgress("");setBusy(false);
    }
  }
  async function loadMappings() {
    if (!entity) return;
    setBusy(true);setError("");
    try {
      const data=await apiFetch<BankMappings>(base+"/bank-mappings?entity_id="+entity);
      setMappings(data);setAccounts(data.cloud);setLocalBank(data.mappings.find(m=>m.cloud_id===bank)?.local_id);
    } catch(e) {setError(e instanceof Error ? e.message : "账户映射加载失败");}
    finally {setBusy(false);}
  }
  async function saveMapping() {
    if (!entity || !bank || !localBank) return;
    setBusy(true);setError("");
    try {
      await apiFetch(base+"/bank-mappings",{method:"POST",body:JSON.stringify({
        entity_id:entity,cloud_account_id:bank,bank_account_id:localBank,confirmed:true})});
      await loadMappings();
    } catch(e) {setError(e instanceof Error ? e.message : "保存映射失败");}
    finally {setBusy(false);}
  }
  async function loadReport(p=1, reconcile=recon) {
    if (!entity || period===undefined) return;
    setBusy(true);setError("");setRows([]);setSelectedInvoices([]);setBatchResults([]);setTruncated(false);
    try {
      if(report==="balance") {
        setRows(await apiFetch<Row[]>(base+"/trial-balance?entity_id="+entity+"&period_id="+period));
        setTotal(0);
      } else {
        const q=new URLSearchParams({entity_id:String(entity),period_id:String(period),page:String(p)});
        if(report==="bank" && bank) q.set("bank_id",bank);
        const path=report==="bank" && reconcile ? "/bank-reconciliation" : "/reports/"+report;
        const data=await apiFetch<ReportResult>(base+path+"?"+q);
        setRecon(report==="bank" && reconcile);
        setRows(data.rows);setTotal(data.total);setPage(p);setTruncated(!!data.truncated);
        if(report==="bank" && !bank) setAccounts(data.accounts);
      }
    } catch(e) {setError(e instanceof Error ? e.message : "查询失败");}
    finally {setBusy(false);}
  }
  async function loadPeriods() {
    if (!entity) return;
    setBusy(true);setError("");
    try {
      setRows([]);setPeriods([]);setPeriod(undefined);setPage(1);setTotal(0);
      const data = await apiFetch<Period[]>(base+"/periods?entity_id="+entity);
      setPeriods(data);
    } catch(e) {setError(e instanceof Error ? e.message : "查询失败");}
    finally {setBusy(false);}
  }
  return <section>
    <Alert type="info" showIcon message="银行日记账使用手动上传的银行流水"
      description={<Space wrap><span>上传后的流水在资金费用中查看、认领和核对。</span>
        <Button onClick={()=>onNavigate("/treasury/bank")}>进入银行流水</Button></Space>}
      style={{marginBottom:16}}/>
    <Alert type="info" showIcon message="柠檬云财务只读查询" description="仅查询绑定账套，查询权限由柠檬云账号决定。"
      style={{marginBottom:16}}/>
    <Space wrap style={{marginBottom:16}}>
      <Button disabled={!entity || busy} loading={busy} onClick={()=>void loadPeriods()}>加载云端期间</Button>
      <Select style={{minWidth:150}} placeholder="选择会计期间" value={period} disabled={busy}
        options={periods.map(p=>({value:p.id,label:p.year+"-"+String(p.month).padStart(2,"0")}))}
        onChange={v=>{setPeriod(v);setRows([]);setSelectedInvoices([]);setBatchResults([]);setPage(1);setTotal(0);}}/>
      <Select style={{minWidth:140}} value={report} options={reports} disabled={busy}
        onChange={v=>{setReport(v);setRows([]);setSelectedInvoices([]);setBatchResults([]);setAccounts([]);setBank(undefined);setMappings(undefined);setLocalBank(undefined);setRecon(false);setPage(1);setTotal(0);setError("");}}/>
      {report==="bank" && <Select style={{minWidth:160}} placeholder="选择银行账户" value={bank} disabled={busy}
        options={accounts.map(a=>({value:a.id,label:a.name}))} onChange={v=>{setBank(v);setRows([]);setTotal(0);setRecon(false);setLocalBank(mappings?.mappings.find(m=>m.cloud_id===v)?.local_id);}}/>}
      <Button type="primary" disabled={!entity || period===undefined || busy || (report==="bank" && accounts.length>0 && !bank)} onClick={()=>void loadReport(1,false)}>
        {report==="bank" && !accounts.length?"加载银行账户":"查询"}</Button>
    </Space>
    {report==="bank" && <Space wrap style={{marginBottom:16}}>
      <Button disabled={!entity || busy} onClick={()=>void loadMappings()}>加载账户映射</Button>
      {mappings && bank && <>
        <Select style={{minWidth:220}} placeholder="选择本地银行账户" value={localBank} disabled={busy || !canWrite}
          options={mappings.local.map(a=>({value:a.id,label:a.name+" · "+a.currency}))}
          onChange={setLocalBank}/>
        <Button disabled={!canWrite || busy || !localBank} onClick={()=>Modal.confirm({
          title:"确认账户映射？",content:"请核对两端为同一银行账户且币别一致。仅保存本地映射。",
          onOk:saveMapping})}>确认映射</Button>
        <Button disabled={busy || period===undefined || !mappings.mappings.some(m=>m.cloud_id===bank)}
          onClick={()=>void loadReport(1,true)}>核对本地流水</Button>
      </>}
    </Space>}
    {report==="bank" && recon && <Alert type="info" showIcon
      message="按账户、日期、方向和金额寻找候选，需人工核对，不会认领或记账。" style={{marginBottom:12}}/>}
    {(report==="purchase" || report==="sales") && canWrite && <Space wrap style={{marginBottom:12}}>
      <Button disabled={busy || selectedInvoices.length===0} onClick={()=>Modal.confirm({
        title:"确认登记选中的发票？",
        content:`共 ${selectedInvoices.length} 张。逐张校验并登记到 WORK-OS，云端账目保持只读，原始 PDF 仍需补充。`,
        onOk:importSelectedInvoices
      })}>登记选中发票（{selectedInvoices.length}）</Button>
      {batchProgress && <span>{batchProgress}</span>}
    </Space>}
    {batchResults.length>0 && <Alert type="info" showIcon style={{marginBottom:12}}
      message="本次登记结果" description={<div>{batchResults.map((item,i)=><div key={i}>{item}</div>)}
        <Button type="link" disabled={busy} onClick={()=>void loadReport(page,false)}>刷新核对状态</Button></div>}/>}
    {error && <Alert type="error" message={error} showIcon style={{marginBottom:12}}/>}
    {truncated && <Alert type="warning" message="云端本次返回的数据不完整，请缩小查询范围后核对。" showIcon style={{marginBottom:12}}/>}
    <Table<Row> loading={busy} rowKey={(row,i)=>row["发票号码"] || String(i)} dataSource={rows} scroll={{x:"max-content"}}
      rowSelection={(report==="purchase" || report==="sales") && canWrite ? {
        selectedRowKeys:selectedInvoices,
        onChange:keys=>setSelectedInvoices(keys.map(String)),
        getCheckboxProps:row=>({disabled:busy || !row["发票号码"] || row["本地核对"]!=="本地未找到"})
      } : undefined}
      pagination={false}
      columns={[
        ...(report==="balance"?fields:Array.from(new Set(rows.flatMap(r=>Object.keys(r)))))
          .filter(f=>f!=="凭证ID" && f!=="期间ID").map(f=>({title:report==="bank" ? (bankLabels[f] ?? f) : f,dataIndex:f,key:f})),
        ...(report==="vouchers"?[{title:"操作",key:"action",render:(_:unknown,r:Row)=>
          <Button type="link" disabled={busy || !r["凭证ID"]} onClick={()=>void voucherDetail(r["凭证ID"])}>查看分录</Button>}]:[]),
        ...((report==="purchase" || report==="sales")?[{title:"操作",key:"invoice-action",render:(_:unknown,r:Row)=>
          <Button type="link" disabled={busy || !r["发票号码"]} onClick={()=>void previewInvoice(r["发票号码"])}>入账预览</Button>}]:[])
      ]}/>
    <Modal title="本地发票入账预览" open={!!invoice} onCancel={()=>!busy&&setInvoice(undefined)}
      footer={<Space><Button onClick={()=>setInvoice(undefined)} disabled={busy}>关闭</Button>
        {canWrite && invoice && !invoice.existing_id && <Button type="primary" loading={busy} onClick={()=>
          Modal.confirm({title:"确认登记到 WORK-OS？",content:"仅登记本地台账并保存云端数据快照，税局 PDF 原件仍需补充。",onOk:confirmInvoice})
        }>确认本地入账</Button>}</Space>}>
      {report==="bank" && <Space wrap style={{marginBottom:16}}>
      <Button disabled={!entity || busy} onClick={()=>void loadMappings()}>加载账户映射</Button>
      {mappings && bank && <>
        <Select style={{minWidth:220}} placeholder="选择本地银行账户" value={localBank} disabled={busy || !canWrite}
          options={mappings.local.map(a=>({value:a.id,label:a.name+" · "+a.currency}))}
          onChange={setLocalBank}/>
        <Button disabled={!canWrite || busy || !localBank} onClick={()=>Modal.confirm({
          title:"确认账户映射？",content:"请核对两端为同一银行账户且币别一致。仅保存本地映射。",
          onOk:saveMapping})}>确认映射</Button>
        <Button disabled={busy || period===undefined || !mappings.mappings.some(m=>m.cloud_id===bank)}
          onClick={()=>void loadReport(1,true)}>核对本地流水</Button>
      </>}
    </Space>}
    {report==="bank" && recon && <Alert type="info" showIcon
      message="按账户、日期、方向和金额寻找候选，需人工核对，不会认领或记账。" style={{marginBottom:12}}/>}
    {error && <Alert type="error" message={error}/>}
      {invoice && <><Alert type={invoice.existing_id?"warning":"info"} showIcon
        message={invoice.existing_id?"本地已存在，禁止重复登记":"税局 PDF 原件待补充"}/>
        <p>{invoice.snapshot.invoice_no} · {invoice.snapshot.counterparty_name}</p>
        <p>{invoice.snapshot.issue_date} · {invoice.snapshot.invoice_type} · 合计 {invoice.snapshot.total}</p>
        <Table rowKey={(_,i)=>String(i)} pagination={false} dataSource={invoice.snapshot.lines}
          columns={[{title:"项目",dataIndex:"item_name"},{title:"税率",dataIndex:"tax_rate"},
            {title:"未税金额",dataIndex:"amount_excl_tax"},{title:"税额",dataIndex:"tax_amount"}]}/></>}
    </Modal>
    <Modal title="云端凭证分录" open={detail!==null} onCancel={()=>setDetail(null)} footer={null} width={800}>
      <Table<Row> rowKey={(_,i)=>String(i)} pagination={false} dataSource={detail ?? []}
        columns={[["description","摘要"],["asubCode","科目编码"],["asubName","科目名称"],
          ["debit","借方"],["credit","贷方"]].map(([key,title])=>({key,title,dataIndex:key}))}/>
    </Modal>
    {report!=="balance" && total>20 && <Space style={{marginTop:12}}>
      <Button disabled={busy || page<=1} onClick={()=>void loadReport(page-1)}>上一页</Button>
      <span>第 {page} 页 · 共 {total} 条</span>
      <Button disabled={busy || page*20>=total} onClick={()=>void loadReport(page+1)}>下一页</Button>
    </Space>}
  </section>;
}
