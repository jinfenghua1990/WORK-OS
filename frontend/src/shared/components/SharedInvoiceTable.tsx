import { Space, Table, Tag, Tooltip, type TableProps } from "antd";
import type { ColumnsType } from "antd/es/table";

export const INVOICE_RATE_COLORS: Record<string, string> = {
  "13": "blue",
  "9": "cyan",
  "6": "purple",
  "3": "orange",
  "1": "gold",
  "0": "default",
};

export function formatInvoiceRateText(value: string): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return n <= 1 ? `${Math.round(n * 100)}%` : `${n}%`;
}

export interface SharedInvoiceRecord {
  hasInvoice?: boolean;
  invoice_no?: string | null;
  issue_date?: string | null;
  counterparty_name?: string | null;
  entity_id?: number | null;
  entity_name?: string | null;
  item_summary?: string | null;
  tax_rates?: string[] | null;
  net?: string | number | null;
  tax?: string | number | null;
  total?: string | number | null;
  tax_status?: string | null;
  is_red?: boolean | null;
  original_invoice_no?: string | null;
  red_offset_status?: "none" | "partial" | "full" | "red" | string | null;
  red_flushed_amount?: string | number | null;
  red_offset_invoice_nos?: string[] | null;
}

export function isInvoiceOffsetRow(r: SharedInvoiceRecord): boolean {
  return r.red_offset_status === "full" || r.red_offset_status === "red" || Boolean(r.is_red);
}

export interface SharedInvoiceTableProps<T extends SharedInvoiceRecord> {
  dataSource: T[];
  rowKey: TableProps<T>["rowKey"];
  leadingColumns?: ColumnsType<T>;
  trailingColumns?: ColumnsType<T>;
  counterpartyTitle?: string;
  resolveEntityName?: (row: T) => string;
  loading?: boolean;
  emptyText?: string;
  rowSelection?: TableProps<T>["rowSelection"];
  onRowDoubleClick?: (row: T) => void;
}

/**
 * 共享发票台账表格组件：
 * 右侧 10 列核心发票台账（红蓝字/对冲、经营主体、发票号码、开票日期、往来单位、开票内容、税率、未税金额、税额、价税合计）
 * 统一复用「取得发票 / 开具发票」的样式和列宽；各模块只需通过 leadingColumns 在左侧 DIY 状态与操作列。
 */
export function SharedInvoiceTable<T extends SharedInvoiceRecord>({
  dataSource,
  rowKey,
  leadingColumns = [],
  trailingColumns = [],
  counterpartyTitle = "往来单位",
  resolveEntityName,
  loading = false,
  emptyText = "当前范围暂无发票",
  rowSelection,
  onRowDoubleClick,
}: SharedInvoiceTableProps<T>) {
  const strike = (r: T, text: string) => (
    <span className={isInvoiceOffsetRow(r) ? "wos-strike" : undefined}>{text}</span>
  );

  const coreColumns: ColumnsType<T> = [
    {
      title: "红蓝字 / 对冲",
      width: 125,
      ellipsis: { showTitle: false },
      render: (_, r) => {
        if (r.hasInvoice === false) return "—";
        if (r.tax_status === "void") {
          return (
            <Tooltip title="发票已作废">
              <Tag color="default">已作废</Tag>
            </Tooltip>
          );
        }
        if (r.is_red) {
          return (
            <Tooltip title={r.original_invoice_no ? `对冲蓝票：${r.original_invoice_no}` : "红字冲销"}>
              <Tag color="red">红字冲销</Tag>
            </Tooltip>
          );
        }
        if (r.red_offset_status === "full") {
          const nos = r.red_offset_invoice_nos?.length ? `红票：${r.red_offset_invoice_nos.join(", ")}` : "已全额红冲";
          return (
            <Tooltip title={nos}>
              <Tag color="default">蓝字·已全额红冲</Tag>
            </Tooltip>
          );
        }
        if (r.red_offset_status === "partial") {
          const nos = r.red_offset_invoice_nos?.length ? `红票：${r.red_offset_invoice_nos.join(", ")}` : "部分红冲";
          return (
            <Tooltip title={nos}>
              <Tag color="orange">蓝字·部分红冲 (-{String(r.red_flushed_amount ?? 0)})</Tag>
            </Tooltip>
          );
        }
        return <Tag color="blue">蓝字</Tag>;
      },
    },
    {
      title: "经营主体",
      width: 150,
      ellipsis: { showTitle: false },
      render: (_, r) => {
        const name = resolveEntityName
          ? resolveEntityName(r)
          : r.entity_name || (r.entity_id ? `主体 #${r.entity_id}` : "—");
        return (
          <Tooltip title={name}>
            <span>{name}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "发票号码",
      dataIndex: "invoice_no",
      width: 170,
      ellipsis: true,
      render: (v: unknown, r) => strike(r, String(v || "—")),
    },
    {
      title: "开票日期",
      dataIndex: "issue_date",
      width: 96,
      render: (v: unknown) => String(v || "—"),
    },
    {
      title: counterpartyTitle,
      dataIndex: "counterparty_name",
      width: 170,
      ellipsis: { showTitle: false },
      render: (v: unknown) => (
        <Tooltip title={String(v ?? "")}>
          <span>{String(v || "—")}</span>
        </Tooltip>
      ),
    },
    {
      title: "开票内容",
      width: 190,
      ellipsis: { showTitle: false },
      render: (_, r) => {
        const s = r.item_summary || "—";
        return (
          <Tooltip title={s}>
            <span className={isInvoiceOffsetRow(r) ? "wos-strike" : undefined}>{s}</span>
          </Tooltip>
        );
      },
    },
    {
      title: "税率",
      width: 78,
      render: (_, r) => {
        const rates = [...new Set((r.tax_rates || []).filter(Boolean))];
        if (!rates.length) return "—";
        return (
          <Space size={4} wrap>
            {rates.map((v) => (
              <Tag key={v} color={INVOICE_RATE_COLORS[formatInvoiceRateText(v).replace("%", "")] ?? "default"}>
                {formatInvoiceRateText(v)}
              </Tag>
            ))}
          </Space>
        );
      },
    },
    {
      title: "未税金额",
      align: "right",
      width: 92,
      render: (_, r) => r.hasInvoice === false ? "—" : strike(r, Number(r.net ?? 0).toFixed(2)),
    },
    {
      title: "税额",
      align: "right",
      width: 82,
      render: (_, r) => r.hasInvoice === false ? "—" : strike(r, Number(r.tax ?? 0).toFixed(2)),
    },
    {
      title: "价税合计",
      align: "right",
      width: 98,
      render: (_, r) => {
        if (r.hasInvoice === false) return "—";
        const total =
          r.total !== undefined && r.total !== null
            ? Number(r.total)
            : Number(r.net ?? 0) + Number(r.tax ?? 0);
        return strike(r, total.toFixed(2));
      },
    },
  ];

  return (
    <Table<T>
      className="wos-invoice-claim-table"
      rowKey={rowKey}
      size="small"
      tableLayout="fixed"
      loading={loading}
      pagination={false}
      dataSource={dataSource}
      scroll={{ x: "max-content" }}
      locale={{ emptyText }}
      rowSelection={rowSelection}
      onRow={onRowDoubleClick ? (r) => ({ onDoubleClick: () => onRowDoubleClick(r) }) : undefined}
      rowClassName={(r) =>
        isInvoiceOffsetRow(r) ? "wos-row-red-offset" : r.red_offset_status === "partial" ? "wos-row-red-partial" : ""
      }
      columns={[...leadingColumns, ...coreColumns, ...trailingColumns]}
    />
  );
}
