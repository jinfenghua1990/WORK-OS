import { useEffect, useState } from "react";
import { Alert, Button, Card, Col, Input, Modal, Row, Select, Space, Statistic, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type MappedLine = {
  line_no: number;
  local_code: string;
  local_name: string;
  cloud_code: string | null;
  cloud_name: string | null;
  memo: string;
  debit: string;
  credit: string;
  mapped: boolean;
};

type PushVoucherRow = {
  id: number;
  entry_no: string;
  entry_date: string;
  entry_type: string;
  status: string;
  description: string;
  source_type: string | null;
  total_debit: string;
  total_credit: string;
  line_count: number;
  ready: boolean;
  blockers: string[];
  lines: MappedLine[];
};

type UnmappedAccount = {
  account_id: number;
  code: string;
  name: string;
};

type PushPreviewResult = {
  entity_id: number;
  period_ym: string;
  total: number;
  ready: number;
  blocked: number;
  total_debit: string;
  total_credit: string;
  unmapped_accounts: UnmappedAccount[];
  rows: PushVoucherRow[];
  push_enabled: boolean;
  dispatch_count: number;
  draft_count: number;
  invoice_counts?: Record<"input"|"output",{total:number;unlinked:number}>;
};

function currentYm() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export default function VoucherPushPreviewPanel() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState<string>(currentYm());
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string>();
  const [data, setData] = useState<PushPreviewResult>();
  const [pushModalOpen, setPushModalOpen] = useState(false);

  const exportReadyJson = () => {
    if (!data) return;
    const blob = new Blob([JSON.stringify(data.rows.filter((r) => r.ready), null, 2)], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `voucher-push-ready-${data.period_ym}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  useEffect(() => {
    let active = true;
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        const activeRows = rows.filter((e) => e.is_active);
        setEntities(activeRows);
        setEntityId((prev) => prev ?? activeRows[0]?.id);
      })
      .catch(() => {
        if (active) setEntities([]);
      });
    return () => {
      active = false;
    };
  }, []);

  async function runPreview() {
    if (!entityId) return;
    setLoading(true);
    setError(undefined);
    try {
      const qs = new URLSearchParams({
        entity_id: String(entityId),
        period_ym: periodYm.trim(),
      });
      const res = await apiFetch<PushPreviewResult>(
        `/api/v1/tax-integration/cloud-finance/voucher-push-preview?${qs.toString()}`
      );
      setData(res);
    } catch (e) {
      setData(undefined);
      setError(e instanceof Error ? e.message : "预检失败，请稍后重试");
    } finally {
      setLoading(false);
    }
  }

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Alert
        type="info"
        showIcon
        message="柠檬云凭证草稿推送预检（只读）"
        description="基于本地会计凭证与柠檬云科目映射表（TaxSubjectMapping）校验借贷平衡与映射完整性。当前仅做预检，不会向柠檬云写入或记账。"
      />

      <Card size="small">
        <Space wrap>
          <Select
            value={entityId}
            placeholder="选择经营主体"
            style={{ minWidth: 240 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={setEntityId}
          />
          <Input
            value={periodYm}
            onChange={(e) => setPeriodYm(e.target.value)}
            placeholder="YYYY-MM"
            style={{ width: 130 }}
          />
          <Button type="primary" loading={loading} disabled={!entityId} onClick={runPreview}>
            执行只读预检
          </Button>
          <Button
            onClick={() => {
              if (!data && entityId) void runPreview();
              setPushModalOpen(true);
            }}
          >
            推送草稿 / 导出就绪清单
          </Button>
        </Space>
      </Card>

      <Modal
        open={pushModalOpen}
        title="推送草稿至柠檬云 · 状态与导出"
        onCancel={() => setPushModalOpen(false)}
        footer={[
          <Button key="close" onClick={() => setPushModalOpen(false)}>
            关闭
          </Button>,
          <Button key="export" type="primary" disabled={!data || data.ready === 0} onClick={exportReadyJson}>
            导出就绪凭证 JSON ({data?.ready ?? 0} 张)
          </Button>,
        ]}
      >
        <Space direction="vertical" size="small" style={{ display: "flex" }}>
          <Alert
            type="info"
            showIcon
            message={data?.push_enabled ? "柠檬云草稿写入通道已开启" : "当前处于安全只读保护模式（未开启柠檬云远端写入）"}
            description="本系统已正式接管日常做账，历史柠檬云账套保持只读核对；如需核对或备份，可直接导出当前期间满足映射条件的就绪凭证清单。"
          />
          {data && (
            <div>
              期间 <strong>{data.period_ym}</strong>：共 <strong>{data.total}</strong> 张凭证，就绪{" "}
              <strong style={{ color: "#389e0d" }}>{data.ready}</strong> 张，阻断{" "}
              <strong style={{ color: data.blocked > 0 ? "#cf1322" : undefined }}>{data.blocked}</strong> 张（未映射科目{" "}
              {data.unmapped_accounts.length} 个）。
            </div>
          )}
        </Space>
      </Modal>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          {data.invoice_counts && <Alert style={{marginBottom:12}} showIcon
            type={data.invoice_counts.input.unlinked || data.invoice_counts.output.unlinked ? "warning":"info"}
            message={`${data.period_ym} 本地凭证 ${data.total} 张，其中销售出库 ${data.dispatch_count} 张，草稿 ${data.draft_count} 张`}
            description={<>
              {(["input","output"] as const).map(k=><span key={k} style={{marginRight:18}}>
                {k==="input"?"进项":"销项"} {data.invoice_counts![k].total} 张，未直接关联凭证 {data.invoice_counts![k].unlinked} 张
              </span>)}
              <div>按开票日期统计，排除作废票。未关联请核对已有凭证，避免重复制证。预检仅检查本地数据，不代表柠檬云已收到凭证。</div>
            </>}/>}
          <Row gutter={12}>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="期间凭证总数" value={data.total} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="满足推送条件" value={data.ready} valueStyle={{ color: "#389e0d" }} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="存在阻断项"
                  value={data.blocked}
                  valueStyle={data.blocked > 0 ? { color: "#cf1322" } : undefined}
                />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="借/贷合计（元）" value={`${data.total_debit} / ${data.total_credit}`} valueStyle={{ fontSize: 16 }} />
              </Card>
            </Col>
          </Row>

          {data.unmapped_accounts.length > 0 && (
            <Alert
              type="warning"
              showIcon
              message={`发现 ${data.unmapped_accounts.length} 个本地科目尚未建立柠檬云映射`}
              description={data.unmapped_accounts.map((a) => `${a.code} ${a.name}`).join("、")}
            />
          )}

          <Table<PushVoucherRow>
            size="small"
            rowKey="id"
            dataSource={data.rows}
            pagination={{ pageSize: 20, showSizeChanger: false }}
            expandable={{
              expandedRowRender: (record) => (
                <Table<MappedLine>
                  size="small"
                  rowKey="line_no"
                  pagination={false}
                  dataSource={record.lines}
                  columns={[
                    { title: "行号", dataIndex: "line_no", width: 64 },
                    {
                      title: "本地科目",
                      render: (_, r) => `${r.local_code} ${r.local_name}`,
                    },
                    {
                      title: "柠檬云映射科目",
                      render: (_, r) =>
                        r.mapped ? (
                          <Tag color="green">
                            {r.cloud_code} {r.cloud_name}
                          </Tag>
                        ) : (
                          <Tag color="red">未映射</Tag>
                        ),
                    },
                    { title: "摘要", dataIndex: "memo" },
                    { title: "借方", dataIndex: "debit", align: "right" },
                    { title: "贷方", dataIndex: "credit", align: "right" },
                  ]}
                />
              ),
            }}
            columns={[
              { title: "凭证号", dataIndex: "entry_no", width: 150 },
              { title: "日期", dataIndex: "entry_date", width: 110 },
              {
                title: "本地状态",
                dataIndex: "status",
                width: 90,
                render: (v: string) => <Tag color={v === "posted" ? "blue" : "default"}>{v}</Tag>,
              },
              { title: "摘要", dataIndex: "description" },
              { title: "借方合计", dataIndex: "total_debit", align: "right", width: 120 },
              { title: "贷方合计", dataIndex: "total_credit", align: "right", width: 120 },
              {
                title: "预检结果",
                width: 240,
                render: (_, r) =>
                  r.ready ? (
                    <Tag color="success">可推送草稿</Tag>
                  ) : (
                    <Space direction="vertical" size={2}>
                      {r.blockers.map((b, i) => (
                        <Tag key={i} color="error">
                          {b}
                        </Tag>
                      ))}
                    </Space>
                  ),
              },
            ]}
          />
        </>
      )}
    </Space>
  );
}
