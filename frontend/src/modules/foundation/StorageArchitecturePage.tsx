import { ArrowRightOutlined, ArrowLeftOutlined, CloudOutlined, DatabaseOutlined, DesktopOutlined, ReloadOutlined, ExportOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, Descriptions, Modal, Progress, Row, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import "./storage-architecture.css";

declare const __WORKOS_BUILD_VERSION__: string | null;
const { Text, Title, Paragraph } = Typography;
type Status = "ok" | "error" | "unconfigured" | "unverified" | "mismatch";
type ServiceKey = "run" | "business" | "originals" | "r2";
interface Service {
  key: ServiceKey; status: Status; name: string | null; region: string | null;
  version: string | null; used_bytes: number | null; quota_bytes: number | null;
  checked_at: string | null; latency_ms: number | null; details: Record<string, string | null>;
}
interface Snapshot {
  environment: string; build: { version: string | null; built_at: string | null };
  backend_version: string | null; published_at: string | null; checked_at: string;
  healthy: boolean; services: Service[]; cache_seconds: number;
}
const definitions = [
  { key: "r2", label: "Cloudflare R2", role: "原始文件库", color: "#d97706", icon: <CloudOutlined />, link: "https://dash.cloudflare.com/" },
  { key: "originals", label: "Supabase Originals", role: "原始数据库", color: "#0369a1", icon: <DatabaseOutlined />, link: "https://supabase.com/dashboard" },
  { key: "business", label: "Supabase Business", role: "正式业务库", color: "#047857", icon: <DatabaseOutlined />, link: "https://supabase.com/dashboard" },
  { key: "run", label: "Google Cloud Run", role: "程序运行中心", color: "#4338ca", icon: <CloudOutlined />, link: "https://console.cloud.google.com/run" },
] as const;
const statusLabels: Record<Status, [string, string]> = {
  ok: ["green", "正常"], error: ["red", "异常"], unconfigured: ["default", "未配置"],
  unverified: ["default", "未检测"], mismatch: ["orange", "目标不匹配"],
};
const unknown = "未获取";
const chinaTime = (value: string | null | undefined) => {
  if (!value) return unknown;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? unknown : new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
  }).format(date);
};
const size = (value: number | null) => {
  if (value === null) return unknown;
  return value >= 1e9 ? (value / 1e9).toFixed(2) + " GB" : (value / 1e6).toFixed(2) + " MB";
};
const badge = (status: Status) => <Tag color={statusLabels[status][0]}>{statusLabels[status][1]}</Tag>;
function usage(service: Service) {
  if (service.key === "run") return <Text type="secondary">—</Text>;
  if (service.used_bytes === null || !service.quota_bytes) return <Text type="secondary">{unknown}</Text>;
  const percent = Math.round(service.used_bytes / service.quota_bytes * 1000) / 10;
  return <Progress size="small" percent={Math.min(percent, 100)} format={() => percent + "%"}
    strokeColor={percent >= 90 ? "#cf1322" : percent >= 70 ? "#d48806" : "#389e0d"} />;
}
function blank(key: ServiceKey): Service {
  return { key, status: "unverified", name: null, region: null, version: null, used_bytes: null,
    quota_bytes: null, checked_at: null, latency_ms: null, details: {} };
}

