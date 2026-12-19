import { useState } from "react";
import { Alert, Button, Card, Descriptions, Form, Input, Space, Steps, Tabs, Tag, Typography } from "antd";
import type { UserProfile } from "../../shared/api/l1";

type InvoiceDraft = { contract: string; buyer: string; taxId?: string; total: string };
const moneyPattern = /^(?:0|[1-9]\d{0,10})(?:\.\d{1,2})?$/;

export default function LemonInvoicePage({
  onNavigate,
}: {
  onNavigate: (path: string) => void;
  currentUser: UserProfile;
}) {
  const [form] = Form.useForm<InvoiceDraft>();
  const [draft, setDraft] = useState<InvoiceDraft | null>(null);

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card
        size="small"
        title="柠檬云开票"
        extra={
          <Space>
            <Tag color="orange">本地预览模式</Tag>
            <Tag color="default">正式开票尚未接通</Tag>
          </Space>
        }
      >
        <Typography.Text type="secondary">
          当前仅提供本地开票资料预览，正式开票及结果回查尚未接通。
        </Typography.Text>
      </Card>

      <Tabs
        defaultActiveKey="draft"
        items={[
          {
            key: "draft",
            label: "开票申请与预览",
            children: (
              <Card size="small" title="开票申请预览">
                <Steps
                  size="small"
                  current={draft ? 1 : 0}
                  items={[
                    { title: "录入开票资料" },
                    { title: "财务核对预览" },
                    { title: "推送草稿 / 正式开票（待授权）" },
                  ]}
                />
                <Form
                  form={form}
                  layout="vertical"
                  onValuesChange={() => setDraft(null)}
                  onFinish={(values) =>
                    setDraft({
                      ...values,
                      contract: values.contract.trim(),
                      buyer: values.buyer.trim(),
                      taxId: values.taxId?.trim(),
                    })
                  }
                  style={{ marginTop: 20, maxWidth: 480 }}
                >
                  <Form.Item
                    name="contract"
                    label="业务单号 / 会务合同编号"
                    rules={[{ required: true, whitespace: true, message: "请输入单号或合同编号" }]}
                  >
                    <Input maxLength={80} placeholder="例如会务合同号或销售单号" />
                  </Form.Item>
                  <Form.Item
                    name="buyer"
                    label="购方抬头"
                    rules={[{ required: true, whitespace: true, message: "请输入购方抬头" }]}
                  >
                    <Input maxLength={150} />
                  </Form.Item>
                  <Form.Item name="taxId" label="购方税号（如适用）">
                    <Input maxLength={32} />
                  </Form.Item>
                  <Form.Item
                    name="total"
                    label="本次含税金额（元）"
                    rules={[
                      {
                        validator: (_, value) =>
                          moneyPattern.test(value ?? "") && Number(value) > 0
                            ? Promise.resolve()
                            : Promise.reject(new Error("请输入正数金额，最多两位小数")),
                      },
                    ]}
                  >
                    <Input inputMode="decimal" maxLength={14} />
                  </Form.Item>
                  <Space wrap>
                    <Button type="primary" htmlType="submit">
                      生成本地预览
                    </Button>
                    <Button
                      onClick={() => {
                        form.resetFields();
                        setDraft(null);
                      }}
                    >
                      清空
                    </Button>
                    <Button type="link" onClick={() => onNavigate("/projects/exhibitions")}>
                      查看会务项目清单
                    </Button>
                    <Button type="link" onClick={() => onNavigate("/coffee/sales")}>
                      查看咖啡销售单
                    </Button>
                  </Space>
                </Form>
                {draft && (
                  <Alert
                    style={{ marginTop: 12 }}
                    type="success"
                    showIcon
                    message="本地预览已生成（未推送至柠檬云开票）"
                    description={
                      <div style={{ overflowWrap: "anywhere" }}>
                        <div>业务单号：{draft.contract}</div>
                        <div>购方抬头：{draft.buyer}</div>
                        {draft.taxId && <div>购方税号：{draft.taxId}</div>}
                        <div>含税金额：¥{Number(draft.total).toFixed(2)}</div>
                      </div>
                    }
                  />
                )}
              </Card>
            ),
          },
          {
            key: "ledger",
            label: "销项台账与未开票核对",
            children: (
              <Card size="small" title="关联开票台账与税务对账">
                <Alert
                  type="info"
                  showIcon
                  message="开具完成后需归档 PDF 原件并同步至本地销项发票台账，便于未开票收入对账。"
                  style={{ marginBottom: 12 }}
                />
                <Space wrap>
                  <Button type="primary" onClick={() => onNavigate("/treasury/invoices-out")}>
                    开具发票台账
                  </Button>
                  <Button onClick={() => onNavigate("/treasury/tax-recon")}>
                    未开票与税务对账
                  </Button>
                  <Button onClick={() => onNavigate("/lemon/finance")}>
                    前往柠檬云财务
                  </Button>
                </Space>
              </Card>
            ),
          },
          {
            key: "connection",
            label: "开票接入与 Skill 能力",
            children: (
              <Card size="small" title="柠檬云开票（invoice）Skill 接入状态">
                <Descriptions size="small" bordered column={1}>
                  <Descriptions.Item label="当前状态">
                    正式开票功能尚未接通，当前不会发送开票请求。
                  </Descriptions.Item>
                  <Descriptions.Item label="草稿保存（Skill 已具备）">
                    <code>invoice-save-draft</code> — 将核对无误的票面保存到柠檬云「立即开票草稿列表」
                  </Descriptions.Item>
                  <Descriptions.Item label="幂等正式开票（Skill 已具备）">
                    <code>idempotency-key-generate</code>（生成 UUID v4 幂等 ID）→{" "}
                    <code>invoice-issue</code>（按幂等 ID 正式开票）→{" "}
                    <code>invoice-issue-result</code>（按 invoiceId 查询开票结果）
                  </Descriptions.Item>
                  <Descriptions.Item label="安全要求">
                    正式开票接入后，每张发票须先预览、由用户明确确认，并使用同一幂等编号防止重复提交。
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            ),
          },
        ]}
      />
    </Space>
  );
}
