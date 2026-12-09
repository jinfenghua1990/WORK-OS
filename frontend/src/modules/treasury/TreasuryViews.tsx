import {
  BankOutlined,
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
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  l1Api,
  type BusinessLineItem,
  type EntityItem,
  type EvidenceFileItem,
  type PartyItem,
  type UserProfile,
} from "../../shared/api/l1";
import { l2Api, type AccountItem, type SubledgerItemDTO } from "../../shared/api/l2";
import {
  l3Api,
  type BankAccountDTO,
  type BankTransactionDTO,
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

const CLAIM_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  unclaimed: { label: "待认领", cls: "pill-warn" },
  pending_approval: { label: "审批中", cls: "pill-info" },
  claimed_subledger: { label: "已核销往来", cls: "pill-ok" },
  claimed_suspense: { label: "已挂暂估(1999)", cls: "pill-neutral" },
  ignored: { label: "已忽略", cls: "pill-neutral" },
};

const TAX_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  pending: { label: "待认证", cls: "pill-warn" },
  verified_deductible: { label: "已认证可抵扣", cls: "pill-ok" },
  non_deductible: { label: "不可抵扣/已转出", cls: "pill-danger" },
  void: { label: "已作废", cls: "pill-neutral" },
};

const ADVANCE_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  draft: { label: "草稿", cls: "pill-neutral" },
  pending_approval: { label: "待双人审批", cls: "pill-info" },
  posted: { label: "已过账(生成员工应付)", cls: "pill-ok" },
  settled: { label: "已付款结清", cls: "pill-ok" },
  rejected: { label: "已驳回(已释放发票)", cls: "pill-danger" },
};

