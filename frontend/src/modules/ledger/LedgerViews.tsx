import { useNavigate, useSearchParams } from "react-router-dom";
import {
  AuditOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  DeleteOutlined,
  LockOutlined,
  PlusOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SafetyCertificateOutlined,
} from "@ant-design/icons";
import { Button, Descriptions, Input, Modal, Space, Table, Tag } from "antd";
import { SplitDetailLayout } from "../../shared/components/SplitDetailLayout";
import { FilterPresetsBar } from "../../shared/components/FilterPresetsBar";
import { useRowArrowNav } from "../../shared/hooks/useRowArrowNav";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { localTodayISO } from "../../shared/utils/date";
import { baseCentsToOrigCents, formatCents, lineBaseCents, sumCents } from "../../shared/utils/money";
import { downloadCsv } from "../../shared/utils/csv";
import {
  l1Api,
  type EntityItem,
  type EvidenceFileItem,
  type PartyItem,
  type UserProfile,
} from "../../shared/api/l1";
import {
  l2Api,
  type AccountItem,
  type AccountingPeriodItem,
  type ApprovalRequestDTO,
  type JournalEntryItem,
  type PeriodCloseCheck,
  type SubledgerItemDTO,
  type SubledgerSettlementDTO,
  type TrialBalanceDTO,
} from "../../shared/api/l2";

interface LedgerPageProps {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate?: (path: string) => void;
}

const APPROVAL_TYPE_LABELS: Record<string, string> = {
  period_close: "会计期间硬关账",
  manual_journal: "手工调整凭证过账",
  opening_journal: "规范期初单据过账",
  bank_settlement: "银行流水核销",
  tax_cert_change: "发票认证状态变更",
  personal_advance_post: "个人垫付报销过账",
};

const ACCOUNT_CAT_LABELS: Record<string, string> = {
  asset: "资产",
  liability: "负债",
  equity: "权益",
  revenue: "收入",
  expense: "成本费用",
  suspense: "暂挂/待分类",
};

const SUBLEDGER_TYPE_LABELS: Record<string, string> = {
  ar: "应收账款 (AR)",
  ap: "应付账款 (AP)",
  employee_ap: "员工垫付应付",
  advance_in: "预收账款",
  advance_out: "预付账款",
};

function readableJournalDescription(description: string) {
  return description.replace(/^\[柠檬云反推[^\]]*\]\s*记-\d+\s*/, "").trim() || "记账记录";
}

