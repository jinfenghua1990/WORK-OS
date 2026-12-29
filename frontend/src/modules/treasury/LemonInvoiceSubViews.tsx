import { useCallback, useEffect, useState } from "react";
import { DeleteOutlined, PlusOutlined, SearchOutlined, TagsOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Empty, Input, message, Popconfirm, Select, Space, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";
import { copyAndOpenLemonRedRush } from "../../shared/utils/quickInvoice";

const EXTRAS_STORAGE_KEY_PREFIX = "workos_lemon_invoice_extras_v2:";
const LEGACY_EXTRAS_STORAGE_KEY = "workos_lemon_invoice_extras_v1";

function extrasStorageKey(userId: number | string): string {
  return `${EXTRAS_STORAGE_KEY_PREFIX}${userId}`;
}

function useActiveEntity(preferredEntityId?: number) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [selectedEntityId, setSelectedEntityId] = useState<number | undefined>(
    preferredEntityId && preferredEntityId > 0 ? preferredEntityId : undefined,
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadNonce, setReloadNonce] = useState(0);

  const reload = useCallback(() => {
    setReloadNonce((n) => n + 1);
  }, []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        const enabled = rows.filter((item) => item.is_active);
        setEntities(enabled);
        setSelectedEntityId((prev) => {
          if (preferredEntityId && enabled.some((e) => e.id === preferredEntityId)) {
            return preferredEntityId;
          }
          if (prev && enabled.some((e) => e.id === prev)) {
            return prev;
          }
          return enabled[0]?.id;
        });
      })
      .catch((e) => {
        if (!active) return;
        setEntities([]);
        setSelectedEntityId(preferredEntityId && preferredEntityId > 0 ? preferredEntityId : undefined);
        setError(e instanceof Error ? e.message : "读取启用经营主体失败");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [preferredEntityId, reloadNonce]);

  return {
    entities,
    entityId: selectedEntityId,
    setEntityId: setSelectedEntityId,
    loading,
    error,
    reload,
  };
}

type RedInvoiceRow = {
  id: number;
  invoice_no: string;
  issue_date: string;
  invoice_type: string;
  counterparty_name: string;
  amount_excl_tax: string;
  tax_amount: string;
  total_amount: string;
  original_invoice_no?: string | null;
  remark?: string;
  is_red: boolean;
};

type BuyerCandidate = {
  id?: string;
  customerId?: string;
  name?: string;
  customerName?: string;
  taxNo?: string;
  uscic?: string;
  type?: number;
  email?: string;
  mail?: string;
  recipientEmail?: string;
  phone?: string;
  phoneNumber?: string;
  mobile?: string;
  contactName?: string;
  receiverName?: string;
  linkMan?: string;
};

type TaxItemResult = {
  index: number;
  item_name: string;
  tax_classification_code: string;
  tax_classification_short_name: string;
  tax_rate_text: string;
  messages: string[];
  ok: boolean;
};

type ExtraTemplate = {
  id: string;
  title: string;
  content: string;
};

type CatalogItem = { id: number; source_key: string; item_name: string; default_rate: string; tax_classification_code: string; tax_classification_short_name: string; usage: string };

