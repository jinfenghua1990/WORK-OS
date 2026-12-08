import { Card, Descriptions, Result, Tag } from "antd";

interface StagePlaceholderPageProps {
  layer: string;
  stageLabel: string;
  title: string;
  description: string;
  boundaries: string[];
}

export function StagePlaceholderPage({
  layer,
  stageLabel,
  title,
  description,
  boundaries,
}: StagePlaceholderPageProps) {
  return (
    <Card>
      <Result
        status="info"
        title={title}
        subTitle={description}
        extra={[
          <Tag color="blue" key="layer">{layer}</Tag>,
          <Tag color="gold" key="stage">{stageLabel}</Tag>,
        ]}
      />
      <Descriptions bordered size="small" column={1} title="模块边界与冻结规则">
        {boundaries.map((rule, idx) => (
          <Descriptions.Item key={idx} label={`规则 ${idx + 1}`}>
            {rule}
          </Descriptions.Item>
        ))}
      </Descriptions>
    </Card>
  );
}
