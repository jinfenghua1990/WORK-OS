import { CloudOutlined, DatabaseOutlined, ReloadOutlined, ExportOutlined } from "@ant-design/icons";
import { Alert, Button, Card, Col, Progress, Row, Space, Table, Tag, Typography } from "antd";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import "./storage-architecture.css";

declare const __WORKOS_SOURCE_VERSION__: string | null;
const { Text, Title } = Typography;
type Status = "ok" | "error" | "unconfigured" | "unverified" | "mismatch";
type ServiceKey = "run" | "business" | "originals" | "r2";
interface BackupTarget {
  target?: string | null;
  strategy?: string | null;
  status?: string | null;
  last_backup_at?: string | null;
}
interface Service {
  key: ServiceKey; status: Status; name: string | null; region: string | null;
  version: string | null; used_bytes: number | null; quota_bytes: number | null;
  checked_at: string | null; latency_ms: number | null; details: Record<string, string | null>;
  backup_target?: BackupTarget | null;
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
const splitChinaTime = (value: string | null | undefined) => {
  const formatted = chinaTime(value);
  if (formatted === unknown) return [unknown, null] as const;
  const [datePart, timePart] = formatted.split(" ");
  return [datePart || formatted, timePart || null] as const;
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
function buildMergedDetails(item: Service) {
  const details = item.details || {};
  const detailEntries = Object.entries(details);
  const targetRegion = details["目标区域"];
  const regionDisplay = targetRegion && item.region && targetRegion.includes(item.region)
    ? targetRegion
    : (item.region || targetRegion || unknown);
  const rows: Array<[string, string]> = [
    ["项目", item.name || unknown],
    ["区域", regionDisplay],
    ["规格", item.version || unknown],
  ];
  for (const [label, value] of detailEntries) {
    if (label === "目标项目" && value && value === item.name) continue;
    if (label === "目标区域" && value && value === regionDisplay) continue;
    rows.push([label, value || unknown]);
  }
  return rows;
}
function blank(key: ServiceKey): Service {
  return { key, status: "unverified", name: null, region: null, version: null, used_bytes: null,
    quota_bytes: null, checked_at: null, latency_ms: null, details: {} };
}

export default function StorageArchitecturePage({ onNavigate }: { onNavigate?: (path: string) => void }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);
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
  const originals = snapshot?.services.find(item => item.key === "originals");
  const businessItem = snapshot?.services.find(item => item.key === "business");
  const singleDatabase = originals?.name === "业务库内原始解析行";
  const isQ4Db = Boolean(
    businessItem &&
      ((businessItem.region || "").startsWith("zspace-q4") ||
        (businessItem.name || "").includes("ZSpace Q4")),
  );
  const isNeonDb = Boolean(businessItem && (businessItem.name || "").includes("Neon"));
  const singleDbLabel = isQ4Db
    ? businessItem?.region === "zspace-q4-tailnet"
      ? "ZSpace Q4 数据库（尾网）"
      : "ZSpace Q4 数据库"
    : isNeonDb
      ? "Neon 数据库"
      : "Supabase 数据库";
  const rows = definitions
    .filter(def => !(singleDatabase && def.key === "originals"))
    .map(def => {
      const item = snapshot?.services.find(service => service.key === def.key) || blank(def.key);
      if (singleDatabase && def.key === "business") {
        return {
          ...def,
          ...item,
          label: singleDbLabel,
          role: isQ4Db ? "业务数据和原始解析行（Q4 自建单库）" : "业务数据和原始解析行",
          link: isQ4Db
            ? ""
            : isNeonDb
              ? "https://console.neon.tech/"
              : "https://supabase.com/dashboard/project/wmfdbjlugftvftketftp",
          internalLink: isQ4Db ? "/foundation/database-center" : undefined,
        };
      }
      if (def.key === "run" && item.region === "zspace-q4") {
        const viaTunnel = Boolean(item.details["公网入口"] && item.details["公网入口"]!.includes("Cloudflare Tunnel"));
        return {
          ...def,
          ...item,
          label: "ZSpace Q4 应用中心",
          role: viaTunnel ? "程序运行中心（Cloudflare Tunnel 公网直连）" : "程序运行中心（ZSpace Q4）",
          link: "https://dash.cloudflare.com/",
          internalLink: undefined as string | undefined,
        };
      }
      if (def.key === "run" && item.status === "unconfigured" && item.details["运行说明"] === "当前进程不在已识别的 Cloud Run 环境") {
        return { ...def, ...item, status: "unverified" as Status, details: { "运行说明": "当前页面由本机服务提供，云端运行状态未检测" }, internalLink: undefined as string | undefined };
      }
      return { ...def, ...item, internalLink: undefined as string | undefined };
    });
  const top = [
    ["当前前端版本", __WORKOS_SOURCE_VERSION__ || unknown],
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
      <Alert showIcon type="info" message={singleDatabase ? `当前业务数据和原始解析行存于同一个 ${singleDbLabel}，原始文件存于 Cloudflare R2。状态来自当前应用的只读检测。` : "运行状态来自当前应用的只读检测。未知容量、区域和发布时间不填入推测值。"} />
      <Card className="arch-panel arch-runtime" size="small" title="基础设施运行明细" extra={<Text type="secondary">最后检测：{chinaTime(snapshot?.checked_at)}（北京时间）</Text>}>
        <Table rowKey="key" size="small" pagination={false} dataSource={rows} scroll={{ x: 1080 }}
          rowClassName={record => `arch-row-${record.key}`}
          columns={[
            {
              title: "服务信息",
              key: "label",
              width: 205,
              render: (_, item) => (
                <div className="arch-service-cell">
                  <span className="arch-service-icon" style={{ color: item.color }}>{item.icon}</span>
                  <div className="arch-stack-cell">
                    <Text strong className="arch-service-title">{item.label}</Text>
                    <Text type="secondary" className="arch-service-role">{item.role}</Text>
                  </div>
                </div>
              ),
            },
            {
              title: "状态 / 耗时",
              key: "status",
              width: 110,
              render: (_, item) => (
                <div className="arch-stack-cell">
                  <div>{badge(item.status)}</div>
                  <div className="arch-kv-row">
                    <span>耗时：</span>
                    <Text strong className="arch-latency">{item.latency_ms === null ? unknown : item.latency_ms + " ms"}</Text>
                  </div>
                </div>
              ),
            },
            {
              title: "容量使用",
              key: "capacity",
              width: 150,
              render: (_, item) => item.key === "run" ? (
                <Text type="secondary">—</Text>
              ) : (
                <div className="arch-table-detail-cell">
                  <div><span>已用：</span><Text>{size(item.used_bytes)}</Text></div>
                  <div><span>额度：</span><Text>{size(item.quota_bytes)}</Text></div>
                  <div className="arch-usage-row"><span>使用率：</span>{usage(item)}</div>
                </div>
              ),
            },
            {
              title: "最后检测",
              key: "checked",
              width: 102,
              render: (_, item) => {
                const [datePart, timePart] = splitChinaTime(item.checked_at);
                return (
                  <div className="arch-stack-cell arch-time-stack">
                    <Text>{datePart}</Text>
                    {timePart && <Text type="secondary">{timePart}</Text>}
                  </div>
                );
              },
            },
            {
              title: "环境与检测明细",
              key: "details",
              width: 340,
              render: (_, item) => (
                <div className="arch-table-detail-cell">
                  {buildMergedDetails(item).map(([label, value]) => (
                    <div key={label}>
                      <span>{label}：</span>
                      <Text strong={label === "项目"}>{value}</Text>
                    </div>
                  ))}
                </div>
              ),
            },
            {
              title: "备份目标",
              key: "backup",
              width: 185,
              render: (_, item) => {
                const backup = item.backup_target;
                if (!backup || (!backup.target && !backup.strategy && !backup.status)) {
                  return (
                    <div className="arch-table-detail-cell arch-backup-cell">
                      <div><span>目标：</span><Text type="secondary">未配置</Text></div>
                      <div><span>状态：</span><Tag style={{ marginInlineEnd: 0 }}>待接入</Tag></div>
                    </div>
                  );
                }
                return (
                  <div className="arch-table-detail-cell arch-backup-cell">
                    <div><span>目标：</span><Text strong>{backup.target || unknown}</Text></div>
                    {backup.strategy && <div><span>策略：</span><Text>{backup.strategy}</Text></div>}
                    <div><span>状态：</span><Tag color={backup.status === "ok" ? "green" : "default"} style={{ marginInlineEnd: 0 }}>{backup.status || "待接入"}</Tag></div>
                  </div>
                );
              },
            },
            {
              title: "操作",
              key: "action",
              width: 90,
              render: (_, item) =>
                item.internalLink && onNavigate ? (
                  <Button type="link" size="small" style={{ padding: 0 }} onClick={() => onNavigate(item.internalLink!)}>
                    管理中心
                  </Button>
                ) : item.link ? (
                  <a href={item.link} target="_blank" rel="noreferrer" aria-label={item.label + " 管理"}>
                    控制台 <ExportOutlined />
                  </a>
                ) : (
                  <Text type="secondary">—</Text>
                ),
            },
          ]} />
        <Text type="secondary" style={{ fontSize: 12 }}>每项服务占一行，运行与环境明细全部直接展示并预留右侧备份目标列；容量预警：70% 黄色、90% 红色。仅在额度和用量均已获取时计算。</Text>
      </Card>
    </Space>
  );
}
