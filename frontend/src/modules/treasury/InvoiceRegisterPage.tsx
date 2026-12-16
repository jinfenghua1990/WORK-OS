import { FileDropZone } from "../../shared/components/FileUpload";
import { Alert, Button, Checkbox, Input, Modal, Popover, Select, Space, Table, Tag, Tooltip } from "antd";
import { InfoCircleOutlined } from "@ant-design/icons";
import { useEffect, useMemo, useRef, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type BusinessLineItem, type EntityItem, type UserProfile } from "../../shared/api/l1";
import { l3Api, type InvoiceDTO, type InvoiceLineDTO, type InvoiceRegisterDTO, type InvoiceImportPreview, type InvoiceImportBatch, type InvoiceImportRecord, type InvoicePreviewDTO } from "../../shared/api/l3";
import { useLockedTableHeight } from "../../shared/hooks/useLockedTableHeight";
import { InvoicePreview } from "./InvoicePreview";

type Props = {
  direction: "input" | "output";
  currentUser: UserProfile;
  onNotify: (message: string) => void;
  onNavigate: (path: string) => void;
};

const readRoles = ["owner","finance_approver","finance_clerk","viewer"];
const writeRoles = ["owner","finance_approver","finance_clerk"];
const taxLabels: Record<string, string> = {
  pending: "待认证", verified_deductible: "已认证可抵扣",
  non_deductible: "不可抵扣", void: "作废",
};
const empty: InvoiceRegisterDTO = {items:[],total:0,scope_total:0,unassigned:0,page:1,page_size:50};
const RATE_COLORS: Record<string,string> = {"13":"blue","9":"cyan","6":"purple","3":"orange","1":"gold","0":"default"};
const RAW_INVOICE_COLUMNS = [
  ["序号","序号"],["数电发票号码","数电发票号码"],["销方识别号","销方识别号"],["销方名称","销方名称"],
  ["购方识别号","购方识别号"],["购买方名称","购买方名称"],["税收分类编码","税收分类编码"],
  ["特定业务类型","特定业务类型"],["货物或应税劳务名称","货物或应税劳务名称"],["规格型号","规格型号"],
  ["单位","单位"],["数量","数量"],["单价","单价"],["税率","税率"],["发票来源","发票来源"],
  ["发票状态","发票状态"],["是否正数发票","是否正数发票"],["发票风险等级","发票风险等级"],
  ["开票人","开票人"],["明细金额","明细金额"],["明细税额","明细税额"],["明细价税合计","明细价税合计"],
] as const;
const DEFAULT_RAW_COLUMNS = ["数电发票号码","销方识别号","购买方名称","货物或应税劳务名称","税收分类编码"];
const rateText=(value:string)=>{
  const n=Number(value);
  if(!Number.isFinite(n)) return value;
  return n<=1?`${Math.round(n*100)}%`:`${n}%`;
};

