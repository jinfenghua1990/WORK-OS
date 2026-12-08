import { useQuery } from "@tanstack/react-query";
import { Alert, Card, Col, Descriptions, Row, Table, Tag, Typography } from "antd";
import type { ColumnsType } from "antd/es/table";

import { systemApi, type RoadmapStage } from "@/shared/api/client";

const STAGE_COLUMNS: ColumnsType<RoadmapStage> = [
  { title: "阶段", dataIndex: "stage", width: 72, align: "center" },
  { title: "所属层级", dataIndex: "layer", width: 100 },
  { title: "建设任务", dataIndex: "title", width: 220 },
  { title: "独立验收标准", dataIndex: "acceptance" },
  {
    title: "状态",
    dataIndex: "status",
    width: 110,
    render: (status: RoadmapStage["status"]) => {
      if (status === "done") return <Tag color="success">已验收</Tag>;
      if (status === "active") return <Tag color="processing">进行中</Tag>;
      return <Tag>待开发</Tag>;
    },
  },
];

export function SystemStatusPage() {
  const healthQuery = useQuery({
    queryKey: ["system-health"],
    queryFn: systemApi.getHealth,
  });

  const roadmapQuery = useQuery({
    queryKey: ["system-roadmap"],
    queryFn: systemApi.getRoadmap,
  });

  const health = healthQuery.data;

  return (
    <Row gutter={[16, 16]}>
      <Col span={24}>
        <Alert
          type="info"
          showIcon
          message="阶段 0 公共工程框架已就绪"
          description="本工程运行于独立本机目录、独立 PostgreSQL 实例与抽象 StorageBackend，绝不连接旧 Work-OS 数据库或旧代码。"
        />
      </Col>

      <Col span={24}>
        <Card title="运行底座体检" loading={healthQuery.isLoading}>
          {healthQuery.isError ? (
            <Alert type="error" message={(healthQuery.error as Error).message} />
          ) : (
            <Descriptions bordered size="small" column={3}>
              <Descriptions.Item label="应用版本">{health?.app_version ?? "-"}</Descriptions.Item>
              <Descriptions.Item label="数据库代数">{health?.schema_epoch ?? "-"}</Descriptions.Item>
              <Descriptions.Item label="Alembic 基线">{health?.alembic_revision ?? "-"}</Descriptions.Item>
              <Descriptions.Item label="数据库状态">
                <Tag color={health?.db_ok ? "success" : "error"}>
                  {health?.db_ok ? "OK (PostgreSQL)" : "异常"}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="对象存储后端">{health?.storage_backend ?? "-"}</Descriptions.Item>
              <Descriptions.Item label="本位币 / 端口">
                {health ? `${health.base_currency} / :${health.app_port}` : "-"}
              </Descriptions.Item>
            </Descriptions>
          )}
        </Card>
      </Col>

      <Col span={24}>
        <Card
          title="Work-OS 2.0 分阶段实施与验收路线（0～8）"
          extra={<Typography.Text type="secondary">每阶段独立验收通过后进入下一阶段</Typography.Text>}
        >
          <Table<RoadmapStage>
            rowKey="stage"
            size="small"
            pagination={false}
            loading={roadmapQuery.isLoading}
            columns={STAGE_COLUMNS}
            dataSource={roadmapQuery.data?.stages ?? []}
          />
        </Card>
      </Col>
    </Row>
  );
}
