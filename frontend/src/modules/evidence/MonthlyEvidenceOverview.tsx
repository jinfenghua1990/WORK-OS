import { useEffect, useState } from "react";
import { Alert, Button, Card, Checkbox, Modal, Space, Table, Tag, Tooltip } from "antd";
import { CheckCircleFilled, ClockCircleFilled, ExclamationCircleFilled, MinusCircleOutlined, FolderFilled } from "@ant-design/icons";
import { l1Api, type EvidenceFileItem } from "../../shared/api/l1";
import { coverageFor } from "./monthlyCoverage";
import { loadArchiveRows, originalsOnly } from "./processing";
const columns = [
  ["bank", "银行流水"],
  ["input", "税务发票-取得"],
  ["output", "税务发票-开具"],
  ["purchase_finished", "正品-采购入库单"],
  ["purchase_consumable", "耗材-采购入库单"],
  ["sales_ledger", "销售出库单原件"],
  ["other", "其他凭证"],
] as const;
function ArchiveCoverage({ year, period, category, refresh }: Pick<OverviewProps, "year" | "period" | "category" | "refresh">) {
  const [result, setResult] = useState<{ key: string; files: EvidenceFileItem[]; error?: string } | null>(null);
  const isMonth = /^\d{4}-(0[1-9]|1[0-2])$/.test(period);
  const key = [year, period, category, refresh].join(":");
  useEffect(() => {
    if (!isMonth) return;
    let alive = true;
    const groups = category === "other" ? ["other", "sale"] : [category];
    Promise.all(groups.map(group => loadArchiveRows(group, { year, period, search: "", status: "all" })))
      .then(pages => { if (alive) setResult({ key, files: originalsOnly(pages.flat()).map(row => row.file) }); })
      .catch(e => { if (alive) setResult({ key, files: [], error: e instanceof Error ? e.message : "读取原件日期范围失败" }); });
    return () => { alive = false; };
  }, [year, period, category, refresh, key, isMonth]);
  if (!isMonth) return null;
  if (result?.key !== key) return <small>正在读取原件日期范围…</small>;
  if (result.error) return <Alert type="warning" showIcon message={result.error} />;
  const groups = new Map<string, { entity: number; kind: string }>();
  for (const file of result.files) {
    if (file.storage_backend !== "r2" || file.entity_id == null || file.period_code !== period) continue;
    const kind = file.file_category.replace(/^import_/, "");
    groups.set(file.entity_id + ":" + kind, { entity: file.entity_id, kind });
  }
  if (!groups.size) return <small>暂无可按公司主体统计的 R2 月度原件。</small>;
  const label = columns.find(([id]) => id === category)?.[1] ?? category;
  return <Space wrap style={{ marginTop: 8 }}>
    {Array.from(groups, ([id, { entity, kind }]) => {
      const coverage = coverageFor(result.files, kind, period, entity);
      return <Tag key={id} color="blue" title={coverage.rangeLabel}>
        主体 #{entity} · {label}{category === "other" ? " · " + kind : ""} · {coverage.coveredDays ? "日期范围覆盖 " + coverage.coveredDays + "/" + coverage.totalDays + " 天" : "暂无有效日期范围"}
      </Tag>;
    })}
    <small>仅统计 R2 原件日期范围，不代表数据或财务凭证完整性。</small>
  </Space>;
}
type Progress = Awaited<ReturnType<typeof l1Api.monthlyEvidenceProgress>>;
const core = ["bank","input","output"];
interface OverviewProps {
  year: number;
  period: string;
  category: string;
  refresh: number;
  onSelect: (period: string, category: string) => void;
  onRefresh: () => void;
}
export default function MonthlyEvidenceOverview({year, period, category, refresh, onSelect, onRefresh}: OverviewProps) {
  const nowPeriod = new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit"}).format(new Date()).slice(0,7);
  const [progress,setProgress] = useState<Progress|null>(null);
  const data=progress?.periods;
  const [reviewPeriod,setReviewPeriod]=useState<string|null>(null), [noActivity,setNoActivity]=useState<string[]>([]);
  const [reviewBusy,setReviewBusy]=useState(false), [reviewError,setReviewError]=useState("");
  const [loading,setLoading] = useState(false), [error,setError] = useState("");
  useEffect(()=>{
    let alive=true;setProgress(null);setLoading(true);setError("");
    l1Api.monthlyEvidenceProgress(year).then(r=>{if(alive)setProgress(r);}).catch(e=>{if(alive)setError(e instanceof Error?e.message:"读取月度进度失败");}).finally(()=>{if(alive)setLoading(false);});
    return ()=>{alive=false;};
  },[year,refresh]);
  const months = Array.from({length:12},(_,i)=>year+"-"+String(i+1).padStart(2,"0")).filter(p=>p>="2026-11").reverse();
  const periods = year === 2026 ? [...months, "INIT"] : months;
  const label=(p:string)=>p==="INIT"?"历史初始化（截至 2026-10-31）":Number(p.slice(-2))+" 月";
  const future=(p:string)=>/^\d{4}-\d{2}$/.test(p)&&p>nowPeriod;
  const confirm=async()=>{if(!reviewPeriod||reviewBusy)return;setReviewBusy(true);setReviewError("");try{await l1Api.confirmMonthlyEvidence(reviewPeriod,noActivity);setReviewPeriod(null);onRefresh();}catch(e){setReviewError(e instanceof Error?e.message:"确认失败");}finally{setReviewBusy(false);}};
  const cell=(p:string,k:string)=>{
    if (!data) return "—";
    let c = data[p]?.[k];
    const legacy = k === "other" ? data[p]?.sale : undefined;
    if (legacy) c = {
      files: (c?.files ?? 0) + legacy.files,
      verified: (c?.verified ?? 0) + legacy.verified,
      processed: (c?.processed ?? 0) + legacy.processed,
      errors: (c?.errors ?? 0) + legacy.errors,
    };
    if (progress?.reviews[p]?.valid && progress.reviews[p].no_activity.includes(k))
      return <span className="library-state done"><CheckCircleFilled/>无发生</span>;
    if (!c?.files) return <span className="library-state empty"><MinusCircleOutlined/>{future(p)?"未开始":"未上传"}</span>;
    const done = c.processed === c.files;
    const warn = c.verified !== c.files;
    const state = c.errors ? "error" : done ? "done" : warn ? "warn" : "saved";
    return <Tooltip title={`已入库或去重 ${c.processed} / ${c.files} 份`}>
      <span className={"library-state "+state}>
        {c.errors ? <ExclamationCircleFilled/> : done ? <CheckCircleFilled/> : warn ? <ClockCircleFilled/> : <FolderFilled/>}
        {c.errors ? "异常" : done ? "已加工" : warn ? "待核验" : "已归档"} {c.files}
      </span>
    </Tooltip>;
  };
  return <div className="library-overview">
    {error&&<Alert type="error" showIcon message={error}/>}
    <Card size="small"><Table<{period:string}> size="small" rowKey="period" dataSource={periods.map(period=>({period}))} pagination={false} loading={loading} scroll={{x:1010, y:months.length > 3 ? 285 : undefined}} columns={[
      {title:"期间",width:136,render:(_,{period:p})=><Tooltip title={label(p)}><b>{p==="INIT"?"历史初始化":label(p)}</b></Tooltip>},
      ...columns.map(([k,title])=>({
        title, width:112,
        render:(_:unknown,{period:p}:{period:string})=>(
          <button type="button" className="library-month-cell" aria-pressed={period===p && category===k}
            aria-label={label(p)+" · "+title+"，查看原件"} onClick={()=>onSelect(p,k)}>
            {cell(p,k)}
          </button>
        ),
      })),
      {title:"财务凭证完整性",width:200,render:(_,{period:p})=>{
        if(!data)return "—";
        if(future(p))return <span className="library-state empty">未开始</span>;
        const n=core.filter(k=>data[p]?.[k]?.files).length;
        const review=progress?.reviews[p];
        const state=review?.valid?"done":p===nowPeriod?"saved":"warn";
        const caption=review?.valid?"已确认":review?"需重审":p===nowPeriod?"进行中":n===3?"待确认":"待补充";
        return <Space size={4}>
          <Tooltip title={review?.valid ? "确认人 "+review.confirmed_by : "银行流水、取得发票、开具发票"}>
            <span className={"library-state "+state}>{review?.valid ? <CheckCircleFilled/> : <ClockCircleFilled/>}{caption} {n}/3</span>
          </Tooltip>
          {progress?.can_confirm&&p!==nowPeriod&&!review?.valid&&<Button size="small" type="link"
            onClick={()=>{setReviewPeriod(p);setNoActivity([]);setReviewError("");}}>核对</Button>}
        </Space>;
      }}
    ]}/>
      <ArchiveCoverage year={year} period={period} category={category} refresh={refresh} />
    </Card>
    <Modal open={!!reviewPeriod} title={"确认财务凭证完整性 · "+(reviewPeriod?label(reviewPeriod):"")} onCancel={()=>{if(!reviewBusy)setReviewPeriod(null);}} onOk={()=>void confirm()} okText="确认完整" confirmLoading={reviewBusy} okButtonProps={{disabled:!reviewPeriod||core.some(k=>{const c=reviewPeriod?data?.[reviewPeriod]?.[k]:undefined;return c?.files?c.verified!==c.files:!noActivity.includes(k);})}}>
      <Alert type="info" message="请核对本期间所有银行账户及税务原表。仅确认原件完整性，不代表已加工或正式入账。" showIcon/>
      {core.map(k=>{const c=reviewPeriod?data?.[reviewPeriod]?.[k]:undefined;return <div key={k} style={{padding:"10px 0",display:"flex",justifyContent:"space-between"}}><b>{columns.find(x=>x[0]===k)?.[1]}</b>{c?.files?<Tag color={c.verified===c.files?"blue":"orange"}>已核验 {c.verified}/{c.files} 份</Tag>:<Checkbox checked={noActivity.includes(k)} onChange={e=>setNoActivity(v=>e.target.checked?[...v,k]:v.filter(x=>x!==k))}>本期间无发生</Checkbox>}</div>})}
      {reviewError&&<Alert type="error" message={reviewError} showIcon/>}
    </Modal></div>;
}