export function InvoiceRegisterPage({direction,currentUser,onNotify,onNavigate}: Props) {
  const title = direction === "input" ? "取得发票" : "开具发票";
  const canRead = currentUser.roles.some(r=>readRoles.includes(r));
  const canWrite = currentUser.roles.some(r=>writeRoles.includes(r));
  const [entities,setEntities] = useState<EntityItem[]>([]);
  const [lines,setLines] = useState<BusinessLineItem[]>([]);
  const [entityId,setEntityId] = useState<number>();
  const [year,setYear] = useState<number>();
  const [assignment,setAssignment] = useState("all");
  const [keyword,setKeyword] = useState("");
  const [search,setSearch] = useState("");
  const [page,setPage] = useState(1);
  const [pageSize,setPageSize] = useState(20);
  // 用户手动选过每页条数后不再自动改写；否则按屏幕可用高度自适应。
  const [sizePinned,setSizePinned] = useState(false);
  const [autoRows,setAutoRows] = useState(20);
  const { wrapRef, tableWrapRef, modH, tableBodyH } = useLockedTableHeight();
  const [data,setData] = useState<InvoiceRegisterDTO>(empty);
  const [reload,setReload] = useState(0);
  const [loading,setLoading] = useState(true);
  const [failure,setFailure] = useState("");
  const [preview,setPreview] = useState<InvoiceDTO|null>(null);
  const [face,setFace] = useState<{row:InvoiceDTO;data:InvoicePreviewDTO|null;loading:boolean;error:string}|null>(null);
  const [uploading,setUploading] = useState(false);
  const [uploadOpen,setUploadOpen] = useState(false);
  const [uploadEntity,setUploadEntity] = useState<number>();
  const [file,setFile] = useState<File|null>(null);
  const [importPreview,setImportPreview]=useState<InvoiceImportPreview|null>(null);
  const [batches,setBatches]=useState<InvoiceImportBatch[]>([]);
  const [historyOpen,setHistoryOpen]=useState(false);
  const [importError,setImportError]=useState("");
  const [savingId,setSavingId]=useState<number|null>(null);
  const [splitModal,setSplitModal]=useState<{
    row: InvoiceDTO;
    version: number;
    rows: {target:number|undefined;net:string;tax:string}[];
    reason: string;
    loading: boolean;
    saving: boolean;
    error: string;
  }|null>(null);
  const [selectedIds,setSelectedIds]=useState<number[]>([]);
  const [batchLineId,setBatchLineId]=useState<number>();
  const [batchClear,setBatchClear]=useState(false);
  const [batchOpen,setBatchOpen]=useState(false);
  const [batchBusy,setBatchBusy]=useState(false);
  const [batchError,setBatchError]=useState("");
  const [batchResult,setBatchResult]=useState<{updated:number;skipped:{id:number;invoice_no:string;reason:string}[]}|null>(null);
  const rawColumnStorageKey=`workos.invoice-register.columns.${direction}`;
  const [rawColumns,setRawColumns]=useState<string[]>(()=>{
    try{
      const saved=localStorage.getItem(`workos.invoice-register.columns.${direction}`);
      const parsed=saved?JSON.parse(saved):null;
      return Array.isArray(parsed)?parsed.filter((v):v is string=>typeof v==="string"):DEFAULT_RAW_COLUMNS.slice();
    }catch{return DEFAULT_RAW_COLUMNS.slice()}
  });
  useEffect(()=>{
    try{localStorage.setItem(rawColumnStorageKey,JSON.stringify(rawColumns))}catch{/* browser storage may be disabled */}
  },[rawColumnStorageKey,rawColumns]);

  const activeLines=lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code));

  async function submitBatch(){
    if(!canWrite||selectedIds.length===0)return;
    if(!batchClear&&!batchLineId){
      setBatchError("请选择要批量设置的归属业务线，或改用「批量清除归属」");
      return;
    }
    setBatchBusy(true);setBatchError("");
    try{
      const result=await l3Api.batchUpdateInvoiceBusinessLine(selectedIds,batchClear?null:(batchLineId??null));
      setBatchResult({updated:result.updated_count,skipped:result.skipped});
      onNotify(`批量归属完成：成功 ${result.updated_count} 张${result.skipped.length?`，跳过 ${result.skipped.length} 张（作废票）`:""}`);
      setBatchOpen(false);setSelectedIds([]);setBatchLineId(undefined);setBatchClear(false);
      setReload(n=>n+1);
    }catch(e){
      setBatchError(e instanceof Error?e.message:"批量调整归属失败");
    }finally{
      setBatchBusy(false);
    }
  }

  function selectPageRows(){
    const pageIds=data.items.filter(r=>r.tax_status!=="void").map(r=>r.id);
    setSelectedIds(prev=>Array.from(new Set([...prev,...pageIds])));
  }

  async function openSplit(row:InvoiceDTO){
    setSplitModal({
      row,
      version:0,
      rows:[{target:row.business_line_id??undefined,net:row.amount_excl_tax,tax:row.tax_amount}],
      reason:"财务归属分配",
      loading:true,
      saving:false,
      error:"",
    });
    try{
      const detail=await apiFetch<{version:number;net:string;tax:string;allocations:{business_line_id:number;net:string;tax:string}[]}>(`/api/v1/business-bridge/finance/invoices/${row.id}`);
      const initialRows=detail.allocations.length
        ? detail.allocations.map(a=>({target:a.business_line_id,net:a.net,tax:a.tax}))
        : [{target:row.business_line_id??undefined,net:detail.net,tax:detail.tax}];
      setSplitModal(prev=>prev?{...prev,version:detail.version,rows:initialRows,loading:false}:null);
    }catch(e){
      setSplitModal(prev=>prev?{...prev,loading:false,error:e instanceof Error?e.message:"读取归属明细失败"}:null);
    }
  }

  async function submitSplit(){
    if(!splitModal||!canWrite)return;
    const {row,version,rows,reason}=splitModal;
    if(!reason.trim()||rows.some(r=>!r.target||!r.net.trim()||!r.tax.trim())){
      setSplitModal(prev=>prev?{...prev,error:"请完整填写归属项目、未税金额、税额和原因"}:null);
      return;
    }
    setSplitModal(prev=>prev?{...prev,saving:true,error:""}:null);
    try{
      await apiFetch(`/api/v1/business-bridge/finance/invoices/${row.id}/allocations`,{
        method:"PUT",
        body:JSON.stringify({
          version,
          reason:reason.trim(),
          splits:rows.map(r=>({business_line_id:r.target,net:r.net.trim(),tax:r.tax.trim()})),
        }),
      });
      setReload(n=>n+1);
      onNotify(rows.length?`发票 ${row.invoice_no} 归属分配已更新`:"发票归属已撤回");
      setSplitModal(null);
    }catch(e){
      setSplitModal(prev=>prev?{...prev,saving:false,error:e instanceof Error?e.message:"保存归属失败"}:null);
    }
  }

  async function changeBusinessLine(row:InvoiceDTO, businessLineId:number|undefined){
    if(!canWrite)return;
    setSavingId(row.id);
    try{
      const updated=await l3Api.updateInvoiceBusinessLine(row.id, businessLineId ?? null);
      setReload(n=>n+1);
      onNotify(`发票 ${row.invoice_no} 归属已更新为「${businessName(updated.business_line_id)}」`);
    }catch(e){
      onNotify(e instanceof Error?e.message:"更新归属失败");
    }finally{
      setSavingId(null);
    }
  }
  async function history(){
    try{setBatches(await l3Api.invoiceImportBatches(direction));setHistoryOpen(true)}
    catch(e){onNotify(e instanceof Error?e.message:"读取批次失败")}
  }
  async function reopen(id:number){
    try{setImportPreview(await l3Api.invoiceImportBatch(id));setImportError("");setHistoryOpen(false)}
    catch(e){onNotify(e instanceof Error?e.message:"读取批次失败")}
  }
  async function commitImport(){
    if(!importPreview||!canWrite)return;
    setUploading(true);setImportError("");
    try{
      const result=await l3Api.confirmInvoiceImport(importPreview.batch_id);
      onNotify(result.already_confirmed?"批次已确认，无重复登记":`登记 ${result.created} 张，跳过重复 ${result.duplicates} 张`);
      setImportPreview(null);setReload(n=>n+1);
    }catch(e){setImportError(e instanceof Error?e.message:"确认失败")}
    finally{setUploading(false)}
  }

  async function openFace(row:InvoiceDTO){
    setFace({row,data:null,loading:true,error:""});
    try{setFace({row,data:await l3Api.invoiceFacePreview(row.id),loading:false,error:""})}
    catch(e){setFace({row,data:null,loading:false,error:e instanceof Error?e.message:"无法读取发票原件"})}
  }

  useEffect(()=>{
    if (!canRead) return;
    let active=true;
    Promise.all([l1Api.entities(),l1Api.businessLines()]).then(([e,b])=>{
      if(active){setEntities(e);setLines(b)}
    }).catch(e=>{if(active)onNotify(e instanceof Error?e.message:"档案读取失败")});
    return ()=>{active=false};
  },[canRead,onNotify,reload]);
  useEffect(()=>{
    if(!canRead)return;
    let active=true;
    setLoading(true);setFailure("");setData(empty);
    l3Api.invoiceRegister(direction,{entity_id:entityId,year,assignment,search,page,page_size:pageSize})
      .then(result=>{if(active)setData(result)})
      .catch(e=>{if(active)setFailure(e instanceof Error?e.message:"发票加载失败")})
      .finally(()=>{if(active)setLoading(false)});
    return ()=>{active=false};
  },[canRead,direction,entityId,year,assignment,search,page,pageSize,reload]);
  // A selection made under one filter must not silently survive a different scope.
  useEffect(()=>{setSelectedIds([])},[direction,entityId,year,assignment,search]);
  // 按屏幕剩余高度设置每页行数；表格按实际列宽显示，列多时使用横向滚动条。
  const recomputeRef = useRef<()=>void>(()=>{});
  useEffect(()=>{
    const el=tableWrapRef.current;
    if(!el)return;
    let raf=0;
    const recompute=()=>{
      cancelAnimationFrame(raf);
      raf=requestAnimationFrame(()=>{
        const box=el.getBoundingClientRect();
        const avail=window.innerHeight-box.top-16;
        setAutoRows(Math.max(5,Math.min(100,Math.floor((avail-40-56)/39))));
      });
    };
    recomputeRef.current=recompute;
    recompute();
    window.addEventListener("resize",recompute);
    const ro=new ResizeObserver(recompute);
    ro.observe(document.body);
    return ()=>{cancelAnimationFrame(raf);window.removeEventListener("resize",recompute);ro.disconnect()};
  },[]);
  useEffect(()=>{if(!loading)recomputeRef.current()},[loading,data.items.length,batchResult,failure]);
  useEffect(()=>{
    if(sizePinned)return;
    setPageSize(autoRows);
    setPage(1);
  },[autoRows,sizePinned]);

  async function upload(){
    if (!file||!uploadEntity||!canWrite) return;
    setUploading(true);
    try{
      const result=await l3Api.previewInvoiceImport(direction,file,uploadEntity);
      setImportPreview(result);setImportError("");
      setUploadOpen(false);setFile(null);
    }catch(e){onNotify(e instanceof Error?e.message:"导入失败")}
    finally{setUploading(false)}
  }

  const entityName=(id:number)=>entities.find(e=>e.id===id)?.name??`主体 #${id}`;
  const businessName=(id:number|null)=>id===null?"—":lines.find(b=>b.id===id)?.name??`业务 #${id}`;
  const isOffsetRow=(r:InvoiceDTO)=>r.red_offset_status==="full"||r.red_offset_status==="red";
  const strike=(r:InvoiceDTO,text:string)=><span className={isOffsetRow(r)?"wos-strike":undefined}>{text}</span>;
  const itemSummary=(r:InvoiceDTO)=>r.lines.map(l=>l.item_name).filter(Boolean).join("；")||r.remark||"—";
  const ownership=(r:InvoiceDTO)=>{
    if(r.red_offset_status==="full")return <Tag color="default">已红冲对冲</Tag>;
    if(r.red_offset_status==="red")return <Tag color="default">红字冲销票</Tag>;
    if(r.allocation_status==="invalid")return <Tag color="red">归属异常待核对</Tag>;
    if(r.legacy_only)return <Tag color="orange">旧归属待确认</Tag>;
    if(r.allocation_status==="partial")return <Tag color="orange">部分归属</Tag>;
    if((r.allocation_count??0)>1)return <Tag color="blue">拆分归属</Tag>;
    if(r.allocation_status==="unassigned"||r.business_line_id===null)return <Tag color="red">未归属</Tag>;
    return <Tag color="green">已归属</Tag>;
  };

  const pageSizeOptions = useMemo(
    ()=>Array.from(new Set([autoRows,20,50,100])).sort((a,b)=>a-b).map(String),
    [autoRows],
  );
  const extraInvoiceColumns = RAW_INVOICE_COLUMNS.filter(([key])=>rawColumns.includes(key)).map(([key,title])=>({
    title,
    key:`raw-${key}`,
    width:170,
    ellipsis:{showTitle:false},
    render:(_:unknown,r:InvoiceDTO)=>{
      const value=r.raw_invoice_fields?.[key]||(key==="货物或应税劳务名称"?r.lines.map(line=>line.item_name).filter(Boolean).join(" / "):"");
      return <Tooltip title={value}><span>{value||"—"}</span></Tooltip>;
    },
  }));

  if(!canRead) return <Alert type="warning" showIcon message="当前账号无权读取完整财务发票清单" description="后续业务负责人通过本项目财务单据入口查看自己的分配记录。"/>;
  return <div ref={wrapRef} className="wos-locked-page" style={{height:modH}}>
    <div className="wos-page-header">
      <div className="wos-page-title-row" style={{display:"flex",alignItems:"center",gap:10,flexWrap:"wrap"}}>
        <h1 className="wos-page-title" style={{margin:0}}>{title}</h1>
        {!loading&&!failure&&<Space size={4} wrap>
          <Tag color="blue" style={{marginInlineEnd:0}}>共 {data.scope_total}</Tag>
          <Tag color={data.unassigned?"red":"green"} style={{marginInlineEnd:0}}>未 {data.unassigned}</Tag>
          <Tag color="green" style={{marginInlineEnd:0}}>已 {data.scope_total-data.unassigned}</Tag>
          {canWrite&&<Tag color={selectedIds.length?"blue":"default"} style={{marginInlineEnd:0}}>选 {selectedIds.length}</Tag>}
        </Space>}
      </div>
      <div className="wos-header-actions">
        <Popover trigger="click" placement="bottomRight" content={<div style={{maxWidth:380}}>
          <div style={{fontWeight:600,marginBottom:8}}>选择要显示的原始字段</div>
          <Checkbox.Group value={rawColumns} onChange={v=>setRawColumns(v as string[])}
            options={RAW_INVOICE_COLUMNS.map(([value,label])=>({value,label}))}
            style={{display:"grid",gridTemplateColumns:"repeat(2,minmax(145px,1fr))",gap:"8px 12px"}}/>
          <Button size="small" style={{marginTop:10}} onClick={()=>setRawColumns(DEFAULT_RAW_COLUMNS.slice())}>恢复常用列</Button>
        </div>}>
          <Button>列设置</Button>
        </Popover>
        <Button onClick={()=>setReload(n=>n+1)}>刷新</Button>
        <Button onClick={()=>void history()}>导入批次</Button><Button onClick={()=>onNavigate("/evidence/files")}>原件中心</Button>
        {canWrite&&<Button type="primary" onClick={()=>{setFile(null);setUploadEntity(entities.some(e=>e.id===entityId&&e.is_active)?entityId:undefined);setUploadOpen(true)}}>导入{title}</Button>}
      </div>
    </div>
    <div className="card wos-locked-card" style={{padding:"8px 12px", marginTop:10}}>
      <Space size={[6,6]} wrap align="center">
        <Select placeholder="全部主体" allowClear style={{width:155}} value={entityId} options={entities.map(e=>({value:e.id,label:e.name}))} onChange={v=>{setEntityId(v);setPage(1)}}/>
        <Select placeholder="年份" allowClear style={{width:95}} value={year} options={Array.from({length:30},(_,i)=>new Date().getFullYear()+1-i).map(y=>({value:y,label:`${y} 年`}))} onChange={v=>{setYear(v);setPage(1)}}/>
        <Select style={{width:110}} value={assignment} options={[{value:"all",label:"全部归属"},{value:"unassigned",label:"未归属"},{value:"recorded",label:"已归属"}]} onChange={v=>{setAssignment(v);setPage(1)}}/>
        <Input.Search
          allowClear
          value={keyword}
          placeholder="关键词：号码/单位/开票内容"
          style={{width:220}}
          onChange={e=>{const v=e.target.value;setKeyword(v);if(!v){setSearch("");setPage(1)}}}
          onSearch={v=>{setSearch(v.trim());setPage(1)}}
        />
        {canWrite&&<>
          <Select
            style={{width:150}}
            placeholder="批量归属到..."
            allowClear
            value={batchLineId}
            disabled={batchClear}
            options={activeLines.map(l=>({value:l.id,label:l.name}))}
            onChange={v=>{setBatchLineId(v);setBatchClear(false)}}
          />
          <Button type="primary" disabled={selectedIds.length===0||batchClear||!batchLineId} onClick={()=>{setBatchError("");setBatchOpen(true)}}>批量归属</Button>
          <Button danger disabled={selectedIds.length===0} onClick={()=>{setBatchClear(true);setBatchLineId(undefined);setBatchError("");setBatchOpen(true)}}>清除</Button>
          <Button onClick={selectPageRows} disabled={!data.items.some(r=>r.tax_status!=="void")}>全选本页</Button>
          {selectedIds.length>0&&<Button onClick={()=>setSelectedIds([])}>取消</Button>}
          <Tooltip title="可先按关键词筛选（支持发票号码、往来单位、开票内容/备注），再点「全选本页」批量归属；勾选跨页保留，单次最多 500 张。">
            <InfoCircleOutlined style={{color:"#8c8c8c"}}/>
          </Tooltip>
        </>}
      </Space>
      {failure&&<Alert style={{marginTop:10}} showIcon type="error" message="发票加载失败" description={failure} action={<Button size="small" onClick={()=>setReload(n=>n+1)}>重试</Button>}/>}
      {batchResult&&(batchResult.skipped.length>0)&&<Alert style={{marginTop:10}} closable onClose={()=>setBatchResult(null)} showIcon type="warning" message={`批量归属完成：成功 ${batchResult.updated} 张，跳过 ${batchResult.skipped.length} 张`} description={<div style={{maxHeight:120,overflow:"auto"}}>{batchResult.skipped.map(s=><div key={s.id}>发票 {s.invoice_no}：{s.reason==="VOID_INVOICE"?"作废发票不可调整归属":s.reason}</div>)}</div>}/>}
      <div ref={tableWrapRef} className="wos-invoice-register-table wos-locked-table-wrap" style={{marginTop:10}}>
      <Table<InvoiceDTO> className="wos-table-compact" size="small" rowKey="id" loading={loading} dataSource={data.items} scroll={{x:"max-content",y:tableBodyH}}
        rowSelection={canWrite?{
          selectedRowKeys:selectedIds,
          preserveSelectedRowKeys:true,
          onChange:keys=>setSelectedIds(keys as number[]),
          getCheckboxProps:r=>({disabled:r.tax_status==="void",name:r.invoice_no}),
        }:undefined}
        pagination={{current:page,pageSize,total:data.total,showSizeChanger:true,pageSizeOptions:pageSizeOptions,showTotal:n=>`共 ${n} 张`}}
        onChange={p=>{
          const nextSize=p.pageSize??pageSize;
          if(nextSize!==pageSize)setSizePinned(true);
          setPage(nextSize!==pageSize?1:p.current??1);
          setPageSize(nextSize);
        }}
        locale={{emptyText:failure?"读取失败":loading?"正在读取":"当前范围暂无发票台账数据"}}
        onRow={r=>({onDoubleClick:()=>void openFace(r)})}
        rowClassName={r=>isOffsetRow(r)?"wos-row-red-offset":r.red_offset_status==="partial"?"wos-row-red-partial":""}
        columns={[
          {title:"归属状态",width:165,render:(_,r)=>ownership(r)},
          {title:"项目领取",width:220,render:(_,r)=>{
            const claims=r.project_claims??[];
            const label:Record<string,string>={unassigned_business:"待分配业务",available:"待项目领取",claimed:"已领取",blocked_red:"待关联原蓝票",not_required:"无需领取"};
            const status=r.project_claim_status??"unassigned_business";
            return <Space size={4} wrap><Tag color={status==="claimed"?"green":status==="available"?"orange":"default"}>{label[status]??status}</Tag>{claims.map((c,i)=><Tooltip key={`${c.target_id}-${i}`} title={[c.name,c.claimed_at?.slice(0,10)].filter(Boolean).join(" · ")}><Tag color="blue">{c.code||c.name||"项目"}</Tag></Tooltip>)}</Space>;
          }},
          {title:"所属业务（可调整）",width:180,render:(_,r)=>canWrite&&r.tax_status!=="void"&&(r.allocation_count??0)<2&&r.allocation_status!=="partial"&&r.allocation_status!=="invalid"?(
            <Select
              size="small"
              allowClear
              placeholder="未归属 · 点击选择"
              style={{width:"100%"}}
              loading={savingId===r.id}
              value={r.legacy_only?undefined:r.business_line_id??undefined}
              options={activeLines.map(l=>({value:l.id,label:l.name}))}
              onChange={v=>void changeBusinessLine(r,v)}
            />
          ):businessName(r.business_line_id)},
          {title:"操作",width:145,render:(_,r)=><Space size={0}>
            <Button size="small" type="link" disabled={!canWrite||r.tax_status==="void"} onClick={()=>void openSplit(r)}>分配/撤回</Button>
            <Button size="small" type="link" onClick={()=>void openFace(r)}>详情</Button>
          </Space>},
          {title:"红蓝字 / 对冲",width:150,ellipsis:{showTitle:false},render:(_,r)=>{
            if(r.tax_status==="void"){
              return <Tooltip title="发票已作废"><Tag color="default">已作废</Tag></Tooltip>;
            }
            if(r.is_red){
              return <Tooltip title={r.original_invoice_no?`对冲蓝票：${r.original_invoice_no}`:"红字冲销"}><Tag color="red">红字冲销</Tag></Tooltip>;
            }
            if(r.red_offset_status==="full"){
              return <Tooltip title={r.red_offset_invoice_nos?.length?`红票：${r.red_offset_invoice_nos.join(", ")}`:"已全额红冲"}><Tag color="default">蓝字·已全额红冲</Tag></Tooltip>;
            }
            if(r.red_offset_status==="partial"){
              return <Tooltip title={r.red_offset_invoice_nos?.length?`红票：${r.red_offset_invoice_nos.join(", ")}`:"部分红冲"}><Tag color="orange">蓝字·部分红冲 (-{r.red_flushed_amount})</Tag></Tooltip>;
            }
            return <Tag color="blue">蓝字</Tag>;
          }},

          {title:"经营主体",width:210,ellipsis:{showTitle:false},render:(_,r)=>{const n=entityName(r.entity_id);return <Tooltip title={n}><span>{n}</span></Tooltip>}},
          {title:"发票号码",dataIndex:"invoice_no",width:190,ellipsis:true,render:(v:string,r)=>strike(r,v)},
          {title:"开票日期",dataIndex:"issue_date",width:110},
          {title:direction==="input"?"销售方":"购买方",dataIndex:"counterparty_name",width:250,ellipsis:{showTitle:false},render:(v:string)=><Tooltip title={v}><span>{v||"—"}</span></Tooltip>},
          ...extraInvoiceColumns,
          {title:"开票内容",width:260,ellipsis:{showTitle:false},render:(_,r)=>{const s=itemSummary(r);return <Tooltip title={s}><span className={isOffsetRow(r)?"wos-strike":undefined}>{s}</span></Tooltip>}},
          {title:"税率",width:120,render:(_,r)=>{
            const rates=[...new Set(r.lines.map(l=>l.tax_rate).filter(Boolean))];
            if(!rates.length) return "—";
            return <Space size={4} wrap>{rates.map(v=><Tag key={v} color={RATE_COLORS[rateText(v).replace("%","")]??"default"}>{rateText(v)}</Tag>)}</Space>;
          }},
          {title:"未税金额",dataIndex:"amount_excl_tax",align:"right",width:110,render:(v:string,r)=>strike(r,v)},
          {title:"税额",dataIndex:"tax_amount",align:"right",width:100,render:(v:string,r)=>strike(r,v)},
          {title:"价税合计",dataIndex:"total_amount",align:"right",width:120,render:(v:string,r)=>strike(r,v)},
        ]}/>
      </div>
    </div>
    <Modal centered open={uploadOpen} title={`导入${title}原件`} onCancel={()=>{if(!uploading)setUploadOpen(false)}} onOk={()=>void upload()} okText="归档并预览" cancelText="取消" confirmLoading={uploading} okButtonProps={{disabled:!file||!uploadEntity}} maskClosable={!uploading} closable={!uploading}>
      <Alert type="warning" showIcon message={`请核实原表确属${title}，并选择票面本方经营主体。不会自动记账。`}/>
      <div style={{margin:"16px 0"}}>经营主体</div>
      <Select placeholder="必须选择经营主体" value={uploadEntity} onChange={setUploadEntity} style={{width:"100%"}} options={entities.filter(e=>e.is_active).map(e=>({value:e.id,label:e.name}))}/>
      <div style={{marginTop:16}}><FileDropZone accept=".xlsx" disabled={uploading} files={file?[file]:[]} onFiles={files=>setFile(files[0]??null)}/></div>
    </Modal>
    <Modal open={historyOpen} title={`${title}导入批次（最近100批）`} onCancel={()=>setHistoryOpen(false)} footer={null} width={850}>
      <Table<InvoiceImportBatch> size="small" rowKey="batch_id" dataSource={batches} columns={[
        {title:"原件",dataIndex:"filename"},{title:"主体",render:(_,r)=>entityName(r.entity_id)},
        {title:"状态",render:(_,r)=>r.status==="posted"?"已登记":r.error_count?"异常待核验":"待确认"},
        {title:"发票数",dataIndex:"total"},{title:"操作",render:(_,r)=><Button type="link" onClick={()=>void reopen(r.batch_id)}>查看</Button>}
      ]}/>
    </Modal>
    <Modal open={!!importPreview} title={`${title} · 导入复核`} width={1100} maskClosable={!uploading} closable={!uploading} onCancel={()=>{if(!uploading)setImportPreview(null)}} footer={<Space>
      <Button disabled={uploading} onClick={()=>setImportPreview(null)}>关闭</Button>
      {canWrite&&importPreview?.status!=="posted"&&importPreview?.status!=="dedup_archived"&&<Button type="primary" loading={uploading} disabled={importPreview?.status!=="validated"||!!importPreview?.errors.length} onClick={()=>void commitImport()}>确认登记发票（不记账）</Button>}
    </Space>}>
      {importPreview&&<>
        <Space wrap><Tag>{importPreview.filename}</Tag><Tag>{entityName(importPreview.entity_id)}</Tag>{importPreview.status==="dedup_archived"?<Tag color="green">全量去重</Tag>:<Tag color="blue">{importPreview.status==="posted"?"已登记":"待登记"} {importPreview.new_count} 张</Tag>}<Tag>重复 {importPreview.duplicate_count} 张</Tag></Space>
        {!!importPreview?.errors.length&&<Alert style={{margin:"12px 0"}} type="error" showIcon message="发现异常，禁止确认" description={<div style={{maxHeight:180,overflow:"auto"}}>{importPreview.errors.map((e,i)=><div key={i}>{e}</div>)}</div>}/>}
        {importError&&<Alert type="error" showIcon message={importError}/>}
        <Table<InvoiceImportRecord> size="small" rowKey="row" dataSource={importPreview.invoices} scroll={{x:950}} pagination={{pageSize:20}} columns={[
          {title:"状态",render:(_,r)=><Tag color={r.status==="new"?"green":r.status==="duplicate"?"default":"red"}>{r.status==="new"?(importPreview.status==="posted"?"已确认批次":"待登记"):r.status==="duplicate"?"重复":"冲突"}</Tag>},
          {title:"发票号",dataIndex:"invoice_no",width:195},{title:"日期",dataIndex:"issue_date",width:110},{title:"往来单位",dataIndex:"counterparty_name"},
          {title:"未税金额",dataIndex:"net",align:"right"},{title:"税额",dataIndex:"tax",align:"right"},{title:"价税合计",dataIndex:"gross",align:"right"},
          {title:"红冲原票",render:(_,r)=>r.is_red?r.original_invoice_no||"待关联":"—"},
        ]}/>
        <Alert type="info" message="确认后仅登记真实发票，未指定业务的记录标记为未归属；未关联蓝票的红票必须后续核验。"/>
      </>}
    </Modal>
    <Modal open={!!preview} onCancel={()=>setPreview(null)} footer={<Button onClick={()=>setPreview(null)}>关闭</Button>} width={960} title={`${title} · 台账明细预览（非税务原件）`}>
      {preview&&<>
        <Space wrap>{ownership(preview)}<Tag>{entityName(preview.entity_id)}</Tag><Tag>{preview.invoice_type}</Tag><Tag color={preview.is_red?"red":"blue"}>{preview.is_red?"红字":"蓝字"}</Tag>{preview.evidence_file_id&&<a href={`/api/v1/evidence/files/${preview.evidence_file_id}/download`} target="_blank" rel="noreferrer">下载归档原件</a>}{preview.import_batch_id&&<Button type="link" onClick={()=>onNavigate(`/evidence/imports?batch=${preview.import_batch_id}`)}>导入批次</Button>}</Space>
        <p>发票号码：{preview.invoice_no}　开票日期：{preview.issue_date}　发票代码：{preview.invoice_code||"—"}</p>
        <p>{direction==="input"?"销售方":"购买方"}：{preview.counterparty_name||"—"}　币种：{preview.currency_code}　所属业务：{businessName(preview.business_line_id)}</p>
        {preview.is_red&&<p>原蓝字发票：{preview.original_invoice_no||"待关联核验"}</p>}
        {!preview.is_red&&(preview.red_offset_status==="full"||preview.red_offset_status==="partial")&&(
          <p style={{color:"#cf1322"}}>红冲状态：{preview.red_offset_status==="full"?"已全额红冲对冲":"部分红冲"}（已冲减 {preview.red_flushed_amount}，关联红票：{preview.red_offset_invoice_nos?.join(", ")||"—"}）</p>
        )}
        <Table<InvoiceLineDTO> size="small" rowKey="id" pagination={false} dataSource={preview.lines} columns={[
          {title:"行号",dataIndex:"line_no",width:65},{title:"货物或服务",dataIndex:"item_name"},{title:"税率（小数）",dataIndex:"tax_rate",width:125},{title:"未税金额",dataIndex:"amount_excl_tax",align:"right"},{title:"税额",dataIndex:"tax_amount",align:"right"},{title:"价税合计",dataIndex:"total_amount",align:"right"},
        ]}/>
        <p style={{textAlign:"right"}}>未税合计：{preview.amount_excl_tax}　税额：{preview.tax_amount}　<strong>价税合计：{preview.total_amount}</strong></p>
        <p>备注：{preview.remark||"—"}　账务关联金额：{preview.linked_subledger_total}（不等于实际付款）</p>
        {direction==="input"&&<p>认证状态：{taxLabels[preview.tax_status]??preview.tax_status}</p>}
        <Alert type="info" showIcon message="业务归属确认及项目内部归纳将在下一增量实现，此处不产生分配、过账或核销。"/>
      </>}
    </Modal>
    {splitModal&&<Modal
      open
      title={`分配 / 撤回归属 · ${splitModal.row.invoice_no}`}
      width={780}
      confirmLoading={splitModal.saving}
      onCancel={()=>{if(!splitModal.saving)setSplitModal(null)}}
      footer={<Space>
        <Button disabled={splitModal.saving} onClick={()=>setSplitModal(null)}>取消</Button>
        <Button danger disabled={splitModal.saving||splitModal.loading} onClick={()=>setSplitModal(p=>p?{...p,rows:[]}:null)}>清空全部（撤回）</Button>
        <Button type="primary" loading={splitModal.saving} disabled={splitModal.loading} onClick={()=>void submitSplit()}>确认保存</Button>
      </Space>}
    >
      <div style={{marginBottom:10,padding:"8px 12px",background:"#fafafa",borderRadius:6,fontSize:13}}>
        <div><strong>{direction==="input"?"销售方":"购买方"}：</strong>{splitModal.row.counterparty_name}　<strong>未税：</strong>{splitModal.row.amount_excl_tax}　<strong>税额：</strong>{splitModal.row.tax_amount}　<strong>价税合计：</strong>{splitModal.row.total_amount}</div>
        <div style={{marginTop:4}}><strong>开票内容：</strong>{itemSummary(splitModal.row)}</div>
      </div>
      {splitModal.error&&<Alert type="error" showIcon message={splitModal.error} style={{marginBottom:10}}/>}
      {splitModal.rows.map((item,idx)=><Space key={idx} style={{display:"flex",marginBottom:8}} wrap>
        <Select
          style={{width:240}}
          placeholder="选择归属业务线"
          value={item.target}
          options={lines.filter(l=>l.is_active&&["coffee","exhibition","alsvid","shared"].includes(l.code)).map(l=>({value:l.id,label:l.name}))}
          onChange={v=>setSplitModal(p=>p?{...p,rows:p.rows.map((x,i)=>i===idx?{...x,target:v}:x)}:null)}
        />
        <Input style={{width:140}} value={item.net} placeholder="未税金额" onChange={e=>setSplitModal(p=>p?{...p,rows:p.rows.map((x,i)=>i===idx?{...x,net:e.target.value}:x)}:null)}/>
        <Input style={{width:120}} value={item.tax} placeholder="税额" onChange={e=>setSplitModal(p=>p?{...p,rows:p.rows.map((x,i)=>i===idx?{...x,tax:e.target.value}:x)}:null)}/>
        <Button danger onClick={()=>setSplitModal(p=>p?{...p,rows:p.rows.filter((_,i)=>i!==idx)}:null)}>移除</Button>
      </Space>)}
      <Button size="small" onClick={()=>setSplitModal(p=>p?{...p,rows:[...p.rows,{target:undefined,net:"",tax:"0"}]}:null)}>+ 增加拆分行</Button>
      <Input.TextArea rows={2} style={{marginTop:10}} value={splitModal.reason} placeholder="分配或撤回原因（必填）" onChange={e=>setSplitModal(p=>p?{...p,reason:e.target.value}:null)}/>
    </Modal>}
    <Modal open={batchOpen} title={batchClear?"批量清除归属":"批量设置归属"} onCancel={()=>{if(!batchBusy)setBatchOpen(false)}} onOk={()=>void submitBatch()} okText="确认执行" cancelText="取消" confirmLoading={batchBusy} okButtonProps={{danger:batchClear}} maskClosable={!batchBusy} closable={!batchBusy}>
      <Alert type={batchClear?"warning":"info"} showIcon message={batchClear?`将把已选 ${selectedIds.length} 张发票的归属清空为「未归属」。`:`将把已选 ${selectedIds.length} 张发票的归属设置为「${businessName(batchLineId??null)}」。`}/>
      <div style={{marginTop:12,fontSize:13,color:"#595959"}}>
        <div>· 每张发票写入一条审计日志，整批在同一个事务内提交，失败则全部不生效。</div>
        <div>· 作废发票会被跳过并在完成后列出。</div>
        <div>· 此操作同步业务发票池，不产生过账或核销。</div>
      </div>
      {batchError&&<Alert style={{marginTop:12}} type="error" showIcon message={batchError}/>}
    </Modal>
    {face&&<InvoicePreview data={face.data} loading={face.loading} error={face.error} close={()=>setFace(null)}
      project={businessName(face.row.business_line_id)}
      actions={<>
        {face.row.evidence_file_id&&<a href={`/api/v1/evidence/files/${face.row.evidence_file_id}/download`} target="_blank" rel="noreferrer">下载归档原件</a>}
        {face.row.import_batch_id&&<Button size="small" onClick={()=>onNavigate(`/evidence/imports?batch=${face.row.import_batch_id}`)}>导入批次</Button>}
        <Button size="small" onClick={()=>setPreview(face.row)}>台账明细</Button>
        <Button size="small" type="primary" onClick={()=>setFace(null)}>关闭</Button>
      </>}/>}
  </div>;
}
