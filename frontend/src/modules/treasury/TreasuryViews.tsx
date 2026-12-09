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
  unclaimed: { label: "待认领", cls: "pill-warning" },
  pending_approval: { label: "审批中", cls: "pill-info" },
  claimed_subledger: { label: "已核销往来", cls: "pill-success" },
  claimed_suspense: { label: "已挂暂估(1999)", cls: "pill-neutral" },
  ignored: { label: "已忽略", cls: "pill-neutral" },
};

const TAX_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  pending: { label: "待认证", cls: "pill-warning" },
  verified_deductible: { label: "已认证可抵扣", cls: "pill-success" },
  non_deductible: { label: "不可抵扣/已转出", cls: "pill-danger" },
  void: { label: "已作废", cls: "pill-neutral" },
};

const ADVANCE_STATUS_LABELS: Record<string, { label: string; cls: string }> = {
  draft: { label: "草稿", cls: "pill-neutral" },
  pending_approval: { label: "待双人审批", cls: "pill-info" },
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
// 1. 银行流水认领 (/treasury/bank)
// ============================================================================
export function BankTransactionsPage({ onNotify, onNavigate }: TreasuryPageProps) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [accounts, setAccounts] = useState<BankAccountDTO[]>([]);
  const [businessLines, setBusinessLines] = useState<BusinessLineItem[]>([]);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [txs, setTxs] = useState<BankTransactionDTO[]>([]);
  const [subledgers, setSubledgers] = useState<SubledgerItemDTO[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [dirFilter, setDirFilter] = useState<string>("");
  const [searchText, setSearchText] = useState<string>("");
  const [busy, setBusy] = useState(false);

  // Per-row inline attribution & claim draft state
  const [rowDrafts, setRowDrafts] = useState<
    Record<number, { business_line_id: string; party_id: string; claim_mode: "subledger" | "suspense"; subledger_item_id: string }>
  >({});

  // Header batch attribution state
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchBlId, setBatchBlId] = useState<string>("");
  const [batchPartyId, setBatchPartyId] = useState<string>("");
  const [batchNote, setBatchNote] = useState<string>("");

  const loadAll = useCallback(async () => {
    try {
      const [ents, accts, bls, ptys, rows, sls] = await Promise.all([
        l1Api.entities(),
        l3Api.bankAccounts(entityId),
        l1Api.businessLines(),
        l1Api.parties(),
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
      setBusinessLines(bls);
      setParties(ptys);
      setTxs(rows);
      setSubledgers(sls.filter((s) => s.status === "open" || s.status === "partial"));
      setRowDrafts((prev) => {
        const next = { ...prev };
        for (const r of rows) {
          if (!next[r.id]) {
            next[r.id] = {
              business_line_id: r.business_line_id ? String(r.business_line_id) : "",
              party_id: r.party_id ? String(r.party_id) : "",
              claim_mode: "subledger",
              subledger_item_id: r.claimed_subledger_item_id ? String(r.claimed_subledger_item_id) : "",
            };
          }
        }
        return next;
      });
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

  const updateDraft = (
    txId: number,
    patch: Partial<{ business_line_id: string; party_id: string; claim_mode: "subledger" | "suspense"; subledger_item_id: string }>,
  ) => {
    setRowDrafts((prev) => ({
      ...prev,
      [txId]: {
        ...(prev[txId] ?? { business_line_id: "", party_id: "", claim_mode: "subledger", subledger_item_id: "" }),
        ...patch,
      },
    }));
  };

  const handleSaveRowDimensions = async (tx: BankTransactionDTO) => {
    const d = rowDrafts[tx.id];
    if (!d) return;
    setBusy(true);
    try {
      await l3Api.updateBankTxDimensions(tx.id, {
        business_line_id: d.business_line_id ? Number(d.business_line_id) : null,
        party_id: d.party_id ? Number(d.party_id) : null,
        processing_memo: tx.processing_memo,
      });
      onNotify(`已保存流水 ${tx.source_key} 的认领归属维度`);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存归属失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRowClaim = async (tx: BankTransactionDTO) => {
    const d = rowDrafts[tx.id] ?? { business_line_id: "", party_id: "", claim_mode: "subledger" as const, subledger_item_id: "" };
    if (d.claim_mode === "subledger" && !d.subledger_item_id) {
      onNotify("核销往来时请先在行内选择待核销应收/应付子账，或切换为「暂挂 1999」");
      return;
    }
    setBusy(true);
    try {
      const res = await l3Api.claimBankTx(tx.id, {
        claim_mode: d.claim_mode,
        subledger_item_id: d.claim_mode === "subledger" ? Number(d.subledger_item_id) : null,
        business_line_id: d.business_line_id ? Number(d.business_line_id) : null,
        party_id: d.party_id ? Number(d.party_id) : null,
        note: "",
      });
      if (res.status === "pending_approval") {
        onNotify(`已提交双人审批单 ${String(res.approval_request_no ?? "")}，请另一位复核人在「双人审批与关账」批准核销`);
      } else {
        onNotify(`流水 ${tx.source_key} 已暂挂 1999（凭证 ID #${String(res.journal_entry_id ?? "")}）`);
      }
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "认领失败");
    } finally {
      setBusy(false);
    }
  };

  const handleBatchAction = async (mode: "dimensions" | "suspense") => {
    if (selectedIds.length === 0) {
      onNotify("请先勾选至少一条银行流水");
      return;
    }
    setBusy(true);
    let ok = 0;
    let fail = 0;
    for (const id of selectedIds) {
      try {
        if (mode === "dimensions") {
          await l3Api.updateBankTxDimensions(id, {
            business_line_id: batchBlId ? Number(batchBlId) : null,
            party_id: batchPartyId ? Number(batchPartyId) : null,
            processing_memo: batchNote,
          });
        } else {
          await l3Api.claimBankTx(id, {
            claim_mode: "suspense",
            business_line_id: batchBlId ? Number(batchBlId) : null,
            party_id: batchPartyId ? Number(batchPartyId) : null,
            note: batchNote || "表头批量暂挂 1999",
          });
        }
        ok += 1;
      } catch {
        fail += 1;
      }
    }
    setBusy(false);
    setSelectedIds([]);
    onNotify(`批量处理完成：成功 ${ok} 条${fail > 0 ? `，失败/跳过 ${fail} 条` : ""}`);
    await loadAll();
  };

  const filteredTxs = useMemo(() => {
    const q = searchText.trim().toLowerCase();
    if (!q) return txs;
    return txs.filter(
      (t) =>
        t.source_key.toLowerCase().includes(q) ||
        t.raw_summary.toLowerCase().includes(q) ||
        (t.counterparty_raw || "").toLowerCase().includes(q),
    );
  }, [txs, searchText]);

  const unclaimedCount = useMemo(() => txs.filter((t) => t.claim_status === "unclaimed").length, [txs]);
  const pendingCount = useMemo(() => txs.filter((t) => t.claim_status === "pending_approval").length, [txs]);
  const blMap = useMemo(() => Object.fromEntries(businessLines.map((b) => [b.id, b.name])), [businessLines]);

  const allVisibleSelected =
    filteredTxs.length > 0 && filteredTxs.every((t) => selectedIds.includes(t.id));

  const toggleAllVisible = () => {
    if (allVisibleSelected) {
      setSelectedIds([]);
    } else {
      setSelectedIds(filteredTxs.map((t) => t.id));
    }
  };

  const toggleOne = (id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <BankOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">银行流水认领（L3 资金流）</h1>
          </div>
          <p className="wos-page-subtitle">
            三流分离铁律：银行流水认领仅可核销应收/应付子账（需双人审批）或暂挂 1999 待分类科目，严禁直接确认收入或费用；原始六列字段库级只读。
          </p>
        </div>
        <div className="wos-header-actions">
          {onNavigate && (
            <button className="btn" onClick={() => onNavigate("/ledger/approvals")}>
              <SafetyCertificateOutlined /> 双人审批队列
            </button>
          )}
          <button className="btn btn-primary" disabled={busy} onClick={() => void handleSync()}>
            <CloudSyncOutlined /> 从已确认导入批次同步
          </button>
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      <div className="kpi-grid-4">
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>公户银行账户</span>
            <BankOutlined style={{ color: "var(--brand-primary)" }} />
          </div>
          <div className="kpi-value">{accounts.length}</div>
          <div className="kpi-foot">已关联 1002 银行存款总账科目</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>已入池流水（当前筛选）</span>
          </div>
          <div className="kpi-value">{filteredTxs.length}</div>
          <div className="kpi-foot">原始六列字段触发器防篡改锁定</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>待认领流水</span>
          </div>
          <div className="kpi-value" style={{ color: unclaimedCount > 0 ? "var(--amber-text)" : "var(--emerald-text)" }}>
            {unclaimedCount}
          </div>
          <div className="kpi-foot">表头与行内可直接指定归属并认领</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>核销双人审批中</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--brand-primary)" }}>
            {pendingCount}
          </div>
          <div className="kpi-foot">须由第二位复核人批准过账</div>
        </div>
      </div>

      <div className="card">
        <div className="wos-toolbar">
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <select
              className="wos-input"
              style={{ minWidth: 200 }}
              value={entityId ?? ""}
              onChange={(e) => setEntityId(Number(e.target.value))}
            >
              {entities.map((en) => (
                <option key={en.id} value={en.id}>
                  {en.name}
                </option>
              ))}
            </select>
            <div className="segmented-group">
              {[
                ["", "全部状态"],
                ["unclaimed", "待认领"],
                ["pending_approval", "审批中"],
                ["claimed_subledger", "已核销"],
                ["claimed_suspense", "已暂挂"],
              ].map(([val, label]) => (
                <button
                  key={val}
                  className={`segmented-btn ${statusFilter === val ? "active" : ""}`}
                  onClick={() => setStatusFilter(val)}
                >
                  {label}
                </button>
              ))}
            </div>
            <select
              className="wos-input"
              style={{ minWidth: 105 }}
              value={dirFilter}
              onChange={(e) => setDirFilter(e.target.value)}
            >
              <option value="">全部方向</option>
              <option value="in">收入 (+)</option>
              <option value="out">支出 (-)</option>
            </select>
          </div>
          <input
            className="wos-input"
            placeholder="搜索流水号 / 摘要..."
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
        </div>

        {/* 表头批量认领归属操作条 */}
        <div
          style={{
            padding: "10px 16px",
            background: selectedIds.length > 0 ? "#eff6ff" : "#f8fafc",
            borderBottom: "1px solid var(--border-hairline)",
            display: "flex",
            alignItems: "center",
            gap: 8,
            flexWrap: "wrap",
          }}
        >
          <span style={{ fontSize: 12.5, fontWeight: 600, color: selectedIds.length > 0 ? "var(--brand-primary)" : "var(--text-secondary)" }}>
            表头批量认领归属 {selectedIds.length > 0 ? `(已选 ${selectedIds.length} 条)` : "(勾选下方流水可批量设定)"}：
          </span>
          <select
            className="wos-input"
            style={{ minWidth: 150, height: 30 }}
            value={batchBlId}
            onChange={(e) => setBatchBlId(e.target.value)}
          >
            <option value="">归属业务线...</option>
            {businessLines.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          <select
            className="wos-input"
            style={{ minWidth: 170, height: 30 }}
            value={batchPartyId}
            onChange={(e) => setBatchPartyId(e.target.value)}
          >
            <option value="">归属往来单位...</option>
            {parties.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <input
            className="wos-input"
            style={{ minWidth: 150, height: 30 }}
            placeholder="批量归属备注..."
            value={batchNote}
            onChange={(e) => setBatchNote(e.target.value)}
          />
          <button
            className="btn btn-sm"
            disabled={busy || selectedIds.length === 0}
            onClick={() => void handleBatchAction("dimensions")}
          >
            批量保存归属
          </button>
          <button
            className="btn btn-primary btn-sm"
            disabled={busy || selectedIds.length === 0}
            onClick={() => void handleBatchAction("suspense")}
          >
            批量暂挂 1999
          </button>
        </div>

        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th style={{ width: 34 }}>
                  <input type="checkbox" checked={allVisibleSelected} onChange={toggleAllVisible} />
                </th>
                <th>日期 / 账户 / 流水号</th>
                <th className="align-right">方向 / 金额</th>
                <th>原始摘要 (不可变)</th>
                <th style={{ minWidth: 140 }}>业务线归属</th>
                <th style={{ minWidth: 165 }}>往来单位归属</th>
                <th style={{ minWidth: 220 }}>认领方式 & 核销子账</th>
                <th>认领状态</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {filteredTxs.map((tx) => {
                const st = CLAIM_STATUS_LABELS[tx.claim_status] ?? { label: tx.claim_status, cls: "pill-neutral" };
                const draft = rowDrafts[tx.id] ?? {
                  business_line_id: tx.business_line_id ? String(tx.business_line_id) : "",
                  party_id: tx.party_id ? String(tx.party_id) : "",
                  claim_mode: "subledger" as const,
                  subledger_item_id: "",
                };
                const allowTypes = tx.direction === "in" ? ["ar", "advance_in"] : ["ap", "employee_ap", "advance_out"];
                const compatSls = subledgers.filter((s) => allowTypes.includes(s.item_type) && s.currency_code === tx.currency_code);
                const isUnclaimed = tx.claim_status === "unclaimed";

                return (
                  <tr key={tx.id}>
                    <td>
                      <input type="checkbox" checked={selectedIds.includes(tx.id)} onChange={() => toggleOne(tx.id)} />
                    </td>
                    <td>
                      <div className="cell-primary mono">{tx.tx_date}</div>
                      <div className="cell-sub mono">
                        {tx.bank_account_code ?? tx.raw_account_ref} · {tx.source_key}
                      </div>
                    </td>
                    <td className="align-right">
                      <div
                        className="mono-num"
                        style={{ fontWeight: 700, color: tx.direction === "in" ? "var(--emerald-text)" : "var(--rose-text)" }}
                      >
                        {tx.direction === "in" ? "+" : "-"}
                        {tx.amount}
                      </div>
                      <div className="cell-sub">{tx.currency_code}</div>
                    </td>
                    <td style={{ maxWidth: 240, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={tx.raw_summary}>
                      {tx.raw_summary || "—"}
                    </td>
                    <td>
                      {isUnclaimed ? (
                        <select
                          className="wos-input"
                          style={{ minWidth: 0, width: "100%", height: 28, fontSize: 12 }}
                          value={draft.business_line_id}
                          onChange={(e) => updateDraft(tx.id, { business_line_id: e.target.value })}
                        >
                          <option value="">未指定业务线</option>
                          {businessLines.map((b) => (
                            <option key={b.id} value={b.id}>
                              {b.name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span style={{ fontSize: 12.5 }}>{tx.business_line_id ? blMap[tx.business_line_id] ?? `#${tx.business_line_id}` : "—"}</span>
                      )}
                    </td>
                    <td>
                      {isUnclaimed ? (
                        <select
                          className="wos-input"
                          style={{ minWidth: 0, width: "100%", height: 28, fontSize: 12 }}
                          value={draft.party_id}
                          onChange={(e) => updateDraft(tx.id, { party_id: e.target.value })}
                        >
                          <option value="">未指定往来单位</option>
                          {parties.map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span style={{ fontSize: 12.5 }}>{tx.party_name || "—"}</span>
                      )}
                    </td>
                    <td>
                      {isUnclaimed ? (
                        <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
                          <select
                            className="wos-input"
                            style={{ minWidth: 88, width: 88, height: 28, fontSize: 12, padding: "0 6px" }}
                            value={draft.claim_mode}
                            onChange={(e) =>
                              updateDraft(tx.id, { claim_mode: e.target.value as "subledger" | "suspense", subledger_item_id: "" })
                            }
                          >
                            <option value="subledger">核销子账</option>
                            <option value="suspense">暂挂1999</option>
                          </select>
                          {draft.claim_mode === "subledger" && (
                            <select
                              className="wos-input"
                              style={{ minWidth: 0, flex: 1, height: 28, fontSize: 12, padding: "0 6px" }}
                              value={draft.subledger_item_id}
                              onChange={(e) => updateDraft(tx.id, { subledger_item_id: e.target.value })}
                            >
                              <option value="">选子账({compatSls.length})</option>
                              {compatSls.map((s) => (
                                <option key={s.id} value={s.id}>
                                  {s.item_no} ({s.remaining_orig_amount})
                                </option>
                              ))}
                            </select>
                          )}
                        </div>
                      ) : (
                        <span className="mono" style={{ color: "var(--text-muted)" }}>
                          {tx.claimed_subledger_item_id ? `SL#${tx.claimed_subledger_item_id}` : "1999 暂挂"}
                        </span>
                      )}
                    </td>
                    <td>
                      <StatusPill cls={st.cls} label={st.label} />
                    </td>
                    <td className="align-right">
                      {isUnclaimed ? (
                        <div style={{ display: "inline-flex", gap: 4 }}>
                          <button className="btn btn-sm" disabled={busy} onClick={() => void handleSaveRowDimensions(tx)}>
                            存归属
                          </button>
                          <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleRowClaim(tx)}>
                            认领
                          </button>
                        </div>
                      ) : (
                        <span className="mono" style={{ color: "var(--text-muted)" }}>
                          {tx.journal_entry_id ? `JE#${tx.journal_entry_id}` : "审批中"}
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
              {filteredTxs.length === 0 && (
                <tr>
                  <td colSpan={9} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                    暂无匹配的银行流水。可点击右上角「从已确认导入批次同步」将已入库数据物化至本池。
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
  const [searchText, setSearchText] = useState("");
  const [redFilter, setRedFilter] = useState<"all" | "blue" | "red">("all");
  const [busy, setBusy] = useState(false);
  const [showCreate, setShowCreate] = useState(false);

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

        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>开票日期</th>
                <th>发票号码</th>
                <th>蓝/红</th>
                <th>往来单位</th>
                <th className="align-right">不含税金额</th>
                <th className="align-right">税额</th>
                <th className="align-right">价税合计</th>
                <th>税务状态</th>
                <th>{isInput ? "报销绑定 / 认证" : "关联原蓝票 / 订单号"}</th>
              </tr>
            </thead>
            <tbody>
              {filteredInvoices.map((inv) => {
                const ts = TAX_STATUS_LABELS[inv.tax_status] ?? { label: inv.tax_status, cls: "pill-neutral" };
                return (
                  <tr key={inv.id}>
                    <td className="mono">{inv.issue_date}</td>
                    <td className="mono">{inv.invoice_no}</td>
                    <td>
                      <StatusPill cls={inv.is_red ? "pill-danger" : "pill-info"} label={inv.is_red ? "红票" : "蓝票"} />
                    </td>
                    <td style={{ maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      {inv.counterparty_name || "—"}
                    </td>
                    <td className="align-right mono-num">{inv.amount_excl_tax}</td>
                    <td className="align-right mono-num">{inv.tax_amount}</td>
                    <td className="align-right mono-num" style={{ fontWeight: 600 }}>
                      {inv.total_amount}
                    </td>
                    <td>
                      <StatusPill cls={ts.cls} label={ts.label} />
                    </td>
                    <td>
                      {isInput ? (
                        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                          {inv.bound_to_advance && <StatusPill cls="pill-success" label="已报销绑定" />}
                          {inv.tax_status === "pending" && !inv.is_red && (
                            <button
                              className="btn btn-sm"
                              disabled={busy}
                              onClick={() => void handleSubmitTaxCert(inv, "verified_deductible")}
                            >
                              申请认证抵扣
                            </button>
                          )}
                          {inv.tax_status === "verified_deductible" && (
                            <button
                              className="btn btn-sm"
                              disabled={busy}
                              onClick={() => void handleSubmitTaxCert(inv, "non_deductible")}
                            >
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
                      )}
                    </td>
                  </tr>
                );
              })}
              {filteredInvoices.length === 0 && (
                <tr>
                  <td colSpan={9} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                    暂无匹配的{isInput ? "进项" : "销项"}发票。
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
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

  const [expDate, setExpDate] = useState(new Date().toISOString().slice(0, 10));
  const [accId, setAccId] = useState("");
  const [amt, setAmt] = useState("");
  const [desc, setDesc] = useState("");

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
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <WalletOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">经营费用归集与分摊</h1>
          </div>
          <p className="wos-page-subtitle">
            公共房租、物流、推广费在未关账期间按业务线/项目分批分摊或撤回，调用 L2 生成维度重分类凭证，公司合并费用总额严格守恒。
          </p>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">登记经营费用</div>
        </div>
        <div className="section-card-body">
          <form onSubmit={(e) => void handleCreate(e)} style={{ display: "grid", gridTemplateColumns: "150px 230px 140px 1fr auto", gap: 10 }}>
            <input className="wos-input" style={{ minWidth: 0 }} type="date" required value={expDate} onChange={(e) => setExpDate(e.target.value)} />
            <select className="wos-input" style={{ minWidth: 0 }} required value={accId} onChange={(e) => setAccId(e.target.value)}>
              {expenseAccounts.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.code} {a.name}
                </option>
              ))}
            </select>
            <input className="wos-input" style={{ minWidth: 0 }} required placeholder="金额 (CNY)" value={amt} onChange={(e) => setAmt(e.target.value)} />
            <input className="wos-input" style={{ minWidth: 0 }} required placeholder="费用摘要（如 2026-01 仓库公共房租）" value={desc} onChange={(e) => setDesc(e.target.value)} />
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <PlusOutlined /> 入账
            </button>
          </form>
        </div>
      </div>

      <div className="card">
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>费用单号</th>
                <th>日期</th>
                <th>科目</th>
                <th>摘要</th>
                <th className="align-right">总额</th>
                <th className="align-right">已分摊 / 剩余</th>
                <th>分摊明细</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {expenses.map((ex) => (
                <tr key={ex.id}>
                  <td className="mono">{ex.expense_no}</td>
                  <td className="mono">{ex.expense_date}</td>
                  <td>
                    {ex.account_code} {ex.account_name}
                  </td>
                  <td>{ex.description}</td>
                  <td className="align-right mono-num" style={{ fontWeight: 600 }}>
                    {ex.amount}
                  </td>
                  <td className="align-right mono-num">
                    {ex.allocated_amount} / {ex.remaining_amount}
                  </td>
                  <td>
                    {ex.allocations.length === 0 ? (
                      <span className="cell-sub" style={{ marginTop: 0 }}>未分摊</span>
                    ) : (
                      ex.allocations.map((a) => (
                        <div key={a.id} style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
                          <StatusPill
                            cls={a.status === "active" ? "pill-success" : "pill-neutral"}
                            label={`${a.target_business_line_name ?? `项目#${a.target_project_id}`}: ${a.allocated_amount}`}
                          />
                          {a.status === "active" && (
                            <button
                              className="btn btn-sm"
                              disabled={busy}
                              onClick={() => void handleRecall(a.id, a.allocation_date)}
                            >
                              <RollbackOutlined /> 撤回
                            </button>
                          )}
                        </div>
                      ))
                    )}
                  </td>
                  <td className="align-right">
                    {ex.allocation_status !== "allocated" && (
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
                    )}
                  </td>
                </tr>
              ))}
              {expenses.length === 0 && (
                <tr>
                  <td colSpan={8} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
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
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <UserSwitchOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">个人垫付报销（见票报销 · 无票禁建）</h1>
          </div>
          <p className="wos-page-subtitle">
            强内控红线：个人垫付严禁混入公户银行流水池；每条明细必须勾选进项发票池内未绑定的合规蓝字发票，支持费用报销与供应商应付债权转移，并强制双人审批过账。
          </p>
        </div>
        <div className="wos-header-actions">
          {onNavigate && (
            <button className="btn" onClick={() => onNavigate("/ledger/approvals")}>
              <SafetyCertificateOutlined /> 前往审批队列
            </button>
          )}
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">勾选进项发票新建个人报销单（无可用发票不可提交）</div>
          <StatusPill cls="pill-info" label={`可选未绑定蓝票：${availInvoices.length} 张`} />
        </div>
        <div className="section-card-body">
          <form onSubmit={(e) => void handleSubmit(e)} style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: 10 }}>
            <select className="wos-input" style={{ minWidth: 0 }} required value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>
              <option value="">选择垫付员工/往来主体...</option>
              {parties.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({(p.party_roles || []).join("/") || "往来"})
                </option>
              ))}
            </select>
            <input className="wos-input" style={{ minWidth: 0 }} type="date" required value={claimDate} onChange={(e) => setClaimDate(e.target.value)} />
            <select className="wos-input" style={{ minWidth: 0 }} required value={selectedInvId} onChange={(e) => setSelectedInvId(e.target.value)}>
              <option value="">必选：勾选进项蓝字发票 ({availInvoices.length}张可用)</option>
              {availInvoices.map((inv) => (
                <option key={inv.id} value={inv.id}>
                  {inv.invoice_no} | {inv.counterparty_name} | {inv.total_amount}
                </option>
              ))}
            </select>
            <select className="wos-input" style={{ minWidth: 0 }} value={claimMode} onChange={(e) => setClaimMode(e.target.value as "expense" | "ap_transfer")}>
              <option value="expense">费用报销（借费用 / 贷2241员工应付）</option>
              <option value="ap_transfer">债权转移（借2202供应商应付 / 贷2241员工应付）</option>
            </select>
            {claimMode === "expense" ? (
              <select className="wos-input" style={{ minWidth: 0 }} value={expAccId} onChange={(e) => setExpAccId(e.target.value)}>
                {expenseAccounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.code} {a.name}
                  </option>
                ))}
              </select>
            ) : (
              <select className="wos-input" style={{ minWidth: 0 }} required value={targetApId} onChange={(e) => setTargetApId(e.target.value)}>
                <option value="">选择被代付的供应商应付子账...</option>
                {openAps.map((ap) => (
                  <option key={ap.id} value={ap.id}>
                    {ap.item_no} | {ap.party_name} | 余 {ap.remaining_orig_amount}
                  </option>
                ))}
              </select>
            )}
            <input className="wos-input" style={{ minWidth: 0 }} placeholder="报销事由说明" value={memo} onChange={(e) => setMemo(e.target.value)} />
            <button type="submit" className="btn btn-primary" disabled={busy || !selectedInvId}>
              <PlusOutlined /> 提交双人审批
            </button>
          </form>
        </div>
      </div>

      <div className="card">
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>报销单号</th>
                <th>日期</th>
                <th>垫付人</th>
                <th className="align-right">报销总额</th>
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
                    <td className="align-right mono-num" style={{ fontWeight: 600 }}>
                      {adv.total_amount} {adv.currency_code}
                    </td>
                    <td>
                      {adv.items.map((it) => (
                        <div key={it.id} className="cell-sub" style={{ marginTop: 0 }}>
                          <span className="mono">{it.invoice_no}</span> · {it.claim_mode === "ap_transfer" ? "债权转移" : it.expense_account_code} ·{" "}
                          <strong>{it.amount}</strong>
                        </div>
                      ))}
                    </td>
                    <td>
                      <StatusPill cls={st.cls} label={st.label} />
                    </td>
                    <td className="mono">
                      {adv.journal_entry_id ? `JE#${adv.journal_entry_id}` : "—"}
                      {adv.employee_subledger_item_id ? ` / SL#${adv.employee_subledger_item_id}` : ""}
                    </td>
                  </tr>
                );
              })}
              {advances.length === 0 && (
                <tr>
                  <td colSpan={7} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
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
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <ReconciliationOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">未开票与税务对账（一般纳税人 13% FIFO 滚存池）</h1>
          </div>
          <p className="wos-page-subtitle">
            公式：当期未开票调整 = 当期应税未税销售额 - (当期蓝字未税额 - 当期红字未税额)。正数入池，负数按最早批次 FIFO 冲减，超额冲减硬阻断。
          </p>
        </div>
      </div>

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
          <div className="section-card-title">新建申报期税务对账（自动汇总当期销项发票）</div>
        </div>
        <div className="section-card-body">
          <form onSubmit={(e) => void handleCreate(e)} style={{ display: "grid", gridTemplateColumns: "120px 120px 180px 240px 1fr auto", gap: 10 }}>
            <input className="wos-input" style={{ minWidth: 0 }} required pattern="\d{4}-(0[1-9]|1[0-2])" value={periodYm} onChange={(e) => setPeriodYm(e.target.value)} placeholder="YYYY-MM" />
            <input className="wos-input" style={{ minWidth: 0 }} required value={taxRate} onChange={(e) => setTaxRate(e.target.value)} placeholder="0.130000" />
            <input className="wos-input" style={{ minWidth: 0 }} required value={taxableSales} onChange={(e) => setTaxableSales(e.target.value)} placeholder="当期应税未税销售额" />
            <select className="wos-input" style={{ minWidth: 0 }} value={evidenceId} onChange={(e) => setEvidenceId(e.target.value)}>
              <option value="">挂接申报表原件（确认必选）</option>
              {evidences.map((ev) => (
                <option key={ev.id} value={ev.id}>
                  #{ev.id} {ev.original_filename}
                </option>
              ))}
            </select>
            <input className="wos-input" style={{ minWidth: 0 }} value={note} onChange={(e) => setNote(e.target.value)} placeholder="备注" />
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <PlusOutlined /> 生成对账
            </button>
          </form>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">申报期对账与 FIFO 冲减记录</div>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>期间</th>
                <th>税率</th>
                <th className="align-right">应税未税销售</th>
                <th className="align-right">蓝票 - 红票 = 净开票</th>
                <th className="align-right">本期未开票调整</th>
                <th className="align-right">期末余额池</th>
                <th>状态 / FIFO 冲减</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {recons.map((r) => (
                <tr key={r.id}>
                  <td className="mono">{r.period_ym}</td>
                  <td className="mono">{r.tax_rate}</td>
                  <td className="align-right mono-num">{r.taxable_sales_excl_tax}</td>
                  <td className="align-right mono-num">
                    {r.blue_output_excl_tax} - {r.red_output_excl_tax} = <strong>{r.net_invoiced_excl_tax}</strong>
                  </td>
                  <td className="align-right mono-num" style={{ fontWeight: 600, color: Number(r.unbilled_adjustment) < 0 ? "var(--rose-text)" : "var(--emerald-text)" }}>
                    {r.unbilled_adjustment}
                  </td>
                  <td className="align-right mono-num">{r.closing_unbilled_pool}</td>
                  <td>
                    <StatusPill cls={r.status === "confirmed" ? "pill-success" : "pill-warning"} label={r.status === "confirmed" ? "已确认滚存" : "草稿"} />
                    {r.offsets.map((o) => (
                      <div key={o.id} className="cell-sub">
                        冲减 {o.cohort_source_period_ym} 批次: {o.offset_amount}
                      </div>
                    ))}
                  </td>
                  <td className="align-right">
                    {r.status === "draft" ? (
                      <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleConfirm(r)}>
                        <CheckCircleOutlined /> 确认滚存
                      </button>
                    ) : (
                      <span className="mono" style={{ color: "var(--text-muted)" }}>
                        {r.journal_entry_id ? `JE#${r.journal_entry_id}` : "已确认"}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
              {recons.length === 0 && (
                <tr>
                  <td colSpan={8} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                    暂无税务对账期间
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">未开票余额 FIFO 批次明细</div>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>批次 ID</th>
                <th>来源期间</th>
                <th>税率</th>
                <th className="align-right">原始入池金额</th>
                <th className="align-right">当前剩余可冲减余额</th>
                <th>备注</th>
              </tr>
            </thead>
            <tbody>
              {cohorts.map((c) => (
                <tr key={c.id}>
                  <td className="mono">#{c.id}</td>
                  <td className="mono">{c.source_period_ym}</td>
                  <td className="mono">{c.tax_rate}</td>
                  <td className="align-right mono-num">{c.original_amount}</td>
                  <td className="align-right mono-num" style={{ fontWeight: 600 }}>
                    {c.remaining_amount}
                  </td>
                  <td>{c.note || "—"}</td>
                </tr>
              ))}
              {cohorts.length === 0 && (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", padding: 24, color: "var(--text-muted)" }}>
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
