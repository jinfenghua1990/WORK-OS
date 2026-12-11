import { useMemo, useState } from "react";
import { Button, Select, Space, Tag, Tooltip } from "antd";
import type { ColumnsType } from "antd/es/table";
import { SharedInvoiceTable, type SharedInvoiceRecord } from "../../shared/components/SharedInvoiceTable";

type Row = Record<string, unknown> & SharedInvoiceRecord;

export interface ProjectInvoiceLedgerProps {
  rows: Row[];
  loading?: boolean;
  contracts?: Row[];
  expenses?: Row[];
  showToolbar?: boolean;
  emptyText?: string;
  canExpense?: boolean;
  canInvoice?: boolean;
  onRefresh?: () => void;
  onPreview: (row: Row) => void;
  onRegisterExpense?: (row: Row) => void;
  onEditClaim?: (row: Row) => void;
  onRelease?: (row: Row) => void;
}

/**
 * 会务项目发票台账：复用 SharedInvoiceTable 右侧 10 列核心发票数据，
 * 左侧按项目内业务需求 DIY（方向 / 归属 / 付款报销人 / 会计科目 / 紧凑单行操作链接）。
 */
export function ProjectInvoiceLedger({
  rows,
  loading = false,
  contracts = [],
  expenses = [],
  showToolbar = false,
  emptyText = "暂无已领取发票",
  canExpense = false,
  canInvoice = false,
  onRefresh,
  onPreview,
  onRegisterExpense,
  onEditClaim,
  onRelease,
}: ProjectInvoiceLedgerProps) {
  const [dirFilter, setDirFilter] = useState<"all" | "input" | "output">("all");

  const filtered = useMemo(() => {
    if (!showToolbar || dirFilter === "all") return rows;
    return rows.filter((r) => String(r.direction) === dirFilter);
  }, [rows, showToolbar, dirFilter]);

  const inputCount = useMemo(() => rows.filter((r) => r.direction === "input").length, [rows]);
  const outputCount = useMemo(() => rows.filter((r) => r.direction === "output").length, [rows]);
  const netSum = useMemo(() => filtered.reduce((s, r) => s + Number(r.net ?? 0), 0), [filtered]);
  const taxSum = useMemo(() => filtered.reduce((s, r) => s + Number(r.tax ?? 0), 0), [filtered]);
  const totalSum = useMemo(
    () => filtered.reduce((s, r) => s + Number(r.total ?? Number(r.net ?? 0) + Number(r.tax ?? 0)), 0),
    [filtered],
  );

  const hasActions = Boolean((canExpense && onRegisterExpense) || (canInvoice && (onEditClaim || onRelease)));
  const actionColWidth = canExpense && canInvoice ? 182 : canInvoice ? 124 : 72;

  const leadingColumns: ColumnsType<Row> = [
    {
      title: "方向",
      width: 68,
      fixed: "left",
      render: (_, r) =>
        r.direction === "output" ? <Tag color="purple">开具</Tag> : <Tag color="cyan">取得</Tag>,
    },
    {
      title: "项目内归属",
      width: 140,
      ellipsis: { showTitle: false },
      render: (_, r) => {
        const contract = contracts.find((c) => Number(c.id) === Number(r.contract_id));
        const expense = expenses.find((e) => Number(e.id) === Number(r.expense_id));
        const text = [contract && String(contract.name), expense && String(expense.description)]
          .filter(Boolean)
          .join(" / ");
        return text ? (
          <Tooltip title={text}>
            <Tag
              color="blue"
              style={{ maxWidth: 126, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", marginInlineEnd: 0 }}
            >
              {text}
            </Tag>
          </Tooltip>
        ) : (
          <Tag color="orange">待归属</Tag>
        );
      },
    },
    {
      title: "付款 / 报销人",
      width: 128,
      render: (_, r) => {
        if (r.direction === "output") return <span className="muted">—</span>;
        if (r.payer_type === "employee") {
          const intent = r.reimbursement_intent === "self_paid" ? "个人承担" : "待报销";
          return <Tag color="gold">{`${String(r.payer_user_name || "待核验")} · ${intent}`}</Tag>;
        }
        const label =
          ({ company: "公司付款", project_fund: "项目资金", other: "其他" } as Record<string, string>)[
            String(r.payer_type)
          ] ?? "公司付款";
        return <Tag color="default">{label}</Tag>;
      },
    },
    {
      title: "会计科目",
      width: 145,
      ellipsis: { showTitle: false },
      render: (_, r) => {
        const text = r.account_code ? `${String(r.account_code)} · ${String(r.account_name ?? "")}` : "—";
        return (
          <Tooltip title={text}>
            <span>{text}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "操作",
      width: hasActions ? actionColWidth : 60,
      render: (_, r) => {
        const showReg = canExpense && r.direction === "input" && r.expense_id == null && Boolean(onRegisterExpense);
        const showEdit = canInvoice && Boolean(onEditClaim);
        const showRelease = canInvoice && Boolean(onRelease);
        return (
          <Space size={6} style={{ whiteSpace: "nowrap" }}>
            {showEdit && (
              <Button size="small" type="link" onClick={() => onEditClaim?.(r)}>
                修改领取
              </Button>
            )}
            {showReg && (
              <Button size="small" type="link" onClick={() => onRegisterExpense?.(r)}>
                登记支出
              </Button>
            )}
            {showRelease && (
              <Button size="small" type="link" onClick={() => onRelease?.(r)}>
                撤回
              </Button>
            )}
            {!showReg && !showEdit && !showRelease && (
              <Button size="small" type="link" onClick={() => onPreview(r)}>
                预览
              </Button>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <div className="wos-project-invoice-inbox">
      {showToolbar && (
        <Space
          className="wos-invoice-claim-toolbar"
          style={{ marginBottom: 6, width: "100%", justifyContent: "space-between" }}
          wrap
        >
          <Space wrap>
            <Select
              value={dirFilter}
              style={{ width: 155 }}
              onChange={setDirFilter}
              options={[
                { value: "all", label: `全部发票 (${rows.length})` },
                { value: "input", label: `取得发票 (${inputCount})` },
                { value: "output", label: `开具发票 (${outputCount})` },
              ]}
            />
            <Tag color="blue" style={{ marginInlineEnd: 0 }}>共 {filtered.length}</Tag>
            <Tag color="cyan" style={{ marginInlineEnd: 0 }}>取得 {inputCount}</Tag>
            <Tag color="purple" style={{ marginInlineEnd: 0 }}>开具 {outputCount}</Tag>
            <span className="muted">
              未税 {netSum.toFixed(2)} · 税额 {taxSum.toFixed(2)} · 价税合计 {totalSum.toFixed(2)}
            </span>
          </Space>
          <Space>
            <span className="muted">双击任意行预览发票原件</span>
            {onRefresh && <Button onClick={onRefresh}>刷新</Button>}
          </Space>
        </Space>
      )}
      <SharedInvoiceTable<Row>
        rowKey={(r) => String(r.claim_id ?? r.invoice_id)}
        loading={loading}
        dataSource={filtered}
        emptyText={emptyText}
        leadingColumns={leadingColumns}
        onRowDoubleClick={onPreview}
      />
    </div>
  );
}
