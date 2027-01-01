import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Drawer,
  Input,
  Modal,
  Popconfirm,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
} from "antd";
import {
  AuditOutlined,
  BankOutlined,
  CheckCircleOutlined,
  FileTextOutlined,
  LinkOutlined,
  ReloadOutlined,
  UserSwitchOutlined,
} from "@ant-design/icons";
import { l1Api, type EntityItem, type PartyItem, type UserProfile } from "../../shared/api/l1";
import { centsToNumber, formatCents, sumCents } from "../../shared/utils/money";
import { l2Api, type AccountItem } from "../../shared/api/l2";
import {
  l3Api,
  type BankTransactionDTO,
  type PersonalAdvanceDTO,
} from "../../shared/api/l3";
import {
  coffeeReceiptApi,
  type DirectGoodsReceiptDTO,
  type FinanceCandidateDTO,
  type FinanceReconciliationDetailDTO,
} from "../../shared/api/coffee";
import PurchaseInvoiceClaimModal from "../coffee/PurchaseInvoiceClaimModal";
import { BalanceStatusBadge } from "../../shared/components/BalanceStatusBadge";
import { centsOf } from "../coffee/purchaseInvoiceAllocation";

type QueueKey =
  | "missing_invoice"
  | "pending_bank"
  | "pending_reimburse"
  | "reimburse_paying"
  | "unclaimed_bank_out";

interface Props {
  currentUser: UserProfile;
  onNotify: (msg: string) => void;
  onNavigate: (path: string) => void;
}

const financeWriteRoles = ["owner", "finance_approver", "finance_clerk"];

const invStatusText: Record<string, string> = {
  unobtained: "未到票",
  partial: "部分到票",
  linked: "已到票",
  amount_mismatch: "金额异常",
  pending_confirm: "待人工确认",
};
const payStatusText: Record<string, string> = {
  unpaid: "未付款",
  partial: "部分付款",
  paid: "已付款",
  unlinked: "未关联",
};
const paStatusText: Record<string, string> = {
  unlinked: "未关联",
  pending_confirm: "待人工确认",
  linked: "已关联",
};
const expStatusText: Record<string, string> = {
  unsubmitted: "报销未提交",
  in_review: "报销审核中",
  approved: "报销已批",
  paid: "已报销",
  unlinked: "未关联",
};
const advanceStatusLabel: Record<string, { text: string; color: string }> = {
  draft: { text: "草稿", color: "default" },
  pending_approval: { text: "审批中", color: "processing" },
  approved: { text: "已批准·待打款", color: "orange" },
  posted: { text: "已入账·待打款", color: "orange" },
  partial: { text: "部分打款", color: "orange" },
  settled: { text: "已结清", color: "green" },
  rejected: { text: "已驳回", color: "red" },
};
const linkKindLabel: Record<string, string> = {
  bank_tx: "公户付款流水",
  invoice: "进项发票",
  personal_advance: "个人垫付报销",
  operating_expense: "报销/费用单",
};

function receiptAmountCents(r: DirectGoodsReceiptDTO): bigint {
  return sumCents(r.lines.map((l) => l.line_cost_total));
}

function receiptAmount(r: DirectGoodsReceiptDTO): number {
  return centsToNumber(receiptAmountCents(r));
}

