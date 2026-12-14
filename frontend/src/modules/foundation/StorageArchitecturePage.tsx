import {
  ArrowDownOutlined, ArrowRightOutlined, CloudOutlined, DatabaseOutlined,
  DesktopOutlined, FileSearchOutlined, SafetyCertificateOutlined,
} from "@ant-design/icons";
import { Alert, Button, Card, Col, Row, Space, Tag, Typography } from "antd";

import { useQuery } from "@tanstack/react-query";
import { apiFetch, systemApi } from "../../shared/api/client";
import ReleasePanel, { client } from "./SystemUpdatePage";

type Check = { address?: string; status: string; ms?: number; bytes?: number; version?: string; region?: string; percent?: number; checked?: string };
type Snapshot = { limits?: string; primary: string; service?: string; region?: string; revision?: string; business: Check; originals: Check; r2: Check };
function color(check?: Check) {
  if (!check || check.status === "未配置") return "#929baa";
  if (check.status === "正常") return "#278052";
  return check.percent != null ? "#bd7800" : "#cb3535";
}
function Connection({ check }: { check?: Check }) {
  return <div style={{marginTop:8}}>
    <Tag color={color(check)}>{check?.status ?? "未验证"}</Tag>
    {check?.ms != null && <Text type="secondary">{check.ms} ms</Text>}
    {check?.address && <div>{check.address}</div>}
    {check?.version && <div>PostgreSQL {check.version}</div>}
    {check?.region && <div>区域 {check.region}</div>}
    {check?.checked && <>
      <div>{check.bytes == null ? "容量未知" : (check.bytes / 1048576).toFixed(2) + " MiB"}
        {check.percent != null ? " · " + check.percent + "%" : " · 未计算占比"}</div>
      <Text type="secondary">北京 {new Date(check.checked).toLocaleString("zh-CN", { timeZone:"Asia/Shanghai", hour12:false })}</Text>
    </>}
  </div>;
}

const { Text, Title, Paragraph } = Typography;

// Keep the target topology separate from live checks.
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

export default function StorageArchitecturePage({ owner }: { owner: boolean }) {
  const health = useQuery({ queryKey:["architecture-health"], queryFn: () => systemApi.getHealth(), retry:false, refetchInterval:300000 }, client);
  const checks = useQuery({
    queryKey:["architecture", owner], enabled:owner, retry:false, refetchInterval:300000,
    queryFn: () => apiFetch<Snapshot>("/api/v1/system/architecture", {cache:"no-store"}),
  }, client);
  const live = owner && !checks.isError ? checks.data : undefined;
  const services = [live?.business, live?.originals, live?.r2];
  const ok = health.data?.db_ok && health.data.status === "ok";
  const env = health.data?.app_env;
  const status = health.isError ? "检测失败" : !health.data ? "检测中" : ok ? "正常" : "异常";
  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small">
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: 8 }}>
          <Title level={4} style={{ margin: 0 }}>系统架构</Title>
          <Space wrap>
            <Tag>{env === "production" ? "Production 正式环境" : env === "development" ? "本地开发环境" : env ?? "环境待确认"}</Tag>
            <Tag color={health.isError || !health.data ? "default" : ok ? "success" : "error"}>应用与主库 · {status}</Tag>
            <Button size="small" loading={health.isFetching || checks.isFetching} onClick={() => {
              void health.refetch();
              if (owner) void checks.refetch();
            }}>重新检测</Button>
          </Space>
        </div>
        <Paragraph type="secondary" style={{ margin: "8px 0 0" }}>
          目标架构 · Google Cloud Run + Supabase 东京双库 + Cloudflare R2
        </Paragraph>
        {live && <Alert style={{marginTop:10}} showIcon type={live.primary === "Supabase Business" ? "info" : "warning"}
          message={"当前业务库配置为 " + live.primary + "。下方连通性检测仅验证访问，不代表数据迁移已完成。"} />}
        {owner && checks.isError && <Alert type="error" message="基础设施检测失败，请稍后重试" />}
      </Card>
      <ReleasePanel owner={owner} />
      <Card size="small" title="基础设施 · 目标拓扑与连接检测">
        <div style={{ textAlign: "center", maxWidth: 960, margin: "0 auto" }}>
          <div style={{ border: "1px solid var(--border, #dbe2ea)", borderRadius: 8, padding: 10, display: "inline-block", minWidth: 160 }}>
            <DesktopOutlined style={{ marginRight: 8 }} /><Text strong>用户浏览器</Text>
          </div>
          <div style={{ padding: 8 }}><ArrowDownOutlined /></div>
          <Card size="small" style={{ borderColor: "#91caff", background: "#f0f5ff", maxWidth: 480, margin: "0 auto" }}>
            <Title level={5} style={{ margin: "0 0 6px", color: "#1d39c4" }}><CloudOutlined /> Google Cloud Run</Title>
            <Text>WORK-OS 前端 + FastAPI 后端 + API</Text>
            <div style={{ marginTop: 6 }}><Tag color="blue">正式程序运行中心</Tag><Tag>{live?.region ?? "区域未验证"}</Tag></div>
            {live?.service && <div>{live.service} · {live.revision}<br/>{live.limits ?? "CPU / 内存限额未读取"}</div>}
          </Card>
          <div style={{ padding: 8 }}><ArrowDownOutlined /> 后端按需访问（独立连接）</div>
          <Row gutter={[12, 12]} justify="center">
            {[layers[2], layers[1], layers[0]].map((layer, i) => (
              <Col xs={24} md={8} key={layer.name}>
                <div style={{color:color(services[i]),fontSize:20}}><ArrowDownOutlined /></div>
                <Card size="small" style={{ height: "calc(100% - 32px)", borderTop: "3px solid " + layer.color }}>
                  <Text strong>{layer.icon} {layer.name}</Text>
                  <div style={{ marginTop: 6 }}><Tag color={layer.color}>{layer.role}</Tag></div>
                  <Text type="secondary">{layer.purpose}</Text>
                  {owner && <Connection check={services[i]} />}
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
            { name: "Hetzner CX23", role: "ALSVID 优先", detail: "不作为 WORK-OS 默认运行入口" },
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
          <Card size="small" title="容量预警规则" style={{ height: "100%" }}>
            <Paragraph type="secondary">Business 与 Originals 分别统计使用量（含索引），不得将两库容量合并使用。</Paragraph>
            <Space wrap>{warnings.map(item => <Tag key={item.value} color={item.color}>{item.value} {item.label}</Tag>)}</Space>
            <div style={{ marginTop: 12 }}><Text type="secondary">按各服务配置的独立限额计算，缺少限额或完整用量时不判定预警。</Text></div>
          </Card>
        </Col>
      </Row>
    </Space>
  );
}
