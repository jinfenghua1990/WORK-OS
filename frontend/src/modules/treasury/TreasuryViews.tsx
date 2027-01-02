import { TaxSupplementPanel } from "./TaxSupplementPanel";
import { buildQuickInvoiceUrl } from "../../shared/utils/quickInvoice";
import {
  CheckCircleOutlined,
  CloudSyncOutlined,
  FileDoneOutlined,
  FileTextOutlined,
  PlusOutlined,
  ReconciliationOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SafetyCertificateOutlined,
  UserSwitchOutlined,
  WalletOutlined,
} from "@ant-design/icons";
import { Modal } from "antd";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { localTodayISO } from "../../shared/utils/date";
import { formatCents, sumCents } from "../../shared/utils/money";
import { downloadCsv } from "../../shared/utils/csv";
import {
  l1Api,
  type BusinessLineItem,
  type EvidenceFileItem,
  type PartyItem,
  type UserProfile,
} from "../../shared/api/l1";
import { l2Api, type AccountItem, type SubledgerItemDTO } from "../../shared/api/l2";
import { ConfigurableTable, type TableColumnDef } from "../../shared/components/ConfigurableTable";
import {
  l3Api,
  type InvoiceDTO,
  type OperatingExpenseDTO,
  type PersonalAdvanceDTO,
  type TaxReconPeriodDTO,
  type TaxUnbilledCohortDTO,
} from "../../shared/api/l3";

interface TreasuryPageProps {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate?: (path: string) => void;
}

const TAX_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  pending: { label: "待认证", cls: "pill-warning" },
  verified_deductible: { label: "已认证可抵扣", cls: "pill-success" },
  non_deductible: { label: "不可抵扣/已转出", cls: "pill-danger" },
  void: { label: "已作废", cls: "pill-neutral" },
};

const ADVANCE_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  draft: { label: "草稿", cls: "pill-neutral" },
  pending_approval: { label: "待确认审批", cls: "pill-info" },
  posted: { label: "已过账(生成员工应付)", cls: "pill-success" },
  settled: { label: "已付款结清", cls: "pill-success" },
  rejected: { label: "已驳回(已释放发票)", cls: "pill-danger" },
};

function StatusPill({ cls, label }: { cls: string; label: string }) {
  return (
    <span className={`pill ${cls}`}>
      <span className="pill-dot" />
      {label}
    </span>
  );
}

