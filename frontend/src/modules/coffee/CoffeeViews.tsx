import {
  CloudSyncOutlined,
  CoffeeOutlined,
  ContainerOutlined,
  PlusOutlined,
  ReloadOutlined,
  ShopOutlined,
} from "@ant-design/icons";
import { Modal, Alert, Button, Pagination, Select, Table, Tabs, Upload } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { l1Api, type EntityItem, type UomItem, type UserProfile } from "../../shared/api/l1";
import {
  coffeeApi,
  type CoffeeItemDTO,
  type PackagingBomDTO,
  type SalesOrderLedgerDTO,
  type WarehouseDTO,
} from "../../shared/api/coffee";
import { ConfigurableTable } from "../../shared/components/ConfigurableTable";

interface CoffeePageProps {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate?: (path: string) => void;
}

// ============================================================================
// 1. 货品档案 (/coffee/items)
// ============================================================================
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
  const [bomCount, setBomCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [archiveTab,setArchiveTab] = useState<"goods"|"consumable">(initialImport==="consumable"?"consumable":"goods");
  const [importOpen,setImportOpen] = useState(initialImport==="goods"||initialImport==="consumable");
  const [importFile,setImportFile] = useState<File|null>(null);
  const [importType,setImportType] = useState<"finished"|"gift"|"consumable">(initialImport==="consumable"?"consumable":"finished");
  const [importUom,setImportUom] = useState("pcs");
  const [preview,setPreview] = useState<Awaited<ReturnType<typeof coffeeApi.importItems>>|null>(null);
  const [importError,setImportError] = useState("");

  // Item form
  const [sku, setSku] = useState("");
  const [name, setName] = useState("");
  const [itemType, setItemType] = useState<"finished" | "gift" | "consumable">("finished");
  const [uomCode, setUomCode] = useState("pcs");
  const [pkgMode, setPkgMode] = useState<"bom" | "none">("bom");
  const [refCost, setRefCost] = useState("0");
  const [safetyQty, setSafetyQty] = useState("10");

  const loadAll = useCallback(async (targetEntityId?: number) => {
    try {
      const [ents, uList] = await Promise.all([
        l1Api.entities(),
        l1Api.uoms(),
      ]);
      setEntitiesLoaded(true);
      setUoms(uList);
      const resolvedEntityId = targetEntityId ?? entityId ?? ents[0]?.id;
      if (resolvedEntityId !== entityId) setEntityId(resolvedEntityId);
      if (!resolvedEntityId) {
        setItems([]);
        setBomCount(0);
        return;
      }
      const [its, bm] = await Promise.all([
        coffeeApi.items(resolvedEntityId),
        coffeeApi.boms(resolvedEntityId),
      ]);
      setItems(its);
      setBomCount(bm.length);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载咖啡基础资料失败");
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(()=>{if(uoms.length&&!uoms.some(u=>u.code===importUom))setImportUom(uoms[0].code);},[uoms,importUom]);
  const openImport = (kind:"goods"|"consumable") => {
    setArchiveTab(kind);setImportType(kind==="goods"?"finished":"consumable");setImportOpen(true);
    setImportFile(null);setPreview(null);setImportError("");
    setImportUom(uoms.find(u=>u.code==="pcs")?.code??uoms[0]?.code??"pcs");
  };
  const doImport = async (confirm:boolean) => {
    if (!entityId || !importFile || busy) return;
    setBusy(true);setImportError("");
    try {
      const result = await coffeeApi.importItems(importFile,entityId,importType,importUom,confirm);
      setPreview(result);
      if(confirm){onNotify("已导入 "+result.imported+" 条货品，重复 "+result.counts.duplicate+" 条");setImportOpen(false);await loadAll(entityId);}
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
      await coffeeApi.createItem({
        entity_id: entityId,
        sku_code: sku,
        name,
        item_type: itemType,
        uom_code: uomCode,
        packaging_mode: itemType === "finished" ? pkgMode : "none",
        latest_purchase_unit_cost: refCost,
        safety_stock_qty: safetyQty,
      });
      onNotify(`已新建${itemType === "finished" ? "咖啡成品" : itemType === "gift" ? "赠品" : "包材耗材"} ${sku}`);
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
            管理咖啡成品与包材耗材。仓库和耗材配方请分别到对应的档案页维护。
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => onNavigate?.("/coffee/recipes")}>
            预包装配方 ({bomCount})
          </button>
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
            <Tabs activeKey={archiveTab} onChange={v=>setArchiveTab(v==="consumable"?"consumable":"goods")} items={[
              {key:"goods",label:"货品 ("+items.filter(i=>i.item_type!=="consumable").length+")"},
              {key:"consumable",label:"耗材 ("+items.filter(i=>i.item_type==="consumable").length+")"}
            ]}/>
            <ConfigurableTable
              tableKey="coffee_items"
              rows={items.filter(i=>archiveTab==="consumable"?i.item_type==="consumable":i.item_type!=="consumable")}
              rowKey={(i) => i.id}
              emptyText="暂无货品或耗材"
              columns={[
                { key: "sku_code", label: "SKU 编码", render: (i) => <span className="mono cell-primary">{i.sku_code}</span> },
                { key: "barcode", label: "条形码", render: (i) => <span className="mono">{i.barcode || "—"}</span> },
                { key: "name", label: "名称", render: (i) => i.name },
                {
                  key: "item_type",
                  label: "类型",
                  render: (i) => (
                    <span className={`pill ${i.item_type === "finished" ? "pill-info" : i.item_type === "gift" ? "pill-warning" : "pill-success"}`}>
                      <span className="pill-dot" />
                      {i.item_type === "finished" ? "正品" : i.item_type === "gift" ? "赠品" : "耗材"}
                    </span>
                  ),
                },
                { key: "uom_code", label: "单位", render: (i) => <span className="mono">{i.uom_code}</span> },
                { key: "packaging_mode", label: "耗材扣减方式", render: (i) => i.packaging_mode === "bom" ? "按配方扣减" : i.packaging_mode === "none" ? "不扣减耗材" : i.packaging_mode },
                { key: "latest_cost", label: "最新采购单价 (6位)", align: "right", render: (i) => <span className="mono-num">{i.latest_purchase_unit_cost}</span> },
                { key: "safety_stock_qty", label: "安全库存", align: "right", render: (i) => <span className="mono-num">{i.safety_stock_qty}</span> },
                ...(currentUser.roles.includes("owner") ? [{key:"delete", label:"操作", locked:true,
                  render:(i:CoffeeItemDTO)=><Button type="link" danger size="small" disabled={busy} onClick={()=>removeItem(i)}>删除</Button>}] : []),
              ]}
            />
      </div>

      <Modal open={importOpen} title={importType==="consumable"?"导入耗材档案":"导入货品档案"} width={850} onCancel={()=>{if(!busy)setImportOpen(false);}} footer={[
        <Button key="preview" disabled={!importFile||busy||!entityId||!uoms.some(u=>u.code===importUom)} onClick={()=>void doImport(false)}>预览校验</Button>,
        <Button key="confirm" type="primary" loading={busy} disabled={!preview||!preview.counts.new||!!preview.counts.invalid||!!preview.counts.conflict} onClick={()=>void doImport(true)}>确认导入</Button>
      ]}>
        <Alert type="info" showIcon message={importType==="consumable"?"支持 XLSX / CSV，填写耗材名称及条形码或耗材编码。仅新增耗材，不改变库存或成本。":"支持 XLSX / CSV，填写条形码、货品名称；没有 SKU 列时以条形码作为 SKU。仅新增货品，不改变库存或成本。"} />
        <div style={{display:"flex",gap:8,margin:"12px 0"}}>{importType==="consumable"?<span style={{alignSelf:"center"}}>类型：耗材</span>:<Select<"finished"|"gift"|"consumable"> value={importType} disabled={busy} onChange={v=>{setImportType(v);setPreview(null);}} options={[{value:"finished",label:"正品"},{value:"gift",label:"赠品"}]}/> }
          <Select value={importUom} disabled={busy} onChange={v=>{setImportUom(v);setPreview(null);}} options={uoms.map(u=>({value:u.code,label:u.name}))}/></div>
        <Upload.Dragger disabled={busy} accept=".xlsx,.csv" showUploadList={false} beforeUpload={file=>{setImportFile(file);setPreview(null);setImportError("");return Upload.LIST_IGNORE;}}><p>{importFile?.name??(importType==="consumable"?"点击或拖入耗材档案":"点击或拖入货品档案")}</p></Upload.Dragger>
        {importError&&<Alert type="error" showIcon message={importError}/>}
        {preview&&<><p>新增 {preview.counts.new} · 重复 {preview.counts.duplicate} · 冲突 {preview.counts.conflict} · 无效 {preview.counts.invalid}</p>
          <Table size="small" rowKey="row" dataSource={preview.rows} pagination={{pageSize:15}} columns={[
            {title:"行号",dataIndex:"row"},{title:"条形码",dataIndex:"barcode"},{title:"货品名称",dataIndex:"name"},{title:"SKU",dataIndex:"sku"},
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
            <select className="wos-input" value={itemType} onChange={(e) => setItemType(e.target.value as "finished" | "gift" | "consumable")}>
              <option value="finished">正品</option>
              <option value="gift">赠品</option>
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
            <span>耗材扣减方式</span>
            <select className="wos-input" value={itemType === "finished" ? pkgMode : "none"} onChange={(e) => setPkgMode(e.target.value as "bom" | "none")} disabled={itemType !== "finished"}>
              <option value="bom">按预包装配方自动扣减</option>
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

export function CoffeeWarehouseArchivePage({ onNotify }: CoffeePageProps) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<WarehouseDTO["warehouse_type"]>("owned");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const entityId = entities.find((x) => x.is_active)?.id ?? entities[0]?.id;

  const loadEntities = useCallback(async () => {
    try { setEntities(await l1Api.entities()); }
    catch (err) { onNotify(err instanceof Error ? err.message : "加载经营主体失败"); }
  }, [onNotify]);
  useEffect(() => { void loadEntities(); }, [loadEntities]);
  useEffect(() => {
    if (entityId === undefined) return;
    let alive = true;
    void coffeeApi.warehouses(entityId).then((rows) => {
      if (alive) setWarehouses(rows);
    }).catch((err: unknown) => {
      if (alive) onNotify(err instanceof Error ? err.message : "加载仓库失败");
    });
    return () => { alive = false; };
  }, [entityId, onNotify]);

  const create = async (event: FormEvent) => {
    event.preventDefault();
    if (!entityId || busy || !code.trim() || !name.trim()) return;
    setBusy(true);
    try {
      const row = await coffeeApi.createWarehouse({
        entity_id: entityId, code: code.trim(), name: name.trim(), warehouse_type: kind,
        is_sellable: kind !== "factory", note: note.trim(),
      });
      setWarehouses((all) => [...all.filter((x) => x.id !== row.id), row]);
      onNotify("仓库已建立，可在采购入库时选择");
      setCode(""); setName(""); setNote("");
      setCreateOpen(false);
    } catch (err) { onNotify(err instanceof Error ? err.message : "新建仓库失败"); }
    finally { setBusy(false); }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row"><ContainerOutlined /><h1 className="wos-page-title">仓库档案</h1></div>
        </div>
        <div className="wos-header-actions">
          <button className="btn btn-primary" disabled={!entityId} onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 新建仓库
          </button>
        </div>
      </div>
      <div className="card">
        <ConfigurableTable tableKey="coffee_warehouses" rows={warehouses.filter((w) => w.entity_id === entityId)} rowKey={(w) => w.id}
          emptyText="暂无仓库"
          columns={[
            { key: "code", label: "仓库编码", render: (w) => <span className="mono cell-primary">{w.code}</span> },
            { key: "name", label: "仓库名称", render: (w) => w.name },
            { key: "warehouse_type", label: "类型", render: (w) => warehouseTypeNames[w.warehouse_type] },
            { key: "is_sellable", label: "可售口径", render: (w) => w.is_sellable ? "参与可售" : "非可售" },
            { key: "is_active", label: "状态", render: (w) => w.is_active ? "启用" : "停用" },
            { key: "note", label: "备注", render: (w) => w.note || "—" },
          ]} />
      </div>
      <Modal open={createOpen} title="新建仓库" footer={null} onCancel={() => !busy && setCreateOpen(false)} width={520}>
        <form onSubmit={(e) => void create(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <input className="wos-input" required aria-label="仓库编码" placeholder="仓库编码" value={code} onChange={(e) => setCode(e.target.value)} />
          <input className="wos-input" required aria-label="仓库名称" placeholder="仓库名称" value={name} onChange={(e) => setName(e.target.value)} />
          <select className="wos-input" aria-label="仓库类型" value={kind} onChange={(e) => setKind(e.target.value as WarehouseDTO["warehouse_type"])}>
            {Object.entries(warehouseTypeNames).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
          <input className="wos-input" aria-label="备注" placeholder="备注（选填）" value={note} onChange={(e) => setNote(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={!entityId || busy}><PlusOutlined /> 确认新建</button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

// ============================================================================
// 2. 预包装配方 (/coffee/recipes)
// ============================================================================
type RecipeSummaryRow = CoffeeItemDTO & { recipeCount: number; parts: string; bound: boolean };

export function CoffeePackagingRecipePage({ onNotify, onNavigate }: CoffeePageProps) {
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [boms, setBoms] = useState<PackagingBomDTO[]>([]);
  const [view, setView] = useState<"detail" | "byFinished">("byFinished");
  const [finishedFilter, setFinishedFilter] = useState<number | "all">("all");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);

  const [finId, setFinId] = useState("");
  const [conId, setConId] = useState("");
  const [bomQty, setBomQty] = useState("1");
  const [createOpen, setCreateOpen] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      if (entityId === undefined) {
        const ents = await l1Api.entities();
        const resolvedId = ents[0]?.id;
        if (resolvedId !== undefined) {
          setEntityId(resolvedId);
          return;
        }
        setItems([]);
        setBoms([]);
        return;
      }
      const [its, bm] = await Promise.all([
        coffeeApi.items(entityId),
        coffeeApi.boms(entityId),
      ]);
      setItems(its);
      setBoms(bm);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载预包装配方失败");
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const finishedItems = useMemo(() => items.filter((i) => i.item_type === "finished"), [items]);
  const consumableItems = useMemo(() => items.filter((i) => i.item_type === "consumable"), [items]);

  const bomByFinished = useMemo(() => {
    const map = new Map<number, PackagingBomDTO[]>();
    for (const b of boms) {
      const list = map.get(b.finished_item_id);
      if (list) list.push(b);
      else map.set(b.finished_item_id, [b]);
    }
    return map;
  }, [boms]);

  const summaryRows = useMemo<RecipeSummaryRow[]>(() => {
    const kw = search.trim().toLowerCase();
    return finishedItems
      .map((f) => {
        const list = bomByFinished.get(f.id) ?? [];
        return {
          ...f,
          recipeCount: list.length,
          parts: list.map((b) => `${b.consumable_name ?? b.consumable_sku_code ?? "-"} × ${b.qty_per_unit}`).join("、"),
          bound: list.length > 0,
        };
      })
      .filter((r) => (finishedFilter === "all" ? true : r.id === finishedFilter))
      .filter((r) => (kw ? `${r.sku_code} ${r.name} ${r.parts}`.toLowerCase().includes(kw) : true));
  }, [finishedItems, bomByFinished, finishedFilter, search]);

  const detailRows = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return boms
      .filter((b) => (finishedFilter === "all" ? true : b.finished_item_id === finishedFilter))
      .filter((b) =>
        kw
          ? `${b.finished_sku_code ?? ""} ${b.finished_name ?? ""} ${b.consumable_sku_code ?? ""} ${b.consumable_name ?? ""}`
              .toLowerCase()
              .includes(kw)
          : true,
      );
  }, [boms, finishedFilter, search]);

  const coveredCount = useMemo(
    () => finishedItems.filter((f) => f.packaging_mode === "bom" && (bomByFinished.get(f.id) ?? []).length > 0).length,
    [finishedItems, bomByFinished],
  );
  const pendingCount = useMemo(
    () => finishedItems.filter((f) => f.packaging_mode === "bom" && (bomByFinished.get(f.id) ?? []).length === 0).length,
    [finishedItems, bomByFinished],
  );
  const noneCount = useMemo(() => finishedItems.filter((f) => f.packaging_mode === "none").length, [finishedItems]);

  const handleCreateBom = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId) {
      onNotify("请先在「系统 → 客商与主体主数据」新增经营主体");
      return;
    }
    if (!finId || !conId) return;
    setBusy(true);
    try {
      await coffeeApi.createBom({
        entity_id: entityId,
        finished_item_id: Number(finId),
        consumable_item_id: Number(conId),
        qty_per_unit: bomQty,
      });
      onNotify("已保存预包装配方");
      setCreateOpen(false);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存配方失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ContainerOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">预包装配方</h1>
          </div>
          <p className="wos-page-subtitle">
            定义「一单位成品消耗多少包材耗材」，成品到货入库时按此配方自动扣减；包装模式为 mode=none 的成品不参与扣减。
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => onNavigate?.("/coffee/items")}>
            货品档案
          </button>
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 绑定配方
          </button>
        </div>
      </div>

      <div className="kpi-grid-3">
        <div className="card kpi-card">
          <div className="kpi-top"><span>配方条目</span></div>
          <div className="kpi-value">{boms.length}</div>
          <div className="kpi-foot">成品 × 耗材 的绑定关系</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>已配成品</span></div>
          <div className="kpi-value" style={{ color: "var(--emerald-text)" }}>{coveredCount}</div>
          <div className="kpi-foot">仅统计 BOM 模式且已绑耗材的成品</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>待配成品</span></div>
          <div className="kpi-value" style={{ color: pendingCount > 0 ? "var(--warning-text, #d46b08)" : undefined }}>{pendingCount}</div>
          <div className="kpi-foot">{noneCount > 0 ? `另有 ${noneCount} 个 mode=none 无需配方` : "BOM 模式下尚未绑定耗材"}</div>
        </div>
      </div>

      <div className="card">
        <div className="wos-toolbar" style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <div className="segmented-group">
            {[
              ["byFinished", `按成品 (${summaryRows.length})`],
              ["detail", `配方明细 (${detailRows.length})`],
            ].map(([k, lbl]) => (
              <button
                key={k}
                className={`segmented-btn ${view === k ? "active" : ""}`}
                onClick={() => setView(k as "detail" | "byFinished")}
              >
                {lbl}
              </button>
            ))}
          </div>
          <select
            className="wos-input"
            style={{ width: 260 }}
            value={finishedFilter}
            onChange={(e) => setFinishedFilter(e.target.value === "all" ? "all" : Number(e.target.value))}
          >
            <option value="all">全部成品</option>
            {finishedItems.map((f) => (
              <option key={f.id} value={f.id}>
                {f.sku_code} · {f.name}
                {(bomByFinished.get(f.id) ?? []).length === 0 ? "（未绑配方）" : ""}
              </option>
            ))}
          </select>
          <input
            className="wos-input"
            style={{ width: 240 }}
            placeholder="搜索 SKU / 名称 / 耗材"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        {view === "byFinished" ? (
          <ConfigurableTable
            tableKey="coffee_recipe_by_finished"
            rows={summaryRows}
            rowKey={(r) => r.id}
            emptyText="暂无符合筛选条件的成品"
            columns={[
              { key: "sku_code", label: "成品 SKU", render: (r) => <span className="mono cell-primary">{r.sku_code}</span> },
              { key: "name", label: "成品名称", render: (r) => r.name },
              { key: "packaging_mode", label: "包装模式", render: (r) => <span className="mono">{r.packaging_mode}</span> },
              { key: "recipe_count", label: "耗材种类", align: "right", render: (r) => <span className="mono-num">{r.recipeCount}</span> },
              {
                key: "parts",
                label: "单件耗材清单",
                render: (r) =>
                  r.parts ? (
                    r.parts
                  ) : (
                    <span style={{ color: "var(--text-muted)" }}>{r.packaging_mode === "none" ? "—" : "未绑定"}</span>
                  ),
              },
              {
                key: "status",
                label: "状态",
                render: (r) => {
                  if (r.packaging_mode === "none") {
                    return (
                      <span className="pill pill-neutral" title="包装模式为 mode=none，成品入库时不按配方扣减耗材">
                        <span className="pill-dot" />
                        mode=none 不扣减
                      </span>
                    );
                  }
                  return (
                    <span className={`pill ${r.bound ? "pill-success" : "pill-warning"}`}>
                      <span className="pill-dot" />
                      {r.bound ? "已配" : "待配"}
                    </span>
                  );
                },
              },
            ]}
          />
        ) : (
          <ConfigurableTable
            tableKey="coffee_boms"
            rows={detailRows}
            rowKey={(b) => b.id}
            emptyText="暂无预包装配方，先在上方绑定成品与耗材"
            columns={[
              { key: "finished", label: "成品 SKU", render: (b) => <span className="mono">{b.finished_sku_code} · {b.finished_name}</span> },
              { key: "consumable", label: "消耗耗材 SKU", render: (b) => <span className="mono">{b.consumable_sku_code} · {b.consumable_name}</span> },
              { key: "qty_per_unit", label: "单件耗用量", align: "right", render: (b) => <span className="mono-num">{b.qty_per_unit}</span> },
            ]}
          />
        )}
      </div>

      <Modal open={createOpen} title="绑定预包装配方" footer={null} onCancel={() => !busy && setCreateOpen(false)} width={560}>
        {consumableItems.length === 0 && (
          <div style={{ marginBottom: 10, color: "var(--text-muted)", fontSize: 12.5 }}>
            尚无包材耗材档案，请先到「货品档案」新增包材耗材再绑定配方。
          </div>
        )}
        <form onSubmit={(e) => void handleCreateBom(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <select className="wos-input" required value={finId} onChange={(e) => setFinId(e.target.value)}>
            <option value="">选择咖啡成品...</option>
            {finishedItems.map((i) => (
              <option key={i.id} value={i.id}>
                {i.sku_code} · {i.name}
                {i.packaging_mode === "none" ? "（mode=none 不扣减）" : ""}
              </option>
            ))}
          </select>
          <select className="wos-input" required value={conId} onChange={(e) => setConId(e.target.value)}>
            <option value="">选择消耗包材...</option>
            {consumableItems.map((i) => <option key={i.id} value={i.id}>{i.sku_code} · {i.name}</option>)}
          </select>
          <input className="wos-input" required placeholder="单件用量" value={bomQty} onChange={(e) => setBomQty(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={busy}><PlusOutlined /> 确认绑定</button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

const SALES_FIRST_PAGE_SIZE = 50;

export function CoffeeSalesPage({ onNotify, detailMode = false }: CoffeePageProps & { detailMode?: boolean }) {
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [orders, setOrders] = useState<SalesOrderLedgerDTO[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null);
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
  const [scopeReady, setScopeReady] = useState(false);
  const [loading, setLoading] = useState(true);
  const activeRequest = useRef<AbortController | null>(null);

  const loadAll = useCallback(async () => {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const { signal } = controller;
    setLoading(true);
    setScopeReady(false);
    setPage(1);
    setOrders([]);
    setSelectedOrderId(null);
    setExpandedLine(null);
    try {
      if (entityId === undefined) {
        const entities = await l1Api.entities();
        if (signal.aborted) return;
        if (entities[0]?.id !== undefined) {
          setEntityId(entities[0].id);
          return;
        }
        setScopeReady(true);
        return;
      }
      const firstPage = await coffeeApi.salesOrdersPage(entityId, statusFilter || undefined, 0, SALES_FIRST_PAGE_SIZE, signal);
      if (signal.aborted) return;
      setOrders(firstPage);
      if (firstPage.length === SALES_FIRST_PAGE_SIZE) {
        const all = await coffeeApi.salesOrders(entityId, statusFilter || undefined, { firstPage, signal });
        if (signal.aborted) return;
        setOrders(all);
      }
      setScopeReady(true);
    } catch (err) {
      if (!signal.aborted) onNotify(err instanceof Error ? err.message : "加载销售订单失败");
    } finally {
      if (!signal.aborted) setLoading(false);
    }
  }, [entityId, statusFilter, onNotify]);

  useEffect(() => {
    void loadAll();
    return () => activeRequest.current?.abort();
  }, [loadAll]);

  useEffect(() => {
    setPage(1);
  }, [search, dateFrom, dateTo, platform, shop, sortBy, detailMode]);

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

  const filteredOrders = orders.filter(order => {
    const date = order.actual_sales_date || order.order_date;
    const query = search.trim().toLowerCase();
    return (!query || order.order_no.toLowerCase().includes(query) || order.lines.some(line => `${line.sku_code} ${line.goods_name}`.toLowerCase().includes(query)))
      && (!dateFrom || date >= dateFrom) && (!dateTo || date <= dateTo)
      && (!platform || order.platform === platform) && (!shop || order.shop_name === shop)
      && (!statusFilter || order.dispatch_status === statusFilter);
  }).sort((a,b) => sortBy === "amount_desc" ? Number(b.total_sales_amount)-Number(a.total_sales_amount) : sortBy === "date_asc" ? a.order_date.localeCompare(b.order_date) : b.order_date.localeCompare(a.order_date));
  // Both views use the exact same filtered order set. SKU search matches orders,
  // then keeps all their lines so the detail and order totals can be reconciled.
  const hasScopeFilters = !!(search.trim() || dateFrom || dateTo || platform || shop || sortBy !== "date_desc");
  const displayOrders = scopeReady || !hasScopeFilters ? filteredOrders : [];
  const pageOrders = displayOrders.slice((page - 1) * SALES_FIRST_PAGE_SIZE, page * SALES_FIRST_PAGE_SIZE);
  const toLines = (rows: SalesOrderLedgerDTO[]) => rows.flatMap(order =>
    order.lines.map((line, index) => ({ order, line, first: index === 0 })),
  );
  const pageLines = detailMode ? toLines(pageOrders) : [];
  const lineCount = filteredOrders.reduce((n, o) => n + o.lines.length, 0);
  const sum = (values: string[], precision = 2) => values.reduce((n, v) => n + Number(v), 0).toFixed(precision);
  const summary = {
    qty: sum(filteredOrders.map(o => o.total_qty), 4),
    outbound: sum(filteredOrders.map(o => o.actual_outbound_qty), 4),
    lineAmount: sum(filteredOrders.flatMap(o => o.lines.map(l => l.line_amount))),
    orderAmount: sum(filteredOrders.map(o => o.total_sales_amount)),
    difference: sum(filteredOrders.map(o => o.amount_difference ?? "0")),
    cost: filteredOrders.every(o => o.fifo_cost_total !== null) ? sum(filteredOrders.map(o => o.fifo_cost_total ?? "0")) : null,
    profit: filteredOrders.every(o => o.gross_profit !== null) ? sum(filteredOrders.map(o => o.gross_profit ?? "0")) : null,
  };
  const exportOrders = () => {
    if (!scopeReady) return;
    const flatLines = detailMode ? toLines(filteredOrders) : [];
    const rows = detailMode
      ? [["订单编号","明细行号","统计销售日期","平台","店铺","订单状态","SKU","商品名称","销售数量","成交单价","明细成交金额","订单与明细差额（仅首行）","实际出库数量","出库单位成本","出库成本","商品毛利","毛利率","出库状态","来源批次"],
        ...flatLines.map(({order:o,line:l,first}) => [o.order_no,String(l.line_no),o.actual_sales_date||o.order_date,o.platform,o.shop_name,o.order_status,l.sku_code,l.goods_name,l.qty,l.unit_price,l.line_amount,first ? o.amount_difference??"" : "",l.actual_outbound_qty,l.fifo_unit_cost??"",l.fifo_cost_total??"",l.gross_profit??"",l.gross_margin===null?"":(Number(l.gross_margin)*100).toFixed(2)+"%",o.dispatch_status,String(o.import_batch_id??"")])]
      : [["订单编号","统计销售日期","平台","店铺","商品种类","销售数量","订单金额","订单与明细差额","出库数量","出库成本","订单毛利","出库状态"], ...filteredOrders.map(o=>[o.order_no,o.actual_sales_date||o.order_date,o.platform,o.shop_name,String(o.sku_count),o.total_qty,o.total_sales_amount,o.amount_difference??"",o.actual_outbound_qty,o.fifo_cost_total??"",o.gross_profit??"",o.dispatch_status])];
    const csv = rows.map(row=>row.map(value=>'"'+String(value).replace(/"/g,'""')+'"').join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\ufeff",csv],{type:"text/csv;charset=utf-8"}));
    const link = document.createElement("a"); link.href=url; link.download=detailMode?"销售单明细.csv":"销售单.csv"; link.click(); URL.revokeObjectURL(url);
  };
  const selectedOrder = filteredOrders.find((order) => order.id === selectedOrderId) ?? null;

  const renderStatus = (order: SalesOrderLedgerDTO) => {
    if (order.dispatch_status === "skipped_cancelled") return <span className="pill pill-neutral">已取消</span>;
    if (order.dispatch_status === "dispatched") return <span className="pill pill-success">出库完成</span>;
    if (order.dispatch_status === "error") return <span className="pill pill-warning">成本 / 出库异常</span>;
    if (order.dispatch_status === "partial") return <span className="pill pill-warning">部分出库</span>;
    return <span className="pill pill-warning">待出库</span>;
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ShopOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">{detailMode ? "销售单明细" : "销售单"}</h1>
          </div>
          <p className="wos-page-subtitle">{detailMode ? "同一份ERP销售单明细账的商品行，成本由系统FIFO计算；金额差异保留，不重复分摊。" : "按订单汇总；销量与实际出库量分别统计，缺少实际出库或成本时提示待核对。"}</p>
        </div>
        <div className="wos-header-actions">
          {!detailMode && <button className="btn" disabled={busy || entityId === undefined} onClick={() => void handleSync()}>
            <CloudSyncOutlined /> 同步ERP销售数据
          </button>}
          <button className="btn" onClick={() => void loadAll()}><ReloadOutlined /> 刷新</button>
          <button className="btn" disabled={!scopeReady} onClick={exportOrders}>导出</button>
        </div>
      </div>

      <div className="card">
        <div className="wos-toolbar">
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <strong>{detailMode ? "全部销售单明细" : "销售单总表"}</strong>
            <input className="wos-input" placeholder="订单号 / SKU / 商品" value={search} onChange={e=>setSearch(e.target.value)}/>
            <input className="wos-input" type="date" aria-label="开始日期" value={dateFrom} onChange={e=>setDateFrom(e.target.value)}/>
            <input className="wos-input" type="date" aria-label="结束日期" value={dateTo} onChange={e=>setDateTo(e.target.value)}/>
            <select className="wos-input" value={platform} onChange={e=>setPlatform(e.target.value)}><option value="">全部平台</option>{[...new Set(orders.map(o=>o.platform).filter(Boolean))].map(v=><option key={v}>{v}</option>)}</select>
            <select className="wos-input" value={shop} onChange={e=>setShop(e.target.value)}><option value="">全部店铺</option>{[...new Set(orders.map(o=>o.shop_name).filter(Boolean))].map(v=><option key={v}>{v}</option>)}</select>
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
        {!scopeReady ? <div role="status" style={{ padding: "8px 16px" }}>
          {loading ? (hasScopeFilters ? "正在读取完整数据以应用筛选…" : "首批订单先显示，正在读取完整汇总…") : "全量数据读取失败，请刷新后再查看汇总或导出。"}
        </div> : <div style={{ padding: "8px 16px", display: "flex", gap: 16, flexWrap: "wrap" }}>
          <span>销售单 {filteredOrders.length} 单 · 明细 {lineCount} 行</span>
          <span>销量 {summary.qty} · 实际出库 {summary.outbound}</span>
          <span>订单金额 ¥{summary.orderAmount} · 明细金额 ¥{summary.lineAmount} · 差额 ¥{summary.difference}</span>
          <span>出库成本 {summary.cost === null ? "待核对" : "¥" + summary.cost} · 订单毛利 {summary.profit === null ? "待核对" : "¥" + summary.profit}</span>
        </div>}
        {search.trim() && <div style={{padding:"0 16px 8px",color:"var(--text-muted)"}}>SKU / 商品搜索按匹配订单保留全部明细，两页统计口径一致。</div>}
        {detailMode ? (
          <ConfigurableTable
            tableKey="coffee_sales_all_lines"
            defaultPageSize={0}
            rows={pageLines}
            rowKey={({line}) => line.id}
            emptyText={loading ? "正在读取销售单明细…" : scopeReady ? "没有符合条件的销售单明细" : "读取失败，请刷新重试"}
            columns={[
              { key: "order_no", label: "ERP订单编号", render: ({order}) => <span className="mono cell-primary">{order.order_no}</span> },
              { key: "line_no", label: "明细行号", align: "right", render: ({line}) => line.line_no },
              { key: "sales_date", label: "统计销售日期", render: ({order}) => order.actual_sales_date || order.order_date },
              { key: "order_date", label: "订单日期", defaultVisible: false, render: ({order}) => order.order_date },
              { key: "platform", label: "平台", render: ({order}) => order.platform || "—" },
              { key: "shop_name", label: "店铺", render: ({order}) => order.shop_name || "—" },
              { key: "order_status", label: "订单状态", render: ({order}) => order.order_status || "—" },
              { key: "sku_code", label: "SKU", render: ({line}) => <span className="mono">{line.sku_code}</span> },
              { key: "goods_name", label: "商品名称", render: ({line}) => line.goods_name || "—" },
              { key: "qty", label: "销售数量", align: "right", render: ({line}) => line.qty },
              { key: "unit_price", label: "实际成交单价", align: "right", render: ({line}) => line.unit_price },
              { key: "line_amount", label: "明细成交金额", align: "right", render: ({line}) => line.line_amount },
              { key: "amount_difference", label: "订单与明细差额（仅首行）", align: "right", render: ({order,first}) => first ? order.amount_difference ?? "—" : "—" },
              { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: ({line}) => line.actual_outbound_qty },
              { key: "fifo_unit_cost", label: "出库单位成本", align: "right", render: ({line}) => line.fifo_unit_cost ?? "待核对" },
              { key: "fifo_cost_total", label: "出库成本", align: "right", render: ({line}) => line.fifo_cost_total ?? "待核对" },
              { key: "gross_profit", label: "商品毛利", align: "right", render: ({line}) => line.gross_profit ?? "待核对" },
              { key: "gross_margin", label: "毛利率", align: "right", render: ({line}) => line.gross_margin === null ? "—" : (Number(line.gross_margin)*100).toFixed(2)+"%" },
              { key: "dispatch_status", label: "订单出库状态", render: ({order}) => renderStatus(order) },
              { key: "import_batch_id", label: "来源批次", defaultVisible: false, render: ({order}) => order.import_batch_id ?? "—" },
            ]}
          />
        ) : <ConfigurableTable
          tableKey="coffee_sales_orders"
          defaultPageSize={0}
          rows={pageOrders}
          rowKey={(order) => order.id}
          emptyText={loading ? "正在读取销售单…" : scopeReady ? "没有符合条件的销售单" : "读取失败，请刷新重试"}
          onRowClick={(order) => {setSelectedOrderId(order.id);setExpandedLine(null)}}
          rowClassName={(order) => order.id === selectedOrderId ? "is-selected" : ""}
          columns={[
            { key: "order_no", label: "ERP订单编号", render: (order) => <span className="mono cell-primary">{order.order_no}</span> },
            { key: "order_date", label: "销售日期", render: (order) => <span className="mono">{order.order_date}</span> },
            { key: "actual_sales_date", label: "实际销售日期", render: (order) => <span className="mono">{order.actual_sales_date ?? "—"}</span> },
            { key: "platform", label: "平台 / 店铺", render: (order) => `${order.platform || "—"}${order.shop_name ? ` / ${order.shop_name}` : ""}` },
            { key: "sales_source", label: "销售来源", render: (order) => order.sales_source || "—" },
            { key: "total_qty", label: "销售总数量", align: "right", render: (order) => <span className="mono-num">{order.total_qty}</span> },
            { key: "sku_count", label: "SKU种类", align: "right", render: (order) => <span className="mono-num">{order.sku_count}</span> },
            { key: "total_sales_amount", label: "订单金额", align: "right", render: (order) => <span className="mono-num">{order.total_sales_amount}</span> },
            { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: (order) => <span className="mono-num">{Number(order.actual_outbound_qty) > 0 ? order.actual_outbound_qty : "—"}</span> },
            { key: "fifo_cost_total", label: "出库成本", align: "right", render: (order) => order.fifo_cost_total ?? "待核对" },
            { key: "amount_difference", label: "金额差异", align: "right", render: (order) => Number(order.amount_difference ?? 0) === 0 ? "—" : <span title="订单金额与商品明细合计的差额">{order.amount_difference}</span> },
            { key: "dispatch_status", label: "出库状态", render: renderStatus },
            { key: "gross_profit", label: "销售毛利", align: "right", render: (order) => order.gross_profit === null ? (order.dispatch_status === "partial" ? "待全部出库" : "待核对") : <span className="mono-num">{order.gross_profit}</span> },
            { key: "gross_margin", label: "毛利率", align: "right", render: (order) => order.gross_margin === null ? "—" : `${(Number(order.gross_margin) * 100).toFixed(2)}%` },
          ]}
        />}
        {displayOrders.length > SALES_FIRST_PAGE_SIZE &&
          <div style={{ display: "flex", justifyContent: "flex-end", padding: "8px 16px" }}>
            <Pagination current={page} pageSize={SALES_FIRST_PAGE_SIZE} total={displayOrders.length}
              showSizeChanger={false} showTotal={(total) => `共 ${total} 单`} size="small"
              onChange={(next) => { setPage(next); setSelectedOrderId(null); setExpandedLine(null); }} />
          </div>}
      </div>

      {!detailMode && <div className="card" style={{ marginTop: 16 }}>
        <div className="section-card-head"><div className="section-card-title">销售商品明细{selectedOrder ? ` · ${selectedOrder.order_no}` : ""}</div></div>
        {selectedOrder ? (
          <ConfigurableTable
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
              { key: "line_amount", label: "实际成交金额", align: "right", render: (line) => <span className="mono-num">{line.line_amount}</span> },
              { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: (line) => <span className="mono-num">{Number(line.actual_outbound_qty) > 0 ? line.actual_outbound_qty : "—"}</span> },
              { key: "fifo_unit_cost", label: "出库单位成本", align: "right", render: (line) => line.fifo_unit_cost ?? "待出库" },
              { key: "fifo_cost_total", label: "出库成本", align: "right", render: (line) => line.fifo_cost_total ?? "待出库" },
              { key: "gross_profit", label: "商品毛利", align: "right", render: (line) => line.gross_profit ?? (Number(line.actual_outbound_qty) > 0 && Number(line.actual_outbound_qty) < Number(line.qty) ? "待全部出库" : "待核对") },
              { key: "gross_margin", label: "毛利率", align: "right", render: (line) => line.gross_margin === null ? "—" : `${(Number(line.gross_margin) * 100).toFixed(2)}%` },
            ]}
          />
        ) : <div style={{ padding: 24, color: "var(--text-muted)" }}>选择上方订单查看SKU明细、实际出库数量及出库成本。</div>}
        {selectedOrder?.lines.filter(line=>line.id===expandedLine).map(line=><div key={line.id} style={{padding:"12px 16px"}}><strong>{line.sku_code} 出库及 库存批次</strong>{line.outbound_details?.length ? line.outbound_details.map(detail=><div key={detail.movement_no} style={{marginTop:8}}>{detail.date} · {detail.movement_no} · 出库 {detail.quantity}{detail.cost_error&&" · 成本异常"}{detail.batches.map(batch=><div key={batch.lot_id} style={{paddingLeft:16}}>批次 #{batch.lot_id} · 入库 {batch.receipt_date ?? "—"} · 数量 {batch.quantity} · 单位成本 {batch.unit_cost} · 成本 {batch.cost}</div>)}</div>) : <div>暂无可追溯出库批次</div>}</div>)}
      </div>}
    </div>
  );
}
