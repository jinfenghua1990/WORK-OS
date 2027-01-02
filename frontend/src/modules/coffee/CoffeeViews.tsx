import { SalesBilling, SalesBillingBatchBar, linkText, useBillingLinks } from "./SalesBilling";
/// <reference types="vite/client" />
﻿import {
  CloudSyncOutlined,
  CoffeeOutlined,
  ContainerOutlined,
  PlusOutlined,
  ReloadOutlined,
  ShopOutlined,
  ThunderboltOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import { Modal, Alert, Button, Input, InputNumber, Pagination, Progress, Radio, Select, Table, Tabs, Tag } from "antd";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { notifyIfSessionExpired } from "../../shared/api/client";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem, type UomItem, type UserProfile } from "../../shared/api/l1";
import { buildQuickInvoiceUrl } from "../../shared/utils/quickInvoice";
import { formatCents, sumCents } from "../../shared/utils/money";
import { salesInvoiceContract } from "./salesInvoiceContract";
import {
  coffeeApi,
  coffeeReceiptApi,
  type CoffeeItemDTO,
  type SalesOrderLedgerDTO,
  type WarehouseDTO,
  type InventoryBalanceRowDTO,
  type SalesOrderLineDTO,
} from "../../shared/api/coffee";
import { receivingId } from "./logicalWarehouse";
import {
  AUTO_DISPATCH_BATCH_SIZE,
  AUTO_DISPATCH_MAX_BATCHES,
  buildAutoDispatchPayload,
  formatAutoDispatchEmptyError,
  formatAutoDispatchSummary,
  mergeShortageSummaries,
  normalizeRandomOrderLimit,
  type AutoDispatchStrategy,
  type SalesDispatchBatchResultDTO,
  type SalesDispatchShortageSummaryDTO,
} from "./autoDispatch";
import { emptyWarehouseProfile, readWarehouseProfile, writeWarehouseProfile } from "./warehouseProfile";
import { ConfigurableTable } from "../../shared/components/ConfigurableTable";
import { FileDropZone, FileUploadButton } from "../../shared/components/FileUpload";
import { isSharedQueueAvailable, submitImportFiles, submitStructuredImport } from "../../app/InvoiceTasks";

interface CoffeePageProps {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate?: (path: string) => void;
}

function shortShopName(name: string | null | undefined): string {
  const value = name?.trim() || "";
  const separator = value.indexOf("-");
  return separator >= 0 && value.slice(separator + 1).trim() ? value.slice(separator + 1).trim() : value;
}

// ============================================================================
// 1. 货品档案 (/coffee/items)
// ============================================================================
const archiveSheets = import.meta.env.DEV ? import.meta.glob("./archive.local.json", {eager:true, import:"default"}) : {};
const archiveFields = Object.values(archiveSheets)[0] as Record<string,Record<string,string>> | undefined;
const commonFields = ["类型","编码","名称","条码","单位","品类","财务分类","税务代码"];
const archiveColumns = {
  goods: [...commonFields,"曾用条形码","关联耗材编号"],
  consumable: [...commonFields,"关联正品编号","关联正品编号名称","曾用条形码","曾用编号"],
};