// ============================================================================
// 2 & 3. 进项发票池 (/treasury/invoices-in) & 销项开票台账 (/treasury/invoices-out)
// ============================================================================
export function InvoicePoolBase({
  direction,
  onNotify,
}: {
  direction: "input" | "output";
  onNotify: (msg: string) => void;
}) {
  const isInput = direction === "input";
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [invoices, setInvoices] = useState<InvoiceDTO[]>([]);
  const [searchText, setSearchText] = useState("");
  const [redFilter, setRedFilter] = useState<"all" | "blue" | "red">("all");
  const [busy, setBusy] = useState(false);
  const [showCreate, setShowCreate] = useState(false);

  const [invoiceNo, setInvoiceNo] = useState("");
  const [issueDate, setIssueDate] = useState(localTodayISO());
  const [counterparty, setCounterparty] = useState("");
  const [isRed, setIsRed] = useState(false);
  const [origId, setOrigId] = useState("");
  const [taxRate, setTaxRate] = useState("0.130000");
  const [exclAmt, setExclAmt] = useState("");
  const [taxAmt, setTaxAmt] = useState("");
  const [remark, setRemark] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [ents, rows] = await Promise.all([
        l1Api.entities(),
        l3Api.allInvoices(direction, { entity_id: entityId }),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setInvoices(rows);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载发票池失败");
    }
  }, [entityId, isInput, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSync = async () => {
    setBusy(true);
    try {
      const r = await l3Api.syncFromImports(entityId);
      onNotify(`同步完成：新增发票 ${r.invoices_created} 张（红票自动关联 ${r.red_invoices_linked} 张）`);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "同步失败");
    } finally {
      setBusy(false);
    }
  };

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId) return;
    setBusy(true);
    try {
      const payload = {
        entity_id: entityId,
        invoice_no: invoiceNo,
        issue_date: issueDate,
        counterparty_name: counterparty,
        is_red: isRed,
        original_invoice_id: isRed && origId ? Number(origId) : null,
        remark,
        lines: [{ item_name: "应税明细", tax_rate: taxRate, amount_excl_tax: exclAmt, tax_amount: taxAmt }],
      };
      if (isInput) {
        await l3Api.createInputInvoice(payload);
      } else {
        await l3Api.createOutputInvoice(payload);
      }
      onNotify(`已登记${isInput ? "进项" : "销项"}发票 ${invoiceNo}`);
      setShowCreate(false);
      setInvoiceNo("");
      setExclAmt("");
      setTaxAmt("");
      setRemark("");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "登记发票失败");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitTaxCert = async (inv: InvoiceDTO, toStatus: InvoiceDTO["tax_status"]) => {
    setBusy(true);
    try {
      const req = await l3Api.submitInvoiceTaxCertChange(inv.id, {
        to_status: toStatus,
        event_date: localTodayISO(),
        tax_period_ym: inv.period_ym,
        note: `申请变更税务状态 -> ${toStatus}`,
        auto_approve: true,
      });
      if (req.status === "approved") {
        onNotify(`发票 ${inv.invoice_no} 税务状态已直接确认生效`);
        await loadAll();
      } else {
        onNotify(`已提交审批单 ${req.request_no}（发票 ${inv.invoice_no}），请复核确认`);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "提交认证变更失败");
    } finally {
      setBusy(false);
    }
  };

  const filteredInvoices = useMemo(() => {
    return invoices.filter((inv) => {
      if (redFilter === "blue" && inv.is_red) return false;
      if (redFilter === "red" && !inv.is_red) return false;
      const q = searchText.trim().toLowerCase();
      if (!q) return true;
      return inv.invoice_no.toLowerCase().includes(q) || inv.counterparty_name.toLowerCase().includes(q);
    });
  }, [invoices, redFilter, searchText]);

  const blueCount = useMemo(() => invoices.filter((i) => !i.is_red).length, [invoices]);
  const redCount = useMemo(() => invoices.filter((i) => i.is_red).length, [invoices]);

  const invoiceColumns = useMemo<TableColumnDef<InvoiceDTO>[]>(
    () => [
      { key: "issue_date", label: "开票日期", render: (inv) => <span className="mono">{inv.issue_date}</span> },
      { key: "invoice_no", label: "发票号码", render: (inv) => <span className="mono">{inv.invoice_no}</span> },
      {
        key: "is_red",
        label: "蓝/红",
        render: (inv) => <StatusPill cls={inv.is_red ? "pill-danger" : "pill-info"} label={inv.is_red ? "红票" : "蓝票"} />,
      },
      {
        key: "counterparty_name",
        label: "往来单位",
        render: (inv) => (
          <div style={{ maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {inv.counterparty_name || "—"}
          </div>
        ),
      },
      {
        key: "amount_excl_tax",
        label: "不含税金额",
        align: "right",
        render: (inv) => <span className="mono-num">{inv.amount_excl_tax}</span>,
      },
      {
        key: "tax_amount",
        label: "税额",
        align: "right",
        render: (inv) => <span className="mono-num">{inv.tax_amount}</span>,
      },
      {
        key: "total_amount",
        label: "价税合计",
        align: "right",
        render: (inv) => <span className="mono-num" style={{ fontWeight: 600 }}>{inv.total_amount}</span>,
      },
      {
        key: "tax_status",
        label: "税务状态",
        render: (inv) => {
          const ts = TAX_STATUS_LABELS[inv.tax_status] ?? { label: inv.tax_status, cls: "pill-neutral" };
          return <StatusPill cls={ts.cls} label={ts.label} />;
        },
      },
      {
        key: "extra",
        titleText: isInput ? "报销绑定 / 认证" : "关联原蓝票 / 订单号",
        label: isInput ? "报销绑定 / 认证" : "关联原蓝票 / 订单号",
        render: (inv) =>
          isInput ? (
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              {inv.bound_to_advance && <StatusPill cls="pill-success" label="已报销绑定" />}
              {inv.tax_status === "pending" && !inv.is_red && (
                <button className="btn btn-sm" disabled={busy} onClick={() => void handleSubmitTaxCert(inv, "verified_deductible")}>
                  申请认证抵扣
                </button>
              )}
              {inv.tax_status === "verified_deductible" && (
                <button className="btn btn-sm" disabled={busy} onClick={() => void handleSubmitTaxCert(inv, "non_deductible")}>
                  进项转出
                </button>
              )}
            </div>
          ) : (
            <div className="cell-sub" style={{ marginTop: 0 }}>
              {inv.original_invoice_no ? `冲:${inv.original_invoice_no}` : ""}
              {inv.source_order_refs.length > 0 ? ` 订单:${inv.source_order_refs.join(",")}` : ""}
              {!inv.original_invoice_no && inv.source_order_refs.length === 0 ? "—" : ""}
            </div>
          ),
      },
    ],
    [isInput, busy],
  );

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            {isInput ? (
              <FileDoneOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            ) : (
              <FileTextOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            )}
            <h1 className="wos-page-title">{isInput ? "进项发票池（取得发票强隔离）" : "销项开票台账（开具发票强隔离）"}</h1>
          </div>
          <p className="wos-page-subtitle">
            {isInput
              ? "进销项严格物理与接口隔离：支持一票多税率、红票防超额红冲、认证变更双人审批与个人垫付报销防重复绑定。"
              : "销项台账与进项严格隔离：支持从备注自动提取可选订单号 (source_order_refs)、红冲关联追踪，驱动一般纳税人未开票池核算。"}
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn btn-primary" onClick={() => setShowCreate(true)}>
            <PlusOutlined /> 手工登记{isInput ? "进项" : "销项"}票
          </button>
          <button className="btn" disabled={busy} onClick={() => void handleSync()}>
            <CloudSyncOutlined /> 同步导入批次
          </button>
        </div>
      </div>

      <div className="kpi-grid-4">
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>已入池总票数</span>
          </div>
          <div className="kpi-value">{invoices.length}</div>
          <div className="kpi-foot">{isInput ? "独立进项池" : "独立销项台账"}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>蓝字正数发票</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--brand-primary)" }}>
            {blueCount}
          </div>
          <div className="kpi-foot">合规正数税票</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>红字冲销发票</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--rose-text)" }}>
            {redCount}
          </div>
          <div className="kpi-foot">防跨向/防超额红冲校验</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>{isInput ? "已被垫付报销绑定" : "含提取订单号票据"}</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--emerald-text)" }}>
            {isInput ? invoices.filter((i) => i.bound_to_advance).length : invoices.filter((i) => i.source_order_refs.length > 0).length}
          </div>
          <div className="kpi-foot">{isInput ? "唯一索引防重复报销" : "自动反查销售台账"}</div>
        </div>
      </div>

      <div className="card">
        <div className="wos-toolbar">
          <div className="segmented-group">
            {[
              ["all", "全部票据", invoices.length],
              ["blue", "蓝字正数", blueCount],
              ["red", "红字冲销", redCount],
            ].map(([k, label, cnt]) => (
              <button
                key={String(k)}
                className={`segmented-btn ${redFilter === k ? "active" : ""}`}
                onClick={() => setRedFilter(k as "all" | "blue" | "red")}
              >
                {label}
                <span className="segmented-count">{cnt}</span>
              </button>
            ))}
          </div>
          <input
            className="wos-input"
            placeholder="搜索发票号码 / 往来单位..."
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
        </div>

        <ConfigurableTable
          tableKey={isInput ? "treasury_invoices_input" : "treasury_invoices_output"}
          columns={invoiceColumns}
          rows={filteredInvoices}
          rowKey={(inv) => inv.id}
          emptyText={`暂无匹配的${isInput ? "进项" : "销项"}发票。`}
        />
      </div>

      {showCreate && (
        <div className="cmd-backdrop" onClick={() => setShowCreate(false)}>
          <div className="cmd-modal" style={{ width: 540 }} onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div className="cell-primary" style={{ fontSize: 15 }}>
                登记{isInput ? "进项" : "销项"}发票
              </div>
              <button className="btn btn-sm" onClick={() => setShowCreate(false)}>
                关闭
              </button>
            </div>
            <form onSubmit={(e) => void handleCreate(e)}>
              <div className="drawer-body" style={{ gap: 12 }}>
                <div>
                  <div className="kv-label" style={{ marginBottom: 4 }}>发票号码</div>
                  <input className="wos-input" style={{ width: "100%" }} required placeholder="如 26332000001234567890" value={invoiceNo} onChange={(e) => setInvoiceNo(e.target.value)} />
                </div>
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 10 }}>
                  <div>
                    <div className="kv-label" style={{ marginBottom: 4 }}>开票日期</div>
                    <input className="wos-input" style={{ width: "100%", minWidth: 0 }} type="date" required value={issueDate} onChange={(e) => setIssueDate(e.target.value)} />
                  </div>
                  <div>
                    <div className="kv-label" style={{ marginBottom: 4 }}>往来单位名称</div>
                    <input className="wos-input" style={{ width: "100%", minWidth: 0 }} required placeholder="客户/供应商名称" value={counterparty} onChange={(e) => setCounterparty(e.target.value)} />
                  </div>
                </div>
                <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                  <input type="checkbox" checked={isRed} onChange={(e) => setIsRed(e.target.checked)} />
                  红字冲销发票（金额填负数）
                </label>
                {isRed && (
                  <select className="wos-input" style={{ width: "100%" }} value={origId} onChange={(e) => setOrigId(e.target.value)}>
                    <option value="">关联被红冲蓝字发票（可选）</option>
                    {invoices
                      .filter((i) => !i.is_red)
                      .map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.invoice_no} ({b.total_amount})
                        </option>
                      ))}
                  </select>
                )}
                <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 10 }}>
                  <div>
                    <div className="kv-label" style={{ marginBottom: 4 }}>税率</div>
                    <input className="wos-input" style={{ width: "100%", minWidth: 0 }} required value={taxRate} onChange={(e) => setTaxRate(e.target.value)} />
                  </div>
                  <div>
                    <div className="kv-label" style={{ marginBottom: 4 }}>不含税金额</div>
                    <input className="wos-input" style={{ width: "100%", minWidth: 0 }} required placeholder="1000.00" value={exclAmt} onChange={(e) => setExclAmt(e.target.value)} />
                  </div>
                  <div>
                    <div className="kv-label" style={{ marginBottom: 4 }}>税额</div>
                    <input className="wos-input" style={{ width: "100%", minWidth: 0 }} required placeholder="130.00" value={taxAmt} onChange={(e) => setTaxAmt(e.target.value)} />
                  </div>
                </div>
                <div>
                  <div className="kv-label" style={{ marginBottom: 4 }}>备注</div>
                  <input className="wos-input" style={{ width: "100%" }} placeholder="销项可含订单号自动提取" value={remark} onChange={(e) => setRemark(e.target.value)} />
                </div>
              </div>
              <div className="drawer-footer" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setShowCreate(false)}>
                  取消
                </button>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  保存入池
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

