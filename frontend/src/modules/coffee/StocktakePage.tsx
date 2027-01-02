import { Alert, Button, Input, Modal, Popconfirm, Select, Space, Table, Tag, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { DeleteOutlined, PlusOutlined, ReloadOutlined } from "@ant-design/icons";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  coffeeApi,
  type CoffeeItemDTO,
  type StockSummaryRowDTO,
  type StocktakeDTO,
  type WarehouseDTO,
} from "../../shared/api/coffee";
import { l1Api, type EntityItem, type UserProfile } from "../../shared/api/l1";
import { downloadCsv } from "../../shared/utils/csv";
import { useLockedTableHeight } from "../../shared/hooks/useLockedTableHeight";
import {
  buildStocktakePayload,
  filterStocktakes,
  formatMoney,
  formatQty,
  formatSignedQty,
  parseStocktakeQuery,
  previewDiff,
  stocktakeConfirmNotice,
  summarizeStocktake,
  todayDate,
  validateQty,
  validateDraftLines,
  type DraftStocktakeLine,
  type StocktakeLineLike,
} from "./stocktakeUtils";

const writeRoles = ["owner", "finance_approver", "finance_clerk", "ops_clerk"];

const statusMeta: Record<string, { text: string; color: string }> = {
  draft: { text: "草稿", color: "default" },
  confirmed: { text: "已确认", color: "green" },
};

const itemTypeText: Record<string, string> = { finished: "正品", consumable: "耗材" };

