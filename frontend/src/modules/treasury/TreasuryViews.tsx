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
import { Modal } from "antd";
import {
  l1Api,
  type BusinessLineItem,
  type EntityItem,
  type EvidenceFileItem,
  type PartyItem,
  type UserProfile,
} from "../../shared/api/l1";
import { l2Api, type AccountItem, type SubledgerItemDTO } from "../../shared/api/l2";
import { ConfigurableTable, type TableColumnDef } from "../../shared/components/ConfigurableTable";
import {
  l3Api,
  type BankAccountDTO,
  type BankTransactionDTO,
  type BankTxAccountingMode,
  type InvoiceDTO,
  type OperatingExpenseDTO,
  type PersonalAdvanceDTO,
  type PostableAccountDTO,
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
  claimed_suspense: { label: "已暂挂待分类", cls: "pill-neutral" },
  claimed_direct: { label: "已直接记账", cls: "pill-success" },
  claimed_transfer: { label: "已内部转账", cls: "pill-success" },
  ignored: { label: "已忽略", cls: "pill-neutral" },
};

const ACCOUNTING_MODE_LABELS: Record<BankTxAccountingMode, string> = {
  subledger: "核销应收/应付",
  direct: "直接科目记账",
  internal_transfer: "内部银行转账",
  suspense: "暂挂待分类",
};

interface AllocationDraft {
  account_id: string;
  amount: string;
  memo: string;
  party_id: string;
  business_line_id: string;
  project_id: string;
}