// ============================================================================
// 4. 费用归集与分摊 (/treasury/expenses)
// ============================================================================
export function OperatingExpensesPage({ onNotify }: TreasuryPageProps) {
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [businessLines, setBusinessLines] = useState<BusinessLineItem[]>([]);
  const [expenseAccounts, setExpenseAccounts] = useState<AccountItem[]>([]);
  const [expenses, setExpenses] = useState<OperatingExpenseDTO[]>([]);
  const [busy, setBusy] = useState(false);

  const [expDate, setExpDate] = useState(localTodayISO());
  const [accId, setAccId] = useState("");
  const [amt, setAmt] = useState("");
  const [desc, setDesc] = useState("");

  const [allocExp, setAllocExp] = useState<OperatingExpenseDTO | null>(null);
  const [targetBlId, setTargetBlId] = useState("");
  const [allocAmt, setAllocAmt] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [expSearch, setExpSearch] = useState("");
  const [expStatusFilter, setExpStatusFilter] = useState<string>("all");

  const filteredExpenses = useMemo(() => {
    const q = expSearch.trim().toLowerCase();
    return expenses.filter((ex) => {
      if (expStatusFilter !== "all" && ex.allocation_status !== expStatusFilter) return false;
      if (!q) return true;
      return `${ex.expense_no} ${ex.account_code ?? ""} ${ex.account_name ?? ""} ${ex.description}`.toLowerCase().includes(q);
    });
  }, [expenses, expSearch, expStatusFilter]);

  const expKpis = useMemo(
    () => ({
      total: formatCents(sumCents(filteredExpenses.map((e) => e.amount))),
      allocated: formatCents(sumCents(filteredExpenses.map((e) => e.allocated_amount))),
      remaining: formatCents(sumCents(filteredExpenses.map((e) => e.remaining_amount))),
    }),
    [filteredExpenses],
  );

  const loadAll = useCallback(async () => {
    try {
      const [ents, bls, accs, exps] = await Promise.all([
        l1Api.entities(),
        l1Api.businessLines(),
        l2Api.accounts("expense"),
        l3Api.expenses(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setBusinessLines(bls);
      setExpenseAccounts(accs);
      if (accs.length > 0) setAccId((prev) => prev || String(accs[0].id));
      setExpenses(exps);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载费用列表失败");
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !accId) return;
    setBusy(true);
    try {
      await l3Api.createExpense({
        entity_id: entityId,
        expense_date: expDate,
        account_id: Number(accId),
        currency_code: "CNY",
        amount: amt,
        description: desc,
      });
      onNotify("经营费用已入账并自动生成 L2 平衡凭证");
      setAmt("");
      setDesc("");
      setCreateOpen(false);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建费用失败");
    } finally {
      setBusy(false);
    }
  };

  const handleAllocate = async (e: FormEvent) => {
    e.preventDefault();
    if (!allocExp || !targetBlId) return;
    setBusy(true);
    try {
      await l3Api.allocateExpense(allocExp.id, {
        allocation_date: allocExp.expense_date,
        splits: [{ target_business_line_id: Number(targetBlId), allocated_amount: allocAmt, memo: "公共费用维度分摊" }],
      });
      onNotify("分摊成功：已生成 L2 维度重分类凭证（合并费用总额不变）");
      setAllocExp(null);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "分摊失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRecall = async (allocId: number, dateStr: string) => {
    setBusy(true);
    try {
      await l3Api.recallAllocation(allocId, { recall_date: dateStr, reason: "未关账期间分摊撤回重算" });
      onNotify("已撤回分摊并生成反向重分类凭证");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "撤回失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <WalletOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">经营费用管理</h1>
          </div>
        </div>
        <div className="wos-header-actions">
          <input
            className="wos-input"
            style={{ width: 175 }}
            placeholder="搜索单号 / 科目 / 摘要"
            value={expSearch}
            onChange={(e) => setExpSearch(e.target.value)}
          />
          <select className="wos-input" value={expStatusFilter} onChange={(e) => setExpStatusFilter(e.target.value)}>
            <option value="all">全部状态</option>
            <option value="unallocated">待分摊</option>
            <option value="partial">部分分摊</option>
            <option value="allocated">已分摊</option>
          </select>
          <button
            className="btn btn-export"
            disabled={filteredExpenses.length === 0}
            onClick={() => {
              downloadCsv(
                `经营费用台账-${localTodayISO()}.csv`,
                ["费用单号", "日期", "科目编码", "科目名称", "摘要", "币种", "总额", "已分摊", "剩余未分摊", "分摊状态", "分摊明细"],
                filteredExpenses.map((ex) => [
                  ex.expense_no,
                  ex.expense_date,
                  ex.account_code ?? "",
                  ex.account_name ?? "",
                  ex.description,
                  ex.currency_code,
                  ex.amount,
                  ex.allocated_amount,
                  ex.remaining_amount,
                  ex.allocation_status,
                  ex.allocations
                    .filter((a) => a.status === "active")
                    .map((a) => `${a.target_business_line_name ?? `项目#${a.target_project_id}`}:${a.allocated_amount}`)
                    .join(" ; "),
                ]),
              );
              onNotify(`已导出 ${filteredExpenses.length} 条经营费用 CSV`);
            }}
          >
            导出 CSV ({filteredExpenses.length})
          </button>
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 登记费用
          </button>
        </div>
      </div>

      <div className="kpi-grid-3" style={{ marginBottom: 14 }}>
        <div className="card kpi-card">
          <div className="kpi-top"><span>费用总额</span></div>
          <div className="kpi-value mono-num">¥ {expKpis.total}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>已分摊</span></div>
          <div className="kpi-value mono-num" style={{ color: "var(--wos-profit-text)" }}>¥ {expKpis.allocated}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>待分摊余额</span></div>
          <div className="kpi-value mono-num" style={{ color: "var(--wos-cost-text)" }}>¥ {expKpis.remaining}</div>
        </div>
      </div>

      <div className="card">
        <ConfigurableTable
          tableKey="treasury_operating_expenses"
          rows={filteredExpenses}
          rowKey={(ex) => ex.id}
          emptyText="暂无经营费用记录"
          columns={[
            { key: "expense_no", label: "费用单号", render: (ex) => <span className="mono">{ex.expense_no}</span> },
            { key: "expense_date", label: "日期", render: (ex) => <span className="mono">{ex.expense_date}</span> },
            { key: "account", label: "科目", render: (ex) => `${ex.account_code ?? ""} ${ex.account_name ?? ""}` },
            { key: "description", label: "摘要", render: (ex) => ex.description },
            { key: "amount", label: "总额", align: "right", render: (ex) => <span className="mono-num" style={{ fontWeight: 600 }}>{ex.amount}</span> },
            { key: "alloc_prog", label: "已分摊 / 剩余", align: "right", render: (ex) => <span className="mono-num">{ex.allocated_amount} / {ex.remaining_amount}</span> },
            {
              key: "allocations",
              label: "分摊明细",
              render: (ex) =>
                ex.allocations.length === 0 ? (
                  <span className="cell-sub" style={{ marginTop: 0 }}>未分摊</span>
                ) : (
                  ex.allocations.map((a) => (
                    <div key={a.id} style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
                      <StatusPill
                        cls={a.status === "active" ? "pill-success" : "pill-neutral"}
                        label={`${a.target_business_line_name ?? `项目#${a.target_project_id}`}: ${a.allocated_amount}`}
                      />
                      {a.status === "active" && (
                        <button className="btn btn-sm" disabled={busy} onClick={() => void handleRecall(a.id, a.allocation_date)}>
                          <RollbackOutlined /> 撤回
                        </button>
                      )}
                    </div>
                  ))
                ),
            },
            {
              key: "actions",
              label: "操作",
              align: "right",
              locked: true,
              render: (ex) =>
                ex.allocation_status !== "allocated" ? (
                  <button
                    className="btn btn-primary btn-sm"
                    onClick={() => {
                      setAllocExp(ex);
                      setAllocAmt(ex.remaining_amount);
                      setTargetBlId(businessLines[0] ? String(businessLines[0].id) : "");
                    }}
                  >
                    分摊
                  </button>
                ) : null,
            },
          ]}
        />
      </div>

      {allocExp && (
        <div className="cmd-backdrop" onClick={() => setAllocExp(null)}>
          <div className="cmd-modal" style={{ width: 460 }} onClick={(e) => e.stopPropagation()}>
            <div className="drawer-header">
              <div className="cell-primary" style={{ fontSize: 15 }}>
                分摊公共费用 · <span className="mono">{allocExp.expense_no}</span>
              </div>
              <button className="btn btn-sm" onClick={() => setAllocExp(null)}>
                关闭
              </button>
            </div>
            <form onSubmit={(e) => void handleAllocate(e)}>
              <div className="drawer-body" style={{ gap: 12 }}>
                <div>
                  <div className="kv-label" style={{ marginBottom: 4 }}>目标业务线</div>
                  <select className="wos-input" style={{ width: "100%" }} required value={targetBlId} onChange={(e) => setTargetBlId(e.target.value)}>
                    {businessLines.map((b) => (
                      <option key={b.id} value={b.id}>
                        {b.name} ({b.code})
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <div className="kv-label" style={{ marginBottom: 4 }}>本次分摊金额（剩余 {allocExp.remaining_amount}）</div>
                  <input className="wos-input" style={{ width: "100%" }} required value={allocAmt} onChange={(e) => setAllocAmt(e.target.value)} />
                </div>
              </div>
              <div className="drawer-footer" style={{ justifyContent: "flex-end" }}>
                <button type="button" className="btn" onClick={() => setAllocExp(null)}>
                  取消
                </button>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  确认分摊
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <Modal open={createOpen} title="登记经营费用" footer={null} onCancel={() => !busy && setCreateOpen(false)} width={560}>
        <form onSubmit={(e) => void handleCreate(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <input className="wos-input" type="date" required value={expDate} onChange={(e) => setExpDate(e.target.value)} />
          <select className="wos-input" required value={accId} onChange={(e) => setAccId(e.target.value)}>
            {expenseAccounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.code} {a.name}
              </option>
            ))}
          </select>
          <input className="wos-input" required placeholder="金额 (CNY)" value={amt} onChange={(e) => setAmt(e.target.value)} />
          <input className="wos-input" required placeholder="费用摘要（如 2026-01 仓库公共房租）" value={desc} onChange={(e) => setDesc(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={busy}><PlusOutlined /> 确认入账</button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

// ============================================================================
// 5. 个人垫付报销 (/treasury/advances) — 强内控「见票报销，无票禁建」
// ============================================================================
export function PersonalAdvancesPage({ currentUser, onNotify, onNavigate }: TreasuryPageProps) {
  const soloOwner = Boolean(currentUser.solo_owner_mode && currentUser.roles.includes("owner"));
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [availInvoices, setAvailInvoices] = useState<InvoiceDTO[]>([]);
  const [expenseAccounts, setExpenseAccounts] = useState<AccountItem[]>([]);
  const [openAps, setOpenAps] = useState<SubledgerItemDTO[]>([]);
  const [advances, setAdvances] = useState<PersonalAdvanceDTO[]>([]);
  const [busy, setBusy] = useState(false);

  const [employeeId, setEmployeeId] = useState("");
  const [claimDate, setClaimDate] = useState(localTodayISO());
  const [selectedInvId, setSelectedInvId] = useState("");
  const [claimMode, setClaimMode] = useState<"expense" | "ap_transfer">("expense");
  const [expAccId, setExpAccId] = useState("");
  const [targetApId, setTargetApId] = useState("");
  const [memo, setMemo] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [invoiceReloadTick, setInvoiceReloadTick] = useState(0);
  const [advSearch, setAdvSearch] = useState("");
  const [advStatusFilter, setAdvStatusFilter] = useState<string>("all");

  const filteredAdvances = useMemo(() => {
    const q = advSearch.trim().toLowerCase();
    return advances.filter((a) => {
      if (advStatusFilter !== "all" && a.status !== advStatusFilter) return false;
      if (!q) return true;
      return `${a.advance_no} ${a.employee_name ?? ""} ${a.memo} ${a.items.map((i) => i.invoice_no).join(" ")}`.toLowerCase().includes(q);
    });
  }, [advances, advSearch, advStatusFilter]);

  const advKpis = useMemo(
    () => ({
      total: formatCents(sumCents(filteredAdvances.map((a) => a.total_amount))),
      unpaid: formatCents(sumCents(filteredAdvances.filter((a) => a.status === "posted").map((a) => a.total_amount))),
      settled: formatCents(sumCents(filteredAdvances.filter((a) => a.status === "settled").map((a) => a.total_amount))),
    }),
    [filteredAdvances],
  );

  const loadAll = useCallback(async () => {
    try {
      const [ents, ptys, accs, aps, advs] = await Promise.all([
        l1Api.entities(),
        l1Api.parties(),
        l2Api.accounts("expense"),
        l2Api.subledgerItems({ entity_id: entityId, item_type: "ap" }),
        l3Api.personalAdvances(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setParties(ptys.filter(p => p.is_active && p.party_roles.includes("employee") && (p.entity_id == null || p.entity_id === entityId)));
      setExpenseAccounts(accs);
      if (accs.length > 0) setExpAccId((prev) => prev || String(accs[0].id));
      setOpenAps(aps.filter((a) => a.status === "open" || a.status === "partial"));
      setAdvances(advs);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载个人垫付台账失败");
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    let current = true;
    setSelectedInvId("");
    setTargetApId("");
    setAvailInvoices([]);
    if (employeeId && entityId) {
      l3Api.inputInvoices({ entity_id: entityId, employee_party_id: Number(employeeId),
        only_available_for_advance: true, limit: 1000 })
        .then(rows => { if (current) setAvailInvoices(rows); })
        .catch(error => { if (current) onNotify(error instanceof Error ? error.message : "加载可报销发票失败"); });
    }
    return () => { current = false; };
  }, [employeeId, entityId, invoiceReloadTick, onNotify]);

  const selectedInvoice = useMemo(
    () => availInvoices.find((i) => String(i.id) === selectedInvId) ?? null,
    [availInvoices, selectedInvId],
  );

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !employeeId || !selectedInvoice) {
      onNotify("强内控拦截：必须从进项发票池勾选已到位蓝字发票，严禁无票建单！");
      return;
    }
    setBusy(true);
    try {
      const res = await l3Api.createPersonalAdvance({
        entity_id: entityId,
        employee_party_id: Number(employeeId),
        claim_date: claimDate,
        currency_code: selectedInvoice.currency_code,
        memo,
        auto_approve: soloOwner,
        items: [
          {
            invoice_id: selectedInvoice.id,
            claim_mode: claimMode,
            expense_account_id: claimMode === "expense" && expAccId ? Number(expAccId) : null,
            target_ap_subledger_id: claimMode === "ap_transfer" && targetApId ? Number(targetApId) : null,
            amount: selectedInvoice.advance_amount ?? selectedInvoice.total_amount,
            business_line_id: selectedInvoice.business_line_id,
            project_id: selectedInvoice.project_id,
            memo: `报销发票 ${selectedInvoice.invoice_no}`,
          },
        ],
      });
      onNotify(
        res.advance.status === "posted"
          ? `已创建报销单 ${res.advance.advance_no} 并直接过账生成员工应付`
          : `已创建报销单 ${res.advance.advance_no} 并提交双人审批（${res.approval_request.request_no}）`,
      );
      setSelectedInvId("");
      setMemo("");
      setCreateOpen(false);
      setInvoiceReloadTick((t) => t + 1);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "提交报销失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <UserSwitchOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">个人垫付报销</h1>
            <StatusPill cls="pill-info" label={`可选蓝票 ${availInvoices.length}`} />
          </div>
        </div>
        <div className="wos-header-actions">
          <input
            className="wos-input"
            style={{ width: 170 }}
            placeholder="搜索单号 / 垫付人 / 票号"
            value={advSearch}
            onChange={(e) => setAdvSearch(e.target.value)}
          />
          <select className="wos-input" value={advStatusFilter} onChange={(e) => setAdvStatusFilter(e.target.value)}>
            <option value="all">全部状态</option>
            <option value="posted">待打款</option>
            <option value="settled">已结清</option>
            <option value="pending_approval">待确认</option>
            <option value="rejected">已驳回</option>
          </select>
          <button
            className="btn btn-export"
            disabled={filteredAdvances.length === 0}
            onClick={() => {
              downloadCsv(
                `个人垫付报销-${localTodayISO()}.csv`,
                ["报销单号", "日期", "垫付人", "币种", "报销总额", "状态", "绑定发票明细", "关联凭证", "员工应付子账", "事由说明"],
                filteredAdvances.map((adv) => [
                  adv.advance_no,
                  adv.claim_date,
                  adv.employee_name ?? `#${adv.employee_party_id}`,
                  adv.currency_code,
                  adv.total_amount,
                  ADVANCE_STATUS_LABELS[adv.status]?.label ?? adv.status,
                  adv.items
                    .map((it) => `${it.invoice_no}(${it.claim_mode === "ap_transfer" ? "债权转移" : it.expense_account_code ?? ""}:${it.amount})`)
                    .join(" ; "),
                  adv.journal_entry_id ? `JE#${adv.journal_entry_id}` : "",
                  adv.employee_subledger_item_id ? `SL#${adv.employee_subledger_item_id}` : "",
                  adv.memo,
                ]),
              );
              onNotify(`已导出 ${filteredAdvances.length} 条个人垫付报销 CSV`);
            }}
          >
            导出 CSV ({filteredAdvances.length})
          </button>
          {onNavigate && (
            <button className="btn" onClick={() => onNavigate("/ledger/approvals")}>
              <SafetyCertificateOutlined /> 审批队列
            </button>
          )}
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 新建报销单
          </button>
        </div>
      </div>

      <div className="kpi-grid-3" style={{ marginBottom: 14 }}>
        <div className="card kpi-card">
          <div className="kpi-top"><span>报销总额</span></div>
          <div className="kpi-value mono-num">¥ {advKpis.total}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>已过账待打款</span></div>
          <div className="kpi-value mono-num" style={{ color: "var(--wos-cost-text)" }}>¥ {advKpis.unpaid}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>已付款结清</span></div>
          <div className="kpi-value mono-num" style={{ color: "var(--wos-profit-text)" }}>¥ {advKpis.settled}</div>
        </div>
      </div>

      <div className="card">
        <ConfigurableTable
          tableKey="treasury_personal_advances"
          rows={filteredAdvances}
          rowKey={(adv) => adv.id}
          emptyText="暂无个人垫付报销单"
          columns={[
            { key: "advance_no", label: "报销单号", render: (adv) => <span className="mono">{adv.advance_no}</span> },
            { key: "claim_date", label: "日期", render: (adv) => <span className="mono">{adv.claim_date}</span> },
            { key: "employee", label: "垫付人", render: (adv) => adv.employee_name ?? `#${adv.employee_party_id}` },
            {
              key: "total_amount",
              label: "报销总额",
              align: "right",
              render: (adv) => <span className="mono-num" style={{ fontWeight: 600 }}>{adv.total_amount} {adv.currency_code}</span>,
            },
            {
              key: "items",
              label: "绑定进项发票明细",
              render: (adv) =>
                adv.items.map((it) => (
                  <div key={it.id} className="cell-sub" style={{ marginTop: 0 }}>
                    <span className="mono">{it.invoice_no}</span> · {it.claim_mode === "ap_transfer" ? "债权转移" : it.expense_account_code} ·{" "}
                    <strong>{it.amount}</strong>
                  </div>
                )),
            },
            {
              key: "status",
              label: "状态",
              render: (adv) => {
                const st = ADVANCE_STATUS_LABELS[adv.status] ?? { label: adv.status, cls: "pill-neutral" };
                return <><StatusPill cls={st.cls} label={st.label} />
                  {adv.status === "rejected" && <button className="btn btn-sm" onClick={() => {
                    const line = adv.items.length === 1 ? adv.items[0] : undefined;
                    setEntityId(adv.entity_id);
                    setEmployeeId(String(adv.employee_party_id));
                    setClaimDate(localTodayISO());
                    setSelectedInvId(line ? String(line.invoice_id) : "");
                    setClaimMode(line?.claim_mode ?? "expense");
                    setExpAccId(String(line?.expense_account_id ?? ""));
                    setTargetApId(String(line?.target_ap_subledger_id ?? ""));
                    setMemo(`重提 ${adv.advance_no} ${adv.memo}`);
                    setInvoiceReloadTick(v => v + 1);
                    setCreateOpen(true);
                    onNotify("原驳回记录保留。请重新核对发票、金额及科目后提交审批。");
                  }}>修改后重提</button>}</>;
              },
            },
            {
              key: "refs",
              label: "凭证 / 子账",
              render: (adv) => (
                <span className="mono">
                  {adv.journal_entry_id ? `JE#${adv.journal_entry_id}` : "—"}
                  {adv.employee_subledger_item_id ? ` / SL#${adv.employee_subledger_item_id}` : ""}
                </span>
              ),
            },
          ]}
        />
      </div>

      <Modal open={createOpen} title="新建个人报销单（见票报销 · 无票禁建）" footer={null} onCancel={() => !busy && setCreateOpen(false)} width={600}>
        <form onSubmit={(e) => void handleSubmit(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <select className="wos-input" required value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>
            <option value="">选择垫付员工</option>
            {parties.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({(p.party_roles || []).join("/") || "往来"})
              </option>
            ))}
          </select>
          <input className="wos-input" type="date" required value={claimDate} onChange={(e) => setClaimDate(e.target.value)} />
          <select className="wos-input" required value={selectedInvId} onChange={(e) => { setSelectedInvId(e.target.value); setTargetApId(""); }}>
            <option value="">必选：勾选进项蓝字发票 ({availInvoices.length}张可用)</option>
            {availInvoices.map((inv) => (
              <option key={inv.id} value={inv.id}>
                {inv.invoice_no} | {inv.counterparty_name} | 可报销 ¥{inv.advance_amount}
              </option>
            ))}
          </select>
          <select className="wos-input" value={claimMode} onChange={(e) => setClaimMode(e.target.value as "expense" | "ap_transfer")}>
            <option value="expense">费用报销（借费用 / 贷2241员工应付）</option>
            <option value="ap_transfer">债权转移（借2202供应商应付 / 贷2241员工应付）</option>
          </select>
          {claimMode === "expense" ? (
            <select className="wos-input" value={expAccId} onChange={(e) => setExpAccId(e.target.value)}>
              {expenseAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.code} {a.name}
                </option>
              ))}
            </select>
          ) : (
            <select className="wos-input" required value={targetApId} onChange={(e) => setTargetApId(e.target.value)}>
              <option value="">选择被代付的供应商应付子账...</option>
              {openAps.filter(ap => ap.party_id === selectedInvoice?.party_id).map((ap) => (
                <option key={ap.id} value={ap.id}>
                  {ap.item_no} | {ap.party_name} | 余 {ap.remaining_orig_amount}
                </option>
              ))}
            </select>
          )}
          <input className="wos-input" placeholder="报销事由说明" value={memo} onChange={(e) => setMemo(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={busy || !selectedInvId}>
              <PlusOutlined /> {soloOwner ? "确认入账" : "提交双人审批"}
            </button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

// ============================================================================
// 6. 未开票与税务对账 (/treasury/tax-recon) — 13% 未开票余额池 FIFO 滚存
// ============================================================================
export function TaxReconciliationPage({ onNotify, onNavigate }: TreasuryPageProps) {
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [evidences, setEvidences] = useState<EvidenceFileItem[]>([]);
  const [recons, setRecons] = useState<TaxReconPeriodDTO[]>([]);
  const [cohorts, setCohorts] = useState<TaxUnbilledCohortDTO[]>([]);
  const [busy, setBusy] = useState(false);

  const [periodYm, setPeriodYm] = useState("2026-01");
  const [taxRate, setTaxRate] = useState("0.130000");
  const [taxableSales, setTaxableSales] = useState("");
  const [evidenceId, setEvidenceId] = useState("");
  const [note, setNote] = useState("");
  const [createOpen, setCreateOpen] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [ents, evs, rcs, chs] = await Promise.all([
        l1Api.entities(),
        l1Api.evidenceFiles(),
        l3Api.taxReconciliations(entityId),
        l3Api.taxCohorts(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setEvidences(evs);
      setRecons(rcs);
      setCohorts(chs);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载税务对账数据失败");
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId) return;
    setBusy(true);
    try {
      await l3Api.createTaxReconciliation({
        entity_id: entityId,
        period_ym: periodYm,
        tax_rate: taxRate,
        taxable_sales_excl_tax: taxableSales,
        evidence_file_id: evidenceId ? Number(evidenceId) : null,
        note,
      });
      onNotify(`已生成 ${periodYm} 税务对账草稿（自动汇总当期销项蓝/红票未税额）`);
      setTaxableSales("");
      setNote("");
      setCreateOpen(false);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建对账草稿失败");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirm = async (rc: TaxReconPeriodDTO) => {
    const ev = rc.evidence_file_id || (evidenceId ? Number(evidenceId) : null);
    if (!ev) {
      onNotify("请先在上方表单中选择已归档的申报原件，再执行确认滚动");
      return;
    }
    setBusy(true);
    try {
      await l3Api.confirmTaxReconciliation(rc.id, { evidence_file_id: ev, note: "申报原件核对无误，执行 FIFO 滚存" });
      onNotify(`${rc.period_ym} 已确认并完成未开票池 FIFO 滚动与 L2 凭证过账`);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "确认滚动失败");
    } finally {
      setBusy(false);
    }
  };

  const totalOpenPool = useMemo(
    () => formatCents(sumCents(cohorts.map((c) => c.remaining_amount)), { grouped: false }),
    [cohorts],
  );

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ReconciliationOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">未开票与税务对账</h1>
          </div>
        </div>
        <div className="wos-header-actions">
          <button
            className="btn btn-export"
            disabled={recons.length === 0}
            onClick={() => {
              downloadCsv(
                `未开票与税务对账-${localTodayISO()}.csv`,
                ["申报期间", "税率", "应税未税销售", "蓝票未税", "红票未税", "净开票未税", "本期未开票调整", "本期未开票税额变动", "期末未开票余额池", "期末未开票税额", "状态", "关联凭证", "备注"],
                recons.map((r) => [
                  r.period_ym,
                  r.tax_rate,
                  r.taxable_sales_excl_tax,
                  r.blue_output_excl_tax,
                  r.red_output_excl_tax,
                  r.net_invoiced_excl_tax,
                  r.unbilled_adjustment,
                  r.unbilled_tax_adjustment,
                  r.closing_unbilled_pool,
                  r.closing_unbilled_tax,
                  r.status === "confirmed" ? "已确认滚存" : "草稿",
                  r.journal_entry_id ? `JE#${r.journal_entry_id}` : "",
                  r.note,
                ]),
              );
              onNotify(`已导出 ${recons.length} 期税务对账记录 CSV`);
            }}
          >
            导出 CSV ({recons.length})
          </button>
          {onNavigate && (
            <button className="btn" onClick={() => onNavigate(buildQuickInvoiceUrl({ source: "未开票与税务对账" }))}>
              快速开票
            </button>
          )}
          <button className="btn btn-primary" onClick={() => setCreateOpen(true)}>
            <PlusOutlined /> 新建申报期对账
          </button>
        </div>
      </div>

      <TaxSupplementPanel entityId={entityId} onNotify={onNotify} />
      <div className="kpi-grid-3">
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>当前未开票余额池总额</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--brand-primary)" }}>
            ¥ {totalOpenPool}
          </div>
          <div className="kpi-foot">按纳税主体 + 税率总池轧差</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>活跃 FIFO 批次数</span>
          </div>
          <div className="kpi-value">{cohorts.filter((c) => Number(c.remaining_amount) > 0).length}</div>
          <div className="kpi-foot">按最早所属期顺序冲减</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>已确认申报期间</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--emerald-text)" }}>
            {recons.filter((r) => r.status === "confirmed").length}
          </div>
          <div className="kpi-foot">已归档申报原件并过账 L2 凭证</div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">申报期对账与 FIFO 冲减记录</div>
        </div>
        <ConfigurableTable
          tableKey="treasury_tax_reconciliations"
          rows={recons}
          rowKey={(r) => r.id}
          emptyText="暂无税务对账期间"
          columns={[
            { key: "period_ym", label: "期间", render: (r) => <span className="mono">{r.period_ym}</span> },
            { key: "tax_rate", label: "税率", render: (r) => <span className="mono">{r.tax_rate}</span> },
            { key: "taxable_sales", label: "应税未税销售", align: "right", render: (r) => <span className="mono-num">{r.taxable_sales_excl_tax}</span> },
            {
              key: "net_invoiced",
              label: "蓝票 - 红票 = 净开票",
              align: "right",
              render: (r) => (
                <span className="mono-num">
                  {r.blue_output_excl_tax} - {r.red_output_excl_tax} = <strong>{r.net_invoiced_excl_tax}</strong>
                </span>
              ),
            },
            {
              key: "unbilled_adj",
              label: "本期未开票调整",
              align: "right",
              render: (r) => (
                <span className="mono-num" style={{ fontWeight: 600, color: Number(r.unbilled_adjustment) < 0 ? "var(--rose-text)" : "var(--emerald-text)" }}>
                  {r.unbilled_adjustment}
                </span>
              ),
            },
            { key: "tax_adjustment", label: "本期未开票税额变动", align: "right", render: (r) => <span className="mono-num">{r.unbilled_tax_adjustment}</span> },
            { key: "tax_balance", label: "期末未开票税额", align: "right", render: (r) => <span className="mono-num">{r.closing_unbilled_tax}</span> },
            { key: "closing_pool", label: "期末余额池", align: "right", render: (r) => <span className="mono-num">{r.closing_unbilled_pool}</span> },
            {
              key: "status",
              label: "状态 / FIFO 冲减",
              render: (r) => (
                <>
                  <StatusPill cls={r.status === "confirmed" ? "pill-success" : "pill-warning"} label={r.status === "confirmed" ? "已确认滚存" : "草稿"} />
                  {r.offsets.map((o) => (
                    <div key={o.id} className="cell-sub">
                      冲减 {o.cohort_source_period_ym} 批次: {o.offset_amount}
                    </div>
                  ))}
                </>
              ),
            },
            {
              key: "actions",
              label: "操作",
              align: "right",
              locked: true,
              render: (r) =>
                r.status === "draft" ? (
                  <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleConfirm(r)}>
                    <CheckCircleOutlined /> 确认滚存
                  </button>
                ) : (
                  <span className="mono" style={{ color: "var(--text-muted)" }}>
                    {r.journal_entry_id ? `JE#${r.journal_entry_id}` : "已确认"}
                  </span>
                ),
            },
          ]}
        />
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">未开票余额 FIFO 批次明细</div>
        </div>
        <ConfigurableTable
          tableKey="treasury_tax_cohorts"
          rows={cohorts}
          rowKey={(c) => c.id}
          emptyText="暂无 FIFO 未开票批次"
          columns={[
            { key: "id", label: "批次 ID", render: (c) => <span className="mono">#{c.id}</span> },
            { key: "source_period_ym", label: "来源期间", render: (c) => <span className="mono">{c.source_period_ym}</span> },
            { key: "tax_rate", label: "税率", render: (c) => <span className="mono">{c.tax_rate}</span> },
            { key: "original_amount", label: "原始入池金额", align: "right", render: (c) => <span className="mono-num">{c.original_amount}</span> },
            { key: "remaining_amount", label: "当前剩余可冲减余额", align: "right", render: (c) => <span className="mono-num" style={{ fontWeight: 600 }}>{c.remaining_amount}</span> },
            { key: "note", label: "备注", render: (c) => c.note || "—" },
          ]}
        />
      </div>

      <Modal open={createOpen} title="新建申报期税务对账（自动汇总当期销项发票）" footer={null} onCancel={() => !busy && setCreateOpen(false)} width={560}>
        <form onSubmit={(e) => void handleCreate(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <input className="wos-input" required pattern="\d{4}-(0[1-9]|1[0-2])" value={periodYm} onChange={(e) => setPeriodYm(e.target.value)} placeholder="申报期间 YYYY-MM" />
          <input className="wos-input" required value={taxRate} onChange={(e) => setTaxRate(e.target.value)} placeholder="税率如 0.130000" />
          <input className="wos-input" required value={taxableSales} onChange={(e) => setTaxableSales(e.target.value)} placeholder="当期应税未税销售额" />
          <select className="wos-input" value={evidenceId} onChange={(e) => setEvidenceId(e.target.value)}>
            <option value="">挂接申报表原件（确认必选）</option>
            {evidences.map((ev) => (
              <option key={ev.id} value={ev.id}>
                #{ev.id} {ev.original_filename}
              </option>
            ))}
          </select>
          <input className="wos-input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="备注" />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button>
            <button type="submit" className="btn btn-primary" disabled={busy}><PlusOutlined /> 生成对账</button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
