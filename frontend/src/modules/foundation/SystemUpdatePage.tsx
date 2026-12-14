import { QueryClient, useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Descriptions, Popconfirm, Space } from "antd";
import { SyncOutlined } from "@ant-design/icons";

const client = new QueryClient();
const current = document.getElementById("root")?.dataset.version;

async function checkVersion(): Promise<string | null> {
  const response = await fetch("/api/v1/system/version", {
    cache: "no-store", signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error();
  const { version } = await response.json();
  if (version !== null && (typeof version !== "string" || !/^v\d{4}\.\d{2}\.\d{2}\.\d{6}$/.test(version))) {
    throw new Error();
  }
  return version;
}

export default function SystemUpdatePage() {
  const query = useQuery({
    queryKey: ["deployed-version"], queryFn: checkVersion, retry: false,
    refetchOnMount: "always",
  }, client);
  const deployed = query.isError || query.isFetching ? null : query.data;
  const changed = current && deployed && current !== deployed;
  return (
    <Card title="系统更新" extra={
      <Button icon={<SyncOutlined />} loading={query.isFetching} onClick={() => query.refetch()}>
        检查更新
      </Button>
    }>
      <Space direction="vertical" size="large" style={{ width: "100%" }}>
        <Alert showIcon type={query.isError ? "error" : changed ? "warning" : current && deployed ? "success" : "info"}
          message={query.isFetching ? "正在检查更新…" : query.isError ? "检查失败，请稍后重试"
            : !current || !deployed ? "当前环境缺少发布版本号，无法比较"
            : changed ? "服务器版本已变更，请先保存工作再刷新页面" : "当前页面已是最新部署版本"}
          action={changed && <Popconfirm title="刷新后未保存的内容会丢失，确认刷新？"
            okText="确认刷新" cancelText="取消" onConfirm={() => window.location.reload()}>
            <Button type="primary">刷新加载</Button>
          </Popconfirm>}
        />
        <Descriptions bordered column={1} size="small">
          <Descriptions.Item label="当前页面">{current || "未标记"}</Descriptions.Item>
          <Descriptions.Item label="服务器版本">{deployed ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="上次成功检查">{query.dataUpdatedAt ? new Date(query.dataUpdatedAt).toLocaleString("zh-CN") : "—"}</Descriptions.Item>
        </Descriptions>
      </Space>
    </Card>
  );
}
