import { useEffect, useState } from "react";
import { Alert, Button, Card, Checkbox, Modal, Select, Space, Table, Tag } from "antd";
import { coverageFor } from "./monthlyCoverage";
import { l1Api, type EvidenceFileItem } from "../../shared/api/l1";
const columns = [["bank","银行流水"],["input","取得发票"],["output","开具发票"],["purchase","采购入库"],["sale","销售出库"],["sales_ledger","销售明细账"],["other","其他凭证"]] as const;
const CATEGORY_GROUPS: Record<string, readonly string[]> = {
  bank: ["bank_statement", "import_bank_statement"],
  input: ["invoice_input", "import_invoice_input"],
  output: ["invoice_output", "import_invoice_output"],
  purchase: ["purchase_inbound", "purchase_order_archive"],
  sales_ledger: ["sales_ledger", "import_sales_ledger"],
  sale: ["sales_outbound"],
  items: ["item_archive", "consumable_archive"],
};
const categoryGroup = (category: string) =>
  Object.entries(CATEGORY_GROUPS).find(([, values]) => values.includes(category))?.[0] ?? "other";
const periodKey = (period?: string | null) =>
  period === "INIT" || period === "MIXED" || (period && /^\d{4}-(0[1-9]|1[0-2])$/.test(period)) ? period : "UNVERIFIED";
function ArchiveCoverage({ files, month }: { files: EvidenceFileItem[]; month: string }) {
  if (!/^\d{4}-(0[1-9]|1[0-2])$/.test(month)) return null;
  const groups = new Map<string, { entity: number; category: string }>();
  for (const file of files) {
    if (file.storage_backend !== "r2" || file.entity_id == null || file.period_code !== month) continue;
    const category = file.file_category.replace(/^import_/, "");
    groups.set(file.entity_id + ":" + category, { entity: file.entity_id, category });
  }
  if (!groups.size) return null;
  return <Space wrap style={{ marginBottom: 8 }}>
    {Array.from(groups, ([key, { entity, category }]) => {
      const result = coverageFor(files, category, month, entity);
      return <Tag key={key} color="blue" title={result.rangeLabel}>
        主体 #{entity} · {columns.find(([id]) => id === categoryGroup(category))?.[1] ?? category}
        {" · "}{result.coveredDays ? "日期范围覆盖 " + result.coveredDays + "/" + result.totalDays + " 天" : "暂无有效日期范围"}
      </Tag>;
    })}
    <small>仅统计原件日期范围，月末完整性需单独确认。</small>
  </Space>;
}

