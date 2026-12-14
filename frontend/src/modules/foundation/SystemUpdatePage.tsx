import { QueryClient, useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Descriptions, Popconfirm, Space } from "antd";
import { SyncOutlined } from "@ant-design/icons";

export const client = new QueryClient();
const current = document.getElementById("root")?.dataset.version;

async function checkVersion(): Promise<{ version: string | null; commit: string | null }> {
  const response = await fetch("/api/v1/system/version", {
    cache: "no-store", signal: AbortSignal.timeout(10000),
  });
  if (!response.ok) throw new Error();
  const { version, commit } = await response.json();
  if (version !== null && (typeof version !== "string" || !/^v\d{4}\.\d{2}\.\d{2}\.\d{6}$/.test(version))) {
    throw new Error();
  }
  return { version, commit: typeof commit === "string" && /^[a-f0-9]{12}$/.test(commit) ? commit : null };
}

const repo = "https://github.com/jinfenghua1990/WORK-OS";

function useRelease(poll: boolean) {
  return useQuery({
    refetchInterval: poll ? 300000 : false,
    queryKey: ["deployed-version"], queryFn: checkVersion, retry: false,
    refetchOnMount: "always",
  }, client);
}

export function UpdateNotice({ onOpen }: { onOpen: () => void }) {
  const { data } = useRelease(true);
  if (!current || !data?.version || data.version === current) return null;
  return <button className="wos-search-trigger" onClick={onOpen} title="查看版本变化">
    <SyncOutlined /> 版本有变化
  </button>;
}

export default function SystemUpdatePage({ owner }: { owner: boolean }) {
  const query = useRelease(false);
  const deployed = query.isError ? null : query.data?.version;
  const commit = query.isError ? null : query.data?.commit;
  const changed = current && deployed && current !== deployed;
  return (
    <Card size="small" title="系统运行与更新" extra={
      <Button icon={<SyncOutlined />} loading={query.isFetching} onClick={() => query.refetch()}>
        检查更新
      </Button>
    }>
      <Space direction="vertical" size="large" style={{ width: "100%" }}>
        <Alert showIcon type={query.isError ? "error" : changed ? "warning" : current && deployed ? "success" : "info"}
          message={query.isFetching ? "正在检查更新…" : query.isError ? "检查失败，请稍后重试"
            : !current || !deployed ? "当前环境未标记发布版本，暂时无法比较"
            : changed ? "服务器版本已变更，请先保存工作再刷新页面" : "当前页面与线上版本一致 · 每 5 分钟自动检查"}
          action={changed && <Popconfirm title="刷新后未保存的内容会丢失，确认刷新？"
            okText="确认刷新" cancelText="取消" onConfirm={() => window.location.reload()}>
            <Button type="primary">刷新更新</Button>
          </Popconfirm>}
        />
        <Descriptions bordered column={{ xs: 1, sm: 1, md: 2, lg: 3, xl: 3, xxl: 3 }} size="small">
          <Descriptions.Item label="当前页面">{current || "未标记"}</Descriptions.Item>
          <Descriptions.Item label="服务器版本">{deployed ?? "—"}</Descriptions.Item>
          <Descriptions.Item label="发布标记时间（北京）">{deployed ? deployed.slice(1).replace(/^(....)\.(..)\.(..)\.(..)(..)(..)$/, "$1-$2-$3 $4:$5:$6") : "未标记"}</Descriptions.Item>
          {owner && <Descriptions.Item span={3} label="GitHub">
            <Space wrap>
              {commit && <a href={`${repo}/commits/${commit}`} target="_blank" rel="noopener noreferrer">更新记录 ↗</a>}
              <span>线上提交 {commit || "未知"}</span>
              <a href={commit ? `${repo}/compare/${commit}...main` : `${repo}/commits/main`} target="_blank" rel="noopener noreferrer">
                {commit ? "与 main 对比 ↗" : "查看 main ↗"}
              </a>
              <a href={`${repo}/actions/workflows/deploy-cloud-run.yml`} target="_blank" rel="noopener noreferrer">
                前往 GitHub 手动部署 ↗
              </a>
            </Space>
          </Descriptions.Item>}
          <Descriptions.Item label="上次成功检查（北京）">{query.dataUpdatedAt ? new Date(query.dataUpdatedAt).toLocaleString("zh-CN", {timeZone:"Asia/Shanghai", hour12:false}) : "—"}</Descriptions.Item>
        </Descriptions>
      </Space>
    </Card>
  );
}