export default function StorageArchitecturePage() {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState<ServiceKey | null>(null);
  const refresh = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    try {
      const data = await apiFetch<Snapshot>("/api/v1/system/architecture", { signal, cache: "no-store" });
      if (!signal?.aborted) { setSnapshot(data); setError(false); }
    } catch {
      if (!signal?.aborted) { setError(true); setSnapshot(null); }
    } finally { if (!signal?.aborted) setLoading(false); }
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const tick = () => { if (document.visibilityState === "visible") void refresh(controller.signal); };
    tick();
    const timer = window.setInterval(tick, 60000);
    window.addEventListener("focus", tick);
    return () => { controller.abort(); window.clearInterval(timer); window.removeEventListener("focus", tick); };
  }, [refresh]);
  const rows = definitions.map(def => ({ ...def, ...(snapshot?.services.find(item => item.key === def.key) || blank(def.key)) }));
  const detail = rows.find(item => item.key === selected);
  const run = rows.find(item => item.key === "run")!;
  const top = [
    ["当前前端版本", __WORKOS_BUILD_VERSION__ || unknown],
    ["后端部署提交", snapshot?.backend_version || unknown],
    ["构建时间（北京时间）", chinaTime(snapshot?.build.built_at)],
    ["最近成功发布时间", chinaTime(snapshot?.published_at)],
    ["运行环境", snapshot?.environment || unknown],
    ["正式访问地址", "work-os.alsvidbike.com"],
  ];
  return (
    <Space className="wos-architecture" direction="vertical" size={12} style={{ width: "100%" }}>
      <Card className="arch-overview" size="small">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <div><Title level={4} style={{ margin: 0 }}>系统架构</Title><Text type="secondary">基础设施 · 运行状态 · 容量及数据流向</Text></div>
          <Space>{snapshot ? <Tag color={snapshot.healthy ? "green" : "orange"}>{snapshot.healthy ? "核心服务正常" : "目标架构尚未全部验证"}</Tag> : <Tag>未检测</Tag>}
            <Button icon={<ReloadOutlined />} loading={loading} onClick={() => void refresh()}>刷新检测</Button></Space>
        </div>
        <Row gutter={[16, 12]} style={{ marginTop: 16 }}>
          {top.map(([label, value]) => <Col xs={12} md={8} xl={4} key={label}><div className="arch-metric"><Text type="secondary" style={{ fontSize: 12 }}>{label}</Text>
            <div style={{ overflowWrap: "anywhere" }}>{label === "正式访问地址" ? <a href="https://work-os.alsvidbike.com" target="_blank" rel="noreferrer">{value} <ExportOutlined /></a> : <Text strong>{value}</Text>}</div></div></Col>)}
        </Row>
      </Card>
      {error && <Alert showIcon type="warning" message="无法读取当前架构状态，请检查管理员权限或接口连通性。所有运行状态均已标为未检测。" />}
      <Alert showIcon type="info" message="拓扑表示已确认的目标架构；运行状态来自当前应用只读检测。未知容量、区域和发布时间不填入推测值。" />
      <Card className="arch-panel arch-topology" size="small" title="基础设施 · 正式运行拓扑">
        <Row align="middle" justify="center" gutter={[12, 12]}>
          <Col xs={24} md={8}><Space direction="vertical" size={6} style={{ width: "100%" }}>
            {rows.filter(item => item.key !== "run").map(item => <Card key={item.key} className={`arch-service arch-${item.key}`} size="small">
              <div style={{ display: "flex", justifyContent: "space-between", gap: 6, flexWrap: "wrap" }}><Text strong style={{ color: item.color }}>{item.icon} {item.label}</Text>{badge(item.status)}</div>
            </Card>)}
          </Space></Col>
          <Col xs={24} md={1} style={{ textAlign: "center" }}><ArrowLeftOutlined /></Col>
          <Col xs={24} md={8}><Card className="arch-service arch-run" size="small" style={{ textAlign: "center" }}>
            <Title level={5} style={{ margin: "0 0 6px", color: run.color }}>{run.icon} {run.label}</Title>
            <div>WORK-OS 前端 + FastAPI 后端 + API</div><div style={{ marginTop: 8 }}>{badge(run.status)}</div>
          </Card></Col>
          <Col xs={24} md={1} style={{ textAlign: "center" }}><ArrowLeftOutlined /></Col>
          <Col xs={24} md={5}><Card className="arch-browser" size="small" style={{ textAlign: "center" }}><DesktopOutlined /> 用户浏览器</Card></Col>
        </Row>
        <Paragraph type="secondary" style={{ margin: "12px 0 0" }}>按原始文件、原始数据库、业务数据库、程序运行中心的顺序展示。箭头表示应用访问方向（由右向左）；后端独立访问各数据层，并非串行连接。</Paragraph>
      </Card>
      <Card className="arch-panel arch-runtime" size="small" title="基础设施运行明细" extra={<Text type="secondary">最后检测：{chinaTime(snapshot?.checked_at)}（北京时间）</Text>}>
        <Table rowKey="key" size="small" pagination={false} dataSource={rows} scroll={{ x: 1420 }}
          rowClassName={record => `arch-row-${record.key}`}
          expandable={{
            showExpandColumn: false,
            expandedRowKeys: rows.map(item => item.key),
            rowExpandable: () => true,
            expandedRowRender: item => (
              <div className={"arch-inline-details arch-" + item.key}>
                <div className="arch-inline-heading">检测明细</div>
                <div className="arch-inline-grid">
                  <div><span>检测耗时</span><strong>{item.latency_ms === null ? unknown : item.latency_ms + " ms"}</strong></div>
                  {Object.entries(item.details).map(([label, value]) => (
                    <div key={label}><span>{label}</span><strong>{value || unknown}</strong></div>
                  ))}
                  {Object.keys(item.details).length === 0 && <div><span>连接说明</span><strong>尚未取得检测结果</strong></div>}
                </div>
              </div>
            ),
          }}
          onRow={record => ({ onDoubleClick: () => setSelected(record.key) })}
          columns={[
            { title: "服务名称", key: "label", width: 180, render: (_, item) => <Text strong>{<span style={{ color: item.color, marginRight: 6 }}>{item.icon}</span>}{item.label}</Text> },
            { title: "服务用途", dataIndex: "role", width: 120 },
            { title: "运行状态", key: "status", width: 110, render: (_, item) => badge(item.status) },
            { title: "项目 / 服务名称", key: "name", width: 240, render: (_, item) => item.name || unknown },
            { title: "部署区域", key: "region", width: 120, render: (_, item) => item.region || unknown },
            { title: "版本 / 规格", key: "version", width: 170, render: (_, item) => item.version || unknown },
            { title: "已用容量", key: "used", width: 100, render: (_, item) => item.key === "run" ? "—" : size(item.used_bytes) },
            { title: "容量额度", key: "quota", width: 100, render: (_, item) => item.key === "run" ? "—" : size(item.quota_bytes) },
            { title: "使用率", key: "usage", width: 120, render: (_, item) => usage(item) },
            { title: "最后检测", key: "checked", width: 175, render: (_, item) => chinaTime(item.checked_at) },
            { title: "操作", key: "action", width: 120, render: (_, item) => <Space size={4}><Button type="link" size="small" onClick={() => setSelected(item.key)}>明细</Button><a href={item.link} target="_blank" rel="noreferrer" aria-label={item.label + " 管理"}><ExportOutlined /></a></Space> },
          ]} />
        <Text type="secondary" style={{ fontSize: 12 }}>检测明细直接展示，双击服务行可查看独立详情；容量预警：70% 黄色、90% 红色。仅在额度和用量均已获取时计算。</Text>
      </Card>
      <Card className="arch-panel arch-development" size="small" title="开发、版本与备份">
        <Row gutter={[12, 12]}>
          {[
            ["Windows 本机", "开发 / 测试", "本地开发环境 · 8380"],
            ["GitHub", "代码 / 版本", "jinfenghua1990/WORK-OS"],
            ["群晖 NAS", "数据备份", "备份与恢复规划 · 状态未检测"],
          ].map(([name, role, desc], i) => <Col xs={24} md={8} key={name}><Card className={`arch-dev arch-dev-${i}`} size="small"><Text strong>{name}</Text><Tag style={{ marginLeft: 8 }}>{role}</Tag><div><Text type="secondary">{desc}</Text></div></Card></Col>)}
        </Row>
      </Card>
      <Card className="arch-panel arch-flow" size="small" title="数据流向 · 导入与加工">
        <Row align="middle" gutter={[8, 8]}>
          {[
            ["Cloudflare R2", "完整原件及附件", "#d97706"],
            ["Supabase Originals", "原样解析、追溯", "#0369a1"],
            ["Supabase Business", "去重、计算、核算", "#047857"],
            ["WORK-OS", "业务查询、财务报表", "#4338ca"],
          ].map(([name, desc, color], i) => <Col xs={24} md={6} key={name}>
            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
              <Card className={`arch-service arch-${["r2", "originals", "business", "run"][i]}`} size="small" style={{ flex: 1, minWidth: 0 }}><Text strong style={{ color }}>{name}</Text><div><Text type="secondary">{desc}</Text></div></Card>
              {i < 3 && <ArrowRightOutlined style={{ color }} />}
            </div>
          </Col>)}
        </Row>
        <Paragraph type="secondary" style={{ margin: "12px 0 0" }}>逻辑流向，不代表双库已经完成切换。原始凭证不可覆盖；日常查询优先 Business，核验与重算按需读取 Originals，原件查看读取 R2。</Paragraph>
      </Card>
      <Modal open={!!detail} title={detail?.label + " · 运行明细"} onCancel={() => setSelected(null)} footer={<Button onClick={() => setSelected(null)}>关闭</Button>} width={640}>
        {detail && <Descriptions bordered size="small" column={1} items={[
          { key: "status", label: "状态", children: badge(detail.status) },
          { key: "name", label: "实际项目 / 服务", children: detail.name || unknown },
          { key: "region", label: "区域", children: detail.region || unknown },
          { key: "version", label: "版本 / 规格", children: detail.version || unknown },
          { key: "latency", label: "检测耗时", children: detail.latency_ms === null ? unknown : detail.latency_ms + " ms" },
          { key: "checked", label: "最后检测", children: chinaTime(detail.checked_at) },
          ...Object.entries(detail.details).map(([key, value]) => ({ key, label: key, children: value || unknown })),
        ]} />}
      </Modal>
    </Space>
  );
}