export function CoffeeItemArchivePage({ onNotify, onNavigate, initialImport, currentUser }: CoffeePageProps & {initialImport?:string|null}) {
  const removeItem = (item: CoffeeItemDTO) => Modal.confirm({
    title: "确认删除" + (item.item_type === "consumable" ? "耗材" : "货品") + "档案？",
    content: item.name + "（" + item.sku_code + "）将从列表移除，编码保留。已被引用的档案无法删除。",
    okText: "确认删除", cancelText: "取消", okButtonProps: {danger:true},
    async onOk() {
      setBusy(true);
      try {
        await coffeeApi.deleteItem(item.id, item.entity_id);
        setItems(previous => previous.filter(row => row.id !== item.id));
        onNotify("档案已删除");
      } catch (error) {
        onNotify(error instanceof Error ? error.message : "删除失败");
      } finally { setBusy(false); }
    },
  });
  const [entitiesLoaded, setEntitiesLoaded] = useState(false);
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [uoms, setUoms] = useState<UomItem[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [locations,setLocations] = useState<WarehouseDTO[]>([]);
  const [newWarehouse,setNewWarehouse] = useState<number>();
  const locationOptions=locations.filter(w=>w.is_active && w.entity_id===entityId).map(w=>({value:w.id,label:w.name}));
  const [archiveSettings, setArchiveSettings] = useState<HTMLDivElement | null>(null);
  const [archiveTab,setArchiveTab] = useState<"goods"|"consumable">(initialImport==="consumable"?"consumable":"goods");
  const [editing,setEditing] = useState<CoffeeItemDTO|null>(null);
  const [draft,setDraft] = useState<Record<string,string>>({});
  const [editError,setEditError] = useState("");
  const [selectedItemIds,setSelectedItemIds] = useState<Array<string|number>>([]);
  const [bulkWarehouseOpen,setBulkWarehouseOpen] = useState(false);
  const [bulkWarehouse,setBulkWarehouse] = useState<number>();
  const [bulkError,setBulkError] = useState("");
  async function saveBulkWarehouse() {
    if (busy) return;
    const selected = items.filter(i=>selectedItemIds.includes(i.id));
    if (!selected.length) { setBulkError("请先勾选货品"); return; }
    if (!locationOptions.some(w=>w.value===bulkWarehouse)) { setBulkError("请选择当前主体已启用的逻辑仓"); return; }
    setBusy(true); setBulkError("");
    try {
      if (selected.some(i=>!i.updated_at)) throw new Error("档案版本缺失，请刷新后重试");
      const result=await coffeeApi.bulkItemWarehouse({
        entity_id:entityId, warehouse_id:bulkWarehouse,
        items:selected.map(i=>({id:i.id,updated_at:i.updated_at})),
      });
      const byId=new Map(result.items.map(i=>[i.id,i]));
      setItems(prev=>prev.map(i=>byId.has(i.id)?{...i,...byId.get(i.id)!}:i));
      setSelectedItemIds([]); setBulkWarehouseOpen(false); setBulkWarehouse(undefined);
      onNotify("已批量设置 "+result.items.length+" 条档案的逻辑仓");
    } catch(e) { setBulkError(e instanceof Error?e.message:"批量设置失败，请刷新后重试"); }
    finally { setBusy(false); }
  }
  const canEdit = currentUser.roles.some(r=>["owner","finance_approver","finance_clerk","ops_clerk"].includes(r));
  const draftKey = (i:CoffeeItemDTO)=>`coffee-draft:${currentUser.id}:${i.entity_id}:${i.id}`;
  const archiveValues = (i:CoffeeItemDTO):Record<string,string>=>{
    const type=i.item_type==="consumable"?"耗材":"正品";
    const extra=i.entity_id===1 ? archiveFields?.[[type,i.sku_code,i.barcode].join("|")] : undefined;
    return {类型:type,编码:i.sku_code,名称:i.name,条码:i.barcode,单位:uoms.find(u=>u.code===i.uom_code)?.name || i.uom_code,
      品类:i.category,...extra,...i.archive_fields,...(i.archive_fields && Object.keys(i.archive_fields).length ? {品类:i.category}: {})};
  };
  const editable = archiveColumns[archiveTab].filter(k=>!["类型","编码","单位"].includes(k));
  function openEditor(i:CoffeeItemDTO) {
    if(!canEdit || busy) return;
    const values={...archiveValues(i),所属逻辑仓:String(receivingId(i,locations)??"")};
    try {
      const saved=localStorage.getItem(draftKey(i));
      if(saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed === "object") Object.assign(values, parsed);
      }
    } catch {
      // ignore corrupted local draft or restricted storage
    }
    setDraft(values); setEditing(i); setEditError("");
  }
  async function saveEdit(){
    if(!editing || busy) return;
    if(!locationOptions.some(w=>w.value===Number(draft.所属逻辑仓))){setEditError("请选择所属逻辑仓");return;}
    if(!draft.名称?.trim()){setEditError("请填写名称");return;}
    setBusy(true);
    try {
      const attrs=Object.fromEntries(editable.map(k=>[k,(draft[k]??"").trim()]));
      if(!editing.updated_at){
        try {
          localStorage.setItem(draftKey(editing),JSON.stringify({...attrs,所属逻辑仓:draft.所属逻辑仓}));
          onNotify("草稿已保存在本浏览器，未写入云端。双击可继续编辑。");
        } catch {
          onNotify("当前浏览器不允许写入本地草稿存储");
        }
      } else {
        const updated=await coffeeApi.editItem(editing.id,{entity_id:editing.entity_id,updated_at:editing.updated_at,logical_warehouse_id:Number(draft.所属逻辑仓),
          name:attrs.名称,barcode:attrs.条码,category:attrs.品类,
          archive_fields:Object.fromEntries(archiveColumns[archiveTab].slice(6).map(k=>[k,attrs[k]]))});
        setItems(prev=>prev.map(i=>i.id===updated.id?updated:i));
        try { localStorage.removeItem(draftKey(editing)); } catch { /* ignore */ }
        onNotify("档案已更新");
      }
      setEditing(null);
    } catch(e){setEditError(e instanceof Error?e.message:"保存失败，请重试");}
    finally{setBusy(false);}
  }
  const [importOpen,setImportOpen] = useState(initialImport==="goods"||initialImport==="consumable");
  const [importFiles,setImportFiles] = useState<File[]>([]);
  const [importType,setImportType] = useState<"finished"|"consumable">(initialImport==="consumable"?"consumable":"finished");
  const [importUom,setImportUom] = useState("pcs");
  const [preview,setPreview] = useState<Awaited<ReturnType<typeof coffeeApi.importItems>>|null>(null);
  const [importError,setImportError] = useState("");

  // Item form
  const [sku, setSku] = useState("");
  const [name, setName] = useState("");
  const [itemType, setItemType] = useState<"finished" | "consumable">("finished");
  const [uomCode, setUomCode] = useState("pcs");
  const [pkgMode, setPkgMode] = useState<"bom" | "none">("bom");
  const [refCost, setRefCost] = useState("0");
  const [safetyQty, setSafetyQty] = useState("10");

  const loadAll = useCallback(async (targetEntityId?: number, fresh = true) => {
    try {
      const [ents, uList] = await Promise.all([
        l1Api.entities(),
        l1Api.uoms(),
      ]);
      setEntitiesLoaded(true);
      setUoms(uList);
      const resolvedEntityId = targetEntityId ?? ents[0]?.id;
      setEntityId(resolvedEntityId);
      if (!resolvedEntityId) {
        setItems([]);
        return;
      }
      const [its,whs] = await Promise.all([coffeeApi.items(resolvedEntityId, undefined, fresh),coffeeApi.warehouses(resolvedEntityId, fresh)]);
      setLocations(whs);
      setItems(its);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载咖啡基础资料失败");
    }
  }, [onNotify]);

  useEffect(() => {
    const refresh = () => { void loadAll(); };
    void loadAll(undefined, false);
    window.addEventListener("archive:updated", refresh);
    return () => window.removeEventListener("archive:updated", refresh);
  }, [loadAll]);

  useEffect(()=>{if(uoms.length&&!uoms.some(u=>u.code===importUom))setImportUom(uoms[0].code);},[uoms,importUom]);
  const openImport = (kind:"goods"|"consumable") => {
    setArchiveTab(kind);setImportType(kind==="goods"?"finished":"consumable");setImportOpen(true);
    setImportFiles([]);setPreview(null);setImportError("");
    setImportUom(uoms.find(u=>u.code==="pcs")?.code??uoms[0]?.code??"pcs");
  };
  const doImport = async (confirm:boolean) => {
    if (!entityId || !importFiles.length || busy) return;
    setBusy(true);setImportError("");
    try {
      if (confirm) {
        if (isSharedQueueAvailable()) {
          await submitStructuredImport("item_archive", importFiles, { entity_id: entityId, item_type: importType, uom_code: importUom });
          onNotify("后台已接收货品档案，可在顶部查看结果");
          setImportOpen(false);
          return;
        }
        let importedTotal = 0;
        for (const f of importFiles) {
          const res = await coffeeApi.importItems(f, entityId, importType, importUom, true);
          importedTotal += res.imported;
        }
        onNotify(`货品档案导入完成，共导入 ${importedTotal} 条`);
        setImportOpen(false);
        await loadAll(entityId);
        return;
      }
      const result = await coffeeApi.importItems(importFiles[0],entityId,importType,importUom,false);
      setPreview(result);

    } catch(e) {setImportError(e instanceof Error?e.message:"货品导入失败");}
    finally{setBusy(false);}
  };
  const handleCreateItem = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId) {
      onNotify("请先在「系统 → 客商与主体主数据」新增经营主体");
      return;
    }
    if (busy) return;
    setBusy(true);
    try {
      const created=await coffeeApi.createItem({
        entity_id: entityId,
        logical_warehouse_id:newWarehouse,
        sku_code: sku,
        name,
        item_type: itemType,
        uom_code: uomCode,
        packaging_mode: itemType === "finished" ? pkgMode : "none",
        latest_purchase_unit_cost: refCost,
        safety_stock_qty: safetyQty,
      });
      onNotify(created.logical_warehouse_id!==newWarehouse ? "档案已创建，但云端未保存所属逻辑仓，请在服务升级后补设。" : `已新建${itemType === "finished" ? "咖啡成品" : "包材耗材"} ${sku}`);
      setNewWarehouse(undefined);
      setSku("");
      setName("");
      setCreateOpen(false);
      await loadAll(entityId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "新建货品失败");
    } finally {
      setBusy(false);
    }
  };

  const noEntityTip = !entityId ? "请先在「系统 → 客商与主体主数据」新增经营主体" : undefined;

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <CoffeeOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">货品档案</h1>
          </div>
          <p className="wos-page-subtitle">
            双击档案行查看和修改资料。
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => onNavigate?.("/coffee/warehouses")}>仓库档案</button>
          <button className="btn" onClick={() => void loadAll(entityId)}>
            <ReloadOutlined /> 刷新
          </button>
          <button className="btn" disabled={!entityId||busy} title={noEntityTip} onClick={()=>openImport("goods")}>导入货品</button>
          <button className="btn" disabled={!entityId||busy} title={noEntityTip} onClick={()=>openImport("consumable")}>导入耗材</button>
          <button className="btn btn-primary" disabled={!entityId||busy} title={noEntityTip} onClick={() => {setItemType(archiveTab==="consumable"?"consumable":"finished");setCreateOpen(true);}}>
            <PlusOutlined /> {archiveTab==="consumable"?"新增耗材":"新增货品"}
          </button>
        </div>
      </div>
      {entitiesLoaded && !entityId && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="尚未配置经营主体，暂无法导入或新增货品"
          action={
            onNavigate ? (
              <Button size="small" type="link" onClick={() => onNavigate("/foundation/master-data")}>
                前往新增主体
              </Button>
            ) : undefined
          }
        />
      )}

      <div className="card">
            <Tabs className="item-archive-tabs" size="small" tabBarExtraContent={<div ref={setArchiveSettings} />} activeKey={archiveTab} onChange={v=>{setArchiveTab(v==="consumable"?"consumable":"goods");setSelectedItemIds([]);}} items={[
              {key:"goods",label:"货品 ("+items.filter(i=>i.item_type!=="consumable").length+")"},
              {key:"consumable",label:"耗材 ("+items.filter(i=>i.item_type==="consumable").length+")"}
            ]}/>
            {canEdit && <div style={{display:"flex",gap:12,alignItems:"center",padding:"8px 12px"}}>
              <Button disabled={!selectedItemIds.length||busy} onClick={()=>{setBulkError("");setBulkWarehouse(undefined);setBulkWarehouseOpen(true);}}>批量设置逻辑仓</Button>
              <span>已选 {selectedItemIds.length} 条</span>
              {!!selectedItemIds.length && <Button type="link" disabled={busy} onClick={()=>setSelectedItemIds([])}>清空选择</Button>}
            </div>}
            <ConfigurableTable
              rowSelection={canEdit ? {selectedKeys:selectedItemIds,onChange:setSelectedItemIds,
                getCheckboxProps:i=>({disabled:busy||!i.is_active})} : undefined}
              onRowDoubleClick={openEditor}
              settingsHost={archiveSettings}
              key={archiveTab} tableKey={"coffee_items_"+archiveTab}
              rows={items.filter(i=>archiveTab==="consumable"?i.item_type==="consumable":i.item_type!=="consumable")}
              rowKey={(i) => i.id}
              emptyText="暂无货品或耗材"
              columns={[
                ...archiveColumns[archiveTab].map((label,index)=>({
                  key:"field_"+index, label, render:(i:CoffeeItemDTO)=>{
                    return archiveValues(i)[label] ?? "";
                  }
                })),
                {key:"logical_warehouse",label:"所属逻辑仓",render:(i:CoffeeItemDTO)=>{
                  const wh=locations.find(w=>w.id===receivingId(i,locations));
                  return wh ? wh.name+(wh.is_active ? i.logical_warehouse_id===undefined?"（推定）":"" : "（停用）") : "未设置";
                }},
                ...(currentUser.roles.includes("owner") ? [{key:"delete", label:"操作", locked:true,
                  render:(i:CoffeeItemDTO)=><Button type="link" danger size="small" disabled={busy} onDoubleClick={e=>e.stopPropagation()} onClick={()=>removeItem(i)}>删除</Button>}] : []),
              ]}
            />
      </div>

      <Modal centered open={bulkWarehouseOpen} title={"批量设置逻辑仓 · "+selectedItemIds.length+" 条"}
        confirmLoading={busy} okText="确认设置" cancelText="取消" onCancel={()=>{if(!busy)setBulkWarehouseOpen(false);}}
        onOk={()=>void saveBulkWarehouse()}>
        <Alert type="warning" showIcon style={{marginBottom:12}}
          message="所选档案将使用此逻辑仓。已有其他逻辑仓的档案也会被修改，请核对后确认。" />
        <Select style={{width:"100%"}} placeholder="请选择目标逻辑仓" value={bulkWarehouse}
          disabled={busy} options={locationOptions} onChange={v=>{setBulkWarehouse(v);setBulkError("");}}
          notFoundContent="当前主体没有已启用的仓库" />
        {bulkError && <Alert type="error" showIcon message={bulkError} style={{marginTop:12}} />}
      </Modal>

      <Modal centered width={720} open={!!editing} title={"编辑"+(draft.类型??"")+"档案 · "+(editing?.sku_code??"")}
        maskClosable={false} confirmLoading={busy} onCancel={()=>{if(!busy)setEditing(null);}}
        okText={editing?.updated_at?"保存修改":"保存本地草稿"} cancelText="取消" onOk={()=>void saveEdit()}>
        {editing && !editing.updated_at && <Alert showIcon type="warning" message="云端编辑接口尚未启用。草稿只保存在此浏览器，不会修改正式档案。" />}
        {editError && <Alert type="error" showIcon message={editError}/>}
        <div className="wos-item-form">
          <label className="wos-item-field wos-item-field-full">所属逻辑仓 *
            <Select placeholder="请选择所属逻辑仓" disabled={busy} options={locationOptions} value={Number(draft.所属逻辑仓)||undefined}
              onChange={v=>setDraft({...draft,所属逻辑仓:String(v)})}/>
            <small>仅影响后续入库，不转移历史库存。未保存到云端的草稿不参与入库。</small>
          </label>
          {archiveColumns[archiveTab].map(k=><label key={k} className="wos-item-field">
            <span>{k}{k==="名称"?" *":""}</span>
            <input className="wos-input" disabled={busy || !editable.includes(k)} value={draft[k]??""}
              maxLength={["条码","品类"].includes(k)?64:255}
              onChange={e=>setDraft({...draft,[k]:e.target.value})}/>
          </label>)}
        </div>
      </Modal>

      <Modal open={importOpen} title={importType==="consumable"?"导入耗材档案":"导入货品档案"} width={850} onCancel={()=>{if(!busy)setImportOpen(false);}} footer={[
        <Button key="preview" disabled={importFiles.length!==1||busy||!entityId||!uoms.some(u=>u.code===importUom)} onClick={()=>void doImport(false)}>预览校验</Button>,
        <Button key="confirm" type="primary" loading={busy} disabled={!importFiles.length||!entityId||!uoms.some(u=>u.code===importUom)||!!preview?.counts.invalid||!!preview?.counts.conflict} onClick={()=>void doImport(true)}>提交后台导入</Button>
      ]}>
        <Alert type="info" showIcon message={importType==="consumable"?"支持 XLSX / CSV，填写耗材名称及条形码或耗材编码。仅新增耗材，不改变库存或成本。":"支持 XLSX / CSV。优先使用每行的单位、编码及档案分类字段。缺少单位列时使用下方默认单位。仅新增货品，不改变库存或成本。"} />
        <div style={{display:"flex",gap:8,margin:"12px 0"}}>{importType==="consumable"?<span style={{alignSelf:"center"}}>类型：耗材</span>:<span style={{alignSelf:"center"}}>类型：正品</span>}
          <Select value={importUom} disabled={busy} onChange={v=>{setImportUom(v);setPreview(null);}} options={uoms.map(u=>({value:u.code,label:u.name}))}/></div>
        <FileDropZone multiple disabled={busy} accept=".xlsx,.csv" files={importFiles} onFiles={files=>{setImportFiles(files);setPreview(null);setImportError("");}}/>

        {importError&&<Alert type="error" showIcon message={importError}/>}
        {preview&&<><p>新增 {preview.counts.new} · 重复 {preview.counts.duplicate} · 冲突 {preview.counts.conflict} · 无效 {preview.counts.invalid}</p>
          <Table size="small" rowKey="row" dataSource={preview.rows} pagination={{pageSize:15}} columns={[
            {title:"行号",dataIndex:"row"},{title:"条形码",dataIndex:"barcode"},{title:"货品名称",dataIndex:"name"},{title:"SKU",dataIndex:"sku"},
            {title:"单位",dataIndex:"uom_code"},{title:"说明",dataIndex:"reason"},
            {title:"校验结果",dataIndex:"status",render:(v:string)=>(({new:"新增",duplicate:"重复跳过",conflict:"冲突",invalid:"无效"} as Record<string,string>)[v]??v)}
          ]}/></>}
      </Modal>
      <Modal open={createOpen} title="新增货品 / 耗材" footer={null} onCancel={() => !busy && setCreateOpen(false)} width={600} centered className="wos-item-modal">
        <form onSubmit={(e) => void handleCreateItem(e)} className="wos-item-form">
          <label className="wos-item-field wos-item-field-full">
            <span>货品编码（SKU） <span className="wos-required">*</span></span>
            <input className="wos-input" required placeholder="请输入货品编码" value={sku} onChange={(e) => setSku(e.target.value)} />
          </label>
          <label className="wos-item-field wos-item-field-full">
            <span>货品名称 <span className="wos-required">*</span></span>
            <input className="wos-input" required placeholder="请输入货品或耗材名称" value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <label className="wos-item-field">
            <span>货品类型</span>
            <select className="wos-input" value={itemType} onChange={(e) => setItemType(e.target.value as "finished" | "consumable")}>
              <option value="finished">正品</option>
              <option value="consumable">耗材</option>
            </select>
          </label>
          <label className="wos-item-field">
            <span>计量单位</span>
            <select className="wos-input" value={uomCode} onChange={(e) => setUomCode(e.target.value)} required>
              {uoms.map((u) => (
                <option key={u.code} value={u.code}>{u.name} ({u.code})</option>
              ))}
            </select>
          </label>
          <label className="wos-item-field wos-item-field-full">
            <span>所属逻辑仓 *</span>
            <select required className="wos-input" value={newWarehouse??""} onChange={e=>setNewWarehouse(Number(e.target.value))}>
              <option value="">选择所属逻辑仓</option>
              {locationOptions.map(w=><option key={w.value} value={w.value}>{w.label}</option>)}
            </select>
          </label>
          <label className="wos-item-field wos-item-field-full">
            <span>耗材扣减方式</span>
            <select className="wos-input" value={itemType === "finished" ? pkgMode : "none"} onChange={(e) => setPkgMode(e.target.value as "bom" | "none")} disabled={itemType !== "finished"}>
              <option value="bom">按已有用量规则扣减</option>
              <option value="none">不扣减耗材</option>
            </select>
          </label>
          <label className="wos-item-field">
            <span>参考采购单价（元）</span>
            <input className="wos-input" type="number" min="0" step="0.000001" required value={refCost} onChange={(e) => setRefCost(e.target.value)} />
          </label>
          <label className="wos-item-field">
            <span>安全库存</span>
            <input className="wos-input" type="number" min="0" step="any" required value={safetyQty} onChange={(e) => setSafetyQty(e.target.value)} />
          </label>
          <div className="wos-item-actions">
            <button type="button" className="btn" disabled={busy} onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={busy || !entityId || !uoms.some(u => u.code === uomCode)}><PlusOutlined /> {busy ? "正在新增…" : "确认新增"}</button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

const warehouseTypeNames: Record<WarehouseDTO["warehouse_type"], string> = {
  owned: "自有仓", factory: "工厂代管仓", consignment: "寄售仓", b2c: "电商仓",
};

