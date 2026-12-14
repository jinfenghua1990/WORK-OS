import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from "react";
import { Alert, Button, Card, Col, Empty, Progress, Row, Select, Space, Table, Tag, Typography } from "antd";
import { useSearchParams } from "react-router-dom";
import { CloudUploadOutlined, DownloadOutlined, FileSearchOutlined, ReloadOutlined } from "@ant-design/icons";
import dayjs from "dayjs";
import { l1Api, type EntityItem, type EvidenceFileItem } from "../../shared/api/l1";
import { OriginalFileModal } from "./OriginalArchive";

const { Text, Title } = Typography;

type ArchiveCategory = {
  value: string;
  label: string;
  description: string;
  monthly: boolean;
};

const CATEGORIES: ArchiveCategory[] = [
  { value: "sales_ledger", label: "销售单明细", description: "平台销售单明细账、订单商品明细", monthly: true },
  { value: "sales_outbound", label: "销售出库", description: "ERP 实际销售出库原始记录", monthly: true },
  { value: "purchase_order", label: "采购订单", description: "各采购平台原始订单及商品明细", monthly: true },
  { value: "purchase_inbound", label: "采购入库", description: "到货单、采购入库原始记录", monthly: true },
  { value: "bank_statement", label: "银行流水", description: "公司银行账户交易流水", monthly: true },
  { value: "invoice_input", label: "取得发票", description: "进项发票及发票清单原件", monthly: true },
  { value: "invoice_output", label: "开具发票", description: "销项发票及开票清单原件", monthly: true },
  { value: "contract_archive", label: "合同及附件", description: "收入合同、支出合同、补充协议及附件", monthly: false },
  { value: "bank_receipt", label: "银行回单", description: "银行回单、付款凭据", monthly: false },
  { value: "tax_return", label: "税务回执", description: "申报回执、税务证明及回执附件", monthly: false },
  { value: "general", label: "其他原始资料", description: "暂未归入上述分类的原始文件", monthly: false },
];

const MONTHLY_CATEGORIES = CATEGORIES.filter((item) => item.monthly);
const PAGE_SIZE = 200;
const DAY_MS = 24 * 60 * 60 * 1000;

function categoryOf(value: string) {
  const normalized = value.replace(/^import_/, "");
  return CATEGORIES.find((item) => item.value === normalized);
}

function formatBeijingTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(value));
}

function formatBytes(value: number) {
  if (value < 1024) return value + " B";
  if (value < 1024 * 1024) return (value / 1024).toFixed(1) + " KB";
  return (value / (1024 * 1024)).toFixed(2) + " MB";
}

function coverageFor(files: EvidenceFileItem[], category: string, month: string, entityId?: number) {
  const first = dayjs(month + "-01").startOf("month");
  const nextMonth = first.add(1, "month");
  const startMs = Date.UTC(first.year(), first.month(), 1);
  const endMs = Date.UTC(nextMonth.year(), nextMonth.month(), 1);
  const ranges = files
    .filter((file) => file.period_ym === month && file.period_start && file.period_end && categoryOf(file.file_category)?.value === category && (entityId === undefined || file.entity_id === entityId))
    .map((file) => ({
      start: Date.parse(file.period_start + "T00:00:00Z"),
      end: Date.parse(file.period_end + "T00:00:00Z") + DAY_MS,
    }))
    .filter((range) => Number.isFinite(range.start) && Number.isFinite(range.end))
    .sort((a, b) => a.start - b.start);

  let cursor = startMs;
  let coveredDays = 0;
  for (const range of ranges) {
    const rangeStart = Math.max(startMs, range.start);
    const rangeEnd = Math.min(endMs, range.end);
    if (rangeEnd <= cursor) continue;
    const coveredFrom = Math.max(cursor, rangeStart);
    if (rangeEnd > coveredFrom) {
      coveredDays += (rangeEnd - coveredFrom) / DAY_MS;
      cursor = rangeEnd;
    }
    if (cursor >= endMs) break;
  }

  const totalDays = (endMs - startMs) / DAY_MS;
  const starts = ranges.map((range) => range.start).filter((value) => value >= startMs && value < endMs);
  const ends = ranges.map((range) => range.end - DAY_MS).filter((value) => value >= startMs && value < endMs);
  return {
    coveredDays: Math.round(coveredDays),
    totalDays,
    complete: cursor >= endMs,
    rangeLabel: ranges.length
      ? dayjs(Math.min(...starts)).format("YYYY-MM-DD") + " ～ " + dayjs(Math.max(...ends)).format("YYYY-MM-DD")
      : "—",
  };
}