// ============================================================================
// 1. 双人审批与关账 (/ledger/approvals)
// ============================================================================
export function ApprovalsAndClosePage({ currentUser, onNotify }: LedgerPageProps) {
  const soloOwner = Boolean(currentUser.solo_owner_mode && currentUser.roles.includes("owner"));
  const [approvals, setApprovals] = useState<ApprovalRequestDTO[]>([]);
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | null>(null);
  const [periods, setPeriods] = useState<AccountingPeriodItem[]>([]);
  const [selectedPeriodId, setSelectedPeriodId] = useState<number | null>(null);
  const [closeCheck, setCloseCheck] = useState<PeriodCloseCheck | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("pending");
  const [busy, setBusy] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [aprs, ents] = await Promise.all([l2Api.approvals(), l1Api.entities()]);
      setApprovals(aprs);
      setEntities(ents);
      if (ents.length > 0 && entityId === null) {
        setEntityId(ents[0].id);
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载审批队列失败");
    }
  }, [entityId, onNotify]);

  const loadPeriods = useCallback(
    async (eid: number) => {
      try {
        const ps = await l2Api.periods(eid);
        setPeriods(ps);
        if (ps.length > 0) {
          setSelectedPeriodId((prev) => (prev && ps.some((p) => p.id === prev) ? prev : ps[0].id));
        } else {
          setSelectedPeriodId(null);
          setCloseCheck(null);
        }
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "加载会计期间失败");
      }
    },
    [onNotify],
  );

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (entityId !== null) void loadPeriods(entityId);
  }, [entityId, loadPeriods]);

  const runCloseCheck = useCallback(
    async (pid: number) => {
      try {
        setCloseCheck(await l2Api.closeCheck(pid));
      } catch (err) {
        onNotify(err instanceof Error ? err.message : "执行关账预检失败");
      }
    },
    [onNotify],
  );

  useEffect(() => {
    if (selectedPeriodId !== null) void runCloseCheck(selectedPeriodId);
  }, [selectedPeriodId, runCloseCheck]);

  const filteredApprovals = useMemo(
    () => (statusFilter === "all" ? approvals : approvals.filter((a) => a.status === statusFilter)),
    [approvals, statusFilter],
  );

  const stats = useMemo(
    () => ({
      pending: approvals.filter((a) => a.status === "pending").length,
      approved: approvals.filter((a) => a.status === "approved").length,
      rejected: approvals.filter((a) => a.status === "rejected").length,
      closedPeriods: periods.filter((p) => p.status === "closed").length,
    }),
    [approvals, periods],
  );

  const handleDecision = async (req: ApprovalRequestDTO, approve: boolean) => {
    setBusy(true);
    try {
      const selfMode = soloOwner && req.requested_by === currentUser.id;
      if (approve) {
        await l2Api.approveRequest(req.id, selfMode ? "老板单人确认通过" : "双人复核通过");
        onNotify(`已批准 ${req.request_no}，关联业务已原子执行过账`);
      } else {
        await l2Api.rejectRequest(req.id, selfMode ? "老板单人驳回" : "双人复核驳回，请核实后重提");
        onNotify(`已驳回 ${req.request_no}`);
      }
      await loadAll();
      if (entityId !== null) await loadPeriods(entityId);
      if (selectedPeriodId !== null) await runCloseCheck(selectedPeriodId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "审批操作失败");
    } finally {
      setBusy(false);
    }
  };

  const handleCancelRequest = async (req: ApprovalRequestDTO) => {
    setBusy(true);
    try {
      await l2Api.cancelRequest(req.id, "提交人自行撤回");
      onNotify(`已撤回 ${req.request_no}，关联单据/期间状态已释放`);
      await loadAll();
      if (entityId !== null) await loadPeriods(entityId);
      if (selectedPeriodId !== null) await runCloseCheck(selectedPeriodId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "撤回申请失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRequestClose = async () => {
    if (!selectedPeriodId) return;
    setBusy(true);
    try {
      const req = await l2Api.requestClose(
        selectedPeriodId,
        soloOwner ? "月结预检全部通过，老板单人确认关账" : "月结预检全部通过，发起双人关账锁定",
        soloOwner,
      );
      onNotify(
        req.status === "approved"
          ? `已完成月结关账锁定（${req.request_no}）`
          : `已发起关账审批 ${req.request_no}，请由另一位复核人（非提交人）批准关账`,
      );
      await loadAll();
      if (entityId !== null) await loadPeriods(entityId);
      await runCloseCheck(selectedPeriodId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "发起关账失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">{soloOwner ? "审批与月结" : "审批确认与关账"}</h1>
            <span className="pill pill-info">
              <SafetyCertificateOutlined /> {soloOwner ? "单人直通 · 自动审计留痕" : "双人复核"}
            </span>
          </div>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => void loadAll()}>
            <ReloadOutlined /> 刷新队列
          </button>
        </div>
      </div>

      <div className="kpi-grid" style={{ marginBottom: 14 }}>
        <div className="kpi-card">
          <div className="kpi-label">待确认</div>
          <div className="kpi-value mono-num" style={{ color: stats.pending > 0 ? "#d97706" : "#059669" }}>
            {stats.pending}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">已批准</div>
          <div className="kpi-value mono-num" style={{ color: "#059669" }}>
            {stats.approved}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">已驳回</div>
          <div className="kpi-value mono-num">{stats.rejected}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">已关账期间</div>
          <div className="kpi-value mono-num" style={{ color: "#2563eb" }}>
            {stats.closedPeriods}
          </div>
        </div>
      </div>

      <div className="cockpit-grid" style={{ gridTemplateColumns: "1.35fr 1fr" }}>
        {/* Left: Dual-Person Approval Queue */}
        <div className="card">
          <div className="section-card-head">
            <div className="section-card-title">
              <AuditOutlined style={{ marginRight: 6 }} />
              {soloOwner ? "审批确认队列" : "双人复核队列"} ({filteredApprovals.length})
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              {[
                ["pending", "待复核"],
                ["approved", "已批准"],
                ["rejected", "已驳回"],
                ["cancelled", "已撤回"],
                ["all", "全部"],
              ].map(([k, label]) => (
                <button
                  key={k}
                  className={`btn btn-sm ${statusFilter === k ? "btn-primary" : ""}`}
                  onClick={() => setStatusFilter(k)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <div className="wos-table-wrap">
            <table className="wos-table">
              <thead>
                <tr>
                  <th>审批单号 / 事项</th>
                  <th>提交人 & 说明</th>
                  <th>状态 / 复核人</th>
                  <th className="align-right">双人决策</th>
                </tr>
              </thead>
              <tbody>
                {filteredApprovals.length === 0 ? (
                  <tr>
                    <td colSpan={4} style={{ textAlign: "center", color: "var(--text-muted)", padding: 28 }}>
                      当前筛选下暂无审批记录
                    </td>
                  </tr>
                ) : (
                  filteredApprovals.map((a) => {
                    const isSelf = a.requested_by === currentUser.id;
                    const canApproveRole =
                      currentUser.roles.includes("owner") || currentUser.roles.includes("finance_approver");
                    return (
                      <tr key={a.id}>
                        <td>
                          <div className="cell-primary mono">{a.request_no}</div>
                          <div className="cell-sub">
                            {APPROVAL_TYPE_LABELS[a.approval_type] || a.approval_type} · {a.target_type}#{a.target_id}
                          </div>
                          {typeof a.payload_json?.entry_no === "string" && (
                            <div className="cell-sub mono">
                              {a.payload_json.entry_no} · 借贷 ¥{String(a.payload_json.total_base_debit ?? "")}
                            </div>
                          )}
                          {typeof a.payload_json?.period_ym === "string" && !a.payload_json?.entry_no && (
                            <div className="cell-sub mono">目标期间：{a.payload_json.period_ym}</div>
                          )}
                        </td>
                        <td>
                          <div>{a.requested_by_name || `用户#${a.requested_by}`}</div>
                          <div className="cell-sub">{a.request_note || "—"}</div>
                        </td>
                        <td>
                          <span
                            className={`pill ${
                              a.status === "approved"
                                ? "pill-success"
                                : a.status === "rejected"
                                  ? "pill-danger"
                                  : a.status === "cancelled"
                                    ? "pill-neutral"
                                    : "pill-warning"
                            }`}
                          >
                            {a.status === "pending"
                              ? "待复核"
                              : a.status === "approved"
                                ? "已批准"
                                : a.status === "cancelled"
                                  ? "已撤回"
                                  : "已驳回"}
                          </span>
                          {(a.approved_by_name || a.status === "approved" || a.status === "rejected") && (
                            <div className="cell-sub">
                              复核：{a.approved_by_name || `${a.requested_by_name || "老板"}（单人确认）`}
                              {a.decision_note ? `（${a.decision_note}）` : ""}
                            </div>
                          )}
                        </td>
                        <td className="align-right">
                          {a.status === "pending" ? (
                            isSelf && !soloOwner ? (
                              <div style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
                                <span className="pill pill-warning" title="内控硬规则：提交人与审批人必须分离">
                                  待他人复核
                                </span>
                                <button
                                  className="btn btn-sm"
                                  disabled={busy}
                                  onClick={() => void handleCancelRequest(a)}
                                >
                                  撤回申请
                                </button>
                              </div>
                            ) : !canApproveRole ? (
                              <span className="pill pill-neutral">需财务复核/老板权限</span>
                            ) : (
                              <div style={{ display: "inline-flex", gap: 6 }}>
                                <button
                                  className="btn btn-sm btn-emerald"
                                  disabled={busy}
                                  onClick={() => void handleDecision(a, true)}
                                >
                                  批准执行
                                </button>
                                <button
                                  className="btn btn-sm"
                                  disabled={busy}
                                  onClick={() => void handleDecision(a, false)}
                                >
                                  驳回
                                </button>
                                {(isSelf || currentUser.roles.includes("owner")) && (
                                  <button
                                    className="btn btn-sm"
                                    disabled={busy}
                                    onClick={() => void handleCancelRequest(a)}
                                  >
                                    撤回
                                  </button>
                                )}
                              </div>
                            )
                          ) : (
                            <span style={{ color: "var(--text-muted)", fontSize: 12 }}>
                              {a.status === "cancelled" ? "已撤回" : "已办结"}
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Period Hard Close Pre-check */}
        <div className="card">
          <div className="section-card-head">
            <div className="section-card-title">
              <LockOutlined style={{ marginRight: 6 }} />
              期间硬关账阻断检查
            </div>
          </div>
          <div style={{ padding: 14, display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ display: "flex", gap: 8 }}>
              <select
                className="wos-input"
                style={{ flex: 1 }}
                value={entityId ?? ""}
                onChange={(e) => setEntityId(Number(e.target.value))}
              >
                {entities.map((en) => (
                  <option key={en.id} value={en.id}>
                    {en.name}
                  </option>
                ))}
              </select>
              <select
                className="wos-input"
                style={{ width: 140 }}
                value={selectedPeriodId ?? ""}
                onChange={(e) => setSelectedPeriodId(Number(e.target.value))}
              >
                {periods.length === 0 ? (
                  <option value="">暂无期间</option>
                ) : (
                  periods.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.period_ym} ({p.status})
                    </option>
                  ))
                )}
              </select>
            </div>

            {!closeCheck ? (
              <div style={{ padding: 20, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
                请先在「科目体系与期间」为当前主体开启会计期间
              </div>
            ) : (
              <>
                <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                  {closeCheck.checks.map((c) => (
                    <div
                      key={c.code}
                      style={{
                        padding: "10px 12px",
                        borderRadius: 8,
                        border: `1px solid ${c.passed ? "#bbf7d0" : "#fecaca"}`,
                        background: c.passed ? "#f0fdf4" : "#fef2f2",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 8,
                      }}
                    >
                      <div>
                        <div style={{ fontWeight: 600, fontSize: 13 }}>{c.title}</div>
                        <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 2 }}>{c.detail}</div>
                      </div>
                      {c.passed ? (
                        <CheckCircleOutlined style={{ color: "#16a34a", fontSize: 17 }} />
                      ) : (
                        <CloseCircleOutlined style={{ color: "#dc2626", fontSize: 17 }} />
                      )}
                    </div>
                  ))}
                </div>

                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 4 }}>
                  <span className={`pill ${closeCheck.can_close ? "pill-success" : "pill-danger"}`}>
                    {closeCheck.status === "closed"
                      ? "该期间已硬关账锁定"
                      : closeCheck.status === "closing_pending"
                        ? "关账审批中（等待第二人批准）"
                        : closeCheck.can_close
                          ? "预检全通过，可发起双人关账"
                          : "存在阻断项，禁止关账"}
                  </span>
                  <button
                    className="btn btn-primary"
                    disabled={busy || !closeCheck.can_close || closeCheck.status !== "open"}
                    onClick={() => void handleRequestClose()}
                  >
                    <LockOutlined /> {soloOwner ? "确认关账锁定" : "发起双人关账审批"}
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// 2. 凭证与总分类账 (/ledger/journals)
// ============================================================================
interface DraftLineState {
  account_id: number;
  party_id: string;
  currency_code: string;
  orig_debit: string;
  orig_credit: string;
  exchange_rate: string;
  memo: string;
}

export function JournalsPage({ currentUser, onNotify }: LedgerPageProps) {
  const soloOwner = Boolean(currentUser.solo_owner_mode && currentUser.roles.includes("owner"));
  const [showAccountingDetail, setShowAccountingDetail] = useState(false);
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | null>(null);
  const [accounts, setAccounts] = useState<AccountItem[]>([]);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [evidenceFiles, setEvidenceFiles] = useState<EvidenceFileItem[]>([]);
  const [journals, setJournals] = useState<JournalEntryItem[]>([]);
  const [trialBalance, setTrialBalance] = useState<TrialBalanceDTO | null>(null);
  const [periodFilter, setPeriodFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [journalSearch, setJournalSearch] = useState("");
  const filteredJournals = useMemo(() => {
    const q = journalSearch.trim().toLowerCase();
    return journals.filter((j) => {
      if (statusFilter !== "all" && j.status !== statusFilter) return false;
      if (!q) return true;
      return (
        j.entry_no.toLowerCase().includes(q) ||
        (j.description || "").toLowerCase().includes(q) ||
        j.lines.some((ln) => `${ln.account_code ?? ""} ${ln.account_name ?? ""} ${ln.memo ?? ""}`.toLowerCase().includes(q))
      );
    });
  }, [journals, statusFilter, journalSearch]);
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const [localCreate, setLocalCreate] = useState(false);
  const linkedCreate = params.get("tab") === "journals" && params.get("entry") === "create";
  const showCreate = linkedCreate || localCreate;
  function setShowCreate(open: boolean) {
    if (linkedCreate && !open) {
      const next = new URLSearchParams(params);
      next.delete("entry");
      setParams(next, { replace: true });
    }
    setLocalCreate(open);
  }
  const [busy, setBusy] = useState(false);
  const [splitJournal, setSplitJournal] = useState<JournalEntryItem | null>(null);
  const requestedJournalId = Number(params.get("journalId")) || undefined;
  useRowArrowNav(filteredJournals, splitJournal, setSplitJournal, showCreate);

  const autoBalanceLine = (idx: number) => {
    setLines((prev) => {
      let otherDebitCents = 0n;
      let otherCreditCents = 0n;
      for (let i = 0; i < prev.length; i++) {
        if (i === idx) continue;
        otherDebitCents += lineBaseCents(prev[i].orig_debit, prev[i].exchange_rate);
        otherCreditCents += lineBaseCents(prev[i].orig_credit, prev[i].exchange_rate);
      }
      const diffCents = otherCreditCents - otherDebitCents;
      if (diffCents === 0n) return prev;
      const rate = prev[idx]?.exchange_rate || "1";
      return prev.map((x, i) => {
        if (i !== idx) return x;
        if (diffCents > 0n) {
          const origCents = baseCentsToOrigCents(diffCents, rate);
          return { ...x, orig_debit: formatCents(origCents, { grouped: false }), orig_credit: "0" };
        }
        const origCents = baseCentsToOrigCents(-diffCents, rate);
        return { ...x, orig_debit: "0", orig_credit: formatCents(origCents, { grouped: false }) };
      });
    });
  };

  // Create form state
  const [entryType, setEntryType] = useState<"manual" | "opening">("manual");
  const [entryDate, setEntryDate] = useState(() => localTodayISO());
  const [description, setDescription] = useState("");
  const [evidenceFileId, setEvidenceFileId] = useState<string>("");
  const [lines, setLines] = useState<DraftLineState[]>([
    { account_id: 0, party_id: "", currency_code: "CNY", orig_debit: "0", orig_credit: "0", exchange_rate: "1", memo: "" },
    { account_id: 0, party_id: "", currency_code: "CNY", orig_debit: "0", orig_credit: "0", exchange_rate: "1", memo: "" },
  ]);

  const loadBase = useCallback(async () => {
    try {
      const [ents, accs, pts, evs] = await Promise.all([
        l1Api.entities(),
        l2Api.accounts(),
        l1Api.parties(),
        l1Api.evidenceFiles(),
      ]);
      setEntities(ents);
      setAccounts(accs);
      setParties(pts);
      setEvidenceFiles(evs);
      if (ents.length > 0 && entityId === null) setEntityId(ents[0].id);
      if (accs.length >= 2) {
        setLines((prev) =>
          prev.map((ln, idx) =>
            ln.account_id === 0 ? { ...ln, account_id: accs[idx % accs.length].id } : ln,
          ),
        );
      }
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载基础账务字典失败");
    }
  }, [entityId, onNotify]);

  const ledgerReqRef = useRef(0);
  const loadLedger = useCallback(
    async (eid: number, pym: string) => {
      const reqId = ++ledgerReqRef.current;
      try {
        const [jlist, tb] = await Promise.all([
          l2Api.journals({ entity_id: eid, period_ym: pym || undefined }),
          l2Api.trialBalance(eid, pym || undefined),
        ]);
        if (reqId !== ledgerReqRef.current) return;
        setJournals(jlist);
        setSplitJournal(requestedJournalId ? jlist.find(j => j.id === requestedJournalId) ?? null : null);
        setTrialBalance(tb);
      } catch (err) {
        if (reqId === ledgerReqRef.current) {
          onNotify(err instanceof Error ? err.message : "加载凭证列表失败");
        }
      }
    },
    [onNotify, requestedJournalId],
  );

  useEffect(() => {
    void loadBase();
  }, [loadBase]);

  useEffect(() => {
    if (entityId !== null) void loadLedger(entityId, periodFilter);
  }, [entityId, periodFilter, loadLedger]);

  const draftTotals = useMemo(() => {
    let dCents = 0n;
    let cCents = 0n;
    for (const ln of lines) {
      dCents += lineBaseCents(ln.orig_debit, ln.exchange_rate);
      cCents += lineBaseCents(ln.orig_credit, ln.exchange_rate);
    }
    const diffCents = dCents - cCents;
    return {
      debit: formatCents(dCents, { grouped: false }),
      credit: formatCents(cCents, { grouped: false }),
      diff: formatCents(diffCents, { grouped: false }),
      balanced: diffCents === 0n && dCents > 0n,
    };
  }, [lines]);

  const handleCreateSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId) return;
    setBusy(true);
    try {
      const created = await l2Api.createJournal({
        entity_id: entityId,
        entry_date: entryDate,
        entry_type: entryType,
        description,
        evidence_file_id: evidenceFileId ? Number(evidenceFileId) : null,
        lines: lines.map((ln) => ({
          account_id: ln.account_id,
          party_id: ln.party_id ? Number(ln.party_id) : null,
          currency_code: ln.currency_code,
          orig_debit: ln.orig_debit || "0",
          orig_credit: ln.orig_credit || "0",
          exchange_rate: ln.exchange_rate || "1",
          memo: ln.memo,
        })),
      });
      onNotify(
        soloOwner
          ? `已创建草稿凭证 ${created.entry_no}，核对无误后可直接点击「直接过账」`
          : `已创建草稿凭证 ${created.entry_no}，请核对后点击「提交双人审批」`,
      );
      setDescription("");
      setShowCreate(false);
      await loadLedger(entityId, periodFilter);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建凭证失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">记账凭证</h1>
            {showAccountingDetail && trialBalance && (
              <span className={`pill ${trialBalance.balanced ? "pill-success" : "pill-danger"}`}>
                借 ¥{trialBalance.total_debit} / 贷 ¥{trialBalance.total_credit}
              </span>
            )}
          </div>
        </div>
        <div className="wos-header-actions">
          <input
            className="wos-input"
            style={{ width: 175 }}
            placeholder="搜索凭证号 / 摘要 / 科目"
            value={journalSearch}
            onChange={(e) => setJournalSearch(e.target.value)}
          />
          <button className="btn" onClick={() => navigate("/treasury/bank")}>银行流水</button>
          <button className="btn" onClick={() => setShowAccountingDetail(v => !v)}>{showAccountingDetail ? "简明视图" : "专业视图"}</button>
          <select
            className="wos-input"
            value={entityId ?? ""}
            onChange={(e) => setEntityId(Number(e.target.value))}
          >
            {entities.map((en) => (
              <option key={en.id} value={en.id}>
                {en.name}
              </option>
            ))}
          </select>
          <input
            className="wos-input"
            style={{ width: 125 }}
            placeholder="期间 YYYY-MM"
            value={periodFilter}
            onChange={(e) => setPeriodFilter(e.target.value)}
          />
          {showAccountingDetail && <button className="btn" onClick={() => setShowCreate(true)}>
            <PlusOutlined /> 新建凭证（手工/期初）
          </button>}
          <button
            className="btn btn-export"
            disabled={filteredJournals.length === 0}
            onClick={() => {
              const entName = entities.find((e) => e.id === entityId)?.name ?? "全部主体";
              downloadCsv(
                `记账凭证-${entName}-${periodFilter || "全部期间"}.csv`,
                ["凭证号", "日期", "期间", "类型", "状态", "摘要", "本位币借方", "本位币贷方", "分录明细"],
                filteredJournals.map((j) => [
                  j.entry_no,
                  j.entry_date,
                  j.period_ym,
                  j.entry_type,
                  j.id < 0 ? "柠檬云归档" : j.status === "posted" ? "已过账" : j.status === "reversed" ? "已红冲" : "草稿待审",
                  j.description,
                  j.total_base_debit,
                  j.total_base_credit,
                  j.lines
                    .map((ln) => `${ln.account_code ?? ""} ${ln.account_name ?? ""} ${Number(ln.base_debit) > 0 ? `借${ln.base_debit}` : `贷${ln.base_credit}`}`)
                    .join(" ; "),
                ]),
              );
              onNotify(`已导出 ${filteredJournals.length} 张凭证 CSV`);
            }}
          >
            导出 CSV ({filteredJournals.length})
          </button>
          <button className="btn" onClick={() => entityId && void loadLedger(entityId, periodFilter)}>
            <ReloadOutlined />
          </button>
        </div>
      </div>

      <div className="card" style={{ padding: "4px 12px", marginBottom: 8 }}>
        <FilterPresetsBar
          storageKey="workos.journals.filterPresets"
          onNotify={onNotify}
          current={{ periodFilter, statusFilter }}
          builtinPresets={(() => {
            const currentYm = localTodayISO().slice(0, 7);
            return [
              { id: "all", label: "全部", builtin: true, values: { periodFilter: "", statusFilter: "all" } },
              { id: "draft", label: "草稿待审", builtin: true, values: { periodFilter, statusFilter: "draft" } },
              { id: "posted", label: "已过账", builtin: true, values: { periodFilter, statusFilter: "posted" } },
              { id: "reversed", label: "已红冲", builtin: true, values: { periodFilter, statusFilter: "reversed" } },
              { id: "this-month", label: "本月", builtin: true, values: { periodFilter: currentYm, statusFilter: "all" } },
            ];
          })()}
          onApply={(v) => {
            setPeriodFilter(typeof v.periodFilter === "string" ? v.periodFilter : "");
            setStatusFilter(typeof v.statusFilter === "string" && v.statusFilter ? v.statusFilter : "all");
          }}
        />
      </div>

      <Modal open={showCreate} title="新建凭证（手工 / 期初）" footer={null} onCancel={() => setShowCreate(false)} width={940}>
          <form onSubmit={(e) => void handleCreateSubmit(e)} style={{ marginTop: 8 }}>
            <div style={{ display: "grid", gridTemplateColumns: "180px 160px 1fr 260px", gap: 10, marginBottom: 12 }}>
              <select
                className="wos-input"
                value={entryType}
                onChange={(e) => setEntryType(e.target.value as "manual" | "opening")}
              >
                <option value="manual">手工调整凭证 (manual)</option>
                <option value="opening">规范期初单据 (opening·必挂原件)</option>
              </select>
              <input
                type="date"
                className="wos-input"
                value={entryDate}
                onChange={(e) => setEntryDate(e.target.value)}
                required
              />
              <input
                className="wos-input"
                placeholder="凭证摘要（如：2026-12 规范期初银行余额建账 / 费用重分类）"
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                required
              />
              <select
                className="wos-input"
                value={evidenceFileId}
                onChange={(e) => setEvidenceFileId(e.target.value)}
                required={entryType === "opening"}
              >
                <option value="">
                  {entryType === "opening" ? "* 请选择真实期初原件（必选）" : "关联原始凭证（可选）"}
                </option>
                {evidenceFiles.map((f) => (
                  <option key={f.id} value={f.id}>
                    #{f.id} · {f.original_filename}
                  </option>
                ))}
              </select>
            </div>

            <div className="wos-table-wrap" style={{ marginBottom: 12 }}>
              <table className="wos-table">
                <thead>
                  <tr>
                    <th>会计科目</th>
                    <th>往来单位（可选）</th>
                    <th>币种</th>
                    <th>汇率 (8位)</th>
                    <th>原币借方</th>
                    <th>原币贷方</th>
                    <th>行摘要</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {lines.map((ln, idx) => (
                    <tr key={idx}>
                      <td>
                        <select
                          className="wos-input"
                          value={ln.account_id}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, account_id: Number(e.target.value) } : x)),
                            )
                          }
                        >
                          {accounts.map((a) => (
                            <option key={a.id} value={a.id}>
                              {a.code} {a.name}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        <select
                          className="wos-input"
                          style={{ maxWidth: 160 }}
                          value={ln.party_id}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, party_id: e.target.value } : x)),
                            )
                          }
                        >
                          <option value="">无往来</option>
                          {parties.slice(0, 120).map((p) => (
                            <option key={p.id} value={p.id}>
                              {p.name}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td>
                        人民币
                      </td>
                      <td>
                        1
                      </td>
                      <td>
                        <input
                          className="wos-input mono"
                          style={{ width: 110 }}
                          title="按 = 一键找平差额"
                          value={ln.orig_debit}
                          onKeyDown={(e) => {
                            if (e.key === "=") {
                              e.preventDefault();
                              autoBalanceLine(idx);
                            }
                          }}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, orig_debit: e.target.value } : x)),
                            )
                          }
                        />
                      </td>
                      <td>
                        <input
                          className="wos-input mono"
                          style={{ width: 110 }}
                          title="按 = 一键找平差额"
                          value={ln.orig_credit}
                          onKeyDown={(e) => {
                            if (e.key === "=") {
                              e.preventDefault();
                              autoBalanceLine(idx);
                            }
                          }}
                          onChange={(e) =>
                            setLines((prev) =>
                              prev.map((x, i) => (i === idx ? { ...x, orig_credit: e.target.value } : x)),
                            )
                          }
                        />
                      </td>
                      <td>
                        <input
                          className="wos-input"
                          value={ln.memo}
                          onChange={(e) =>
                            setLines((prev) => prev.map((x, i) => (i === idx ? { ...x, memo: e.target.value } : x)))
                          }
                        />
                      </td>
                      <td>
                        {lines.length > 2 && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setLines((prev) => prev.filter((_, i) => i !== idx))}
                          >
                            <DeleteOutlined />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() =>
                    setLines((prev) => [
                      ...prev,
                      {
                        account_id: accounts[0]?.id ?? 0,
                        party_id: "",
                        currency_code: "CNY",
                        orig_debit: "0",
                        orig_credit: "0",
                        exchange_rate: "1",
                        memo: "",
                      },
                    ])
                  }
                >
                  <PlusOutlined /> 增加分录行
                </button>
                <span className={`pill ${draftTotals.balanced ? "pill-success" : "pill-warning"}`}>
                  本位币借方 ¥{draftTotals.debit} / 贷方 ¥{draftTotals.credit}（差额 {draftTotals.diff}）
                </span>
                <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  提示：金额框按 = 一键找平
                </span>
              </div>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                保存草稿凭证
              </button>
            </div>
          </form>
      </Modal>

      <SplitDetailLayout
        open={!!splitJournal}
        storageKey="workos.journals.splitHeight"
        onClose={() => setSplitJournal(null)}
        title={
          splitJournal ? (
            <Space size={8} wrap>
              <span>凭证详情</span>
              <span className="mono">{splitJournal.entry_no}</span>
              <Tag color={splitJournal.status === "posted" ? "success" : splitJournal.status === "reversed" ? "default" : "warning"}>
                {splitJournal.id < 0 ? "柠檬云归档" : splitJournal.status === "posted" ? "已过账" : splitJournal.status === "reversed" ? "已红冲" : "待审核"}
              </Tag>
              <span style={{ fontWeight: 400, color: "#64748b" }}>
                {splitJournal.entry_date} · ¥{splitJournal.total_base_debit}
              </span>
            </Space>
          ) : "凭证分录预览"
        }
        extra={
          splitJournal && showAccountingDetail && (
            <Space size={6} wrap>
              <Button size="small" onClick={() => navigate("/treasury/invoices-in")}>联查进项发票</Button>
              <Button size="small" onClick={() => navigate("/treasury/invoices-out")}>联查销项发票</Button>
              <Button size="small" onClick={() => navigate("/treasury/bank")}>联查银行流水</Button>
              <Button size="small" onClick={() => navigate("/yct/accounting?tab=monthly-bookkeep")}>联查智能做账</Button>
              {splitJournal.evidence_file_id && (
                <a href={`/api/v1/evidence/files/${splitJournal.evidence_file_id}/download`} target="_blank" rel="noreferrer">
                  下载原件 #{splitJournal.evidence_file_id}
                </a>
              )}
            </Space>
          )
        }
        detail={
          splitJournal && (
            <Space direction="vertical" size={8} style={{ display: "flex" }}>
              <div>
                <strong>{showAccountingDetail ? splitJournal.description || "无摘要" : readableJournalDescription(splitJournal.description || "")}</strong>
                <div className="cell-sub">凭证号 {splitJournal.entry_no} · {splitJournal.entry_date}</div>
                {splitJournal.status === "posted" && <div className="cell-sub">已记账，记录已锁定。</div>}
              </div>
              {showAccountingDetail && <>
              <Descriptions size="small" column={4} bordered>
                <Descriptions.Item label="凭证号">{splitJournal.entry_no}</Descriptions.Item>
                <Descriptions.Item label="日期 / 期间">{splitJournal.entry_date}（{splitJournal.period_ym}）</Descriptions.Item>
                <Descriptions.Item label="类型">{splitJournal.entry_type}</Descriptions.Item>
                <Descriptions.Item label="本位币合计">
                  <strong>借 ¥{splitJournal.total_base_debit} / 贷 ¥{splitJournal.total_base_credit}</strong>
                </Descriptions.Item>
                <Descriptions.Item label="摘要" span={4}>{splitJournal.description}</Descriptions.Item>
              </Descriptions>
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={splitJournal.lines}
                columns={[
                  { title: "行号", dataIndex: "line_no", width: 56 },
                  { title: "科目", width: 220, render: (_: unknown, ln: JournalEntryItem["lines"][number]) => `${ln.account_code} ${ln.account_name}` },
                  { title: "往来单位", dataIndex: "party_name", width: 150, render: (v?: string | null) => v || "—" },
                  { title: "币种", dataIndex: "currency_code", width: 64 },
                  { title: "借方 (本位币)", dataIndex: "base_debit", align: "right", width: 120, render: (v: string) => Number(v) > 0 ? <strong>¥{v}</strong> : "—" },
                  { title: "贷方 (本位币)", dataIndex: "base_credit", align: "right", width: 120, render: (v: string) => Number(v) > 0 ? <strong>¥{v}</strong> : "—" },
                  { title: "行摘要", dataIndex: "memo", render: (v?: string | null) => v || "—" },
                ]}
              />
              </>}
              {!showAccountingDetail && <Button size="small" onClick={() => setShowAccountingDetail(true)}>查看会计分录</Button>}
            </Space>
          )
        }
      >
        {({ bottomHeight }) => (
      <div className="card">
        <div className="wos-table-wrap" style={{ maxHeight: `calc(100vh - ${220 + bottomHeight}px)`, overflow: "auto" }}>
          <table className="wos-table">
            <thead>
              <tr>
                <th>凭证号 / 日期 / 类型</th>
                <th>业务摘要</th>
                <th className="align-right">凭证金额</th>
                <th>状态</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {filteredJournals.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted)", padding: 28 }}>
                    当前条件下暂无记账凭证（真实起账前保持干净空账；可先在「科目体系与期间」开启账期后录入规范期初单据）
                  </td>
                </tr>
              ) : (
                filteredJournals.map((je) => (
                  <tr
                    key={je.id}
                    onClick={() => setSplitJournal(je)}
                    style={splitJournal?.id === je.id ? { background: "#e8f2ff", cursor: "pointer" } : { cursor: "pointer" }}
                  >
                    <td>
                      <div className="cell-primary mono">{je.entry_no}</div>
                      <div className="cell-sub mono">
                        {je.entry_date} · {({manual:"手工",auto:"自动",opening:"期初",reversal:"冲销"} as Record<string,string>)[je.entry_type]??je.entry_type}
                      </div>
                      {showAccountingDetail && je.evidence_file_id && (
                        <div className="cell-sub">
                          <a href={`/api/v1/evidence/files/${je.evidence_file_id}/download`} target="_blank" rel="noreferrer">
                            关联原件 #{je.evidence_file_id}
                          </a>
                        </div>
                      )}
                    </td>
                    <td>
                      <div style={{ fontWeight: 600, marginBottom: 4 }}>{showAccountingDetail ? je.description : readableJournalDescription(je.description || "")}</div>
                      <div className="cell-sub">点击查看凭证</div>
                    </td>
                    <td className="align-right mono-num">
                      <div>¥{je.total_base_debit}</div>
                      {Number(je.total_base_debit)!==Number(je.total_base_credit)&&<div>贷 ¥{je.total_base_credit} · 不平衡</div>}
                    </td>
                    <td>
                      <span
                        className={`pill ${
                          je.status === "posted" ? "pill-success" : je.status === "reversed" ? "pill-neutral" : "pill-warning"
                        }`}
                      >
                        {je.id < 0 ? "柠檬云归档" : je.status === "posted" ? "已过账" : je.status === "reversed" ? "已红冲" : "待审核"}
                      </span>
                    </td>
                    <td className="align-right">
                      <div style={{ display: "inline-flex", gap: 6 }} onClick={e => e.stopPropagation()}>
                        {je.status === "draft" && (
                          <>
                            {soloOwner ? (
                              <button
                                className="btn btn-sm btn-primary"
                                disabled={busy}
                                onClick={async () => {
                                  setBusy(true);
                                  try {
                                    const posted = await l2Api.postJournal(je.id);
                                    onNotify(`凭证 ${posted.entry_no} 已直接过账`);
                                    if (entityId) await loadLedger(entityId, periodFilter);
                                  } catch (err) {
                                    onNotify(err instanceof Error ? err.message : "直接过账失败");
                                  } finally {
                                    setBusy(false);
                                  }
                                }}
                              >
                                直接过账
                              </button>
                            ) : (
                              <button
                                className="btn btn-sm btn-primary"
                                disabled={busy}
                                onClick={async () => {
                                  setBusy(true);
                                  try {
                                    const req = await l2Api.submitJournalApproval(je.id, "核对借贷平衡，提交双人复核过账");
                                    onNotify(`已提交审批 ${req.request_no}，请由另一位复核人在「双人审批与关账」批准`);
                                    if (entityId) await loadLedger(entityId, periodFilter);
                                  } catch (err) {
                                    onNotify(err instanceof Error ? err.message : "提交审批失败");
                                  } finally {
                                    setBusy(false);
                                  }
                                }}
                              >
                                提交双人审批
                              </button>
                            )}
                            <button
                              className="btn btn-sm"
                              disabled={busy}
                              onClick={async () => {
                                setBusy(true);
                                try {
                                  await l2Api.deleteDraftJournal(je.id);
                                  onNotify(`已删除草稿凭证 ${je.entry_no}`);
                                  if (entityId) await loadLedger(entityId, periodFilter);
                                } catch (err) {
                                  onNotify(err instanceof Error ? err.message : "删除草稿失败");
                                } finally {
                                  setBusy(false);
                                }
                              }}
                            >
                              <DeleteOutlined />
                            </button>
                          </>
                        )}
                        {showAccountingDetail && je.id > 0 && je.status === "posted" && (
                          <button
                            className="btn btn-sm"
                            disabled={busy}
                            onClick={() => {
                              let draftReason = "";
                              Modal.confirm({
                                title: `确认红字冲销凭证 ${je.entry_no}？`,
                                okText: "确认冲销",
                                cancelText: "取消",
                                okButtonProps: { danger: true },
                                content: (
                                  <div style={{ marginTop: 8 }}>
                                    <p style={{ marginBottom: 8 }}>关联核销将同步撤回，请填写冲销原因：</p>
                                    <Input
                                      autoFocus
                                      placeholder="请输入冲销原因"
                                      onChange={(e) => { draftReason = e.target.value; }}
                                    />
                                  </div>
                                ),
                                onOk: async () => {
                                  const reason = draftReason.trim();
                                  if (!reason) {
                                    onNotify("请填写红字冲销原因");
                                    return Promise.reject();
                                  }
                                  setBusy(true);
                                  try {
                                    const rev = await l2Api.reverseJournal(je.id, je.entry_date, reason);
                                    onNotify(`已生成红冲凭证 ${rev.entry_no}，原凭证已标记为已红冲`);
                                    if (entityId) await loadLedger(entityId, periodFilter);
                                  } catch (err) {
                                    onNotify(err instanceof Error ? err.message : "红冲失败");
                                  } finally {
                                    setBusy(false);
                                  }
                                },
                              });
                            }}
                          >
                            <RollbackOutlined /> 红字冲销
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
        )}
      </SplitDetailLayout>
    </div>
  );
}

// ============================================================================
// 3. 应收应付核销 (/ledger/subledger)
// ============================================================================
export function SubledgerPage({ onNotify }: LedgerPageProps) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | null>(null);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [queryParams] = useSearchParams();
  const requestedEntity = Number(queryParams.get("entity_id"));
  const [items, setItems] = useState<SubledgerItemDTO[]>([]);
  const [undo, setUndo] = useState<SubledgerSettlementDTO | null>(null);
  const [undoReason, setUndoReason] = useState("");
  const [undoDate, setUndoDate] = useState("");
  const [settlements, setSettlements] = useState<SubledgerSettlementDTO[]>([]);
  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [showCreate, setShowCreate] = useState(false);
  const [settlingItem, setSettlingItem] = useState<SubledgerItemDTO | null>(null);
  const [busy, setBusy] = useState(false);

  // Create form
  const [itemType, setItemType] = useState<SubledgerItemDTO["item_type"]>("ar");
  const [partyId, setPartyId] = useState<number>(0);
  const [docDate, setDocDate] = useState(() => localTodayISO());
  const [origAmount, setOrigAmount] = useState("");
  const [memo, setMemo] = useState("");
  const [autoPostJe, setAutoPostJe] = useState(true);

  // Settle form
  const [settleDate, setSettleDate] = useState(() => localTodayISO());
  const [settleAmt, setSettleAmt] = useState("");
  const [settleMemo, setSettleMemo] = useState("");

  const loadBase = useCallback(async () => {
    try {
      const [ents, pts] = await Promise.all([l1Api.entities(), l1Api.parties()]);
      setEntities(ents);
      setParties(pts);
      if (ents.length > 0 && entityId === null) setEntityId(ents.find(e => e.id === requestedEntity)?.id ?? ents[0].id);

    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载往来基础数据失败");
    }
  }, [entityId, onNotify, requestedEntity]);

  const subledgerReqRef = useRef(0);
  const loadSubledger = useCallback(
    async (eid: number) => {
      const reqId = ++subledgerReqRef.current;
      try {
        const [its, stls] = await Promise.all([
          l2Api.subledgerItems({ entity_id: eid }),
          l2Api.settlements(eid),
        ]);
        if (reqId !== subledgerReqRef.current) return;
        setItems(its);
        setSettlements(stls);
      } catch (err) {
        if (reqId === subledgerReqRef.current) {
          onNotify(err instanceof Error ? err.message : "加载往来子账失败");
        }
      }
    },
    [onNotify],
  );

  useEffect(() => {
    void loadBase();
  }, [loadBase]);

  useEffect(() => {
    if (entityId !== null) void loadSubledger(entityId);
  }, [entityId, loadSubledger]);

  const validParties = useMemo(
    () => parties.filter(p => p.is_active && (p.entity_id == null || p.entity_id === entityId)),
    [parties, entityId],
  );
  useEffect(() => {
    if (!validParties.some(p => p.id === partyId)) setPartyId(validParties[0]?.id ?? 0);
  }, [validParties, partyId]);

  const [subSearch, setSubSearch] = useState("");
  const [onlyOpenSub, setOnlyOpenSub] = useState(false);

  const filteredItems = useMemo(() => {
    const q = subSearch.trim().toLowerCase();
    return items.filter((i) => {
      if (typeFilter !== "all" && i.item_type !== typeFilter) return false;
      if (onlyOpenSub && i.status !== "open" && i.status !== "partial") return false;
      if (!q) return true;
      return (
        i.item_no.toLowerCase().includes(q) ||
        (i.party_name || "").toLowerCase().includes(q) ||
        (i.memo || "").toLowerCase().includes(q)
      );
    });
  }, [items, typeFilter, onlyOpenSub, subSearch]);

  const subledgerKpis = useMemo(() => {
    const openRows = items.filter((i) => i.status === "open" || i.status === "partial");
    return {
      arOpen: formatCents(sumCents(openRows.filter((i) => i.item_type === "ar").map((i) => i.remaining_base_amount))),
      apOpen: formatCents(sumCents(openRows.filter((i) => i.item_type === "ap").map((i) => i.remaining_base_amount))),
      empOpen: formatCents(sumCents(openRows.filter((i) => i.item_type === "employee_ap").map((i) => i.remaining_base_amount))),
      openCount: openRows.length,
    };
  }, [items]);

  const handleCreateItem = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || !validParties.some(p => p.id === partyId)) return onNotify("请选择本主体的往来单位");
    setBusy(true);
    try {
      const created = await l2Api.createSubledgerItem({
        item_type: itemType,
        entity_id: entityId,
        party_id: partyId,
        doc_date: docDate,
        currency_code: "CNY",
        orig_amount: origAmount,
        exchange_rate: "1",
        memo,
        auto_post_journal: autoPostJe,
      });
      onNotify(`已登记往来子账 ${created.item_no}（本位币 ¥${created.base_amount}）`);
      setOrigAmount("");
      setMemo("");
      setShowCreate(false);
      await loadSubledger(entityId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "登记往来失败");
    } finally {
      setBusy(false);
    }
  };

  const handleSettle = async (e: FormEvent) => {
    e.preventDefault();
    if (!settlingItem || !entityId) return;
    setBusy(true);
    try {
      const stl = await l2Api.settleSubledgerItem(settlingItem.id, {
        settlement_date: settleDate,
        settled_orig_amount: settleAmt,
        settlement_rate: "1",
        memo: settleMemo,
      });
      onNotify(
        `核销完成 ${stl.settlement_no}，金额 ¥${stl.bank_base_amount}`,
      );
      setSettlingItem(null);
      await loadSubledger(entityId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "核销失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">应收应付与核销</h1>
          </div>
        </div>
        <div className="wos-header-actions">
          <select className="wos-input" value={entityId ?? ""} onChange={(e) => setEntityId(Number(e.target.value))}>
            {entities.map((en) => (
              <option key={en.id} value={en.id}>
                {en.name}
              </option>
            ))}
          </select>
          <button
            className="btn btn-export"
            disabled={filteredItems.length === 0}
            onClick={() => {
              const entName = entities.find((e) => e.id === entityId)?.name ?? "全部主体";
              const typeMap: Record<string, string> = {
                ar: "应收",
                ap: "应付",
                employee_ap: "员工应付",
                advance_in: "预收",
                advance_out: "预付",
              };
              const stMap: Record<string, string> = {
                open: "未核销",
                partial: "部分核销",
                settled: "已结清",
                void: "已作废",
              };
              downloadCsv(
                `往来子账-${entName}-${localTodayISO()}.csv`,
                ["子账编号", "往来类型", "往来单位", "单据日期", "币种", "原币金额", "已核销", "未核销余额", "本位币金额", "状态", "备注"],
                filteredItems.map((it) => [
                  it.item_no,
                  typeMap[it.item_type] ?? it.item_type,
                  it.party_name ?? `#${it.party_id}`,
                  it.doc_date,
                  it.currency_code,
                  it.orig_amount,
                  it.settled_orig_amount,
                  it.remaining_orig_amount,
                  it.base_amount,
                  stMap[it.status] ?? it.status,
                  it.memo,
                ]),
              );
              onNotify(`已导出 ${filteredItems.length} 条往来子账 CSV`);
            }}
          >
            导出 CSV ({filteredItems.length})
          </button>
          <button className="btn btn-primary" onClick={() => setShowCreate(true)}>
            <PlusOutlined /> 登记往来子账
          </button>
          <button className="btn" onClick={() => entityId && void loadSubledger(entityId)}>
            <ReloadOutlined />
          </button>
        </div>
      </div>

      <Modal open={!!undo} title="冲销核销记录" okText="确认冲销" confirmLoading={busy}
        okButtonProps={{ disabled: !undoReason.trim() || !undoDate }}
        onCancel={() => setUndo(null)} onOk={async () => {
          if (!undo?.journal_entry_id || busy) return;
          setBusy(true);
          try {
            const rev = await l2Api.reverseJournal(undo.journal_entry_id, undoDate, undoReason.trim());
            setUndo(null);
            onNotify(`已冲销，凭证 ${rev.entry_no}。请核对恢复的余额后重新核销。`);
            await loadSubledger(undo.entity_id);
          } catch (err) { onNotify(err instanceof Error ? err.message : "冲销失败"); }
          finally { setBusy(false); }
        }}>
        <p>{undo?.settlement_no} · 恢复未核销余额 {undo?.currency_code} {undo?.settled_orig_amount}。关联银行流水将退回待认领，原凭证保留。</p>
        <label>冲销日期 <input type="date" min={undo?.settlement_date} value={undoDate} onChange={e => setUndoDate(e.target.value)} /></label>
        <textarea aria-label="冲销原因" placeholder="请填写冲销原因" style={{width:"100%",marginTop:12}} value={undoReason} onChange={e => setUndoReason(e.target.value)} />
      </Modal>
      <Modal open={showCreate} title="登记往来子账" footer={null} onCancel={() => setShowCreate(false)} width={760}>
          <form onSubmit={(e) => void handleCreateItem(e)} style={{ display: "grid", gridTemplateColumns: "repeat(2, 1fr)", gap: 10, marginTop: 8 }}>
            <select className="wos-input" value={itemType} onChange={(e) => setItemType(e.target.value as SubledgerItemDTO["item_type"])}>
              <option value="ar">应收账款 (AR)</option>
              <option value="ap">应付账款 (AP)</option>
              <option value="employee_ap">员工个人垫付应付</option>
              <option value="advance_in">预收账款</option>
              <option value="advance_out">预付账款</option>
            </select>
            <select className="wos-input" value={partyId} onChange={(e) => setPartyId(Number(e.target.value))}>
              {validParties.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <input type="date" className="wos-input" value={docDate} onChange={(e) => setDocDate(e.target.value)} required />
            <div style={{ display: "flex", gap: 6 }}>
              <span>人民币</span>
              <input
                className="wos-input mono"
                placeholder="金额（元）"
                value={origAmount}
                onChange={(e) => setOrigAmount(e.target.value)}
                required
              />
            </div>

            <input
              className="wos-input"
              style={{ gridColumn: "span 2" }}
              placeholder="业务备注"
              value={memo}
              onChange={(e) => setMemo(e.target.value)}
            />
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <label style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 5 }}>
                <input type="checkbox" checked={autoPostJe} onChange={(e) => setAutoPostJe(e.target.checked)} />
                联动建账凭证
              </label>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                保存
              </button>
            </div>
          </form>
      </Modal>

      <Modal
        open={!!settlingItem}
        title={settlingItem ? `核销 ${settlingItem.item_no}（${settlingItem.party_name} · 未核销 ${settlingItem.remaining_orig_amount} ${settlingItem.currency_code} / 记账汇率 ${settlingItem.exchange_rate}）` : ""}
        footer={null}
        onCancel={() => setSettlingItem(null)}
        width={620}
      >
        {settlingItem && (
          <form onSubmit={(e) => void handleSettle(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
            <input type="date" className="wos-input" value={settleDate} onChange={(e) => setSettleDate(e.target.value)} required />
            <input
              className="wos-input mono"
              placeholder="本次核销金额（元）"
              value={settleAmt}
              onChange={(e) => setSettleAmt(e.target.value)}
              required
            />

            <input
              className="wos-input"
              placeholder="核销备注"
              value={settleMemo}
              onChange={(e) => setSettleMemo(e.target.value)}
            />
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
              <button type="button" className="btn" onClick={() => setSettlingItem(null)}>
                取消
              </button>
              <button type="submit" className="btn btn-emerald" disabled={busy}>
                确认核销并自动过账
              </button>
            </div>
          </form>
        )}
      </Modal>

      <div className="kpi-grid-4" style={{ marginBottom: 14 }}>
        <div className="card kpi-card">
          <div className="kpi-top"><span>未核销应收 AR</span></div>
          <div className="kpi-value mono-num" style={{ color: "var(--wos-income-text)" }}>¥ {subledgerKpis.arOpen}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>未核销应付 AP</span></div>
          <div className="kpi-value mono-num" style={{ color: "var(--wos-cost-text)" }}>¥ {subledgerKpis.apOpen}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>待付员工报销</span></div>
          <div className="kpi-value mono-num">¥ {subledgerKpis.empOpen}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>未结清笔数</span></div>
          <div className="kpi-value mono-num">{subledgerKpis.openCount}</div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head" style={{ flexWrap: "wrap", gap: 8 }}>
          <div className="section-card-title">往来子账 ({filteredItems.length})</div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <input
              className="wos-input"
              style={{ width: 175 }}
              placeholder="搜索单号 / 单位 / 备注"
              value={subSearch}
              onChange={(e) => setSubSearch(e.target.value)}
            />
            <button
              className={`btn btn-sm ${onlyOpenSub ? "btn-primary" : ""}`}
              onClick={() => setOnlyOpenSub((v) => !v)}
            >
              仅看未结清
            </button>
            {[
              ["all", "全部"],
              ["ar", "应收"],
              ["ap", "应付"],
              ["employee_ap", "垫付"],
              ["advance_in", "预收"],
              ["advance_out", "预付"],
            ].map(([k, label]) => (
              <button key={k} className={`btn btn-sm ${typeFilter === k ? "btn-primary" : ""}`} onClick={() => setTypeFilter(k)}>
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>往来单号 / 类型</th>
                <th>往来单位 / 控制科目</th>
                <th>原币金额 / 汇率</th>
                <th className="align-right">未核销余额 (原币 / 本位币)</th>
                <th>状态</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {filteredItems.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>
                    暂无往来子账记录
                  </td>
                </tr>
              ) : (
                filteredItems.map((it) => (
                  <tr key={it.id}>
                    <td>
                      <div className="cell-primary mono">{it.item_no}</div>
                      <div className="cell-sub">
                        {SUBLEDGER_TYPE_LABELS[it.item_type] || it.item_type} · {it.doc_date}
                      </div>
                    </td>
                    <td>
                      <div className="cell-primary">{it.party_name}</div>
                      <div className="cell-sub mono">
                        {it.account_code} {it.account_name}
                      </div>
                    </td>
                    <td className="mono">
                      {it.currency_code} {it.orig_amount}
                      <div className="cell-sub">汇率 {it.exchange_rate} · 账面 ¥{it.base_amount}</div>
                    </td>
                    <td className="align-right mono-num">
                      <div>
                        {it.currency_code} {it.remaining_orig_amount}
                      </div>
                      <div className="cell-sub">¥{it.remaining_base_amount}</div>
                    </td>
                    <td>
                      <span
                        className={`pill ${
                          it.status === "settled" ? "pill-success" : it.status === "partial" ? "pill-info" : "pill-warning"
                        }`}
                      >
                        {it.status === "settled" ? "已结清" : it.status === "partial" ? "部分核销" : it.status === "cancelled" ? "已取消" : "未核销"}
                      </span>
                    </td>
                    <td className="align-right">
                      {(it.status === "open" || it.status === "partial") && it.currency_code === "CNY" && (
                        <button
                          className="btn btn-sm btn-primary"
                          onClick={() => {
                            setSettlingItem(it);
                            setSettleAmt(it.remaining_orig_amount);
                            setSettleMemo("");
                          }}
                        >
                          核销
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">核销记录 ({settlements.length})</div>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>核销单号 / 日期</th>
                <th className="align-right">核销原币</th>
                <th className="align-right">核销汇率</th>
                <th className="align-right">账面本位币</th>
                <th className="align-right">银行实收/付本位币</th>
                <th className="align-right">凭证状态</th>
              </tr>
            </thead>
            <tbody>
              {settlements.length === 0 ? (
                <tr>
                  <td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)", padding: 20 }}>
                    暂无核销流水
                  </td>
                </tr>
              ) : (
                settlements.map((s) => (
                  <tr key={s.id}>
                    <td className="mono">
                      {s.settlement_no} · {s.settlement_date}
                    </td>
                    <td className="align-right mono-num">
                      {s.currency_code} {s.settled_orig_amount}
                    </td>
                    <td className="align-right mono">{s.settlement_rate}</td>
                    <td className="align-right mono-num">¥{s.book_base_amount}</td>
                    <td className="align-right mono-num">¥{s.bank_base_amount}</td>
                    <td className="align-right">
                      {s.journal_status === "reversed" ? "已冲销" : s.journal_status === "posted" ? "已过账" : "待核对"}
                      {s.journal_status === "posted" && !!s.journal_entry_id && <Button type="link" size="small" disabled={busy}
                        onClick={() => { setUndo(s); setUndoDate(s.settlement_date); setUndoReason(""); }}>冲销核销</Button>}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

// ============================================================================
// 4. 科目体系与期间 (/ledger/accounts)
// ============================================================================
export function AccountsAndPeriodsPage({ onNotify, onNavigate }: LedgerPageProps) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | null>(null);
  const [periods, setPeriods] = useState<AccountingPeriodItem[]>([]);
  const [accounts, setAccounts] = useState<AccountItem[]>([]);
  const [tb, setTb] = useState<TrialBalanceDTO | null>(null);
  const [catFilter, setCatFilter] = useState("all");

  // New period form
  const [newYm, setNewYm] = useState(() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}`; });
  const [isOpening, setIsOpening] = useState(false);

  // New account form
  const [showAccForm, setShowAccForm] = useState(false);
  const [accCode, setAccCode] = useState("");
  const [accName, setAccName] = useState("");
  const [accCat, setAccCat] = useState<AccountItem["category"]>("expense");
  const [accSide, setAccSide] = useState<"debit" | "credit">("debit");
  const [busy, setBusy] = useState(false);
  const entityLedgerReqRef = useRef(0);

  const loadData = useCallback(async () => {
    try {
      const [ents, accs] = await Promise.all([l1Api.entities(), l2Api.accounts()]);
      setEntities(ents);
      setAccounts(accs);
      if (ents.length > 0 && entityId === null) setEntityId(ents[0].id);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载科目与主体失败");
    }
  }, [entityId, onNotify]);

  const loadEntityLedger = useCallback(
    async (eid: number) => {
      const reqId = ++entityLedgerReqRef.current;
      try {
        const [ps, trial] = await Promise.all([l2Api.periods(eid), l2Api.trialBalance(eid)]);
        if (reqId !== entityLedgerReqRef.current) return;
        setPeriods(ps);
        setTb(trial);
      } catch (err) {
        if (reqId === entityLedgerReqRef.current) {
          onNotify(err instanceof Error ? err.message : "加载会计期间失败");
        }
      }
    },
    [onNotify],
  );

  useEffect(() => {
    void loadData();
  }, [loadData]);

  useEffect(() => {
    if (entityId !== null) void loadEntityLedger(entityId);
  }, [entityId, loadEntityLedger]);

  const tbByAcc = useMemo(() => {
    const map = new Map<number, { d: string; c: string; net: string }>();
    for (const r of tb?.rows || []) {
      map.set(r.account_id, { d: r.debit_total, c: r.credit_total, net: r.net_balance });
    }
    return map;
  }, [tb]);

  const [accSearch, setAccSearch] = useState("");
  const filteredAccounts = useMemo(() => {
    const q = accSearch.trim().toLowerCase();
    return accounts.filter((a) => {
      if (catFilter !== "all" && a.category !== catFilter) return false;
      if (!q) return true;
      return a.code.toLowerCase().includes(q) || a.name.toLowerCase().includes(q);
    });
  }, [accounts, catFilter, accSearch]);

  const handleOpenPeriod = async (e: FormEvent) => {
    e.preventDefault();
    if (!entityId || busy) return;
    setBusy(true);
    try {
      const p = await l2Api.createPeriod({ entity_id: entityId, period_ym: newYm, is_opening: isOpening });
      onNotify(`已开启会计期间 ${p.period_ym}`);
      await loadEntityLedger(entityId);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "开启期间失败");
    } finally {
      setBusy(false);
    }
  };

  const handleCreateAccount = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    try {
      const a = await l2Api.createAccount({
        code: accCode,
        name: accName,
        category: accCat,
        normal_side: accSide,
      });
      onNotify(`已新增会计科目 ${a.code} ${a.name}`);
      setAccCode("");
      setAccName("");
      setShowAccForm(false);
      await loadData();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "新增科目失败");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">科目与会计期间</h1>
            <span className="pill pill-success">{accounts.length} 个科目</span>
          </div>
        </div>
        <div className="wos-header-actions">
          <select className="wos-input" value={entityId ?? ""} onChange={(e) => setEntityId(Number(e.target.value))}>
            {entities.map((en) => (
              <option key={en.id} value={en.id}>
                {en.name}
              </option>
            ))}
          </select>
          <button className="btn btn-primary" onClick={() => setShowAccForm(true)}>
            <PlusOutlined /> 新增自定义科目
          </button>
        </div>
      </div>

      {/* Periods Management Card */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="section-card-head">
          <div className="section-card-title">会计期间与账期锁 ({periods.length})</div>
          <form onSubmit={(e) => void handleOpenPeriod(e)} style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <input
              className="wos-input mono"
              type="month"
              style={{ width: 165 }}
              placeholder="YYYY-MM"
              pattern="\d{4}-\d{2}"
              value={newYm}
              onChange={(e) => setNewYm(e.target.value)}
              required
            />
            <label style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 4 }}>
              <input type="checkbox" checked={isOpening} onChange={(e) => setIsOpening(e.target.checked)} />
              起账期初期间
            </label>
            <button type="submit" className="btn btn-sm btn-primary" disabled={busy}>
              {busy ? "提交中..." : "开启新账期"}
            </button>
          </form>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>会计期间</th>
                <th>期初标记</th>
                <th>锁定状态</th>
                <th>关账锁定时间</th>
                <th className="align-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {periods.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted)", padding: 20 }}>
                    当前主体尚未开启会计期间，可在右上角输入如 2026-12 开启账期
                  </td>
                </tr>
              ) : (
                periods.map((p) => (
                  <tr key={p.id}>
                    <td className="cell-primary mono">{p.period_ym}</td>
                    <td>{p.is_opening ? <span className="pill pill-info">期初起账期</span> : "常规期间"}</td>
                    <td>
                      <span
                        className={`pill ${
                          p.status === "closed" ? "pill-neutral" : p.status === "closing_pending" ? "pill-warning" : "pill-success"
                        }`}
                      >
                        {p.status === "closed" ? "已硬关账锁定" : p.status === "closing_pending" ? "关账审批中" : "开放可记账"}
                      </span>
                    </td>
                    <td className="mono">{p.locked_at ? new Date(p.locked_at).toLocaleString("zh-CN") : "—"}</td>
                    <td className="align-right">
                      {onNavigate && (
                        <button className="btn btn-sm" onClick={() => onNavigate("/ledger/approvals")}>
                          去关账预检
                        </button>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      <Modal open={showAccForm} title="新增自定义科目" footer={null} onCancel={() => setShowAccForm(false)} width={560}>
          <form onSubmit={(e) => void handleCreateAccount(e)} style={{ display: "grid", gap: 10, marginTop: 8 }}>
            <input
              className="wos-input mono"
              placeholder="科目编码(如560105)"
              value={accCode}
              onChange={(e) => setAccCode(e.target.value)}
              required
            />
            <input
              className="wos-input"
              placeholder="科目名称"
              value={accName}
              onChange={(e) => setAccName(e.target.value)}
              required
            />
            <select className="wos-input" value={accCat} onChange={(e) => setAccCat(e.target.value as AccountItem["category"])}>
              {Object.entries(ACCOUNT_CAT_LABELS).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <select className="wos-input" value={accSide} onChange={(e) => setAccSide(e.target.value as "debit" | "credit")}>
              <option value="debit">借方余额</option>
              <option value="credit">贷方余额</option>
            </select>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
              <button type="button" className="btn" onClick={() => setShowAccForm(false)}>取消</button>
              <button type="submit" className="btn btn-primary">
                保存科目
              </button>
            </div>
          </form>
      </Modal>

      {/* Chart of Accounts Table */}
      <div className="card">
        <div className="section-card-head" style={{ flexWrap: "wrap", gap: 8 }}>
          <div className="section-card-title">会计科目 ({filteredAccounts.length})</div>
          <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
            <input
              className="wos-input"
              style={{ width: 165 }}
              placeholder="搜索科目编码 / 名称"
              value={accSearch}
              onChange={(e) => setAccSearch(e.target.value)}
            />
            <button
              className="btn btn-sm btn-export"
              disabled={filteredAccounts.length === 0}
              onClick={() => {
                downloadCsv(
                  `会计科目表-${localTodayISO()}.csv`,
                  ["科目编码", "科目名称", "类别", "余额方向", "借方累计", "贷方累计", "净余额"],
                  filteredAccounts.map((a) => {
                    const bal = tbByAcc.get(a.id);
                    return [
                      a.code,
                      a.name,
                      ACCOUNT_CAT_LABELS[a.category] || a.category,
                      a.normal_side === "debit" ? "借" : "贷",
                      bal ? bal.d : "0.00",
                      bal ? bal.c : "0.00",
                      bal ? bal.net : "0.00",
                    ];
                  }),
                );
                onNotify(`已导出 ${filteredAccounts.length} 个科目 CSV`);
              }}
            >
              导出 CSV
            </button>
            <button className={`btn btn-sm ${catFilter === "all" ? "btn-primary" : ""}`} onClick={() => setCatFilter("all")}>
              全部
            </button>
            {Object.entries(ACCOUNT_CAT_LABELS).map(([k, label]) => (
              <button
                key={k}
                className={`btn btn-sm ${catFilter === k ? "btn-primary" : ""}`}
                onClick={() => setCatFilter(k)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>科目编码</th>
                <th>科目名称</th>
                <th>类别 / 余额方向</th>
                <th>辅助核算维度</th>
                <th className="align-right">借方累计</th>
                <th className="align-right">贷方累计</th>
                <th className="align-right">净余额</th>
              </tr>
            </thead>
            <tbody>
              {filteredAccounts.map((a) => {
                const bal = tbByAcc.get(a.id);
                return (
                  <tr key={a.id}>
                    <td className="mono cell-primary">{a.code}</td>
                    <td>{a.name}</td>
                    <td>
                      <span className="pill pill-neutral">{ACCOUNT_CAT_LABELS[a.category] || a.category}</span>{" "}
                      <span className="pill pill-info">{a.normal_side === "debit" ? "借" : "贷"}</span>
                    </td>
                    <td>
                      {a.requires_party && <span className="pill pill-warning" style={{ marginRight: 4 }}>往来</span>}
                      {a.requires_business_line && <span className="pill pill-info" style={{ marginRight: 4 }}>业务线</span>}
                      {a.requires_project && <span className="pill pill-success">项目</span>}
                      {!a.requires_party && !a.requires_business_line && !a.requires_project && "—"}
                    </td>
                    <td className="align-right mono-num">{bal ? `¥${bal.d}` : "¥0.00"}</td>
                    <td className="align-right mono-num">{bal ? `¥${bal.c}` : "¥0.00"}</td>
                    <td className="align-right mono-num" style={{ fontWeight: 600 }}>
                      {bal ? `¥${bal.net}` : "¥0.00"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