export function CoffeeWarehouseArchivePage({ onNotify, initialImport }: CoffeePageProps & {initialImport?: string | null}) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [stockItems,setStockItems] = useState<CoffeeItemDTO[] | null>();
  const [revision,setRevision] = useState(0);
  useEffect(() => {
    const refresh = () => setRevision(v => v + 1);
    window.addEventListener("archive:updated", refresh);
    return () => window.removeEventListener("archive:updated", refresh);
  }, []);
  const entityId = entities.find((x) => x.is_active)?.id ?? entities[0]?.id;
  const activeItems = stockItems?.filter(i=>i.entity_id===entityId && i.is_active);
  const stockType = (w:WarehouseDTO) => {
    if (!activeItems) return stockItems===null ? "读取失败" : "加载中…";
    const types = new Set(activeItems.filter(i=>receivingId(i,warehouses)===w.id).map(i=>i.item_type));
    return ([["finished","正品"],["consumable","耗材"]] as const)
      .filter(([key])=>types.has(key)).map(([,label])=>label).join("、") || "未关联";
  };
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<WarehouseDTO["warehouse_type"]>("owned");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [editingWarehouse, setEditingWarehouse] = useState<WarehouseDTO | null>(null);
  const [profile, setProfile] = useState(emptyWarehouseProfile);
  const [viewWarehouse, setViewWarehouse] = useState<WarehouseDTO | null>(null);
  const [balances, setBalances] = useState<InventoryBalanceRowDTO[]>([]);
  const [balanceLoading, setBalanceLoading] = useState(false);
  const [balanceError, setBalanceError] = useState("");
  useEffect(() => {
    if (!viewWarehouse) return;
    let alive = true;
    setBalances([]); setBalanceError(""); setBalanceLoading(true);
    void coffeeReceiptApi.inventoryBalances({ entity_id: viewWarehouse.entity_id, warehouse_id: viewWarehouse.id })
      .then(rows => { if (alive) setBalances(rows); })
      .catch(e => { if (alive) setBalanceError(e instanceof Error ? e.message : "库存读取失败"); })
      .finally(() => { if (alive) setBalanceLoading(false); });
    return () => { alive = false; };
  }, [viewWarehouse]);
  const [importOpen, setImportOpen] = useState(initialImport === "warehouse");
  const [importFiles, setImportFiles] = useState<File[]>([]);
  const [importError, setImportError] = useState("");
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof coffeeApi.importWarehouses>> | null>(null);

  const loadEntities = useCallback(async () => {
    try { setEntities(await l1Api.entities()); }
    catch (err) { onNotify(err instanceof Error ? err.message : "加载经营主体失败"); }
  }, [onNotify]);
  useEffect(() => { void loadEntities(); }, [loadEntities]);
  useEffect(() => {
    if (entityId === undefined) return;
    let alive = true;
    setStockItems(undefined);
    void coffeeApi.items(entityId, undefined, revision > 0).then(rows=>{if(alive) setStockItems(rows);}).catch(()=>{
      if(alive) setStockItems(null);
    });
    void coffeeApi.warehouses(entityId, revision > 0).then((rows) => {
      if (alive) setWarehouses(rows);
    }).catch((err: unknown) => {
      if (alive) onNotify(err instanceof Error ? err.message : "加载仓库失败");
    });
    return () => { alive = false; };
  }, [entityId, onNotify, revision]);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    if (!entityId || busy || !code.trim() || !name.trim()) return;
    setBusy(true);
    try {
      const row = editingWarehouse ? await coffeeApi.updateWarehouse(editingWarehouse.id, {
        name: name.trim(), warehouse_type: kind, is_sellable: editingWarehouse.is_sellable,
        is_active: editingWarehouse.is_active, note: writeWarehouseProfile({ ...profile, note: note.trim() }),
      }) : await coffeeApi.createWarehouse({
        entity_id: entityId, code: code.trim(), name: name.trim(), warehouse_type: kind,
        is_sellable: kind !== "factory", note: writeWarehouseProfile({ ...profile, note: note.trim() }),
      });
      setWarehouses((all) => [...all.filter((x) => x.id !== row.id), row]);
      onNotify(editingWarehouse ? "仓库已更新" : "仓库已建立，请在货品档案中设置所属逻辑仓");
      setCode(""); setName(""); setNote(""); setProfile(emptyWarehouseProfile()); setEditingWarehouse(null);
      setCreateOpen(false);
    } catch (err) { onNotify(err instanceof Error ? err.message : "新建仓库失败"); }
    finally { setBusy(false); }
  };

  const openImport = () => {
    setImportFiles([]); setPreview(null); setImportError(""); setImportOpen(true);
  };
  const exportWarehouses = async () => {
    if (!entityId) return;
    try {
      const exportUrl = `/api/v1/coffee/warehouses/export?entity_id=${entityId}`;
      const res = await fetch(exportUrl, { credentials: "include" });
      notifyIfSessionExpired(res.status, exportUrl);
      if (!res.ok) throw new Error("仓库档案导出失败");
      const url = URL.createObjectURL(await res.blob());
      const link = document.createElement("a");
      link.href = url; link.download = "仓库档案.xlsx"; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { onNotify(e instanceof Error ? e.message : "导出失败"); }
  };
  const doImport = async (confirm: boolean) => {
    if (!entityId || !importFiles.length || busy) return;
    setBusy(true); setImportError("");
    try {
      if (confirm) {
        if (isSharedQueueAvailable()) {
          await submitStructuredImport("warehouse_archive", importFiles, { entity_id: entityId });
          onNotify("后台已接收仓库档案，可在顶部查看结果");
          setImportOpen(false);
          return;
        }
        let importedTotal = 0;
        for (const f of importFiles) {
          const res = await coffeeApi.importWarehouses(f, entityId, true);
          importedTotal += res.imported;
        }
        onNotify(`仓库档案导入完成，共导入 ${importedTotal} 条`);
        setImportOpen(false);
        setRevision((v) => v + 1);
        return;
      }
      const result = await coffeeApi.importWarehouses(importFiles[0], entityId, false);
      setPreview(result);

    } catch (e) { setImportError(e instanceof Error ? e.message : "仓库导入失败"); }
    finally { setBusy(false); }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row"><ContainerOutlined /><h1 className="wos-page-title">仓库档案</h1></div>
          <p className="wos-page-subtitle">{activeItems?.some(i=>i.logical_warehouse_id===undefined)
            ? "云端尚未提供所属逻辑仓，库存类型按已确认的仓名推定。"
            : "库存类型按货品档案中的所属逻辑仓汇总。"}</p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={()=>setRevision(v=>v+1)}><ReloadOutlined /> 刷新</button>
          <button className="btn" disabled={!entityId || busy} onClick={openImport}><UploadOutlined /> 导入仓库</button>
          <button className="btn" disabled={!entityId || busy} onClick={() => void exportWarehouses()}>导出仓库档案</button>
          <button className="btn btn-primary" disabled={!entityId} onClick={() => {
            setEditingWarehouse(null); setCode(""); setName(""); setNote(""); setKind("owned");
            setProfile(emptyWarehouseProfile()); setCreateOpen(true);
          }}>
            <PlusOutlined /> 新建仓库
          </button>
        </div>
      </div>
      <div className="card">
        <ConfigurableTable tableKey="coffee_warehouses_by_stock" rows={warehouses.filter((w) => w.entity_id === entityId)} rowKey={(w) => w.id}
          emptyText="暂无仓库"
          columns={[
            { key: "code", label: "仓库编码", render: (w) => w.code },
            { key: "name", label: "仓库名称", render: (w) => w.name },
            { key: "address", label: "详细地址", render: (w) => readWarehouseProfile(w.note).address || "—" },
            { key: "contact", label: "联系人", render: (w) => readWarehouseProfile(w.note).contactName || "—" },
            { key: "phone", label: "联系电话", render: (w) => readWarehouseProfile(w.note).contactPhone || "—" },
            { key: "warehouse_type", label: "仓库类型", render: (w) => warehouseTypeNames[w.warehouse_type] },
            { key: "stock_type", label: "库存类型", render: stockType },
            { key: "is_sellable", label: "可售库存", render: (w) => w.is_sellable ? "是" : "否" },
            { key: "is_active", label: "状态", render: (w) => w.is_active ? "启用" : "停用" },
            { key: "archive_file_ids", label: "原件归档编号", render: (w) => w.archive_file_ids?.join("、") || "—" },
            { key: "actions", label: "操作", render: (w) => <span>
              <button className="btn" onClick={() => setViewWarehouse(w)}>查看库存</button>{" "}
              <button className="btn" onClick={() => {
                const p = readWarehouseProfile(w.note);
                setEditingWarehouse(w); setCode(w.code); setName(w.name); setKind(w.warehouse_type);
                setProfile(p); setNote(p.note); setCreateOpen(true);
              }}>编辑</button>{" "}
              <button className="btn" onClick={() => Modal.confirm({
                title: w.is_active ? "确认停用仓库？" : "确认启用仓库？",
                onOk: async () => {
                  try {
                    await coffeeApi.updateWarehouse(w.id, { name: w.name, warehouse_type: w.warehouse_type,
                      is_sellable: w.is_sellable, is_active: !w.is_active, note: w.note });
                    setRevision(v => v + 1);
                  } catch (e) { onNotify(e instanceof Error ? e.message : "更新失败"); }
                },
              })}>{w.is_active ? "停用" : "启用"}</button>
            </span> },
          ]} />
      </div>
      <Modal open={createOpen} title={editingWarehouse ? "编辑仓库" : "新建仓库"} footer={null} onCancel={() => !busy && setCreateOpen(false)} width={620}>
        <form onSubmit={(e) => void create(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <input className="wos-input" required disabled={!!editingWarehouse} aria-label="仓库编码" placeholder="仓库编码" value={code} onChange={(e) => setCode(e.target.value)} />
          <input className="wos-input" required aria-label="仓库名称" placeholder="仓库名称" value={name} onChange={(e) => setName(e.target.value)} />
          <select className="wos-input" aria-label="仓库类型" value={kind} onChange={(e) => setKind(e.target.value as WarehouseDTO["warehouse_type"])}>
            {Object.entries(warehouseTypeNames).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
          {([["countryCode","国家 ISO 代码"],["province","省份 / 州"],["city","城市 / 枢纽"],["zipCode","邮政编码"],
            ["address","详细地址"],["contactName","联系人"],["contactPhone","联系电话"]] as const).map(([key, label]) =>
            <input key={key} className="wos-input" aria-label={label} placeholder={label} value={profile[key]}
              onChange={e => setProfile(p => ({ ...p, [key]: e.target.value }))} />)}
          <div>履约能力</div>
          <div>{[["B2B","B2B 分销履约"],["B2C","B2C 零售发货"],["RMA","售后 / 返修接收"]].map(([key, label]) =>
            <label key={key} style={{ marginRight: 12 }}><input type="checkbox" checked={profile.businessTypes.includes(key)}
              onChange={e => setProfile(p => ({ ...p, businessTypes: e.target.checked ? [...p.businessTypes, key] : p.businessTypes.filter(t => t !== key) }))} /> {label}</label>)}</div>
          <input className="wos-input" aria-label="库存策略" placeholder="库存策略" value={profile.inventoryStrategy}
            onChange={e => setProfile(p => ({ ...p, inventoryStrategy: e.target.value }))} />
          <input className="wos-input" type="number" aria-label="优先级" value={profile.priority}
            onChange={e => setProfile(p => ({ ...p, priority: Number(e.target.value) }))} />
          <input className="wos-input" aria-label="备注" placeholder="备注（选填）" value={note} onChange={(e) => setNote(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={!entityId || busy}>{editingWarehouse ? "保存修改" : "确认新建"}</button>
          </div>
        </form>
      </Modal>
      <Modal open={!!viewWarehouse} title={viewWarehouse?.name + " · 库存"} width={780} footer={null} onCancel={() => setViewWarehouse(null)}>
        {balanceError && <Alert type="error" message={balanceError} />}
        <Table size="small" rowKey="item_id" loading={balanceLoading} pagination={{ pageSize: 20 }}
          dataSource={balances}
          columns={[{ title: "SKU", dataIndex: "sku_code" }, { title: "货品", dataIndex: "item_name" },
            { title: "单位", dataIndex: "uom_code" }, { title: "结存", dataIndex: "on_hand_qty" }]} />
      </Modal>
      <Modal open={importOpen} title="导入仓库档案" width={850} onCancel={() => { if (!busy) setImportOpen(false); }} footer={[
        <Button key="preview" disabled={importFiles.length!==1 || busy || !entityId} onClick={() => void doImport(false)}>预览校验</Button>,
        <Button key="confirm" type="primary" loading={busy} disabled={!importFiles.length || !entityId || !!preview?.counts.invalid || !!preview?.counts.conflict} onClick={() => void doImport(true)}>提交后台导入</Button>,
      ]}>
        <Alert type="info" showIcon message="支持 XLSX / CSV，须包含「仓库编码」和「仓库名称」两列；可选「仓库类型」（自有仓 / 工厂代管仓 / 寄售仓 / 电商仓）、「可售库存」（是 / 否）、「备注」。仅新增仓库，不改变库存或成本。" />
        <div style={{ margin: "12px 0" }}>
          <FileDropZone multiple disabled={busy} accept=".xlsx,.csv" files={importFiles} onFiles={files=>{setImportFiles(files);setPreview(null);setImportError("");}}/>
        </div>
        {importError && <Alert type="error" showIcon message={importError} />}
        {preview && <>
          <p>新增 {preview.counts.new} · 重复 {preview.counts.duplicate} · 冲突 {preview.counts.conflict} · 无效 {preview.counts.invalid}</p>
          <Table size="small" rowKey="row" dataSource={preview.rows} pagination={{ pageSize: 15 }} columns={[
            { title: "行号", dataIndex: "row" },
            { title: "仓库编码", dataIndex: "code" },
            { title: "仓库名称", dataIndex: "name" },
            { title: "仓库类型", dataIndex: "warehouse_type", render: (v: string) => (warehouseTypeNames as Record<string, string>)[v] ?? v },
            { title: "可售", dataIndex: "is_sellable", render: (v: boolean) => v ? "是" : "否" },
            { title: "校验结果", dataIndex: "status", render: (v: string) => (({ new: "新增", duplicate: "重复跳过", conflict: "冲突", invalid: "无效" } as Record<string, string>)[v] ?? v) },
          ]} />
        </>}
      </Modal>
    </div>
  );
}

// ============================================================================
const SALES_FIRST_PAGE_SIZE = 50;
type DispatchTarget = Pick<SalesOrderLedgerDTO, "id"|"entity_id"|"order_no"|"total_qty"|"dispatch_status"|"dispatch_warehouse_id">;
type SalesPage = {
  items:SalesOrderLedgerDTO[]; total:number; lineCount:number; pendingCount:number;
  platforms:string[]; shops:string[];
  summary:{qty:string;outbound:string;lineAmount:string;orderAmount:string;difference:string;cost:string|null;packagingCost?:string|null;profit:string|null};
};

function salesStockAtWarehouse(line: SalesOrderLineDTO) {
  return line.warehouse_stock?.find(row => row.warehouse_id === line.stock_warehouse_id);
}

function SalesStockBreakdown({line}: {line: SalesOrderLineDTO}) {
  return <div style={{padding:"12px 16px"}}>
    <strong>{line.sku_code} · 出库与库存</strong>
    <div className="cell-sub">库存按已入账库存流水实时汇总，含调拨、盘点和冲销。可售库存仅计启用的可售仓。</div>
    {line.warehouse_stock === undefined ? <div>库存数据尚未加载</div> : line.warehouse_stock.length ?
      <Table size="small" rowKey="warehouse_id" pagination={false} dataSource={line.warehouse_stock} columns={[
        {title:"仓库", dataIndex:"warehouse_name", render:(v:string, row) => v + (row.sellable ? "" : "（不可售）")},
        {title:"采购入库", dataIndex:"purchase_in_qty", align:"right"},
        {title:"出库合计", dataIndex:"outbound_qty", align:"right"},
        {title:"当前结存", dataIndex:"on_hand_qty", align:"right"},
        {title:"可售库存", dataIndex:"available_qty", align:"right"},
      ]}/> : <div>暂无库存流水或仓库档案</div>}
    <strong>本单出库记录</strong>
    {line.outbound_details?.length ? line.outbound_details.map(detail=><div key={detail.movement_no} style={{marginTop:8}}>
      {detail.date} · {detail.movement_no} · 出库 {detail.quantity}{detail.cost_error&&" · 成本异常"}
      {detail.batches.map(batch=><div key={batch.lot_id} style={{paddingLeft:16}}>批次 #{batch.lot_id} · 入库 {batch.receipt_date ?? "—"} · 数量 {batch.quantity} · 单位成本 {batch.unit_cost} · 成本 {batch.cost}{Number(batch.packaging_cost ?? 0) > 0 ? ` · 耗材单价 ${batch.packaging_unit_cost} · 耗材成本 ${batch.packaging_cost}` : ""}</div>)}
    </div>) : <div className="cell-sub">暂无可追溯出库批次</div>}
  </div>;
}

const salesStockColumns = [
  {key:"stock_warehouse", label:"出库仓 / 档案仓", render:(line:SalesOrderLineDTO)=>line.stock_warehouse_name ?? "未指定仓库"},
  {key:"purchase_in_qty", label:"仓库采购入库", align:"right" as const, render:(line:SalesOrderLineDTO)=>salesStockAtWarehouse(line)?.purchase_in_qty ?? "—"},
  {key:"warehouse_outbound_qty", label:"仓库出库合计", align:"right" as const, render:(line:SalesOrderLineDTO)=>salesStockAtWarehouse(line)?.outbound_qty ?? "—"},
  {key:"on_hand_qty", label:"仓库结存", align:"right" as const, render:(line:SalesOrderLineDTO)=>salesStockAtWarehouse(line)?.on_hand_qty ?? "—"},
  {key:"available_qty", label:"本仓可售库存", align:"right" as const, render:(line:SalesOrderLineDTO)=>line.available_qty ?? "—"},
  {key:"sellable_total_qty", label:"全仓可售库存", align:"right" as const, render:(line:SalesOrderLineDTO)=>line.sellable_total_qty ?? "—"},
];

export function CoffeeSalesPage({ onNotify, onNavigate, currentUser, detailMode = false }: CoffeePageProps & { detailMode?: boolean }) {
  const canDispatch = currentUser.roles.some(r => ["owner", "finance_approver", "finance_clerk", "ops_clerk"].includes(r));
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [dispatchModalMode, setDispatchModalMode] = useState<"single" | "batch" | "auto" | null>(null);
  const [autoDispatchStrategy, setAutoDispatchStrategy] = useState<AutoDispatchStrategy>("ship_time");
  const [randomMaxOrders, setRandomMaxOrders] = useState<number | null>(null);
  const [dispatchShortages, setDispatchShortages] = useState<SalesDispatchShortageSummaryDTO[]>([]);
  const [autoDispatchReport, setAutoDispatchReport] = useState<{
    strategy: AutoDispatchStrategy;
    dispatched: number;
    skipped: number;
    skippedInsufficient: number;
    glSkippedClosed: number;
    stoppedEarly: boolean;
    shortages: SalesDispatchShortageSummaryDTO[];
  } | null>(null);
  const [dispatchTargetOrders, setDispatchTargetOrders] = useState<DispatchTarget[]>([]);
  const [dispatchEntityId, setDispatchEntityId] = useState<number | undefined>(undefined);
  const [dispatchWarehouses,setDispatchWarehouses]=useState<WarehouseDTO[]>([]);
  const [dispatchWarehouse,setDispatchWarehouse]=useState<number>();
  const [dispatchDate,setDispatchDate]=useState("");
  const [dispatchBusy,setDispatchBusy]=useState(false);
  const [dispatchError,setDispatchError]=useState("");
  const [dispatchProgressPct, setDispatchProgressPct] = useState(0);
  const [dispatchProgressText, setDispatchProgressText] = useState("");
  const dispatchStopRef = useRef(false);
  const [reverseTargetOrder, setReverseTargetOrder] = useState<SalesOrderLedgerDTO | null>(null);
  const [reverseReason, setReverseReason] = useState("");
  const [reverseBusy, setReverseBusy] = useState(false);
  const [reverseError, setReverseError] = useState("");
  const [orders, setOrders] = useState<SalesOrderLedgerDTO[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null);
  const [selectedOrders, setSelectedOrders] = useState<DispatchTarget[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [platform, setPlatform] = useState("");
  const [shop, setShop] = useState("");
  const [sortBy, setSortBy] = useState("date_desc");
  const [expandedLine, setExpandedLine] = useState<number | null>(null);

  const [page, setPage] = useState(1);
  const [settingsHost, setSettingsHost] = useState<HTMLDivElement | null>(null);
  const [scopeReady, setScopeReady] = useState(false);
  const [loading, setLoading] = useState(true);
  const activeRequest = useRef<AbortController | null>(null);

  const [report,setReport]=useState<SalesPage>();
  const [query,setQuery]=useState("");
  const [exporting,setExporting]=useState(false);
  const params = new URLSearchParams({
    entity_id:String(entityId), dispatch_status:statusFilter, search:query, platform, shop, sort_by:sortBy,
    ...(dateFrom ? {date_from:dateFrom} : {}), ...(dateTo ? {date_to:dateTo} : {}),
  }).toString();
  const pageUrl = "/api/v1/coffee/sales-orders/page?"+params;
  const lastScope=useRef("");
  useEffect(()=>{
    const timer=window.setTimeout(()=>setQuery(search.trim()),280);
    return ()=>window.clearTimeout(timer);
  },[search]);

  const loadAll = useCallback(async () => {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const {signal} = controller;
    setLoading(true);
    setScopeReady(false);
    setSelectedOrderId(null);
    setExpandedLine(null);
    setOrders([]);
    if (lastScope.current!==pageUrl) {
      setSelectedOrders([]);
      lastScope.current=pageUrl;
      if (page!==1) { setPage(1); return; }
    }
    try {
      if (!entityId) {
        const list=await l1Api.entities();
        if (!signal.aborted) {
          setEntities(list);
          if (list[0]) setEntityId(list[0].id);
        }
        return;
      }
      if (!entities.length) {
        void l1Api.entities().then(list=>{ if(!signal.aborted) setEntities(list); }).catch(()=>{});
      }
      const data=await apiFetch<SalesPage>(pageUrl+"&limit="+SALES_FIRST_PAGE_SIZE+"&offset="+((page-1)*SALES_FIRST_PAGE_SIZE),{signal});
      if (signal.aborted) return;
      setReport(data);
      if (!data.items.length && page>1) {
        setPage(Math.max(1,Math.ceil(data.total/SALES_FIRST_PAGE_SIZE)));
        return;
      }
      setOrders(data.items);
      setSelectedOrders(prev=>prev.flatMap(row=>{
        const current=data.items.find(o=>o.id===row.id);
        return !current ? [row] : current.dispatch_status==="pending" ? [current] : [];
      }));
      setScopeReady(true);
      setBillingRefresh((n) => n + 1);
    } catch(err) {
      if (!signal.aborted) onNotify(err instanceof Error ? err.message : "读取销售单失败");
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  },[entityId,pageUrl,page,onNotify]);

  useEffect(()=>{
    void loadAll();
    return ()=>activeRequest.current?.abort();
  },[loadAll]);

  const selectPending = async () => {
    const signal=activeRequest.current?.signal;
    setBusy(true);
    try {
      const data=await apiFetch<{pending:DispatchTarget[]}>(pageUrl+"&selection=true",{signal});
      if(!signal?.aborted)setSelectedOrders(data.pending);
    } catch(err) {
      if(!signal?.aborted)onNotify(err instanceof Error?err.message:"读取待出库订单失败");
    } finally {setBusy(false)}
  };

  const handleSync = async () => {
    setBusy(true);
    try {
      const result = await coffeeApi.syncSalesFromImports(entityId);
      onNotify(`ERP销售数据同步完成：新增 ${result.orders_created} 单，重复跳过 ${result.orders_skipped_duplicate} 单`);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "同步ERP销售数据失败");
    } finally {
      setBusy(false);
    }
  };

  const pageOrders=orders;
  const [billingMode,setBillingMode]=useState(false);
  const [billingIds,setBillingIds]=useState<number[]>([]);
  const [billingOpenRequest,setBillingOpenRequest]=useState(0);
  const [billingRefresh,setBillingRefresh]=useState(0);
  const billingLinks=useBillingLinks(!detailMode && entityId ? orders.map(o=>o.id).join(",") : "", billingRefresh, entityId ?? 1);

  const totalOrders=report?.total??0;
  const ready=scopeReady && query===search.trim() && pageUrl===lastScope.current;
  const toLines = (rows: SalesOrderLedgerDTO[]) => rows.flatMap(order =>
    order.lines.map((line, index) => ({ order, line, first: index === 0 })),
  );
  const pageLines = detailMode ? toLines(pageOrders) : [];
  const sum = (values: string[], precision = 2) =>
    precision === 2
      ? formatCents(sumCents(values), { grouped: false })
      : values.reduce((n, v) => n + Number(v), 0).toFixed(precision);
  const exportOrders = async () => {
    if (!ready || exporting) return;
    setExporting(true);
    try {
    const filteredOrders:SalesOrderLedgerDTO[]=[];
    const seen=new Set<number>();
    for(let offset=0;offset<totalOrders;offset+=500){
      const data=await apiFetch<SalesPage>(pageUrl+"&limit=500&offset="+offset);
      if(data.total!==totalOrders || data.items.length!==Math.min(500,totalOrders-offset))
        throw Error("导出期间数据已变化，请刷新后重试");
      for(const row of data.items){
        if(seen.has(row.id))throw Error("导出期间订单顺序已变化，请刷新后重试");
        seen.add(row.id);
        filteredOrders.push(row);
      }
    }
    const flatLines = detailMode ? toLines(filteredOrders) : [];
    const rows = detailMode
      ? [["订单编号","明细行号","销售日期（下单）","平台","店铺","订单状态","SKU","商品名称","销售数量","成交单价","明细成交金额","订单与明细差额（仅首行）","实际出库数量","出库单位成本","出库成本","耗材成本","商品毛利","毛利率","出库状态","来源批次"],
        ...flatLines.map(({order:o,line:l,first}) => [o.order_no,String(l.line_no),o.order_date,o.platform,o.shop_name,o.order_status,l.sku_code,l.goods_name,l.qty,l.unit_price,l.line_amount,first ? o.amount_difference??"" : "",l.actual_outbound_qty,l.fifo_unit_cost??"",l.fifo_cost_total??"",l.packaging_cost_total??"",l.gross_profit??"",l.gross_margin===null?"":(Number(l.gross_margin)*100).toFixed(2)+"%",o.dispatch_status,String(o.import_batch_id??"")])]
      : [["订单编号","销售日期（下单）","平台","店铺","商品种类","销售数量","订单金额","订单与明细差额","出库数量","出库成本","耗材成本","订单毛利","出库状态"], ...filteredOrders.map(o=>[o.order_no,o.order_date,o.platform,o.shop_name,String(o.sku_count),o.total_qty,o.total_sales_amount,o.amount_difference??"",o.actual_outbound_qty,o.fifo_cost_total??"",o.packaging_cost_total??"",o.gross_profit??"",o.dispatch_status])];
    const safeCell = (value: unknown) => {
      const text = String(value ?? "");
      const guarded = /^[\s]*[=+\-@]/.test(text) ? "'" + text : text;
      return '"' + guarded.replace(/"/g, '""') + '"';
    };
    const csv = rows.map(row=>row.map(safeCell).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\ufeff",csv],{type:"text/csv;charset=utf-8"}));
    const link = document.createElement("a"); link.href=url; link.download=detailMode?"销售单明细.csv":"销售单.csv"; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch(err){onNotify(err instanceof Error?err.message:"导出失败")}
    finally{setExporting(false)}
  };
  const selectedOrder = pageOrders.find(order => order.id === selectedOrderId) ?? pageOrders[0];
  const activeSelectedOrders = ready ? selectedOrders : [];
  const pendingCount=report?.pendingCount??0;
  const summary=report?.summary;
  const activeSelectedIds = activeSelectedOrders.map(order => order.id);
  const [sourceFields, setSourceFields] = useState<Record<number, import("../../shared/api/coffee").SalesSourceFields>>({});
  const sourceIds = (detailMode ? pageOrders.map(order => order.id) : selectedOrder ? [selectedOrder.id] : []).join(",");
  useEffect(() => {
    const controller = new AbortController();
    setSourceFields({});
    if (sourceIds) {
      void coffeeApi.salesSourceFields(sourceIds.split(",").map(Number), controller.signal)
        .then(fields => { if (!controller.signal.aborted) setSourceFields(fields); })
        .catch(err => { if (!controller.signal.aborted) onNotify(err instanceof Error ? err.message : "读取销售原始字段失败"); });
    }
    return () => controller.abort();
  }, [sourceIds, onNotify]);
  const sourceValue = (orderId: number, field: string, lineNo?: number) => {
    const source = sourceFields[orderId];
    const value = lineNo === undefined ? orders.find(order => order.id === orderId)?.source_fields?.[field] : source?.lines[lineNo]?.[field];
    return value === null || value === undefined || value === "" ? "—" : String(value);
  };
  const orderSourceColumns = ["下单时间", "网店订单号", "发货仓库", "物流公司", "物流单号", "地址"];
  const lineSourceColumns = ["单价", "优惠", "折扣", "金额", "分摊后单价", "分摊金额", "分摊后金额", "费用分摊", "货品级发货时间"];
  const [lineSettings, setLineSettings] = useState<HTMLDivElement | null>(null);
  const orderScroll = useRef<HTMLDivElement>(null);
  const lineScroll = useRef<HTMLDivElement>(null);
  useEffect(() => { orderScroll.current?.scrollTo({top:0}); }, [page, search, dateFrom, dateTo, platform, shop, statusFilter, sortBy]);
  useEffect(() => {
    lineScroll.current?.scrollTo({top:0, left:0});
    setExpandedLine(null);
  }, [selectedOrder?.id]);

  const loadDispatchWarehouses = async (targetEntityId: number) => {
    setDispatchWarehouse(undefined);
    setDispatchWarehouses([]);
    setDispatchError("");
    try {
      const rows = await coffeeApi.warehouses(targetEntityId);
      setDispatchWarehouses(rows.filter(w => w.is_active && w.is_sellable));
    } catch (e) {
      setDispatchError(e instanceof Error ? e.message : "仓库加载失败");
    }
  };

  const openDispatchSingle = async (order: SalesOrderLedgerDTO) => {
    dispatchStopRef.current = false;
    setDispatchProgressPct(0);
    setDispatchProgressText("");
    setDispatchShortages([]);
    setDispatchModalMode("single");
    setDispatchTargetOrders([order]);
    setDispatchEntityId(order.entity_id);
    setDispatchDate(order.ship_date ?? order.actual_sales_date ?? order.order_date ?? "");
    await loadDispatchWarehouses(order.entity_id);
    setDispatchWarehouse(order.dispatch_warehouse_id ?? undefined);
  };

  const openDispatchBatch = async (targetOrders: DispatchTarget[]) => {
    const pending = targetOrders.filter(o => o.dispatch_status === "pending");
    if (!pending.length) return;
    dispatchStopRef.current = false;
    setDispatchProgressPct(0);
    setDispatchProgressText("");
    setDispatchShortages([]);
    setDispatchModalMode("batch");
    setDispatchTargetOrders(pending);
    setDispatchEntityId(pending[0].entity_id);
    setDispatchDate("");
    await loadDispatchWarehouses(pending[0].entity_id);
    const ids = new Set(pending.map(o => o.dispatch_warehouse_id));
    if (ids.size === 1 && pending[0].dispatch_warehouse_id) setDispatchWarehouse(pending[0].dispatch_warehouse_id);
  };

  const openDispatchAuto = async (targetEntityId: number) => {
    dispatchStopRef.current = false;
    setDispatchProgressPct(0);
    setDispatchProgressText("");
    setDispatchShortages([]);
    setAutoDispatchStrategy("ship_time");
    setRandomMaxOrders(null);
    setDispatchModalMode("auto");
    setDispatchTargetOrders([]);
    setDispatchEntityId(targetEntityId);
    setDispatchDate("");
    await loadDispatchWarehouses(targetEntityId);
  };

  const confirmDispatch = async () => {
    if (!dispatchModalMode || !dispatchEntityId || !dispatchWarehouse) return;
    dispatchStopRef.current = false;
    setDispatchBusy(true);
    setDispatchError("");
    setDispatchShortages([]);
    const isAuto = dispatchModalMode === "auto";
    setDispatchProgressPct(isAuto ? 5 : 0);
    setDispatchProgressText(
      isAuto
        ? autoDispatchStrategy === "random"
          ? normalizeRandomOrderLimit(randomMaxOrders)
            ? `正在随机抽取待出库订单（目标最多 ${normalizeRandomOrderLimit(randomMaxOrders)} 单）...`
            : "正在随机抽取待出库订单并执行先进先出出库..."
          : "正在按系统发货时间从早到晚分批执行先进先出出库..."
        : "",
    );
    let totalDispatched = 0;
    let totalSkipped = 0;
    let totalSkippedInsufficient = 0;
    let totalGlSkippedClosed = 0;
    let mergedShortages: SalesDispatchShortageSummaryDTO[] = [];
    try {
      if (dispatchModalMode === "auto") {
        let totalPlanned = 0;
        let batchNo = 0;

        if (autoDispatchStrategy === "ship_time") {
          let cursorDate: string | null = null;
          let cursorShipTime: string | null = null;
          let cursorId: number | null = null;

          while (!dispatchStopRef.current && batchNo < AUTO_DISPATCH_MAX_BATCHES) {
            batchNo += 1;
            const result: SalesDispatchBatchResultDTO = await apiFetch<SalesDispatchBatchResultDTO>("/api/v1/coffee/sales-orders/dispatch", {
              method: "POST",
              body: JSON.stringify(
                buildAutoDispatchPayload({
                  entityId: dispatchEntityId,
                  warehouseId: dispatchWarehouse,
                  strategy: "ship_time",
                  batchSize: AUTO_DISPATCH_BATCH_SIZE,
                  cursorDate,
                  cursorShipTime,
                  cursorId,
                }),
              ),
            });
            totalDispatched += result.dispatched_count;
            totalSkipped += result.skipped_count;
            totalSkippedInsufficient += result.skipped_insufficient_count ?? 0;
            totalGlSkippedClosed += result.gl_skipped_closed_orders ?? 0;
            mergedShortages = mergeShortageSummaries(mergedShortages, result.shortage_summary);
            const processedThisBatch = result.dispatched_count + result.skipped_count;
            const rem = result.remaining_pending_count ?? 0;
            if (batchNo === 1) {
              totalPlanned = processedThisBatch + rem;
            }
            const doneSoFar = totalDispatched + totalSkipped;
            const pct = totalPlanned > 0 ? Math.min(100, Math.round((doneSoFar / totalPlanned) * 100)) : 100;
            setDispatchProgressPct(pct);

            const nextCursorShipTime = result.next_cursor_ship_time;
            const nextCursorId = result.next_cursor_id;
            if (
              rem <= 0 ||
              processedThisBatch <= 0 ||
              !nextCursorShipTime ||
              nextCursorId === undefined ||
              nextCursorId === null ||
              (nextCursorShipTime === cursorShipTime && nextCursorId === cursorId)
            ) {
              break;
            }
            cursorDate = result.next_cursor_date ?? null;
            cursorShipTime = nextCursorShipTime;
            cursorId = nextCursorId;
            setDispatchProgressText(
              `已按发货时间出库 ${totalDispatched} 单${totalSkipped > 0 ? `，跳过缺货/不可出库 ${totalSkipped} 单` : ""}（进度 ${doneSoFar}/${totalPlanned}，至 ${nextCursorShipTime.replace("T", " ")}），正在继续处理剩余 ${rem} 单...`,
            );
          }
        } else {
          const targetLimit = normalizeRandomOrderLimit(randomMaxOrders);
          const randomSeed = Math.floor(Math.random() * 2147483647) + 1;
          const excludedIds = new Set<number>();

          while (!dispatchStopRef.current && batchNo < AUTO_DISPATCH_MAX_BATCHES) {
            if (targetLimit !== null && totalDispatched >= targetLimit) break;
            batchNo += 1;
            const remainingQuota = targetLimit !== null ? Math.max(1, targetLimit - totalDispatched) : null;
            const result: SalesDispatchBatchResultDTO = await apiFetch<SalesDispatchBatchResultDTO>("/api/v1/coffee/sales-orders/dispatch", {
              method: "POST",
              body: JSON.stringify(
                buildAutoDispatchPayload({
                  entityId: dispatchEntityId,
                  warehouseId: dispatchWarehouse,
                  strategy: "random",
                  batchSize: AUTO_DISPATCH_BATCH_SIZE,
                  randomSeed,
                  excludeOrderIds: Array.from(excludedIds),
                  remainingQuota,
                }),
              ),
            });
            totalDispatched += result.dispatched_count;
            totalSkipped += result.skipped_count;
            totalSkippedInsufficient += result.skipped_insufficient_count ?? 0;
            totalGlSkippedClosed += result.gl_skipped_closed_orders ?? 0;
            mergedShortages = mergeShortageSummaries(mergedShortages, result.shortage_summary);
            for (const sid of result.skipped_order_ids ?? []) {
              excludedIds.add(sid);
            }
            const processedThisBatch = result.dispatched_count + result.skipped_count;
            const rem = result.remaining_pending_count ?? 0;
            if (batchNo === 1) {
              totalPlanned = processedThisBatch + rem;
            }
            const doneSoFar = totalDispatched + totalSkipped;
            const pct =
              targetLimit !== null
                ? Math.min(100, Math.round((totalDispatched / targetLimit) * 100))
                : totalPlanned > 0
                  ? Math.min(100, Math.round((doneSoFar / totalPlanned) * 100))
                  : 100;
            setDispatchProgressPct(pct);

            if (
              rem <= 0 ||
              processedThisBatch <= 0 ||
              (targetLimit !== null && totalDispatched >= targetLimit)
            ) {
              break;
            }
            setDispatchProgressText(
              `随机出库已成功 ${totalDispatched} 单${targetLimit !== null ? ` / 上限 ${targetLimit} 单` : ""}，跳过 ${totalSkipped} 单（库存不足/不可出库 ${totalSkippedInsufficient} 单），剩余待扫描 ${rem} 单...`,
            );
          }
        }

        if (!totalDispatched) {
          setDispatchShortages(mergedShortages);
          setDispatchError(
            formatAutoDispatchEmptyError({
              strategy: autoDispatchStrategy,
              skipped: totalSkipped,
              skippedInsufficient: totalSkippedInsufficient,
            }),
          );
          return;
        }
        onNotify(
          formatAutoDispatchSummary({
            strategy: autoDispatchStrategy,
            dispatched: totalDispatched,
            skipped: totalSkipped,
            skippedInsufficient: totalSkippedInsufficient,
            glSkippedClosed: totalGlSkippedClosed,
            stoppedEarly: dispatchStopRef.current,
            shortageSkuCount: mergedShortages.length,
          }),
        );
        if (mergedShortages.length > 0) {
          setAutoDispatchReport({
            strategy: autoDispatchStrategy,
            dispatched: totalDispatched,
            skipped: totalSkipped,
            skippedInsufficient: totalSkippedInsufficient,
            glSkippedClosed: totalGlSkippedClosed,
            stoppedEarly: dispatchStopRef.current,
            shortages: mergedShortages,
          });
        }
      } else {
        const result = await apiFetch<{
          dispatched_count: number;
          skipped_count: number;
          gl_skipped_closed_orders?: number;
        }>("/api/v1/coffee/sales-orders/dispatch", {
          method: "POST",
          body: JSON.stringify({
            entity_id: dispatchEntityId,
            warehouse_id: dispatchWarehouse,
            ...(dispatchDate ? { dispatch_date: dispatchDate } : {}),
            sales_order_ids: dispatchTargetOrders.map(o => o.id),
            allow_negative: false,
            use_order_quantity: true,
          }),
        });
        if (!result.dispatched_count) {
          setDispatchError("未扣减库存。请核对订单出库状态、实际出库数量及已有出库记录。");
          return;
        }
        const closedHint =
          (result.gl_skipped_closed_orders ?? 0) > 0
            ? `（其中 ${result.gl_skipped_closed_orders} 单归属已关账期间，仅扣减库存未自动制证，请在财务模块复核差额）`
            : "";
        onNotify(`已出库 ${result.dispatched_count} 单，跳过 ${result.skipped_count} 单${closedHint}`);
      }
      setDispatchModalMode(null);
      setDispatchTargetOrders([]);
      setSelectedOrders([]);
      setDispatchProgressText("");
      await loadAll();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "出库失败";
      setDispatchError(totalDispatched > 0 ? `${msg}（中断前已成功出库 ${totalDispatched} 单）` : msg);
      if (totalDispatched > 0) {
        await loadAll();
      }
    } finally {
      setDispatchBusy(false);
    }
  };
  const openReverseDispatch = (order: SalesOrderLedgerDTO) => {
    setReverseTargetOrder(order);
    setReverseReason("");
    setReverseError("");
  };

  const confirmReverseDispatch = async () => {
    if (!reverseTargetOrder) return;
    const reason = reverseReason.trim() || "销售单手动冲销出库";
    setReverseBusy(true);
    setReverseError("");
    try {
      const res = await coffeeApi.reverseSalesDispatch(reverseTargetOrder.id, reason);
      const jeText = res.reversed_journal_entry_id ? `并同步红冲关联成本凭证` : `（无已过账成本凭证需红冲）`;
      onNotify(`已冲销出库单 ${res.reversed_dispatch_no}（恢复库存 ${res.restored_qty}，冲销成本 ¥${res.reversed_cogs_cost}）${jeText}`);
      setReverseTargetOrder(null);
      setReverseReason("");
      await loadAll();
    } catch (e) {
      setReverseError(e instanceof Error ? e.message : "冲销出库失败");
    } finally {
      setReverseBusy(false);
    }
  };

  const renderStatus = (order: SalesOrderLedgerDTO) => {
    if (order.dispatch_status === "skipped_cancelled") return <span className="pill pill-neutral" style={{ whiteSpace: "nowrap" }}>已取消</span>;
    if (order.dispatch_status === "dispatched") return <span className="pill pill-success" style={{ whiteSpace: "nowrap" }}>出库完成</span>;
    if (order.dispatch_status === "error") return <span className="pill pill-warning" style={{ whiteSpace: "nowrap" }}>成本 / 出库异常</span>;
    if (order.dispatch_status === "partial") return <span className="pill pill-warning" style={{ whiteSpace: "nowrap" }}>部分出库</span>;
    return <span className="pill pill-warning" style={{ whiteSpace: "nowrap" }}>{order.order_status === "已发货" ? "已发货 · 待库存出库" : "待出库"}</span>;
  };

  return (
    <div className="coffee-sales-page">
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ShopOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">{detailMode ? "销售单明细" : "销售单"}</h1>
          </div>
          <div className="wos-page-subtitle sales-summary" title={detailMode ? "按下单日期统计销售和毛利，毛利已扣除正品 FIFO 成本及对应批次耗材成本。" : "按下单日期统计销售和毛利，发货日期单独显示；毛利已扣除正品 FIFO 成本及对应批次耗材成本。缺少出库成本时提示待核对。"}>
        {!ready || !summary ? <div role="status" style={{ padding: "0" }}>
          {loading || !scopeReady && !entityId || query!==search.trim() ? "正在读取销售单及筛选汇总…" : "读取失败，请刷新后重试。"}
        </div> : <div style={{ padding: "0", display: "flex", gap: 16, whiteSpace: "nowrap" }}>
          <span>销售单 {totalOrders} 单 · 明细 {report?.lineCount} 行</span>
          <span>销量 {summary.qty} · 实际出库 {summary.outbound}</span>
          <span>订单金额 <b className="wos-value-income">¥{summary.orderAmount}</b> · 明细金额 <b className="wos-value-income">¥{summary.lineAmount}</b> · 差额 <span className={Number(summary.difference) === 0 ? "" : "wos-value-review"}>¥{summary.difference}</span></span>
          <span>出库成本 <b className={summary.cost === null ? "wos-value-review" : "wos-value-cost"}>{summary.cost === null ? "待核对" : "¥" + summary.cost}</b> · 耗材成本 <b className={summary.packagingCost == null ? "wos-value-review" : "wos-value-cost"}>{summary.packagingCost == null ? "待核对" : "¥" + summary.packagingCost}</b> · 订单毛利 <b className={summary.profit === null ? "wos-value-review" : Number(summary.profit) < 0 ? "wos-value-negative" : "wos-value-positive"}>{summary.profit === null ? "待核对" : "¥" + summary.profit}</b></span>
        </div>}
        {search.trim() && <div style={{padding:"0",color:"var(--text-muted)"}}>SKU / 商品搜索按匹配订单保留全部明细，两页统计口径一致。</div>}
          </div>
        </div>
        <div className="wos-header-actions">
          {currentUser.roles.some(r=>["owner","finance_approver","finance_clerk","ops_clerk"].includes(r))&&
            <FileUploadButton primary multiple accept=".xlsx,.csv" title="导入销售单明细账" onFiles={async files=>{
              if (isSharedQueueAvailable()) {
                await submitImportFiles("sales_ledger",files);
                onNotify("后台已接收销售单，可在顶部查看处理状态");
                return;
              }
              for (const f of files) {
                await l1Api.uploadEvidence(f, "sales_ledger", true, true);
              }
              onNotify(`已完成 ${files.length} 份销售单上传并触发加工`);
              await loadAll();
            }}>导入销售单</FileUploadButton>}
          {!detailMode && <button className="btn" disabled={busy || entityId === undefined} onClick={() => void handleSync()}>
            <CloudSyncOutlined /> 同步ERP销售数据
          </button>}
          <button className="btn" onClick={() => void loadAll()}><ReloadOutlined /> 刷新</button>
          {!detailMode && canDispatch && entityId===1 && onNavigate &&
            <SalesBilling user={currentUser.username} entityId={entityId} ids={billingIds} setIds={setBillingIds}
              selecting={billingMode} setSelecting={setBillingMode} navigate={onNavigate}
              openRequest={billingOpenRequest}
              all={async()=>{
                if(!ready || !totalOrders || totalOrders>1000)throw Error("请先筛选 1 至 1000 张销售单");
                const result=await apiFetch<SalesPage>(pageUrl+"&limit="+totalOrders+"&offset=0");
                if(result.total!==totalOrders || result.items.length!==totalOrders)throw Error("订单已变化，请刷新");
                return result.items.map(o=>o.id);
              }}/> }
          {!detailMode && canDispatch && !billingMode && (
            <Button
              type="primary"
              disabled={activeSelectedOrders.length === 0 || busy}
              onClick={() => void openDispatchBatch(activeSelectedOrders)}
            >
              批量出库{activeSelectedOrders.length > 0 ? ` (${activeSelectedOrders.length})` : ""}
            </Button>
          )}
          {!detailMode && canDispatch && !billingMode && (
            <Button
              icon={<ThunderboltOutlined />}
              disabled={(!selectedOrder && entityId === undefined) || busy}
              onClick={() => {
                const targetEntityId = selectedOrder?.entity_id ?? entityId;
                if (targetEntityId !== undefined) void openDispatchAuto(targetEntityId);
              }}
            >
              自动出库
            </Button>
          )}
          <button className="btn btn-export" disabled={!ready||exporting} onClick={exportOrders}>{exporting?"导出中…":"导出"}</button>
        </div>
      </div>

      <div className="card coffee-sales-card">
        <div className="sales-filter-row">
        <div className="wos-toolbar">
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <strong>{detailMode ? "全部销售单明细" : "销售单总表"}</strong>
            {entities.length > 1 && (
              <select
                className="wos-input"
                aria-label="经营主体"
                value={entityId ?? ""}
                onChange={e => setEntityId(Number(e.target.value))}
              >
                {entities.map(ent => <option key={ent.id} value={ent.id}>{ent.name}</option>)}
              </select>
            )}
            <input className="wos-input" placeholder="订单号 / SKU / 商品" value={search} onChange={e=>setSearch(e.target.value)}/>
            <input className="wos-input" type="date" aria-label="开始日期" value={dateFrom} onChange={e=>setDateFrom(e.target.value)}/>
            <input className="wos-input" type="date" aria-label="结束日期" value={dateTo} onChange={e=>setDateTo(e.target.value)}/>
            <select className="wos-input" value={platform} onChange={e=>setPlatform(e.target.value)}><option value="">全部平台</option>{(report?.platforms??[]).map(v=><option key={v}>{v}</option>)}</select>
            <select className="wos-input" value={shop} onChange={e=>setShop(e.target.value)}><option value="">全部店铺</option>{(report?.shops??[]).map(v=>{const short=shortShopName(v); const duplicate=(report?.shops??[]).filter(s=>shortShopName(s)===short).length>1; return <option key={v} value={v}>{duplicate?`${short}（${v}）`:short}</option>})}</select>
            <select className="wos-input" value={sortBy} onChange={e=>setSortBy(e.target.value)} aria-label="排序"><option value="date_desc">日期从近到远</option><option value="date_asc">日期从远到近</option><option value="amount_desc">金额从高到低</option></select>
            <select className="wos-input" style={{ minWidth: 140 }} value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
              <option value="">全部出库状态</option>
              <option value="pending">待出库</option>
              <option value="partial">部分出库</option>
              <option value="dispatched">出库完成</option>
              <option value="error">异常</option>
              <option value="skipped_cancelled">已取消</option>
            </select>
          </div>
        </div>
          <div ref={setSettingsHost} />
        </div>
        {!detailMode && billingMode && canDispatch && entityId === 1 && (
          <SalesBillingBatchBar entityId={entityId} ids={billingIds} setIds={setBillingIds}
            setBillingMode={setBillingMode} onOpenBilling={()=>setBillingOpenRequest(n=>n+1)}/>
        )}
        {!detailMode && !billingMode && canDispatch && activeSelectedOrders.length > 0 && (
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 12,
              flexWrap: "wrap",
              padding: "6px 14px",
              background: "#eff6ff",
              borderBottom: "1px solid var(--border-hairline)",
              fontSize: "var(--wos-size-body)",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
              <span>
                已勾选 <b>{activeSelectedOrders.length}</b> 单待出库（合计销量 <b className="mono-num">{sum(activeSelectedOrders.map(o => o.total_qty), 4)}</b>）
              </span>
              {scopeReady && pendingCount > activeSelectedOrders.length && (
                <Button size="small" type="link" style={{ padding: 0 }} disabled={busy} onClick={()=>void selectPending()}>
                  全选当前筛选全部待出库 ({pendingCount} 单)
                </Button>
              )}
              <Button size="small" type="link" style={{ padding: 0 }} onClick={() => setSelectedOrders([])}>
                清空勾选
              </Button>
            </div>
            <Button type="primary" size="small" disabled={busy} onClick={() => void openDispatchBatch(activeSelectedOrders)}>
              批量出库 ({activeSelectedOrders.length} 单)
            </Button>
          </div>
        )}
        <div className="coffee-sales-scroll" ref={orderScroll}>
        {detailMode ? (
          <ConfigurableTable
            settingsHost={settingsHost} tableKey="coffee_sales_all_lines"
            defaultPageSize={0}
            rows={pageLines}
            rowKey={({line}) => line.id}
            onRowClick={({line}) => setExpandedLine(expandedLine===line.id ? null : line.id)}
            emptyText={loading ? "正在读取销售单明细…" : scopeReady ? "没有符合条件的销售单明细" : "读取失败，请刷新重试"}
            columns={[
              { key: "order_no", label: "ERP订单编号", render: ({order}) => <span className="mono cell-primary">{order.order_no}</span> },
              { key: "line_no", label: "明细行号", align: "right", render: ({line}) => line.line_no },
              { key: "sales_date", label: "销售日期（下单）", render: ({order}) => order.order_date },
              { key: "order_date", label: "订单日期", defaultVisible: false, render: ({order}) => order.order_date },
              { key: "platform", label: "平台", render: ({order}) => order.platform || "—" },
              { key: "shop_name", label: "店铺", render: ({order}) => <span title={order.shop_name || undefined}>{shortShopName(order.shop_name) || "—"}</span> },
              { key: "ship_date", label: "发货日期", render: ({order}) => order.ship_date || "—" },
              { key: "order_status", label: "订单状态", render: ({order}) => order.order_status || "—" },
              ...orderSourceColumns.map(field => ({ key: `source_${field}`, label: field, render: ({order}: {order: SalesOrderLedgerDTO}) => sourceValue(order.id, field) })),
              { key: "sku_code", label: "SKU", render: ({line}) => <span className="mono">{line.sku_code}</span> },
              { key: "goods_name", label: "商品名称", render: ({line}) => line.goods_name || "—" },
              { key: "qty", label: "销售数量", align: "right", render: ({line}) => line.qty },
              { key: "unit_price", label: "实际成交单价", align: "right", render: ({line}) => line.unit_price },
              { key: "line_amount", label: "明细成交金额", align: "right", render: ({line}) => line.line_amount },
              ...lineSourceColumns.map(field => ({ key: `source_${field}`, label: field, render: ({order,line}: {order: SalesOrderLedgerDTO; line: {line_no: number}}) => sourceValue(order.id, field, line.line_no) })),
              { key: "amount_difference", label: "订单与明细差额（仅首行）", align: "right", render: ({order,first}) => first ? order.amount_difference ?? "—" : "—" },
              { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: ({line}) => line.actual_outbound_qty },
              ...salesStockColumns.map(c=>({...c, render:({line}:{line:SalesOrderLineDTO})=>c.render(line)})),
              { key: "fifo_unit_cost", label: "出库单位成本", align: "right", render: ({line}) => line.fifo_unit_cost ?? "待核对" },
              { key: "fifo_cost_total", label: "出库成本", align: "right", render: ({line}) => line.fifo_cost_total ?? "待核对" },
              { key: "packaging_cost_total", label: "耗材成本", align: "right", render: ({line}) => line.packaging_cost_total ?? "待核对" },
              { key: "gross_profit", label: "商品毛利", align: "right", render: ({line}) => line.gross_profit ?? "待核对" },
              { key: "gross_margin", label: "毛利率", align: "right", render: ({line}) => line.gross_margin === null ? "—" : (Number(line.gross_margin)*100).toFixed(2)+"%" },
              { key: "dispatch_status", label: "订单出库状态", render: ({order}) => renderStatus(order) },
              { key: "import_batch_id", label: "来源批次", defaultVisible: false, render: ({order}) => order.import_batch_id ?? "—" },
            ]}
          />
        ) : <ConfigurableTable
          settingsHost={settingsHost} tableKey="coffee_sales_orders"
          defaultPageSize={0}
          rows={pageOrders}
          rowKey={(order) => order.id}
          emptyText={loading ? "正在读取销售单…" : scopeReady ? "没有符合条件的销售单" : "读取失败，请刷新重试"}
          onRowClick={(order) => {setSelectedOrderId(order.id);setExpandedLine(null)}}
          rowClassName={(order) => order.id === selectedOrder?.id ? "selected-row" : ""}
          rowSelection={billingMode ? {
            selectedKeys:billingIds,
            onChange: keys=>{
              const visible=new Set(pageOrders.map(o=>o.id));
              setBillingIds([...billingIds.filter(id=>!visible.has(id)),...keys.map(Number).filter(id=>visible.has(id))]);
            },
            getCheckboxProps: order=>({
              disabled:["issued","pending"].includes(billingLinks[order.id]?.state),
              title:linkText(billingLinks[order.id])==="—"?"加入批量开票":linkText(billingLinks[order.id])
            })
          } : canDispatch ? {
            selectedKeys: activeSelectedIds,
            onChange: (keys) => {
              const checked=new Set(keys.map(Number));
              const visible=new Set(pageOrders.map(o=>o.id));
              setSelectedOrders(prev=>[...prev.filter(o=>!visible.has(o.id)),
                ...pageOrders.filter(o=>checked.has(o.id)&&o.dispatch_status==="pending")]);
            },
            getCheckboxProps: (order) => ({
              disabled: order.dispatch_status !== "pending",
              title: order.dispatch_status !== "pending" ? "仅待出库订单支持批量出库" : "勾选加入批量出库",
            }),
          } : undefined}
          columns={[
            { key: "batch_invoice", label: "批量开票", render: (order) => <span title={billingLinks[order.id]?.buyer}>{linkText(billingLinks[order.id])}</span> },
            { key: "order_no", label: "ERP订单编号", render: (order) => <span className="mono cell-primary">{order.order_no}</span> },
            { key: "order_date", label: "下单时间", render: (order) => {
              const original = sourceValue(order.id, "下单时间");
              const display = original === "—" ? order.order_date : original.startsWith(order.order_date) ? original : `${order.order_date}（原始下单时间：${original}）`;
              return <span className="mono">{display}</span>;
            } },
            { key: "ship_date", label: "发货日期", render: (order) => order.ship_date || "—" },
            { key: "platform", label: "平台", render: (order) => order.platform || "—" },
            { key: "shop_name", label: "店铺", render: (order) => <span title={order.shop_name || undefined}>{shortShopName(order.shop_name) || "—"}</span> },
            ...orderSourceColumns.filter(field => field !== "下单时间").map(field => ({ key: `source_${field}`, label: field, render: (order: SalesOrderLedgerDTO) => sourceValue(order.id, field) })),
            { key: "total_qty", label: "销售总数量", align: "right", render: (order) => <span className="mono-num">{order.total_qty}</span> },
            { key: "sku_count", label: "SKU种类", align: "right", render: (order) => <span className="mono-num">{order.sku_count}</span> },
            { key: "total_sales_amount", label: "订单金额", align: "right", render: (order) => <span className="mono-num wos-value-income">{order.total_sales_amount}</span> },
            { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: (order) => <span className="mono-num">{Number(order.actual_outbound_qty) > 0 ? order.actual_outbound_qty : "—"}</span> },
            { key: "fifo_cost_total", label: "出库成本", align: "right", render: (order) => order.fifo_cost_total ?? "待核对" },
            { key: "packaging_cost_total", label: "耗材成本", align: "right", render: (order) => order.packaging_cost_total ?? "待核对" },
            { key: "amount_difference", label: "金额差异", align: "right", render: (order) => Number(order.amount_difference ?? 0) === 0 ? "—" : <span title="订单金额与商品明细合计的差额">{order.amount_difference}</span> },
            { key: "dispatch_status", label: "出库状态", render: renderStatus },
            { key: "gross_profit", label: "销售毛利", align: "right", render: (order) => order.gross_profit === null ? (order.dispatch_status === "partial" ? "待全部出库" : "待核对") : <span className={`mono-num ${Number(order.gross_profit) < 0 ? "wos-value-negative" : "wos-value-positive"}`}>{order.gross_profit}</span> },
            { key: "gross_margin", label: "毛利率", align: "right", render: (order) => order.gross_margin === null ? "—" : `${(Number(order.gross_margin) * 100).toFixed(2)}%` },
            ...(onNavigate ? [{
              key: "quick_invoice",
              label: "开票",
              render: (order: SalesOrderLedgerDTO) => {
                const link = billingLinks[order.id];
                if (link?.state === "issued") {
                  const tip = [link.code ? `发票号：${link.code}` : "", link.buyer ? `购方：${link.buyer}` : ""].filter(Boolean).join(" · ");
                  return <Tag color="green" title={tip || "已开票"} style={{ marginInlineEnd: 0 }}>已开票</Tag>;
                }
                if (link?.state === "pending") {
                  return <Tag color="processing" title={link.buyer ? `购方：${link.buyer}` : "开票处理中"} style={{ marginInlineEnd: 0 }}>开票中</Tag>;
                }
                return (
                  <Button size="small" type="link" onClick={(e) => {
                    e.stopPropagation();
                    onNavigate(buildQuickInvoiceUrl({
                      contract: salesInvoiceContract(order),
                      buyer: order.shop_name || order.platform || "",
                      total: order.total_sales_amount,
                      qty: order.total_qty,
                      source: "咖啡销售单",
                      salesOrderId: order.id,
                    }));
                  }}>快速开票</Button>
                );
              },
            }] : []),
          ]}
        />}
        </div>
        {totalOrders > SALES_FIRST_PAGE_SIZE &&
          <div style={{ display: "flex", justifyContent: "flex-end", padding: "8px 16px" }}>
            <Pagination current={page} pageSize={SALES_FIRST_PAGE_SIZE} total={totalOrders}
              showSizeChanger={false} showTotal={(total) => `共 ${total} 单`} size="small"
              onChange={(next) => { setPage(next); setSelectedOrderId(null); setExpandedLine(null); }} />
          </div>}
      </div>
      {!detailMode && <section className="card sales-lines-panel" aria-label="销售单明细">
        <div className="sales-lines-heading">
          <strong>销售单明细{selectedOrder && ` · ${selectedOrder.order_no}（${selectedOrder.lines.length} 行）`}</strong>
          {selectedOrder?.dispatch_status==="pending"&&canDispatch&&
            <Button type="primary" size="small" onClick={()=>void openDispatchSingle(selectedOrder)}>销售出库</Button>}
          {selectedOrder?.dispatch_status==="dispatched"&&canDispatch&&
            <Button danger size="small" onClick={()=>openReverseDispatch(selectedOrder)}>冲销出库</Button>}
          {selectedOrder&&onNavigate&&(
            billingLinks[selectedOrder.id]?.state==="issued" ? (
              <Tag color="green" title={billingLinks[selectedOrder.id]?.buyer || undefined} style={{ marginInlineEnd: 0 }}>
                已开票{billingLinks[selectedOrder.id]?.code ? ` · ${billingLinks[selectedOrder.id].code}` : ""}
              </Tag>
            ) : billingLinks[selectedOrder.id]?.state==="pending" ? (
              <Tag color="processing" style={{ marginInlineEnd: 0 }}>开票中</Tag>
            ) : (
              <Button size="small" onClick={()=>onNavigate(buildQuickInvoiceUrl({contract:salesInvoiceContract(selectedOrder),buyer:selectedOrder.shop_name||selectedOrder.platform||"",total:selectedOrder.total_sales_amount,qty:selectedOrder.total_qty,source:"咖啡销售单",salesOrderId:selectedOrder.id}))}>快速开票</Button>
            )
          )}
          <div ref={setLineSettings} />
        </div>
        <div className="coffee-sales-scroll" ref={lineScroll}>
        {selectedOrder ? (
          <ConfigurableTable settingsHost={lineSettings} defaultPageSize={0}
            tableKey="coffee_sales_order_lines"
            rows={selectedOrder.lines}
            rowKey={(line) => line.id}
            onRowClick={(line) => setExpandedLine(expandedLine===line.id?null:line.id)}
            emptyText="该订单没有商品明细"
            columns={[
              { key: "sku_code", label: "SKU", render: (line) => <span className="mono">{line.sku_code}</span> },
              { key: "goods_name", label: "商品名称", render: (line) => line.goods_name || "—" },
              { key: "qty", label: "销售数量", align: "right", render: (line) => <span className="mono-num">{line.qty}</span> },
              { key: "unit_price", label: "实际成交单价", align: "right", render: (line) => <span className="mono-num">{line.unit_price}</span> },
              { key: "line_amount", label: "实际成交金额", align: "right", render: (line) => <span className="mono-num wos-value-income">{line.line_amount}</span> },
              ...lineSourceColumns.map(field => ({ key: `source_${field}`, label: field, render: (line: {line_no: number}) => sourceValue(selectedOrder.id, field, line.line_no) })),
              { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: (line) => <span className="mono-num">{Number(line.actual_outbound_qty) > 0 ? line.actual_outbound_qty : "—"}</span> },
              ...salesStockColumns,
              { key: "fifo_unit_cost", label: "出库单位成本", align: "right", render: (line) => line.fifo_unit_cost ?? "待出库" },
              { key: "fifo_cost_total", label: "出库成本", align: "right", render: (line) => line.fifo_cost_total ?? "待出库" },
              { key: "packaging_cost_total", label: "耗材成本", align: "right", render: (line) => line.packaging_cost_total ?? "待出库" },
              { key: "gross_profit", label: "商品毛利", align: "right", render: (line) => line.gross_profit ?? (Number(line.actual_outbound_qty) > 0 && Number(line.actual_outbound_qty) < Number(line.qty) ? "待全部出库" : "待核对") },
              { key: "gross_margin", label: "毛利率", align: "right", render: (line) => line.gross_margin === null ? "—" : `${(Number(line.gross_margin) * 100).toFixed(2)}%` },
            ]}
          />
        ) : <div style={{ padding: 24, color: "var(--text-muted)" }}>{loading ? "正在加载订单…" : "当前没有可显示的订单明细"}</div>}
        {selectedOrder?.lines.filter(line=>line.id===expandedLine).map(line=><SalesStockBreakdown key={line.id} line={line}/>)}
        </div>
      </section>}
      {detailMode && pageLines.filter(({line})=>line.id===expandedLine).map(({line})=><section className="card" key={line.id}><SalesStockBreakdown line={line}/></section>)}
      <Modal
        title={
          dispatchModalMode === "auto"
            ? "自动出库"
            : dispatchModalMode === "batch"
              ? `批量销售出库（已选 ${dispatchTargetOrders.length} 单）`
              : <span style={{ whiteSpace: "nowrap" }}>销售出库 · {dispatchTargetOrders[0]?.order_no ?? ""}</span>
        }
        open={dispatchModalMode !== null}
        onCancel={() => { if (!dispatchBusy) setDispatchModalMode(null); }}
        onOk={() => void confirmDispatch()}
        okText={
          dispatchModalMode === "auto"
            ? autoDispatchStrategy === "random"
              ? normalizeRandomOrderLimit(randomMaxOrders)
                ? `开始随机出库（最多 ${normalizeRandomOrderLimit(randomMaxOrders)} 单）`
                : "开始随机出库"
              : "按系统发货时间自动出库"
            : dispatchModalMode === "batch"
              ? `确认批量出库 (${dispatchTargetOrders.length} 单)`
              : "确认出库并扣减库存"
        }
        cancelText="取消"
        confirmLoading={dispatchBusy}
        okButtonProps={{ disabled: !dispatchWarehouse }}
        width={dispatchModalMode === "auto" ? (dispatchShortages.length > 0 ? 680 : 560) : 520}
      >
        {dispatchError && <Alert type="error" showIcon message={dispatchError} style={{ marginBottom: 12 }} />}
        {!dispatchBusy && dispatchModalMode === "auto" && dispatchShortages.length > 0 && (
          <div style={{ marginBottom: 12 }}>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>
              缺货 SKU 汇总（共 {dispatchShortages.length} 个 SKU，请核对采购入库或库存盘点补齐）
            </div>
            <Table<SalesDispatchShortageSummaryDTO>
              size="small"
              rowKey="sku_code"
              dataSource={dispatchShortages}
              pagination={dispatchShortages.length > 6 ? { pageSize: 6, size: "small" } : false}
              scroll={{ x: "max-content" }}
              columns={[
                { title: "SKU 编码", dataIndex: "sku_code", render: (v: string) => <span className="mono" style={{ whiteSpace: "nowrap" }}>{v}</span> },
                { title: "商品名称", dataIndex: "item_name" },
                { title: "跳过单数", dataIndex: "skipped_order_count", align: "right", render: (v: number) => <span className="mono-num">{v}</span> },
                { title: "缺货订单需求", dataIndex: "needed_qty", align: "right", render: (v: string) => <span className="mono-num">{v}</span> },
                { title: "当前仓余量", dataIndex: "available_qty", align: "right", render: (v: string) => <span className="mono-num">{v}</span> },
                { title: "缺口数量", dataIndex: "short_qty", align: "right", render: (v: string) => <span className="mono-num wos-value-negative">{v}</span> },
                {
                  title: "原因",
                  dataIndex: "has_date_mismatch",
                  render: (mismatch: boolean) => (
                    <span className="pill pill-warning" style={{ whiteSpace: "nowrap" }}>
                      {mismatch ? "含晚于出库日批次" : "库存不足"}
                    </span>
                  ),
                },
              ]}
            />
          </div>
        )}
        {dispatchBusy && dispatchModalMode === "auto" && (
          <div style={{ marginBottom: 12 }}>
            <Progress percent={dispatchProgressPct} status="active" size="small" />
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginTop: 4 }}>
              <span className="muted" style={{ fontSize: 12 }}>{dispatchProgressText}</span>
              <Button size="small" danger onClick={() => { dispatchStopRef.current = true; }}>
                停止后续批次
              </Button>
            </div>
          </div>
        )}
        <div style={{ display: "grid", gap: 12 }}>
          {dispatchModalMode === "auto" && (
            <div>
              <div style={{ fontWeight: 500, marginBottom: 6 }}>出库策略</div>
              <Radio.Group
                value={autoDispatchStrategy}
                disabled={dispatchBusy}
                onChange={(e) => {
                  setAutoDispatchStrategy(e.target.value as AutoDispatchStrategy);
                  setDispatchError("");
                  setDispatchShortages([]);
                }}
                style={{ display: "grid", gap: 8, width: "100%" }}
              >
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => { if (!dispatchBusy) { setAutoDispatchStrategy("ship_time"); setDispatchError(""); setDispatchShortages([]); } }}
                  onKeyDown={(e) => { if (!dispatchBusy && (e.key === "Enter" || e.key === " ")) { setAutoDispatchStrategy("ship_time"); setDispatchError(""); setDispatchShortages([]); } }}
                  style={{
                    border: `1px solid ${autoDispatchStrategy === "ship_time" ? "var(--brand-primary)" : "var(--border-hairline)"}`,
                    background: autoDispatchStrategy === "ship_time" ? "#eff6ff" : "transparent",
                    borderRadius: 6,
                    padding: "10px 12px",
                    cursor: dispatchBusy ? "not-allowed" : "pointer",
                  }}
                >
                  <Radio value="ship_time" style={{ fontWeight: 600 }}>
                    按系统发货时间先后顺序出库
                  </Radio>
                  <div style={{ color: "var(--text-muted)", fontSize: 12, marginTop: 4, paddingLeft: 24 }}>
                    按系统发货时间（精确到发货时间戳/发货日期，缺失时回退至下单日期）从早到晚依次出库；遇个别 SKU 库存不足或入库日晚于出库日时，自动跳过该缺货订单（保留待出库）并继续出完其余有货订单，完成后汇总缺货 SKU 清单，绝不产生负库存。
                  </div>
                </div>
                <div
                  role="button"
                  tabIndex={0}
                  onClick={() => { if (!dispatchBusy) { setAutoDispatchStrategy("random"); setDispatchError(""); setDispatchShortages([]); } }}
                  onKeyDown={(e) => { if (!dispatchBusy && (e.key === "Enter" || e.key === " ")) { setAutoDispatchStrategy("random"); setDispatchError(""); setDispatchShortages([]); } }}
                  style={{
                    border: `1px solid ${autoDispatchStrategy === "random" ? "var(--brand-primary)" : "var(--border-hairline)"}`,
                    background: autoDispatchStrategy === "random" ? "#eff6ff" : "transparent",
                    borderRadius: 6,
                    padding: "10px 12px",
                    cursor: dispatchBusy ? "not-allowed" : "pointer",
                  }}
                >
                  <Radio value="random" style={{ fontWeight: 600 }}>
                    随机出库
                  </Radio>
                  <div style={{ color: "var(--text-muted)", fontSize: 12, marginTop: 4, paddingLeft: 24 }}>
                    从当前主体待出库订单中随机抽取顺序执行 FIFO 出库；遇到库存不足或入库日期晚于出库日的订单将自动跳过并继续尝试后续随机订单，完成后汇总缺货 SKU 清单，绝不产生负库存。
                  </div>
                </div>
              </Radio.Group>
            </div>
          )}
          {dispatchModalMode === "auto" && autoDispatchStrategy === "random" && (
            <label>
              随机出库单数上限（选填）
              <InputNumber
                min={1}
                max={10000}
                precision={0}
                disabled={dispatchBusy}
                style={{ width: "100%", marginTop: 4 }}
                placeholder="留空表示不限制单数，尽量出完所有可出库待出库订单（如填写 50 表示本次最多成功出库 50 单）"
                value={randomMaxOrders}
                onChange={(v) => setRandomMaxOrders(normalizeRandomOrderLimit(typeof v === "number" ? v : null))}
              />
            </label>
          )}
          {dispatchModalMode === "auto" && (
            <Alert
              type="info"
              showIcon
              message={
                autoDispatchStrategy === "ship_time"
                  ? "未填写实际出库数量的明细将按销售数量扣减；早发货订单优先消耗库存，遇缺货或入库日晚于出库日的订单将保留「待出库」并自动跳过，其余有货订单继续出库并在完成后汇总缺货 SKU 清单。"
                  : "未填写实际出库数量的明细将按销售数量扣减；库存不足或入库日期晚于出库日的订单将保留「待出库」并自动跳过，完成后汇总缺货 SKU 清单。"
              }
            />
          )}
          {dispatchModalMode === "batch" && (
            <Alert
              type="info"
              showIcon
              message={`即将按订单日期从早到晚批量出库 ${dispatchTargetOrders.length} 单（合计销量 ${sum(dispatchTargetOrders.map(o => o.total_qty), 4)}）`}
              description={
                <div>
                  <div>
                    订单：{dispatchTargetOrders.slice(0, 5).map(o => o.order_no).join("、")}
                    {dispatchTargetOrders.length > 5 ? ` 等共 ${dispatchTargetOrders.length} 单` : ""}
                  </div>
                  <div style={{ marginTop: 4 }}>未填写实际出库数量的明细按销售数量扣减，库存不足时整批中止。</div>
                </div>
              }
            />
          )}
          <label>发货仓库<Select style={{ width: "100%", marginTop: 4 }} placeholder="选择发货仓库"
            disabled={dispatchBusy}
            value={dispatchWarehouse} onChange={setDispatchWarehouse}
            options={dispatchWarehouses.map(w => ({ value: w.id, label: w.name }))} /></label>
          <Alert
            type="info"
            showIcon
            message="出库日期自动取自导入表原时间（优先发货时间 → 实际销售日期 → 付款/下单时间），不使用今天日期"
            description={
              dispatchModalMode === "single" && dispatchDate
                ? `本单出库归属日期：${dispatchDate}（保障月度利润与无票收入报表期间准确）`
                : "销售统计按下单日期归属，库存和出库凭证按出库日期归属，跨月时两者可能不同。"
            }
          />
          <span>确认后扣减库存并按先进先出核算成本。</span>
        </div>
      </Modal>
      <Modal
        title={
          autoDispatchReport?.strategy === "random"
            ? "随机出库完成 · 缺货 SKU 汇总"
            : "按系统发货时间自动出库完成 · 缺货 SKU 汇总"
        }
        open={autoDispatchReport !== null}
        onCancel={() => setAutoDispatchReport(null)}
        footer={[
          <Button key="close" type="primary" onClick={() => setAutoDispatchReport(null)}>
            关闭
          </Button>,
        ]}
        width={700}
      >
        {autoDispatchReport && (
          <div style={{ display: "grid", gap: 12 }}>
            <Alert
              type="warning"
              showIcon
              message={formatAutoDispatchSummary({
                strategy: autoDispatchReport.strategy,
                dispatched: autoDispatchReport.dispatched,
                skipped: autoDispatchReport.skipped,
                skippedInsufficient: autoDispatchReport.skippedInsufficient,
                glSkippedClosed: autoDispatchReport.glSkippedClosed,
                stoppedEarly: autoDispatchReport.stoppedEarly,
                shortageSkuCount: autoDispatchReport.shortages.length,
              })}
              description="以下 SKU 因库存不足或部分入库批次晚于销售出库日导致相关订单被跳过（已保留为「待出库」状态，未产生负库存）。请在采购入库或库存盘点补齐库存后再次执行自动出库。"
            />
            <Table<SalesDispatchShortageSummaryDTO>
              size="small"
              rowKey="sku_code"
              dataSource={autoDispatchReport.shortages}
              pagination={autoDispatchReport.shortages.length > 8 ? { pageSize: 8, size: "small" } : false}
              scroll={{ x: "max-content" }}
              columns={[
                { title: "SKU 编码", dataIndex: "sku_code", render: (v: string) => <span className="mono" style={{ whiteSpace: "nowrap" }}>{v}</span> },
                { title: "商品名称", dataIndex: "item_name" },
                { title: "跳过单数", dataIndex: "skipped_order_count", align: "right", render: (v: number) => <span className="mono-num">{v}</span> },
                { title: "缺货订单需求", dataIndex: "needed_qty", align: "right", render: (v: string) => <span className="mono-num">{v}</span> },
                { title: "当前仓余量", dataIndex: "available_qty", align: "right", render: (v: string) => <span className="mono-num">{v}</span> },
                { title: "缺口数量", dataIndex: "short_qty", align: "right", render: (v: string) => <span className="mono-num wos-value-negative">{v}</span> },
                {
                  title: "原因",
                  dataIndex: "has_date_mismatch",
                  render: (mismatch: boolean) => (
                    <span className="pill pill-warning" style={{ whiteSpace: "nowrap" }}>
                      {mismatch ? "含晚于出库日批次" : "库存不足"}
                    </span>
                  ),
                },
              ]}
            />
          </div>
        )}
      </Modal>
      <Modal
        title={`冲销销售出库 · ${reverseTargetOrder?.order_no ?? ""}`}
        open={reverseTargetOrder !== null}
        onCancel={() => { if (!reverseBusy) setReverseTargetOrder(null); }}
        onOk={() => void confirmReverseDispatch()}
        okText="确认冲销出库"
        okButtonProps={{ danger: true }}
        cancelText="取消"
        confirmLoading={reverseBusy}
      >
        {reverseError && <Alert type="error" showIcon message={reverseError} style={{ marginBottom: 12 }} />}
        <div style={{ display: "grid", gap: 12 }}>
          <Alert
            type="warning"
            showIcon
            message="冲销出库将按原 FIFO 批次精准退回库存、写入红字冲销流水，并自动红冲关联的 5401/1405 销售成本结转凭证，订单恢复为「待出库」状态。"
            description={
              reverseTargetOrder?.dispatch
                ? `原出库单：${reverseTargetOrder.dispatch.dispatch_no}｜出库日期：${reverseTargetOrder.dispatch.dispatch_date}｜数量：${reverseTargetOrder.dispatch.total_qty}｜成本：¥${reverseTargetOrder.dispatch.total_cogs_cost}`
                : undefined
            }
          />
          <label>
            冲销原因（选填）
            <Input.TextArea
              rows={3}
              maxLength={300}
              style={{ marginTop: 4 }}
              placeholder="例如：错选发货仓库 / 客户退货取消发货 / 需重新调整出库顺序"
              value={reverseReason}
              onChange={(e) => setReverseReason(e.target.value)}
            />
          </label>
        </div>
      </Modal>
    </div>
  );
}
