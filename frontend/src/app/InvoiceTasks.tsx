import {useEffect,useState} from "react";
import {Alert,Button,Modal,Table,Tag,message} from "antd";
export async function queueRequest(direction:string,options:RequestInit={}){
  return fetch("/api/v1/treasury/invoice-queue/"+direction,{...options,credentials:"include"});
}

export function isLocalQueueAvailable() {
  return ["127.0.0.1", "localhost"].includes(location.hostname) && location.port === "8086";
}

export async function importQueueRequest(kind:"bank_statement"|"sales_ledger"|`jobs/${number}`,options:RequestInit={}){
  if(!isLocalQueueAvailable())
    throw new Error("当前环境尚未配置后台导入");
  return fetch("/api/v1/import-queue/"+kind,{...options,credentials:"include"});
}
export async function submitImportFiles(kind:"bank_statement"|"sales_ledger",files:File[]){
  const form=new FormData();
  files.forEach(f=>form.append("files",f));
  window.dispatchEvent(new Event("invoice:start"));
  try{
    const res=await importQueueRequest(kind,{method:"POST",body:form});
    if(!res.ok){const body=await res.json().catch(()=>({}));throw new Error(body.message||"文件接收失败")}
    window.dispatchEvent(new Event("invoice:refresh"));
  }finally{window.dispatchEvent(new Event("invoice:end"))}
}
type StructuredKind="item_archive"|"warehouse_archive"|"purchase_inbound"|"original";
const structuredNames:Record<StructuredKind,string>={item_archive:"货品档案",warehouse_archive:"仓库档案",purchase_inbound:"采购入库",original:"原始凭证"};
async function structuredRequest(kind:StructuredKind|"all"|`jobs/${number}`,options:RequestInit={}){
  if(!isLocalQueueAvailable())
    throw new Error("当前环境尚未配置后台导入");
  return fetch("/api/v1/structured-import/"+kind,{...options,credentials:"include"});
}
export async function submitStructuredImport(kind:StructuredKind,files:File[],settings:Record<string,unknown>){
  const form=new FormData();
  form.append("settings",JSON.stringify(settings));
  files.forEach(f=>form.append("files",f));
  window.dispatchEvent(new Event("invoice:start"));
  try{
    const res=await structuredRequest(kind,{method:"POST",body:form});
    if(!res.ok){const body=await res.json().catch(()=>({}));throw new Error(body.message||"文件接收失败")}
    window.dispatchEvent(new Event("invoice:refresh"));
  }finally{window.dispatchEvent(new Event("invoice:end"))}
}

