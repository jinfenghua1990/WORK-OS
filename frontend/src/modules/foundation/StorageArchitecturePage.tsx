import {
  ArrowDownOutlined, ArrowRightOutlined, CloudOutlined, DatabaseOutlined,
  DesktopOutlined, FileSearchOutlined, SafetyCertificateOutlined,
} from "@ant-design/icons";
import { Alert, Button, Card, Col, Row, Select, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useMemo, useState } from "react";
import dayjs from "dayjs";
import { l1Api, type EntityItem, type EvidenceFileItem } from "../../shared/api/l1";

const { Text, Title, Paragraph } = Typography;

// Confirmed target architecture, not a live health or capacity probe.
// Keep in sync with AGENTS.md and docs/01-ARCHITECTURE.md §5.
const layers = [
  {
    name: "Cloudflare R2", role: "原始文件库", step: "01",
    icon: <CloudOutlined />, color: "#d97706", background: "#fffbeb",
    purpose: "永久保存完整原件与附件",
    content: "Excel / CSV / PDF / 合同 / 发票附件",
    detail: "原件不可覆盖 · SHA-256 校验",
  },
  {
    name: "Supabase Originals", role: "原始数据层", step: "02",
    icon: <DatabaseOutlined />, color: "#0369a1", background: "#f0f9ff",
    purpose: "原样保存完整解析行",
    content: "银行流水、进销项发票、采购、销售原始明细",
    detail: "保留原字段、原值、顺序及来源",
    project: "WORK-OS-Production-Originals", projectId: "zkklsljbsnxxdjaydbxt",
  },
  {
    name: "Supabase Business", role: "正式业务层", step: "03",
    icon: <DatabaseOutlined />, color: "#047857", background: "#ecfdf5",
    purpose: "去重、转换、计算及财务核算",
    content: "采购、销售、库存、银行流水、会务及财务",
    detail: "日常业务唯一优先读取来源",
    project: "WORK-OS-Production-Business", projectId: "moltgkfigzzpnpcbhmxt",
  },
  {
    name: "WORK-OS", role: "日常业务界面", step: "04",
    icon: <DesktopOutlined />, color: "#4338ca", background: "#eef2ff",
    purpose: "经营管理与财务核对",
    content: "业务列表、库存、成本、利润和报表",
    detail: "正常查询无需串行访问三层存储",
  },
];

const reads = [
  { action: "日常业务查询", source: "Business", detail: "银行流水、采购、销售、库存、利润", color: "green" },
  { action: "原始明细核验 / 重新计算", source: "Originals", detail: "按批次读取原始解析行、追溯来源", color: "blue" },
  { action: "查看 / 下载原件", source: "R2", detail: "Excel、PDF、合同附件；必要时重新解析", color: "gold" },
];

const warnings = [
  { value: "70%", color: "gold", label: "容量提醒" },
  { value: "80%", color: "orange", label: "规划扩容" },
  { value: "90%", color: "red", label: "紧急处理" },
];

function formatBeijingTime(value: string) {
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(value));
}

