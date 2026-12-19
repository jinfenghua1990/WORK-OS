import { useEffect, useState } from "react";
import { l1Api, type EntityItem, type UserProfile } from "../../shared/api/l1";
import CloudFinanceRead from "./CloudFinanceRead";
import CloudSubjectMapping from "./CloudSubjectMapping";
import { Alert, Button, Card, Form, Input, Select, Space, Steps, Tabs, Tag, Typography } from "antd";

type InvoiceDraft = { contract: string; buyer: string; taxId?: string; total: string };
const moneyPattern = /^(?:0|[1-9]\d{0,10})(?:\.\d{1,2})?$/;

export default function TaxIntegrationPage({ onNavigate, currentUser }: { onNavigate: (path: string) => void; currentUser: UserProfile }) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entity, setEntity] = useState<number>();
  useEffect(() => { l1Api.entities().then(rows => {
    const active = rows.filter(e => e.is_active);
    setEntities(active);
    setEntity(active[0]?.id);
  }).catch(() => setEntities([])); }, []);
  const [form] = Form.useForm<InvoiceDraft>();
  const [draft, setDraft] = useState<InvoiceDraft | null>(null);
  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Alert type="info" showIcon message="开票申请为本地预览" description="云财务查询见独立页签，正式开票尚未接通。" />
      <Tabs defaultActiveKey="invoicing" items={[
        { key: "cloud-read", label: "云财务只读查询", children: <>
          <Select value={entity} placeholder="选择经营主体" style={{ minWidth: 240, marginBottom: 16 }}
            options={entities.map(e => ({value:e.id,label:e.name}))} onChange={setEntity} />
          <CloudFinanceRead key={entity} entity={entity} canWrite={currentUser.roles.some(r => ["owner", "finance_approver", "finance_clerk"].includes(r))} onNavigate={onNavigate} />
        </> },
        { key: "subjects", label: "科目核对", children: <>
          <Select value={entity} placeholder="选择经营主体" style={{ minWidth: 240, marginBottom: 16 }}
            options={entities.map(e => ({value:e.id,label:e.name}))} onChange={setEntity} />
          <CloudSubjectMapping key={entity} entity={entity} canWrite={currentUser.roles.some(r => ["owner", "finance_approver"].includes(r))} />
        </> },
        { key: "invoicing", label: "会务开票", children: (
          <Card size="small" title="会务开票预览">
            <Steps size="small" current={draft ? 1 : 0} items={[{ title: "录入合同开票资料" }, { title: "财务核对预览" }, { title: "开具并归档（待接入）" }]} />
            <Form form={form} layout="vertical" onValuesChange={() => setDraft(null)} onFinish={(values) => setDraft({ ...values, contract: values.contract.trim(), buyer: values.buyer.trim(), taxId: values.taxId?.trim() })} style={{ marginTop: 20, maxWidth: 480 }}>
              <Form.Item name="contract" label="会务合同编号" rules={[{ required: true, whitespace: true, message: "请输入合同编号" }]}><Input maxLength={80} /></Form.Item>
              <Form.Item name="buyer" label="购方抬头" rules={[{ required: true, whitespace: true, message: "请输入购方抬头" }]}><Input maxLength={150} /></Form.Item>
              <Form.Item name="taxId" label="购方税号（如适用）"><Input maxLength={32} /></Form.Item>
              <Form.Item name="total" label="本次含税金额（元）" rules={[{ validator: (_, value) => moneyPattern.test(value ?? "") && Number(value) > 0 ? Promise.resolve() : Promise.reject(new Error("请输入正数金额，最多两位小数")) }]}><Input inputMode="decimal" maxLength={14} /></Form.Item>
              <Space wrap><Button type="primary" htmlType="submit">生成本地预览</Button><Button onClick={() => { form.resetFields(); setDraft(null); }}>清空</Button><Button type="link" onClick={() => onNavigate("/projects/exhibitions")}>查看现有会务清单</Button></Space>
            </Form>
            {draft && <Alert style={{ marginTop: 12 }} type="success" showIcon message="预览已生成，未开具" description={<div style={{ overflowWrap: "anywhere" }}><div>合同：{draft.contract}</div><div>购方：{draft.buyer}</div>{draft.taxId && <div>税号：{draft.taxId}</div>}<div>含税金额：¥{Number(draft.total).toFixed(2)}</div></div>} />}
          </Card>
        ) },
        { key: "reconcile", label: "发票与对账", children: <Card size="small" title="发票与银行流水" extra={<Tag>银行流水手动上传</Tag>}><Alert type="info" showIcon message="银行日记账以手动上传到 WORK-OS 的银行流水为主。" style={{ marginBottom: 12 }} /><Space wrap><Button onClick={() => onNavigate("/treasury/invoices-in")}>取得发票</Button><Button onClick={() => onNavigate("/treasury/invoices-out")}>开具发票台账</Button><Button onClick={() => onNavigate("/treasury/bank")}>银行流水认领</Button></Space></Card> },
        { key: "journals", label: "凭证与月结", children: <Card size="small" title="凭证复核与月度资料" extra={<Tag>自动推送未启用</Tag>}><Space wrap><Button onClick={() => onNavigate("/ledger/journals")}>现有凭证</Button><Button onClick={() => onNavigate("/treasury/accountant-pack")}>本月处理清单</Button></Space></Card> },
        { key: "connection", label: "接入状态", children: <Card size="small" title="柠檬云接入状态"><Space direction="vertical"><Typography.Text>记账接口：待核实账套授权</Typography.Text><Typography.Text>数电开票接口：待核实企业开票授权</Typography.Text><Typography.Text type="secondary">两项分别验收，未配置时不发送请求。页面不收集密码或密钥。</Typography.Text></Space></Card> },
      ]} />
    </Space>
  );
}