type Progress = Awaited<ReturnType<typeof l1Api.monthlyEvidenceProgress>>;
const core = ["bank","input","output"];
export default function MonthlyEvidenceOverview({onNavigate}:{onNavigate:(path:string)=>void}) {
  const today = new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  const nowYear = Number(today.slice(0,4)), nowPeriod = today.slice(0,7);
  const [year,setYear] = useState(nowYear), [progress,setProgress] = useState<Progress|null>(null);
  const data=progress?.periods;
  const [reviewPeriod,setReviewPeriod]=useState<string|null>(null), [noActivity,setNoActivity]=useState<string[]>([]);
  const [uploadTarget,setUploadTarget]=useState<{period:string;category:string}|null>(null);
  const [detailFiles,setDetailFiles]=useState<Awaited<ReturnType<typeof l1Api.evidenceFiles>>>([]);
  const [reviewBusy,setReviewBusy]=useState(false), [reviewError,setReviewError]=useState("");
  const [loading,setLoading] = useState(false), [error,setError] = useState(""), [refresh,setRefresh] = useState(0);
  useEffect(()=>{
    let alive=true;setProgress(null);setLoading(true);setError("");
    l1Api.monthlyEvidenceProgress(year).then(r=>{if(alive)setProgress(r);}).catch(e=>{if(alive)setError(e instanceof Error?e.message:"读取月度进度失败");}).finally(()=>{if(alive)setLoading(false);});
    return ()=>{alive=false;};
  },[year,refresh]);
  useEffect(()=>{if(!uploadTarget){setDetailFiles([]);return;}setDetailFiles([]);let alive=true;l1Api.evidenceFiles().then(files=>{if(alive)setDetailFiles(files.filter(f=>periodKey(f.period_code)===uploadTarget.period&&categoryGroup(f.file_category)===uploadTarget.category));}).catch(()=>{if(alive)setDetailFiles([]);});return()=>{alive=false;}},[uploadTarget]);
  const months = Array.from({length:12},(_,i)=>year+"-"+String(i+1).padStart(2,"0")).filter(p=>p>="2026-11").reverse();
  const periods = [...months, ...(year===2026?["INIT"]:[]), "MIXED", "UNVERIFIED"];
  const go=(period:string,category:string)=>onNavigate("/evidence/upload?"+new URLSearchParams({year:String(year),period,category}).toString());
  const label=(p:string)=>p==="INIT"?"历史初始化（截至 2026-10-31）":p==="MIXED"?"跨期间":p==="UNVERIFIED"?"期间待核验":Number(p.slice(-2))+" 月";
  const future=(p:string)=>/^\d{4}-\d{2}$/.test(p)&&p>nowPeriod;
  const confirm=async()=>{if(!reviewPeriod||reviewBusy)return;setReviewBusy(true);setReviewError("");try{await l1Api.confirmMonthlyEvidence(reviewPeriod,noActivity);setReviewPeriod(null);setRefresh(v=>v+1);}catch(e){setReviewError(e instanceof Error?e.message:"确认失败");}finally{setReviewBusy(false);}};
  const cell=(p:string,k:string)=>{
    const c=data?.[p]?.[k];if(!data)return "—";
    if(progress?.reviews[p]?.valid&&progress.reviews[p].no_activity.includes(k))return <Tag color="green">无发生 · 已确认</Tag>;
    if(!c?.files)return <Tag color={future(p)||p===nowPeriod||p==="UNVERIFIED"||p==="MIXED"?"default":"orange"}>{future(p)?"未开始":"未上传"}</Tag>;
    return <Space direction="vertical" size={0}><Tag color={c.errors?"red":c.processed===c.files?"green":c.verified===c.files?"blue":"orange"}>{c.errors?"有异常":c.processed===c.files?"已加工":c.verified===c.files?"已归档":"待核验"} · {c.files} 份</Tag><span style={{fontSize:11}}>入库/去重 {c.processed}/{c.files}</span></Space>;
  };
  return <div><div className="wos-page-header"><div><h1 className="wos-page-title">原始凭证总览</h1><p className="wos-page-subtitle">按业务年度检查凭证归档及加工进度</p></div>
    <Space><Select value={year} onChange={setYear} style={{width:120}} options={Array.from({length:Math.max(2,nowYear-2026+2)},(_,i)=>({value:2026+i,label:(2026+i)+" 年"}))}/><Button onClick={()=>setRefresh(v=>v+1)}>刷新</Button><Button type="primary" onClick={()=>go("all","bank")}>导入原始凭证</Button></Space></div>
    <Alert showIcon type="info" style={{marginBottom:12}} message="历史初始化截至 2026-10-31；2026-11 起按自然月。点击凭证单元格可查看该期间明细并快速进入上传。已上传不等于整月完整。月末可确认银行流水、进项和销项是否齐全；无发生须明确确认。新增或撤销原件后原确认自动失效。"/>
    {error&&<Alert type="error" showIcon message={error}/>}
    <Card size="small"><Table<{period:string}> size="small" rowKey="period" dataSource={periods.map(period=>({period}))} pagination={false} loading={loading} scroll={{x:1250}} columns={[
      {title:"期间",width:180,render:(_,{period:p})=><b>{label(p)}</b>},
      ...columns.map(([k,title])=>({title,width:130,render:(_:unknown,{period:p}:{period:string})=><div tabIndex={0} role="button" onKeyDown={e=>{if(e.key==="Enter")setUploadTarget({period:p,category:k});}} onClick={()=>setUploadTarget({period:p,category:k})} style={{cursor:"pointer",minHeight:30}}>{cell(p,k)}</div>})),
      {title:"财务凭证完整性",width:190,render:(_,{period:p})=>{if(!data)return "—";if(future(p))return <Tag>未开始</Tag>;if(p==="UNVERIFIED"||p==="MIXED")return <Tag color="orange">单独核验</Tag>;const n=core.filter(k=>data[p]?.[k]?.files).length;const review=progress?.reviews[p];return <Space direction="vertical" size={0}><Tag color={review?.valid?"green":p===nowPeriod?"blue":"orange"}>{review?.valid?"已确认完整":review?"原件变更 · 待重新确认":p===nowPeriod?"本月进行中":n===3?"待完整性确认":"待补充/核对"}</Tag><span>财务类别已有 {n}/3</span>{review?.valid&&<span style={{fontSize:11}}>确认人：{review.confirmed_by}</span>}{progress?.can_confirm&&p!==nowPeriod&&!review?.valid&&<Button size="small" type="link" onClick={()=>{setReviewPeriod(p);setNoActivity([]);setReviewError("");}}>确认完整性</Button>}</Space>}}
    ]}/></Card>
    {uploadTarget&&<Card size="small" style={{marginTop:12}} title={`凭证明细 · ${label(uploadTarget.period)} · ${columns.find(x=>x[0]===uploadTarget.category)?.[1]||uploadTarget.category}`} extra={<Space><Button size="small" type="primary" onClick={()=>go(uploadTarget.period,uploadTarget.category)}>上传此类凭证</Button><Button size="small" onClick={()=>setUploadTarget(null)}>收起下方窗口</Button></Space>}>
      <ArchiveCoverage files={detailFiles} month={uploadTarget.period} />
      <Table size="small" rowKey="id" dataSource={detailFiles} pagination={{pageSize:10}} columns={[{title:"文件名",dataIndex:"original_filename"},{title:"原件存放",render:(_,f)=><Tag title={f.object_key} color={f.storage_backend==="r2"?"green":"default"}>{f.storage_backend.toUpperCase()}</Tag>},
        {title:"原始日期范围",render:(_,f)=>f.period_start && f.period_end ? f.period_start+" ～ "+f.period_end : "—"},
        {title:"记录数",dataIndex:"period_rows"}, {title:"凭证类型",dataIndex:"file_category"},{title:"归档期间",dataIndex:"period_code"},{title:"上传时间",dataIndex:"created_at"},{title:"状态",render:(_,f)=>f.processing?.status||"已归档"},{title:"原件",render:(_,f)=><a href={`/api/v1/evidence/files/${f.id}/download`} target="_blank" rel="noreferrer">查看/下载</a>}]} locale={{emptyText:"该期间暂无已上传原件"}} />
    </Card>}
    <Modal open={!!reviewPeriod} title={"确认财务凭证完整性 · "+(reviewPeriod?label(reviewPeriod):"")} onCancel={()=>{if(!reviewBusy)setReviewPeriod(null);}} onOk={()=>void confirm()} okText="确认完整" confirmLoading={reviewBusy} okButtonProps={{disabled:!reviewPeriod||core.some(k=>{const c=reviewPeriod?data?.[reviewPeriod]?.[k]:undefined;return c?.files?c.verified!==c.files:!noActivity.includes(k);})}}>
      <Alert type="info" message="请核对本期间所有银行账户及税务原表。仅确认原件完整性，不代表已加工或正式入账。" showIcon/>
      {core.map(k=>{const c=reviewPeriod?data?.[reviewPeriod]?.[k]:undefined;return <div key={k} style={{padding:"10px 0",display:"flex",justifyContent:"space-between"}}><b>{columns.find(x=>x[0]===k)?.[1]}</b>{c?.files?<Tag color={c.verified===c.files?"blue":"orange"}>已核验 {c.verified}/{c.files} 份</Tag>:<Checkbox checked={noActivity.includes(k)} onChange={e=>setNoActivity(v=>e.target.checked?[...v,k]:v.filter(x=>x!==k))}>本期间无发生</Checkbox>}</div>})}
      {reviewError&&<Alert type="error" message={reviewError} showIcon/>}
    </Modal></div>;
}