function OriginalFileTrace({ onNavigate }: { onNavigate?: (path: string) => void }) {
  const [files, setFiles] = useState<EvidenceFileItem[]>([]);
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>();
  const [month, setMonth] = useState(dayjs().format("YYYY-MM"));
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState("");

  const reload = useCallback(async () => {
    setLoading(true);
    const [filesResult, entitiesResult] = await Promise.allSettled([l1Api.evidenceFiles(200), l1Api.entities()]);
    if (filesResult.status === "fulfilled") {
      setFiles(filesResult.value);
      setLoadError("");
    } else {
      setLoadError(filesResult.reason instanceof Error ? filesResult.reason.message : "原始文件台账读取失败");
    }
    if (entitiesResult.status === "fulfilled") {
      setEntities(entitiesResult.value.filter((item) => item.is_active));
      setEntityId((current) => current ?? entitiesResult.value.find((item) => item.is_active)?.id);
    }
    setLoading(false);
  }, []);

  useEffect(() => { void reload(); }, [reload]);

  const required = [
    { value: "bank_statement", label: "银行流水" },
    { value: "invoice_input", label: "取得发票" },
    { value: "invoice_output", label: "开具发票" },
    { value: "purchase_order", label: "采购订单" },
    { value: "purchase_inbound", label: "采购入库" },
    { value: "sales_ledger", label: "销售单明细" },
    { value: "sales_outbound", label: "销售出库" },
  ];
  const normalize = (value: string) => value.replace(/^import_/, "");
  const monthlyRows = useMemo(() => required.map((item) => {
    const matching = files.filter((file) => normalize(file.file_category) === item.value && file.period_ym === month && (entityId === undefined || file.entity_id === entityId));
    const first = dayjs(month + "-01").startOf("month");
    const endExclusive = first.add(1, "month").valueOf();
    const startMs = first.valueOf();
    const intervals = matching.filter((file) => file.period_start && file.period_end).map((file) => ({
      start: Date.parse(file.period_start + "T00:00:00Z"),
      end: Date.parse(file.period_end + "T00:00:00Z") + 86400000,
    })).sort((x, y) => x.start - y.start);
    let cursor = startMs;
    let covered = 0;
    for (const interval of intervals) {
      const left = Math.max(startMs, interval.start);
      const right = Math.min(endExclusive, interval.end);
      if (right <= cursor) continue;
      const from = Math.max(cursor, left);
      if (right > from) { covered += (right - from) / 86400000; cursor = right; }
      if (cursor >= endExclusive) break;
    }
    const total = first.daysInMonth();
    const complete = cursor >= endExclusive;
    return {
      key: item.value,
      label: item.label,
      count: matching.length,
      coverage: Math.round(covered),
      total,
      complete,
      status: matching.length === 0 ? "待上传" : complete ? "申报范围已覆盖 · 待解析核验" : "范围不完整",
    };
  }), [files, month, entityId]);

  const columns = [
    { title: "原始文件", dataIndex: "original_filename", key: "name" },
    { title: "所属公司", dataIndex: "entity_id", key: "entity", render: (value: number | null) => entities.find((item) => item.id === value)?.name ?? "未指定" },
    { title: "上传入口", dataIndex: "file_category", key: "category", render: (value: string) => required.find((item) => item.value === normalize(value))?.label ?? value },
    { title: "数据期间", key: "period", render: (_: unknown, row: EvidenceFileItem) => row.period_ym ? row.period_ym + " · " + row.period_start + " ～ " + row.period_end : "非月度资料" },
    { title: "上传时间（北京时间）", dataIndex: "created_at", key: "created", render: (value: string) => formatBeijingTime(value) },
    { title: "原始行数", key: "rows", render: (_: unknown, row: EvidenceFileItem) => row.row_count ?? "待识别" },
    { title: "工作表数", dataIndex: "sheet_count", key: "sheets", render: (value: number | null) => value ?? "—" },
    { title: "Cloudflare R2", key: "r2", render: (_: unknown, row: EvidenceFileItem) => row.storage_backend === "r2" ? <Tag color="success">已归档</Tag> : <Tag color="warning">非 R2：{row.storage_backend}</Tag> },
    { title: "Supabase Originals", key: "originals", render: (_: unknown, row: EvidenceFileItem) => row.processing ? <Tag color="warning">旧单库批次存在</Tag> : <Tag>待接入 / 待解析</Tag> },
    { title: "Supabase Business", key: "business", render: () => <Tag>待接入 / 待加工</Tag> },
    { title: "WORK-OS 引用", key: "usage", render: () => <Tag>待建立业务引用</Tag> },
  ];

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small" title="月度数据完整性监控">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
          <Text type="secondary">按上传时登记的申报范围检查覆盖；实际文件内部日期和行数仍需后续解析核验。</Text>
          <Space wrap>
            <Select value={entityId} onChange={setEntityId} placeholder="选择公司主体" style={{ minWidth: 180 }} options={entities.map((item) => ({ value: item.id, label: item.name }))} allowClear />
            <input className="wos-input" type="month" value={month} onChange={(event) => setMonth(event.target.value)} />
            <Button onClick={() => onNavigate?.("/evidence/files")}>上传原始文件</Button>
          </Space>
        </div>
        <Table size="small" style={{ marginTop: 10 }} pagination={false} rowKey="key" dataSource={monthlyRows} columns={[
          { title: "资料类型", dataIndex: "label", key: "label" },
          { title: "应覆盖期间", key: "period", render: () => month + "-01 ～ " + dayjs(month + "-01").endOf("month").format("YYYY-MM-DD") },
          { title: "文件数", dataIndex: "count", key: "count" },
          { title: "申报范围覆盖", key: "coverage", render: (_: unknown, row: (typeof monthlyRows)[number]) => <Space><Text>{row.coverage}/{row.total} 天</Text><Tag color={row.count === 0 ? "default" : row.complete ? "blue" : "warning"}>{row.status}</Tag></Space> },
        ]} />
      </Card>
      <Card size="small" title="原始文件加工追踪">
        <Alert type="info" showIcon message="每份原件都沿 R2 → Originals → Business → WORK-OS 追踪。"
          description="目前页面只把已实测的 R2 归档状态和旧单库历史批次如实展示；双 Supabase 接入未验收前，不会将待接入状态标成已入库或已加工。" />
        {loadError && <Alert style={{ marginTop: 8 }} type="warning" message={loadError} />}
        <Table
          style={{ marginTop: 10 }} size="small" loading={loading} rowKey="id"
          dataSource={files.filter((file) => (file.period_ym === month || !file.period_ym) && (entityId === undefined || file.entity_id === entityId))}
          columns={columns as never} pagination={{ pageSize: 10, showSizeChanger: false }} scroll={{ x: 1200 }}
          onRow={(record) => ({ onDoubleClick: () => onNavigate?.("/evidence/files?file=" + record.id), style: { cursor: "pointer" } })}
          locale={{ emptyText: "当前月份暂无原始文件" }}
        />
      </Card>
    </Space>
  );
}