interface ClaimDialogState {
  tx: BankTransactionDTO;
  reclassify: boolean;
  mode: BankTxAccountingMode;
  subledger_item_id: string;
  counter_bank_account_id: string;
  allocations: AllocationDraft[];
  note: string;
}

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
  const [postable, setPostable] = useState<PostableAccountDTO[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [dirFilter, setDirFilter] = useState<string>("");
  const [searchText, setSearchText] = useState<string>("");
  const [busy, setBusy] = useState(false);

  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [batchBlId, setBatchBlId] = useState<string>("");
  const [batchMode, setBatchMode] = useState<"suspense" | "direct">("suspense");
  const [batchAccountId, setBatchAccountId] = useState<string>("");
  const [batchNote, setBatchNote] = useState<string>("");
  const [batchConfirmOpen, setBatchConfirmOpen] = useState(false);

  const [dialog, setDialog] = useState<ClaimDialogState | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [ents, accts, bls, ptys, rows, sls, leafAccounts] = await Promise.all([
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
        l3Api.postableAccounts(),
      ]);
      setEntities(ents);
      if (entityId === undefined && ents.length > 0) setEntityId(ents[0].id);
      setAccounts(accts);
      setBusinessLines(bls);
      setParties(ptys);
      setTxs(rows);
      setSubledgers(sls.filter((s) => s.status === "open" || s.status === "partial"));
      setPostable(leafAccounts);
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

  const handleSaveBusinessLine = async (tx: BankTransactionDTO, businessLineId: string) => {
    setBusy(true);
    try {
      await l3Api.updateBankTxDimensions(tx.id, {
        business_line_id: businessLineId ? Number(businessLineId) : null,
        processing_memo: tx.processing_memo,
      });
      onNotify(`已保存流水 ${tx.source_key} 的业务线维度`);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存业务线失败");
    } finally {
      setBusy(false);
    }
  };

  const openClaimDialog = (tx: BankTransactionDTO, reclassify: boolean) => {
    setDialog({
      tx,
      reclassify,
      mode: reclassify ? "direct" : "suspense",
      subledger_item_id: "",
      counter_bank_account_id: "",
      allocations: [
        {
          account_id: "",
          amount: tx.amount,
          memo: "",
          party_id: "",
          business_line_id: tx.business_line_id ? String(tx.business_line_id) : "",
          project_id: "",
        },
      ],
      note: "",
    });
  };

  const updateAllocation = (index: number, patch: Partial<AllocationDraft>) => {
    setDialog((prev) => {
      if (!prev) return prev;
      const allocations = prev.allocations.map((a, i) => (i === index ? { ...a, ...patch } : a));
      return { ...prev, allocations };
    });
  };

  const addAllocation = () => {
    setDialog((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        allocations: [
          ...prev.allocations,
          {
            account_id: "",
            amount: "0.00",
            memo: "",
            party_id: "",
            business_line_id: prev.tx.business_line_id ? String(prev.tx.business_line_id) : "",
            project_id: "",
          },
        ],
      };
    });
  };

  const removeAllocation = (index: number) => {
    setDialog((prev) => {
      if (!prev || prev.allocations.length <= 1) return prev;
      return { ...prev, allocations: prev.allocations.filter((_, i) => i !== index) };
    });
  };

  const allocationTotal = useMemo(() => {
    if (!dialog) return 0;
    return dialog.allocations.reduce((sum, a) => sum + (Number(a.amount) || 0), 0);
  }, [dialog]);

  const submitDialog = async () => {
    if (!dialog) return;
    const { tx, mode, reclassify } = dialog;

    const allocations = dialog.allocations.map((a) => ({
      account_id: Number(a.account_id),
      amount: a.amount.trim(),
      business_line_id: a.business_line_id ? Number(a.business_line_id) : null,
      project_id: a.project_id ? Number(a.project_id) : null,
      party_id: a.party_id ? Number(a.party_id) : null,
      memo: a.memo.trim(),
    }));

    if (mode === "direct") {
      if (allocations.some((a) => !a.account_id)) {
        onNotify("每一条分摊都必须选择会计科目");
        return;
      }
      if (allocations.some((a) => !(Number(a.amount) > 0))) {
        onNotify("分摊金额必须大于 0");
        return;
      }
      if (Math.abs(allocationTotal - Number(tx.amount)) > 0.005) {
        onNotify(`分摊合计 ${allocationTotal.toFixed(2)} 与流水原始金额 ${tx.amount} 不一致，禁止记账`);
        return;
      }
    }
    if (mode === "subledger" && !dialog.subledger_item_id) {
      onNotify("核销应收/应付必须选择待核销子账");
      return;
    }
    if (mode === "internal_transfer") {
      if (!dialog.counter_bank_account_id) {
        onNotify("内部银行转账必须选择对方银行账户");
        return;
      }
      if (Number(dialog.counter_bank_account_id) === tx.bank_account_id) {
        onNotify("对方银行账户不能与本笔流水所在账户相同");
        return;
      }
    }

    setBusy(true);
    try {
      const res = reclassify
        ? await l3Api.reclassifyBankTx(tx.id, { allocations, note: dialog.note.trim() })
        : await l3Api.claimBankTx(tx.id, {
            accounting_mode: mode,
            subledger_item_id: mode === "subledger" ? Number(dialog.subledger_item_id) : null,
            counter_bank_account_id: mode === "internal_transfer" ? Number(dialog.counter_bank_account_id) : null,
            allocations: mode === "direct" ? allocations : [],
            business_line_id: tx.business_line_id,
            note: dialog.note.trim(),
          });
      if (res.status === "pending_approval") {
        onNotify(
          `已提交双人审批单 ${String(res.approval_request_no ?? "")}，请另一位复核人在「双人审批与关账」批准后过账`,
        );
      } else {
        onNotify(`流水 ${tx.source_key} 已暂挂待分类（凭证 ID #${String(res.journal_entry_id ?? "")}）`);
      }
      setDialog(null);
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "认领失败");
    } finally {
      setBusy(false);
    }
  };

  const handleBatchAction = async (action: "business_line" | "claim") => {
    if (selectedIds.length === 0) {
      onNotify("请先勾选至少一条银行流水");
      return;
    }
    if (action === "claim" && batchMode === "direct") {
      if (!batchAccountId) {
        onNotify("批量直接科目记账必须选择一个会计科目");
        return;
      }
      setBatchConfirmOpen(true);
      return;
    }
    await runBatchAction(action);
  };

  const runBatchAction = async (action: "business_line" | "claim") => {
    setBatchConfirmOpen(false);
    setBusy(true);
    let ok = 0;
    let fail = 0;
    const firstError: string[] = [];
    for (const id of selectedIds) {
      const tx = txs.find((t) => t.id === id);
      if (!tx) continue;
      try {
        if (action === "business_line") {
          await l3Api.updateBankTxDimensions(id, {
            business_line_id: batchBlId ? Number(batchBlId) : null,
            processing_memo: batchNote || tx.processing_memo,
          });
        } else if (batchMode === "suspense") {
          await l3Api.claimBankTx(id, {
            accounting_mode: "suspense",
            business_line_id: batchBlId ? Number(batchBlId) : tx.business_line_id,
            note: batchNote || "表头批量暂挂待分类",
          });
        } else {
          await l3Api.claimBankTx(id, {
            accounting_mode: "direct",
            allocations: [
              {
                account_id: Number(batchAccountId),
                amount: tx.amount,
                business_line_id: batchBlId ? Number(batchBlId) : tx.business_line_id,
                memo: batchNote,
              },
            ],
            note: batchNote || "表头批量直接科目记账",
          });
        }
        ok += 1;
      } catch (err) {
        fail += 1;
        if (firstError.length === 0) firstError.push(err instanceof Error ? err.message : "未知错误");
      }
    }
    setBusy(false);
    setSelectedIds([]);
    onNotify(
      `批量处理完成：成功 ${ok} 条${fail > 0 ? `，失败 ${fail} 条（首条原因：${firstError[0]}）` : ""}`,
    );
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
  const suspenseCount = useMemo(() => txs.filter((t) => t.claim_status === "claimed_suspense").length, [txs]);
  const blMap = useMemo(() => Object.fromEntries(businessLines.map((b) => [b.id, b.name])), [businessLines]);

  const allVisibleSelected = filteredTxs.length > 0 && filteredTxs.every((t) => selectedIds.includes(t.id));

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

  const bankColumns = useMemo<TableColumnDef<BankTransactionDTO>[]>(
    () => [
      {
        key: "select",
        titleText: "勾选",
        locked: true,
        width: 34,
        label: <input type="checkbox" checked={allVisibleSelected} onChange={toggleAllVisible} />,
        render: (tx) => (
          <input type="checkbox" checked={selectedIds.includes(tx.id)} onChange={() => toggleOne(tx.id)} />
        ),
      },
      {
        key: "tx_meta",
        titleText: "日期 / 账户 / 流水号",
        label: "日期 / 账户 / 流水号",
        render: (tx) => (
          <>
            <div className="cell-primary mono">{tx.tx_date}</div>
            <div className="cell-sub mono">
              {tx.bank_account_code ?? tx.raw_account_ref} · {tx.source_key}
            </div>
          </>
        ),
      },
      {
        key: "amount",
        titleText: "方向 / 金额",
        label: "方向 / 金额",
        align: "right",
        render: (tx) => (
          <>
            <div
              className="mono-num"
              style={{ fontWeight: 700, color: tx.direction === "in" ? "var(--emerald-text)" : "var(--rose-text)" }}
            >
              {tx.direction === "in" ? "+" : "-"}
              {tx.amount}
            </div>
            <div className="cell-sub">{tx.currency_code}</div>
          </>
        ),
      },
      {
        key: "raw_summary",
        titleText: "原始摘要(不可变)",
        label: "原始摘要 (不可变)",
        render: (tx) => (
          <div style={{ maxWidth: 240, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={tx.raw_summary}>
            {tx.raw_summary || "—"}
          </div>
        ),
      },
      {
        key: "counterparty_raw",
        titleText: "原始交易对方(不可变)",
        label: "原始交易对方 (不可变)",
        minWidth: 170,
        render: (tx) => (
          <div>
            <div style={{ fontSize: 12.5 }} title={tx.counterparty_raw}>
              {tx.counterparty_raw || "—"}
            </div>
            {tx.party_name && (
              <div className="cell-sub" title="按原始交易对方自动匹配的往来单位">
                已匹配：{tx.party_name}
              </div>
            )}
          </div>
        ),
      },
      {
        key: "business_line",
        titleText: "业务线维度",
        label: "业务线维度",
        minWidth: 140,
        render: (tx) => {
          if (tx.claim_status !== "unclaimed") {
            return (
              <span style={{ fontSize: 12.5 }}>
                {tx.business_line_id ? blMap[tx.business_line_id] ?? `#${tx.business_line_id}` : "—"}
              </span>
            );
          }
          return (
            <select
              className="wos-input"
              style={{ minWidth: 0, width: "100%", height: 28, fontSize: 12 }}
              value={tx.business_line_id ? String(tx.business_line_id) : ""}
              onChange={(e) => void handleSaveBusinessLine(tx, e.target.value)}
            >
              <option value="">未指定业务线</option>
              {businessLines.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}
                </option>
              ))}
            </select>
          );
        },
      },
      {
        key: "accounting",
        titleText: "核算方式 / 会计科目",
        label: "核算方式 / 会计科目",
        minWidth: 240,
        render: (tx) => {
          if (tx.claim_status === "unclaimed") {
            return <span style={{ fontSize: 12, color: "var(--text-muted)" }}>点击「认领」选择核算方式</span>;
          }
          const modeLabel = tx.accounting_mode ? ACCOUNTING_MODE_LABELS[tx.accounting_mode] : "历史认领";
          return (
            <div>
              <div style={{ fontSize: 12.5, fontWeight: 600 }}>{modeLabel}</div>
              {tx.allocations.length > 0 ? (
                tx.allocations.map((a) => (
                  <div key={a.id} className="cell-sub mono">
                    {a.account_code} {a.account_name} · {a.amount}
                  </div>
                ))
              ) : tx.claimed_subledger_item_id ? (
                <div className="cell-sub mono">子账 SL#{tx.claimed_subledger_item_id}</div>
              ) : tx.counter_bank_account_code ? (
                <div className="cell-sub mono">对方账户 {tx.counter_bank_account_code}</div>
              ) : null}
            </div>
          );
        },
      },
      {
        key: "claim_status",
        titleText: "认领状态",
        label: "认领状态",
        render: (tx) => {
          const st = CLAIM_STATUS_LABELS[tx.claim_status] ?? { label: tx.claim_status, cls: "pill-neutral" };
          return <StatusPill cls={st.cls} label={st.label} />;
        },
      },
      {
        key: "actions",
        titleText: "操作",
        label: "操作",
        align: "right",
        locked: true,
        render: (tx) => {
          if (tx.claim_status === "unclaimed") {
            return (
              <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => openClaimDialog(tx, false)}>
                认领
              </button>
            );
          }
          if (tx.claim_status === "claimed_suspense") {
            return (
              <button className="btn btn-sm" disabled={busy} onClick={() => openClaimDialog(tx, true)}>
                重分类
              </button>
            );
          }
          return (
            <span className="mono" style={{ color: "var(--text-muted)" }}>
              {tx.journal_entry_id ? `JE#${tx.journal_entry_id}` : "审批中"}
            </span>
          );
        },
      },
    ],
    [allVisibleSelected, selectedIds, businessLines, blMap, busy],
  );

  const dialogAccounts = useMemo(() => {
    if (!dialog) return [];
    const acc = postable.find((a) => String(a.id) === dialog.allocations[0]?.account_id);
    return acc ? [acc] : [];
  }, [dialog, postable]);

  const compatibleSubledgers = useMemo(() => {
    if (!dialog) return [];
    const allowTypes = dialog.tx.direction === "in" ? ["ar", "advance_in"] : ["ap", "employee_ap", "advance_out"];
    return subledgers.filter(
      (s) => allowTypes.includes(s.item_type) && s.currency_code === dialog.tx.currency_code,
    );
  }, [dialog, subledgers]);

  const counterBankAccounts = useMemo(() => {
    if (!dialog) return [];
    return accounts.filter((a) => a.id !== dialog.tx.bank_account_id && a.currency_code === dialog.tx.currency_code);
  }, [dialog, accounts]);

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <BankOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">银行流水认领（L3 资金流）</h1>
          </div>
          <p className="wos-page-subtitle">
            四种核算方式：核销应收/应付、直接科目记账（真实会计科目，可拆分）、内部银行转账、暂挂待分类。除暂挂外均需双人审批；原始六列字段与原始交易对方库级只读，禁止人工归属。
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
          <div className="kpi-foot">点击行内「认领」选择核算方式</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>双人审批中 / 待重分类</span>
          </div>
          <div className="kpi-value" style={{ color: "var(--brand-primary)" }}>
            {pendingCount} / {suspenseCount}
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
                ["claimed_direct", "已直接记账"],
                ["claimed_transfer", "已内部转账"],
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
            placeholder="搜索流水号 / 摘要 / 原始交易对方..."
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
          />
        </div>

        {/* 表头批量操作条 */}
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
            批量处理 {selectedIds.length > 0 ? `(已选 ${selectedIds.length} 条)` : "(勾选下方流水后可用)"}：
          </span>
          <select
            className="wos-input"
            style={{ minWidth: 140, height: 30 }}
            value={batchBlId}
            onChange={(e) => setBatchBlId(e.target.value)}
          >
            <option value="">业务线维度...</option>
            {businessLines.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          <select
            className="wos-input"
            style={{ minWidth: 150, height: 30 }}
            value={batchMode}
            onChange={(e) => setBatchMode(e.target.value as "suspense" | "direct")}
          >
            <option value="suspense">批量暂挂待分类</option>
            <option value="direct">批量直接科目记账(全额)</option>
          </select>
          {batchMode === "direct" && (
            <select
              className="wos-input"
              style={{ minWidth: 220, height: 30 }}
              value={batchAccountId}
              onChange={(e) => setBatchAccountId(e.target.value)}
            >
              <option value="">选择会计科目...</option>
              {postable.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.code} {a.name}
                </option>
              ))}
            </select>
          )}
          <input
            className="wos-input"
            style={{ minWidth: 150, height: 30 }}
            placeholder="批量备注..."
            value={batchNote}
            onChange={(e) => setBatchNote(e.target.value)}
          />
          <button
            className="btn btn-sm"
            disabled={busy || selectedIds.length === 0}
            onClick={() => void handleBatchAction("business_line")}
          >
            批量保存业务线
          </button>
          <button
            className="btn btn-primary btn-sm"
            disabled={busy || selectedIds.length === 0}
            onClick={() => void handleBatchAction("claim")}
          >
            批量执行核算
          </button>
        </div>

        <ConfigurableTable
          tableKey="treasury_bank_transactions_v2"
          columns={bankColumns}
          rows={filteredTxs}
          rowKey={(tx) => tx.id}
          emptyText="暂无匹配的银行流水。可点击右上角「从已确认导入批次同步」将已入库数据物化至本池。"
        />
      </div>

      <Modal
        open={batchConfirmOpen}
        title="确认批量直接科目记账"
        onCancel={() => setBatchConfirmOpen(false)}
        onOk={() => void runBatchAction("claim")}
        okText="确认生成草稿凭证"
        cancelText="取消"
        confirmLoading={busy}
        width={520}
      >
        <div style={{ fontSize: 13, lineHeight: 1.7 }}>
          <div>
            将对已勾选的 <b>{selectedIds.length}</b> 条流水按<b>全额单科目</b>记账：
          </div>
          <div className="mono" style={{ margin: "6px 0" }}>
            {postable.find((a) => String(a.id) === batchAccountId)?.code}{" "}
            {postable.find((a) => String(a.id) === batchAccountId)?.name}
          </div>
          <div>
            会生成 <b>{selectedIds.length}</b> 张草稿凭证并全部进入双人审批队列，复核通过后才过账。已核销、审批中或已暂挂的流水会被后端拒绝。
          </div>
          <div style={{ color: "var(--rose-text)", marginTop: 6 }}>
            该操作不可批量撤销，请确认科目无误。
          </div>
        </div>
      </Modal>

      <Modal
        open={dialog !== null}
        title={dialog?.reclassify ? `暂挂重分类 · ${dialog.tx.source_key}` : `银行流水认领 · ${dialog?.tx.source_key ?? ""}`}
        onCancel={() => setDialog(null)}
        onOk={() => void submitDialog()}
        okText={dialog?.reclassify ? "提交重分类审批" : "提交认领"}
        cancelText="取消"
        confirmLoading={busy}
        width={820}
        destroyOnClose
      >
        {dialog && (
          <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            <div style={{ fontSize: 12.5, color: "var(--text-secondary)" }}>
              原始金额 <b className="mono">{dialog.tx.amount}</b> {dialog.tx.currency_code} · 方向{" "}
              {dialog.tx.direction === "in" ? "收入" : "支出"} · 原始交易对方{" "}
              <b>{dialog.tx.counterparty_raw || "（空）"}</b> · 原始摘要 {dialog.tx.raw_summary || "—"}
            </div>

            {!dialog.reclassify && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>核算方式</div>
                <select
                  className="wos-input"
                  style={{ width: "100%" }}
                  value={dialog.mode}
                  onChange={(e) => setDialog({ ...dialog, mode: e.target.value as BankTxAccountingMode })}
                >
                  <option value="suspense">暂挂待分类（不确认收入/费用）</option>
                  <option value="subledger">核销应收/应付子账</option>
                  <option value="direct">直接科目记账（真实会计科目，可拆分）</option>
                  <option value="internal_transfer">内部银行转账（资产科目互转）</option>
                </select>
              </div>
            )}

            {dialog.mode === "subledger" && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>待核销子账</div>
                <select
                  className="wos-input"
                  style={{ width: "100%" }}
                  value={dialog.subledger_item_id}
                  onChange={(e) => setDialog({ ...dialog, subledger_item_id: e.target.value })}
                >
                  <option value="">选择子账（{compatibleSubledgers.length} 条可用）</option>
                  {compatibleSubledgers.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.item_no} · {s.item_type} · 未核销 {s.remaining_orig_amount} {s.currency_code}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {dialog.mode === "internal_transfer" && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>对方银行账户（同币种）</div>
                <select
                  className="wos-input"
                  style={{ width: "100%" }}
                  value={dialog.counter_bank_account_id}
                  onChange={(e) => setDialog({ ...dialog, counter_bank_account_id: e.target.value })}
                >
                  <option value="">选择对方账户（{counterBankAccounts.length} 个可选）</option>
                  {counterBankAccounts.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.account_code} · {a.account_name} · {a.currency_code}
                    </option>
                  ))}
                </select>
              </div>
            )}

            {dialog.mode === "direct" && (
              <div>
                <div className="kv-label" style={{ marginBottom: 4 }}>
                  会计科目分摊（仅可选末级有效科目；合计必须等于原始金额）
                </div>
                {dialog.allocations.map((line, idx) => {
                  const acc = postable.find((a) => String(a.id) === line.account_id);
                  return (
                    <div
                      key={idx}
                      style={{
                        display: "grid",
                        gridTemplateColumns: "2fr 1fr 1.2fr auto",
                        gap: 8,
                        marginBottom: 8,
                        alignItems: "center",
                      }}
                    >
                      <select
                        className="wos-input"
                        value={line.account_id}
                        onChange={(e) => updateAllocation(idx, { account_id: e.target.value })}
                      >
                        <option value="">选择会计科目...</option>
                        {postable.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.code} {a.name}
                          </option>
                        ))}
                      </select>
                      <input
                        className="wos-input mono"
                        placeholder="金额"
                        value={line.amount}
                        onChange={(e) => updateAllocation(idx, { amount: e.target.value })}
                      />
                      <input
                        className="wos-input"
                        placeholder="摘要（选填）"
                        value={line.memo}
                        onChange={(e) => updateAllocation(idx, { memo: e.target.value })}
                      />
                      <button
                        className="btn btn-sm"
                        disabled={dialog.allocations.length <= 1}
                        onClick={() => removeAllocation(idx)}
                      >
                        删除
                      </button>
                      {acc && (acc.requires_party || acc.requires_business_line || acc.requires_project) && (
                        <div style={{ gridColumn: "1 / -1", display: "flex", gap: 8, flexWrap: "wrap" }}>
                          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                            科目 {acc.code} 要求辅助核算：
                          </span>
                          {acc.requires_party && (
                            <select
                              className="wos-input"
                              style={{ minWidth: 200, height: 28, fontSize: 12 }}
                              value={line.party_id}
                              onChange={(e) => updateAllocation(idx, { party_id: e.target.value })}
                            >
                              <option value="">往来单位（留空则按原始交易对方匹配）</option>
                              {parties.map((p) => (
                                <option key={p.id} value={p.id}>
                                  {p.name}
                                </option>
                              ))}
                            </select>
                          )}
                          {acc.requires_business_line && (
                            <select
                              className="wos-input"
                              style={{ minWidth: 160, height: 28, fontSize: 12 }}
                              value={line.business_line_id}
                              onChange={(e) => updateAllocation(idx, { business_line_id: e.target.value })}
                            >
                              <option value="">业务线（必填）</option>
                              {businessLines.map((b) => (
                                <option key={b.id} value={b.id}>
                                  {b.name}
                                </option>
                              ))}
                            </select>
                          )}
                          {acc.requires_project && (
                            <input
                              className="wos-input"
                              style={{ width: 120, height: 28, fontSize: 12 }}
                              placeholder="项目 ID（必填）"
                              value={line.project_id}
                              onChange={(e) => updateAllocation(idx, { project_id: e.target.value })}
                            />
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <button className="btn btn-sm" onClick={addAllocation}>
                    <PlusOutlined /> 新增分摊行
                  </button>
                  <span
                    className="mono"
                    style={{
                      fontSize: 12.5,
                      color: Math.abs(allocationTotal - Number(dialog.tx.amount)) > 0.005 ? "var(--rose-text)" : "var(--emerald-text)",
                    }}
                  >
                    合计 {allocationTotal.toFixed(2)} / 原始 {dialog.tx.amount}
                  </span>
                </div>
                {dialogAccounts.length === 0 && dialog.allocations.length === 1 && !dialog.allocations[0].account_id && (
                  <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                    提示：科目下拉仅列出有效末级科目；非末级科目由后端硬拦截。
                  </div>
                )}
              </div>
            )}

            <div>
              <div className="kv-label" style={{ marginBottom: 4 }}>认领说明（选填）</div>
              <input
                className="wos-input"
                style={{ width: "100%" }}
                placeholder="给复核人的说明..."
                value={dialog.note}
                onChange={(e) => setDialog({ ...dialog, note: e.target.value })}
              />
            </div>
          </div>
        )}
      </Modal>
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
        <ConfigurableTable
          tableKey="treasury_operating_expenses"
          rows={expenses}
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
        <ConfigurableTable
          tableKey="treasury_personal_advances"
          rows={advances}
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
                return <StatusPill cls={st.cls} label={st.label} />;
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
    </div>
  );
}
