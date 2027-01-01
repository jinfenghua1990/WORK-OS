import { useCallback, useEffect, useState } from "react";
import { Alert, Button, Card, Col, Input, Modal, Row, Select, Space, Statistic, Table, Tabs, Tag, message } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type RedCandidate = {
  id: number;
  invoice_no: string;
  issue_date: string;
  period_ym: string;
  total_amount: string;
  exact_match: boolean;
};

type RedInvoiceRow = {
  id: number;
  entity_id: number;
  direction: string;
  invoice_no: string;
  issue_date: string;
  period_ym: string;
  counterparty_name: string;
  amount_excl_tax: string;
  tax_amount: string;
  total_amount: string;
  tax_status: string;
  original_invoice_id: number | null;
  original_invoice_no: string | null;
  original_period_ym: string | null;
  is_cross_period: boolean;
  candidates: RedCandidate[];
};

type CrossPeriodRow = {
  id: number;
  entity_id: number;
  invoice_no: string;
  counterparty_name: string;
  issue_date: string;
  period_ym: string;
  tax_cert_period_ym: string;
  tax_amount: string;
  total_amount: string;
  tax_status: string;
};

type AbnormalRow = {
  id: number;
  entity_id: number;
  direction: string;
  invoice_no: string;
  counterparty_name: string;
  issue_date: string;
  period_ym: string;
  total_amount: string;
  tax_amount: string;
  tax_status: string;
  remark: string;
};

type AnomaliesResult = {
  entity_id: number | null;
  period_ym: string | null;
  summary: {
    red_count: number;
    red_unlinked_count: number;
    red_total: string;
    cross_period_count: number;
    void_count: number;
    non_deductible_count: number;
  };
  red_invoices: RedInvoiceRow[];
  cross_period_inputs: CrossPeriodRow[];
  abnormal_invoices: AbnormalRow[];
};

const statusLabel: Record<string, { text: string; color: string }> = {
  pending: { text: "待认证", color: "default" },
  verified_deductible: { text: "已认证可抵扣", color: "success" },
  non_deductible: { text: "不可抵扣", color: "warning" },
  void: { text: "作废", color: "error" },
};

