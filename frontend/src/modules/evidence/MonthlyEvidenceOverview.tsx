import { useEffect, useState } from "react";
import { Alert, Button, Card, Select, Space, Table, Tag } from "antd";
import { l1Api } from "../../shared/api/l1";
const columns = [["bank","银行流水"],["input","取得发票"],["output","开具发票"],["purchase","采购入库"],["sale","销售出库"],["sales_ledger","销售明细账"],["other","其他凭证"]] as const;
type Periods = Record<string,Record<string,{files:number;verified:number;processed:number;errors:number}>>;
export default function MonthlyEvidenceOverview({onNavigate}:{onNavigate:(path:string)=>void}) {
  const today = new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Shanghai",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  const nowYear = Number(today.slice(0,4)), nowPeriod = today.slice(0,7);
  const [year,setYear] = useState(nowYear), [data,setData] = useState<Periods|null>(null);
  const [loading,setLoading] = useState(false), [error,setError] = useState(""), [refresh,setRefresh] = useState(0);
  useEffect(()=>{
    let alive=true;setData(null);setLoading(true);setError("");
    l1Api.monthlyEvidenceProgress(year).then(r=>{if(alive)setData(r.periods);}).catch(e=>{if(alive)setError(e instanceof Error?e.message:"读取月度进度失败");}).finally(()=>{if(alive)setLoading(false);});
    return ()=>{alive=false;};
  },[year,refresh]);
  const periods = [...(year===2026?["INIT"]:[]), ...Array.from({length:12},(_,i)=>year+"-"+String(i+1).padStart(2,"0")).filter(p=>p>="2026-11"),"MIXED","UNVERIFIED"];
  const go=(period:string,category:string)=>onNavigate("/evidence/upload?"+new URLSearchParams({year:String(year),period,category}).toString());
  const label=(p:string)=>p==="INIT"?"历史初始化（截至 2026-10-31）":p==="MIXED"?"跨期间":p==="UNVERIFIED"?"期间待核验":Number(p.slice(-2))+" 月";
  const future=(p:string)=>/^\d{4}-\d{2}$/.test(p)&&p>nowPeriod;
  const cell=(p:string,k:string)=>{
    const c=data?.[p]?.[k];if(!data)return "—";
    if(!c?.files)return <Tag color={future(p)||p===nowPeriod||p==="UNVERIFIED"||p==="MIXED"?"default":"orange"}>{future(p)?"未开始":"未上传"}</Tag>;
    return <Space direction="vertical" size={0}><Tag color={c.errors?"red":c.processed===c.files?"green":c.verified===c.files?"blue":"orange"}>{c.errors?"有异常":c.processed===c.files?"已加工":c.verified===c.files?"已归档":"待核验"} · {c.files} 份</Tag><span style={{fontSize:11}}>入库/去重 {c.processed}/{c.files}</span></Space>;
  };
  return <div><div className="wos-page-header"><div><h1 className="wos-page-title">原始凭证总览</h1><p className="wos-page-subtitle">按业务年度检查凭证归档及加工进度</p></div>
    <Space><Select value={year} onChange={setYear} style={{width:120}} options={Array.from({length:Math.max(2,nowYear-2026+2)},(_,i)=>({value:2026+i,label:(2026+i)+" 年"}))}/><Button onClick={()=>setRefresh(v=>v+1)}>刷新</Button><Button type="primary" onClick={()=>go("all","bank")}>导入原始凭证</Button></Space></div>
    <Alert showIcon type="info" style={{marginBottom:12}} message="历史初始化截至 2026-10-31；2026-11 起按自然月。双击凭证单元格进入相应月份及类型。已上传不等于整月完整，无发生月份须单独核对。"/>
    {error&&<Alert type="error" showIcon message={error}/>}
    <Card size="small"><Table<{period:string}> size="small" rowKey="period" dataSource={periods.map(period=>({period}))} pagination={false} loading={loading} scroll={{x:1250}} columns={[
      {title:"期间",width:180,render:(_,{period:p})=><b>{label(p)}</b>},
      ...columns.map(([k,title])=>({title,width:130,render:(_:unknown,{period:p}:{period:string})=><div tabIndex={0} role="button" onKeyDown={e=>{if(e.key==="Enter")go(p,k);}} onDoubleClick={()=>go(p,k)} style={{cursor:"pointer",minHeight:30}}>{cell(p,k)}</div>})),
      {title:"月度进度",width:150,render:(_,{period:p})=>{if(!data)return "—";if(future(p))return <Tag>未开始</Tag>;if(p==="UNVERIFIED"||p==="MIXED")return <Tag color="orange">单独核验</Tag>;const n=["bank","input","output"].filter(k=>data[p]?.[k]?.files).length;return <Space direction="vertical" size={0}><Tag color={p===nowPeriod?"blue":"orange"}>{p===nowPeriod?"本月进行中":n===3?"待完整性确认":"待补充/核对"}</Tag><span>财务类别已有 {n}/3</span></Space>}}
    ]}/></Card></div>;
}