export function RedInvoicePanel({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [rows, setRows] = useState<RedInvoiceRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);

  const load = useCallback(async (targetPage = page, targetPageSize = pageSize) => {
    setLoading(true);
    setError("");
    try {
      const res = await apiFetch<{ items?: RedInvoiceRow[]; total?: number }>(
        `/api/v1/treasury/invoice-register/output?assignment=all&is_red=true&page=${targetPage}&page_size=${targetPageSize}`,
      );
      const items = res.items || [];
      setRows(items);
      setTotal(res.total ?? items.length);
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取红字发票记录失败");
    } finally {
      setLoading(false);
    }
  }, [page, pageSize]);

  useEffect(() => {
    void load(page, pageSize);
  }, [load, page, pageSize]);

  return (
    <Card
      size="small"
      title="红票管理（销项红字发票）"
      extra={
        <Space>
          <Button size="small" onClick={() => void load(page, pageSize)}>刷新</Button>
          <Button
            size="small"
            danger
            onClick={() => void copyAndOpenLemonRedRush(undefined, (msg) => void message.info(msg))}
          >
            去柠檬云红冲
          </Button>
          <Button size="small" type="primary" onClick={() => onNavigate("/treasury/invoices-out")}>
            前往销项-开具发票核对
          </Button>
        </Space>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="以下数据直接联动「销项-开具发票」台账中的红字发票；红蓝对冲核销仍在原台账统一处理。"
      />
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Table<RedInvoiceRow>
        rowKey="id"
        size="small"
        loading={loading}
        dataSource={rows}
        pagination={{
          current: page,
          pageSize,
          total,
          showSizeChanger: true,
          pageSizeOptions: ["15", "30", "50", "100"],
          showTotal: (n) => `共 ${n} 张`,
          onChange: (nextPage, nextPageSize) => {
            if (nextPageSize !== pageSize) {
              setPageSize(nextPageSize);
              setPage(1);
            } else {
              setPage(nextPage);
            }
          },
        }}
        locale={{ emptyText: "当前销项台账暂无红字发票" }}
        columns={[
          { title: "开票日期", dataIndex: "issue_date", width: 110 },
          { title: "红字发票号码", dataIndex: "invoice_no", width: 190, ellipsis: true },
          { title: "原蓝字发票号", dataIndex: "original_invoice_no", width: 190, render: (v: string) => v || "—" },
          { title: "购方名称", dataIndex: "counterparty_name", ellipsis: true },
          { title: "不含税金额", dataIndex: "amount_excl_tax", width: 110, align: "right" },
          { title: "税额", dataIndex: "tax_amount", width: 95, align: "right" },
          {
            title: "价税合计",
            dataIndex: "total_amount",
            width: 115,
            align: "right",
            render: (v: string) => <span style={{ color: "#cf1322", fontWeight: 600 }}>{Number(v).toFixed(2)}</span>,
          },
          {
            title: "操作",
            width: 130,
            render: (_, r) => (
              <Button
                size="small"
                type="link"
                danger
                onClick={() =>
                  void copyAndOpenLemonRedRush(
                    r.original_invoice_no || r.invoice_no,
                    (msg) => void message.info(msg),
                  )
                }
              >
                去柠檬云红冲
              </Button>
            ),
          },
        ]}
      />
    </Card>
  );
}

export function CustomerInfoPanel({
  entityId: preferredEntityId,
  liveReady,
  onUseCustomer,
  onNavigate,
}: {
  entityId?: number;
  liveReady: boolean;
  onUseCustomer: (
    name: string,
    taxId: string,
    customerId: string,
    type: 1 | 2,
    contact?: { receiverName?: string; email?: string; phone?: string },
  ) => void;
  onNavigate: (path: string) => void;
}) {
  const { entityId } = useActiveEntity(preferredEntityId);
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [items, setItems] = useState<BuyerCandidate[]>([]);

  const loadLocalParties = useCallback(async (kw: string) => {
    const parties = await l1Api.parties();
    const needle = kw.toLowerCase();
    return parties
      .filter((p) => p.is_active && (!needle || p.name.toLowerCase().includes(needle) || (p.tax_id || "").toLowerCase().includes(needle)))
      .slice(0, 100)
      .map((p): BuyerCandidate => ({
        id: String(p.id),
        customerId: String(p.id),
        customerName: p.name,
        name: p.name,
        taxNo: p.tax_id || "",
        type: 2,
      }));
  }, []);

  useEffect(() => {
    if (!liveReady) {
      void loadLocalParties("").then(setItems).catch(() => {});
    }
  }, [liveReady, loadLocalParties]);

  const handleSearch = async () => {
    const kw = keyword.trim();
    setLoading(true);
    setError("");
    try {
      if (liveReady && kw && entityId) {
        const res = await apiFetch<{ items: BuyerCandidate[] }>(
          `/api/v1/tax-integration/cloud-invoice/customers?entity_id=${entityId}&keyword=${encodeURIComponent(kw)}`,
        );
        setItems(res.items || []);
      } else {
        setItems(await loadLocalParties(kw));
      }
    } catch (e) {
      try {
        setItems(await loadLocalParties(kw));
      } catch {
        setError(e instanceof Error ? e.message : "查询客户库失败");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <Card
      size="small"
      title="客户信息（购方检索）"
      extra={
        <Button size="small" onClick={() => onNavigate("/foundation/master-data")}>
          集团主数据管理
        </Button>
      }
    >
      {!liveReady && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="正式开票通道尚未开启（需配置 LEMONCLAW_API_KEY），开启后可直接检索柠檬云客户库并一键带入「立即开票」。"
        />
      )}
      <Space style={{ marginBottom: 12 }} wrap>
        <Input
          style={{ width: 280 }}
          placeholder="输入客户名称关键字"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onPressEnter={() => void handleSearch()}
        />
        <Button
          type="primary"
          icon={<SearchOutlined />}
          loading={loading}
          onClick={() => void handleSearch()}
        >
          {liveReady ? "查询柠檬云客户" : "查询本地客商档案"}
        </Button>
      </Space>
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}
      <Table<BuyerCandidate>
        rowKey={(r, i) => String(r.customerId || r.id || i)}
        size="small"
        loading={loading}
        dataSource={items}
        locale={{ emptyText: liveReady ? "输入关键字查询购方客户" : "暂未接通柠檬云客户库" }}
        columns={[
          { title: "客户名称", render: (_, r) => r.customerName || r.name || "—" },
          { title: "纳税人识别号", width: 200, render: (_, r) => r.taxNo || r.uscic || "—" },
          {
            title: "类型",
            width: 90,
            render: (_, r) => (r.type === 1 ? <Tag>自然人</Tag> : <Tag color="blue">企业</Tag>),
          },
          {
            title: "操作",
            width: 110,
            render: (_, r) => (
              <Button
                size="small"
                type="link"
                onClick={() =>
                  onUseCustomer(
                    r.customerName || r.name || "",
                    r.taxNo || r.uscic || "",
                    String(r.customerId || r.id || ""),
                    r.type === 1 ? 1 : 2,
                    {
                      receiverName: r.receiverName || r.contactName || r.linkMan || "",
                      email: r.recipientEmail || r.email || r.mail || "",
                      phone: r.phoneNumber || r.phone || r.mobile || "",
                    },
                  )
                }
              >
                去立即开票
              </Button>
            ),
          },
        ]}
      />
    </Card>
  );
}

export function ItemCatalogPanel({
  entityId: preferredEntityId,
  liveReady,
  onUseItem,
}: {
  entityId?: number;
  liveReady: boolean;
  onUseItem: (itemName: string, rateText: string) => void;
}) {
  const {
    entities: activeEntities,
    entityId,
    setEntityId,
    loading: entitiesLoading,
    error: entitiesError,
    reload: reloadEntities,
  } = useActiveEntity(preferredEntityId);
  const [testName, setTestName] = useState("*会议展览服务*会议服务费");
  const [testRate, setTestRate] = useState("6%");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<TaxItemResult[]>([]);
  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState("");
  const [catalogSyncNote, setCatalogSyncNote] = useState("");

  const [pastedCatalog, setPastedCatalog] = useState<string[][]>([]);
  const [pasteKeyword, setPasteKeyword] = useState("");
  const pasteFields = ["项目名称", "税率/征收率", "含税标志", "商品和服务分类简称", "商品和服务税收分类编码"];
  const readPastedCatalog = (text: string) => {
    const [header, ...rows] = text.trimEnd().split(/\r?\n/).map(line => line.split("\t").map(cell => cell.trim()));
    const indices = pasteFields.map(field => header.indexOf(field));
    const items = rows.filter(row => row.some(Boolean)).map(row => indices.map(index => row[index] || ""));
    if (indices.includes(-1) || !items.length || items.some(([name, rate, included, , code]) =>
      !name || !rate || !["是", "否"].includes(included) || (code && !/^\d{19}$/.test(code)))) {
      message.error("请复制含表头的项目表，19 位税收分类编码请保留原始文本。");
      return;
    }
    setPastedCatalog(items);
    setPasteKeyword("");
  };

  const loadCatalog = useCallback(async () => {
    if (entitiesLoading) return;
    if (!entityId) {
      setCatalog([]);
      setCatalogSyncNote("");
      setCatalogError(entitiesError || "当前没有可用的启用经营主体，请先在主数据中启用主体。");
      return;
    }
    setCatalogLoading(true);
    setCatalogError("");
    setCatalogSyncNote("");
    try {
      const response = await apiFetch<{ items: CatalogItem[]; sync_note?: string }>(
        `/api/v1/tax-integration/cloud-invoice/items?entity_id=${entityId}`,
      );
      setCatalog(response.items || []);
      setCatalogSyncNote(response.sync_note || "");
    } catch (e) {
      setCatalog([]);
      setCatalogSyncNote("");
      setCatalogError(e instanceof Error ? e.message : "读取开票项目目录失败");
    } finally {
      setCatalogLoading(false);
    }
  }, [entitiesLoading, entitiesError, entityId]);

  useEffect(() => {
    void loadCatalog();
  }, [loadCatalog]);

  const handleResolve = async () => {
    if (!testName.trim()) return;
    if (!entityId) {
      setResult([]);
      setError(entitiesError || "当前没有可用的启用经营主体，无法验证税码。");
      return;
    }
    setLoading(true);
    setError("");
    try {
      if (liveReady) {
        const res = await apiFetch<{ items: TaxItemResult[] }>(
          "/api/v1/tax-integration/cloud-invoice/tax-items/resolve",
          {
            method: "POST",
            body: JSON.stringify({
              entity_id: entityId,
              rows: [{ item_name: testName.trim(), tax_rate_text: testRate }],
            }),
          },
        );
        setResult(res.items || []);
      } else {
        setResult([]);
        setError("未连接云发票，无法验证税码。");
      }
    } catch {
      setResult([]);
      setError("云端赋码失败，请检查连接后重试。");
    } finally {
      setLoading(false);
    }
  };

  const activeEntityName = activeEntities.find((e) => e.id === entityId)?.name;

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card
        size="small"
        title={activeEntityName ? `开票项目目录（${activeEntityName}）` : "开票项目目录"}
        extra={
          <Space size={8}>
            {activeEntities.length > 1 && (
              <Select
                size="small"
                style={{ minWidth: 200 }}
                value={entityId}
                options={activeEntities.map((e) => ({ value: e.id, label: e.name }))}
                onChange={setEntityId}
              />
            )}
            <Button
              size="small"
              loading={catalogLoading || entitiesLoading}
              onClick={() => {
                if (!entityId) {
                  reloadEntities();
                } else {
                  void loadCatalog();
                }
              }}
            >
              刷新
            </Button>
          </Space>
        }
      >
        {catalogError && <Alert type="error" showIcon message={catalogError} style={{ marginBottom: 10 }} />}
        {!catalogError && catalogSyncNote && (
          <Alert type="info" showIcon message={catalogSyncNote} style={{ marginBottom: 10 }} />
        )}
        <Table<CatalogItem>
          rowKey="id"
          size="small"
          pagination={catalog.length > 20 ? { pageSize: 20 } : false}
          loading={catalogLoading || entitiesLoading}
          dataSource={catalog}
          locale={{
            emptyText: catalogError ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="开票项目目录加载失败，请检查后点击刷新重试" />
            ) : (
              <Empty
                image={Empty.PRESENTED_IMAGE_SIMPLE}
                description="当前主体尚未同步云端开票项目目录。请通过获授权客户端提交首批开票项目（POST /api/v1/tax-integration/cloud-invoice/items/sync）后点击刷新查看。"
              />
            ),
          }}
          columns={[
            { title: "项目名称（含税收分类简称）", dataIndex: "item_name" },
            { title: "常用税率", dataIndex: "default_rate", width: 100 },
            { title: "税收分类编码", dataIndex: "tax_classification_code", width: 180 },
            { title: "适用业务", dataIndex: "usage", width: 200 },
            {
              title: "操作",
              width: 110,
              render: (_, r) => (
                <Button size="small" type="link" onClick={() => onUseItem(r.item_name, r.default_rate)}>
                  带入立即开票
                </Button>
              ),
            },
          ]}
        />
      </Card>
      <Card size="small" title={`云发票项目核对（${pastedCatalog.length} 条）`}>
        <Space direction="vertical" style={{ display: "flex" }}>
          <Alert type="info" showIcon message="如需临时核对导出的项目清单，可从云发票导出后复制含表头的 Excel 区域并粘贴到下方，仅供本页临时核对，刷新后清空。" />
          <Input readOnly placeholder="在这里粘贴项目表" onPaste={event => {
            event.preventDefault();
            readPastedCatalog(event.clipboardData.getData("text/plain"));
          }} />
          <Input allowClear placeholder="搜索项目、税率或编码" value={pasteKeyword} onChange={e => setPasteKeyword(e.target.value)} />
          <Table size="small" rowKey="id" pagination={{ pageSize: 20 }}
            dataSource={pastedCatalog.map((cells, id) => ({ id, cells })).filter(row => row.cells.some(value => value.includes(pasteKeyword.trim())))}
            columns={pasteFields.map((title, index) => ({ title, dataIndex: ["cells", index] }))} />
        </Space>
      </Card>
      <Card size="small" title="柠檬云税收分类编码实时赋码验证">
        <Space wrap style={{ marginBottom: 10 }}>
          <Input
            style={{ width: 260 }}
            value={testName}
            placeholder="输入商品或服务名称"
            onChange={(e) => setTestName(e.target.value)}
          />
          <Select
            style={{ width: 110 }}
            value={testRate}
            onChange={setTestRate}
            options={["13%", "9%", "6%", "5%", "3%", "1%", "0%", "免税", "不征税"].map((v) => ({ value: v, label: v }))}
          />
          <Button
            type="primary"
            icon={<TagsOutlined />}
            loading={loading}
            onClick={() => void handleResolve()}
          >
            测试赋码
          </Button>
        </Space>
        {!liveReady && (
          <Alert type="warning" showIcon message="正式开票通道尚未开启（需配置 LEMONCLAW_API_KEY）。" />
        )}
        {error && <Alert type="error" showIcon message={error} />}
        {result.length > 0 && (
          <Table<TaxItemResult>
            rowKey="index"
            size="small"
            pagination={false}
            dataSource={result}
            columns={[
              { title: "项目名称", dataIndex: "item_name" },
              { title: "税收分类编码", dataIndex: "tax_classification_code", width: 180 },
              { title: "分类简称", dataIndex: "tax_classification_short_name", width: 130 },
              { title: "返回税率", dataIndex: "tax_rate_text", width: 90 },
              {
                title: "状态",
                width: 90,
                render: (_, r) => (r.ok ? <Tag color="success">通过</Tag> : <Tag color="warning">需核对</Tag>),
              },
              {
                title: "提示",
                render: (_, r) => (r.messages?.length ? r.messages.join("；") : "—"),
              },
            ]}
          />
        )}
      </Card>
    </Space>
  );
}