export default function InvoiceAnomaliesPanel({ canWrite }: { canWrite: boolean }) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState<string>("");
  const [loading, setLoading] = useState(false);
  const [linkingId, setLinkingId] = useState<number>();
  const [error, setError] = useState<string>();
  const [data, setData] = useState<AnomaliesResult>();

  useEffect(() => {
    let active = true;
    l1Api
      .entities()
      .then((rows) => {
        if (!active) return;
        setEntities(rows.filter((e) => e.is_active));
      })
      .catch(() => {
        if (active) setEntities([]);
      });
    return () => {
      active = false;
    };
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(undefined);
    try {
      const qs = new URLSearchParams();
      if (entityId) qs.set("entity_id", String(entityId));
      if (periodYm.trim()) qs.set("period_ym", periodYm.trim());
      const res = await apiFetch<AnomaliesResult>(
        `/api/v1/treasury/invoice-anomalies${qs.toString() ? `?${qs.toString()}` : ""}`
      );
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载红冲与异常发票失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, periodYm]);

  useEffect(() => {
    load();
  }, [load]);

  const [manualModal, setManualModal] = useState<{ row: RedInvoiceRow; value: string } | null>(null);

  async function executeLink(row: RedInvoiceRow, number: string, candidate?: RedCandidate) {
    const redId = row.id;
    const preview = `红票 ${row.invoice_no}，将冲减蓝票 ${number} 金额 ¥${Math.abs(Number(row.total_amount)).toFixed(2)}`;
    const previous = row.original_invoice_no;
    const changing = Boolean(previous && previous !== number);
    const confirmed = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: changing ? "确认更改关联的原蓝字发票" : "确认关联原蓝字发票",
        okText: "确认关联",
        cancelText: "取消",
        content: changing ? `${preview}。将替换原蓝票 ${previous}，确认更改？` : preview,
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });
    if (!confirmed) return;
    const reason = changing ? `手动更改原蓝票 ${previous} → ${number}` : "手动关联原蓝票";
    setLinkingId(redId);
    try {
      await apiFetch(`/api/v1/treasury/invoices/${redId}/link-original`, {
        method: "POST",
        body: JSON.stringify({ original_invoice_id: candidate?.id, original_invoice_no: candidate ? undefined : number, reason }),
      });
      message.success("已关联原蓝字发票");
      await load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "关联失败");
    } finally {
      setLinkingId(undefined);
    }
  }

  async function handleLink(row: RedInvoiceRow, candidate?: RedCandidate) {
    if (candidate?.invoice_no) {
      await executeLink(row, candidate.invoice_no, candidate);
      return;
    }
    setManualModal({ row, value: row.original_invoice_no ?? "" });
  }

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small">
        <Space wrap>
          <Select
            allowClear
            value={entityId}
            placeholder="全部经营主体"
            style={{ minWidth: 220 }}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={setEntityId}
          />
          <Input
            allowClear
            value={periodYm}
            onChange={(e) => setPeriodYm(e.target.value)}
            placeholder="期间 YYYY-MM（留空查全部）"
            style={{ width: 200 }}
          />
          <Button type="primary" loading={loading} onClick={load}>
            查询核销台
          </Button>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      {data && (
        <>
          <Row gutter={12}>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="红字发票数（未关联）"
                  value={`${data.summary.red_count}（${data.summary.red_unlinked_count}）`}
                  valueStyle={data.summary.red_unlinked_count > 0 ? { color: "#cf1322" } : undefined}
                />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="红字价税合计（元）" value={data.summary.red_total} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic title="跨期认证进项" value={data.summary.cross_period_count} />
              </Card>
            </Col>
            <Col xs={12} sm={6}>
              <Card size="small">
                <Statistic
                  title="作废 / 不可抵扣"
                  value={`${data.summary.void_count} / ${data.summary.non_deductible_count}`}
                />
              </Card>
            </Col>
          </Row>

          <Tabs
            defaultActiveKey="red"
            items={[
              {
                key: "red",
                label: `红字冲销核对（${data.red_invoices.length}）`,
                children: (
                  <Table<RedInvoiceRow>
                    size="small"
                    rowKey="id"
                    dataSource={data.red_invoices}
                    pagination={{ pageSize: 20 }}
                    columns={[
                      {
                        title: "方向",
                        dataIndex: "direction",
                        width: 72,
                        render: (v: string) => <Tag>{v === "input" ? "进项" : "销项"}</Tag>,
                      },
                      { title: "红字发票号", dataIndex: "invoice_no", width: 170 },
                      { title: "开票日期", dataIndex: "issue_date", width: 105 },
                      { title: "往来单位", dataIndex: "counterparty_name" },
                      { title: "价税合计", dataIndex: "total_amount", align: "right", width: 110 },
                      {
                        title: "原蓝字发票",
                        width: 210,
                        render: (_, r) =>
                          r.original_invoice_no ? (
                            <Space size={4} wrap>
                              <Tag color="green">{r.original_invoice_no}</Tag>
                              {r.is_cross_period && <Tag color="orange">跨期</Tag>}
                            </Space>
                          ) : (
                            <Tag color="red">未关联</Tag>
                          ),
                      },
                      {
                        title: "候选匹配 / 操作",
                        width: 280,
                        render: (_, r) => {
                          if (r.tax_status === "void") return <Tag>已作废 · 仅留档</Tag>;
                          return (
                            <Space direction="vertical" size={4}>
                              {canWrite && <Button size="small" type="link" loading={linkingId === r.id}
                                onClick={() => void handleLink(r)}>{r.original_invoice_id ? "更正蓝票" : "按票号关联"}</Button>}
                              {r.candidates.map((c) => (
                                <Space key={c.id} size={4}>
                                  <Tag color={c.exact_match ? "blue" : "default"}>
                                    {c.invoice_no}（{c.total_amount}）
                                  </Tag>
                                  {canWrite && (
                                    <Button
                                      size="small"
                                      type="link"
                                      loading={linkingId === r.id}
                                      onClick={() => handleLink(r, c)}
                                    >
                                      关联
                                    </Button>
                                  )}
                                </Space>
                              ))}
                            </Space>
                          );
                        },
                      },
                    ]}
                  />
                ),
              },
              {
                key: "cross",
                label: `跨期认证进项（${data.cross_period_inputs.length}）`,
                children: (
                  <Table<CrossPeriodRow>
                    size="small"
                    rowKey="id"
                    dataSource={data.cross_period_inputs}
                    pagination={{ pageSize: 20 }}
                    columns={[
                      { title: "发票号", dataIndex: "invoice_no", width: 180 },
                      { title: "开票日期", dataIndex: "issue_date", width: 110 },
                      { title: "供应商", dataIndex: "counterparty_name" },
                      { title: "开票所属期", dataIndex: "period_ym", width: 110 },
                      {
                        title: "认证抵扣期",
                        dataIndex: "tax_cert_period_ym",
                        width: 110,
                        render: (v: string) => <Tag color="orange">{v}</Tag>,
                      },
                      { title: "税额", dataIndex: "tax_amount", align: "right", width: 100 },
                      { title: "价税合计", dataIndex: "total_amount", align: "right", width: 110 },
                    ]}
                  />
                ),
              },
              {
                key: "abnormal",
                label: `作废 / 不可抵扣（${data.abnormal_invoices.length}）`,
                children: (
                  <Table<AbnormalRow>
                    size="small"
                    rowKey="id"
                    dataSource={data.abnormal_invoices}
                    pagination={{ pageSize: 20 }}
                    columns={[
                      {
                        title: "方向",
                        dataIndex: "direction",
                        width: 72,
                        render: (v: string) => <Tag>{v === "input" ? "进项" : "销项"}</Tag>,
                      },
                      { title: "发票号", dataIndex: "invoice_no", width: 180 },
                      { title: "开票日期", dataIndex: "issue_date", width: 110 },
                      { title: "往来单位", dataIndex: "counterparty_name" },
                      {
                        title: "状态",
                        dataIndex: "tax_status",
                        width: 120,
                        render: (v: string) => {
                          const meta = statusLabel[v] ?? { text: v, color: "default" };
                          return <Tag color={meta.color}>{meta.text}</Tag>;
                        },
                      },
                      { title: "价税合计", dataIndex: "total_amount", align: "right", width: 110 },
                      { title: "备注", dataIndex: "remark" },
                    ]}
                  />
                ),
              },
            ]}
          />
        </>
      )}
      <Modal
        open={Boolean(manualModal)}
        title="手动输入原蓝字发票号码"
        okText="下一步"
        cancelText="取消"
        onCancel={() => setManualModal(null)}
        onOk={() => {
          if (!manualModal) return;
          const trimmed = manualModal.value.trim();
          if (!trimmed) {
            message.warning("请输入原蓝票号码");
            return;
          }
          const targetRow = manualModal.row;
          setManualModal(null);
          void executeLink(targetRow, trimmed);
        }}
      >
        <div style={{ marginBottom: 8 }}>
          红字发票：{manualModal?.row.invoice_no}（价税合计 ¥{manualModal ? Math.abs(Number(manualModal.row.total_amount)).toFixed(2) : "0.00"}）
        </div>
        <Input
          autoFocus
          placeholder="请输入原蓝字发票号码"
          value={manualModal?.value ?? ""}
          onChange={(e) => setManualModal((prev) => (prev ? { ...prev, value: e.target.value } : null))}
          onPressEnter={() => {
            if (!manualModal) return;
            const trimmed = manualModal.value.trim();
            if (!trimmed) return;
            const targetRow = manualModal.row;
            setManualModal(null);
            void executeLink(targetRow, trimmed);
          }}
        />
      </Modal>
    </Space>
  );
}