const labels={queued:"排队中",running:"处理中",done:"已完成",error:"异常"};
type Job={id:number;name:string;state:keyof typeof labels;detail:string;kind:string;_grp?:"invoice"|"import"|"structured";_key?:string};
export default function InvoiceTasks({finance}:{finance:boolean}){
 const [jobs,setJobs]=useState<Job[]>([]);
 const [open,setOpen]=useState(false);
 const [sending,setSending]=useState(0);
 const [offline,setOffline]=useState(false);
 const [tick,setTick]=useState(0);
 useEffect(()=>{
   const start=()=>setSending(n=>n+1);
   const end=()=>setSending(n=>Math.max(0,n-1));
   const refresh=()=>setTick(n=>n+1);
   window.addEventListener("invoice:start",start);
   window.addEventListener("invoice:end",end);
   window.addEventListener("invoice:refresh",refresh);
   return ()=>{
     window.removeEventListener("invoice:start",start);
     window.removeEventListener("invoice:end",end);
     window.removeEventListener("invoice:refresh",refresh);
   };
 },[]);
 const pending=jobs.filter(j=>j.state==="running"||j.state==="queued").length;
 const failed=jobs.filter(j=>j.state==="error").length;
 useEffect(()=>{
   let active=true,timer=0;
   const clearTimer=()=>{if(timer){window.clearTimeout(timer);timer=0}};
   async function check(){
     clearTimer();
     if(!active)return;
     if(document.visibilityState==="hidden"){ schedule(); return; }
     try{
       const localOk=isLocalQueueAvailable();
       const steps: Array<[() => Promise<Job[]>, string[]]> = [];
       if(finance){
         steps.push([async()=>{
           const response=await queueRequest("input");
           if(!response.ok)throw Error();
           return (await response.json() as Job[]).map((j):Job=>({...j,kind:"取得发票",_grp:"invoice",_key:"input"}));
         }, ["取得发票"]]);
         steps.push([async()=>{
           const response=await queueRequest("output");
           if(!response.ok)throw Error();
           return (await response.json() as Job[]).map((j):Job=>({...j,kind:"开具发票",_grp:"invoice",_key:"output"}));
         }, ["开具发票"]]);
       } else {
         steps.push([async()=>[], ["取得发票"]], [async()=>[], ["开具发票"]]);
       }
       if(localOk){
         for (const [kind, label] of [["bank_statement", "银行流水"], ["sales_ledger", "销售单"]] as const) {
           steps.push([async()=>{
             const response=await importQueueRequest(kind);
             if(!response.ok)throw Error();
             return (await response.json() as Job[]).map((j):Job=>({...j,kind:label,_grp:"import",_key:kind}));
           }, [label]]);
         }
         steps.push([async()=>{
           const response=await structuredRequest("all");
           if(!response.ok)throw Error();
           return (await response.json() as Array<Job&{kind:StructuredKind}>)
             .map((j):Job=>({...j,kind:structuredNames[j.kind]??j.kind,_grp:"structured",_key:j.kind}));
         }, Object.values(structuredNames)]);
       } else {
         steps.push([async()=>[], ["取得发票"]], [async()=>[], ["开具发票"]], [async()=>[], ["银行流水"]], [async()=>[], ["销售单"]], [async()=>[], Object.values(structuredNames)]);
       }
       const results: PromiseSettledResult<Job[]>[] = [];
       for(const [run] of steps){
         if(!active)return;
         try{results.push({status:"fulfilled",value:await run()})}
         catch(error){results.push({status:"rejected",reason:error})}
       }
       if(!active)return;
       const groups=results.filter((r):r is PromiseFulfilledResult<Job[]>=>r.status==="fulfilled").map(r=>r.value);
       const names=steps.map(([,labels])=>labels);
       const refreshed=new Set(results.flatMap((r,i)=>r.status==="fulfilled"?names[i]:[]));
       if(groups.length)setJobs(old=>[...old.filter(j=>!refreshed.has(j.kind)),...groups.flat()].sort((a,b)=>b.id-a.id));
       setOffline(results.some(r=>r.status==="rejected"));
       if(groups.length===results.length&&pending&&!groups.flat().some(j=>["running","queued"].includes(j.state)))window.dispatchEvent(new Event("invoice:finished"));
     }catch{if(active)setOffline(true)}
     schedule();
   }
   function schedule(){
     clearTimer();
     if(active)timer=window.setTimeout(()=>{timer=0;void check()},pending||open?15000:45000);
   }
   const onVisibility=()=>{
     if(document.visibilityState==="visible"){clearTimer();void check()}
   };
   document.addEventListener("visibilitychange",onVisibility);
   void check();
   return ()=>{active=false;clearTimer();document.removeEventListener("visibilitychange",onVisibility)};
 },[tick,pending,open,finance]);
 const removeOne=async(j:Job)=>{
   try{
     let res:Response;
     if(j._grp==="structured") res=await structuredRequest(`jobs/${j.id}`,{method:"DELETE"});
     else if(j._grp==="import") res=await importQueueRequest(`jobs/${j.id}`,{method:"DELETE"});
     else res=await queueRequest("jobs/"+j.id,{method:"DELETE"});
     if(!res.ok){const body=await res.json().catch(()=>({}));throw new Error(body.message||"清除失败")}
     setTick(n=>n+1);
   }catch(e){message.error(e instanceof Error?e.message:"清除失败")}
 };
 const clearFinished=async()=>{
   const calls: Promise<Response>[] = [];
   if(finance){
     calls.push(queueRequest("input",{method:"DELETE"}),queueRequest("output",{method:"DELETE"}));
   }
   if(isLocalQueueAvailable()){
     calls.push(
       importQueueRequest("bank_statement",{method:"DELETE"}),
       importQueueRequest("sales_ledger",{method:"DELETE"}),
       structuredRequest("all",{method:"DELETE"}),
     );
   }
   const res = await Promise.allSettled(calls);
   const failedAny = res.some(r => r.status === "rejected" || !r.value.ok);
   if (failedAny) message.warning("部分任务队列清理未完成，请稍后重试");
   setTick(n=>n+1);
 };
 const status=offline?"状态未知":sending?"传送中":pending?"处理中 "+pending:jobs.length?"已完成 "+(jobs.length-failed):"暂无任务";
 return <>
   <button type="button" aria-live="polite" onClick={()=>setOpen(true)} style={{flexShrink:0,whiteSpace:"nowrap",border:0,borderRadius:16,padding:"5px 12px",cursor:"pointer",fontWeight:600,color:"#fff",background:offline||failed?"#ba312b":sending||pending?"#2759d9":"#107456"}}>
     导入 · {status}{failed>0?" · 异常 "+failed:""}
   </button>
   <Modal title="后台导入任务" open={open} width="min(1200px, 94vw)" onCancel={()=>setOpen(false)} footer={null}>
    {offline&&<Alert type="warning" message="任务状态暂时无法更新，以下为上次读取结果"/>}
    <div style={{display:"flex",justifyContent:"flex-end",marginBottom:8}}>
      <Button size="small" disabled={!jobs.some(j=>j.state==="done"||j.state==="error")} onClick={()=>void clearFinished()}>清理已完成/异常</Button>
    </div>
    <Table<Job> rowKey={j=>j.kind+"-"+j.id} dataSource={jobs} size="small" scroll={{x:900}} columns={[
      {title:"类型",dataIndex:"kind",width:120,render:(v:string)=><span style={{whiteSpace:"nowrap"}}>{v}</span>},{title:"文件",dataIndex:"name",width:320,ellipsis:true},
      {title:"状态",width:115,render:(_,j)=><Tag color={j.state==="error"?"red":j.state==="done"?"green":"blue"}>{labels[j.state]}</Tag>},
      {title:"结果",dataIndex:"detail"},
      {title:"操作",width:70,render:(_,j)=>(j.state==="done"||j.state==="error")
        ?<Button type="link" size="small" danger style={{padding:0}} onClick={()=>void removeOne(j)}>清除</Button>
        :null}
    ]}/>
   </Modal>
 </>;
}