function fmtMoney(n: number): string {
  return n.toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function ReconciliationHubPage({ currentUser, onNotify, onNavigate }: Props) {
  const canFinance = currentUser.roles.some((r) => financeWriteRoles.includes(r));
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number | undefined>(undefined);
  const [activeQueue, setActiveQueue] = useState<QueueKey>("pending_reimburse");
  const [keyword, setKeyword] = useState("");
  const [loading, setLoading] = useState(false);

  const [receipts, setReceipts] = useState<DirectGoodsReceiptDTO[]>([]);
  const [advances, setAdvances] = useState<PersonalAdvanceDTO[]>([]);
  const [bankOutTxs, setBankOutTxs] = useState<BankTransactionDTO[]>([]);

  // Selection for pending_reimburse queue
  const [selectedReimburseIds, setSelectedReimburseIds] = useState<number[]>([]);

  // One-click batch reimbursement modal
  const [reimburseOpen, setReimburseOpen] = useState(false);
  const [reimburseLoading, setReimburseLoading] = useState(false);
  const [reimburseBusy, setReimburseBusy] = useState(false);
  const [reimburseError, setReimburseError] = useState("");
  const [employees, setEmployees] = useState<PartyItem[]>([]);
  const [expenseAccounts, setExpenseAccounts] = useState<AccountItem[]>([]);
  const [reimburseEmployeeId, setReimburseEmployeeId] = useState<number | undefined>(undefined);
  const [reimburseExpAccId, setReimburseExpAccId] = useState<number | undefined>(undefined);
  const [reimburseDate, setReimburseDate] = useState(() => {
    const d = new Date();
    return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, "0"), String(d.getDate()).padStart(2, "0")].join("-");
  });
  const [reimburseMemo, setReimburseMemo] = useState("");
  const [reimburseInvoices, setReimburseInvoices] = useState<
    Array<{ invoice_id: number; invoice_no: string; party_name: string; amount: string; receipt_nos: string[] }>
  >([]);

  // Inline invoice claim modal
  const [claimReceipts, setClaimReceipts] = useState<DirectGoodsReceiptDTO[]>([]);

  // Inline finance reconciliation drawer
  const [drawerReceipt, setDrawerReceipt] = useState<DirectGoodsReceiptDTO | null>(null);
  const [drawerRecon, setDrawerRecon] = useState<FinanceReconciliationDetailDTO | null>(null);
  const [drawerLoading, setDrawerLoading] = useState(false);
  const [drawerBusy, setDrawerBusy] = useState(false);
  const [candKind, setCandKind] = useState<"bank_tx" | "personal_advance" | "operating_expense" | "invoice">("bank_tx");
  const [candKeyword, setCandKeyword] = useState("");
  const [candidates, setCandidates] = useState<FinanceCandidateDTO[]>([]);
  const [candLoading, setCandLoading] = useState(false);

  useEffect(() => {
    l1Api
      .entities()
      .then((rows) => {
        const active = rows.filter((e) => e.is_active);
        setEntities(active);
        setEntityId((prev) => prev ?? active[0]?.id);
      })
      .catch((e) => onNotify(e instanceof Error ? e.message : "主体加载失败"));
  }, [onNotify]);

  const loadAll = useCallback(async () => {
    if (!entityId) return;
    setLoading(true);
    try {
      const [recRes, advRes, bankRes] = await Promise.all([
        coffeeReceiptApi.listDirectReceipts({ entity_id: entityId, page: 1, page_size: 200 }),
        l3Api.personalAdvances(entityId),
        l3Api.bankTransactions({ entity_id: entityId, direction: "out", claim_status: "unclaimed", limit: 200 }),
      ]);
      // Load additional receipt pages if total > 200 (up to 1000 for workbench overview)
      let allReceipts = recRes.items;
      if (recRes.total > recRes.items.length) {
        const totalPages = Math.min(5, Math.ceil(recRes.total / 200));
        const extraPages = await Promise.all(
          Array.from({ length: totalPages - 1 }, (_, i) =>
            coffeeReceiptApi.listDirectReceipts({ entity_id: entityId, page: i + 2, page_size: 200 }),
          ),
        );
        allReceipts = [...allReceipts, ...extraPages.flatMap((p) => p.items)];
      }
      setReceipts(allReceipts.filter((r) => r.status !== "reversed"));
      setAdvances(advRes);
      setBankOutTxs(bankRes);
      setSelectedReimburseIds([]);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "加载业财闭环数据失败");
    } finally {
      setLoading(false);
    }
  }, [entityId, onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const kw = keyword.trim().toLowerCase();
  const matchReceipt = useCallback(
    (r: DirectGoodsReceiptDTO) => {
      if (!kw) return true;
      return (
        r.receipt_no.toLowerCase().includes(kw) ||
        (r.platform_order_no || "").toLowerCase().includes(kw) ||
        (r.supplier_name || "").toLowerCase().includes(kw) ||
        (r.item_summary || "").toLowerCase().includes(kw)
      );
    },
    [kw],
  );

  // 1. 缺发票（含蓝票关联后被红冲导致超额关联的异常单据）
  const redOffsetExceededRows = useMemo(
    () => receipts.filter((r) => Boolean(r.finance_summary?.red_offset_exceeded) && matchReceipt(r)),
    [receipts, matchReceipt],
  );

  const missingInvoiceRows = useMemo(
    () =>
      receipts.filter((r) => {
        const inv = r.finance_summary?.invoice_status;
        return (inv !== "linked" || Boolean(r.finance_summary?.red_offset_exceeded)) && matchReceipt(r);
      }),
    [receipts, matchReceipt],
  );

  // 2. 待确认公户流水
  const pendingBankRows = useMemo(
    () =>
      receipts.filter((r) => {
        const fs = r.finance_summary;
        if (!fs) return false;
        const hasPending = fs.pending_confirm_count > 0;
        const directBankUnpaid = fs.personal_payment_status === "not_required" && fs.payment_status !== "paid";
        return (hasPending || directBankUnpaid) && matchReceipt(r);
      }),
    [receipts, matchReceipt],
  );

  // 3. 待报销（已到票，公户无直付且未关联报销/个人垫付）
  const pendingReimburseRows = useMemo(
    () =>
      receipts.filter((r) => {
        const fs = r.finance_summary;
        if (!fs) return false;
        return (
          fs.invoice_status === "linked" &&
          fs.payment_status !== "paid" &&
          fs.personal_payment_status !== "not_required" &&
          fs.expense_status === "unlinked" &&
          fs.personal_advance_status === "unlinked" &&
          matchReceipt(r)
        );
      }),
    [receipts, matchReceipt],
  );

  // 4. 报销待打款
  const reimbursePayingRows = useMemo(
    () =>
      advances.filter((a) => {
        if (a.status === "settled" || a.status === "rejected") return false;
        if (!kw) return true;
        return (
          a.advance_no.toLowerCase().includes(kw) ||
          (a.employee_name || "").toLowerCase().includes(kw) ||
          (a.memo || "").toLowerCase().includes(kw)
        );
      }),
    [advances, kw],
  );

  // 5. 未认领公户支出流水
  const unclaimedBankOutRows = useMemo(
    () =>
      bankOutTxs.filter((tx) => {
        if (!kw) return true;
        return (
          (tx.counterparty_raw || "").toLowerCase().includes(kw) ||
          (tx.raw_summary || "").toLowerCase().includes(kw) ||
          String(tx.amount).includes(kw)
        );
      }),
    [bankOutTxs, kw],
  );

  const selectedReimburseRows = useMemo(
    () => pendingReimburseRows.filter((r) => selectedReimburseIds.includes(r.id)),
    [pendingReimburseRows, selectedReimburseIds],
  );
  const selectedReimburseTotal = useMemo(
    () => selectedReimburseRows.reduce((s, r) => s + receiptAmount(r), 0),
    [selectedReimburseRows],
  );

  const openBatchReimburseModal = async () => {
    if (!entityId || selectedReimburseRows.length === 0) return;
    setReimburseOpen(true);
    setReimburseLoading(true);
    setReimburseError("");
    setReimburseInvoices([]);
    setReimburseMemo(`咖啡采购个人垫付报销（${selectedReimburseRows.length} 笔入库单）`);
    try {
      const sourceIds = Array.from(
        new Set(selectedReimburseRows.map((r) => r.purchase_source_id).filter((id): id is number => Boolean(id))),
      );
      const [ptys, accs, reconList] = await Promise.all([
        l1Api.parties(),
        l2Api.accounts("expense"),
        Promise.all(sourceIds.map((sid) => coffeeReceiptApi.getFinanceReconciliation(sid))),
      ]);
      const emps = ptys.filter(
        (p) => p.is_active && p.party_roles.includes("employee") && (p.entity_id == null || p.entity_id === entityId),
      );
      setEmployees(emps);
      setExpenseAccounts(accs);
      if (emps.length > 0) setReimburseEmployeeId((prev) => prev ?? emps[0].id);
      if (accs.length > 0) setReimburseExpAccId((prev) => prev ?? accs[0].id);

      const sourceReceiptNos = new Map<number, string[]>();
      for (const r of selectedReimburseRows) {
        if (!r.purchase_source_id) continue;
        const arr = sourceReceiptNos.get(r.purchase_source_id) ?? [];
        arr.push(r.receipt_no);
        sourceReceiptNos.set(r.purchase_source_id, arr);
      }

      const invMap = new Map<
        number,
        { invoice_id: number; invoice_no: string; party_name: string; amount: string; receipt_nos: string[] }
      >();
      for (const detail of reconList) {
        const rnos = sourceReceiptNos.get(detail.purchase_source_id) ?? [];
        for (const lk of detail.links) {
          if (lk.link_kind !== "invoice" || lk.status !== "active") continue;
          const existing = invMap.get(lk.target_id);
          if (existing) {
            for (const rn of rnos) {
              if (!existing.receipt_nos.includes(rn)) existing.receipt_nos.push(rn);
            }
          } else {
            invMap.set(lk.target_id, {
              invoice_id: lk.target_id,
              invoice_no: lk.doc_no,
              party_name: lk.party_name || "—",
              amount: lk.linked_amount ?? lk.amount,
              receipt_nos: [...rnos],
            });
          }
        }
      }
      const invRows = Array.from(invMap.values());
      setReimburseInvoices(invRows);
      if (invRows.length === 0) {
        setReimburseError("所选采购单尚未找到已确认关联的进项发票，请先在「缺发票」中关联发票。");
      }
    } catch (e) {
      setReimburseError(e instanceof Error ? e.message : "加载报销单据信息失败");
    } finally {
      setReimburseLoading(false);
    }
  };

  const submitBatchReimburse = async () => {
    if (!entityId || !reimburseEmployeeId || !reimburseExpAccId || reimburseInvoices.length === 0) return;
    setReimburseBusy(true);
    setReimburseError("");
    try {
      const res = await l3Api.createPersonalAdvance({
        entity_id: entityId,
        employee_party_id: reimburseEmployeeId,
        claim_date: reimburseDate,
        currency_code: "CNY",
        memo: reimburseMemo.trim() || `咖啡采购个人垫付报销（${selectedReimburseRows.length} 笔）`,
        items: reimburseInvoices.map((inv) => ({
          invoice_id: inv.invoice_id,
          claim_mode: "expense",
          expense_account_id: reimburseExpAccId,
          amount: inv.amount,
          memo: `采购入库 ${inv.receipt_nos.join("/")} 报销发票 ${inv.invoice_no}`,
        })),
      });
      const sourceIds = Array.from(
        new Set(selectedReimburseRows.map((r) => r.purchase_source_id).filter((id): id is number => Boolean(id))),
      );
      let linkedSources = 0;
      for (const sid of sourceIds) {
        try {
          await coffeeReceiptApi.linkFinanceRecord(sid, {
            link_kind: "personal_advance",
            target_id: res.advance.id,
          });
          linkedSources += 1;
        } catch {
          // continue linking remaining purchase sources
        }
      }
      onNotify(
        `已生成报销单 ${res.advance.advance_no}（含 ${reimburseInvoices.length} 张发票），并自动关联 ${linkedSources} 笔采购单`,
      );
      setReimburseOpen(false);
      setSelectedReimburseIds([]);
      await loadAll();
    } catch (e) {
      setReimburseError(e instanceof Error ? e.message : "生成个人垫付报销单失败");
    } finally {
      setReimburseBusy(false);
    }
  };

  const openReconDrawer = async (r: DirectGoodsReceiptDTO, defaultKind: "bank_tx" | "personal_advance" | "operating_expense" | "invoice" = "bank_tx") => {
    setDrawerReceipt(r);
    setDrawerRecon(null);
    setCandKind(defaultKind);
    setCandKeyword(r.supplier_name || "");
    setCandidates([]);
    if (!r.purchase_source_id) return;
    setDrawerLoading(true);
    try {
      const detail = await coffeeReceiptApi.getFinanceReconciliation(r.purchase_source_id);
      setDrawerRecon(detail);
      const cands = await coffeeReceiptApi.searchFinanceCandidates(r.purchase_source_id, defaultKind, r.supplier_name || "");
      setCandidates(cands);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "加载财务核对详情失败");
    } finally {
      setDrawerLoading(false);
    }
  };

  const searchCandidates = async (kind = candKind, query = candKeyword) => {
    if (!drawerReceipt?.purchase_source_id) return;
    setCandLoading(true);
    try {
      const list = await coffeeReceiptApi.searchFinanceCandidates(drawerReceipt.purchase_source_id, kind, query);
      setCandidates(list);
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "搜索候选单据失败");
    } finally {
      setCandLoading(false);
    }
  };

  const refreshDrawerRecon = async () => {
    if (!drawerReceipt?.purchase_source_id) return;
    setDrawerBusy(true);
    try {
      const detail = await coffeeReceiptApi.refreshFinanceReconciliation(drawerReceipt.purchase_source_id);
      setDrawerRecon(detail);
      onNotify("已刷新自动匹配");
      await loadAll();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "刷新匹配失败");
    } finally {
      setDrawerBusy(false);
    }
  };

  const linkRecord = async (kind: string, targetId: number, linkedAmount?: string) => {
    if (!drawerReceipt?.purchase_source_id) return;
    setDrawerBusy(true);
    try {
      await coffeeReceiptApi.linkFinanceRecord(drawerReceipt.purchase_source_id, {
        link_kind: kind,
        target_id: targetId,
        linked_amount: linkedAmount,
      });
      onNotify("关联已确认");
      const detail = await coffeeReceiptApi.getFinanceReconciliation(drawerReceipt.purchase_source_id);
      setDrawerRecon(detail);
      await loadAll();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "关联失败");
    } finally {
      setDrawerBusy(false);
    }
  };

  const releaseLink = async (linkId: number) => {
    if (!drawerReceipt?.purchase_source_id) return;
    setDrawerBusy(true);
    try {
      await coffeeReceiptApi.releaseFinanceLink(drawerReceipt.purchase_source_id, linkId, "业财闭环工作台解除关联");
      onNotify("已解除关联");
      const detail = await coffeeReceiptApi.getFinanceReconciliation(drawerReceipt.purchase_source_id);
      setDrawerRecon(detail);
      await loadAll();
    } catch (e) {
      onNotify(e instanceof Error ? e.message : "解除关联失败");
    } finally {
      setDrawerBusy(false);
    }
  };

  const kpis: Array<{
    key: QueueKey;
    title: string;
    desc: string;
    count: number;
    amount: number;
    color: string;
    icon: React.ReactNode;
  }> = [
    {
      key: "missing_invoice",
      title: "1. 缺发票",
      desc: "采购单尚未配齐进项发票",
      count: missingInvoiceRows.length,
      amount: missingInvoiceRows.reduce((s, r) => s + receiptAmount(r), 0),
      color: "#dc2626",
      icon: <FileTextOutlined />,
    },
    {
      key: "pending_bank",
      title: "2. 待配公户流水",
      desc: "有待确认候选或公户直付未关联",
      count: pendingBankRows.length,
      amount: pendingBankRows.reduce((s, r) => s + receiptAmount(r), 0),
      color: "#d97706",
      icon: <BankOutlined />,
    },
    {
      key: "pending_reimburse",
      title: "3. 待报销",
      desc: "已到票且公户无直付，归入报销池",
      count: pendingReimburseRows.length,
      amount: centsToNumber(pendingReimburseRows.reduce((s, r) => s + receiptAmountCents(r), 0n)),
      color: "#2563eb",
      icon: <UserSwitchOutlined />,
    },
    {
      key: "reimburse_paying",
      title: "4. 报销待打款",
      desc: "个人垫付报销单待审批/公户打款",
      count: reimbursePayingRows.length,
      amount: centsToNumber(sumCents(reimbursePayingRows.map((a) => a.total_amount))),
      color: "#7c3aed",
      icon: <AuditOutlined />,
    },
    {
      key: "unclaimed_bank_out",
      title: "5. 未认领公户支出",
      desc: "公户已付出但尚未分配核销",
      count: unclaimedBankOutRows.length,
      amount: centsToNumber(sumCents(unclaimedBankOutRows.map((tx) => tx.amount))),
      color: "#0f766e",
      icon: <CheckCircleOutlined />,
    },
  ];

  const receiptBaseColumns = [
    {
      title: "入库单号",
      dataIndex: "receipt_no",
      width: 145,
      render: (v: string, r: DirectGoodsReceiptDTO) => (
        <Space direction="vertical" size={0}>
          <span className="mono">{v}</span>
          <Tag color={r.status === "posted" ? "green" : "default"} style={{ margin: 0, width: "fit-content" }}>
            {r.status === "posted" ? "已入库" : "草稿"}
          </Tag>
        </Space>
      ),
    },
    {
      title: "平台 / 订单号",
      width: 185,
      render: (_: unknown, r: DirectGoodsReceiptDTO) => (
        <Space direction="vertical" size={0}>
          <span>{r.platform_label}</span>
          <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {r.platform_order_no || "—"}
          </span>
        </Space>
      ),
    },
    { title: "供应商", dataIndex: "supplier_name", width: 170, ellipsis: true, render: (v?: string) => v || "—" },
    { title: "日期", width: 105, render: (_: unknown, r: DirectGoodsReceiptDTO) => r.order_date || r.receipt_date },
    {
      title: "采购金额",
      width: 115,
      align: "right" as const,
      render: (_: unknown, r: DirectGoodsReceiptDTO) => (
        <span className="mono-num">¥{fmtMoney(receiptAmount(r))}</span>
      ),
    },
    {
      title: "发票状态",
      width: 260,
      render: (_: unknown, r: DirectGoodsReceiptDTO) => {
        const fs = r.finance_summary;
        const st = fs?.invoice_status;
        const redExceeded = Boolean(fs?.red_offset_exceeded);
        const overAmt = fs?.red_offset_over_amount;
        const costCents = centsOf(Number(fs?.purchase_cost_amount ?? receiptAmount(r)));
        const invCents = centsOf(Number(fs?.invoice_amount ?? 0));
        const diffCents = invCents - costCents;
        const isZero = !redExceeded && st === "linked" && diffCents === 0;
        return (
          <div style={{ display: "inline-flex", flexDirection: "column", gap: 2 }}>
            <div style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "nowrap", whiteSpace: "nowrap" }}>
              <BalanceStatusBadge
                size="compact"
                isZero={isZero}
                label={
                  isZero
                    ? "¥0.00 已到票"
                    : st === "unobtained" || !st
                      ? `缺票 ¥${(costCents / 100).toFixed(2)}`
                      : `${invStatusText[st] ?? st} ${diffCents > 0 ? "+" : ""}¥${(diffCents / 100).toFixed(2)}`
                }
              />
              {fs?.invoice_amount && <small className="mono-num" style={{ whiteSpace: "nowrap", flexShrink: 0 }}>已关联 ¥{fs.invoice_amount}</small>}
            </div>
            {redExceeded && (
              <Tooltip title="已关联的蓝票在关联后发生了红冲，导致当前关联金额超过该蓝票红冲后的净剩余额度，请点击「核对详情」解除或重配关联。">
                <Tag color="red" style={{ margin: 0 }}>
                  蓝票红冲超额{overAmt ? ` ¥${overAmt}` : ""}
                </Tag>
              </Tooltip>
            )}
          </div>
        );
      },
    },
    {
      title: "付款诊断",
      width: 135,
      render: (_: unknown, r: DirectGoodsReceiptDTO) => {
        const diag = r.finance_summary?.payment_diagnosis;
        const meta: Record<string, { text: string; color: string }> = {
          bank_paid: { text: "公户已付", color: "green" },
          personal_reimbursed: { text: "个人已报销", color: "green" },
          pending_confirm: { text: "付款待确认", color: "gold" },
          missing_bank_statement: { text: "缺当月流水", color: "red" },
          possible_combined_payment: { text: "疑似合并付款", color: "purple" },
          suspected_personal_advance: { text: "疑似个人垫付", color: "orange" },
          unpaid_or_pending: { text: "待核对付款", color: "default" },
        };
        const item = (diag && meta[diag]) || meta.unpaid_or_pending;
        return (
          <Tooltip title={r.finance_summary?.payment_diagnosis_note || item.text}>
            <Tag color={item.color}>{item.text}</Tag>
          </Tooltip>
        );
      },
    },
    { title: "商品摘要", dataIndex: "item_summary", ellipsis: true },
  ];

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <LinkOutlined style={{ fontSize: 18, color: "var(--brand-primary)" }} />
            <h1 className="wos-page-title">业财闭环待办</h1>
          </div>
          <p className="wos-page-subtitle">
            默认优先匹配公户流水；公户无对应直付流水的已到票采购单自动归入「待报销」，统一在一个工作台处理发票、公户流水与报销闭环。
          </p>
        </div>
        <div className="wos-header-actions">
          <Select
            style={{ width: 220 }}
            placeholder="选择主体"
            value={entityId}
            onChange={setEntityId}
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
          />
          <Input
            style={{ width: 220 }}
            allowClear
            placeholder="搜索单号 / 供应商 / 摘要"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
          />
          <Button icon={<ReloadOutlined />} loading={loading} onClick={() => void loadAll()}>
            刷新
          </Button>
        </div>
      </div>

      {redOffsetExceededRows.length > 0 && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 14 }}
          message={`发现 ${redOffsetExceededRows.length} 笔采购入库单存在「蓝票事后红冲超额关联」`}
          description="已关联的蓝字发票在关联后被部分或全额红冲，导致当前已关联金额超过发票净剩余额度。请点击下方「核对详情」解除超额关联并重新匹配新蓝票。"
          action={
            <Button size="small" danger onClick={() => setActiveQueue("missing_invoice")}>
              查看异常单据 ({redOffsetExceededRows.length})
            </Button>
          }
        />
      )}

      {/* 5 个核心闭环待办队列卡片 */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
          gap: 12,
          marginBottom: 16,
        }}
      >
        {kpis.map((item) => {
          const active = activeQueue === item.key;
          return (
            <div
              key={item.key}
              className="card"
              onClick={() => setActiveQueue(item.key)}
              style={{
                padding: "12px 14px",
                cursor: "pointer",
                border: active ? `2px solid ${item.color}` : "1px solid var(--border-hairline)",
                background: active ? "#f8fafc" : "#fff",
                transition: "all 0.15s ease",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", color: item.color, fontWeight: 600 }}>
                <span>{item.icon} {item.title}</span>
                <Tag color={active ? "blue" : "default"} style={{ margin: 0 }}>{item.count} 笔</Tag>
              </div>
              <div className="mono-num" style={{ fontSize: 18, fontWeight: 700, margin: "6px 0 2px", color: "var(--text-primary)" }}>
                ¥{fmtMoney(item.amount)}
              </div>
              <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{item.desc}</div>
            </div>
          );
        })}
      </div>

      {/* 当前队列操作区 */}
      <div className="card" style={{ padding: 14 }}>
        {activeQueue === "missing_invoice" && (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
              <strong>缺发票采购单（{missingInvoiceRows.length} 笔）</strong>
              <Button size="small" onClick={() => onNavigate("/coffee/invoices-in")}>前往咖啡进项发票池</Button>
            </div>
            <Table
              size="small"
              rowKey="id"
              loading={loading}
              dataSource={missingInvoiceRows}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 笔` }}
              scroll={{ x: 960 }}
              columns={[
                ...receiptBaseColumns,
                {
                  title: "操作",
                  width: 170,
                  fixed: "right",
                  render: (_, r) => (
                    <Space size={0}>
                      {canFinance && r.purchase_source_id && (
                        <Button size="small" type="link" onClick={() => setClaimReceipts([r])}>
                          关联发票
                        </Button>
                      )}
                      <Button size="small" type="link" onClick={() => void openReconDrawer(r, "invoice")}>
                        核对详情
                      </Button>
                    </Space>
                  ),
                },
              ]}
            />
          </>
        )}

        {activeQueue === "pending_bank" && (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
              <strong>待确认公户流水（{pendingBankRows.length} 笔）</strong>
              <Button size="small" onClick={() => onNavigate("/treasury/bank")}>前往银行流水分配</Button>
            </div>
            <Table
              size="small"
              rowKey="id"
              loading={loading}
              dataSource={pendingBankRows}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 笔` }}
              scroll={{ x: 1020 }}
              columns={[
                ...receiptBaseColumns,
                {
                  title: "待处理项",
                  width: 130,
                  render: (_, r) => {
                    const cnt = r.finance_summary?.pending_confirm_count ?? 0;
                    return cnt > 0 ? <Tag color="orange">待确认候选 {cnt}</Tag> : <Tag color="orange">待配公户流水</Tag>;
                  },
                },
                {
                  title: "操作",
                  width: 140,
                  fixed: "right",
                  render: (_, r) => (
                    <Button size="small" type="primary" ghost onClick={() => void openReconDrawer(r, "bank_tx")}>
                      核对 / 配流水
                    </Button>
                  ),
                },
              ]}
            />
          </>
        )}

        {activeQueue === "pending_reimburse" && (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 10 }}>
              <div>
                <strong>待报销采购单（{pendingReimburseRows.length} 笔）</strong>
                <span style={{ marginLeft: 8, fontSize: 12, color: "var(--text-muted)" }}>
                  以下采购单已到票且公户无对应直付流水；若实为公户直付可点「配公户流水」，否则走个人垫付报销
                </span>
              </div>
              <Space>
                {selectedReimburseRows.length > 0 && (
                  <span style={{ fontSize: 13 }}>
                    已选 <b>{selectedReimburseRows.length}</b> 笔，合计 <b className="mono-num">¥{fmtMoney(selectedReimburseTotal)}</b>
                  </span>
                )}
                {canFinance && (
                  <Button
                    type="primary"
                    size="small"
                    disabled={selectedReimburseRows.length === 0}
                    onClick={() => void openBatchReimburseModal()}
                  >
                    一键生成报销单{selectedReimburseRows.length > 0 ? ` (${selectedReimburseRows.length})` : ""}
                  </Button>
                )}
                <Button size="small" onClick={() => onNavigate("/treasury/advances")}>
                  前往个人垫付报销
                </Button>
              </Space>
            </div>
            <Table
              size="small"
              rowKey="id"
              loading={loading}
              dataSource={pendingReimburseRows}
              rowSelection={{
                selectedRowKeys: selectedReimburseIds,
                onChange: (keys) => setSelectedReimburseIds(keys.map(Number)),
              }}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 笔` }}
              scroll={{ x: 1020 }}
              columns={[
                ...receiptBaseColumns,
                {
                  title: "操作",
                  width: 190,
                  fixed: "right",
                  render: (_, r) => (
                    <Space size={0}>
                      <Button size="small" type="link" onClick={() => void openReconDrawer(r, "bank_tx")}>
                        配公户流水
                      </Button>
                      <Button size="small" type="link" onClick={() => void openReconDrawer(r, "personal_advance")}>
                        关联报销单
                      </Button>
                    </Space>
                  ),
                },
              ]}
            />
          </>
        )}

        {activeQueue === "reimburse_paying" && (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
              <strong>报销待审批 / 待公户打款（{reimbursePayingRows.length} 笔）</strong>
              <Space>
                <Button size="small" onClick={() => onNavigate("/treasury/advances")}>个人垫付报销管理</Button>
                <Button size="small" type="primary" onClick={() => onNavigate("/treasury/bank")}>去银行流水认领打款</Button>
              </Space>
            </div>
            <Table
              size="small"
              rowKey="id"
              loading={loading}
              dataSource={reimbursePayingRows}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 笔` }}
              columns={[
                { title: "报销单号", dataIndex: "advance_no", width: 160, render: (v: string) => <span className="mono">{v}</span> },
                { title: "报销人", dataIndex: "employee_name", width: 130, render: (v?: string | null) => v || "—" },
                { title: "申请日期", dataIndex: "claim_date", width: 110 },
                {
                  title: "报销金额",
                  dataIndex: "total_amount",
                  width: 120,
                  align: "right",
                  render: (v: string) => <span className="mono-num">¥{fmtMoney(Number(v || 0))}</span>,
                },
                {
                  title: "包含发票",
                  width: 90,
                  align: "right",
                  render: (_, a) => `${a.items?.length ?? 0} 张`,
                },
                {
                  title: "状态",
                  dataIndex: "status",
                  width: 130,
                  render: (s: string) => {
                    const info = advanceStatusLabel[s] ?? { text: s, color: "default" };
                    return <Tag color={info.color}>{info.text}</Tag>;
                  },
                },
                { title: "备注", dataIndex: "memo", ellipsis: true, render: (v: string) => v || "—" },
                {
                  title: "操作",
                  width: 130,
                  render: () => (
                    <Button size="small" type="link" onClick={() => onNavigate("/treasury/bank")}>
                      去认领打款流水
                    </Button>
                  ),
                },
              ]}
            />
          </>
        )}

        {activeQueue === "unclaimed_bank_out" && (
          <>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
              <strong>未认领公户支出流水（{unclaimedBankOutRows.length} 笔）</strong>
              <Button size="small" type="primary" onClick={() => onNavigate("/treasury/bank")}>前往银行流水分配</Button>
            </div>
            <Table
              size="small"
              rowKey="id"
              loading={loading}
              dataSource={unclaimedBankOutRows}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 笔` }}
              columns={[
                { title: "交易日期", dataIndex: "tx_date", width: 110 },
                { title: "收款方（对手方）", dataIndex: "counterparty_raw", width: 200, ellipsis: true, render: (v: string) => v || "—" },
                {
                  title: "支出金额",
                  dataIndex: "amount",
                  width: 130,
                  align: "right",
                  render: (v: string) => <span className="mono-num">¥{fmtMoney(Number(v || 0))}</span>,
                },
                { title: "流水摘要", dataIndex: "raw_summary", ellipsis: true, render: (v: string) => v || "—" },
                {
                  title: "操作",
                  width: 120,
                  render: () => (
                    <Button size="small" type="link" onClick={() => onNavigate("/treasury/bank")}>
                      去分配核销
                    </Button>
                  ),
                },
              ]}
            />
          </>
        )}
      </div>

      {/* 一键生成个人垫付报销单弹窗 */}
      <Modal
        title={`一键生成个人垫付报销单（已选 ${selectedReimburseRows.length} 笔采购单）`}
        width={720}
        open={reimburseOpen}
        onCancel={() => { if (!reimburseBusy) setReimburseOpen(false); }}
        onOk={() => void submitBatchReimburse()}
        okText={`确认生成报销单（${reimburseInvoices.length} 张发票）`}
        cancelText="取消"
        confirmLoading={reimburseBusy}
        okButtonProps={{
          disabled:
            reimburseLoading ||
            !reimburseEmployeeId ||
            !reimburseExpAccId ||
            reimburseInvoices.length === 0,
        }}
      >
        {reimburseError && <Alert type="error" showIcon message={reimburseError} style={{ marginBottom: 12 }} />}
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 12, marginBottom: 12 }}>
          <label>
            报销人（垫付人）
            <Select
              style={{ width: "100%", marginTop: 4 }}
              placeholder="选择员工/垫付人"
              value={reimburseEmployeeId}
              onChange={setReimburseEmployeeId}
              options={employees.map((e) => ({ value: e.id, label: e.name }))}
            />
          </label>
          <label>
            申请日期
            <Input
              type="date"
              style={{ marginTop: 4 }}
              value={reimburseDate}
              onChange={(e) => setReimburseDate(e.target.value)}
            />
          </label>
          <label>
            费用科目
            <Select
              style={{ width: "100%", marginTop: 4 }}
              placeholder="选择费用科目"
              value={reimburseExpAccId}
              onChange={setReimburseExpAccId}
              options={expenseAccounts.map((a) => ({ value: a.id, label: `${a.code} ${a.name}` }))}
            />
          </label>
          <label>
            报销备注
            <Input
              style={{ marginTop: 4 }}
              value={reimburseMemo}
              onChange={(e) => setReimburseMemo(e.target.value)}
            />
          </label>
        </div>
        <div style={{ marginBottom: 8, fontWeight: 600 }}>
          自动带入的已关联发票（{reimburseInvoices.length} 张，合计 ¥
          {formatCents(sumCents(reimburseInvoices.map((i) => i.amount)))}）
        </div>
        <Table
          size="small"
          loading={reimburseLoading}
          rowKey="invoice_id"
          pagination={false}
          scroll={{ y: 240 }}
          dataSource={reimburseInvoices}
          columns={[
            { title: "发票号", dataIndex: "invoice_no", width: 150, render: (v: string) => <span className="mono">{v}</span> },
            { title: "销方/供应商", dataIndex: "party_name", ellipsis: true },
            {
              title: "来源入库单",
              dataIndex: "receipt_nos",
              width: 170,
              render: (arr: string[]) => <span className="mono">{arr.join("、")}</span>,
            },
            {
              title: "报销金额",
              dataIndex: "amount",
              width: 110,
              align: "right",
              render: (v: string) => <span className="mono-num">¥{fmtMoney(Number(v || 0))}</span>,
            },
          ]}
        />
      </Modal>

      {/* 关联进项发票弹窗（复用咖啡进项关联组件） */}
      {claimReceipts.length > 0 && (
        <PurchaseInvoiceClaimModal canAssign={canFinance}
          receipts={claimReceipts}
          onClose={() => setClaimReceipts([])}
          onSaved={() => {
            setClaimReceipts([]);
            onNotify("发票关联已更新");
            void loadAll();
          }}
        />
      )}

      {/* 业财核对与关联抽屉 */}
      <Drawer
        title={drawerReceipt ? `业财核对 · ${drawerReceipt.receipt_no}（${drawerReceipt.supplier_name || "未标供应商"}）` : "业财核对"}
        width={760}
        open={!!drawerReceipt}
        onClose={() => setDrawerReceipt(null)}
        extra={
          drawerReceipt?.purchase_source_id && (
            <Button size="small" icon={<ReloadOutlined />} loading={drawerBusy} onClick={() => void refreshDrawerRecon()}>
              刷新自动匹配
            </Button>
          )
        }
      >
        {drawerLoading && <Alert type="info" message="正在加载财务核对记录…" showIcon />}
        {!drawerLoading && drawerRecon && (
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
              {(() => {
                const costCents = centsOf(Number(drawerRecon.summary.purchase_cost_amount ?? (drawerReceipt ? receiptAmount(drawerReceipt) : 0)));
                const invCents = centsOf(Number(drawerRecon.summary.invoice_amount ?? 0));
                const diffCents = invCents - costCents;
                const matched = drawerRecon.summary.invoice_status === "linked" && diffCents === 0 && !drawerRecon.summary.red_offset_exceeded;
                return (
                  <BalanceStatusBadge
                    size="large"
                    isZero={matched}
                    label={
                      matched
                        ? "发票差额 ¥0.00（已匹配）"
                        : `发票差额 ${diffCents > 0 ? "+" : ""}¥${(diffCents / 100).toFixed(2)}（${invStatusText[drawerRecon.summary.invoice_status] ?? drawerRecon.summary.invoice_status}）`
                    }
                  />
                );
              })()}
              <Tag color={drawerRecon.summary.payment_status === "paid" ? "green" : "orange"}>
                公户付款：{payStatusText[drawerRecon.summary.payment_status] ?? drawerRecon.summary.payment_status}
              </Tag>
              <Tag color={drawerRecon.summary.personal_advance_status === "linked" ? "green" : "default"}>
                个人垫付：{paStatusText[drawerRecon.summary.personal_advance_status] ?? drawerRecon.summary.personal_advance_status}
              </Tag>
              <Tag color={drawerRecon.summary.expense_status === "paid" ? "green" : "default"}>
                报销：{expStatusText[drawerRecon.summary.expense_status] ?? drawerRecon.summary.expense_status}
              </Tag>
            </div>

            <div>
              <strong style={{ display: "block", marginBottom: 8 }}>已关联 / 待确认记录（{drawerRecon.links.length}）</strong>
              <Table
                size="small"
                rowKey="id"
                pagination={false}
                dataSource={drawerRecon.links}
                locale={{ emptyText: "暂无已关联记录，可在下方搜索并关联公户流水或报销单" }}
                columns={[
                  { title: "类型", dataIndex: "link_kind", width: 110, render: (k: string) => linkKindLabel[k] ?? k },
                  { title: "单号", dataIndex: "doc_no", width: 140, render: (v: string) => <span className="mono">{v}</span> },
                  { title: "日期", dataIndex: "doc_date", width: 100 },
                  { title: "对方/备注", dataIndex: "party_name", ellipsis: true },
                  {
                    title: "金额",
                    dataIndex: "amount",
                    width: 100,
                    align: "right",
                    render: (v: string) => <span className="mono-num">¥{v}</span>,
                  },
                  {
                    title: "状态",
                    dataIndex: "status",
                    width: 90,
                    render: (s: string) => (
                      <Tag color={s === "active" ? "green" : "orange"}>{s === "active" ? "已确认" : "待确认"}</Tag>
                    ),
                  },
                  {
                    title: "操作",
                    width: 130,
                    render: (_, lk) =>
                      canFinance ? (
                        <Space size={0}>
                          {lk.status === "pending_confirm" && (
                            <Button
                              size="small"
                              type="link"
                              disabled={drawerBusy}
                              onClick={() => void linkRecord(lk.link_kind, lk.target_id, lk.linked_amount ?? undefined)}
                            >
                              确认
                            </Button>
                          )}
                          <Popconfirm title="确认解除这条关联？" onConfirm={() => void releaseLink(lk.id)}>
                            <Button size="small" type="link" danger disabled={drawerBusy}>
                              解除
                            </Button>
                          </Popconfirm>
                        </Space>
                      ) : "—",
                  },
                ]}
              />
            </div>

            {canFinance && (
              <div>
                <strong style={{ display: "block", marginBottom: 8 }}>搜索并手动关联</strong>
                <Space style={{ marginBottom: 8 }} wrap>
                  <Select
                    style={{ width: 150 }}
                    value={candKind}
                    onChange={(v) => {
                      setCandKind(v);
                      void searchCandidates(v, candKeyword);
                    }}
                    options={[
                      { value: "bank_tx", label: "公户付款流水" },
                      { value: "personal_advance", label: "个人垫付报销" },
                      { value: "operating_expense", label: "报销/费用单" },
                      { value: "invoice", label: "进项发票" },
                    ]}
                  />
                  <Input
                    style={{ width: 240 }}
                    placeholder="按供应商 / 单号 / 金额搜索"
                    value={candKeyword}
                    onChange={(e) => setCandKeyword(e.target.value)}
                    onPressEnter={() => void searchCandidates()}
                  />
                  <Button type="primary" loading={candLoading} onClick={() => void searchCandidates()}>
                    搜索候选
                  </Button>
                </Space>
                <Table
                  size="small"
                  rowKey={(c) => `${c.link_kind}-${c.target_id}`}
                  loading={candLoading}
                  pagination={{ pageSize: 8 }}
                  dataSource={candidates}
                  locale={{ emptyText: "未找到匹配的候选单据（公户无此付款时，请走个人垫付报销）" }}
                  columns={[
                    { title: "单号", dataIndex: "doc_no", width: 135, render: (v: string) => <span className="mono">{v}</span> },
                    { title: "日期", dataIndex: "doc_date", width: 100 },
                    {
                      title: "对方 / 摘要",
                      render: (_, c) => (
                        <Tooltip title={c.memo}>
                          <span>{c.party_name || c.memo || "—"}</span>
                        </Tooltip>
                      ),
                    },
                    {
                      title: "金额",
                      dataIndex: "amount",
                      width: 100,
                      align: "right",
                      render: (v: string) => <span className="mono-num">¥{v}</span>,
                    },
                    {
                      title: "操作",
                      width: 80,
                      render: (_, c) => (
                        <Button
                          size="small"
                          type="link"
                          disabled={drawerBusy}
                          onClick={() => void linkRecord(c.link_kind, c.target_id)}
                        >
                          关联
                        </Button>
                      ),
                    },
                  ]}
                />
              </div>
            )}
          </Space>
        )}
      </Drawer>
    </div>
  );
}
