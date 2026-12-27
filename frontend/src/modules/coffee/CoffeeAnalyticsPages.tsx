import { useSearchParams } from "react-router-dom";
import { BarChartOutlined, PieChartOutlined, ReloadOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, DatePicker, Input, Row, Select, Table, Tabs, Tag, Typography } from "antd";
import dayjs, { type Dayjs } from "dayjs";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  coffeeApi,
  coffeeReceiptApi,
  type CoffeeItemDTO,
  type DirectGoodsReceiptDTO,
  type InventoryBalanceRowDTO,
  type InventoryMovementDTO,
  type SalesOrderLedgerDTO,
} from "../../shared/api/coffee";
import { l1Api, type UserProfile } from "../../shared/api/l1";

const { Text } = Typography;

interface AnalyticsPageProps {
  currentUser?: UserProfile;
  onNotify: (msg: string) => void;
}

const num = (value: string | number | null | undefined): number => {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
};

const fmtQty = (value: number): string => {
  if (!Number.isFinite(value)) return "—";
  return Number.isInteger(value) ? String(value) : value.toFixed(2).replace(/\.?0+$/, "");
};

const fmtMoney = (value: number | null): string => {
  if (value === null || !Number.isFinite(value)) return "—";
  return `¥${value.toFixed(2)}`;
};

const invTypeMeta: Record<string, { text: string; color: string }> = {
  finished: { text: "正品", color: "blue" },
  consumable: { text: "耗材", color: "green" },
};

function useDefaultEntityId(onNotify: (msg: string) => void) {
  const [entityId, setEntityId] = useState<number>();
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    let alive = true;
    l1Api
      .entities()
      .then((es) => {
        if (!alive) return;
        setEntityId(es[0]?.id);
        setLoaded(true);
      })
      .catch((err) => {
        if (!alive) return;
        setLoaded(true);
        onNotify(err instanceof Error ? err.message : "加载经营主体失败");
      });
    return () => {
      alive = false;
    };
  }, [onNotify]);

  return { entityId, loaded };
}

interface TurnoverRow {
  item_id: number;
  sku_code: string;
  item_name: string;
  uom_code: string;
  on_hand: number;
  safety_stock: number;
  below_safety: boolean;
  in_qty: number;
  consumed_qty: number;
  daily_usage: number;
  coverage_days: number | null;
}

