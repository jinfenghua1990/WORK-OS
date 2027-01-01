import {
  CheckCircleOutlined,
  CloudSyncOutlined,
  DatabaseOutlined,
  LockOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SwapOutlined,
} from "@ant-design/icons";
import {
  Alert,
  Button,
  Card,
  Col,
  Modal,
  Progress,
  Row,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  TimePicker,
  Typography,
  message,
} from "antd";
import dayjs from "dayjs";
import StorageArchitecturePage from "./StorageArchitecturePage";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError } from "../../shared/api/client";
import {
  databaseCenterApi,
  type ConsistencyResult,
  type DatabaseCenterStatus,
  type DatabaseNodeStatus,
  type SyncJob,
} from "../../shared/api/databaseCenter";
import "./database-management.css";

const { Text, Title } = Typography;

const UNKNOWN = "未获取";

const chinaTime = (value: string | null | undefined) => {
  if (!value) return UNKNOWN;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return UNKNOWN;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
};

const formatSize = (bytes: number | null, mb: number | null) => {
  if (mb !== null && mb !== undefined) return `${mb.toFixed(2)} MB`;
  if (bytes === null || bytes === undefined) return UNKNOWN;
  return `${(bytes / 1_000_000).toFixed(2)} MB`;
};

const formatDuration = (ms: number | null | undefined) => {
  if (ms === null || ms === undefined) return UNKNOWN;
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} 秒` : `${Math.round(ms)} 毫秒`;
};

const connectivityTag = (node: DatabaseNodeStatus) => {
  if (node.locked) return <Tag icon={<LockOutlined />}>已锁定</Tag>;
  switch (node.connectivity) {
    case "ok":
      return <Tag color="green">连接正常</Tag>;
    case "error":
      return <Tag color="red">连接异常</Tag>;
    default:
      return <Tag>未配置</Tag>;
  }
};

const jobStatusTag = (status: string) => {
  switch (status) {
    case "succeeded":
      return <Tag color="green">成功</Tag>;
    case "warning":
      return <Tag color="orange">有差异</Tag>;
    case "failed":
      return <Tag color="red">失败</Tag>;
    case "running":
      return <Tag color="blue">执行中</Tag>;
    default:
      return <Tag>{status}</Tag>;
  }
};

const nodeName = (key: string) => {
  switch (key) {
    case "q4":
      return "极空间 Q4";
    case "neon":
      return "Neon";
    case "supabase":
      return "Supabase";
    default:
      return key;
  }
};

function KvRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="db-kv">
      <span className="db-kv-label">{label}</span>
      <span className="db-kv-value">{children}</span>
    </div>
  );
}

export default function DatabaseManagementPage({ onNavigate }: { onNavigate?: (path: string) => void } = {}) {
  if (document.getElementById("root")?.dataset.environment === "production") {
    return <>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="当前为云端正式运行环境；数据库主备同步与切换请在极空间 Q4 实例的「数据库管理中心」执行，下方展示本实例实时连接架构。"
      />
      <StorageArchitecturePage onNavigate={onNavigate} />
    </>;
  }
  return <Q4DatabaseManagement />;
}

function Q4DatabaseManagement() {
  const [status, setStatus] = useState<DatabaseCenterStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [autoSync, setAutoSync] = useState(true);
  const [scheduleTime, setScheduleTime] = useState("03:00");
  const [snapshotEnabled, setSnapshotEnabled] = useState(false);
  const [savingSchedule, setSavingSchedule] = useState(false);
  const [consistency, setConsistency] = useState<ConsistencyResult | null>(null);
  const [checkingConsistency, setCheckingConsistency] = useState(false);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    try {
      const data = await databaseCenterApi.status(signal);
      if (signal?.aborted) return;
      setStatus(data);
      setConsistency(data.consistency);
      setAutoSync(data.config.auto_sync_enabled);
      setScheduleTime(data.config.schedule_time);
      setSnapshotEnabled(data.config.snapshot_enabled);
      setError(null);
    } catch (err) {
      if (signal?.aborted) return;
      setError(err instanceof ApiError ? err.message : "无法读取数据库管理中心状态");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  // Poll a running background sync job until it settles, then refresh the overview.
  useEffect(() => {
    if (!activeJobId) return;
    let stopped = false;
    const tick = async () => {
      try {
        const job = await databaseCenterApi.getJob(activeJobId);
        if (stopped) return;
        if (job.status !== "running") {
          setActiveJobId(null);
          if (job.status === "succeeded") message.success("数据库同步完成，一致性校验通过");
          else if (job.status === "warning") message.warning("数据库同步完成，但一致性校验存在差异");
          else message.error(`数据库同步失败：${job.message}`);
          void refresh();
          return;
        }
      } catch {
        // Transient polling failure: keep polling until the job settles.
      }
      if (!stopped) window.setTimeout(tick, 2500);
    };
    void tick();
    return () => {
      stopped = true;
    };
  }, [activeJobId, refresh]);

  const primaryNode = useMemo(
    () => status?.nodes.find((node) => node.key === status.active_primary) ?? null,
    [status],
  );

  const handleSync = async () => {
    setBusyAction("sync");
    try {
      const job = await databaseCenterApi.triggerSync("auto");
      setActiveJobId(job.id);
      message.info("已启动后台同步任务");
      void refresh();
    } catch (err) {
      message.error(err instanceof ApiError ? err.message : "无法启动同步任务");
    } finally {
      setBusyAction(null);
    }
  };

  const handleSwitchPrimary = (node: DatabaseNodeStatus) => {
    Modal.confirm({
      title: `确认将 ${node.name} 切换为主库？`,
      content: (
        <div>
          <p>切换前将先执行一次同步与一致性校验，随后把运行配置的主库标记切换为 {node.name}。</p>
          <p>切换完成后需要更新运行环境的 DATABASE_URL 并重启 WORK-OS 服务。</p>
        </div>
      ),
      okText: "执行切换",
      cancelText: "取消",
      onOk: async () => {
        setBusyAction(`switch-${node.key}`);
        try {
          const result = await databaseCenterApi.switchPrimary(node.key, true, true);
          Modal.info({
            title: "主库切换配置已更新",
            width: 620,
            content: (
              <div>
                <p>
                  当前主库：{nodeName(result.active_primary)}（原主库：{nodeName(result.previous_primary)}，
                  代次：{result.generation}）
                </p>
                <Alert type="warning" showIcon message="需要重启服务" description={result.restart_instruction} />
              </div>
            ),
          });
          void refresh();
        } catch (err) {
          message.error(err instanceof ApiError ? err.message : "主库切换失败");
        } finally {
          setBusyAction(null);
        }
      },
    });
  };

  const handleSaveSchedule = async () => {
    setSavingSchedule(true);
    try {
      await databaseCenterApi.updateSchedule({
        auto_sync_enabled: autoSync,
        schedule_frequency: "daily",
        schedule_time: scheduleTime,
        snapshot_enabled: snapshotEnabled,
      });
      message.success("自动同步计划已保存");
      void refresh();
    } catch (err) {
      message.error(err instanceof ApiError ? err.message : "保存自动同步计划失败");
    } finally {
      setSavingSchedule(false);
    }
  };

  const handleConsistencyCheck = async () => {
    setCheckingConsistency(true);
    try {
      const result = await databaseCenterApi.checkConsistency();
      setConsistency(result);
      if (result.status === "ok") message.success("一致性校验通过");
      else if (result.status === "mismatch") message.warning("一致性校验存在差异");
      else message.warning(result.message || "当前无法执行一致性校验");
    } catch (err) {
      message.error(err instanceof ApiError ? err.message : "一致性检查失败");
    } finally {
      setCheckingConsistency(false);
    }
  };

  const renderNodeCard = (node: DatabaseNodeStatus) => {
    const isLocked = node.locked;
    const isNeon = node.key === "neon";
    const canSwitch = !isLocked && !node.is_primary && node.enabled;
    const quotaPercent = node.quota_warning?.used_pct ?? null;
    const quotaColor =
      quotaPercent === null
        ? "#389e0d"
        : quotaPercent >= 90
          ? "#cf1322"
          : quotaPercent >= 70
            ? "#d48806"
            : "#389e0d";
    return (
      <Card
        key={node.key}
        className={`db-node-card ${node.is_primary ? "is-primary" : ""} ${isLocked ? "is-locked" : ""}`}
        size="small"
        title={
          <Space size={8}>
            {isLocked ? <LockOutlined /> : <DatabaseOutlined />}
            <span>{node.name}</span>
          </Space>
        }
        extra={
          node.is_primary ? (
            <Tag color="green">当前主库</Tag>
          ) : isLocked ? (
            <Tag>暂未接入</Tag>
          ) : (
            <Tag color="blue">备用库</Tag>
          )
        }
      >
        {isLocked ? (
          <Alert
            type="info"
            showIcon
            message="暂未接入 · 当前线上主库已锁定保护"
            description="Supabase 节点为只读占位：禁止写入、同步和切换主库，需显式启用后方可使用。"
          />
        ) : (
          <Space direction="vertical" size={4} style={{ width: "100%" }}>
            <KvRow label="角色">{node.role_label}</KvRow>
            <KvRow label="连接状态">
              {connectivityTag(node)}
              {node.latency_ms !== null && (
                <Text type="secondary" style={{ marginLeft: 6 }}>
                  {node.latency_ms} ms
                </Text>
              )}
            </KvRow>
            <KvRow label="连接目标">{node.connection.display || (node.configured ? UNKNOWN : "未配置")}</KvRow>
            <KvRow label="Alembic 版本">{node.alembic_revision || UNKNOWN}</KvRow>
            <KvRow label="数据库大小">
              {formatSize(node.size_bytes, node.size_mb)}
              {node.quota_mb ? ` / ${node.quota_mb} MB` : ""}
            </KvRow>
            {node.quota_warning && (
              <div style={{ padding: "4px 0" }}>
                <Progress
                  size="small"
                  percent={Math.min(quotaPercent ?? 0, 100)}
                  strokeColor={quotaColor}
                  format={() => (quotaPercent === null ? UNKNOWN : `${quotaPercent}%`)}
                />
                {node.quota_warning.level !== "normal" && (
                  <Tag color={node.quota_warning.level === "critical" ? "red" : "orange"}>
                    容量预警：{node.quota_warning.level === "critical" ? "严重" : node.quota_warning.level === "warning" ? "警告" : "提醒"}
                  </Tag>
                )}
              </div>
            )}
            <KvRow label="同步标记">
              {node.marker
                ? `${node.marker.role === "primary" ? "主库" : "备用库"} · 代次 ${node.marker.generation}`
                : "尚未建立"}
            </KvRow>
            <KvRow label="最近同步">{node.last_sync_at ? chinaTime(node.last_sync_at) : "暂无记录"}</KvRow>
            {node.message && node.connectivity !== "ok" && (
              <Alert type={node.connectivity === "error" ? "error" : "warning"} showIcon message={node.message} />
            )}
            <Space wrap style={{ marginTop: 8 }}>
              {isNeon && (
                <Button
                  type="primary"
                  icon={<CloudSyncOutlined />}
                  loading={busyAction === "sync" || activeJobId !== null}
                  disabled={!node.configured || activeJobId !== null}
                  onClick={() => void handleSync()}
                >
                  立即同步
                </Button>
              )}
              {canSwitch && (
                <Button
                  icon={<SwapOutlined />}
                  loading={busyAction === `switch-${node.key}`}
                  onClick={() => handleSwitchPrimary(node)}
                >
                  切换为主库
                </Button>
              )}
              {node.is_primary && (
                <Button
                  icon={<CloudSyncOutlined />}
                  loading={busyAction === "sync" || activeJobId !== null}
                  disabled={!node.configured || activeJobId !== null}
                  onClick={() => void handleSync()}
                >
                  立即同步到备用库
                </Button>
              )}
            </Space>
          </Space>
        )}
      </Card>
    );
  };

  const historyColumns = [
    {
      title: "开始时间（北京时间）",
      dataIndex: "started_at",
      key: "started_at",
      width: 190,
      render: (value: string) => chinaTime(value),
    },
    {
      title: "方向",
      key: "direction",
      width: 170,
      render: (_: unknown, row: SyncJob) => `${nodeName(row.source)} → ${nodeName(row.target)}`,
    },
    {
      title: "触发方式",
      dataIndex: "trigger",
      key: "trigger",
      width: 90,
      render: (value: string) => (value === "schedule" ? "自动" : value === "switch" ? "切换" : "手动"),
    },
    {
      title: "状态",
      dataIndex: "status",
      key: "status",
      width: 90,
      render: (value: string) => jobStatusTag(value),
    },
    {
      title: "耗时",
      dataIndex: "duration_ms",
      key: "duration_ms",
      width: 100,
      render: (value: number | null) => formatDuration(value),
    },
    {
      title: "说明",
      dataIndex: "message",
      key: "message",
    },
  ];

  const consistencyTables = consistency?.key_tables ?? [];

  return (
    <Space className="wos-db-center" direction="vertical" size={12} style={{ width: "100%" }}>
      <Card className="db-center-panel" size="small">
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
          <div>
            <Title level={4} style={{ margin: 0 }}>
              数据库管理中心
            </Title>
            <Text type="secondary">极空间 Q4 主库 · Neon 第一备用库 · Supabase 第二备用库（锁定占位）</Text>
          </div>
          <Space wrap>
            {primaryNode && <Tag color="green">当前主库：{primaryNode.name}</Tag>}
            <Tag
              color={status?.anti_split_brain.locked ? "orange" : "green"}
              icon={<SafetyCertificateOutlined />}
            >
              防脑裂锁：{status?.anti_split_brain.locked ? "同步执行中" : "就绪"}
            </Tag>
            <Button icon={<ReloadOutlined />} loading={loading} onClick={() => void refresh()}>
              刷新状态
            </Button>
          </Space>
        </div>
        <Text type="secondary" style={{ fontSize: 12 }}>
          最后检测：{chinaTime(status?.checked_at)}（北京时间）
        </Text>
      </Card>

      {error && <Alert type="warning" showIcon message={error} />}

      <Row gutter={[12, 12]}>
        {(status?.nodes ?? []).map((node) => (
          <Col xs={24} lg={8} key={node.key}>
            {renderNodeCard(node)}
          </Col>
        ))}
      </Row>

      <Card
        className="db-center-panel"
        size="small"
        title="自动备份与同步计划"
        extra={
          <Button type="primary" loading={savingSchedule} onClick={() => void handleSaveSchedule()}>
            保存设置
          </Button>
        }
      >
        <Space wrap size={20} align="center">
          <Space>
            <Text>自动同步</Text>
            <Switch checked={autoSync} onChange={setAutoSync} />
          </Space>
          <Space>
            <Text>频率</Text>
            <Select value="daily" style={{ width: 120 }} options={[{ value: "daily", label: "每天一次" }]} />
          </Space>
          <Space>
            <Text>执行时间（北京时间）</Text>
            <TimePicker
              format="HH:mm"
              value={(() => {
                const [hour, minute] = scheduleTime.split(":").map(Number);
                return dayjs().hour(hour || 0).minute(minute || 0).second(0);
              })()}
              onChange={(value) => {
                if (value) setScheduleTime(value.format("HH:mm"));
              }}
            />
          </Space>
          <Space>
            <Text>每日 R2 pg_dump 快照</Text>
            <Switch checked={snapshotEnabled} onChange={setSnapshotEnabled} />
          </Space>
          <Text type="secondary">
            下次计划执行：{status?.config.next_run_at ? chinaTime(status.config.next_run_at) : "自动同步已关闭"}
          </Text>
        </Space>
      </Card>

      <Card
        className="db-center-panel"
        size="small"
        title="容量与一致性状态"
        extra={
          <Space>
            <Tag color={consistency?.status === "ok" ? "green" : consistency?.status === "mismatch" ? "orange" : "default"}>
              {consistency?.status === "ok"
                ? "一致性通过"
                : consistency?.status === "mismatch"
                  ? "存在差异"
                  : consistency?.status === "not_configured"
                    ? "节点未配置"
                    : consistency?.status === "locked"
                      ? "目标已锁定"
                      : "暂不可校验"}
            </Tag>
            <Button loading={checkingConsistency} onClick={() => void handleConsistencyCheck()}>
              重新检查
            </Button>
          </Space>
        }
      >
        {consistency?.message && <Alert type="info" showIcon message={consistency.message} style={{ marginBottom: 8 }} />}
        <Row gutter={[16, 8]} style={{ marginBottom: 8 }}>
          <Col xs={24} md={8}>
            <KvRow label="源节点表数量">{consistency?.table_count?.source ?? UNKNOWN}</KvRow>
          </Col>
          <Col xs={24} md={8}>
            <KvRow label="目标节点表数量">{consistency?.table_count?.target ?? UNKNOWN}</KvRow>
          </Col>
          <Col xs={24} md={8}>
            <KvRow label="表数量一致">
              {consistency?.table_count_match === undefined
                ? UNKNOWN
                : consistency.table_count_match
                  ? <CheckCircleOutlined style={{ color: "#059669" }} />
                  : <Tag color="red">不一致</Tag>}
            </KvRow>
          </Col>
        </Row>
        <Table
          rowKey="table"
          size="small"
          pagination={false}
          dataSource={consistencyTables}
          locale={{ emptyText: "暂无一致性数据" }}
          columns={[
            { title: "关键表", dataIndex: "table", key: "table" },
            { title: "源节点行数", dataIndex: "source", key: "source", render: (v: number | null) => v ?? "—" },
            { title: "目标节点行数", dataIndex: "target", key: "target", render: (v: number | null) => v ?? "—" },
            {
              title: "结果",
              dataIndex: "match",
              key: "match",
              render: (match: boolean) => (match ? <Tag color="green">一致</Tag> : <Tag color="red">不一致</Tag>),
            },
          ]}
        />
      </Card>

      <Card className="db-center-panel" size="small" title="最近同步历史与日志">
        <Table
          rowKey="id"
          size="small"
          pagination={{ pageSize: 8, hideOnSinglePage: true }}
          dataSource={status?.history ?? []}
          locale={{ emptyText: "暂无同步记录" }}
          columns={historyColumns}
          expandable={{
            expandedRowRender: (row: SyncJob) => (
              <div>
                <pre className="db-logs">{(row.logs ?? []).join("\n") || "无日志"}</pre>
                {row.snapshot && (
                  <Text type="secondary" style={{ display: "block", marginTop: 6 }}>
                    快照归档：{row.snapshot.backend} · {row.snapshot.object_key}
                    {row.snapshot.warning ? `（${row.snapshot.warning}）` : ""}
                  </Text>
                )}
              </div>
            ),
          }}
        />
      </Card>
    </Space>
  );
}