// ============================================================================
// 1. 银行流水认领 (/treasury/bank)
// ============================================================================
export function BankTransactionsPage({ onNotify, onNavigate }: TreasuryPageProps) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [accounts, setAccounts] = useState<BankAccountDTO[]>([]);
  const [txs, setTxs] = useState<BankTransactionDTO[]>([]);
  const [subledgers, setSubledgers] = useState<SubledgerItemDTO[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [dirFilter, setDirFilter] = useState<string>("");
  const [busy, setBusy] = useState(false);

  // Claim modal state
  const [claimingTx, setClaimingTx] = useState<BankTransactionDTO | null>(null);
  const [claimMode, setClaimMode] = useState<"subledger" | "suspense">("subledger");
  const [subledgerId, setSubledgerId] = useState<string>("");
  const [claimNote, setClaimNote] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [ents, accts, rows, sls] = await Promise.all([
        l1Api.entities(),
        l3Api.bankAccounts(entityId),
        l3Api.bankTransactions({
          entity_id: entityId,
          claim_status: statusFilter || undefined,
          direction: dirFilter || undefined,
          limit: 300,
        }),
        l2Api.subledgerItems({ entity_id: entityId }),
      ]);
      setEntities(ents);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setAccounts(accts);
      setTxs(rows);
      setSubledgers(sls.filter((s) => s.status === "open" || s.status === "partial"));
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载银行流水失败");
    }
  }, [entityId, statusFilter, dirFilter, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleSync = async () => {
    setBusy(true);
    try {
      const r = await l3Api.syncFromImports(entityId);
      onNotify(
        `同步完成：扫描 ${r.batches_scanned} 批次，新增银行流水 ${r.bank_transactions_created} 条、发票 ${r.invoices_created} 张（红票自动关联 ${r.red_invoices_linked} 张）`,
      );
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "同步失败");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitClaim = async (e: FormEvent) => {
    e.preventDefault();
    if (!claimingTx) return;
    setBusy(true);
    try {
      const res = await l3Api.claimBankTx(claimingTx.id, {
        claim_mode: claimMode,
        subledger_item_id: claimMode === "subledger" && subledgerId ? Number(subledgerId) : null,
        note: claimNote,
      });
      if (res.status === "pending_approval") {
        onNotify(`已提交双人审批单 ${String(res.approval_request_no ?? "")}，请另一位复核人在「双人审批与关账」批准核销`);
      } else {
        onNotify(`已过账至暂挂科目 1999（凭证 ID #${String(res.journal_entry_id ?? "")}）`);
      }
      setClaimingTx(null);
      setSubledgerId("");
      setClaimNote("");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "认领失败");
    } finally {
      setBusy(false);
    }
  };

  const unclaimedCount = useMemo(() => txs.filter((t) => t.claim_status === "unclaimed").length, [txs]);
  const pendingCount = useMemo(() => txs.filter((t) => t.claim_status === "pending_approval").length, [txs]);

  const compatibleSubledgers = useMemo(() => {
    if (!claimingTx) return [];
    const allow = claimingTx.direction === "in" ? ["ar", "advance_in"] : ["ap", "employee_ap", "advance_out"];
    return subledgers.filter((s) => allow.includes(s.item_type) && s.currency_code === claimingTx.currency_code);
  }, [claimingTx, subledgers]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            <BankOutlined style={{ marginRight: 8, color: "var(--brand-primary)" }} />
            银行流水认领（L3 资金流）
          </h1>
          <div className="page-subtitle">
            三流分离铁律：银行流水认领仅可核销应收/应付子账（需双人审批）或暂挂 1999 待分类科目，严禁直接确认收入或费用；原始六列字段库级只读。
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-primary" disabled={busy} onClick={() => void handleSync()}>
            <CloudSyncOutlined /> 从已确认导入批次同步
          </button>
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">公户银行账户</div>
          <div className="kpi-value mono">{accounts.length}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">已入池流水（当前筛选）</div>
          <div className="kpi-value mono">{txs.length}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">待认领流水</div>
          <div className="kpi-value mono" style={{ color: unclaimedCount > 0 ? "#d97706" : "#059669" }}>
            {unclaimedCount}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">核销双人审批中</div>
          <div className="kpi-value mono" style={{ color: "#2563eb" }}>
            {pendingCount}
          </div>
        </div>
      </div>

      <div className="card">
        <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center", marginBottom: 12 }}>
          <select className="input" style={{ width: 220 }} value={entityId ?? ""} onChange={(e) => setEntityId(Number(e.target.value))}>
            {entities.map((en) => (
              <option key={en.id} value={en.id}>
                {en.name}
              </option>
            ))}
          </select>
          <select className="input" style={{ width: 150 }} value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            <option value="">全部认领状态</option>
            <option value="unclaimed">待认领</option>
            <option value="pending_approval">审批中</option>
            <option value="claimed_subledger">已核销往来</option>
            <option value="claimed_suspense">已挂暂估(1999)</option>
          </select>
          <select className="input" style={{ width: 120 }} value={dirFilter} onChange={(e) => setDirFilter(e.target.value)}>
            <option value="">全部方向</option>
            <option value="in">收入 (+)</option>
            <option value="out">支出 (-)</option>
          </select>
          {onNavigate && (
            <button className="btn" style={{ marginLeft: "auto" }} onClick={() => onNavigate("/ledger/approvals")}>
              前往双人审批队列 →
            </button>
          )}
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>交易日期</th>
                <th>账户</th>
                <th>流水号(只读)</th>
                <th>方向</th>
                <th style={{ textAlign: "right" }}>金额</th>
                <th>原始摘要(不可变)</th>
                <th>认领状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {txs.map((tx) => {
                const st = CLAIM_STATUS_LABELS[tx.claim_status] ?? { label: tx.claim_status, cls: "pill-neutral" };
                return (
                  <tr key={tx.id}>
                    <td className="mono">{tx.tx_date}</td>
                    <td>{tx.bank_account_code ?? tx.raw_account_ref}</td>
                    <td className="mono" style={{ fontSize: 12 }}>{tx.source_key}</td>
                    <td>
                      <span className={`pill ${tx.direction === "in" ? "pill-ok" : "pill-danger"}`}>
                        {tx.direction === "in" ? "收入" : "支出"}
                      </span>
                    </td>
                    <td className="mono" style={{ textAlign: "right", fontWeight: 600 }}>
                      {tx.direction === "in" ? "+" : "-"}
                      {tx.amount} {tx.currency_code}
                    </td>
                    <td style={{ maxWidth: 280, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={tx.raw_summary}>
                      {tx.raw_summary || "-"}
                    </td>
                    <td>
                      <span className={`pill ${st.cls}`}>{st.label}</span>
                    </td>
                    <td>
                      {tx.claim_status === "unclaimed" ? (
                        <button
                          className="btn btn-primary"
                          style={{ padding: "3px 10px", fontSize: 12 }}
                          onClick={() => {
                            setClaimingTx(tx);
                            setClaimMode("subledger");
                            setSubledgerId("");
                            setClaimNote("");
                          }}
                        >
                          认领
                        </button>
                      ) : (
                        <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {tx.journal_entry_id ? `JE#${tx.journal_entry_id}` : "审批中"}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
              {txs.length === 0 && (
                <tr>
                  <td colSpan={8} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                    暂无银行流水。点击右上角「从已确认导入批次同步」将已入库的真实银行流水物化至本池。
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {claimingTx && (
        <div className="cmd-backdrop" onClick={() => setClaimingTx(null)}>
          <div className="card" style={{ width: 520, maxWidth: "92vw" }} onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>认领银行流水 · {claimingTx.source_key}</h3>
            <p style={{ fontSize: 13, color: "var(--text-muted)" }}>
              {claimingTx.tx_date} · {claimingTx.direction === "in" ? "收入" : "支出"} {claimingTx.amount} {claimingTx.currency_code} · {claimingTx.raw_summary}
            </p>
            <form onSubmit={(e) => void handleSubmitClaim(e)} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
              <label style={{ fontSize: 13, fontWeight: 600 }}>认领方式（严禁直接确认收入/费用）</label>
              <select className="input" value={claimMode} onChange={(e) => setClaimMode(e.target.value as "subledger" | "suspense")}>
                <option value="subledger">核销应收/应付子账（提交双人审批）</option>
                <option value="suspense">暂挂 1999 待分类资金往来科目</option>
              </select>

              {claimMode === "subledger" && (
                <>
                  <label style={{ fontSize: 13, fontWeight: 600 }}>选择待核销往来子账</label>
                  <select className="input" required value={subledgerId} onChange={(e) => setSubledgerId(e.target.value)}>
                    <option value="">请选择匹配的未结清往来项...</option>
                    {compatibleSubledgers.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.item_no} | {s.party_name} | 余 {s.remaining_orig_amount} {s.currency_code}
                      </option>
                    ))}
                  </select>
                </>
              )}

              <label style={{ fontSize: 13, fontWeight: 600 }}>认领备注</label>
              <input className="input" value={claimNote} onChange={(e) => setClaimNote(e.target.value)} placeholder="填写核销说明或暂挂原因" />

              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 8 }}>
                <button type="button" className="btn" onClick={() => setClaimingTx(null)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={busy}>确认提交</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

// ============================================================================
// 2 & 3. 进项发票池 (/treasury/invoices-in) & 销项开票台账 (/treasury/invoices-out)
// ============================================================================
function InvoicePoolBase({
  direction,
  onNotify,
}: {
  direction: "input" | "output";
  onNotify: (msg: string) => void;
}) {
  const isInput = direction === "input";
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [invoices, setInvoices] = useState<InvoiceDTO[]>([]);
  const [busy, setBusy] = useState(false);
  const [showCreate, setShowCreate] = useState(false);

  // Create form state
  const [invoiceNo, setInvoiceNo] = useState("");
  const [issueDate, setIssueDate] = useState(new Date().toISOString().slice(0, 10));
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
        isInput ? l3Api.inputInvoices({ entity_id: entityId, limit: 300 }) : l3Api.outputInvoices({ entity_id: entityId, limit: 300 }),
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
        event_date: new Date().toISOString().slice(0, 10),
        tax_period_ym: inv.period_ym,
        note: `申请变更税务状态 -> ${toStatus}`,
      });
      onNotify(`已提交双人审批单 ${req.request_no}（发票 ${inv.invoice_no}），请另一位复核人批准`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "提交认证变更失败");
    } finally {
      setBusy(false);
    }
  };

  const blueCount = useMemo(() => invoices.filter((i) => !i.is_red).length, [invoices]);
  const redCount = useMemo(() => invoices.filter((i) => i.is_red).length, [invoices]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            {isInput ? (
              <FileDoneOutlined style={{ marginRight: 8, color: "var(--brand-primary)" }} />
            ) : (
              <FileTextOutlined style={{ marginRight: 8, color: "var(--brand-primary)" }} />
            )}
            {isInput ? "进项发票池（取得发票强隔离）" : "销项开票台账（开具发票强隔离）"}
          </h1>
          <div className="page-subtitle">
            {isInput
              ? "进销项严格物理与接口隔离：支持一票多税率、红票防超额红冲、认证变更双人审批与个人垫付报销防重复绑定。"
              : "销项台账与进项严格隔离：支持从备注自动提取可选订单号(source_order_refs)、红冲关联追踪，驱动一般纳税人未开票池核算。"}
          </div>
        </div>
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-primary" onClick={() => setShowCreate(true)}>
            <PlusOutlined /> 手工登记{isInput ? "进项" : "销项"}票
          </button>
          <button className="btn" disabled={busy} onClick={() => void handleSync()}>
            <CloudSyncOutlined /> 同步导入批次
          </button>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">已入池总票数</div>
          <div className="kpi-value mono">{invoices.length}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">蓝字正数发票</div>
          <div className="kpi-value mono" style={{ color: "#2563eb" }}>{blueCount}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">红字冲销发票</div>
          <div className="kpi-value mono" style={{ color: "#dc2626" }}>{redCount}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">{isInput ? "已被垫付报销绑定" : "含提取订单号票据"}</div>
          <div className="kpi-value mono">
            {isInput ? invoices.filter((i) => i.bound_to_advance).length : invoices.filter((i) => i.source_order_refs.length > 0).length}
          </div>
        </div>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>开票日期</th>
                <th>发票号码</th>
                <th>蓝/红</th>
                <th>往来单位</th>
                <th style={{ textAlign: "right" }}>不含税金额</th>
                <th style={{ textAlign: "right" }}>税额</th>
                <th style={{ textAlign: "right" }}>价税合计</th>
                <th>税务状态</th>
                <th>{isInput ? "报销绑定 / 认证" : "关联原蓝票 / 订单号"}</th>
              </tr>
            </thead>
            <tbody>
              {invoices.map((inv) => {
                const ts = TAX_STATUS_LABELS[inv.tax_status] ?? { label: inv.tax_status, cls: "pill-neutral" };
                return (
                  <tr key={inv.id}>
                    <td className="mono">{inv.issue_date}</td>
                    <td className="mono" style={{ fontSize: 12 }}>{inv.invoice_no}</td>
                    <td>
                      <span className={`pill ${inv.is_red ? "pill-danger" : "pill-info"}`}>
                        {inv.is_red ? "红票" : "蓝票"}
                      </span>
                    </td>
                    <td style={{ maxWidth: 200, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {inv.counterparty_name || "-"}
                    </td>
                    <td className="mono" style={{ textAlign: "right" }}>{inv.amount_excl_tax}</td>
                    <td className="mono" style={{ textAlign: "right" }}>{inv.tax_amount}</td>
                    <td className="mono" style={{ textAlign: "right", fontWeight: 600 }}>{inv.total_amount}</td>
                    <td>
                      <span className={`pill ${ts.cls}`}>{ts.label}</span>
                    </td>
                    <td>
                      {isInput ? (
                        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                          {inv.bound_to_advance && <span className="pill pill-ok">已报销绑定</span>}
                          {inv.tax_status === "pending" && !inv.is_red && (
                            <button
                              className="btn"
                              style={{ padding: "2px 8px", fontSize: 11.5 }}
                              disabled={busy}
                              onClick={() => void handleSubmitTaxCert(inv, "verified_deductible")}
                            >
                              申请认证抵扣
                            </button>
                          )}
                          {inv.tax_status === "verified_deductible" && (
                            <button
                              className="btn"
                              style={{ padding: "2px 8px", fontSize: 11.5 }}
                              disabled={busy}
                              onClick={() => void handleSubmitTaxCert(inv, "non_deductible")}
                            >
                              进项转出
                            </button>
                          )}
                        </div>
                      ) : (
                        <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                          {inv.original_invoice_no ? `冲:${inv.original_invoice_no}` : ""}
                          {inv.source_order_refs.length > 0 ? ` 订单:${inv.source_order_refs.join(",")}` : ""}
                          {!inv.original_invoice_no && inv.source_order_refs.length === 0 ? "-" : ""}
                        </div>
                      )}
                    </td>
                  </tr>
                );
              })}
              {invoices.length === 0 && (
                <tr>
                  <td colSpan={9} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                    暂无{isInput ? "进项" : "销项"}发票。点击「同步导入批次」导入真实发票数据。
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {showCreate && (
        <div className="cmd-backdrop" onClick={() => setShowCreate(false)}>
          <div className="card" style={{ width: 520, maxWidth: "92vw" }} onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>登记{isInput ? "进项" : "销项"}发票</h3>
            <form onSubmit={(e) => void handleCreate(e)} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <input className="input" required placeholder="发票号码" value={invoiceNo} onChange={(e) => setInvoiceNo(e.target.value)} />
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
                <input className="input" type="date" required value={issueDate} onChange={(e) => setIssueDate(e.target.value)} />
                <input className="input" required placeholder="往来单位名称" value={counterparty} onChange={(e) => setCounterparty(e.target.value)} />
              </div>
              <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                <input type="checkbox" checked={isRed} onChange={(e) => setIsRed(e.target.checked)} />
                红字冲销发票（金额填负数）
              </label>
              {isRed && (
                <select className="input" value={origId} onChange={(e) => setOrigId(e.target.value)}>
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
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 8 }}>
                <input className="input" required placeholder="税率 如 0.130000" value={taxRate} onChange={(e) => setTaxRate(e.target.value)} />
                <input className="input" required placeholder="不含税金额" value={exclAmt} onChange={(e) => setExclAmt(e.target.value)} />
                <input className="input" required placeholder="税额" value={taxAmt} onChange={(e) => setTaxAmt(e.target.value)} />
              </div>
              <input className="input" placeholder="备注（销项可含订单号自动提取）" value={remark} onChange={(e) => setRemark(e.target.value)} />
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 8 }}>
                <button type="button" className="btn" onClick={() => setShowCreate(false)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={busy}>保存入池</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

export function InputInvoicesPage({ onNotify }: TreasuryPageProps) {
  return <InvoicePoolBase direction="input" onNotify={onNotify} />;
}

export function OutputInvoicesPage({ onNotify }: TreasuryPageProps) {
  return <InvoicePoolBase direction="output" onNotify={onNotify} />;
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

  // New expense form
  const [expDate, setExpDate] = useState(new Date().toISOString().slice(0, 10));
  const [accId, setAccId] = useState("");
  const [amt, setAmt] = useState("");
  const [desc, setDesc] = useState("");

  // Allocate modal
  const [allocExp, setAllocExp] = useState<OperatingExpenseDTO | null>(null);
  const [targetBlId, setTargetBlId] = useState("");
  const [allocAmt, setAllocAmt] = useState("");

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
      if (!accId && accs.length > 0) setAccId(String(accs[0].id));
      setExpenses(exps);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载费用列表失败");
    }
  }, [entityId, accId, onNotify]);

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
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            <WalletOutlined style={{ marginRight: 8, color: "var(--brand-primary)" }} />
            经营费用归集与分摊
          </h1>
          <div className="page-subtitle">
            公共房租、物流、推广费在未关账期间按业务线/项目分批分摊或撤回，调用 L2 生成维度重分类凭证，公司合并费用总额严格守恒。
          </div>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0, fontSize: 14 }}>登记经营费用</h3>
        <form onSubmit={(e) => void handleCreate(e)} style={{ display: "grid", gridTemplateColumns: "150px 220px 140px 1fr auto", gap: 8 }}>
          <input className="input" type="date" required value={expDate} onChange={(e) => setExpDate(e.target.value)} />
          <select className="input" required value={accId} onChange={(e) => setAccId(e.target.value)}>
            {expenseAccounts.map((a) => (
              <option key={a.id} value={a.id}>
                {a.code} {a.name}
              </option>
            ))}
          </select>
          <input className="input" required placeholder="金额 (CNY)" value={amt} onChange={(e) => setAmt(e.target.value)} />
          <input className="input" required placeholder="费用摘要（如 2026-01 仓库公共房租）" value={desc} onChange={(e) => setDesc(e.target.value)} />
          <button type="submit" className="btn btn-primary" disabled={busy}>
            <PlusOutlined /> 入账
          </button>
        </form>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>费用单号</th>
                <th>日期</th>
                <th>科目</th>
                <th>摘要</th>
                <th style={{ textAlign: "right" }}>总额</th>
                <th style={{ textAlign: "right" }}>已分摊 / 剩余</th>
                <th>分摊明细</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {expenses.map((ex) => (
                <tr key={ex.id}>
                  <td className="mono">{ex.expense_no}</td>
                  <td className="mono">{ex.expense_date}</td>
                  <td>{ex.account_code} {ex.account_name}</td>
                  <td>{ex.description}</td>
                  <td className="mono" style={{ textAlign: "right", fontWeight: 600 }}>{ex.amount}</td>
                  <td className="mono" style={{ textAlign: "right" }}>{ex.allocated_amount} / {ex.remaining_amount}</td>
                  <td>
                    {ex.allocations.map((a) => (
                      <div key={a.id} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12, marginBottom: 4 }}>
                        <span className={`pill ${a.status === "active" ? "pill-ok" : "pill-neutral"}`}>
                          {a.target_business_line_name ?? `项目#${a.target_project_id}`}: {a.allocated_amount}
                        </span>
                        {a.status === "active" && (
                          <button
                            className="btn"
                            style={{ padding: "1px 6px", fontSize: 11 }}
                            disabled={busy}
                            onClick={() => void handleRecall(a.id, a.allocation_date)}
                          >
                            <RollbackOutlined /> 撤回
                          </button>
                        )}
                      </div>
                    ))}
                  </td>
                  <td>
                    {ex.allocation_status !== "allocated" && (
                      <button
                        className="btn btn-primary"
                        style={{ padding: "3px 10px", fontSize: 12 }}
                        onClick={() => {
                          setAllocExp(ex);
                          setAllocAmt(ex.remaining_amount);
                          setTargetBlId(businessLines[0] ? String(businessLines[0].id) : "");
                        }}
                      >
                        分摊
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {expenses.length === 0 && (
                <tr>
                  <td colSpan={8} style={{ textAlign: "center", padding: 24, color: "var(--text-muted)" }}>
                    暂无经营费用记录
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {allocExp && (
        <div className="cmd-backdrop" onClick={() => setAllocExp(null)}>
          <div className="card" style={{ width: 460 }} onClick={(e) => e.stopPropagation()}>
            <h3 style={{ marginTop: 0 }}>分摊公共费用 · {allocExp.expense_no}</h3>
            <form onSubmit={(e) => void handleAllocate(e)} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
              <label style={{ fontSize: 13, fontWeight: 600 }}>目标业务线</label>
              <select className="input" required value={targetBlId} onChange={(e) => setTargetBlId(e.target.value)}>
                {businessLines.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.code})
                  </option>
                ))}
              </select>
              <label style={{ fontSize: 13, fontWeight: 600 }}>本次分摊金额（剩余 {allocExp.remaining_amount}）</label>
              <input className="input" required value={allocAmt} onChange={(e) => setAllocAmt(e.target.value)} />
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 8 }}>
                <button type="button" className="btn" onClick={() => setAllocExp(null)}>取消</button>
                <button type="submit" className="btn btn-primary" disabled={busy}>确认分摊</button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}

// ============================================================================
// 5. 个人垫付报销 (/treasury/advances) — 强内控「见票报销，无票禁建」
// ============================================================================
export function PersonalAdvancesPage({ onNotify, onNavigate }: TreasuryPageProps) {
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [availInvoices, setAvailInvoices] = useState<InvoiceDTO[]>([]);
  const [expenseAccounts, setExpenseAccounts] = useState<AccountItem[]>([]);
  const [openAps, setOpenAps] = useState<SubledgerItemDTO[]>([]);
  const [advances, setAdvances] = useState<PersonalAdvanceDTO[]>([]);
  const [busy, setBusy] = useState(false);

  // Create form
  const [employeeId, setEmployeeId] = useState("");
  const [claimDate, setClaimDate] = useState(new Date().toISOString().slice(0, 10));
  const [selectedInvId, setSelectedInvId] = useState("");
  const [claimMode, setClaimMode] = useState<"expense" | "ap_transfer">("expense");
  const [expAccId, setExpAccId] = useState("");
  const [targetApId, setTargetApId] = useState("");
  const [memo, setMemo] = useState("");

  const loadAll = useCallback(async () => {
    try {
      const [ents, ptys, invs, accs, aps, advs] = await Promise.all([
        l1Api.entities(),
        l1Api.parties(),
        l3Api.inputInvoices({ entity_id: entityId, only_available_for_advance: true, limit: 200 }),
        l2Api.accounts("expense"),
        l2Api.subledgerItems({ entity_id: entityId, item_type: "ap" }),
        l3Api.personalAdvances(entityId),
      ]);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setParties(ptys);
      setAvailInvoices(invs);
      setExpenseAccounts(accs);
      if (!expAccId && accs.length > 0) setExpAccId(String(accs[0].id));
      setOpenAps(aps.filter((a) => a.status === "open" || a.status === "partial"));
      setAdvances(advs);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载个人垫付台账失败");
    }
  }, [entityId, expAccId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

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
        items: [
          {
            invoice_id: selectedInvoice.id,
            claim_mode: claimMode,
            expense_account_id: claimMode === "expense" && expAccId ? Number(expAccId) : null,
            target_ap_subledger_id: claimMode === "ap_transfer" && targetApId ? Number(targetApId) : null,
            amount: selectedInvoice.total_amount,
            memo: `报销发票 ${selectedInvoice.invoice_no}`,
          },
        ],
      });
      onNotify(`已创建报销单 ${res.advance.advance_no} 并提交双人审批（${res.approval_request.request_no}）`);
      setSelectedInvId("");
      setMemo("");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "提交报销失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            <UserSwitchOutlined style={{ marginRight: 8, color: "var(--brand-primary)" }} />
            个人垫付报销（见票报销 · 无票禁建）
          </h1>
          <div className="page-subtitle">
            强内控红线：个人垫付严禁混入公户银行流水池；每条明细必须勾选进项发票池内未绑定的合规蓝字发票，支持费用报销与供应商应付债权转移，并强制双人审批过账。
          </div>
        </div>
        {onNavigate && (
          <button className="btn" onClick={() => onNavigate("/ledger/approvals")}>
            <SafetyCertificateOutlined /> 前往审批队列
          </button>
        )}
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0, fontSize: 14 }}>勾选进项发票新建个人报销单（无可用发票不可提交）</h3>
        <form onSubmit={(e) => void handleSubmit(e)} style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 10 }}>
          <select className="input" required value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>
            <option value="">选择垫付员工/往来主体...</option>
            {parties.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} ({(p.party_roles || []).join("/") || "往来"})
              </option>
            ))}
          </select>
          <input className="input" type="date" required value={claimDate} onChange={(e) => setClaimDate(e.target.value)} />
          <select className="input" required value={selectedInvId} onChange={(e) => setSelectedInvId(e.target.value)}>
            <option value="">必选：勾选进项蓝字发票 ({availInvoices.length}张可用)</option>
            {availInvoices.map((inv) => (
              <option key={inv.id} value={inv.id}>
                {inv.invoice_no} | {inv.counterparty_name} | {inv.total_amount}
              </option>
            ))}
          </select>
          <select className="input" value={claimMode} onChange={(e) => setClaimMode(e.target.value as "expense" | "ap_transfer")}>
            <option value="expense">费用报销（借费用 / 贷2241员工应付）</option>
            <option value="ap_transfer">债权转移（借2202供应商应付 / 贷2241员工应付）</option>
          </select>
          {claimMode === "expense" ? (
            <select className="input" value={expAccId} onChange={(e) => setExpAccId(e.target.value)}>
              {expenseAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.code} {a.name}
                </option>
              ))}
            </select>
          ) : (
            <select className="input" required value={targetApId} onChange={(e) => setTargetApId(e.target.value)}>
              <option value="">选择被代付的供应商应付子账...</option>
              {openAps.map((ap) => (
                <option key={ap.id} value={ap.id}>
                  {ap.item_no} | {ap.party_name} | 余 {ap.remaining_orig_amount}
                </option>
              ))}
            </select>
          )}
          <input className="input" placeholder="报销事由说明" value={memo} onChange={(e) => setMemo(e.target.value)} />
          <button type="submit" className="btn btn-primary" disabled={busy || !selectedInvId}>
            <PlusOutlined /> 提交双人审批
          </button>
        </form>
      </div>

      <div className="card">
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>报销单号</th>
                <th>日期</th>
                <th>垫付人</th>
                <th style={{ textAlign: "right" }}>报销总额</th>
                <th>绑定进项发票明细</th>
                <th>状态</th>
                <th>凭证 / 子账</th>
              </tr>
            </thead>
            <tbody>
              {advances.map((adv) => {
                const st = ADVANCE_STATUS_LABELS[adv.status] ?? { label: adv.status, cls: "pill-neutral" };
                return (
                  <tr key={adv.id}>
                    <td className="mono">{adv.advance_no}</td>
                    <td className="mono">{adv.claim_date}</td>
                    <td>{adv.employee_name ?? `#${adv.employee_party_id}`}</td>
                    <td className="mono" style={{ textAlign: "right", fontWeight: 600 }}>
                      {adv.total_amount} {adv.currency_code}
                    </td>
                    <td>
                      {adv.items.map((it) => (
                        <div key={it.id} style={{ fontSize: 12 }}>
                          <span className="mono">{it.invoice_no}</span> · {it.claim_mode === "ap_transfer" ? "债权转移" : it.expense_account_code} ·{" "}
                          <strong>{it.amount}</strong>
                        </div>
                      ))}
                    </td>
                    <td>
                      <span className={`pill ${st.cls}`}>{st.label}</span>
                    </td>
                    <td className="mono" style={{ fontSize: 12 }}>
                      {adv.journal_entry_id ? `JE#${adv.journal_entry_id}` : "-"}
                      {adv.employee_subledger_item_id ? ` / SL#${adv.employee_subledger_item_id}` : ""}
                    </td>
                  </tr>
                );
              })}
              {advances.length === 0 && (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", padding: 24, color: "var(--text-muted)" }}>
                    暂无个人垫付报销单
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// 6. 未开票与税务对账 (/treasury/tax-recon) — 13% 未开票余额池 FIFO 滚存
// ============================================================================
export function TaxReconciliationPage({ onNotify }: TreasuryPageProps) {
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
    () => cohorts.reduce((acc, c) => acc + Number(c.remaining_amount || 0), 0).toFixed(2),
    [cohorts],
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="page-header">
        <div>
          <h1 className="page-title">
            <ReconciliationOutlined style={{ marginRight: 8, color: "var(--brand-primary)" }} />
            未开票与税务对账（一般纳税人 13% FIFO 滚存池）
          </h1>
          <div className="page-subtitle">
            公式：当期未开票调整 = 当期应税未税销售额 - (当期蓝字未税额 - 当期红字未税额)。正数入池，负数按最早批次 FIFO 冲减，超额冲减硬阻断。
          </div>
        </div>
      </div>

      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label">当前未开票余额池总额</div>
          <div className="kpi-value mono" style={{ color: "#2563eb" }}>¥ {totalOpenPool}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">活跃 FIFO 批次数</div>
          <div className="kpi-value mono">{cohorts.filter((c) => Number(c.remaining_amount) > 0).length}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">已确认申报期间</div>
          <div className="kpi-value mono" style={{ color: "#059669" }}>
            {recons.filter((r) => r.status === "confirmed").length}
          </div>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0, fontSize: 14 }}>新建申报期税务对账（自动按主体+税率汇总当期销项发票）</h3>
        <form onSubmit={(e) => void handleCreate(e)} style={{ display: "grid", gridTemplateColumns: "130px 130px 180px 240px 1fr auto", gap: 8 }}>
          <input className="input" required pattern="\d{4}-(0[1-9]|1[0-2])" value={periodYm} onChange={(e) => setPeriodYm(e.target.value)} placeholder="YYYY-MM" />
          <input className="input" required value={taxRate} onChange={(e) => setTaxRate(e.target.value)} placeholder="0.130000" />
          <input className="input" required value={taxableSales} onChange={(e) => setTaxableSales(e.target.value)} placeholder="当期应税未税销售额" />
          <select className="input" value={evidenceId} onChange={(e) => setEvidenceId(e.target.value)}>
            <option value="">挂接申报表原件（确认必选）</option>
            {evidences.map((ev) => (
              <option key={ev.id} value={ev.id}>
                #{ev.id} {ev.original_filename}
              </option>
            ))}
          </select>
          <input className="input" value={note} onChange={(e) => setNote(e.target.value)} placeholder="备注" />
          <button type="submit" className="btn btn-primary" disabled={busy}>
            <PlusOutlined /> 生成对账
          </button>
        </form>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0, fontSize: 14 }}>申报期对账与 FIFO 冲减记录</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>期间</th>
                <th>税率</th>
                <th style={{ textAlign: "right" }}>应税未税销售</th>
                <th style={{ textAlign: "right" }}>蓝票 / 红票 / 净开票</th>
                <th style={{ textAlign: "right" }}>本期未开票调整</th>
                <th style={{ textAlign: "right" }}>期末余额池</th>
                <th>状态 / FIFO 冲减</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {recons.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.period_ym}</td>
                  <td className="mono">{r.tax_rate}</td>
                  <td className="mono" style={{ textAlign: "right" }}>{r.taxable_sales_excl_tax}</td>
                  <td className="mono" style={{ textAlign: "right", fontSize: 12 }}>
                    {r.blue_output_excl_tax} - {r.red_output_excl_tax} = <strong>{r.net_invoiced_excl_tax}</strong>
                  </td>
                  <td className="mono" style={{ textAlign: "right", fontWeight: 600, color: Number(r.unbilled_adjustment) < 0 ? "#dc2626" : "#059669" }}>
                    {r.unbilled_adjustment}
                  </td>
                  <td className="mono" style={{ textAlign: "right" }}>{r.closing_unbilled_pool}</td>
                  <td>
                    <span className={`pill ${r.status === "confirmed" ? "pill-ok" : "pill-warn"}`}>
                      {r.status === "confirmed" ? "已确认滚存" : "草稿"}
                    </span>
                    {r.offsets.map((o) => (
                      <div key={o.id} style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                        冲减 {o.cohort_source_period_ym} 批次: {o.offset_amount}
                      </div>
                    ))}
                  </td>
                  <td>
                    {r.status === "draft" ? (
                      <button className="btn btn-primary" style={{ padding: "3px 10px", fontSize: 12 }} disabled={busy} onClick={() => void handleConfirm(r)}>
                        <CheckCircleOutlined /> 确认滚存
                      </button>
                    ) : (
                      <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                        {r.journal_entry_id ? `JE#${r.journal_entry_id}` : "已确认"}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
              {recons.length === 0 && (
                <tr>
                  <td colSpan={8} style={{ textAlign: "center", padding: 24, color: "var(--text-muted)" }}>
                    暂无税务对账期间
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <h3 style={{ marginTop: 0, fontSize: 14 }}>未开票余额 FIFO 批次明细</h3>
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>批次 ID</th>
                <th>来源期间</th>
                <th>税率</th>
                <th style={{ textAlign: "right" }}>原始入池金额</th>
                <th style={{ textAlign: "right" }}>当前剩余可冲减余额</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {cohorts.map((c) => (
                <tr key={c.id}>
                  <td className="mono">#{c.id}</td>
                  <td className="mono">{c.source_period_ym}</td>
                  <td className="mono">{c.tax_rate}</td>
                  <td className="mono" style={{ textAlign: "right" }}>{c.original_amount}</td>
                  <td className="mono" style={{ textAlign: "right", fontWeight: 600 }}>{c.remaining_amount}</td>
                  <td>{c.note || "-"}</td>
                </tr>
              ))}
              {cohorts.length === 0 && (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", padding: 20, color: "var(--text-muted)" }}>
                    暂无 FIFO 未开票批次
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