export function CoffeeTurnoverAnalyticsPage({ onNotify }: AnalyticsPageProps) {
  const { entityId, loaded: entityLoaded } = useDefaultEntityId(onNotify);
  const [tab, setTab] = useState<"finished" | "consumable">("finished");
  const [windowDays, setWindowDays] = useState<number>(30);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [balances, setBalances] = useState<InventoryBalanceRowDTO[]>([]);
  const [movements, setMovements] = useState<InventoryMovementDTO[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);

  const loadData = useCallback(async () => {
    if (!entityLoaded) return;
    if (!entityId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [balRows, movRows, itemRows] = await Promise.all([
        coffeeReceiptApi.inventoryBalances({ entity_id: entityId }),
        coffeeReceiptApi.inventoryMovements({ entity_id: entityId }),
        coffeeApi.items(entityId),
      ]);
      setBalances(balRows);
      setMovements(movRows);
      setItems(itemRows);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载库存周转数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, entityLoaded, onNotify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const rows = useMemo<TurnoverRow[]>(() => {
    const cutoff = dayjs().subtract(windowDays - 1, "day").format("YYYY-MM-DD");
    const itemById = new Map(items.map((item) => [item.id, item]));
    const map = new Map<number, TurnoverRow>();

    for (const bal of balances) {
      if (bal.inventory_type !== tab) continue;
      const existing = map.get(bal.item_id);
      const onHand = num(bal.on_hand_qty);
      const safety = num(bal.safety_stock_qty);
      if (existing) {
        existing.on_hand += onHand;
        existing.safety_stock = Math.max(existing.safety_stock, safety);
        existing.below_safety = existing.on_hand < existing.safety_stock;
      } else {
        map.set(bal.item_id, {
          item_id: bal.item_id,
          sku_code: bal.sku_code,
          item_name: bal.item_name,
          uom_code: bal.uom_code,
          on_hand: onHand,
          safety_stock: safety,
          below_safety: onHand < safety,
          in_qty: 0,
          consumed_qty: 0,
          daily_usage: 0,
          coverage_days: null,
        });
      }
    }

    for (const item of items) {
      if (item.item_type !== tab || map.has(item.id)) continue;
      const safety = num(item.safety_stock_qty);
      map.set(item.id, {
        item_id: item.id,
        sku_code: item.sku_code,
        item_name: item.name,
        uom_code: item.uom_code,
        on_hand: 0,
        safety_stock: safety,
        below_safety: 0 < safety,
        in_qty: 0,
        consumed_qty: 0,
        daily_usage: 0,
        coverage_days: null,
      });
    }

    for (const mv of movements) {
      if (mv.movement_date < cutoff) continue;
      const item = itemById.get(mv.item_id);
      if (item && item.item_type !== tab) continue;
      const row = map.get(mv.item_id);
      if (!row) continue;
      const delta = num(mv.qty_delta);
      if (delta > 0) row.in_qty += delta;
      else if (delta < 0) row.consumed_qty += Math.abs(delta);
    }

    const kw = search.trim().toLowerCase();
    const list: TurnoverRow[] = [];
    for (const row of map.values()) {
      row.daily_usage = row.consumed_qty / windowDays;
      row.coverage_days = row.daily_usage > 0 ? row.on_hand / row.daily_usage : null;
      if (kw && !`${row.sku_code} ${row.item_name}`.toLowerCase().includes(kw)) continue;
      list.push(row);
    }

    return list.sort((a, b) => {
      if (a.coverage_days !== null && b.coverage_days !== null) return a.coverage_days - b.coverage_days;
      if (a.coverage_days !== null) return -1;
      if (b.coverage_days !== null) return 1;
      return b.on_hand - a.on_hand;
    });
  }, [balances, items, movements, search, tab, windowDays]);

  const summary = useMemo(() => {
    const totalOnHand = rows.reduce((sum, row) => sum + row.on_hand, 0);
    const totalConsumed = rows.reduce((sum, row) => sum + row.consumed_qty, 0);
    const alertCount = rows.filter((row) => row.below_safety).length;
    return {
      skuCount: rows.length,
      totalOnHand,
      totalConsumed,
      dailyAvg: totalConsumed / windowDays,
      alertCount,
    };
  }, [rows, windowDays]);

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <BarChartOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">库存周转</h1>
          </div>
          <p className="wos-page-subtitle">按统计窗口自动核算正品与耗材消耗速度及预计可用天数</p>
        </div>
        <div className="wos-header-actions">
          <Select
            style={{ width: 120 }}
            value={windowDays}
            onChange={setWindowDays}
            options={[
              { value: 30, label: "近 30 天" },
              { value: 60, label: "近 60 天" },
              { value: 90, label: "近 90 天" },
            ]}
          />
          <Input.Search
            allowClear
            placeholder="搜索 SKU / 名称"
            style={{ width: 200 }}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => void loadData()}>
            刷新
          </Button>
        </div>
      </div>

      {entityLoaded && !entityId && (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="尚未配置经营主体，暂无法统计库存周转" />
      )}

      <Card size="small">
        <Tabs
          activeKey={tab}
          onChange={(key) => setTab(key as "finished" | "consumable")}
          items={[
            { key: "finished", label: "正品周转" },
            { key: "consumable", label: "耗材周转" },
          ]}
        />

        <Row gutter={[12, 12]} style={{ marginBottom: 14 }}>
          <Col xs={12} md={6}>
            <div className="card kpi-card">
              <div className="kpi-top"><span>SKU 数 / 实时结存</span></div>
              <div className="kpi-value">{summary.skuCount} / {fmtQty(summary.totalOnHand)}</div>
            </div>
          </Col>
          <Col xs={12} md={6}>
            <div className="card kpi-card">
              <div className="kpi-top"><span>近 {windowDays} 天消耗总量</span></div>
              <div className="kpi-value">{fmtQty(summary.totalConsumed)}</div>
            </div>
          </Col>
          <Col xs={12} md={6}>
            <div className="card kpi-card">
              <div className="kpi-top"><span>日均消耗速度</span></div>
              <div className="kpi-value">{summary.dailyAvg > 0 ? `${summary.dailyAvg.toFixed(2)}/天` : "0"}</div>
            </div>
          </Col>
          <Col xs={12} md={6}>
            <div className="card kpi-card">
              <div className="kpi-top"><span>安全库存预警 SKU</span></div>
              <div className="kpi-value" style={{ color: summary.alertCount > 0 ? "#cf1322" : undefined }}>
                {summary.alertCount}
              </div>
            </div>
          </Col>
        </Row>

        <Table<TurnoverRow>
          size="small"
          rowKey="item_id"
          loading={loading}
          dataSource={rows}
          pagination={{ pageSize: 20, showSizeChanger: true }}
          scroll={{ x: 960 }}
          columns={[
            { title: "SKU 编码", dataIndex: "sku_code", width: 150, render: (v: string) => <span className="mono">{v}</span> },
            { title: "商品名称", dataIndex: "item_name", ellipsis: true },
            { title: "单位", dataIndex: "uom_code", width: 70 },
            { title: "实时结存", dataIndex: "on_hand", width: 100, align: "right", render: (v: number) => <Text strong>{fmtQty(v)}</Text> },
            { title: "安全库存", dataIndex: "safety_stock", width: 100, align: "right", render: (v: number) => fmtQty(v) },
            { title: `近${windowDays}天入库`, dataIndex: "in_qty", width: 110, align: "right", render: (v: number) => fmtQty(v) },
            { title: `近${windowDays}天消耗`, dataIndex: "consumed_qty", width: 110, align: "right", render: (v: number) => fmtQty(v) },
            {
              title: "日均消耗",
              dataIndex: "daily_usage",
              width: 100,
              align: "right",
              render: (v: number) => (v > 0 ? v.toFixed(2) : "—"),
            },
            {
              title: "预计可用天数",
              dataIndex: "coverage_days",
              width: 120,
              align: "right",
              render: (v: number | null) => {
                if (v === null) return <Text type="secondary">—</Text>;
                const days = Math.round(v * 10) / 10;
                const color = days <= 7 ? "red" : days <= 15 ? "orange" : "green";
                return <Tag color={color} style={{ marginInlineEnd: 0 }}>{days} 天</Tag>;
              },
            },
            {
              title: "库存状态",
              key: "status",
              width: 110,
              render: (_, row) => {
                if (row.on_hand <= 0) return <Tag color="red">无库存</Tag>;
                if (row.below_safety) return <Tag color="orange">低于安全库存</Tag>;
                return <Tag color="green">正常</Tag>;
              },
            },
          ]}
        />
      </Card>
    </div>
  );
}

interface PurchaseSkuRow {
  key: string;
  sku_code: string;
  item_name: string;
  inventory_type: string;
  receipt_count: number;
  total_qty: number;
  total_amount: number;
  avg_unit_cost: number | null;
  latest_date: string;
}

interface SkuCostRow {
  id: number;
  sku_code: string;
  name: string;
  item_type: string;
  packaging_mode: "bom" | "none";
  ref_cost: number;
  avg_unit_cost: number | null;
  latest_unit_cost: number | null;
  safety_stock: number;
}

interface SalesProfitRow {
  key: string;
  sku_code: string;
  goods_name: string;
  qty: number;
  outbound_qty: number;
  sales_amount: number;
  fifo_cost: number;
  packaging_cost: number;
  has_cost: boolean;
  gross_profit: number | null;
  gross_margin: number | null;
}

export function CoffeeCostProfitAnalyticsPage({ onNotify }: AnalyticsPageProps) {
  const { entityId, loaded: entityLoaded } = useDefaultEntityId(onNotify);
  const [params, setParams] = useSearchParams();
  const [localTab, setLocalTab] = useState<"purchase" | "cost" | "profit">("purchase");
  const metric = params.get("metric");
  const linked = params.get("tab") === "coffee-profit";
  const tab = linked ? (metric === "purchase" || metric === "cost" ? metric : "profit") : localTab;
  function setTab(value: typeof localTab) {
    if (!linked) return setLocalTab(value);
    const next = new URLSearchParams(params);
    next.set("metric", value);
    setParams(next);
  }
  const [search, setSearch] = useState("");
  const [selectedMonth, setSelectedMonth] = useState<Dayjs | null>(null);
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [loading, setLoading] = useState(true);
  const dateFrom = dateRange?.[0]?.format("YYYY-MM-DD") ?? "";
  const dateTo = dateRange?.[1]?.format("YYYY-MM-DD") ?? "";
  const [receipts, setReceipts] = useState<DirectGoodsReceiptDTO[]>([]);
  const [items, setItems] = useState<CoffeeItemDTO[]>([]);
  const [orders, setOrders] = useState<SalesOrderLedgerDTO[]>([]);
  const [movements, setMovements] = useState<InventoryMovementDTO[]>([]);

  const loadData = useCallback(async () => {
    if (!entityLoaded) return;
    if (!entityId) {
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const firstPage = await coffeeReceiptApi.listDirectReceipts({
        entity_id: entityId,
        status: "posted",
        page: 1,
        page_size: 200,
      });
      let allReceipts = [...firstPage.items];
      const totalPages = Math.ceil(firstPage.total / 200);
      if (totalPages > 1) {
        const rest = await Promise.all(
          Array.from({ length: totalPages - 1 }, (_, i) =>
            coffeeReceiptApi.listDirectReceipts({
              entity_id: entityId,
              status: "posted",
              page: i + 2,
              page_size: 200,
            }),
          ),
        );
        for (const pageRes of rest) {
          allReceipts = allReceipts.concat(pageRes.items);
        }
      }
      const [itemRows, orderRows, movementRows] = await Promise.all([
        coffeeApi.items(entityId),
        coffeeApi.salesOrders(entityId),
        coffeeReceiptApi.inventoryMovements({ entity_id: entityId }),
      ]);
      setReceipts(allReceipts);
      setItems(itemRows);
      setOrders(orderRows);
      setMovements(movementRows);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载成本与利润数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, entityLoaded, onNotify]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const purchaseStats = useMemo(() => {
    let totalAmount = 0;
    let finishedAmount = 0;
    let nonFinishedAmount = 0;
    const skuMap = new Map<
      string,
      PurchaseSkuRow & { receiptIds: Set<number>; latestUnitCost: number | null }
    >();

    for (const r of receipts) {
      if (dateFrom && r.receipt_date < dateFrom) continue;
      if (dateTo && r.receipt_date > dateTo) continue;
      for (const line of r.lines) {
        const qty = num(line.qty_received);
        const amount = num(line.line_cost_total);
        const unitCost = num(line.unit_cost);
        totalAmount += amount;
        if (line.inventory_type === "finished") finishedAmount += amount;
        else nonFinishedAmount += amount;

        const key = `${line.item_id}:${line.inventory_type}`;
        const existing = skuMap.get(key);
        if (existing) {
          existing.receiptIds.add(r.id);
          existing.receipt_count = existing.receiptIds.size;
          existing.total_qty += qty;
          existing.total_amount += amount;
          existing.avg_unit_cost = existing.total_qty > 0 ? existing.total_amount / existing.total_qty : null;
          if (r.receipt_date >= existing.latest_date) {
            existing.latest_date = r.receipt_date;
            existing.latestUnitCost = unitCost;
          }
        } else {
          skuMap.set(key, {
            key,
            sku_code: line.sku_code,
            item_name: line.item_name,
            inventory_type: line.inventory_type,
            receiptIds: new Set([r.id]),
            receipt_count: 1,
            total_qty: qty,
            total_amount: amount,
            avg_unit_cost: qty > 0 ? amount / qty : null,
            latest_date: r.receipt_date,
            latestUnitCost: unitCost,
          });
        }
      }
    }

    const kw = search.trim().toLowerCase();
    const rows = Array.from(skuMap.values())
      .filter((row) => (!kw ? true : `${row.sku_code} ${row.item_name}`.toLowerCase().includes(kw)))
      .sort((a, b) => b.total_amount - a.total_amount);

    return {
      receiptCount: receipts.filter((r) => (!dateFrom || r.receipt_date >= dateFrom) && (!dateTo || r.receipt_date <= dateTo)).length,
      totalAmount,
      finishedAmount,
      nonFinishedAmount,
      rows,
    };
  }, [dateFrom, dateTo, receipts, search]);

  const costRows = useMemo<SkuCostRow[]>(() => {
    const byItemId = new Map<number, { qty: number; amount: number; latestDate: string; latestCost: number | null }>();
    for (const r of receipts) {
      if (dateFrom && r.receipt_date < dateFrom) continue;
      if (dateTo && r.receipt_date > dateTo) continue;
      for (const line of r.lines) {
        const qty = num(line.qty_received);
        const amount = num(line.line_cost_total);
        const unitCost = num(line.unit_cost);
        const prev = byItemId.get(line.item_id);
        if (prev) {
          prev.qty += qty;
          prev.amount += amount;
          if (r.receipt_date >= prev.latestDate) {
            prev.latestDate = r.receipt_date;
            prev.latestCost = unitCost;
          }
        } else {
          byItemId.set(line.item_id, {
            qty,
            amount,
            latestDate: r.receipt_date,
            latestCost: unitCost,
          });
        }
      }
    }
    const kw = search.trim().toLowerCase();
    return items
      .filter((item) => (!kw ? true : `${item.sku_code} ${item.name}`.toLowerCase().includes(kw)))
      .map((item) => {
        const stat = byItemId.get(item.id);
        return {
          id: item.id,
          sku_code: item.sku_code,
          name: item.name,
          item_type: item.item_type,
          packaging_mode: item.packaging_mode,
          ref_cost: num(item.latest_purchase_unit_cost),
          avg_unit_cost: stat && stat.qty > 0 ? stat.amount / stat.qty : null,
          latest_unit_cost: stat ? stat.latestCost : null,
          safety_stock: num(item.safety_stock_qty),
        };
      });
  }, [items, receipts, search]);

  const salesStats = useMemo(() => {
    const validOrders = orders.filter((o) => {
      if (o.dispatch_status === "skipped_cancelled") return false;
      if (dateFrom && o.order_date < dateFrom) return false;
      if (dateTo && o.order_date > dateTo) return false;
      return true;
    });
    let totalSales = 0;
    let totalCost = 0;
    let soldPackagingCost = 0;
    let hasCostOrders = 0;
    const lineMap = new Map<string, SalesProfitRow>();

    for (const o of validOrders) {
      totalSales += num(o.total_sales_amount);
      if (o.fifo_cost_total !== null) {
        totalCost += num(o.fifo_cost_total);
        soldPackagingCost += num(o.packaging_cost_total);
        hasCostOrders += 1;
      }
      for (const line of o.lines) {
        const key = `${line.sku_code}:${line.goods_name}`;
        const qty = num(line.qty);
        const outQty = num(line.actual_outbound_qty);
        const amount = num(line.line_amount);
        const lineHasCost = line.fifo_cost_total !== null;
        const lineCost = line.fifo_cost_total !== null ? num(line.fifo_cost_total) : 0;
        const linePkgCost = line.packaging_cost_total != null ? num(line.packaging_cost_total) : 0;

        const existing = lineMap.get(key);
        if (existing) {
          existing.qty += qty;
          existing.outbound_qty += outQty;
          existing.sales_amount += amount;
          if (lineHasCost) {
            existing.fifo_cost += lineCost;
            existing.packaging_cost += linePkgCost;
            existing.has_cost = true;
          }
        } else {
          lineMap.set(key, {
            key,
            sku_code: line.sku_code,
            goods_name: line.goods_name,
            qty,
            outbound_qty: outQty,
            sales_amount: amount,
            fifo_cost: lineCost,
            packaging_cost: linePkgCost,
            has_cost: lineHasCost,
            gross_profit: null,
            gross_margin: null,
          });
        }
      }
    }

    const kw = search.trim().toLowerCase();
    const rows = Array.from(lineMap.values())
      .map((row) => {
        const profit = row.has_cost ? row.sales_amount - row.fifo_cost - row.packaging_cost : null;
        const margin = profit !== null && row.sales_amount > 0 ? (profit / row.sales_amount) * 100 : null;
        return { ...row, gross_profit: profit, gross_margin: margin };
      })
      .filter((row) => (!kw ? true : `${row.sku_code} ${row.goods_name}`.toLowerCase().includes(kw)))
      .sort((a, b) => b.sales_amount - a.sales_amount);

    const itemById = new Map(items.map((item) => [item.id, item]));
    let receiptPackagingCost = 0;
    for (const mv of movements) {
      if (dateFrom && mv.movement_date < dateFrom) continue;
      if (dateTo && mv.movement_date > dateTo) continue;
      if (mv.movement_type === "packaging_use") {
        receiptPackagingCost += num(mv.total_cost);
      } else if (
        mv.movement_type === "reversal" &&
        mv.source_type === "goods_receipt_reversal" &&
        itemById.get(mv.item_id)?.item_type === "consumable" &&
        num(mv.qty_delta) > 0
      ) {
        receiptPackagingCost += num(mv.total_cost);
      }
    }
    if (receiptPackagingCost < 0) receiptPackagingCost = 0;
    const allInCost = hasCostOrders > 0 ? totalCost + soldPackagingCost : null;
    const allInProfit = hasCostOrders > 0 ? totalSales - totalCost - soldPackagingCost : null;
    const allInMargin = allInProfit !== null && totalSales > 0 ? (allInProfit / totalSales) * 100 : null;

    return {
      orderCount: validOrders.length,
      totalSales,
      totalCost: hasCostOrders > 0 ? totalCost : null,
      soldPackagingCost: hasCostOrders > 0 ? soldPackagingCost : null,
      receiptPackagingCost,
      allInCost,
      allInProfit,
      allInMargin,
      rows,
    };
  }, [dateFrom, dateTo, items, movements, orders, search]);

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <PieChartOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">成本与利润</h1>
          </div>
          <p className="wos-page-subtitle">基于实际已入库采购单与销售出库 FIFO 数据自动核算</p>
        </div>
        <div className="wos-header-actions">
          <DatePicker
            picker="month"
            allowClear
            placeholder="按月份筛选"
            style={{ width: 135 }}
            value={selectedMonth}
            onChange={(m) => {
              setSelectedMonth(m);
              setDateRange(m ? [m.startOf("month"), m.endOf("month")] : null);
            }}
          />
          <DatePicker.RangePicker
            allowClear
            placeholder={["开始日期", "结束日期"]}
            style={{ width: 230 }}
            value={dateRange}
            onChange={(range) => {
              setSelectedMonth(null);
              setDateRange(range);
            }}
          />
          <Input.Search
            allowClear
            placeholder="搜索 SKU / 名称"
            style={{ width: 200 }}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => void loadData()}>
            刷新
          </Button>
        </div>
      </div>

      {entityLoaded && !entityId && (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message="尚未配置经营主体，暂无法统计成本与利润" />
      )}

      <Card size="small">
        <Tabs
          activeKey={tab}
          onChange={(key) => setTab(key as "purchase" | "cost" | "profit")}
          items={[
            { key: "purchase", label: "采购分析" },
            { key: "cost", label: "商品成本" },
            { key: "profit", label: "销售利润" },
          ]}
        />

        {tab === "purchase" && (
          <>
            <Row gutter={[12, 12]} style={{ marginBottom: 14 }}>
              <Col xs={12} md={6}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>已入库单数</span></div>
                  <div className="kpi-value">{purchaseStats.receiptCount}</div>
                </div>
              </Col>
              <Col xs={12} md={6}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>采购总金额</span></div>
                  <div className="kpi-value">{fmtMoney(purchaseStats.totalAmount)}</div>
                </div>
              </Col>
              <Col xs={12} md={6}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>正品采购金额</span></div>
                  <div className="kpi-value">{fmtMoney(purchaseStats.finishedAmount)}</div>
                </div>
              </Col>
              <Col xs={12} md={6}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>耗材采购金额</span></div>
                  <div className="kpi-value">{fmtMoney(purchaseStats.nonFinishedAmount)}</div>
                </div>
              </Col>
            </Row>
            <Table<PurchaseSkuRow>
              size="small"
              rowKey="key"
              loading={loading}
              dataSource={purchaseStats.rows}
              pagination={{ pageSize: 20, showSizeChanger: true }}
              scroll={{ x: 920 }}
              columns={[
                { title: "SKU 编码", dataIndex: "sku_code", width: 150, render: (v: string) => <span className="mono">{v}</span> },
                { title: "商品名称", dataIndex: "item_name", ellipsis: true },
                {
                  title: "类型",
                  dataIndex: "inventory_type",
                  width: 85,
                  render: (v: string) => {
                    const meta = invTypeMeta[v];
                    return <Tag color={meta?.color ?? "default"}>{meta?.text ?? v}</Tag>;
                  },
                },
                { title: "入库次数", dataIndex: "receipt_count", width: 90, align: "right" },
                { title: "累计入库数量", dataIndex: "total_qty", width: 115, align: "right", render: (v: number) => fmtQty(v) },
                { title: "累计采购金额", dataIndex: "total_amount", width: 125, align: "right", render: (v: number) => <Text strong>{fmtMoney(v)}</Text> },
                { title: "加权平均单价", dataIndex: "avg_unit_cost", width: 120, align: "right", render: (v: number | null) => fmtMoney(v) },
                { title: "最近入库日期", dataIndex: "latest_date", width: 120 },
              ]}
            />
          </>
        )}

        {tab === "cost" && (
          <Table<SkuCostRow>
            size="small"
            rowKey="id"
            loading={loading}
            dataSource={costRows}
            pagination={{ pageSize: 20, showSizeChanger: true }}
            scroll={{ x: 920 }}
            columns={[
              { title: "SKU 编码", dataIndex: "sku_code", width: 150, render: (v: string) => <span className="mono">{v}</span> },
              { title: "商品名称", dataIndex: "name", ellipsis: true },
              {
                title: "类型",
                dataIndex: "item_type",
                width: 85,
                render: (v: string) => {
                  const meta = invTypeMeta[v];
                  return <Tag color={meta?.color ?? "default"}>{meta?.text ?? v}</Tag>;
                },
              },
              {
                title: "包装模式",
                dataIndex: "packaging_mode",
                width: 110,
                render: (v: "bom" | "none") => (v === "bom" ? <Tag color="blue">按配方扣耗材</Tag> : <Tag>不自动扣减</Tag>),
              },
              { title: "档案参考成本", dataIndex: "ref_cost", width: 120, align: "right", render: (v: number) => (v > 0 ? fmtMoney(v) : "—") },
              { title: "实际采购均价", dataIndex: "avg_unit_cost", width: 120, align: "right", render: (v: number | null) => <Text strong>{fmtMoney(v)}</Text> },
              { title: "最近入库单价", dataIndex: "latest_unit_cost", width: 120, align: "right", render: (v: number | null) => fmtMoney(v) },
              { title: "安全库存", dataIndex: "safety_stock", width: 95, align: "right", render: (v: number) => fmtQty(v) },
            ]}
          />
        )}

        {tab === "profit" && (
          <>
            <Row gutter={[12, 12]} style={{ marginBottom: 14 }}>
              <Col xs={12} md={4}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>有效销售单数</span></div>
                  <div className="kpi-value">{salesStats.orderCount}</div>
                </div>
              </Col>
              <Col xs={12} md={4}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>销售总额</span></div>
                  <div className="kpi-value">{fmtMoney(salesStats.totalSales)}</div>
                </div>
              </Col>
              <Col xs={12} md={4}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>正品 FIFO 成本</span></div>
                  <div className="kpi-value">{fmtMoney(salesStats.totalCost)}</div>
                </div>
              </Col>
              <Col xs={12} md={4}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>售出耗材成本</span></div>
                  <div className="kpi-value">{fmtMoney(salesStats.soldPackagingCost)}</div>
                </div>
              </Col>
              <Col xs={12} md={4}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>含耗材总成本</span></div>
                  <div className="kpi-value">{fmtMoney(salesStats.allInCost)}</div>
                </div>
              </Col>
              <Col xs={12} md={4}>
                <div className="card kpi-card">
                  <div className="kpi-top"><span>含耗材毛利 / 毛利率</span></div>
                  <div className="kpi-value" style={{ color: salesStats.allInProfit !== null && salesStats.allInProfit < 0 ? "#cf1322" : undefined }}>
                    {fmtMoney(salesStats.allInProfit)}
                    {salesStats.allInMargin !== null ? ` (${salesStats.allInMargin.toFixed(1)}%)` : ""}
                  </div>
                </div>
              </Col>
            </Row>
            <Alert
              type="info"
              showIcon
              style={{ marginBottom: 12 }}
              message={`口径说明：毛利已按售出成品 FIFO 批次对应的入库净领用耗材成本自动扣除（与「销售单」毛利完全一致）；成品批次单价及总账 1405/5401/5601013 保持独立口径不变。累计入库领用耗材总额：${fmtMoney(salesStats.receiptPackagingCost)}。`}
            />
            <Table<SalesProfitRow>
              size="small"
              rowKey="key"
              loading={loading}
              dataSource={salesStats.rows}
              pagination={{ pageSize: 20, showSizeChanger: true }}
              scroll={{ x: 1080 }}
              columns={[
                { title: "SKU 编码", dataIndex: "sku_code", width: 150, render: (v: string) => <span className="mono">{v}</span> },
                { title: "商品名称", dataIndex: "goods_name", ellipsis: true },
                { title: "销售数量", dataIndex: "qty", width: 95, align: "right", render: (v: number) => fmtQty(v) },
                { title: "实际出库", dataIndex: "outbound_qty", width: 95, align: "right", render: (v: number) => fmtQty(v) },
                { title: "销售额", dataIndex: "sales_amount", width: 120, align: "right", render: (v: number) => <Text strong>{fmtMoney(v)}</Text> },
                { title: "正品 FIFO 成本", dataIndex: "fifo_cost", width: 120, align: "right", render: (_, row) => (row.has_cost ? fmtMoney(row.fifo_cost) : "—") },
                { title: "耗材成本", dataIndex: "packaging_cost", width: 110, align: "right", render: (_, row) => (row.has_cost ? fmtMoney(row.packaging_cost) : "—") },
                {
                  title: "含耗材毛利",
                  dataIndex: "gross_profit",
                  width: 120,
                  align: "right",
                  render: (v: number | null) => (
                    <Text type={v !== null && v < 0 ? "danger" : undefined} strong={v !== null}>
                      {fmtMoney(v)}
                    </Text>
                  ),
                },
                {
                  title: "毛利率",
                  dataIndex: "gross_margin",
                  width: 95,
                  align: "right",
                  render: (v: number | null) => (v === null ? "—" : `${v.toFixed(1)}%`),
                },
              ]}
            />
          </>
        )}
      </Card>
    </div>
  );
}