export default function StorageArchitecturePage({ onNavigate }: { onNavigate?: (path: string) => void }) {
  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
          <Title level={4} style={{ margin: 0 }}>系统架构</Title>
          <Tag color="blue">已确认目标架构</Tag>
        </div>
        <Paragraph type="secondary" style={{ margin: "8px 0 12px" }}>
          Google Cloud Run + Supabase 东京双库 + Cloudflare R2 · 本地开发优先
        </Paragraph>
        <Alert showIcon type="info" message="本页为已确认的架构配置说明，不是实时运行监控。"
          description="项目授权及实例状态曾核对；Cloud Run 区域、实际 SQL 读写、双库代码适配、迁移、连接切换和容量监控仍需单独验收。当前不显示未实测的运行状态、容量或延迟。" />
      </Card>

      <Card size="small" title="基础设施 · 正式运行拓扑">
        <div style={{ textAlign: "center", maxWidth: 960, margin: "0 auto" }}>
          <div style={{ border: "1px solid var(--border, #dbe2ea)", borderRadius: 8, padding: 10, display: "inline-block", minWidth: 160 }}>
            <DesktopOutlined style={{ marginRight: 8 }} /><Text strong>用户浏览器</Text>
          </div>
          <div style={{ padding: 8 }}><ArrowDownOutlined /></div>
          <Card size="small" style={{ borderColor: "#91caff", background: "#f0f5ff", maxWidth: 480, margin: "0 auto" }}>
            <Title level={5} style={{ margin: "0 0 6px", color: "#1d39c4" }}><CloudOutlined /> Google Cloud Run</Title>
            <Text>WORK-OS 前端 + FastAPI 后端 + API</Text>
            <div style={{ marginTop: 6 }}><Tag color="blue">正式程序运行中心</Tag><Tag>东京优先 · 区域待验证</Tag></div>
          </Card>
          <div style={{ padding: 8 }}><ArrowDownOutlined /> 后端按需访问（独立连接）</div>
          <Row gutter={[12, 12]} justify="center">
            {[layers[2], layers[1], layers[0]].map(layer => (
              <Col xs={24} md={8} key={layer.name}>
                <Card size="small" style={{ height: "100%", borderTop: "3px solid " + layer.color }}>
                  <Text strong>{layer.icon} {layer.name}</Text>
                  <div style={{ marginTop: 6 }}><Tag color={layer.color}>{layer.role}</Tag></div>
                  <Text type="secondary">{layer.purpose}</Text>
                </Card>
              </Col>
            ))}
          </Row>
        </div>
        <Paragraph type="secondary" style={{ margin: "12px 0 0" }}>此图描述正式目标运行关系；用户只访问 WORK-OS，后端按用途读取对应数据库或对象存储，不要求三者串行连接。</Paragraph>
      </Card>

      <Card size="small" title="开发、版本与备份">
        <Row gutter={[12, 12]}>
          {[
            { name: "Windows 本机", role: "开发 / 测试", detail: "本地优先 · 8380 · 隔离验证后发布" },
            { name: "GitHub", role: "代码 / 规范", detail: "版本记录、架构规则及受控发布" },
            { name: "群晖 NAS", role: "数据备份", detail: "本地备份 · 可选恢复或备用部署" },
            { name: "Neon", role: "暂停使用", detail: "保留旧库 · 不作为目标运行依赖" },
          ].map(resource => (
            <Col xs={24} sm={12} lg={8} key={resource.name}>
              <Card size="small" style={{ height: "100%" }}>
                <Text strong>{resource.name}</Text><div style={{ margin: "6px 0" }}><Tag>{resource.role}</Tag></div>
                <Text type="secondary">{resource.detail}</Text>
              </Card>
            </Col>
          ))}
        </Row>
      </Card>

      <Card size="small" title="数据流向 · 导入与加工">
        <Row gutter={[12, 12]} align="stretch">
          {layers.map((layer, index) => (
            <Col xs={24} sm={12} xl={6} key={layer.step} style={{ display: "flex", flexDirection: "column" }}>
              <div style={{ border: "1px solid var(--border, #dbe2ea)", borderTop: "3px solid " + layer.color, borderRadius: 8, padding: 14, flex: 1, minWidth: 0 }}>
                <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 }}>
                  <span style={{ display: "inline-flex", alignItems: "center", justifyContent: "center", width: 36, height: 36, borderRadius: 8, background: layer.background, color: layer.color, fontSize: 20 }}>{layer.icon}</span>
                  <Text type="secondary">{layer.step} {index < layers.length - 1 && <ArrowRightOutlined />}</Text>
                </div>
                <Title level={5} style={{ margin: "0 0 4px", overflowWrap: "anywhere" }}>{layer.name}</Title>
                <Tag style={{ marginBottom: 10 }} color={layer.color}>{layer.role}</Tag>
                <Paragraph strong style={{ marginBottom: 6 }}>{layer.purpose}</Paragraph>
                <Paragraph type="secondary" style={{ marginBottom: 8 }}>{layer.content}</Paragraph>
                <Text type="secondary" style={{ fontSize: 12 }}>{layer.detail}</Text>
                {layer.project && (
                  <div style={{ borderTop: "1px solid var(--border, #dbe2ea)", paddingTop: 8, marginTop: 10, overflowWrap: "anywhere" }}>
                    <Text type="secondary" style={{ fontSize: 11 }}>项目名称</Text>
                    <div>{layer.project}</div>
                    <Text type="secondary" style={{ fontSize: 11 }}>项目 ID · 东京</Text>
                    <div><Text code style={{ fontSize: 11, whiteSpace: "normal", overflowWrap: "anywhere" }}>{layer.projectId}</Text></div>
                  </div>
                )}
              </div>
              {index < layers.length - 1 && <div style={{ textAlign: "center", color: layer.color, paddingTop: 8, fontSize: 12 }}><ArrowDownOutlined /> {["解析原件", "校验 / 去重 / 加工", "提供业务查询"][index]}</div>}
            </Col>
          ))}
        </Row>
        <Paragraph type="secondary" style={{ margin: "12px 0 0" }}>
          以上是逻辑数据流，实际由 WORK-OS 后端进行文件解析、数据库读写与校验，并非数据库之间直接互连。禁止跨库 SQL JOIN 或外键。
        </Paragraph>
      </Card>

      <OriginalFileTrace onNavigate={onNavigate} />

      <Card size="small" title={<Space><FileSearchOutlined />日常读取路径</Space>}>
        <Row gutter={[12, 12]}>
          {reads.map(row => (
            <Col xs={24} md={8} key={row.source}>
              <Card size="small" style={{ height: "100%" }}>
                <Text strong>{row.action}</Text>
                <div style={{ margin: "10px 0" }}><Text>WORK-OS 后端 </Text><ArrowRightOutlined /><Tag color={row.color} style={{ marginLeft: 8 }}>{row.source}</Tag></div>
                <Text type="secondary">{row.detail}</Text>
              </Card>
            </Col>
          ))}
        </Row>
      </Card>

      <Row gutter={[12, 12]}>
        <Col xs={24} xl={14}>
          <Card size="small" title={<Space><SafetyCertificateOutlined />执行原则</Space>} style={{ height: "100%" }}>
            <div style={{ display: "grid", gap: 8 }}>
              {[
                "R2 原件与 Originals 原始行不可被业务操作覆盖或删除。",
                "Business 保存必要来源引用；正常查询不串行读取三层。",
                "仅通过后端稳定引用与批次校验跨库追溯；缺失原始数据须阻断重算。",
                "两库连接独立；旧 Supabase 不再作为目标库，不擅自删除历史数据。",
                "本地先验证，正式切换前备份、核对及验收；R2 配置保持不变。",
              ].map(rule => <div key={rule}><SafetyCertificateOutlined style={{ color: "#047857", marginRight: 8 }} />{rule}</div>)}
            </div>
          </Card>
        </Col>
        <Col xs={24} xl={10}>
          <Card size="small" title="容量预警规划 · 非实时" style={{ height: "100%" }}>
            <Paragraph type="secondary">Business 与 Originals 分别统计使用量（含索引），不得将两库容量合并使用。</Paragraph>
            <Space wrap>{warnings.map(item => <Tag key={item.value} color={item.color}>{item.value} {item.label}</Tag>)}</Space>
            <div style={{ marginTop: 12 }}><Text type="secondary">当前使用量：未接入实时检测 · 阈值按实际项目限额计算。</Text></div>
          </Card>
        </Col>
      </Row>
    </Space>
  );
}