export function StocktakePage({
  currentUser,
  onNotify,
}: {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
}) {
  const canWrite = currentUser.roles.some((role) => writeRoles.includes(role));
  const location = useLocation();
  const query = useMemo(() => parseStocktakeQuery(location.search), [location.search]);
  const { wrapRef, tableWrapRef, modH, tableBodyH } = useLockedTableHeight();

  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [warehouses, setWarehouses] = useState<WarehouseDTO[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [stockSummary, setStockSummary] = useState<StockSummaryRowDTO[]>([]);
  const [asOfStockSummary, setAsOfStockSummary] = useState<StockSummaryRowDTO[] | null>(null);
  const [catalogLoadedFor, setCatalogLoadedFor] = useState<number>();
  const [uomNames, setUomNames] = useState<Record<string, string>>({});
  const [uomDecimals, setUomDecimals] = useState<Record<string, number>>({});

  const [stocktakes, setStocktakes] = useState<StocktakeDTO[]>([]);
  const [loading, setLoading] = useState(true);
  const [statusFilter, setStatusFilter] = useState("all");
  const [keyword, setKeyword] = useState("");
  const [expandedRowKeys, setExpandedRowKeys] = useState<number[]>([]);
  const [highlightId, setHighlightId] = useState<number | null>(null);

  const [createOpen, setCreateOpen] = useState(false);
  const [createWh, setCreateWh] = useState<number>();
  const [createDate, setCreateDate] = useState(todayDate());
  const [createNote, setCreateNote] = useState("");
  const [draftLines, setDraftLines] = useState<DraftStocktakeLine[]>([]);
  const [itemTypeFilter, setItemTypeFilter] = useState<"all" | "finished" | "consumable">("all");
  const [creating, setCreating] = useState(false);
  const lineKeyRef = useRef(0);
  const queryAppliedRef = useRef(false);

  const [confirmTarget, setConfirmTarget] = useState<StocktakeDTO | null>(null);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    queryAppliedRef.current = false;
  }, [location.search]);

  useEffect(() => {
    l1Api.entities()
      .then((list) => {
        setEntities(list);
        if (list.length > 0) {
          const preferred = query.entityId && list.some((e) => e.id === query.entityId) ? query.entityId : list[0].id;
          setEntityId((prev) => prev ?? preferred);
        } else {
          setLoading(false);
        }
      })
      .catch((e) => {
        setLoading(false);
        onNotify(e instanceof Error ? e.message : "加载经营主体失败");
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [onNotify]);

  useEffect(() => {
    l1Api.uoms()
      .then((list) => {
        setUomNames(Object.fromEntries(list.map((u) => [u.code.toLowerCase(), u.name])));
        setUomDecimals(Object.fromEntries(list.map((u) => [u.code.toLowerCase(), u.decimal_places])));
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!entityId) return;
    let cancelled = false;
    Promise.all([coffeeApi.warehouses(entityId), coffeeApi.items(entityId), coffeeApi.stockSummary(entityId)])
      .then(([whs, its, summary]) => {
        if (cancelled) return;
        setWarehouses(whs);
        setItems(its);
        setStockSummary(summary);
        setCatalogLoadedFor(entityId);
      })
      .catch((e) => {
        if (!cancelled) onNotify(e instanceof Error ? e.message : "加载仓库与货品失败");
      });
    return () => {
      cancelled = true;
    };
  }, [entityId, onNotify]);

  const loadStocktakes = useCallback(async () => {
    if (!entityId) return;
    setLoading(true);
    try {
      const list = await coffeeApi.stocktakes(entityId);
      setStocktakes(list);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "加载盘点单失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadStocktakes();
  }, [loadStocktakes]);

  const liveStockByWarehouseItem = useMemo(() => {
    const map = new Map<string, StockSummaryRowDTO>();
    for (const row of stockSummary) map.set(`${row.warehouse_id}:${row.item_id}`, row);
    return map;
  }, [stockSummary]);

  const effectiveStockSummary = asOfStockSummary ?? stockSummary;

  const stockByWarehouseItem = useMemo(() => {
    const map = new Map<string, StockSummaryRowDTO>();
    for (const row of effectiveStockSummary) map.set(`${row.warehouse_id}:${row.item_id}`, row);
    return map;
  }, [effectiveStockSummary]);

  const referenceQty = useCallback(
    (warehouseId: number | undefined, itemId: number) =>
      warehouseId ? stockByWarehouseItem.get(`${warehouseId}:${itemId}`)?.on_hand_qty ?? "0" : "0",
    [stockByWarehouseItem],
  );

  useEffect(() => {
    if (!createOpen || !entityId) {
      setAsOfStockSummary(null);
      return;
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(createDate)) return;
    let cancelled = false;
    coffeeApi
      .stockSummary(entityId, createDate)
      .then((rows) => {
        if (!cancelled) setAsOfStockSummary(rows);
      })
      .catch((e) => {
        if (!cancelled) onNotify(e instanceof Error ? e.message : "加载盘点日账面结存失败");
      });
    return () => {
      cancelled = true;
    };
  }, [createOpen, entityId, createDate, onNotify]);

  useEffect(() => {
    if (!createOpen) return;
    setDraftLines((prev) =>
      prev.length === 0
        ? prev
        : prev.map((line) => ({ ...line, reference_qty: referenceQty(createWh, line.item_id) })),
    );
  }, [createOpen, createWh, referenceQty]);

  const hasHistoricalDivergence = useMemo(() => {
    if (!createOpen || !createWh || createDate >= todayDate()) return false;
    return draftLines.some((line) => {
      const asOfQty = Number(stockByWarehouseItem.get(`${createWh}:${line.item_id}`)?.on_hand_qty ?? 0);
      const liveQty = Number(liveStockByWarehouseItem.get(`${createWh}:${line.item_id}`)?.on_hand_qty ?? 0);
      return asOfQty !== liveQty;
    });
  }, [createOpen, createWh, createDate, draftLines, stockByWarehouseItem, liveStockByWarehouseItem]);

  const decimalsByItemId = useMemo(() => {
    const map: Record<number, number> = {};
    for (const item of items) map[item.id] = uomDecimals[(item.uom_code || "").toLowerCase()] ?? 0;
    return map;
  }, [items, uomDecimals]);

  const unitName = useCallback(
    (code: string) => uomNames[(code || "").toLowerCase()] ?? code,
    [uomNames],
  );

  const summaryById = useMemo(
    () => new Map(stocktakes.map((st) => [st.id, summarizeStocktake(st.lines)])),
    [stocktakes],
  );

  const visibleStocktakes = useMemo(
    () => filterStocktakes(stocktakes, { entityId, status: statusFilter, keyword }),
    [stocktakes, entityId, statusFilter, keyword],
  );

  const changeEntity = (nextId: number) => {
    setEntityId(nextId);
    setExpandedRowKeys([]);
    setHighlightId(null);
    setCreateWh(undefined);
    setDraftLines([]);
  };

  const changeCreateWarehouse = (whId?: number) => {
    setCreateWh(whId);
    setDraftLines((prev) =>
      prev.map((line) => ({ ...line, reference_qty: referenceQty(whId, line.item_id) })),
    );
  };

  const makeDraftLine = (item: CoffeeItemDTO, actualQty = "", reason = ""): DraftStocktakeLine => ({
    key: `${item.id}-${++lineKeyRef.current}`,
    item_id: item.id,
    sku_code: item.sku_code,
    item_name: item.name,
    item_type: item.item_type,
    uom_code: item.uom_code,
    reference_qty: referenceQty(createWh, item.id),
    actual_qty: actualQty,
    reason,
  });

  const appendDraftItems = (candidates: Array<{ item: CoffeeItemDTO; actual_qty?: string; reason?: string }>) => {
    const existing = new Set(draftLines.map((l) => l.item_id));
    const additions: DraftStocktakeLine[] = [];
    for (const candidate of candidates) {
      if (existing.has(candidate.item.id)) continue;
      existing.add(candidate.item.id);
      additions.push(makeDraftLine(candidate.item, candidate.actual_qty ?? "", candidate.reason ?? ""));
    }
    if (additions.length) setDraftLines((prev) => [...prev, ...additions]);
    return additions.length;
  };

  const addSingleItem = (item: CoffeeItemDTO) => {
    if (draftLines.some((l) => l.item_id === item.id)) {
      onNotify(`货品 ${item.sku_code} 已在盘点明细中`);
      return;
    }
    appendDraftItems([{ item }]);
  };

  const importWarehouseStock = () => {
    if (!createWh) {
      onNotify("请先选择盘点仓库");
      return;
    }
    const itemById = new Map(items.map((item) => [item.id, item]));
    const candidates: Array<{ item: CoffeeItemDTO; actual_qty: string; reason: string }> = [];
    for (const row of effectiveStockSummary) {
      if (row.warehouse_id !== createWh) continue;
      if (Number(row.on_hand_qty) === 0) continue;
      if (itemTypeFilter !== "all" && row.item_type !== itemTypeFilter) continue;
      const item = itemById.get(row.item_id);
      if (!item || !item.is_active) continue;
      candidates.push({ item, actual_qty: formatQty(row.on_hand_qty), reason: "" });
    }
    if (!candidates.length) {
      onNotify("该仓库没有可导入的有结存 SKU");
      return;
    }
    const existing = new Set(draftLines.map((l) => l.item_id));
    const newCount = candidates.filter((c) => !existing.has(c.item.id)).length;
    if (newCount === 0) {
      onNotify("本仓有结存 SKU 已全部在盘点明细中");
      return;
    }
    appendDraftItems(candidates);
    onNotify(`已导入 ${newCount} 个有结存 SKU，请核对实盘数量`);
  };

  // URL query 预填：?warehouse_id=1&sku=2020240528006
  useEffect(() => {
    if (queryAppliedRef.current) return;
    if (!entityId || catalogLoadedFor !== entityId) return;
    queryAppliedRef.current = true;
    if (!query.warehouseId && !query.sku) return;
    if (!canWrite) {
      onNotify("当前账号无盘点写权限，无法新建盘点单");
      return;
    }
    const wh = query.warehouseId
      ? warehouses.find((w) => w.id === query.warehouseId && w.is_active)
      : undefined;
    if (query.itemType) setItemTypeFilter(query.itemType);
    setCreateDate(todayDate());
    setCreateNote("");
    setCreateWh(wh?.id);
    setDraftLines([]);
    setCreateOpen(true);
    if (query.sku) {
      const normalized = query.sku.toLowerCase();
      const matched =
        items.find((i) => i.is_active && i.sku_code.toLowerCase() === normalized) ??
        items.find((i) => i.is_active && i.sku_code.toLowerCase().includes(normalized));
      if (matched) {
        const ref = referenceQty(wh?.id, matched.id);
        setDraftLines([
          {
            key: `${matched.id}-${++lineKeyRef.current}`,
            item_id: matched.id,
            sku_code: matched.sku_code,
            item_name: matched.name,
            item_type: matched.item_type,
            uom_code: matched.uom_code,
            reference_qty: ref,
            actual_qty: "",
            reason: "",
          },
        ]);
      } else {
        onNotify(`未找到 SKU ${query.sku}，请手工搜索添加`);
      }
    }
  }, [
    entityId,
    catalogLoadedFor,
    query,
    canWrite,
    warehouses,
    items,
    referenceQty,
    onNotify,
  ]);

  const openCreateModal = () => {
    setCreateWh(warehouses.find((w) => w.is_active)?.id);
    setCreateDate(todayDate());
    setCreateNote("");
    setDraftLines([]);
    setItemTypeFilter("all");
    setCreateOpen(true);
  };

  const updateDraftLine = (key: string, patch: Partial<DraftStocktakeLine>) => {
    setDraftLines((prev) => prev.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  };

  const removeDraftLine = (key: string) => {
    setDraftLines((prev) => prev.filter((line) => line.key !== key));
  };

  const submitCreate = async () => {
    let payload;
    try {
      payload = buildStocktakePayload({
        entityId,
        warehouseId: createWh,
        stocktakeDate: createDate,
        note: createNote,
        lines: draftLines,
        decimalsByItemId,
      });
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "请检查盘点明细");
      return;
    }
    setCreating(true);
    try {
      const created = await coffeeApi.createStocktake(payload);
      onNotify(`盘点单 ${created.stocktake_no} 已保存为草稿，请核对后确认过账`);
      setCreateOpen(false);
      await loadStocktakes();
      setExpandedRowKeys([created.id]);
      setHighlightId(created.id);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "创建盘点单失败");
    } finally {
      setCreating(false);
    }
  };

  const submitConfirm = async () => {
    if (!confirmTarget) return;
    setConfirming(true);
    try {
      const updated = await coffeeApi.confirmStocktake(confirmTarget.id);
      onNotify(
        `盘点单 ${updated.stocktake_no} 已确认过账${updated.journal_entry_id ? `，已生成凭证 #${updated.journal_entry_id}` : ""}`,
      );
      setConfirmTarget(null);
      await loadStocktakes();
      setHighlightId(updated.id);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "确认过账失败");
    } finally {
      setConfirming(false);
    }
  };

  const toggleExpand = (id: number) => {
    setExpandedRowKeys((prev) => (prev.includes(id) ? prev.filter((k) => k !== id) : [...prev, id]));
  };

  const warehouseName = useCallback(
    (st: StocktakeDTO) => st.warehouse_name ?? warehouses.find((w) => w.id === st.warehouse_id)?.name ?? `仓库 #${st.warehouse_id}`,
    [warehouses],
  );

  const renderDiff = (value: string) => {
    const num = Number(value) || 0;
    const color = num > 0 ? "#389e0d" : num < 0 ? "#cf1322" : "#667085";
    return (
      <span style={{ color, fontWeight: num === 0 ? 400 : 600, fontVariantNumeric: "tabular-nums" }}>
        {formatSignedQty(value)}
      </span>
    );
  };

  const renderDiffCost = (diffQty: string, value: string) => {
    if ((Number(diffQty) || 0) > 0) {
      return <span style={{ whiteSpace: "nowrap", color: "#667085" }}>¥0.00（仅调数量）</span>;
    }
    const num = Number(value) || 0;
    return (
      <span style={{ whiteSpace: "nowrap", color: num > 0 ? "#389e0d" : num < 0 ? "#cf1322" : undefined }}>
        {formatMoney(value)}
      </span>
    );
  };

  const lineColumns: ColumnsType<StocktakeLineLike> = [
    { title: "SKU", dataIndex: "sku_code", width: 140, render: (v: string | null) => v || "—" },
    { title: "商品名称", dataIndex: "item_name", width: 220, ellipsis: { showTitle: true }, render: (v: string | null) => v || "—" },
    { title: "账面数量", dataIndex: "book_qty", align: "right", width: 100, render: (v: string) => formatQty(v) },
    { title: "实盘数量", dataIndex: "actual_qty", align: "right", width: 100, render: (v: string) => formatQty(v) },
    { title: "差异数量", dataIndex: "diff_qty", align: "right", width: 100, render: (v: string) => renderDiff(v) },
    { title: "参考单价", dataIndex: "unit_cost", align: "right", width: 110, render: (v: string) => formatMoney(v) },
    {
      title: "差异金额",
      dataIndex: "diff_cost",
      align: "right",
      width: 150,
      render: (v: string, row: StocktakeLineLike) => renderDiffCost(row.diff_qty, v),
    },
    { title: "盘点原因", dataIndex: "reason", width: 200, ellipsis: { showTitle: true }, render: (v: string) => v || "—" },
  ];

  const expandedRowRender = (record: StocktakeDTO) => {
    const summary = summarizeStocktake(record.lines);
    return (
      <div style={{ padding: "4px 8px 8px" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, marginBottom: 8, flexWrap: "wrap" }}>
          <Space size={12} wrap>
            <span>明细 {summary.lineCount} 条</span>
            <span>盘盈/盘亏：{summary.diffSummary}</span>
            <span>差异成本合计：{formatMoney(summary.diffCostTotal)}</span>
            {record.status === "draft" ? (
              <span style={{ color: "#667085" }}>草稿已按盘点日核算账面数量；盘盈仅校正数量（零成本、不生成总账凭证），盘亏按 FIFO 核减并生成盘亏凭证，确认无误后过账</span>
            ) : record.journal_entry_id ? (
              <Tag color="green">已生成凭证 #{record.journal_entry_id}</Tag>
            ) : null}
          </Space>
          {record.status === "draft" && canWrite && (
            <Button type="primary" size="small" onClick={() => setConfirmTarget(record)}>确认过账</Button>
          )}
        </div>
        <Table<StocktakeLineLike>
          className="wos-table-compact"
          size="small"
          rowKey={(line) => line.id ?? line.item_id}
          dataSource={record.lines}
          pagination={false}
          columns={lineColumns}
          scroll={{ x: 1050 }}
        />
      </div>
    );
  };

  const mainColumns: ColumnsType<StocktakeDTO> = [
    {
      title: "盘点单号",
      dataIndex: "stocktake_no",
      width: 245,
      render: (_: string, record) => {
        const meta = statusMeta[record.status] ?? { text: record.status, color: "default" };
        return (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
            <strong>{record.stocktake_no}</strong>
            <Tag color={meta.color} style={{ marginInlineEnd: 0 }}>{meta.text}</Tag>
          </span>
        );
      },
    },
    { title: "盘点日期", dataIndex: "stocktake_date", width: 110, render: (v: string) => <span style={{ whiteSpace: "nowrap" }}>{v}</span> },
    { title: "仓库", dataIndex: "warehouse_name", width: 140, render: (_: string | null, record) => warehouseName(record) },
    {
      title: "明细条数",
      align: "right",
      width: 90,
      render: (_: unknown, record) => `${record.lines.length} 条`,
    },
    {
      title: "盘盈 / 盘亏",
      align: "right",
      width: 120,
      render: (_: unknown, record) => {
        const summary = summaryById.get(record.id);
        return <span style={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>{summary?.diffSummary ?? "+0 / -0"}</span>;
      },
    },
    {
      title: "差异成本合计",
      align: "right",
      width: 130,
      render: (_: unknown, record) => {
        const total = summaryById.get(record.id)?.diffCostTotal ?? 0;
        return (
          <span style={{ whiteSpace: "nowrap", color: total > 0 ? "#389e0d" : total < 0 ? "#cf1322" : undefined, fontVariantNumeric: "tabular-nums" }}>
            {formatMoney(total)}
          </span>
        );
      },
    },
    {
      title: "关联凭证",
      dataIndex: "journal_entry_id",
      width: 120,
      render: (v: number | null) => (v ? <span style={{ whiteSpace: "nowrap" }}>凭证 #{v}</span> : "—"),
    },
    { title: "备注", dataIndex: "note", width: 180, ellipsis: { showTitle: true }, render: (v: string) => v || "—" },
    {
      title: "操作",
      fixed: "right",
      width: 180,
      render: (_: unknown, record) => (
        <Space size={4} style={{ whiteSpace: "nowrap" }}>
          <Button type="link" size="small" style={{ paddingInline: 4 }} onClick={() => toggleExpand(record.id)}>
            {expandedRowKeys.includes(record.id) ? "收起明细" : "查看明细"}
          </Button>
          {record.status === "draft" && canWrite && (
            <Button type="primary" size="small" onClick={() => setConfirmTarget(record)}>确认过账</Button>
          )}
        </Space>
      ),
    },
  ];

  const draftTableColumns: ColumnsType<DraftStocktakeLine> = [
    { title: "SKU", dataIndex: "sku_code", width: 135 },
    { title: "商品名称", dataIndex: "item_name", width: 200, ellipsis: { showTitle: true } },
    {
      title: "类型",
      dataIndex: "item_type",
      width: 70,
      render: (v: string) => <Tag color={v === "finished" ? "blue" : "green"}>{itemTypeText[v] ?? v}</Tag>,
    },
    { title: "单位", dataIndex: "uom_code", width: 64, render: (v: string) => unitName(v) },
    {
      title: "当前参考结存",
      dataIndex: "reference_qty",
      align: "right",
      width: 110,
      render: (v: string, line) => <span style={{ fontVariantNumeric: "tabular-nums" }}>{formatQty(v)} {unitName(line.uom_code)}</span>,
    },
    {
      title: "实盘数量",
      dataIndex: "actual_qty",
      width: 150,
      render: (v: string, line) => {
        const decimals = decimalsByItemId[line.item_id] ?? 4;
        const checked = validateQty(v, decimals);
        const showError = v.trim() !== "" && !checked.ok;
        return (
          <div>
            <Input
              size="small"
              value={v}
              placeholder="实盘数量"
              status={showError ? "error" : undefined}
              onChange={(e) => updateDraftLine(line.key, { actual_qty: e.target.value })}
            />
            {showError && !checked.ok && (
              <div style={{ color: "#cf1322", fontSize: 12, marginTop: 2 }}>{checked.error}</div>
            )}
          </div>
        );
      },
    },
    {
      title: "预计差异",
      width: 120,
      render: (_: unknown, line) => {
        const decimals = decimalsByItemId[line.item_id] ?? 4;
        const diff = previewDiff(line.actual_qty, line.reference_qty, decimals);
        if (diff == null) return <span style={{ color: "#98a2b3" }}>—</span>;
        return (
          <Tooltip title="预计差异 = 实盘数量 − 当前参考结存，最终以盘点日账面为准">
            <span style={{ whiteSpace: "nowrap" }}>{renderDiff(diff)}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "盘点原因",
      dataIndex: "reason",
      width: 220,
      render: (v: string, line) => (
        <Input
          size="small"
          value={v}
          placeholder="如：常州仓实物复盘补差"
          onChange={(e) => updateDraftLine(line.key, { reason: e.target.value })}
        />
      ),
    },
    {
      title: "操作",
      width: 64,
      render: (_: unknown, line) => (
        <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => removeDraftLine(line.key)} />
      ),
    },
  ];

  const draftErrors = useMemo(() => validateDraftLines(draftLines, decimalsByItemId), [draftLines, decimalsByItemId]);

  const activeWarehouses = useMemo(() => warehouses.filter((w) => w.is_active), [warehouses]);

  const selectableItems = useMemo(() => {
    const added = new Set(draftLines.map((l) => l.item_id));
    return items
      .filter((item) => item.is_active && !added.has(item.id))
      .filter((item) => itemTypeFilter === "all" || item.item_type === itemTypeFilter);
  }, [items, draftLines, itemTypeFilter]);

  return (
    <div ref={wrapRef} className="wos-locked-page" style={{ height: modH }}>
      <style>{`.wos-stocktake-highlight > td { background: #e6f4ff !important; }`}</style>
      <div className="wos-page-header">
        <div className="wos-page-title-row">
          <h1 className="wos-page-title">库存盘点</h1>
        </div>
        <div className="wos-header-actions">
          <Button
            className="btn-export"
            disabled={loading || visibleStocktakes.length === 0}
            onClick={() => {
              const rows: unknown[][] = [];
              for (const st of visibleStocktakes) {
                const wh = warehouseName(st);
                const statusText = st.status === "confirmed" ? "已确认" : st.status === "draft" ? "草稿" : st.status;
                for (const ln of st.lines) {
                  rows.push([
                    st.stocktake_no,
                    st.stocktake_date,
                    wh,
                    statusText,
                    ln.sku_code ?? "",
                    ln.item_name ?? "",
                    ln.book_qty,
                    ln.actual_qty,
                    ln.diff_qty,
                    ln.unit_cost ?? "",
                    ln.diff_cost ?? "",
                    st.journal_entry_id ? `#${st.journal_entry_id}` : "",
                    ln.reason || st.note || "",
                  ]);
                }
              }
              downloadCsv(
                "咖啡库存盘点明细.csv",
                ["盘点单号", "盘点日期", "仓库", "状态", "SKU", "商品名称", "账面结存", "实盘数量", "盈亏差异", "单位成本", "差异成本", "关联凭证", "备注"],
                rows,
              );
            }}
          >
            导出盘点明细 CSV ({visibleStocktakes.length} 单)
          </Button>
          <Button icon={<ReloadOutlined />} onClick={() => void loadStocktakes()}>刷新</Button>
          {canWrite && (
            <Button type="primary" icon={<PlusOutlined />} onClick={openCreateModal}>新建盘点单</Button>
          )}
        </div>
      </div>

      <div className="card" style={{ padding: "8px 12px", marginTop: 10, flex: "none" }}>
        <Space wrap>
          <Select
            style={{ width: 190 }}
            value={entityId}
            placeholder="经营主体"
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={changeEntity}
          />
          <Select
            style={{ width: 130 }}
            value={statusFilter}
            options={[
              { value: "all", label: "全部状态" },
              { value: "draft", label: "草稿" },
              { value: "confirmed", label: "已确认" },
            ]}
            onChange={setStatusFilter}
          />
          <Input.Search
            allowClear
            style={{ width: 240 }}
            placeholder="搜索单号 / 备注 / SKU"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onSearch={setKeyword}
          />
        </Space>
      </div>

      <div ref={tableWrapRef} className="card wos-locked-card wos-locked-table-wrap" style={{ marginTop: 10 }}>
        <Table<StocktakeDTO>
          className="wos-table-compact"
          size="small"
          rowKey="id"
          loading={loading}
          dataSource={visibleStocktakes}
          scroll={{ x: 1250, y: tableBodyH }}
          pagination={{ pageSize: 30, showTotal: (t) => `共 ${t} 条` }}
          rowClassName={(record) => (record.id === highlightId ? "wos-stocktake-highlight" : "")}
          expandable={{
            expandedRowKeys,
            onExpand: (expanded, record) =>
              setExpandedRowKeys((prev) =>
                expanded ? [...new Set([...prev, record.id])] : prev.filter((k) => k !== record.id),
              ),
            expandedRowRender,
          }}
          columns={mainColumns}
        />
      </div>

      <Modal
        open={createOpen}
        title="新建盘点单"
        width={1120}
        maskClosable={!creating}
        onCancel={() => !creating && setCreateOpen(false)}
        footer={
          <Space>
            <Button disabled={creating} onClick={() => setCreateOpen(false)}>取消</Button>
            <Button type="primary" loading={creating} onClick={() => void submitCreate()}>保存草稿</Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="建单后先保存为「草稿」，系统会按所选盘点日期自动核算当日账面结存与盘盈/盘亏数量，核对无误后再点击「确认过账」。"
          description="盘盈仅校正库存数量（零成本入账、不动库存商品科目、不生成总账凭证）；盘亏按 FIFO 核减库存并生成盘亏凭证。盘盈批次的入库日期等于盘点日期：若用于补齐早于今日发货的待出库销售单，请将盘点日期设为不晚于对应发货日期（且在未关账期间内）。"
        />
        <Space direction="vertical" style={{ width: "100%" }} size={12}>
          <Space wrap>
            <Select
              style={{ width: 200 }}
              value={entityId}
              placeholder="经营主体"
              options={entities.map((e) => ({ value: e.id, label: e.name }))}
              onChange={changeEntity}
            />
            <Select
              style={{ width: 200 }}
              placeholder="盘点仓库（必填）"
              value={createWh}
              options={activeWarehouses.map((w) => ({ value: w.id, label: w.name }))}
              onChange={changeCreateWarehouse}
            />
            <Input
              type="date"
              style={{ width: 160 }}
              value={createDate}
              onChange={(e) => setCreateDate(e.target.value)}
            />
            <Input
              style={{ width: 300 }}
              value={createNote}
              placeholder="备注（选填）"
              onChange={(e) => setCreateNote(e.target.value)}
            />
          </Space>

          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
            <Space wrap>
              <Select
                style={{ width: 110 }}
                value={itemTypeFilter}
                options={[
                  { value: "all", label: "全部类型" },
                  { value: "finished", label: "正品" },
                  { value: "consumable", label: "耗材" },
                ]}
                onChange={(v: "all" | "finished" | "consumable") => setItemTypeFilter(v)}
              />
              <Select
                showSearch
                optionFilterProp="label"
                style={{ width: 320 }}
                placeholder="搜索并添加 SKU（编码 / 名称）"
                value={undefined}
                options={selectableItems.map((item) => ({
                  value: item.id,
                  label: `${item.sku_code} · ${item.name}${item.item_type === "consumable" ? "（耗材）" : ""}`,
                }))}
                onChange={(itemId: number) => {
                  const item = items.find((i) => i.id === itemId);
                  if (item) addSingleItem(item);
                }}
              />
              <Button onClick={importWarehouseStock}>仅导入本仓有结存 SKU</Button>
            </Space>
            <span style={{ color: "#667085", fontSize: 12 }}>预计差异 = 实盘数量 − 当前参考结存，最终以盘点日账面为准</span>
          </div>

          {hasHistoricalDivergence && (
            <Alert
              type="warning"
              showIcon
              message={`所选盘点日期（${createDate}）之后已有库存出入库流水，列表中参考结存已按 ${createDate} 当日历史账面结存显示（与今日实时结存不同）。若您盘点的是今日仓库实物，请将盘点日期改为今天。`}
            />
          )}

          <Table<DraftStocktakeLine>
            className="wos-table-compact"
            size="small"
            rowKey="key"
            dataSource={draftLines}
            pagination={false}
            columns={draftTableColumns}
            scroll={{ x: 1100, y: 300 }}
            locale={{ emptyText: "请先选择盘点仓库，再搜索或导入 SKU 添加盘点明细" }}
          />

          {draftLines.length > 0 && draftErrors.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message="盘点明细待完善"
              description={draftErrors.slice(0, 5).map((err) => <div key={err}>{err}</div>)}
            />
          )}
        </Space>
      </Modal>

      <Modal
        open={!!confirmTarget}
        title={`确认过账 · ${confirmTarget?.stocktake_no ?? ""}`}
        width={900}
        maskClosable={!confirming}
        onCancel={() => !confirming && setConfirmTarget(null)}
        footer={
          <Space>
            <Button disabled={confirming} onClick={() => setConfirmTarget(null)}>取消</Button>
            <Button type="primary" loading={confirming} onClick={() => void submitConfirm()}>确认过账</Button>
          </Space>
        }
      >
        {confirmTarget && (() => {
          const summary = summarizeStocktake(confirmTarget.lines);
          return (
            <Space direction="vertical" style={{ width: "100%" }} size={12}>
              <Alert
                type="warning"
                showIcon
                message="确认后将校正库存数量并生成盘盈/盘亏库存流水"
                description={stocktakeConfirmNotice(confirmTarget.lines)}
              />
              <Space wrap size={16}>
                <span>盘点单号：<strong>{confirmTarget.stocktake_no}</strong></span>
                <span>盘点日期：{confirmTarget.stocktake_date}</span>
                <span>仓库：{warehouseName(confirmTarget)}</span>
                <span>明细条数：{summary.lineCount} 条</span>
                <span>盘盈 / 盘亏：{summary.diffSummary}</span>
                <span>差异成本合计：{formatMoney(summary.diffCostTotal)}</span>
              </Space>
              <Table<StocktakeLineLike>
                className="wos-table-compact"
                size="small"
                rowKey={(line) => line.id ?? line.item_id}
                dataSource={confirmTarget.lines}
                pagination={false}
                columns={lineColumns}
                scroll={{ x: 1050, y: 280 }}
              />
            </Space>
          );
        })()}
      </Modal>
    </div>
  );
}

// ---------------------------------------------------------------------------
// 可复用组件：库存页内单行盘点校正 / 批量盘点 / 盘点记录
// ---------------------------------------------------------------------------

export interface SingleStocktakeTarget {
  warehouseId: number;
  warehouseName: string;
  itemId: number;
  skuCode: string;
  itemName: string;
  itemType: string;
  uomCode: string;
  bookQty: string;
}

const fieldLabelStyle = { color: "#667085", fontSize: 12, marginBottom: 2 };

function decimalsForUom(uomDecimals: Record<string, number>, uomCode: string): number {
  return uomDecimals[(uomCode || "").toLowerCase()] ?? 0;
}

function diffLabel(diff: string | null): { text: string; color: string } | null {
  if (diff == null) return null;
  const num = Number(diff) || 0;
  if (num > 0) return { text: `+${formatQty(diff)} 盘盈`, color: "#389e0d" };
  if (num < 0) return { text: `${formatQty(diff)} 盘亏`, color: "#cf1322" };
  return { text: "无差异", color: "#667085" };
}

const sharedLineColumns: ColumnsType<StocktakeLineLike> = [
  { title: "SKU", dataIndex: "sku_code", width: 140, render: (v: string | null) => v || "—" },
  { title: "商品名称", dataIndex: "item_name", width: 220, ellipsis: { showTitle: true }, render: (v: string | null) => v || "—" },
  { title: "账面数量", dataIndex: "book_qty", align: "right", width: 100, render: (v: string) => formatQty(v) },
  { title: "实盘数量", dataIndex: "actual_qty", align: "right", width: 100, render: (v: string) => formatQty(v) },
  {
    title: "差异数量",
    dataIndex: "diff_qty",
    align: "right",
    width: 100,
    render: (v: string) => {
      const num = Number(v) || 0;
      return (
        <span style={{ color: num > 0 ? "#389e0d" : num < 0 ? "#cf1322" : "#667085", fontWeight: num === 0 ? 400 : 600, fontVariantNumeric: "tabular-nums" }}>
          {formatSignedQty(v)}
        </span>
      );
    },
  },
  { title: "参考单价", dataIndex: "unit_cost", align: "right", width: 110, render: (v: string) => formatMoney(v) },
  {
    title: "差异金额",
    dataIndex: "diff_cost",
    align: "right",
    width: 150,
    render: (v: string, row: StocktakeLineLike) => {
      if ((Number(row.diff_qty) || 0) > 0) {
        return <span style={{ whiteSpace: "nowrap", color: "#667085" }}>¥0.00（仅调数量）</span>;
      }
      const num = Number(v) || 0;
      return (
        <span style={{ whiteSpace: "nowrap", color: num > 0 ? "#389e0d" : num < 0 ? "#cf1322" : undefined }}>
          {formatMoney(v)}
        </span>
      );
    },
  },
  { title: "盘点原因", dataIndex: "reason", width: 200, ellipsis: { showTitle: true }, render: (v: string) => v || "—" },
];

export function QuickStocktakeModal({
  open,
  entityId,
  warehouses,
  items,
  stockSummary,
  defaultItemType,
  single,
  currentUser,
  onNotify,
  onClose,
  onCompleted,
}: {
  open: boolean;
  entityId: number;
  warehouses: WarehouseDTO[];
  items: CoffeeItemDTO[];
  stockSummary: StockSummaryRowDTO[];
  defaultItemType: "finished" | "consumable";
  single?: SingleStocktakeTarget | null;
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onClose: () => void;
  onCompleted: () => void;
}) {
  const canWrite = currentUser.roles.some((role) => writeRoles.includes(role));
  const [uomDecimals, setUomDecimals] = useState<Record<string, number>>({});
  const [uomNames, setUomNames] = useState<Record<string, string>>({});
  const [createWh, setCreateWh] = useState<number>();
  const [createDate, setCreateDate] = useState(todayDate());
  const [createNote, setCreateNote] = useState("");
  const [draftLines, setDraftLines] = useState<DraftStocktakeLine[]>([]);
  const [itemTypeFilter, setItemTypeFilter] = useState<"all" | "finished" | "consumable">("all");
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<StocktakeDTO | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState("");
  const [asOfStockSummary, setAsOfStockSummary] = useState<StockSummaryRowDTO[] | null>(null);
  const lineKeyRef = useRef(0);

  useEffect(() => {
    if (!open) return;
    l1Api.uoms()
      .then((list) => {
        setUomNames(Object.fromEntries(list.map((u) => [u.code.toLowerCase(), u.name])));
        setUomDecimals(Object.fromEntries(list.map((u) => [u.code.toLowerCase(), u.decimal_places])));
      })
      .catch(() => {});
  }, [open]);

  useEffect(() => {
    if (!open) return;
    setCreated(null);
    setConfirming(false);
    setCreating(false);
    setError("");
    setCreateDate(todayDate());
    setCreateNote("");
    if (single) {
      setCreateWh(single.warehouseId);
      setItemTypeFilter(single.itemType === "finished" || single.itemType === "consumable" ? single.itemType : "all");
      setDraftLines([
        {
          key: `${single.itemId}-${++lineKeyRef.current}`,
          item_id: single.itemId,
          sku_code: single.skuCode,
          item_name: single.itemName,
          item_type: single.itemType,
          uom_code: single.uomCode,
          reference_qty: single.bookQty,
          actual_qty: "",
          reason: "",
        },
      ]);
    } else {
      setCreateWh(warehouses.find((w) => w.is_active)?.id);
      setItemTypeFilter(defaultItemType);
      setDraftLines([]);
    }
    // 仅在打开弹窗或切换盘点目标时重置
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, single?.itemId, single?.warehouseId, defaultItemType]);

  const liveStockByWarehouseItem = useMemo(() => {
    const map = new Map<string, StockSummaryRowDTO>();
    for (const row of stockSummary) map.set(`${row.warehouse_id}:${row.item_id}`, row);
    return map;
  }, [stockSummary]);

  const effectiveStockSummary = asOfStockSummary ?? stockSummary;

  const stockByWarehouseItem = useMemo(() => {
    const map = new Map<string, StockSummaryRowDTO>();
    for (const row of effectiveStockSummary) map.set(`${row.warehouse_id}:${row.item_id}`, row);
    return map;
  }, [effectiveStockSummary]);

  const referenceQty = useCallback(
    (warehouseId: number | undefined, itemId: number) =>
      warehouseId ? stockByWarehouseItem.get(`${warehouseId}:${itemId}`)?.on_hand_qty ?? "0" : "0",
    [stockByWarehouseItem],
  );

  useEffect(() => {
    if (!open || !entityId) {
      setAsOfStockSummary(null);
      return;
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(createDate)) return;
    let cancelled = false;
    coffeeApi
      .stockSummary(entityId, createDate)
      .then((rows) => {
        if (!cancelled) setAsOfStockSummary(rows);
      })
      .catch((e) => {
        if (!cancelled) onNotify(e instanceof Error ? e.message : "加载盘点日账面结存失败");
      });
    return () => {
      cancelled = true;
    };
  }, [open, entityId, createDate, onNotify]);

  useEffect(() => {
    if (!open) return;
    const whId = single ? single.warehouseId : createWh;
    setDraftLines((prev) =>
      prev.length === 0
        ? prev
        : prev.map((line) => ({ ...line, reference_qty: referenceQty(whId, line.item_id) })),
    );
  }, [open, single, createWh, referenceQty]);

  const hasModalHistoricalDivergence = useMemo(() => {
    const whId = single ? single.warehouseId : createWh;
    if (!open || !whId || createDate >= todayDate()) return false;
    return draftLines.some((line) => {
      const asOfQty = Number(stockByWarehouseItem.get(`${whId}:${line.item_id}`)?.on_hand_qty ?? 0);
      const liveQty = Number(liveStockByWarehouseItem.get(`${whId}:${line.item_id}`)?.on_hand_qty ?? 0);
      return asOfQty !== liveQty;
    });
  }, [open, single, createWh, createDate, draftLines, stockByWarehouseItem, liveStockByWarehouseItem]);

  const unitName = useCallback(
    (code: string) => uomNames[(code || "").toLowerCase()] ?? code,
    [uomNames],
  );

  const decimalsForLine = useCallback(
    (line: DraftStocktakeLine) => decimalsForUom(uomDecimals, line.uom_code),
    [uomDecimals],
  );

  const decimalsByItemId = useMemo(() => {
    const map: Record<number, number> = {};
    for (const line of draftLines) map[line.item_id] = decimalsForUom(uomDecimals, line.uom_code);
    return map;
  }, [draftLines, uomDecimals]);

  const draftErrors = useMemo(() => validateDraftLines(draftLines, decimalsByItemId), [draftLines, decimalsByItemId]);

  const changeCreateWarehouse = (whId?: number) => {
    setCreateWh(whId);
    setDraftLines((prev) =>
      prev.map((line) => ({ ...line, reference_qty: referenceQty(whId, line.item_id) })),
    );
  };

  const updateDraftLine = (key: string, patch: Partial<DraftStocktakeLine>) => {
    setDraftLines((prev) => prev.map((line) => (line.key === key ? { ...line, ...patch } : line)));
  };

  const removeDraftLine = (key: string) => {
    setDraftLines((prev) => prev.filter((line) => line.key !== key));
  };

  const addItem = (item: CoffeeItemDTO) => {
    if (draftLines.some((l) => l.item_id === item.id)) {
      onNotify(`货品 ${item.sku_code} 已在盘点明细中`);
      return;
    }
    setDraftLines((prev) => [
      ...prev,
      {
        key: `${item.id}-${++lineKeyRef.current}`,
        item_id: item.id,
        sku_code: item.sku_code,
        item_name: item.name,
        item_type: item.item_type,
        uom_code: item.uom_code,
        reference_qty: referenceQty(createWh, item.id),
        actual_qty: "",
        reason: "",
      },
    ]);
  };

  const importWarehouseStock = () => {
    if (!createWh) {
      onNotify("请先选择盘点仓库");
      return;
    }
    const itemById = new Map(items.map((item) => [item.id, item]));
    const candidates: DraftStocktakeLine[] = [];
    const existing = new Set(draftLines.map((l) => l.item_id));
    for (const row of effectiveStockSummary) {
      if (row.warehouse_id !== createWh) continue;
      if (Number(row.on_hand_qty) === 0) continue;
      if (itemTypeFilter !== "all" && row.item_type !== itemTypeFilter) continue;
      if (existing.has(row.item_id)) continue;
      const item = itemById.get(row.item_id);
      if (!item || !item.is_active) continue;
      existing.add(row.item_id);
      candidates.push({
        key: `${item.id}-${++lineKeyRef.current}`,
        item_id: item.id,
        sku_code: item.sku_code,
        item_name: item.name,
        item_type: item.item_type,
        uom_code: item.uom_code,
        reference_qty: row.on_hand_qty,
        actual_qty: formatQty(row.on_hand_qty),
        reason: "",
      });
    }
    if (!candidates.length) {
      onNotify("该仓库没有可导入的有结存 SKU");
      return;
    }
    setDraftLines((prev) => [...prev, ...candidates]);
    onNotify(`已导入 ${candidates.length} 个有结存 SKU，请核对实盘数量`);
  };

  const submitDraft = async () => {
    setError("");
    let payload;
    try {
      payload = buildStocktakePayload({
        entityId,
        warehouseId: single ? single.warehouseId : createWh,
        stocktakeDate: createDate,
        note: single ? "" : createNote,
        lines: draftLines,
        decimalsByItemId,
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : "请检查盘点信息";
      setError(msg);
      onNotify(msg);
      return;
    }
    setCreating(true);
    try {
      const draft = await coffeeApi.createStocktake(payload);
      setCreated(draft);
      onNotify(`盘点单 ${draft.stocktake_no} 已生成草稿，请核对差异后确认过账`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : "生成盘点草稿失败";
      setError(msg);
      onNotify(msg);
    } finally {
      setCreating(false);
    }
  };

  const confirmDraft = async () => {
    if (!created) return;
    setConfirming(true);
    setError("");
    try {
      const updated = await coffeeApi.confirmStocktake(created.id);
      onNotify(
        `盘点单 ${updated.stocktake_no} 已确认过账${updated.journal_entry_id ? `，已生成凭证 #${updated.journal_entry_id}` : ""}`,
      );
      onCompleted();
      onClose();
    } catch (e) {
      const msg = e instanceof Error ? e.message : "确认过账失败";
      setError(msg);
      onNotify(msg);
    } finally {
      setConfirming(false);
    }
  };

  const selectableItems = useMemo(() => {
    const added = new Set(draftLines.map((l) => l.item_id));
    return items
      .filter((item) => item.is_active && !added.has(item.id))
      .filter((item) => itemTypeFilter === "all" || item.item_type === itemTypeFilter);
  }, [items, draftLines, itemTypeFilter]);

  const activeWarehouses = useMemo(() => warehouses.filter((w) => w.is_active), [warehouses]);

  const draftColumns: ColumnsType<DraftStocktakeLine> = [
    { title: "SKU", dataIndex: "sku_code", width: 135 },
    { title: "商品名称", dataIndex: "item_name", width: 200, ellipsis: { showTitle: true } },
    {
      title: "类型",
      dataIndex: "item_type",
      width: 70,
      render: (v: string) => <Tag color={v === "finished" ? "blue" : "green"}>{itemTypeText[v] ?? v}</Tag>,
    },
    { title: "单位", dataIndex: "uom_code", width: 64, render: (v: string) => unitName(v) },
    {
      title: "当前参考结存",
      dataIndex: "reference_qty",
      align: "right",
      width: 110,
      render: (v: string, line) => <span style={{ fontVariantNumeric: "tabular-nums" }}>{formatQty(v)} {unitName(line.uom_code)}</span>,
    },
    {
      title: "实盘数量",
      dataIndex: "actual_qty",
      width: 150,
      render: (v: string, line) => {
        const decimals = decimalsForLine(line);
        const checked = validateQty(v, decimals);
        const showError = v.trim() !== "" && !checked.ok;
        return (
          <div>
            <Input
              size="small"
              value={v}
              placeholder="实盘数量"
              status={showError ? "error" : undefined}
              onChange={(e) => updateDraftLine(line.key, { actual_qty: e.target.value })}
            />
            {showError && !checked.ok && (
              <div style={{ color: "#cf1322", fontSize: 12, marginTop: 2 }}>{checked.error}</div>
            )}
          </div>
        );
      },
    },
    {
      title: "预计差异",
      width: 120,
      render: (_: unknown, line) => {
        const info = diffLabel(previewDiff(line.actual_qty, line.reference_qty, decimalsForLine(line)));
        if (!info) return <span style={{ color: "#98a2b3" }}>—</span>;
        return (
          <Tooltip title="预计差异 = 实盘数量 − 当前参考结存，最终以盘点日账面为准">
            <span style={{ color: info.color, whiteSpace: "nowrap", fontWeight: 600 }}>{info.text}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "盘点原因",
      dataIndex: "reason",
      width: 220,
      render: (v: string, line) => (
        <Input
          size="small"
          value={v}
          placeholder="如：常州仓实物复盘补差"
          onChange={(e) => updateDraftLine(line.key, { reason: e.target.value })}
        />
      ),
    },
    {
      title: "操作",
      width: 64,
      render: (_: unknown, line) => (
        <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => removeDraftLine(line.key)} />
      ),
    },
  ];

  const renderPreview = (draft: StocktakeDTO) => {
    const summary = summarizeStocktake(draft.lines);
    return (
      <Space direction="vertical" style={{ width: "100%" }} size={12}>
        <Alert
          type="success"
          showIcon
          message={
            <span style={{ display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
              盘点单 {draft.stocktake_no}
              <Tag color={statusMeta[draft.status]?.color ?? "default"} style={{ marginInlineEnd: 0 }}>
                {statusMeta[draft.status]?.text ?? draft.status}
              </Tag>
            </span>
          }
          description="以下为后端按盘点日期精准核算的账面数量、差异数量、参考单价与差异成本；盘盈行仅校正数量、零成本入账，请核对无误后确认过账。"
        />
        <Space wrap size={16}>
          <span>盘点日期：<strong>{draft.stocktake_date}</strong></span>
          <span>仓库：{draft.warehouse_name ?? warehouses.find((w) => w.id === draft.warehouse_id)?.name ?? `#${draft.warehouse_id}`}</span>
          <span>明细条数：{summary.lineCount} 条</span>
          <span>盘盈 / 盘亏：{summary.diffSummary}</span>
          <span>差异成本合计：{formatMoney(summary.diffCostTotal)}</span>
        </Space>
        <Table<StocktakeLineLike>
          className="wos-table-compact"
          size="small"
          rowKey={(line) => line.id ?? line.item_id}
          dataSource={draft.lines}
          pagination={false}
          columns={sharedLineColumns}
          scroll={{ x: 1050, y: 300 }}
        />
        <Alert
          type="info"
          showIcon
          message="盘盈仅校正库存数量（零成本入账、不动库存商品科目、不生成总账凭证）；盘亏按 FIFO 核减库存并生成盘亏凭证。"
          description={stocktakeConfirmNotice(draft.lines)}
        />
      </Space>
    );
  };

  const renderSingleForm = (target: SingleStocktakeTarget) => {
    const line = draftLines[0];
    if (!line) return null;
    const decimals = decimalsForLine(line);
    const checked = validateQty(line.actual_qty, decimals);
    const showError = line.actual_qty.trim() !== "" && !checked.ok;
    const diff = diffLabel(previewDiff(line.actual_qty, line.reference_qty, decimals));
    return (
      <Space direction="vertical" style={{ width: "100%" }} size={12}>
        <Alert
          type="info"
          showIcon
          message="请填写实盘数量并选择盘点日期，先点「预览盘点差异（生成草稿）」查看后端核算结果，核对无误后再点「确认过账」。"
          description="盘盈仅校正库存数量（零成本入账、不动库存商品科目、不生成总账凭证）；盘亏按 FIFO 核减库存并生成盘亏凭证。盘盈批次的入库日期等于盘点日期：若用于补齐早于今日发货的待出库销售单，请将盘点日期设为不晚于对应发货日期（且在未关账期间内）。"
        />
        {hasModalHistoricalDivergence && (
          <Alert
            type="warning"
            showIcon
            message={`所选盘点日期（${createDate}）之后已有库存出入库流水，下方账面结存已按 ${createDate} 当日历史账面结存显示（今日实时结存为 ${formatQty(target.bookQty)} ${unitName(target.uomCode)}）。若盘点的是今日实物，请将盘点日期改为今天。`}
          />
        )}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 12 }}>
          <div>
            <div style={fieldLabelStyle}>仓库</div>
            <strong>{target.warehouseName}</strong>
          </div>
          <div>
            <div style={fieldLabelStyle}>SKU / 商品名称</div>
            <strong>{target.skuCode} · {target.itemName}</strong>
          </div>
          <div>
            <div style={fieldLabelStyle}>盘点日账面结存</div>
            <strong>{formatQty(line.reference_qty)} {unitName(target.uomCode)}</strong>
          </div>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "repeat(3, minmax(0, 1fr))", gap: 12 }}>
          <div>
            <div style={fieldLabelStyle}>实盘数量（非负，{decimals === 0 ? "整数" : `最多 ${decimals} 位小数`}）</div>
            <Input
              value={line.actual_qty}
              placeholder="请输入实盘数量"
              status={showError ? "error" : undefined}
              onChange={(e) => updateDraftLine(line.key, { actual_qty: e.target.value })}
            />
            {showError && !checked.ok && (
              <div style={{ color: "#cf1322", fontSize: 12, marginTop: 2 }}>{checked.error}</div>
            )}
          </div>
          <div>
            <div style={fieldLabelStyle}>盘点日期</div>
            <Input type="date" value={createDate} onChange={(e) => setCreateDate(e.target.value)} />
          </div>
          <div>
            <div style={fieldLabelStyle}>盘点原因</div>
            <Input
              value={line.reason}
              placeholder="如：常州仓实物复盘补差"
              onChange={(e) => updateDraftLine(line.key, { reason: e.target.value })}
            />
          </div>
        </div>
        <div style={{ padding: "8px 12px", background: "#f6f8fa", borderRadius: 6 }}>
          <span>预计差异：</span>
          {diff ? (
            <strong style={{ color: diff.color }}>{diff.text}</strong>
          ) : (
            <span style={{ color: "#98a2b3" }}>填写实盘数量后实时预览</span>
          )}
          <span style={{ color: "#667085", marginLeft: 12, fontSize: 12 }}>
            预计差异 = 实盘数量 − 当前账面结存，最终以盘点日账面为准
          </span>
        </div>
      </Space>
    );
  };

  const renderBatchForm = () => (
    <Space direction="vertical" style={{ width: "100%" }} size={12}>
      <Alert
        type="info"
        showIcon
        message="建单后先保存为「草稿」，系统会按所选盘点日期自动核算当日账面结存与盘盈/盘亏数量，核对无误后再点击「确认过账」。"
        description="盘盈仅校正库存数量（零成本入账、不动库存商品科目、不生成总账凭证）；盘亏按 FIFO 核减库存并生成盘亏凭证。盘盈批次的入库日期等于盘点日期：若用于补齐早于今日发货的待出库销售单，请将盘点日期设为不晚于对应发货日期（且在未关账期间内）。"
      />
      <Space wrap>
        <Select
          style={{ width: 200 }}
          placeholder="盘点仓库（必填）"
          value={createWh}
          options={activeWarehouses.map((w) => ({ value: w.id, label: w.name }))}
          onChange={changeCreateWarehouse}
        />
        <Input type="date" style={{ width: 160 }} value={createDate} onChange={(e) => setCreateDate(e.target.value)} />
        <Input
          style={{ width: 300 }}
          value={createNote}
          placeholder="备注（选填）"
          onChange={(e) => setCreateNote(e.target.value)}
        />
      </Space>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
        <Space wrap>
          <Select
            style={{ width: 110 }}
            value={itemTypeFilter}
            options={[
              { value: "all", label: "全部类型" },
              { value: "finished", label: "正品" },
              { value: "consumable", label: "耗材" },
            ]}
            onChange={(v: "all" | "finished" | "consumable") => setItemTypeFilter(v)}
          />
          <Select
            showSearch
            optionFilterProp="label"
            style={{ width: 320 }}
            placeholder="搜索并添加 SKU（编码 / 名称）"
            value={undefined}
            options={selectableItems.map((item) => ({
              value: item.id,
              label: `${item.sku_code} · ${item.name}${item.item_type === "consumable" ? "（耗材）" : ""}`,
            }))}
            onChange={(itemId: number) => {
              const item = items.find((i) => i.id === itemId);
              if (item) addItem(item);
            }}
          />
          <Button onClick={importWarehouseStock}>仅导入本仓有结存 SKU</Button>
        </Space>
        <span style={{ color: "#667085", fontSize: 12 }}>预计差异 = 实盘数量 − 当前参考结存，最终以盘点日账面为准</span>
      </div>
      {hasModalHistoricalDivergence && (
        <Alert
          type="warning"
          showIcon
          message={`所选盘点日期（${createDate}）之后已有库存出入库流水，列表中参考结存已按 ${createDate} 当日历史账面结存显示（与今日实时结存不同）。若您盘点的是今日仓库实物，请将盘点日期改为今天。`}
        />
      )}
      <Table<DraftStocktakeLine>
        className="wos-table-compact"
        size="small"
        rowKey="key"
        dataSource={draftLines}
        pagination={false}
        columns={draftColumns}
        scroll={{ x: 1100, y: 300 }}
        locale={{ emptyText: "请先选择盘点仓库，再搜索或导入 SKU 添加盘点明细" }}
      />
      {draftLines.length > 0 && draftErrors.length > 0 && (
        <Alert
          type="warning"
          showIcon
          message="盘点明细待完善"
          description={draftErrors.slice(0, 5).map((err) => <div key={err}>{err}</div>)}
        />
      )}
    </Space>
  );

  return (
    <Modal
      open={open}
      title={single ? "库存盘点校正" : "批量盘点"}
      width={single ? 760 : 1120}
      maskClosable={!creating && !confirming}
      onCancel={() => !creating && !confirming && onClose()}
      footer={
        <Space>
          {created ? (
            <>
              <Button disabled={confirming} onClick={onClose}>关闭</Button>
              <Button type="primary" loading={confirming} onClick={() => void confirmDraft()}>确认过账</Button>
            </>
          ) : (
            <>
              <Button disabled={creating} onClick={onClose}>取消</Button>
              <Button type="primary" loading={creating} disabled={!canWrite} onClick={() => void submitDraft()}>
                预览盘点差异（生成草稿）
              </Button>
            </>
          )}
        </Space>
      }
    >
      {error && (
        <Alert
          type="error"
          showIcon
          closable
          message={error}
          style={{ marginBottom: 12 }}
          onClose={() => setError("")}
        />
      )}
      {created ? renderPreview(created) : single ? renderSingleForm(single) : renderBatchForm()}
    </Modal>
  );
}

export function StocktakeHistoryModal({
  open,
  entityId,
  currentUser,
  onNotify,
  onClose,
  onCompleted,
  onOpenFullPage,
}: {
  open: boolean;
  entityId: number;
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onClose: () => void;
  onCompleted: () => void;
  onOpenFullPage?: () => void;
}) {
  const canWrite = currentUser.roles.some((role) => writeRoles.includes(role));
  const [list, setList] = useState<StocktakeDTO[]>([]);
  const [loading, setLoading] = useState(false);
  const [expandedRowKeys, setExpandedRowKeys] = useState<number[]>([]);
  const [confirmingId, setConfirmingId] = useState<number | null>(null);

  const load = useCallback(async () => {
    if (!entityId) return;
    setLoading(true);
    try {
      const rows = await coffeeApi.stocktakes(entityId);
      setList(rows);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "加载盘点记录失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    if (!open) return;
    setExpandedRowKeys([]);
    void load();
  }, [open, load]);

  const confirmDraft = async (record: StocktakeDTO) => {
    setConfirmingId(record.id);
    try {
      const updated = await coffeeApi.confirmStocktake(record.id);
      onNotify(
        `盘点单 ${updated.stocktake_no} 已确认过账${updated.journal_entry_id ? `，已生成凭证 #${updated.journal_entry_id}` : ""}`,
      );
      await load();
      onCompleted();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "确认过账失败");
    } finally {
      setConfirmingId(null);
    }
  };

  const columns: ColumnsType<StocktakeDTO> = [
    {
      title: "盘点单号",
      dataIndex: "stocktake_no",
      width: 240,
      render: (_: string, record) => {
        const meta = statusMeta[record.status] ?? { text: record.status, color: "default" };
        return (
          <span style={{ display: "inline-flex", alignItems: "center", gap: 6, whiteSpace: "nowrap" }}>
            <strong>{record.stocktake_no}</strong>
            <Tag color={meta.color} style={{ marginInlineEnd: 0 }}>{meta.text}</Tag>
          </span>
        );
      },
    },
    { title: "盘点日期", dataIndex: "stocktake_date", width: 110, render: (v: string) => <span style={{ whiteSpace: "nowrap" }}>{v}</span> },
    { title: "仓库", dataIndex: "warehouse_name", width: 130, render: (v: string | null) => v || "—" },
    { title: "明细条数", align: "right", width: 85, render: (_: unknown, record) => `${record.lines.length} 条` },
    {
      title: "盘盈 / 盘亏",
      align: "right",
      width: 110,
      render: (_: unknown, record) => (
        <span style={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
          {summarizeStocktake(record.lines).diffSummary}
        </span>
      ),
    },
    {
      title: "差异成本合计",
      align: "right",
      width: 120,
      render: (_: unknown, record) => {
        const total = summarizeStocktake(record.lines).diffCostTotal;
        return (
          <span style={{ whiteSpace: "nowrap", color: total > 0 ? "#389e0d" : total < 0 ? "#cf1322" : undefined, fontVariantNumeric: "tabular-nums" }}>
            {formatMoney(total)}
          </span>
        );
      },
    },
    {
      title: "关联凭证",
      dataIndex: "journal_entry_id",
      width: 110,
      render: (v: number | null) => (v ? <span style={{ whiteSpace: "nowrap" }}>凭证 #{v}</span> : "—"),
    },
    { title: "备注", dataIndex: "note", width: 150, ellipsis: { showTitle: true }, render: (v: string) => v || "—" },
    {
      title: "操作",
      fixed: "right",
      width: 120,
      render: (_: unknown, record) =>
        record.status === "draft" && canWrite ? (
          <Popconfirm
            title="确认过账该盘点单？"
            description="盘盈仅校正库存数量（零成本入账、不生成总账凭证）；盘亏按 FIFO 核减库存并生成盘亏凭证，并校验期间未关账且盘点后账面库存未变动。"
            okText="确认过账"
            cancelText="取消"
            onConfirm={() => confirmDraft(record)}
          >
            <Button type="primary" size="small" loading={confirmingId === record.id}>确认过账</Button>
          </Popconfirm>
        ) : (
          <span style={{ color: "#98a2b3" }}>—</span>
        ),
    },
  ];

  return (
    <Modal
      open={open}
      title="盘点记录"
      width={1120}
      onCancel={onClose}
      footer={<Button onClick={onClose}>关闭</Button>}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10, gap: 8, flexWrap: "wrap" }}>
        <span style={{ color: "#667085" }}>查看历史盘点单，展开核对明细，可直接确认未过账的草稿。</span>
        <Space>
          <Button size="small" icon={<ReloadOutlined />} onClick={() => void load()}>刷新</Button>
          {onOpenFullPage && (
            <Button size="small" onClick={onOpenFullPage}>打开完整盘点页</Button>
          )}
        </Space>
      </div>
      <Table<StocktakeDTO>
        className="wos-table-compact"
        size="small"
        rowKey="id"
        loading={loading}
        dataSource={list}
        pagination={{ pageSize: 10, showTotal: (t) => `共 ${t} 条` }}
        scroll={{ x: 1150, y: 420 }}
        columns={columns}
        expandable={{
          expandedRowKeys,
          onExpand: (expanded, record) =>
            setExpandedRowKeys((prev) =>
              expanded ? [...new Set([...prev, record.id])] : prev.filter((k) => k !== record.id),
            ),
          expandedRowRender: (record) => (
            <div style={{ padding: "4px 8px 8px" }}>
              <Table<StocktakeLineLike>
                className="wos-table-compact"
                size="small"
                rowKey={(line) => line.id ?? line.item_id}
                dataSource={record.lines}
                pagination={false}
                columns={sharedLineColumns}
                scroll={{ x: 1050 }}
              />
            </div>
          ),
        }}
      />
    </Modal>
  );
}
