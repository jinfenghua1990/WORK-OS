import { Alert, Button, Card, Input, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { CooperationOverview } from "./CooperationOverview";
import { apiFetch } from "../../shared/api/client";

type Row={id?:number;entity_id:number;entity_name:string;currency:string;project_no?:string;name?:string;status?:string;line_count?:number;project_count?:number;booked_project_count?:number;revenue:string|null;expense:string|null;profit:string|null};
type Report={period:string|null;projects:Row[];totals:Row[]};
const status:Record<string,string>={preparing:"筹备",executing:"执行中",closing:"结算中",settled:"已结清",archived:"已归档",cancelled:"取消"};
const moneyColumns=[["revenue","已归属收入"],["expense","已归属成本费用"],["profit","已归属损益净额"]].map(([dataIndex,title])=>({dataIndex,title,render:(v:string|null)=>v??"未确认"}));

export function MeetingsOverview(){
  const [period,setPeriod]=useState("");
  const [query,setQuery]=useState("");
  const [version,setVersion]=useState(0);
  const [data,setData]=useState<Report|null>(null);
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    setLoading(true);setError("");setData(null);
    apiFetch<Report>("/api/v1/projects/exhibitions/operating-overview"+(query?"?period="+encodeURIComponent(query):""),{signal:controller.signal})
      .then(r=>{if(!controller.signal.aborted)setData(r)})
      .catch(e=>{if(!controller.signal.aborted)setError(e instanceof Error?e.message:String(e))})
      .finally(()=>{if(!controller.signal.aborted)setLoading(false)});
    return()=>controller.abort();
  },[query,version]);
  return <section><h2>会务经营总览</h2>
    <Alert type="info" showIcon message="按当前账号可查看的会议、经营主体及本位币汇总已过账损益；未归属会议的团队费用、个人费用和其他损益不计入，不代表公司完整利润。" />
    <Space wrap style={{margin:"12px 0"}}><Input type="month" style={{width:170}} value={period} aria-label="核算期间" onChange={e=>setPeriod(e.target.value)}/><Button loading={loading} onClick={()=>{setQuery(period);setVersion(n=>n+1)}}>查询</Button><Button onClick={()=>{setPeriod("");setQuery("");setVersion(n=>n+1)}}>全部期间</Button></Space>
    {error&&<Alert type="error" message={error}/>}
    <Card size="small" title={"经营主体汇总 · "+(query||"全部期间")}>
      <Table loading={loading} size="small" rowKey={r=>r.entity_id+":"+r.currency} dataSource={data?.totals??[]} pagination={false} columns={[{title:"经营主体",dataIndex:"entity_name"},{title:"本位币",dataIndex:"currency"},{title:"可见会议数",dataIndex:"project_count"},{title:"有损益分录会议",dataIndex:"booked_project_count"},...moneyColumns]}/>
    </Card>
    <Card size="small" title="会议明细" style={{marginTop:12}}>
      <Table loading={loading} size="small" rowKey={r=>String(r.id)} dataSource={data?.projects??[]} columns={[{title:"经营主体",dataIndex:"entity_name"},{title:"会议编号",dataIndex:"project_no"},{title:"名称",dataIndex:"name"},{title:"状态",dataIndex:"status",render:v=><Tag>{status[v]??v}</Tag>},{title:"本位币",dataIndex:"currency"},...moneyColumns]}/>
    </Card>
    <CooperationOverview/>
  </section>
}
