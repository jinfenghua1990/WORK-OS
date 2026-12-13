import {
  CheckCircleOutlined,
  CloudSyncOutlined,
  CoffeeOutlined,
  ContainerOutlined,
  PlusOutlined,
  ReloadOutlined,
  ShopOutlined,
  ShoppingCartOutlined,
} from "@ant-design/icons";
import { Modal } from "antd";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { l1Api, type EntityItem, type PartyItem, type UomItem, type UserProfile } from "../../shared/api/l1";
import {
  coffeeApi,
  type CoffeeItemDTO,
  type GoodsReceiptDTO,
  type InventoryLotDTO,
  type InventoryMovementDTO,
  type PackagingBomDTO,
  type PurchaseOrderDTO,
  type SalesOrderLedgerDTO,
  type StockSummaryRowDTO,
  type StocktakeDTO,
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
export function CoffeeItemArchivePage({ onNotify, onNavigate }: CoffeePageProps) {
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [uoms, setUoms] = useState<UomItem[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [bomCount, setBomCount] = useState(0);
  const [busy, setBusy] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);

  // Item form
  const [sku, setSku] = useState("");
  const [name, setName] = useState("");
  const [itemType, setItemType] = useState<"finished" | "gift" | "consumable">("finished");
  const [uomCode, setUomCode] = useState("pcs");
  const [pkgMode, setPkgMode] = useState<"bom" | "none">("bom");
  const [refCost, setRefCost] = useState("0");
  const [safetyQty, setSafetyQty] = useState("10");

  const loadAll = useCallback(async () => {
    try {
      const [ents, uList, its, bm] = await Promise.all([
        l1Api.entities(),
        l1Api.uoms(),
        coffeeApi.items(entityId),
        coffeeApi.boms(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setUoms(uList);
      setItems(its);
      setBomCount(bm.length);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载咖啡基础资料失败");
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateItem = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || busy) return;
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
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "新建货品失败");
    } finally {
      setBusy(false);
    }
  };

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
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 新增货品
          </button>
        </div>
      </div>

      <div className="card">
            <ConfigurableTable
              tableKey="coffee_items"
              rows={items}
              rowKey={(i) => i.id}
              emptyText="暂无货品或耗材"
              columns={[
                { key: "sku_code", label: "SKU 编码", render: (i) => <span className="mono cell-primary">{i.sku_code}</span> },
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
              ]}
            />
      </div>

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
  const [chosenEntity, setChosenEntity] = useState<number>();
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [kind, setKind] = useState<WarehouseDTO["warehouse_type"]>("owned");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [createOpen, setCreateOpen] = useState(false);
  const entityId = chosenEntity ?? entities.find((x) => x.is_active)?.id;

  const loadEntities = useCallback(async () => {
    try { setEntities(await l1Api.entities()); }
    catch (err) { onNotify(err instanceof Error ? err.message : "加载经营主体失败"); }
    finally { setLoading(false); }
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
          <select className="wos-input" aria-label="经营主体" value={entityId ?? ""} disabled={loading}
            onChange={(e) => setChosenEntity(Number(e.target.value))}>
            <option value="" disabled>{loading ? "加载主体…" : "请选择经营主体"}</option>
            {entities.filter((x) => x.is_active).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
          <button className="btn btn-primary" disabled={!entityId} onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 新建仓库
          </button>
        </div>
      </div>
      <div className="card">
        <ConfigurableTable tableKey="coffee_warehouses" rows={warehouses.filter((w) => w.entity_id === entityId)} rowKey={(w) => w.id}
          emptyText="该主体暂无仓库"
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
      const [ents, its, bm] = await Promise.all([
        l1Api.entities(),
        coffeeApi.items(entityId),
        coffeeApi.boms(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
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
    if (!entityId || !finId || !conId) return;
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

// ============================================================================
// 2. 采购正品 / 采购耗材 (/coffee/purchase/finished | /coffee/purchase/consumable)
// ============================================================================
const PO_STATUS_META: Record<string, { label: string; pill: string }> = {
  draft: { label: "草稿", pill: "pill-neutral" },
  confirmed: { label: "已确认", pill: "pill-info" },
  partial_received: { label: "部分入库", pill: "pill-warning" },
  received: { label: "已入库", pill: "pill-success" },
  cancelled: { label: "已取消", pill: "pill-neutral" },
};

export function CoffeeProcurementPage({
  onNotify,
  purchaseType = "finished",
}: CoffeePageProps & { purchaseType?: "finished" | "consumable" }) {
  const typeLabel = purchaseType === "finished" ? "正品" : "耗材";
  const pageTitle = purchaseType === "finished" ? "采购正品" : "采购耗材";
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [pos, setPos] = useState<PurchaseOrderDTO[]>([]);
  const [receipts, setReceipts] = useState<GoodsReceiptDTO[]>([]);
  const [busy, setBusy] = useState(false);

  // PO form
  const [supplierId, setSupplierId] = useState("");
  const [orderDate, setOrderDate] = useState(new Date().toISOString().slice(0, 10));
  const [poItemId, setPoItemId] = useState("");
  const [poQty, setPoQty] = useState("100");
  const [poPrice, setPoPrice] = useState("25.500000");

  // Receipt modal
  const [receivingPo, setReceivingPo] = useState<PurchaseOrderDTO | null>(null);
  const [recWhId, setRecWhId] = useState("");
  const [recQty, setRecQty] = useState<Record<number, string>>({});
  const [receiptRequestId, setReceiptRequestId] = useState("");
  const [confirmingReceipt, setConfirmingReceipt] = useState<GoodsReceiptDTO | null>(null);
  const [packagingWarehouseId, setPackagingWarehouseId] = useState("");
  const [recDate, setRecDate] = useState(new Date().toISOString().slice(0, 10));

  // Cost alloc modal
  const [allocPo, setAllocPo] = useState<PurchaseOrderDTO | null>(null);
  const [allocAmt, setAllocAmt] = useState("");

  // 台账筛选：单号/货品关键字、供应商、状态
  const [kw, setKw] = useState("");
  const [supplierFilter, setSupplierFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");

  // 按采购类型过滤：正品单 / 耗材单互不混显
  const visiblePos = useMemo(
    () => pos.filter((p) => p.lines.some((ln) => ln.item_type === purchaseType)),
    [pos, purchaseType],
  );
  const supplierOptions = useMemo(() => {
    const map = new Map<number, string>();
    visiblePos.forEach((p) => map.set(p.supplier_party_id, p.supplier_name ?? `#${p.supplier_party_id}`));
    return [...map.entries()];
  }, [visiblePos]);
  const filteredPos = useMemo(() => {
    const q = kw.trim().toLowerCase();
    return visiblePos.filter((p) => {
      if (supplierFilter && String(p.supplier_party_id) !== supplierFilter) return false;
      if (statusFilter && p.status !== statusFilter) return false;
      if (!q) return true;
      const hay = [p.po_no, p.supplier_name ?? "", ...p.lines.map((ln) => `${ln.sku_code ?? ""} ${ln.item_name ?? ""}`)]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
  }, [visiblePos, supplierFilter, statusFilter, kw]);
  const visibleReceipts = useMemo(
    () => receipts.filter((g) => filteredPos.some((p) => p.id === g.po_id)),
    [receipts, filteredPos],
  );

  const loadAll = useCallback(async () => {
    try {
      const [ents, ptys, its, whs, pList, grList] = await Promise.all([
        l1Api.entities(),
        l1Api.parties(),
        coffeeApi.items(entityId, purchaseType),
        coffeeApi.warehouses(entityId),
        coffeeApi.purchaseOrders(entityId),
        coffeeApi.goodsReceipts(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setParties(ptys);
      setItems(its);
      setWarehouses(whs);
      setPos(pList);
      setReceipts(grList);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载采购与到货数据失败");
    }
  }, [entityId, onNotify, purchaseType]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreatePo = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !supplierId || !poItemId) return;
    setBusy(true);
    try {
      await coffeeApi.createPurchaseOrder({
        entity_id: entityId,
        supplier_party_id: Number(supplierId),
        order_date: orderDate,
        currency_code: "CNY",
        lines: [{ item_id: Number(poItemId), qty_ordered: poQty, unit_price_excl_tax: poPrice, tax_rate: "0.130000" }],
      });
      onNotify("采购单已创建并更新货品采购成本口径");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建采购单失败");
    } finally {
      setBusy(false);
    }
  };

  const handleAllocateCost = async (e: FormEvent) => {
    e.preventDefault();
    if (!allocPo) return;
    setBusy(true);
    try {
      await coffeeApi.allocatePurchaseCost(allocPo.id, {
        cost_type: "freight",
        amount: allocAmt,
        allocation_method: "by_amount",
        note: "采购运费分摊资本化",
      });
      onNotify("附加运费已分摊至采购单行并重算 6 位有效单价");
      setAllocPo(null);
      setAllocAmt("");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "费用分摊失败");
    } finally {
      setBusy(false);
    }
  };

  const handleReceive = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !receivingPo || !recWhId) return;
    setBusy(true);
    try {
      const remLines = receivingPo.lines
        .filter((ln) => ln.item_type === purchaseType)
        .map((ln) => ({ po_line_id: ln.id, qty_received: (recQty[ln.id] ?? "").trim() }))
        .filter((ln) => ln.qty_received !== "" && Number(ln.qty_received) !== 0);
      if (remLines.length === 0) {
        onNotify("请填写本次实际到货数量");
        return;
      }
      await coffeeApi.createGoodsReceipt({
        entity_id: entityId,
        po_id: receivingPo.id,
        warehouse_id: Number(recWhId),
        receipt_date: recDate,
        request_id: receiptRequestId,
        note: `按采购单 ${receivingPo.po_no} 到货入库`,
        lines: remLines,
      });
      onNotify("到货已登记，确认前不会增加库存或扣减包材");
      setReceivingPo(null);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "到货入库失败");
    } finally {
      setBusy(false);
    }
  };

  const postReceipt = async () => {
    if (!confirmingReceipt || busy || (purchaseType === "finished" && !packagingWarehouseId)) return;
    setBusy(true);
    try {
      await coffeeApi.confirmGoodsReceipt(
        confirmingReceipt.id, purchaseType === "finished" ? Number(packagingWarehouseId) : undefined,
      );
      setConfirmingReceipt(null);
      onNotify("已确认入库，库存、包材和凭证已更新");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "确认入库失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ShoppingCartOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">{pageTitle}</h1>
          </div>
          <p className="wos-page-subtitle">
            {purchaseType === "finished"
              ? "正品/成品采购：运费关税分摊计入成本，到货入库按有效单价建立库存批次，并按 BOM 自动扣减包材耗材。"
              : "包材耗材采购：纸箱、袋、贴纸等单独建单，到货入库按有效单价建批次并计入耗材库存成本。"}
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">新建{typeLabel}采购单（确定采购成本单价）</div>
        </div>
        <div className="section-card-body">
          <form onSubmit={(e) => void handleCreatePo(e)} style={{ display: "grid", gridTemplateColumns: "180px 140px 1fr 110px 140px auto", gap: 8 }}>
            <select className="wos-input" style={{ minWidth: 0 }} required value={supplierId} onChange={(e) => setSupplierId(e.target.value)}>
              <option value="">选择供应商...</option>
              {parties.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <input className="wos-input" style={{ minWidth: 0 }} type="date" required value={orderDate} onChange={(e) => setOrderDate(e.target.value)} />
            <select className="wos-input" style={{ minWidth: 0 }} required value={poItemId} onChange={(e) => setPoItemId(e.target.value)}>
              <option value="">选择采购{typeLabel}...</option>
              {items.length === 0 && <option value="" disabled>暂无{typeLabel}档案，请先到「货品与包装配方」创建</option>}
              {items.map((it) => <option key={it.id} value={it.id}>{it.sku_code} · {it.name}</option>)}
            </select>
            <input className="wos-input" style={{ minWidth: 0 }} required placeholder="数量" value={poQty} onChange={(e) => setPoQty(e.target.value)} />
            <input className="wos-input" style={{ minWidth: 0 }} required placeholder="未税单价(6位)" value={poPrice} onChange={(e) => setPoPrice(e.target.value)} />
            <button type="submit" className="btn btn-primary" disabled={busy}><PlusOutlined /> 下达采购单</button>
          </form>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">
            采购订单台账 ({filteredPos.length}
            {filteredPos.length !== visiblePos.length ? ` / ${visiblePos.length}` : ""})
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, padding: "8px 14px", borderBottom: "1px solid var(--border-hairline)", flexWrap: "wrap", alignItems: "center" }}>
          <input
            className="wos-input"
            style={{ width: 220 }}
            placeholder="搜索采购单号 / 货品 SKU / 名称"
            value={kw}
            onChange={(e) => setKw(e.target.value)}
          />
          <select className="wos-input" style={{ width: 200 }} value={supplierFilter} onChange={(e) => setSupplierFilter(e.target.value)}>
            <option value="">全部供应商</option>
            {supplierOptions.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select>
          <select className="wos-input" style={{ width: 130 }} value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">全部状态</option>
            {Object.entries(PO_STATUS_META).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}
          </select>
          {(kw || supplierFilter || statusFilter) && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setKw("");
                setSupplierFilter("");
                setStatusFilter("");
              }}
            >
              清空筛选
            </button>
          )}
        </div>
        <ConfigurableTable
          tableKey="coffee_purchase_orders"
          rows={filteredPos}
          rowKey={(p) => p.id}
          emptyText="暂无采购订单"
          columns={[
            { key: "po_no", label: "采购单号", render: (p) => <span className="mono cell-primary">{p.po_no}</span> },
            { key: "order_date", label: "下单日期", render: (p) => <span className="mono">{p.order_date}</span> },
            { key: "supplier", label: "供应商", render: (p) => p.supplier_name ?? `#${p.supplier_party_id}` },
            {
              key: "lines",
              label: "采购明细与有效单价",
              render: (p) => (
                <div style={{ maxHeight: 88, overflowY: "auto", paddingRight: 4 }}>
                  {p.lines.map((ln) => (
                    <div key={ln.id} className="cell-sub" style={{ marginTop: 0 }}>
                      {ln.sku_code} · 订 {ln.qty_ordered} / 收 {ln.qty_received} ·{" "}
                      {Number(ln.effective_unit_cost) === 0 ? (
                        <span className="pill pill-warning">未定价</span>
                      ) : (
                        <>单价 <strong>{ln.effective_unit_cost}</strong></>
                      )}
                    </div>
                  ))}
                </div>
              ),
            },
            {
              key: "total_goods",
              label: "货款总额",
              align: "right",
              render: (p) =>
                Number(p.total_goods_amount) === 0 ? (
                  <span className="pill pill-warning">未定价</span>
                ) : (
                  <span className="mono-num">{p.total_goods_amount}</span>
                ),
            },
            { key: "total_extra", label: "分摊运费", align: "right", render: (p) => <span className="mono-num">{p.total_extra_cost}</span> },
            {
              key: "status",
              label: "状态",
              render: (p) => {
                const meta = PO_STATUS_META[p.status] ?? { label: p.status, pill: "pill-neutral" };
                return (
                  <span className={`pill ${meta.pill}`}>
                    <span className="pill-dot" />
                    {meta.label}
                  </span>
                );
              },
            },
            {
              key: "actions",
              label: "操作",
              align: "right",
              locked: true,
              render: (p) =>
                p.status === "received" ? (
                  <span style={{ color: "var(--text-muted)", fontSize: 12 }}>已入库</span>
                ) : (
                  <div style={{ display: "inline-flex", gap: 4 }}>
                    <button className="btn btn-sm" onClick={() => setAllocPo(p)}>分摊运费</button>
                    <button
                      className="btn btn-primary btn-sm"
                      onClick={() => {
                        setReceivingPo(p);
                        setRecQty({});
                        setReceiptRequestId(crypto.randomUUID());
                        setRecWhId(warehouses[0] ? String(warehouses[0].id) : "");
                      }}
                    >
                      登记到货
                    </button>
                  </div>
                ),
            },
          ]}
        />
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">到货入库单与凭证联查 ({visibleReceipts.length})</div>
        </div>
        <ConfigurableTable
          tableKey="coffee_goods_receipts"
          rows={visibleReceipts}
          rowKey={(g) => g.id}
          emptyText="暂无到货入库单"
          columns={[
            { key: "receipt_no", label: "入库单号", render: (g) => <span className="mono cell-primary">{g.receipt_no}</span> },
            { key: "receipt_date", label: "到货日期", render: (g) => <span className="mono">{g.receipt_date}</span> },
            { key: "po_no", label: "关联采购单", render: (g) => <span className="mono">{g.po_no}</span> },
            { key: "warehouse_name", label: "入库仓库", render: (g) => g.warehouse_name ?? String(g.warehouse_id) },
            { key: "packaging_warehouse", label: "耗材扣减仓", render: (g) => g.packaging_warehouse_name ?? "—" },
            { key: "status", label: "入库状态", render: (g) => g.status === "draft" ? "待确认" : g.status === "posted" ? "已入库" : g.status },
            {
              key: "receipt_action", label: "操作",
              render: (g) => g.status === "draft" ? (
                <button className="btn btn-primary btn-sm" type="button" disabled={busy} onClick={() => { setConfirmingReceipt(g); setPackagingWarehouseId(""); }}>核对并确认</button>
              ) : "—",
            },
            {
              key: "refs",
              label: "L2 凭证 / 应付子账",
              render: (g) => (
                <span className="mono">
                  {g.journal_entry_id ? `JE#${g.journal_entry_id}` : "—"}
                  {g.subledger_item_id ? ` / AP#${g.subledger_item_id}` : ""}
                  {g.packaging_journal_entry_id ? ` / PKG-JE#${g.packaging_journal_entry_id}` : ""}
                </span>
              ),
            },
          ]}
        />
      </div>

      {allocPo && (
        <div className="cmd-backdrop" onClick={() => setAllocPo(null)}>
          <div className="cmd-modal" style={{ width: 420 }} onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div className="cell-primary">分摊附加运费 · {allocPo.po_no}</div>
              <button className="btn btn-sm" onClick={() => setAllocPo(null)}>关闭</button>
            </div>
            <form onSubmit={(e) => void handleAllocateCost(e)}>
              <div className="drawer-body">
                <div className="kv-label">可资本化运费/关税金额 (CNY)</div>
                <input className="wos-input" style={{ width: "100%" }} required placeholder="如 200.00" value={allocAmt} onChange={(e) => setAllocAmt(e.target.value)} />
              </div>
              <div className="drawer-footer" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setAllocPo(null)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={busy}>确认分摊</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {receivingPo && (
        <div className="cmd-backdrop" onClick={() => setReceivingPo(null)}>
          <div className="cmd-modal" style={{ width: 440 }} onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div className="cell-primary">采购到货入库 · {receivingPo.po_no}</div>
              <button className="btn btn-sm" onClick={() => setReceivingPo(null)}>关闭</button>
            </div>
            <form onSubmit={(e) => void handleReceive(e)}>
              <div className="drawer-body" style={{ gap: 10 }}>
                <div>
                  <div className="kv-label" style={{ marginBottom: 4 }}>入库仓库</div>
                  <select className="wos-input" style={{ width: "100%" }} required value={recWhId} onChange={(e) => setRecWhId(e.target.value)}>
                    {warehouses.map((w) => <option key={w.id} value={w.id}>{w.code} · {w.name}</option>)}
                  </select>
                </div>
                <div>
                  <div className="kv-label" style={{ marginBottom: 4 }}>实际到货日期</div>
                  <input className="wos-input" style={{ width: "100%" }} type="date" required value={recDate} onChange={(e) => setRecDate(e.target.value)} />
                </div>
                {receivingPo.lines.filter((ln) => ln.item_type === purchaseType && Number(ln.qty_ordered) > Number(ln.qty_received)).map((ln) => (
                  <label key={ln.id}>
                    <div className="kv-label">{ln.sku_code} · {ln.item_name} · 待收 {Number(ln.qty_ordered) - Number(ln.qty_received)}</div>
                    <input className="wos-input" style={{ width: "100%" }} type="number" min="0" step="any"
                      placeholder="本次实际到货，未到货留空" value={recQty[ln.id] ?? ""}
                      onChange={(e) => { const qty = e.target.value; setRecQty((curr) => ({ ...curr, [ln.id]: qty })); }} />
                  </label>
                ))}
              </div>
              <div className="drawer-footer" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setReceivingPo(null)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={busy}>保存到货登记</button>
              </div>
            </form>
          </div>
        </div>
      )}
      {confirmingReceipt && (
        <div className="cmd-backdrop">
          <div className="cmd-modal" role="dialog" aria-modal="true" style={{ width: 440 }}>
            <div className="drawer-header"><div className="cell-primary">核对本次到货 · {confirmingReceipt.po_no}</div></div>
            <div className="drawer-body">
              <p>{confirmingReceipt.receipt_date} · {confirmingReceipt.warehouse_name}</p>
              {confirmingReceipt.lines.map((ln) => (
                <p key={ln.id}>{ln.sku_code} · {ln.item_name}：{ln.qty_received}</p>
              ))}
              {purchaseType === "finished" && (
                <label>
                  <div className="kv-label">耗材扣减仓（可与成品入库仓不同）</div>
                  <select className="wos-input" required value={packagingWarehouseId} onChange={(e) => setPackagingWarehouseId(e.target.value)}>
                    <option value="">请选择耗材实际所在仓库</option>
                    {warehouses.filter((w) => w.entity_id === confirmingReceipt.entity_id && w.is_active).map((w) => (
                      <option key={w.id} value={w.id}>{w.code} · {w.name}</option>
                    ))}
                  </select>
                  <p>使用配方的货品只从指定仓扣耗材；没有耗材配方且无需包材扣减的成品不扣。</p>
                </label>
              )}
              <p>确认后才更新库存和入库凭证。</p>
            </div>
            <div className="drawer-footer" style={{ justifyContent: "flex-end" }}>
              <button type="button" className="btn" disabled={busy} onClick={() => setConfirmingReceipt(null)}>返回</button>
              <button type="button" className="btn btn-primary" disabled={busy || (purchaseType === "finished" && !packagingWarehouseId)} onClick={() => void postReceipt()}>确认入库</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// ============================================================================
// 3. 正品/耗材库存、负库存出库 (-库存出库) 与盘点
//    (/coffee/inventory/finished | /coffee/inventory/consumable | /coffee/inventory)
// ============================================================================
export function CoffeeInventoryPage({
  onNotify,
  inventoryType,
}: CoffeePageProps & { inventoryType?: "finished" | "consumable" }) {
  const typeLabel = inventoryType === "finished" ? "正品" : inventoryType === "consumable" ? "耗材" : "";
  const pageTitle = inventoryType ? `${typeLabel}库存` : "库存批次、负库存出库与盘点";
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [summary, setSummary] = useState<StockSummaryRowDTO[]>([]);
  const [lots, setLots] = useState<InventoryLotDTO[]>([]);
  const [movements, setMovements] = useState<InventoryMovementDTO[]>([]);
  const [stocktakes, setStocktakes] = useState<StocktakeDTO[]>([]);
  const [tab, setTab] = useState<"summary" | "movements" | "lots" | "stocktakes">("summary");
  const [busy, setBusy] = useState(false);

  // Outbound form (supports negative stock!)
  const [outWhId, setOutWhId] = useState("");
  const [outItemId, setOutItemId] = useState("");
  const [outDate, setOutDate] = useState(new Date().toISOString().slice(0, 10));
  const [outQty, setOutQty] = useState("");
  const [allowNeg, setAllowNeg] = useState(true);
  const [outNote, setOutNote] = useState("");

  // Stocktake quick form
  const [stWhId, setStWhId] = useState("");
  const [stItemId, setStItemId] = useState("");
  const [stActual, setStActual] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [ents, whs, its, sum, lts, mvs, sts] = await Promise.all([
        l1Api.entities(),
        coffeeApi.warehouses(entityId),
        coffeeApi.items(entityId, inventoryType),
        coffeeApi.stockSummary(entityId),
        coffeeApi.lots(entityId),
        coffeeApi.movements(entityId),
        coffeeApi.stocktakes(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setWarehouses(whs);
      if (!outWhId && whs.length > 0) {
        setOutWhId(String(whs[0].id));
        setStWhId(String(whs[0].id));
      }
      setItems(its);
      if (!outItemId && its.length > 0) {
        setOutItemId(String(its[0].id));
        setStItemId(String(its[0].id));
      }
      setSummary(sum);
      setLots(lts);
      setMovements(mvs);
      setStocktakes(sts);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载库存数据失败");
    }
  }, [entityId, outWhId, outItemId, onNotify, inventoryType]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleOutbound = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !outWhId || !outItemId) return;
    setBusy(true);
    try {
      const mv = await coffeeApi.outbound({
        entity_id: entityId,
        warehouse_id: Number(outWhId),
        item_id: Number(outItemId),
        movement_date: outDate,
        qty: outQty,
        allow_negative: allowNeg,
        post_gl_cogs: true,
        note: outNote,
      });
      onNotify(
        mv.is_negative_stock
          ? `负库存出库完成 (${mv.movement_no})：缺口 ${mv.shortage_qty}，已按采购单成本暂估 ${mv.total_cost}`
          : `出库完成 (${mv.movement_no})：结转成本 ${mv.total_cost}`,
      );
      setOutQty("");
      setOutNote("");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "出库失败");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateStocktake = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !stWhId || !stItemId) return;
    setBusy(true);
    try {
      await coffeeApi.createStocktake({
        entity_id: entityId,
        warehouse_id: Number(stWhId),
        stocktake_date: outDate,
        lines: [{ item_id: Number(stItemId), actual_qty: stActual, reason: "日常仓库盘点" }],
      });
      onNotify("已生成盘点草稿，请核对差异后点击确认过账");
      setStActual("");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建盘点失败");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmStocktake = async (id: number) => {
    setBusy(true);
    try {
      await coffeeApi.confirmStocktake(id);
      onNotify("盘点确认完成，盈亏已同步库存并过账 L2 凭证");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "确认盘点失败");
    } finally {
      setBusy(false);
    }
  };

  // 按库存类型过滤：正品页只看正品，耗材页只看耗材
  const scopedSummary = useMemo(
    () => (inventoryType ? summary.filter((r) => r.item_type === inventoryType) : summary),
    [summary, inventoryType],
  );
  const scopedLots = useMemo(
    () => (inventoryType ? lots.filter((l) => l.item_type === inventoryType) : lots),
    [lots, inventoryType],
  );
  const scopedItemIds = useMemo(() => new Set(items.map((it) => it.id)), [items]);
  const scopedMovements = useMemo(
    () => (inventoryType ? movements.filter((m) => scopedItemIds.has(m.item_id)) : movements),
    [movements, scopedItemIds, inventoryType],
  );
  const scopedStocktakes = useMemo(
    () => (inventoryType ? stocktakes.filter((s) => s.lines.some((ln) => scopedItemIds.has(ln.item_id))) : stocktakes),
    [stocktakes, scopedItemIds, inventoryType],
  );

  const negCount = useMemo(() => scopedSummary.filter((s) => s.is_negative).length, [scopedSummary]);

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ContainerOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">{pageTitle}</h1>
          </div>
          <p className="wos-page-subtitle">
            {inventoryType
              ? `${typeLabel}库存：按仓库 × SKU 实时结存；成本来自采购单，支持负库存出库（-库存出库）与仓库盘点。`
              : "成本严格来自采购单；当前支持负库存出库（-库存出库），正库存优先按先进先出规则扣减，缺口按采购单最新单价暂估并标红提示。"}
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      <div className="kpi-grid-4">
        <div className="card kpi-card">
          <div className="kpi-top"><span>在库 SKU 行数</span></div>
          <div className="kpi-value">{scopedSummary.length}</div>
          <div className="kpi-foot">按仓库 × SKU 实时聚合</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>负库存待补货项</span></div>
          <div className="kpi-value" style={{ color: negCount > 0 ? "var(--rose-text)" : "var(--emerald-text)" }}>{negCount}</div>
          <div className="kpi-foot">允许先出库后补采购入库</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>库存成本批次</span></div>
          <div className="kpi-value">{scopedLots.length}</div>
          <div className="kpi-foot">6 位小数单价不可变批次</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>出入库流水</span></div>
          <div className="kpi-value">{scopedMovements.length}</div>
          <div className="kpi-foot">全部流水可追溯至 L2 凭证</div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">
            {inventoryType ? `${typeLabel}快速出库（支持负库存出库）` : "快速出库（支持负库存出库 / -库存出库）"}
          </div>
        </div>
        <div className="section-card-body">
          <form onSubmit={(e) => void handleOutbound(e)} style={{ display: "grid", gridTemplateColumns: "160px 1fr 140px 110px 150px 1fr auto", gap: 8, alignItems: "center" }}>
            <select className="wos-input" style={{ minWidth: 0 }} required value={outWhId} onChange={(e) => setOutWhId(e.target.value)}>
              {warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
            </select>
            <select className="wos-input" style={{ minWidth: 0 }} required value={outItemId} onChange={(e) => setOutItemId(e.target.value)}>
              {items.map((it) => <option key={it.id} value={it.id}>{it.sku_code} · {it.name}</option>)}
            </select>
            <input className="wos-input" style={{ minWidth: 0 }} type="date" required value={outDate} onChange={(e) => setOutDate(e.target.value)} />
            <input className="wos-input" style={{ minWidth: 0 }} required placeholder="出库数量" value={outQty} onChange={(e) => setOutQty(e.target.value)} />
            <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12.5 }}>
              <input type="checkbox" checked={allowNeg} onChange={(e) => setAllowNeg(e.target.checked)} />
              允许负库存出库
            </label>
            <input className="wos-input" style={{ minWidth: 0 }} placeholder="出库说明" value={outNote} onChange={(e) => setOutNote(e.target.value)} />
            <button type="submit" className="btn btn-primary" disabled={busy}>确认出库</button>
          </form>
        </div>
      </div>

      <div className="card">
        <div className="wos-toolbar">
          <div className="segmented-group">
            {[
              ["summary", `当前库存 (${scopedSummary.length})`],
              ["movements", `出入库流水 (${scopedMovements.length})`],
              ["lots", `库存批次 (${scopedLots.length})`],
              ["stocktakes", `仓库盘点 (${scopedStocktakes.length})`],
            ].map(([k, lbl]) => (
              <button
                key={k}
                className={`segmented-btn ${tab === k ? "active" : ""}`}
                onClick={() => setTab(k as "summary" | "movements" | "lots" | "stocktakes")}
              >
                {lbl}
              </button>
            ))}
          </div>
        </div>

        {tab === "summary" && (
          <ConfigurableTable
            tableKey="coffee_stock_summary"
            rows={scopedSummary}
            rowKey={(r) => `${r.warehouse_id}-${r.item_id}`}
            emptyText={`暂无${typeLabel}库存记录`}
            columns={[
              { key: "warehouse", label: "仓库", render: (r) => r.warehouse_name },
              { key: "sku", label: "SKU", render: (r) => <span className="mono cell-primary">{r.sku_code}</span> },
              { key: "name", label: "货品/耗材名称", render: (r) => r.item_name },
              { key: "uom", label: "单位", render: (r) => <span className="mono">{r.uom_code}</span> },
              {
                key: "on_hand",
                label: "当前结存数量",
                align: "right",
                render: (r) => (
                  <span className="mono-num" style={{ fontWeight: 700, color: r.is_negative ? "var(--rose-text)" : "var(--text-primary)" }}>
                    {r.on_hand_qty}
                  </span>
                ),
              },
              { key: "cost", label: "采购成本单价", align: "right", render: (r) => <span className="mono-num">{r.latest_purchase_unit_cost}</span> },
              {
                key: "alert",
                label: "库存状态",
                render: (r) =>
                  r.is_negative ? (
                    <span className="pill pill-danger"><span className="pill-dot" />负库存待补</span>
                  ) : r.below_safety ? (
                    <span className="pill pill-warning"><span className="pill-dot" />低于安全库存</span>
                  ) : (
                    <span className="pill pill-success"><span className="pill-dot" />正常</span>
                  ),
              },
            ]}
          />
        )}

        {tab === "movements" && (
          <ConfigurableTable
            tableKey="coffee_movements"
            rows={scopedMovements}
            rowKey={(m) => m.id}
            emptyText="暂无出入库流水"
            columns={[
              { key: "movement_no", label: "流水号", render: (m) => <span className="mono">{m.movement_no}</span> },
              { key: "movement_date", label: "日期", render: (m) => <span className="mono">{m.movement_date}</span> },
              { key: "warehouse", label: "仓库", render: (m) => m.warehouse_name ?? `#${m.warehouse_id}` },
              { key: "item", label: "SKU / 名称", render: (m) => `${m.sku_code ?? ""} · ${m.item_name ?? ""}` },
              { key: "type", label: "类型", render: (m) => <span className="mono">{m.movement_type}</span> },
              {
                key: "qty_delta",
                label: "数量变动",
                align: "right",
                render: (m) => (
                  <span className="mono-num" style={{ fontWeight: 600, color: Number(m.qty_delta) < 0 ? "var(--rose-text)" : "var(--emerald-text)" }}>
                    {m.qty_delta}
                  </span>
                ),
              },
              { key: "total_cost", label: "成本金额", align: "right", render: (m) => <span className="mono-num">{m.total_cost}</span> },
              {
                key: "neg",
                label: "负库存缺口",
                render: (m) =>
                  m.is_negative_stock ? (
                    <span className="pill pill-danger">缺口 {m.shortage_qty}</span>
                  ) : (
                    <span className="cell-sub" style={{ marginTop: 0 }}>—</span>
                  ),
              },
              { key: "note", label: "说明", render: (m) => m.note || "—" },
            ]}
          />
        )}

        {tab === "lots" && (
          <ConfigurableTable
            tableKey="coffee_lots"
            rows={scopedLots}
            rowKey={(l) => l.id}
            emptyText="暂无 库存批次"
            columns={[
              { key: "lot_no", label: "批次号", render: (l) => <span className="mono">{l.lot_no}</span> },
              { key: "receipt_date", label: "入库日期", render: (l) => <span className="mono">{l.receipt_date}</span> },
              { key: "warehouse", label: "仓库", render: (l) => l.warehouse_name ?? `#${l.warehouse_id}` },
              { key: "item", label: "SKU / 名称", render: (l) => `${l.sku_code ?? ""} · ${l.item_name ?? ""}` },
              { key: "unit_cost", label: "批次单价 (6位)", align: "right", render: (l) => <span className="mono-num">{l.unit_cost}</span> },
              { key: "original_qty", label: "原始数量", align: "right", render: (l) => <span className="mono-num">{l.original_qty}</span> },
              { key: "remaining_qty", label: "剩余可用", align: "right", render: (l) => <span className="mono-num" style={{ fontWeight: 600 }}>{l.remaining_qty}</span> },
            ]}
          />
        )}

        {tab === "stocktakes" && (
          <>
            <div className="section-card-body" style={{ borderBottom: "1px solid var(--border-hairline)" }}>
              <form onSubmit={(e) => void handleCreateStocktake(e)} style={{ display: "grid", gridTemplateColumns: "180px 1fr 140px auto", gap: 8 }}>
                <select className="wos-input" style={{ minWidth: 0 }} required value={stWhId} onChange={(e) => setStWhId(e.target.value)}>
                  {warehouses.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
                </select>
                <select className="wos-input" style={{ minWidth: 0 }} required value={stItemId} onChange={(e) => setStItemId(e.target.value)}>
                  {items.map((it) => <option key={it.id} value={it.id}>{it.sku_code} · {it.name}</option>)}
                </select>
                <input className="wos-input" style={{ minWidth: 0 }} required placeholder="实盘数量" value={stActual} onChange={(e) => setStActual(e.target.value)} />
                <button type="submit" className="btn btn-primary" disabled={busy}><PlusOutlined /> 生成盘点单</button>
              </form>
            </div>
            <ConfigurableTable
              tableKey="coffee_stocktakes"
              rows={scopedStocktakes}
              rowKey={(s) => s.id}
              emptyText="暂无盘点单"
              columns={[
                { key: "stocktake_no", label: "盘点单号", render: (s) => <span className="mono">{s.stocktake_no}</span> },
                { key: "date", label: "盘点日期", render: (s) => <span className="mono">{s.stocktake_date}</span> },
                { key: "warehouse", label: "仓库", render: (s) => s.warehouse_name ?? `#${s.warehouse_id}` },
                {
                  key: "lines",
                  label: "盘点差异",
                  render: (s) =>
                    s.lines.map((ln) => (
                      <div key={ln.id} className="cell-sub" style={{ marginTop: 0 }}>
                        {ln.sku_code}: 账 {ln.book_qty} / 实 {ln.actual_qty} / <strong>差 {ln.diff_qty}</strong>
                      </div>
                    )),
                },
                {
                  key: "status",
                  label: "状态",
                  render: (s) => (
                    <span className={`pill ${s.status === "confirmed" ? "pill-success" : "pill-warning"}`}>
                      {s.status === "confirmed" ? "已确认过账" : "草稿"}
                    </span>
                  ),
                },
                {
                  key: "actions",
                  label: "操作",
                  align: "right",
                  locked: true,
                  render: (s) =>
                    s.status === "draft" ? (
                      <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleConfirmStocktake(s.id)}>
                        <CheckCircleOutlined /> 确认过账
                      </button>
                    ) : (
                      <span className="mono">{s.journal_entry_id ? `JE#${s.journal_entry_id}` : "已确认"}</span>
                    ),
                },
              ]}
            />
          </>
        )}
      </div>
    </div>
  );
}

// ============================================================================
// 4. ERP 销售订单、实际出库、FIFO 成本与利润 (/coffee/sales)
// ============================================================================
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

  const loadAll = useCallback(async () => {
    try {
      const [entities, rows] = await Promise.all([
        l1Api.entities(),
        coffeeApi.salesOrders(entityId, statusFilter || undefined),
      ]);
      const activeEntityId = entityId ?? entities[0]?.id;
      if (entityId === undefined && activeEntityId !== undefined) setEntityId(activeEntityId);
      if (activeEntityId !== undefined && entityId === undefined) {
        setOrders(await coffeeApi.salesOrders(activeEntityId, statusFilter || undefined));
      } else {
        setOrders(rows);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载销售订单失败");
    }
  }, [entityId, statusFilter, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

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
  }).sort((a,b) => sortBy === "amount_desc" ? Number(b.total_paid_amount)-Number(a.total_paid_amount) : sortBy === "date_asc" ? a.order_date.localeCompare(b.order_date) : b.order_date.localeCompare(a.order_date));
  // Both views use the exact same filtered order set. SKU search matches orders,
  // then keeps all their lines so the detail and order totals can be reconciled.
  const flatLines = filteredOrders.flatMap(order =>
    order.lines.map((line, index) => ({ order, line, first: index === 0 })),
  );
  const sum = (values: string[], precision = 2) => values.reduce((n, v) => n + Number(v), 0).toFixed(precision);
  const summary = {
    qty: sum(filteredOrders.map(o => o.total_qty), 4),
    outbound: sum(filteredOrders.map(o => o.actual_outbound_qty), 4),
    lineAmount: sum(flatLines.map(r => r.line.line_amount)),
    paid: sum(filteredOrders.map(o => o.total_paid_amount)),
    difference: sum(filteredOrders.map(o => o.amount_difference ?? "0")),
    cost: filteredOrders.every(o => o.fifo_cost_total !== null) ? sum(filteredOrders.map(o => o.fifo_cost_total ?? "0")) : null,
    profit: filteredOrders.every(o => o.gross_profit !== null) ? sum(filteredOrders.map(o => o.gross_profit ?? "0")) : null,
  };
  const exportOrders = () => {
    const rows = detailMode
      ? [["订单编号","明细行号","统计销售日期","平台","店铺","订单状态","SKU","商品名称","销售数量","成交单价","明细成交金额","订单实付差额（仅首行）","实际出库数量","出库单位成本","出库成本","商品毛利","毛利率","出库状态","来源批次"],
        ...flatLines.map(({order:o,line:l,first}) => [o.order_no,String(l.line_no),o.actual_sales_date||o.order_date,o.platform,o.shop_name,o.order_status,l.sku_code,l.goods_name,l.qty,l.unit_price,l.line_amount,first ? o.amount_difference??"" : "",l.actual_outbound_qty,l.fifo_unit_cost??"",l.fifo_cost_total??"",l.gross_profit??"",l.gross_margin===null?"":(Number(l.gross_margin)*100).toFixed(2)+"%",o.dispatch_status,String(o.import_batch_id??"")])]
      : [["订单编号","统计销售日期","平台","店铺","商品种类","销售数量","明细销售金额","实际销售金额","金额差异","出库数量","出库成本","订单毛利","出库状态"], ...filteredOrders.map(o=>[o.order_no,o.actual_sales_date||o.order_date,o.platform,o.shop_name,String(o.sku_count),o.total_qty,o.total_sales_amount,o.total_paid_amount,o.amount_difference??"",o.actual_outbound_qty,o.fifo_cost_total??"",o.gross_profit??"",o.dispatch_status])];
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
          <button className="btn" onClick={exportOrders}>导出</button>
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
        <div style={{ padding: "8px 16px", display: "flex", gap: 16, flexWrap: "wrap" }}>
          <span>销售单 {filteredOrders.length} 单 · 明细 {flatLines.length} 行</span>
          <span>销量 {summary.qty} · 实际出库 {summary.outbound}</span>
          <span>明细金额 ¥{summary.lineAmount} · 实付 ¥{summary.paid} · 差额 ¥{summary.difference}</span>
          <span>出库成本 {summary.cost === null ? "待核对" : "¥" + summary.cost} · 订单毛利 {summary.profit === null ? "待核对" : "¥" + summary.profit}</span>
        </div>
        {search.trim() && <div style={{padding:"0 16px 8px",color:"var(--text-muted)"}}>SKU / 商品搜索按匹配订单保留全部明细，两页统计口径一致。</div>}
        {detailMode ? (
          <ConfigurableTable
            tableKey="coffee_sales_all_lines"
            rows={flatLines}
            rowKey={({line}) => line.id}
            emptyText="暂无销售单明细，请在销售单入口同步ERP数据"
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
              { key: "amount_difference", label: "订单实付差额（仅首行）", align: "right", render: ({order,first}) => first ? order.amount_difference ?? "—" : "—" },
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
          rows={filteredOrders}
          rowKey={(order) => order.id}
          emptyText="暂无ERP销售订单，请先导入销售订单数据"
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
            { key: "total_sales_amount", label: "销售总金额", align: "right", render: (order) => <span className="mono-num">{order.total_sales_amount}</span> },
            { key: "total_paid_amount", label: "实际销售金额", align: "right", render: (order) => <span className="mono-num">{order.total_paid_amount}</span> },
            { key: "actual_outbound_qty", label: "实际出库数量", align: "right", render: (order) => <span className="mono-num">{Number(order.actual_outbound_qty) > 0 ? order.actual_outbound_qty : "—"}</span> },
            { key: "fifo_cost_total", label: "出库成本", align: "right", render: (order) => order.fifo_cost_total ?? "待核对" },
            { key: "amount_difference", label: "金额差异", align: "right", render: (order) => Number(order.amount_difference ?? 0) === 0 ? "—" : <span title="订单实付与商品明细合计的差额">{order.amount_difference}</span> },
            { key: "dispatch_status", label: "出库状态", render: renderStatus },
            { key: "gross_profit", label: "销售毛利", align: "right", render: (order) => order.gross_profit === null ? (order.dispatch_status === "partial" ? "待全部出库" : "待核对") : <span className="mono-num">{order.gross_profit}</span> },
            { key: "gross_margin", label: "毛利率", align: "right", render: (order) => order.gross_margin === null ? "—" : `${(Number(order.gross_margin) * 100).toFixed(2)}%` },
          ]}
        />}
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
