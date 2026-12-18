import { FileUploadButton } from "../../shared/components/FileUpload";
import { useEffect, useState } from "react";
import { Modal, Pagination, Select, Spin } from "antd";
import { DownloadOutlined, ReloadOutlined } from "@ant-design/icons";
import { notifyIfSessionExpired } from "../../shared/api/client";
import { l1Api, type ArchiveBatchItem, type EvidenceFileItem, type OriginalGrid } from "../../shared/api/l1";

export type ArchiveCategory = "all" | "bank" | "input" | "output" | "other";
const titles: Record<ArchiveCategory, string> = { all: "原始凭证总览", bank: "银行流水原件", input: "取得发票原件（进项）", output: "开具发票原件（销项）", other: "其他原始凭证" };
const options = [
  {value:"bank_statement",label:"银行流水"}, {value:"invoice_input",label:"取得发票（进项）"},
  {value:"invoice_output",label:"开具发票（销项）"}, {value:"bank_receipt",label:"银行回单"},
  {value:"sales_ledger",label:"销售明细"}, {value:"tax_return",label:"税务回执"}, {value:"general",label:"其他"}
];
const defaults: Record<ArchiveCategory,string> = {all:"bank_statement",bank:"bank_statement",input:"invoice_input",output:"invoice_output",other:"general"};
const statuses: Record<string,string> = {posted:"已入库",validated:"待复核",confirmed:"待入库",dedup_archived:"全量去重",rejected:"已驳回",uploaded:"已归档",mapped:"已映射"};
const PAGE = 50, ROWS = 100;

export function OriginalFileModal({file,onClose}:{file: EvidenceFileItem | null; onClose:()=>void}) {
  const [sheet,setSheet] = useState(0), [page,setPage] = useState(1);
  const [grid,setGrid] = useState<OriginalGrid|null>(null), [url,setUrl] = useState<string|null>(null);
  const [error,setError] = useState(""), [busy,setBusy] = useState(false);
  const tabular = !!file && /\.(xlsx|csv|json)$/i.test(file.original_filename);
  const pdf = !!file && /\.pdf$/i.test(file.original_filename);
  const image = !!file && /\.(png|jpg|jpeg|gif|webp|bmp)$/i.test(file.original_filename);
  useEffect(()=>{setSheet(0);setPage(1);setGrid(null);setError("");},[file?.id]);
  useEffect(()=>{
    if (!file || !tabular) return;
    let ignore=false; setBusy(true);setGrid(null);setError("");
    l1Api.originalGrid(file.id,sheet,(page-1)*ROWS,ROWS).then(x=>{if(!ignore)setGrid(x);})
      .catch(e=>{if(!ignore)setError(String(e.message || e));}).finally(()=>{if(!ignore)setBusy(false);});
    return ()=>{ignore=true;};
  },[file?.id,tabular,sheet,page]);
  useEffect(()=>{
    setUrl(null); if(!file || (!pdf&&!image))return;
    let ignore=false, objectUrl:string|undefined;setBusy(true);setError("");
    const downloadUrl = `/api/v1/evidence/files/${file.id}/download`;
    fetch(downloadUrl,{credentials:"include"}).then(async res=>{
      notifyIfSessionExpired(res.status, downloadUrl);
      if(!res.ok)throw new Error("原件读取失败");
      const data=await res.blob(); if(ignore)return;
      objectUrl=URL.createObjectURL(pdf ? new Blob([data],{type:"application/pdf"}) : data);setUrl(objectUrl);
    }).catch(e=>{if(!ignore)setError(e.message);}).finally(()=>{if(!ignore)setBusy(false);});
    return ()=>{ignore=true;if(objectUrl)URL.revokeObjectURL(objectUrl);};
  },[file?.id,pdf,image]);
  return <Modal open={!!file} onCancel={onClose} footer={null} title={file?.original_filename} width="94vw" destroyOnClose>
    {file && <><div className="wos-toolbar">
      <span>不可变原件 · SHA-256 {file.sha256}</span>
      <a className="btn" href={`/api/v1/evidence/files/${file.id}/download`}><DownloadOutlined/> 下载原文件</a>
    </div>
    <Spin spinning={busy}>
      {error && <p role="alert">{error}；可下载原文件核对。</p>}
      {grid && <><div className="wos-toolbar"><Select value={sheet} options={grid.sheets.map((name,i)=>({label:name,value:i}))}
        onChange={v=>{setSheet(v);setPage(1);}}/><span>原表 {grid.total_rows} 行 · {grid.column_count} 列（含表头与空行）</span></div>
        <div className="wos-table-wrap" style={{maxHeight:"60vh",overflow:"auto"}}><table className="wos-table" style={{width:"max-content",minWidth:"100%"}}>
          <tbody>{grid.rows.map((row,i)=><tr key={grid.offset+i}><th style={{whiteSpace:"nowrap",color:"var(--text-muted)"}}>{grid.offset+i+1}</th>
            {Array.from({length:grid.column_count},(_,j)=><td key={j} style={{whiteSpace:"pre",fontVariantNumeric:"tabular-nums"}}>{row[j]??""}</td>)}</tr>)}</tbody>
        </table></div><Pagination current={page} pageSize={ROWS} total={grid.total_rows} showSizeChanger={false} onChange={setPage}/></>}
      {url && pdf && <iframe sandbox="" title="原始 PDF" src={url} style={{width:"100%",height:"65vh",border:0}}/>}
      {url && image && <img alt="原始凭证" src={url} style={{maxWidth:"100%",maxHeight:"65vh",objectFit:"contain"}}/>}
      {!tabular&&!pdf&&!image&&<p>此格式请下载原文件查看。</p>}
    </Spin></>}
  </Modal>;
}