export function OriginalEvidenceUploadPage({ onNotify }: { onNotify: (message: string) => void }) {
  const [files, setFiles] = useState<EvidenceFileItem[]>([]);
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>();
  const [storageBackend, setStorageBackend] = useState("checking");
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [month, setMonth] = useState(dayjs().format("YYYY-MM"));
  const [category, setCategory] = useState("sales_ledger");
  const [periodStart, setPeriodStart] = useState(dayjs().startOf("month").format("YYYY-MM-DD"));
  const [periodEnd, setPeriodEnd] = useState(dayjs().endOf("month").format("YYYY-MM-DD"));
  const [filterCategory, setFilterCategory] = useState("all");
  const [selectedFile, setSelectedFile] = useState<EvidenceFileItem | null>(null);
  const [searchParams] = useSearchParams();
  const requestedFileId = Number(searchParams.get("file") || 0) || null;
  const fileInput = useRef<HTMLInputElement>(null);

  const selectedCategory = CATEGORIES.find((item) => item.value === category) ?? CATEGORIES[0];
  const r2Ready = storageBackend === "r2";

  const reload = useCallback(async () => {
    setLoading(true);
    const [healthResult, filesResult, entitiesResult] = await Promise.allSettled([
      l1Api.health(),
      l1Api.evidenceFiles(PAGE_SIZE),
      l1Api.entities(),
    ]);
    if (healthResult.status === "fulfilled") setStorageBackend(healthResult.value.storage_backend);
    else setStorageBackend("unknown");
    if (filesResult.status === "fulfilled") setFiles(filesResult.value);
    else onNotify(filesResult.reason instanceof Error ? filesResult.reason.message : "原始文件台账读取失败");
    if (entitiesResult.status === "fulfilled") {
      setEntities(entitiesResult.value.filter((item) => item.is_active));
      setEntityId((current) => current ?? entitiesResult.value.find((item) => item.is_active)?.id);
    } else {
      onNotify(entitiesResult.reason instanceof Error ? entitiesResult.reason.message : "经营主体列表读取失败");
    }
    setLoading(false);
  }, [onNotify]);

  useEffect(() => {
    void reload();
  }, [reload]);

  useEffect(() => {
    if (!requestedFileId) return;
    const match = files.find((file) => file.id === requestedFileId);
    if (match) setSelectedFile(match);
  }, [files, requestedFileId]);

  function changeMonth(value: string) {
    if (!value) return;
    const start = dayjs(value + "-01");
    setMonth(value);
    setPeriodStart(start.startOf("month").format("YYYY-MM-DD"));
    setPeriodEnd(start.endOf("month").format("YYYY-MM-DD"));
  }

  async function uploadSelected(event: ChangeEvent<HTMLInputElement>) {
    const chosen = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    if (!chosen.length) return;
    if (!r2Ready) {
      onNotify("当前运行环境未连接 Cloudflare R2，已阻止上传，避免原件落入本地或其他存储。");
      return;
    }
    if (selectedCategory.monthly) {
      if (!entityId) {
        onNotify("月度原始资料必须先选择所属公司主体。");
        return;
      }
      const start = dayjs(periodStart);
      const end = dayjs(periodEnd);
      if (!start.isValid() || !end.isValid() || start.isAfter(end) || start.format("YYYY-MM") !== month || end.format("YYYY-MM") !== month) {
        onNotify("数据开始和结束日期必须位于所选月份内，不能跨月。");
        return;
      }
    }

    setUploading(true);
    let success = 0;
    let duplicates = 0;
    const errors: string[] = [];
    try {
      for (const file of chosen) {
        if (!file.size) {
          errors.push(file.name + "：文件为空");
          continue;
        }
        if (file.size > 50 * 1024 * 1024) {
          errors.push(file.name + "：单文件超过 50 MB");
          continue;
        }
        try {
          const result = await l1Api.uploadEvidence(file, category, false, {
            r2_only: true,
            entity_id: entityId,
            require_period: selectedCategory.monthly,
            period_ym: selectedCategory.monthly ? month : undefined,
            period_start: selectedCategory.monthly ? periodStart : undefined,
            period_end: selectedCategory.monthly ? periodEnd : undefined,
          });
          success += 1;
          if (result.deduplicated) duplicates += 1;
        } catch (error) {
          errors.push(file.name + "：" + (error instanceof Error ? error.message : "上传失败"));
        }
      }
      await reload();
      const message = "R2 原件归档完成：" + success + " 个文件" + (duplicates ? "，其中 " + duplicates + " 个为已存在原件" : "");
      onNotify(errors.length ? message + "；失败 " + errors.length + " 个：" + errors.join("；") : message);
    } finally {
      setUploading(false);
    }
  }

  const monthlyRows = useMemo(() => MONTHLY_CATEGORIES.map((item) => {
    const matching = files.filter((file) => categoryOf(file.file_category)?.value === item.value && file.period_ym === month && (entityId === undefined || file.entity_id === entityId));
    const coverage = coverageFor(files, item.value, month, entityId);
    return {
      key: item.value,
      label: item.label,
      count: matching.length,
      coverage: coverage.coveredDays,
      totalDays: coverage.totalDays,
      range: coverage.rangeLabel,
      rowCountLabel: matching.length === 0 ? "—" : matching.every((file) => file.row_count != null) ? matching.reduce((sum, file) => sum + (file.row_count ?? 0), 0) : "部分待识别",
      complete: coverage.complete,
      status: matching.length === 0 ? "待上传" : coverage.complete ? "已覆盖申报范围 · 待解析核验" : "范围不完整",
    };
  }), [files, month, entityId]);

  const visibleFiles = useMemo(() => files.filter((file) => {
    if (filterCategory !== "all" && categoryOf(file.file_category)?.value !== filterCategory) return false;
    return !month || file.period_ym === month || !file.period_ym;
  }), [files, filterCategory, month]);

  const columns = [
    {
      title: "原始文件名称",
      dataIndex: "original_filename",
      key: "name",
      render: (value: string, record: EvidenceFileItem) => (
        <Space direction="vertical" size={0}>
          <Text strong>{value}</Text>
          <Text type="secondary" style={{ fontSize: 11 }}>ID #{record.id} · SHA-256 {record.sha256.slice(0, 12)}…</Text>
        </Space>
      ),
    },
    {
      title: "所属公司",
      dataIndex: "entity_id",
      key: "entity",
      render: (value: number | null) => entities.find((item) => item.id === value)?.name ?? "未指定",
    },
    {
      title: "上传入口",
      dataIndex: "file_category",
      key: "category",
      render: (value: string) => categoryOf(value)?.label ?? value,
    },
    {
      title: "数据期间",
      key: "period",
      render: (_: unknown, record: EvidenceFileItem) => record.period_ym
        ? <Space direction="vertical" size={0}><Text>{record.period_ym}</Text><Text type="secondary" style={{ fontSize: 11 }}>{record.period_start} ～ {record.period_end}</Text></Space>
        : "非月度资料",
    },
    {
      title: "上传时间（北京时间）",
      dataIndex: "created_at",
      key: "created_at",
      render: (value: string) => formatBeijingTime(value),
    },
    {
      title: "文件大小",
      dataIndex: "byte_size",
      key: "size",
      render: (value: number) => formatBytes(value),
    },
    {
      title: "原始行数（含表头）",
      key: "rows",
      render: (_: unknown, record: EvidenceFileItem) => record.row_count ?? "待识别",
    },
    {
      title: "工作表数",
      dataIndex: "sheet_count",
      key: "sheets",
      render: (value: number | null) => value ?? "—",
    },
    {
      title: "R2",
      dataIndex: "storage_backend",
      key: "r2",
      render: (value: string) => value === "r2" ? <Tag color="success">已归档</Tag> : <Tag color="warning">非 R2：{value}</Tag>,
    },
    {
      title: "Supabase Originals",
      key: "originals",
      render: () => <Tag>待解析入库</Tag>,
    },
    {
      title: "Supabase Business",
      key: "business",
      render: () => <Tag>待加工</Tag>,
    },
    {
      title: "WORK-OS",
      key: "usage",
      render: () => <Tag>待建立业务引用</Tag>,
    },
    {
      title: "操作",
      key: "actions",
      render: (_: unknown, record: EvidenceFileItem) => (
        <Space size={4}>
          <Button size="small" onClick={() => setSelectedFile(record)}><FileSearchOutlined /> 查看</Button>
          <Button size="small" href={"/api/v1/evidence/files/" + record.id + "/download"}><DownloadOutlined /></Button>
        </Space>
      ),
    },
  ];

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <div>
            <Title level={4} style={{ margin: 0 }}>原始凭证 · 原始文件上传</Title>
            <Text type="secondary">唯一原始资料入口 · 文件本体只保存到 Cloudflare R2</Text>
          </div>
          <Space wrap>
            <Tag color={r2Ready ? "success" : "warning"}>{r2Ready ? "R2 存储模式已启用" : storageBackend === "checking" ? "正在检测存储配置" : "R2 未配置"}</Tag>
            <Button icon={<ReloadOutlined />} onClick={() => void reload()} loading={loading}>刷新</Button>
          </Space>
        </div>
        <Alert
          style={{ marginTop: 12 }}
          type={r2Ready ? "info" : "warning"}
          showIcon
          message="本页面只归档原件，不直接使用数据库内容"
          description="文件二进制只写入 R2。数据库仅登记文件 ID、SHA-256、对象键、分类、申报期间、工作表数和行数等索引元数据；表格只做内存中的只读结构计数，不保存原始行、不写入 Supabase Originals，也不触发 Supabase Business 计算。PDF、图片等非表格文件不做行数统计。"
        />
      </Card>

      <Row gutter={[12, 12]}>
        <Col xs={24} sm={8}>
          <Card size="small"><Text type="secondary">最近加载文件</Text><Title level={3} style={{ margin: "4px 0 0" }}>{files.length}</Title></Card>
        </Col>
        <Col xs={24} sm={8}>
          <Card size="small"><Text type="secondary">R2 原件（最近加载）</Text><Title level={3} style={{ margin: "4px 0 0" }}>{files.filter((file) => file.storage_backend === "r2").length}</Title></Card>
        </Col>
        <Col xs={24} sm={8}>
          <Card size="small"><Text type="secondary">当前月份</Text><Title level={3} style={{ margin: "4px 0 0" }}>{month}</Title></Card>
        </Col>
      </Row>

      <Card size="small" title="原始资料上传入口">
        <Row gutter={[8, 8]}>
          {CATEGORIES.map((item) => (
            <Col xs={12} sm={8} lg={6} key={item.value}>
              <button
                type="button"
                onClick={() => setCategory(item.value)}
                style={{
                  width: "100%", minHeight: 82, padding: 12, textAlign: "left",
                  border: "1px solid " + (category === item.value ? "#1677ff" : "var(--border, #dbe2ea)"),
                  borderRadius: 8, background: category === item.value ? "#f0f5ff" : "var(--panel, #fff)",
                  cursor: "pointer",
                }}
              >
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                  <Text strong>{item.label}</Text>
                  {item.monthly && <Tag color="blue">月度</Tag>}
                </div>
                <Text type="secondary" style={{ display: "block", fontSize: 11, marginTop: 6 }}>{item.description}</Text>
              </button>
            </Col>
          ))}
        </Row>

        <div style={{ borderTop: "1px solid var(--border, #dbe2ea)", marginTop: 14, paddingTop: 14 }}>
          <Row gutter={[12, 12]} align="middle">
            <Col xs={24} md={4}>
              <Text type="secondary">当前上传入口</Text>
              <div><Text strong>{selectedCategory.label}</Text></div>
            </Col>
            <Col xs={12} md={3}>
              <Text type="secondary">所属月份</Text>
              <input className="wos-input" type="month" value={month} onChange={(event) => changeMonth(event.target.value)} style={{ width: "100%" }} />
            </Col>
            <Col xs={12} md={4}>
              <Text type="secondary">所属公司主体</Text>
              <Select value={entityId} onChange={setEntityId} placeholder="选择公司主体" style={{ width: "100%" }} options={entities.map((item) => ({ value: item.id, label: item.name }))} allowClear />
            </Col>
            <Col xs={12} md={4}>
              <Text type="secondary">数据开始日期</Text>
              <input className="wos-input" type="date" value={periodStart} onChange={(event) => setPeriodStart(event.target.value)} disabled={!selectedCategory.monthly} style={{ width: "100%" }} />
            </Col>
            <Col xs={12} md={4}>
              <Text type="secondary">数据结束日期</Text>
              <input className="wos-input" type="date" value={periodEnd} onChange={(event) => setPeriodEnd(event.target.value)} disabled={!selectedCategory.monthly} style={{ width: "100%" }} />
            </Col>
            <Col xs={24} md={7}>
              <Text type="secondary">上传原始文件</Text>
              <div style={{ display: "flex", gap: 8, marginTop: 4, flexWrap: "wrap" }}>
                <input ref={fileInput} type="file" multiple hidden onChange={uploadSelected} />
                <Button type="primary" icon={<CloudUploadOutlined />} disabled={!r2Ready || uploading} loading={uploading} onClick={() => fileInput.current?.click()}>
                  选择文件并归档到 R2
                </Button>
                <Text type="secondary" style={{ fontSize: 11, alignSelf: "center" }}>单文件不超过 50 MB</Text>
              </div>
            </Col>
          </Row>
          {!r2Ready && (
            <Alert style={{ marginTop: 12 }} type="warning" showIcon message="上传已锁定"
              description="当前后端存储配置不是 Cloudflare R2。为避免原始文件落入本地磁盘或错误存储，上传按钮已禁用。" />
          )}
          {selectedCategory.monthly && (
            <Text type="secondary" style={{ display: "block", marginTop: 10, fontSize: 12 }}>
              月度资料必须登记所属月份及实际申报范围；范围不能跨月。实际表格中的日期、行数和缺失记录将在后续解析核验阶段检查。
            </Text>
          )}
        </div>
      </Card>

      <Card size="small" title={"月度资料完整性 · " + month}>
        <Alert type="info" showIcon message="当前核验的是上传时登记的日期范围，不代表文件内部记录已经核验。"
          description="只有后续解析原始文件并核对实际日期、行数、主体、店铺或账户维度后，才能确认该月资料完整。" />
        <Table
          style={{ marginTop: 12 }}
          size="small"
          pagination={false}
          rowKey="key"
          dataSource={monthlyRows}
          columns={[
            { title: "资料类型", dataIndex: "label", key: "label" },
            { title: "应覆盖期间", key: "expected", render: () => month + "-01 ～ " + dayjs(month + "-01").endOf("month").format("YYYY-MM-DD") },
            { title: "文件数", dataIndex: "count", key: "count" },
            { title: "已登记范围", dataIndex: "range", key: "range" },
            { title: "原始行数", dataIndex: "rowCountLabel", key: "rowCount" },
            {
              title: "申报范围覆盖",
              key: "coverage",
              render: (_: unknown, record: (typeof monthlyRows)[number]) => (
                <Space direction="vertical" size={2}>
                  <Progress percent={record.totalDays ? Math.round((record.coverage / record.totalDays) * 100) : 0} size="small" style={{ width: 130 }} />
                  <Text type="secondary" style={{ fontSize: 11 }}>{record.coverage}/{record.totalDays} 天</Text>
                </Space>
              ),
            },
            {
              title: "状态",
              key: "status",
              render: (_: unknown, record: (typeof monthlyRows)[number]) => (
                <Tag color={record.count === 0 ? "default" : record.complete ? "blue" : "warning"}>{record.status}</Tag>
              ),
            },
          ]}
        />
      </Card>

      <Card size="small" title="原始文件台账">
        <div className="wos-toolbar" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
          <Text type="secondary">展示最近 200 份文件。双击文件行或点击「查看」可预览 R2 原件；上传时只做只读结构计数，不保存原始数据行。</Text>
          <Select
            value={filterCategory}
            style={{ minWidth: 180 }}
            onChange={setFilterCategory}
            options={[{ value: "all", label: "全部上传入口" }, ...CATEGORIES.map((item) => ({ value: item.value, label: item.label }))]}
          />
        </div>
        <Table
          size="small"
          loading={loading}
          rowKey="id"
          dataSource={visibleFiles}
          columns={columns as never}
          pagination={{ pageSize: 20, showSizeChanger: false }}
          onRow={(record) => ({
            onDoubleClick: () => setSelectedFile(record),
            style: { cursor: "pointer" },
          })}
          locale={{ emptyText: <Empty description="暂无原始文件，请从上方分类入口上传" /> }}
          scroll={{ x: 1250 }}
        />
      </Card>

      <OriginalFileModal file={selectedFile} onClose={() => setSelectedFile(null)} />
    </Space>
  );
}

export default OriginalEvidenceUploadPage;
