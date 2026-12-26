import { Alert, Button, Descriptions, Divider, Modal, Select, Space, Table, Tag, Typography } from "antd";
import { CheckOutlined } from "@ant-design/icons";
import { useEffect, useMemo, useState } from "react";
import { apiFetch } from "../../shared/api/client";
import type { InvoiceDTO } from "../../shared/api/l3";

const BUSINESS_SUBJECT_RE = /^(140[35]|1601|5001|5051|5301|540[12]|560[123]|5711)/;

function displayRate(rate: string): string {
  if (rate === "None" || rate === "null" || !rate.trim()) return "未知";
  const value = Number(rate);
  return Number.isFinite(value) ? (value * 100).toLocaleString("zh-CN", { maximumFractionDigits: 6 }) + "%" : "未知";
}

function displayMoney(value: string): string {
  const n = Number(value);
  return Number.isFinite(n) ? n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 4 }) : value;
}

export interface InvoiceVoucherSubjectModalProps {
  invoice: InvoiceDTO | null;
  direction: "input" | "output";
  accountOptions: { value: number; label: string; code?: string }[];
  canWrite: boolean;
  onClose: () => void;
  onSaved: () => void;
  onNotify: (msg: string) => void;
  onOpenVoucher?: (periodYm?: string) => void;
}

type VoucherLineRow = {
  key: string;
  subject_code: string;
  subject_name: string;
  debit: string;
  credit: string;
  memo?: string;
  isBusiness: boolean;
  matchedAccountId?: number;
};

function cleanSubjectName(code: string, name: string): string {
  const c = code.trim();
  const n = name.trim();
  if (c && n.startsWith(c + " ")) return n.slice(c.length + 1).trim();
  return n;
}

