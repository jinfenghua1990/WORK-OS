import { Alert, Button, Modal, Space, Table, Tag } from "antd";
import { useEffect, useRef, useState } from "react";
import { Details, detailRow, useDetail, type DetailRow } from "./DetailPreviews";
import { ContractGap, ContractProgress } from "./MeetingDashboard";
import { VerificationTag } from "./VerificationTag";
import { apiFetch } from "../../shared/api/client";

type Attachment={id:number;original_filename:string;content_type:string;byte_size:number;sha256:string;primary:boolean};
const base="/api/v1/projects/exhibitions/contracts/";
const message=(e:unknown)=>e instanceof Error?e.message:String(e);

export function ContractAttachments({contractId,name,canWrite,onClose}:{contractId:number;name:string;canWrite:boolean;onClose:()=>void}){
  const root=base+contractId+"/attachments";
  const detail=useDetail<DetailRow>(base+contractId+"/detail");
  const [rows,setRows]=useState<Attachment[]>([]);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [preview,setPreview]=useState<{url:string;type:string;name:string}|null>(null);
  const input=useRef<HTMLInputElement>(null);
  const uploading=useRef(false);
  const controller=useRef<AbortController|null>(null);
  useEffect(()=>{
    const c=new AbortController();
    setBusy(true);
    apiFetch<Attachment[]>(root,{signal:c.signal}).then(setRows).catch(e=>{if(!c.signal.aborted)setError(message(e))}).finally(()=>{if(!c.signal.aborted)setBusy(false)});
    return()=>{c.abort();controller.current?.abort()};
  },[root]);
  useEffect(()=>()=>{if(preview)URL.revokeObjectURL(preview.url)},[preview]);
  async function upload(files:File[]){
    if(!canWrite||busy||uploading.current||!files.length)return;
    uploading.current=true;setBusy(true);setError("");
    const c=new AbortController();controller.current=c;
    const errors:string[]=[];
    try{
      for(const file of files){
        if(c.signal.aborted)break;
        if(file.size>25*1024*1024||!file.size){errors.push(file.name+"：附件不能为空，单文件不得超过25MB");continue}
        const fd=new FormData();fd.append("file",file);
        try{
          const response=await fetch(root,{method:"POST",body:fd,signal:c.signal});
          const data=await response.json();
          if(!response.ok)throw new Error(data.message??"上传失败");
          if(!c.signal.aborted)setRows(data as Attachment[]);
        }catch(e){if(!c.signal.aborted)errors.push(file.name+"："+message(e))}
      }
      if(!c.signal.aborted)setError(errors.join("；"));
    }finally{uploading.current=false;if(!c.signal.aborted)setBusy(false)}
  }
  async function open(row:Attachment){
    setError("");setBusy(true);setPreview(null);
    const c=new AbortController();controller.current=c;
    try{
      const response=await fetch(root+"/"+row.id+"?preview=true",{signal:c.signal});
      if(!response.ok)throw new Error("无法读取合同原件 ("+response.status+")");
      const blob=await response.blob();
      if(c.signal.aborted)return;
      if(blob.type==="application/pdf"||["image/png","image/jpeg","image/gif","image/webp"].includes(blob.type)){
        setPreview({url:URL.createObjectURL(blob),type:blob.type,name:row.original_filename});
      }else{setError("此文件格式暂不支持在线预览，请下载原件。")}
    }catch(e){if(!c.signal.aborted)setError(message(e))}finally{if(!c.signal.aborted)setBusy(false)}
  }
  return <Modal open width={1050} title={"合同详情及附件 · "+name} onCancel={onClose} footer={<Button onClick={onClose}>关闭</Button>}>
    {detail.error&&<Alert type="error" message={detail.error}/>}
    {detail.data&&<Details row={detail.data} fields={[["contract_no","合同编号"],["name","合同名称"],["contract_role_label","类型"],["gross_amount","合同金额"],["party_name","往来单位"],["status","状态"],["parent_contract_no","主合同"],["note","备注"]]}/>}
    {detail.data&&<Space wrap style={{margin:"12px 0"}}><div><strong>收付款执行</strong><ContractProgress row={detail.data} kind="payment"/><div>待处理：<ContractGap row={detail.data} kind="payment"/></div></div><div><strong>发票执行</strong><ContractProgress row={detail.data} kind="invoice"/><div>待处理：<ContractGap row={detail.data} kind="invoice"/></div></div><div><strong>票款自动校验</strong><div><VerificationTag value={detail.data.verification}/></div></div></Space>}
    <Alert type="info" message="合同原件统一归档，SHA-256 去重；本处仅维护附件引用。PDF、图片支持预览，Word、Excel 等保留原件下载。" showIcon/>
    {error&&<Alert type="error" message={error} style={{marginTop:8}}/>}
    {canWrite&&<div tabIndex={0} role="group" aria-label="合同附件上传区" style={{border:"1px dashed #91a5ba",borderRadius:6,padding:20,margin:"12px 0",textAlign:"center"}}
      onDragOver={e=>{e.preventDefault();e.dataTransfer.dropEffect=busy?"none":"copy"}}
      onDrop={e=>{e.preventDefault();void upload(Array.from(e.dataTransfer.files))}}
      onPaste={e=>{const files=Array.from(e.clipboardData.files);if(files.length){e.preventDefault();void upload(files)}}}>
      <input ref={input} type="file" multiple hidden onChange={e=>{const files=Array.from(e.target.files??[]);e.target.value="";void upload(files)}}/>
      <Button type="primary" loading={busy} onClick={()=>input.current?.click()}>选择合同附件</Button>
      <div style={{marginTop:8}}>或将文件拖入此处；点击此区域后 Ctrl+V 粘贴剪贴板文件/截图（支持多文件）</div>
    </div>}
    <Table<Attachment> rowKey="id" size="small" loading={busy} dataSource={rows} onRow={r=>detailRow(()=>{if(!busy)void open(r)})} columns={[
      {title:"文件名称",dataIndex:"original_filename",render:(v,r)=><>{v} {r.primary&&<Tag>主原件</Tag>}</>},
      {title:"大小",dataIndex:"byte_size",render:v=>Math.ceil(Number(v)/1024)+" KB"},
      {title:"SHA-256",dataIndex:"sha256",render:v=><span title={v}>{String(v).slice(0,12)}…</span>},
      {title:"操作",render:(_,r)=><Space><Button disabled={busy} size="small" onClick={()=>void open(r)}>预览</Button><Button size="small" href={root+"/"+r.id}>下载原件</Button></Space>}
    ]}/>
    {preview&&<section style={{marginTop:12}}>
      <Space><strong>{preview.name}</strong><Button size="small" onClick={()=>setPreview(null)}>关闭预览</Button></Space>
      {preview.type==="application/pdf"?<iframe title={preview.name} src={preview.url} style={{width:"100%",height:"65vh",border:0}}/>:
        <img src={preview.url} alt={preview.name} style={{display:"block",maxWidth:"100%",maxHeight:"65vh",margin:"8px auto"}}/>}
    </section>}
  </Modal>
}