export function OriginalArchive({category="all",onNotify,onNavigate}:{category?:ArchiveCategory;onNotify:(s:string)=>void;onNavigate?:(path:string)=>void}) {
  const [items,setItems]=useState<ArchiveBatchItem[]>([]), [total,setTotal]=useState(0), [page,setPage]=useState(1);
  const [uploadCategory,setUploadCategory]=useState(defaults[category]), [busy,setBusy]=useState(false), [version,setVersion]=useState(0);
  const [file,setFile]=useState<EvidenceFileItem|null>(null);
  const [counts,setCounts]=useState<Record<string,number>>({});
  useEffect(()=>{setPage(1);setUploadCategory(defaults[category]);setFile(null);},[category]);
  useEffect(()=>{
    let ignore=false;setBusy(true);setItems([]);
    l1Api.archiveBatches(category,(page-1)*PAGE,PAGE).then(r=>{if(!ignore){setItems(r.items);setTotal(r.total);setCounts(r.category_counts||{});}})
      .catch(e=>{if(!ignore){setTotal(0);onNotify(e.message);}}).finally(()=>{if(!ignore)setBusy(false);});
    return ()=>{ignore=true;};
  },[category,page,version,onNotify]);
  async function upload(chosen:File){
    setBusy(true);
    try{const autoProcess=["bank_statement","invoice_input","invoice_output","sales_ledger"].includes(uploadCategory);const result=await l1Api.uploadEvidence(chosen,uploadCategory,autoProcess);onNotify(result.deduplicated?"原件已存在，复用不可变原件":"原件已归档");setPage(1);setVersion(v=>v+1);}
    catch(err){onNotify(err instanceof Error?err.message:"上传失败");}
    finally{setBusy(false);}
  }
  return <div><div className="wos-page-header"><div><h1 className="wos-page-title">{titles[category]}</h1>
    <p className="wos-page-subtitle">按导入批次归档 · 双击打开完整原表 · 加工记录与原件分离</p></div>
    <div className="wos-header-actions">
      <Select value={uploadCategory} options={options.filter(o=>category==="all"||category==="bank"&&o.value==="bank_statement"||category==="input"&&o.value==="invoice_input"||category==="output"&&o.value==="invoice_output"||category==="other"&&["general","sales_ledger","tax_return","bank_receipt"].includes(o.value))} onChange={setUploadCategory}/>
      <FileUploadButton title="上传原件" disabled={busy} onFiles={files=>upload(files[0])} primary>上传原件</FileUploadButton>
      <button className="btn" onClick={()=>setVersion(v=>v+1)}><ReloadOutlined/> 刷新</button>
    </div></div>
    {category==="all" ? <Spin spinning={busy}><div className="kpi-grid">
      {(["bank","input","output","other"] as const).map(k=><button className="kpi-card" key={k} style={{textAlign:"left",cursor:"pointer"}} onClick={()=>onNavigate?.(`/evidence/${k}`)}>
        <div className="kpi-label">{titles[k]}</div><div className="kpi-value mono-num">{counts[k]??"—"}</div><div className="kpi-sub">归档批次 / 原件 · 点击查看</div>
      </button>)}</div><div className="card" style={{marginTop:12,padding:16}}>原始凭证共 {total} 条归档记录；各类金额随原始批次按币种独立核对。</div></Spin> :
    <div className="card"><div className="wos-toolbar"><b>归档记录 {total} 条</b><span>金额为原始记录汇总（不去重）；未识别字段显示 —</span></div>
      <Spin spinning={busy}><div className="wos-table-wrap"><table className="wos-table"><thead><tr>
        <th>导入时间</th><th>批次 / 原文件</th><th>日期范围</th><th>原始记录数</th><th>原始金额（分币种）</th><th>加工状态</th><th>异常 / 重复</th><th>操作</th>
      </tr></thead><tbody>{items.map(({file:f,batch:b,original_summary:s})=><tr key={b?`b${b.id}`:`f${f.id}`} onDoubleClick={()=>setFile(f)} style={{cursor:"pointer"}}>
        <td className="mono">{new Date(b?.created_at||f.created_at).toLocaleString("zh-CN")}</td>
        <td><div className="cell-primary">{f.original_filename}</div><div className="cell-sub">{b?.batch_code||"仅原件归档"} · 上传人 #{f.uploaded_by} · {options.find(o=>o.value===f.file_category.replace(/^import_/,""))?.label||f.file_category}</div></td>
        <td>{s?.date_start&&s.date_end?`${s.date_start} ～ ${s.date_end}`:"—"}</td>
        <td className="mono">{s?.record_count??b?.total_rows??"—"}</td>
        <td>{s&&Object.keys(s.amounts).length?Object.entries(s.amounts).map(([currency,amounts])=><div key={currency} className="mono">{currency} {Object.entries(amounts).map(([k,v])=>`${k} ${v??"—"}`).join(" / ")}</div>):"—"}</td>
        <td>{b?(b.summary_json.processing_outcome === "manual_cleanup" ? "已清理，待重新导入" : (statuses[b.status]||b.status)):"仅归档"}</td>
        <td>{b?`异常 ${b.error_rows} / 重复 ${b.summary_json.dedup_skipped_rows??b.summary_json.duplicates??"—"}`:"—"}</td>
        <td><div style={{display:"flex",gap:4,whiteSpace:"nowrap"}}><button className="btn btn-sm" onClick={()=>setFile(f)}>查看原件</button>
        {b&&!b.batch_type.startsWith("invoice_register_")&&<button className="btn btn-sm" onClick={()=>onNavigate?.(`/evidence/imports?batch=${b.id}`)}>加工记录</button>}
        {!b&&/\.(csv|xlsx|json)$/i.test(f.original_filename)&&<button className="btn btn-sm" disabled={busy} onClick={async()=>{setBusy(true);try{const batch=await l1Api.processEvidenceFile(f.id);setVersion(v=>v+1);onNavigate?.(`/evidence/imports?batch=${batch.id}`);}catch(e){onNotify(e instanceof Error?e.message:"加工失败");}finally{setBusy(false);}}}>自动加工</button>}
        <a className="btn btn-sm" href={`/api/v1/evidence/files/${f.id}/download`}><DownloadOutlined/></a></div></td>
      </tr>)}{!items.length&&<tr><td colSpan={8} style={{textAlign:"center",padding:24}}>暂无原件</td></tr>}</tbody></table></div></Spin>
      <Pagination current={page} pageSize={PAGE} total={total} showSizeChanger={false} onChange={setPage}/>
    </div>}<OriginalFileModal file={file} onClose={()=>setFile(null)}/></div>;
}