export function InvoiceVoucherSubjectModal({
  invoice,
  direction,
  accountOptions,
  canWrite,
  onClose,
  onSaved,
  onNotify,
  onOpenVoucher,
}: InvoiceVoucherSubjectModalProps) {
  const [selectedId, setSelectedId] = useState<number | undefined>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setSelectedId(invoice?.accounting_account_id ?? undefined);
  }, [invoice]);

  const codeToId = useMemo(() => {
    const map = new Map<string, number>();
    for (const opt of accountOptions) {
      const code = (opt.code ?? opt.label.split(/\s+/)[0] ?? "").trim();
      if (code) map.set(code, opt.value);
    }
    return map;
  }, [accountOptions]);

  const snapshot = invoice?.cloud_subject_snapshot;
  const locked = !invoice || !canWrite || !!invoice.journal_entry_id || invoice.tax_status === "void";

  const voucherLines: VoucherLineRow[] = useMemo(() => {
    if (!invoice) return [];
    const raw =
      snapshot?.linked_voucher_lines?.length
        ? snapshot.linked_voucher_lines
        : snapshot?.subjects?.length
          ? snapshot.subjects
          : snapshot?.candidates?.length
            ? snapshot.candidates
            : [];
    return raw.map((l, idx) => {
      const code = String(l.subject_code || "").trim();
      return {
        key: `${code}-${idx}`,
        subject_code: code,
        subject_name: cleanSubjectName(code, String(l.subject_name || "")),
        debit: String(l.debit ?? "0"),
        credit: String(l.credit ?? "0"),
        memo: "memo" in l && l.memo ? String(l.memo) : "",
        isBusiness: BUSINESS_SUBJECT_RE.test(code),
        matchedAccountId: codeToId.get(code),
      };
    });
  }, [invoice, snapshot, codeToId]);

  const bookedEntries = useMemo(
    () => Object.entries(invoice?.booked_subjects ?? {}),
    [invoice],
  );

  const historical = invoice?.historical_subject_hints ?? [];
  const voucherContext = snapshot?.voucher_context ?? [];
  const memoVouchers = snapshot?.memo_vouchers ?? [];
  const groupMatch = snapshot?.group_match;
  const comparison = snapshot?.line_comparison;

  const sameTotal = useMemo(() => {
    if (!invoice || !snapshot || snapshot.total === undefined || snapshot.total === null) return true;
    const snapNum = Number(String(snapshot.total).replace(/,/g, ""));
    const invNum = Number(invoice.total_amount);
    return Number.isFinite(snapNum) && Number.isFinite(invNum) && Math.abs(snapNum - invNum) < 0.005;
  }, [invoice, snapshot]);

  const isMultiBusiness = useMemo(() => {
    const bizCodes = new Set(voucherLines.filter((l) => l.isBusiness).map((l) => l.subject_code));
    return bizCodes.size > 1;
  }, [voucherLines]);

  async function save(accountId: number | null) {
    if (!invoice || locked) return;
    setBusy(true);
    try {
      await apiFetch("/api/v1/treasury/account-selection", {
        method: "PATCH",
        body: JSON.stringify({
          kind: "invoice",
          ids: [invoice.id],
          account_id: accountId,
        }),
      });
      onNotify(accountId ? "已更新本张发票会计科目选择（未生成凭证）" : "已清除指定科目，恢复规则判断");
      onSaved();
      onClose();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "科目保存失败");
    } finally {
      setBusy(false);
    }
  }

  const itemSummary = invoice?.lines?.map((l) => l.item_name).filter(Boolean).join("；") || invoice?.remark || "—";
  const selectedLabel = accountOptions.find((o) => o.value === selectedId)?.label;

  return (
    <Modal
      open={!!invoice}
      width={780}
      centered
      title={
        invoice ? (
          <Space size={8} wrap>
            <span>会计科目参考与核对</span>
            <Tag color="blue">{invoice.invoice_no}</Tag>
            {isMultiBusiness && <Tag color="orange">多科目待指定</Tag>}
            {invoice.accounting_account_id && <Tag color="green">已指定科目</Tag>}
          </Space>
        ) : (
          ""
        )
      }
      onCancel={() => {
        if (!busy) onClose();
      }}
      footer={
        <Space wrap>
          <Button disabled={busy} onClick={onClose}>
            取消
          </Button>
          {!locked && invoice?.accounting_account_id && (
            <Button danger disabled={busy} onClick={() => void save(null)}>
              清除指定科目
            </Button>
          )}
          {!locked && (
            <Button
              type="primary"
              loading={busy}
              disabled={selectedId === undefined}
              onClick={() => void save(selectedId ?? null)}
            >
              确认保存科目
            </Button>
          )}
        </Space>
      }
    >
      {invoice && (
        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <Descriptions
            size="small"
            bordered
            column={3}
            labelStyle={{ width: 92, padding: "6px 10px" }}
            contentStyle={{ padding: "6px 10px" }}
          >
            <Descriptions.Item label="开票日期">{invoice.issue_date}</Descriptions.Item>
            <Descriptions.Item label={direction === "input" ? "销售方" : "购买方"} span={2}>
              {invoice.counterparty_name || "—"}
            </Descriptions.Item>
            <Descriptions.Item label="未税金额">¥ {invoice.amount_excl_tax}</Descriptions.Item>
            <Descriptions.Item label="税额">¥ {invoice.tax_amount}</Descriptions.Item>
            <Descriptions.Item label="价税合计">
              <strong>¥ {invoice.total_amount}</strong>
            </Descriptions.Item>
            <Descriptions.Item label="开票内容" span={3}>
              {itemSummary}
            </Descriptions.Item>
            {invoice.lines?.length > 1 && (
              <Descriptions.Item label="明细行数" span={3}>
                共 {invoice.lines.length} 行（点击表格「详情」可看完整票面）
              </Descriptions.Item>
            )}
          </Descriptions>

          {invoice.suggested_account_code && (
            <Alert type="info" showIcon
              message={`AI推荐科目（仅供参考） · ${invoice.suggested_account_code} ${invoice.suggested_account_name ?? ""}`}
              description={`${invoice.suggested_account_reason || "发票品名规则"}；历史确认样本 ${invoice.suggested_account_samples || 0} 条。请核对实际用途后确认保存。`} />
          )}

          {snapshot && !sameTotal && (
            <Alert
              type="warning"
              showIcon
              message={`金额提示：柠檬云快照合计（¥ ${snapshot.total}）与本地发票价税合计（¥ ${invoice.total_amount}）不一致，请先核对原件。`}
            />
          )}

          {comparison && (comparison.cloud_only.length > 0 || comparison.local_only.length > 0) && (
            <Alert
              type="warning"
              showIcon
              message="本地明细与柠檬云存在差异，请核对金额、税额及税率"
              description={
                <div style={{ fontSize: 12 }}>
                  {comparison.cloud_only.length > 0 && (
                    <div>
                      <strong>仅柠檬云：</strong>
                      {comparison.cloud_only.map((l, i) => (
                        <span key={i} style={{ marginRight: 8 }}>
                          {l.name}（金额 {displayMoney(l.net)}，税额 {displayMoney(l.tax)}，税率 {displayRate(l.rate)}，{l.count} 行）
                        </span>
                      ))}
                    </div>
                  )}
                  {comparison.local_only.length > 0 && (
                    <div>
                      <strong>仅本地：</strong>
                      {comparison.local_only.map((l, i) => (
                        <span key={i} style={{ marginRight: 8 }}>
                          {l.name}（金额 {displayMoney(l.net)}，税额 {displayMoney(l.tax)}，税率 {displayRate(l.rate)}，{l.count} 行）
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              }
            />
          )}

          <div>
            <Space size={6} wrap style={{ marginBottom: 8 }}>
              <Typography.Text strong>柠檬云关联凭证：</Typography.Text>
              {voucherContext.length > 0 ? (
                voucherContext.map((v) => (
                  <Tag key={`${v.period}-${v.number}`} color="geekblue">
                    {v.period} · {v.number}
                  </Tag>
                ))
              ) : (
                <Typography.Text type="secondary">未关联凭证号</Typography.Text>
              )}
              {memoVouchers.map((v) => (
                <Tag key={`memo-${v.period}-${v.number}`} color="default">
                  候选 {v.period} · {v.number}（{v.status}）
                </Tag>
              ))}
              {snapshot?.status && <Tag>{snapshot.status}</Tag>}
              {snapshot?.generated_at && (
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  快照：{snapshot.generated_at}
                </Typography.Text>
              )}
            </Space>

            {groupMatch && (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 8 }}
                message={`批次汇总匹配：${groupMatch.period} · ${groupMatch.voucher_no}（${groupMatch.count} 张发票汇总，金额 ${groupMatch.net} + 税 ${groupMatch.tax} = ${groupMatch.gross}）`}
                description={`${groupMatch.subject_code} ${groupMatch.subject_name} · ${groupMatch.status}`}
              />
            )}

            {voucherLines.length > 0 && (
              <Table<VoucherLineRow>
                size="small"
                bordered
                pagination={false}
                dataSource={voucherLines}
                scroll={{ y: 240 }}
                rowKey="key"
                onRow={(row) => ({
                  style:
                    row.matchedAccountId && row.matchedAccountId === selectedId
                      ? { background: "#e6f4ff" }
                      : row.isBusiness
                        ? undefined
                        : { color: "#8c8c8c" },
                })}
                columns={[
                  {
                    title: "科目编码",
                    dataIndex: "subject_code",
                    width: 105,
                  },
                  {
                    title: "科目名称",
                    dataIndex: "subject_name",
                    render: (v: string, row) => (
                      <Space size={4}>
                        <span>{v}</span>
                        {row.isBusiness && <Tag color="cyan" style={{ marginInlineEnd: 0 }}>业务科目</Tag>}
                      </Space>
                    ),
                  },
                  {
                    title: "借方",
                    dataIndex: "debit",
                    width: 95,
                    align: "right",
                    render: (v: string) => (Number(v) ? v : "—"),
                  },
                  {
                    title: "贷方",
                    dataIndex: "credit",
                    width: 95,
                    align: "right",
                    render: (v: string) => (Number(v) ? v : "—"),
                  },
                  {
                    title: "摘要",
                    dataIndex: "memo",
                    width: 140,
                    ellipsis: true,
                    render: (v: string) => v || "—",
                  },
                  {
                    title: "选择",
                    width: 95,
                    align: "center",
                    render: (_, row) => {
                      if (locked) return <span style={{ color: "#8c8c8c", fontSize: 12 }}>只读</span>;
                      if (!row.matchedAccountId) {
                        return <span style={{ color: "#8c8c8c", fontSize: 12 }}>往来/非许可</span>;
                      }
                      const active = row.matchedAccountId === selectedId;
                      return (
                        <Button
                          size="small"
                          type={active ? "primary" : "link"}
                          icon={active ? <CheckOutlined /> : undefined}
                          onClick={() => setSelectedId(row.matchedAccountId)}
                        >
                          {active ? "已选" : "选此科目"}
                        </Button>
                      );
                    },
                  },
                ]}
              />
            )}

            {voucherLines.length === 0 && historical.length > 0 && (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                {historical.map((h, i) => (
                  <div key={i} style={{ padding: "8px 10px", border: "1px solid #f0f0f0", borderRadius: 6 }}>
                    <div style={{ marginBottom: 4, fontSize: 12, color: "#595959" }}>
                      {h.period} · {h.voucher_no} · {h.status}
                    </div>
                    <Space size={[6, 6]} wrap>
                      {Object.entries(h.subjects).map(([code, name]) => {
                        const matchedId = codeToId.get(code);
                        const active = !!matchedId && matchedId === selectedId;
                        return matchedId && !locked ? (
                          <Tag
                            key={code}
                            color={active ? "blue" : "default"}
                            style={{ cursor: "pointer" }}
                            onClick={() => setSelectedId(matchedId)}
                          >
                            {active ? "✓ " : ""}
                            {code} {cleanSubjectName(code, name)}
                          </Tag>
                        ) : (
                          <Tag key={code}>
                            {code} {cleanSubjectName(code, name)}
                          </Tag>
                        );
                      })}
                    </Space>
                  </div>
                ))}
              </div>
            )}

            {voucherLines.length === 0 && historical.length === 0 && bookedEntries.length > 0 && (
              <Space size={[6, 6]} wrap>
                {bookedEntries.map(([code, name]) => (
                  <Tag key={code}>
                    {code} {name}
                  </Tag>
                ))}
              </Space>
            )}

            {invoice.journal_entry_id && invoice.journal_entry_no && (
              <Alert
                type="info"
                showIcon
                style={{ marginTop: 8 }}
                message={
                  <Space>
                    <span>
                      本张发票已关联本地凭证 {invoice.journal_entry_no}（
                      {invoice.journal_entry_status === "posted"
                        ? "已过账"
                        : invoice.journal_entry_status === "reversed"
                          ? "已冲销"
                          : "草稿"}
                      ），不可直接在此改科目，请先在凭证中核对。
                    </span>
                    {onOpenVoucher && (
                      <Button
                        size="small"
                        type="link"
                        onClick={() => {
                          onClose();
                          onOpenVoucher(invoice.journal_entry_period_ym ?? undefined);
                        }}
                      >
                        查看凭证
                      </Button>
                    )}
                  </Space>
                }
              />
            )}
          </div>

          <Divider style={{ margin: "4px 0" }} />

          <div>
            <div style={{ marginBottom: 6, fontSize: 13 }}>
              <strong>指定本张发票会计科目：</strong>
              {selectedLabel ? (
                <Tag color="blue" style={{ marginLeft: 6 }}>
                  {selectedLabel}
                </Tag>
              ) : (
                <span style={{ color: "#8c8c8c", marginLeft: 6 }}>
                  {locked ? "当前单据只读" : "可在上方凭证分录点「选此科目」，或在下方下拉搜索任意末级科目"}
                </span>
              )}
            </div>
            {!locked && (
              <Select
                style={{ width: "100%" }}
                showSearch
                allowClear
                optionFilterProp="label"
                placeholder={
                  direction === "output"
                    ? "输入科目编码或名称（仅限收入末级科目）"
                    : "输入科目编码或名称（仅限资产/成本/费用末级科目，不含现金银行）"
                }
                options={accountOptions}
                value={selectedId}
                onChange={(v) => setSelectedId(v)}
                disabled={busy}
              />
            )}
            <div style={{ marginTop: 6, fontSize: 12, color: "#8c8c8c" }}>
              说明：保存后仅记录本张发票的会计科目选择（写入审计日志），不会自动生成或修改已过账凭证；随时可再点旁边的依据图标反查原柠檬云凭证。
            </div>
          </div>
        </div>
      )}
    </Modal>
  );
}
