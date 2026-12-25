import { useEffect, useState } from "react";
import { Alert, Button, Checkbox, Modal, Select, Space, Table, Tabs, Tag, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";

type Candidate = {
  project_id: number;
  project_no: string;
  project_name: string;
  reason: string;
};

type BankMatchRow = {
  id: number;
  tx_date: string;
  period_ym: string;
  direction: "in" | "out";
  amount: string;
  counterparty: string;
  remark: string;
  claim_status: string;
  conflict: boolean;
  matched_project_id: number | null;
  matched_project_no: string | null;
  matched_project_name: string | null;
  match_source: string;
  match_reason: string;
  candidates: Candidate[];
};

type InvoiceMatchRow = {
  id: number;
  invoice_no: string;
  direction: "input" | "output";
  issue_date: string;
  period_ym: string;
  counterparty: string;
  total_amount: string;
  remark: string;
  conflict: boolean;
  matched_project_id: number | null;
  matched_project_no: string | null;
  matched_project_name: string | null;
  match_source: string;
  match_reason: string;
  candidates: Candidate[];
};

type ProjectOption = {
  id: number;
  project_no: string;
  name: string;
  status: string;
};

type PreviewPayload = {
  entity_id: number;
  exhibition_business_line_id: number | null;
  projects: ProjectOption[];
  bank_matches: BankMatchRow[];
  invoice_matches: InvoiceMatchRow[];
  unmatched_bank_count: number;
  unmatched_invoice_count: number;
};

export function AutoMatchModal({
  open,
  entityId,
  canApply,
  onClose,
  onApplied,
}: {
  open: boolean;
  entityId: number;
  canApply: boolean;
  onClose: () => void;
  onApplied: (message: string) => void;
}) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [data, setData] = useState<PreviewPayload | null>(null);
  const [bankChoice, setBankChoice] = useState<Record<number, number | undefined>>({});
  const [bankChecked, setBankChecked] = useState<Record<number, boolean>>({});
  const [invChoice, setInvChoice] = useState<Record<number, number | undefined>>({});
  const [invChecked, setInvChecked] = useState<Record<number, boolean>>({});

  const load = async () => {
    setLoading(true);
    setError("");
    try {
      const res = await apiFetch<PreviewPayload>(
        `/api/v1/projects/exhibitions/auto-match/preview?entity_id=${entityId}`,
      );
      setData(res);
      const nextBankChoice: Record<number, number | undefined> = {};
      const nextBankChecked: Record<number, boolean> = {};
      for (const r of res.bank_matches) {
        if (!r.conflict && r.matched_project_id != null) {
          nextBankChoice[r.id] = r.matched_project_id;
          nextBankChecked[r.id] = true;
        } else {
          nextBankChoice[r.id] = undefined;
          nextBankChecked[r.id] = false;
        }
      }
      const nextInvChoice: Record<number, number | undefined> = {};
      const nextInvChecked: Record<number, boolean> = {};
      for (const r of res.invoice_matches) {
        if (!r.conflict && r.matched_project_id != null) {
          nextInvChoice[r.id] = r.matched_project_id;
          nextInvChecked[r.id] = true;
        } else {
          nextInvChoice[r.id] = undefined;
          nextInvChecked[r.id] = false;
        }
      }
      setBankChoice(nextBankChoice);
      setBankChecked(nextBankChecked);
      setInvChoice(nextInvChoice);
      setInvChecked(nextInvChecked);
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载自动识别结果失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (open) {
      void load();
    }
  }, [open, entityId]);

  const selectedBank = (data?.bank_matches ?? [])
    .filter((r) => bankChecked[r.id] && bankChoice[r.id] != null)
    .map((r) => ({ id: r.id, project_id: Number(bankChoice[r.id]) }));

  const selectedInv = (data?.invoice_matches ?? [])
    .filter((r) => invChecked[r.id] && invChoice[r.id] != null)
    .map((r) => ({ id: r.id, project_id: Number(invChoice[r.id]) }));

  const handleApply = async () => {
    if (!selectedBank.length && !selectedInv.length) {
      setError("请至少勾选一条已选定项目的记录");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const res = await apiFetch<{
        updated_bank_count: number;
        updated_invoice_count: number;
        skipped_count: number;
      }>("/api/v1/projects/exhibitions/auto-match/apply", {
        method: "POST",
        body: JSON.stringify({
          entity_id: entityId,
          bank_items: selectedBank,
          invoice_items: selectedInv,
        }),
      });
      onApplied(
        `已完成会务归属：银行流水 ${res.updated_bank_count} 笔，发票 ${res.updated_invoice_count} 张` +
          (res.skipped_count ? `（跳过 ${res.skipped_count} 条已归属或未变化记录）` : "") +
          "。未识别到的记录保持空白。",
      );
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "执行自动归属失败");
    } finally {
      setSaving(false);
    }
  };

  const projectOptions = (data?.projects ?? []).map((p) => ({
    value: p.id,
    label: `${p.project_no} · ${p.name}`,
  }));

  const conflictBankCount = (data?.bank_matches ?? []).filter((r) => r.conflict).length;
  const conflictInvCount = (data?.invoice_matches ?? []).filter((r) => r.conflict).length;

  return (
    <Modal
      open={open}
      width={1120}
      title="自动识别会务流水与发票"
      onCancel={() => {
        if (!saving) onClose();
      }}
      destroyOnClose
      footer={
        <Space>
          <Button onClick={() => void load()} disabled={loading || saving}>
            重新扫描
          </Button>
          <Button onClick={onClose} disabled={saving}>
            取消
          </Button>
          {canApply && (
            <Button
              type="primary"
              loading={saving}
              disabled={loading || (!selectedBank.length && !selectedInv.length)}
              onClick={() => void handleApply()}
            >
              确认归属所选（流水 {selectedBank.length} / 发票 {selectedInv.length}）
            </Button>
          )}
        </Space>
      }
    >
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 12 }}
        message="按「合同编号 → 项目编号 → 项目名称」自动匹配，识别不出来的保持空白，不强制归属、不自动生成凭证。"
        description={
          data
            ? `银行流水命中 ${data.bank_matches.length} 笔（冲突 ${conflictBankCount} 笔，未识别留空 ${data.unmatched_bank_count} 笔）；发票命中 ${data.invoice_matches.length} 张（冲突 ${conflictInvCount} 张，未识别留空 ${data.unmatched_invoice_count} 张）。冲突项默认不勾选，请人工选择目标项目后再勾选。`
            : "正在扫描未归属项目的银行流水备注与发票备注..."
        }
      />
      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 12 }} />}

      <Tabs
        defaultActiveKey="bank"
        items={[
          {
            key: "bank",
            label: `银行流水 (${data?.bank_matches.length ?? 0})`,
            children: (
              <Table<BankMatchRow>
                rowKey="id"
                size="small"
                loading={loading}
                pagination={{ pageSize: 10 }}
                scroll={{ x: 960 }}
                dataSource={data?.bank_matches ?? []}
                locale={{ emptyText: "没有可自动识别的未归属银行流水" }}
                columns={[
                  {
                    title: "选",
                    width: 48,
                    render: (_, r) => (
                      <Checkbox
                        checked={!!bankChecked[r.id]}
                        disabled={!canApply || bankChoice[r.id] == null}
                        onChange={(e) => setBankChecked((prev) => ({ ...prev, [r.id]: e.target.checked }))}
                      />
                    ),
                  },
                  { title: "日期", dataIndex: "tx_date", width: 100 },
                  {
                    title: "收支",
                    dataIndex: "direction",
                    width: 60,
                    render: (v: string) => <Tag color={v === "in" ? "green" : "blue"}>{v === "in" ? "收入" : "支出"}</Tag>,
                  },
                  {
                    title: "金额",
                    dataIndex: "amount",
                    width: 110,
                    align: "right",
                    render: (v: string) => `¥${Number(v).toFixed(2)}`,
                  },
                  { title: "对手方", dataIndex: "counterparty", width: 160, ellipsis: true },
                  { title: "原始备注", dataIndex: "remark", width: 220, ellipsis: true },
                  {
                    title: "识别结果 / 目标项目",
                    width: 280,
                    render: (_, r) => {
                      const opts =
                        r.conflict && r.candidates.length
                          ? r.candidates.map((c) => ({
                              value: c.project_id,
                              label: `${c.project_no} · ${c.project_name}（${c.reason}）`,
                            }))
                          : projectOptions;
                      return (
                        <Space direction="vertical" size={4} style={{ width: "100%" }}>
                          {r.conflict ? (
                            <Tag color="warning">编号与名称冲突，请人工选择</Tag>
                          ) : (
                            <Typography.Text type="success" style={{ fontSize: 12 }}>
                              {r.match_reason}
                            </Typography.Text>
                          )}
                          <Select
                            size="small"
                            allowClear
                            style={{ width: "100%" }}
                            placeholder="请选择会务项目（留空不归属）"
                            disabled={!canApply}
                            value={bankChoice[r.id]}
                            options={opts}
                            onChange={(val) => {
                              setBankChoice((prev) => ({ ...prev, [r.id]: val }));
                              setBankChecked((prev) => ({ ...prev, [r.id]: val != null }));
                            }}
                          />
                        </Space>
                      );
                    },
                  },
                ]}
              />
            ),
          },
          {
            key: "invoice",
            label: `发票 (${data?.invoice_matches.length ?? 0})`,
            children: (
              <Table<InvoiceMatchRow>
                rowKey="id"
                size="small"
                loading={loading}
                pagination={{ pageSize: 10 }}
                scroll={{ x: 960 }}
                dataSource={data?.invoice_matches ?? []}
                locale={{ emptyText: "没有可自动识别的未归属发票" }}
                columns={[
                  {
                    title: "选",
                    width: 48,
                    render: (_, r) => (
                      <Checkbox
                        checked={!!invChecked[r.id]}
                        disabled={!canApply || invChoice[r.id] == null}
                        onChange={(e) => setInvChecked((prev) => ({ ...prev, [r.id]: e.target.checked }))}
                      />
                    ),
                  },
                  { title: "开票日期", dataIndex: "issue_date", width: 100 },
                  {
                    title: "类型",
                    dataIndex: "direction",
                    width: 68,
                    render: (v: string) => <Tag color={v === "output" ? "green" : "blue"}>{v === "output" ? "销项" : "进项"}</Tag>,
                  },
                  { title: "发票号码", dataIndex: "invoice_no", width: 170, ellipsis: true },
                  {
                    title: "价税合计",
                    dataIndex: "total_amount",
                    width: 110,
                    align: "right",
                    render: (v: string) => `¥${Number(v).toFixed(2)}`,
                  },
                  { title: "对方单位", dataIndex: "counterparty", width: 160, ellipsis: true },
                  { title: "备注", dataIndex: "remark", width: 200, ellipsis: true },
                  {
                    title: "识别结果 / 目标项目",
                    width: 260,
                    render: (_, r) => (
                      <Space direction="vertical" size={4} style={{ width: "100%" }}>
                        {r.conflict ? (
                          <Tag color="warning">编号与名称冲突，请人工选择</Tag>
                        ) : (
                          <Typography.Text type="success" style={{ fontSize: 12 }}>
                            {r.match_reason}
                          </Typography.Text>
                        )}
                        <Select
                          size="small"
                          allowClear
                          style={{ width: "100%" }}
                          placeholder="请选择会务项目（留空不归属）"
                          disabled={!canApply}
                          value={invChoice[r.id]}
                          options={projectOptions}
                          onChange={(val) => {
                            setInvChoice((prev) => ({ ...prev, [r.id]: val }));
                            setInvChecked((prev) => ({ ...prev, [r.id]: val != null }));
                          }}
                        />
                      </Space>
                    ),
                  },
                ]}
              />
            ),
          },
        ]}
      />
    </Modal>
  );
}