function loadExtras(userId: number | string): ExtraTemplate[] {
  try {
    const raw = window.localStorage.getItem(extrasStorageKey(userId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

export function ExtraTemplatesPanel({ userId, onApplyRemark }: { userId: number | string; onApplyRemark: (text: string) => void }) {
  const [list, setList] = useState<ExtraTemplate[]>(() => loadExtras(userId));
  const [title, setTitle] = useState("");
  const [content, setContent] = useState("");

  const persist = (next: ExtraTemplate[]) => {
    setList(next);
    try {
      window.localStorage.setItem(extrasStorageKey(userId), JSON.stringify(next));
      window.localStorage.removeItem(LEGACY_EXTRAS_STORAGE_KEY);
    } catch {
      // ignore storage quota errors
    }
  };

  const handleAdd = () => {
    if (!title.trim() || !content.trim()) return;
    persist([{ id: String(Date.now()), title: title.trim(), content: content.trim() }, ...list]);
    setTitle("");
    setContent("");
  };

  return (
    <Card size="small" title="附加信息与常用备注模板（本地保存）">
      <Space direction="vertical" style={{ width: "100%", marginBottom: 14 }}>
        <Space wrap>
          <Input
            style={{ width: 200 }}
            placeholder="模板名称，如：会务备注"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <Input
            style={{ width: 380 }}
            placeholder="备注正文内容"
            value={content}
            onChange={(e) => setContent(e.target.value)}
          />
          <Button type="primary" icon={<PlusOutlined />} onClick={handleAdd} disabled={!title.trim() || !content.trim()}>
            新增模板
          </Button>
        </Space>
      </Space>
      <Table<ExtraTemplate>
        rowKey="id"
        size="small"
        pagination={false}
        dataSource={list}
        locale={{ emptyText: "暂无附加信息模板" }}
        columns={[
          { title: "模板名称", dataIndex: "title", width: 180 },
          { title: "内容", dataIndex: "content" },
          {
            title: "操作",
            width: 160,
            render: (_, r) => (
              <Space size={4}>
                <Button size="small" type="link" onClick={() => onApplyRemark(r.content)}>
                  填入立即开票备注
                </Button>
                <Popconfirm title="确认删除模板？" onConfirm={() => persist(list.filter((x) => x.id !== r.id))}>
                  <Button size="small" type="link" danger icon={<DeleteOutlined />} />
                </Popconfirm>
              </Space>
            ),
          },
        ]}
      />
    </Card>
  );
}
