import { useEffect, useState } from "react";
import { Alert, Button, Card, Descriptions, Select, Space, Tabs, Tag, Typography } from "antd";
import { l1Api, type EntityItem, type UserProfile } from "../../shared/api/l1";
import CloudFinanceRead from "./CloudFinanceRead";
import CloudSubjectMapping from "./CloudSubjectMapping";

export default function LemonFinancePage({
  onNavigate,
  currentUser,
}: {
  onNavigate: (path: string) => void;
  currentUser: UserProfile;
}) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entity, setEntity] = useState<number>();

  useEffect(() => {
    l1Api
      .entities()
      .then((rows) => {
        const active = rows.filter((e) => e.is_active);
        setEntities(active);
        setEntity(active[0]?.id);
      })
      .catch(() => setEntities([]));
  }, []);

  const canImportInvoice = currentUser.roles.some((r) =>
    ["owner", "finance_approver", "finance_clerk"].includes(r),
  );
  const canEditMapping = currentUser.roles.some((r) =>
    ["owner", "finance_approver"].includes(r),
  );

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card
        size="small"
        title="柠檬云财务"
        extra={
          <Space>
            <Tag color="blue">只读查询（连接状态以实际为准）</Tag>
            <Tag color="default">云财务只读</Tag>
            <Select
              value={entity}
              placeholder="选择经营主体"
              style={{ minWidth: 240 }}
              options={entities.map((e) => ({ value: e.id, label: e.name }))}
              onChange={setEntity}
            />
          </Space>
        }
      >
        <Typography.Text type="secondary">
          通过只读查询核对历史账套和科目；凭证处理在 WORK-OS 内完成，银行日记账以手动上传流水为准。
        </Typography.Text>
      </Card>

      <Tabs
        defaultActiveKey="cloud-read"
        items={[
          {
            key: "cloud-read",
            label: "云财务只读查询",
            children: (
              <CloudFinanceRead
                key={entity}
                entity={entity}
                canWrite={canImportInvoice}
                onNavigate={onNavigate}
              />
            ),
          },
          {
            key: "subjects",
            label: "科目核对与映射",
            children: (
              <CloudSubjectMapping
                key={entity}
                entity={entity}
                canWrite={canEditMapping}
              />
            ),
          },
          {
            key: "push-prep",
            label: "本地做账与月结",
            children: (
              <Space direction="vertical" size="middle" style={{ display: "flex" }}>
                <Alert
                  type="info"
                  showIcon
                  message="柠檬云财务只读"
                  description="在 WORK-OS 内核对科目、凭证和银行流水；历史凭证不自动计入正式过账余额。"
                />
                <Card size="small" title="WORK-OS 内部做账数据入口">
                  <Space wrap>
                    <Button type="primary" onClick={() => onNavigate("/ledger/journals")}>
                      会计凭证
                    </Button>
                    <Button onClick={() => onNavigate("/ledger/historical")}>
                      历史凭证核对
                    </Button>
                    <Button onClick={() => onNavigate("/treasury/accountant-pack")}>
                      本月处理清单
                    </Button>
                    <Button onClick={() => onNavigate("/treasury/bank")}>
                      银行流水认领
                    </Button>
                    <Button onClick={() => onNavigate("/treasury/invoices-in")}>
                      取得发票台账
                    </Button>
                    <Button onClick={() => onNavigate("/treasury/invoices-out")}>
                      开具发票台账
                    </Button>
                  </Space>
                </Card>
              </Space>
            ),
          },
          {
            key: "connection",
            label: "接入与 Skill 能力",
            children: (
              <Card size="small" title="柠檬云财务（acc）Skill 接入状态">
                <Descriptions size="small" bordered column={1}>
                  <Descriptions.Item label="只读查询（连接状态以实际为准）">
                    会计期间、凭证列表与详情、科目列表、科目余额表、总账、明细账、进/销项发票列表与明细
                  </Descriptions.Item>
                  <Descriptions.Item label="凭证写入能力（不启用）">
                    <code>request-key-generate</code>（防重提交号）、
                    <code>voucher-draft-attachment-upload</code>（上传附件）、
                    <code>voucher-draft-create</code> / <code>save</code> / <code>delete</code>（凭证草稿）、
                    <code>voucher-draft-submit-current</code> / <code>submit-all</code>（确认入账）
                  </Descriptions.Item>
                  <Descriptions.Item label="日记账与发票导入（不启用）">
                    <code>cashier-journal-deposit-batch-create</code>（银行日记账）、
                    <code>cashier-journal-cash-batch-create</code>（现金日记账）、
                    <code>invoice-batch-import</code> / <code>invoice-purchase-import-excel</code> / <code>invoice-sales-import-excel</code>
                  </Descriptions.Item>
                  <Descriptions.Item label="安全边界">
                    当前仅开放只读白名单；页面不收集密码或密钥，也不向柠檬云财务写入。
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
