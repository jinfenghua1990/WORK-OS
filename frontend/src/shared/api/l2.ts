export interface AccountItem {
  id: number;
  code: string;
  name: string;
  category: "asset" | "liability" | "equity" | "cost" | "revenue" | "expense" | "suspense";
  normal_side: "debit" | "credit";
  parent_code: string | null;
  requires_party: boolean;
  requires_business_line: boolean;
  requires_project: boolean;
  is_system: boolean;
  is_active: boolean;
  created_at: string;
}

export interface AccountingPeriodItem {
  id: number;
  entity_id: number;
  period_ym: string;
  status: "open" | "closing_pending" | "closed";
  is_opening: boolean;
  locked_at: string | null;
  locked_by: number | null;
  close_checklist_json: Record<string, unknown>;
  created_at: string;
}

export interface CloseCheckItem {
  code: string;
  title: string;
  passed: boolean;
  blocking: boolean;
  detail: string;
}

export interface PeriodCloseCheck {
  period_id: number;
  entity_id: number;
  period_ym: string;
  status: string;
  can_close: boolean;
  checks: CloseCheckItem[];
}

export interface JournalLineItem {
  id: number;
  line_no: number;
  account_id: number;
  account_code: string | null;
  account_name: string | null;
  business_line_id: number | null;
  project_id: number | null;
  party_id: number | null;
  party_name: string | null;
  memo: string;
  currency_code: string;
  orig_debit: string;
  orig_credit: string;
  exchange_rate: string;
  rate_date: string | null;
  rate_source: string | null;
  base_debit: string;
  base_credit: string;
}

export interface JournalEntryItem {
  id: number;
  entry_no: string;
  entity_id: number;
  entry_date: string;
  period_ym: string;
  entry_type: "opening" | "auto" | "manual" | "reversal";
  description: string;
  source_type: string | null;
  source_id: string | null;
  idempotency_key: string | null;
  status: "draft" | "posted" | "reversed";
  total_base_debit: string;
  total_base_credit: string;
  evidence_file_id: number | null;
  reversed_by_entry_id: number | null;
  reverses_entry_id: number | null;
  created_by: number;
  posted_by: number | null;
  posted_at: string | null;
  created_at: string;
  lines: JournalLineItem[];
}

export interface SubledgerItemDTO {
  id: number;
  item_no: string;
  item_type: "ar" | "ap" | "employee_ap" | "advance_in" | "advance_out";
  entity_id: number;
  business_line_id: number | null;
  party_id: number;
  party_name: string | null;
  account_id: number;
  account_code: string | null;
  account_name: string | null;
  source_type: string | null;
  source_id: string | null;
  doc_date: string;
  due_date: string | null;
  currency_code: string;
  orig_amount: string;
  exchange_rate: string;
  base_amount: string;
  settled_orig_amount: string;
  settled_base_amount: string;
  remaining_orig_amount: string;
  remaining_base_amount: string;
  status: "open" | "partial" | "settled" | "cancelled";
  journal_entry_id: number | null;
  memo: string;
  created_at: string;
}

export interface SubledgerSettlementDTO {
  journal_status: string | null;
  id: number;
  settlement_no: string;
  subledger_item_id: number;
  entity_id: number;
  settlement_date: string;
  period_ym: string;
  currency_code: string;
  settled_orig_amount: string;
  settlement_rate: string;
  bank_base_amount: string;
  book_base_amount: string;
  realized_fx_diff: string;
  cash_account_id: number;
  fx_account_id: number | null;
  journal_entry_id: number | null;
  memo: string;
  created_by: number;
  created_at: string;
}

export interface ApprovalRequestDTO {
  id: number;
  request_no: string;
  entity_id: number | null;
  approval_type: string;
  target_type: string;
  target_id: string;
  status: "pending" | "approved" | "rejected" | "cancelled";
  requested_by: number;
  requested_by_name: string | null;
  requested_at: string;
  request_note: string;
  approved_by: number | null;
  approved_by_name: string | null;
  approved_at: string | null;
  decision_note: string | null;
  payload_json: Record<string, unknown>;
}

export interface TrialBalanceRowDTO {
  account_id: number;
  account_code: string;
  account_name: string;
  category: string;
  normal_side: string;
  debit_total: string;
  credit_total: string;
  net_balance: string;
}

export interface TrialBalanceDTO {
  entity_id: number;
  period_ym: string | null;
  total_debit: string;
  total_credit: string;
  balanced: boolean;
  rows: TrialBalanceRowDTO[];
}

import { notifyIfSessionExpired } from "./client";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: "include",
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  notifyIfSessionExpired(res.status, url);
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = err.message || err.detail || msg;
    } catch {
      // ignore non-json
    }
    throw new Error(msg);
  }
  const text = await res.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    throw new Error("服务响应格式异常，请稍后重试");
  }
}

export const l2Api = {
  accounts: (category?: string) =>
    req<AccountItem[]>(category ? `/api/v1/ledger/accounts?category=${encodeURIComponent(category)}` : "/api/v1/ledger/accounts"),
  createAccount: (payload: {
    code: string;
    name: string;
    category: AccountItem["category"];
    normal_side: "debit" | "credit";
    parent_code?: string;
    requires_party?: boolean;
    requires_business_line?: boolean;
    requires_project?: boolean;
  }) => req<AccountItem>("/api/v1/ledger/accounts", { method: "POST", body: JSON.stringify(payload) }),

  periods: (entityId?: number) =>
    req<AccountingPeriodItem[]>(entityId ? `/api/v1/ledger/periods?entity_id=${entityId}` : "/api/v1/ledger/periods"),
  createPeriod: (payload: { entity_id: number; period_ym: string; is_opening: boolean }) =>
    req<AccountingPeriodItem>("/api/v1/ledger/periods", { method: "POST", body: JSON.stringify(payload) }),
  closeCheck: (periodId: number) => req<PeriodCloseCheck>(`/api/v1/ledger/periods/${periodId}/close-check`),
  requestClose: (periodId: number, note: string, autoApprove = false) =>
    req<ApprovalRequestDTO>(`/api/v1/ledger/periods/${periodId}/request-close`, {
      method: "POST",
      body: JSON.stringify({ note, auto_approve: autoApprove }),
    }),

  journals: (params?: { entity_id?: number; period_ym?: string; status?: string }) => {
    const qs = new URLSearchParams();
    if (params?.entity_id) qs.set("entity_id", String(params.entity_id));
    if (params?.period_ym) qs.set("period_ym", params.period_ym);
    if (params?.status) qs.set("status", params.status);
    const q = qs.toString();
    return req<JournalEntryItem[]>(q ? `/api/v1/ledger/journals?${q}` : "/api/v1/ledger/journals");
  },
  createJournal: (payload: {
    entity_id: number;
    entry_date: string;
    entry_type: "opening" | "manual";
    description: string;
    evidence_file_id?: number | null;
    lines: Array<{
      account_id: number;
      business_line_id?: number | null;
      party_id?: number | null;
      memo?: string;
      currency_code: string;
      orig_debit: string;
      orig_credit: string;
      exchange_rate: string;
    }>;
  }) => req<JournalEntryItem>("/api/v1/ledger/journals", { method: "POST", body: JSON.stringify(payload) }),
  deleteDraftJournal: (entryId: number) =>
    req<{ status: string }>(`/api/v1/ledger/journals/${entryId}`, { method: "DELETE" }),
  submitJournalApproval: (entryId: number, note: string) =>
    req<ApprovalRequestDTO>(`/api/v1/ledger/journals/${entryId}/submit-approval`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),
  postJournal: (entryId: number) =>
    req<JournalEntryItem>(`/api/v1/ledger/journals/${entryId}/post`, {
      method: "POST",
    }),
  reverseJournal: (entryId: number, reversal_date: string, reason: string) =>
    req<JournalEntryItem>(`/api/v1/ledger/journals/${entryId}/reverse`, {
      method: "POST",
      body: JSON.stringify({ reversal_date, reason }),
    }),

  subledgerItems: (params?: { entity_id?: number; item_type?: string; status?: string }) => {
    const qs = new URLSearchParams();
    if (params?.entity_id) qs.set("entity_id", String(params.entity_id));
    if (params?.item_type) qs.set("item_type", params.item_type);
    if (params?.status) qs.set("status", params.status);
    const q = qs.toString();
    return req<SubledgerItemDTO[]>(q ? `/api/v1/ledger/subledger-items?${q}` : "/api/v1/ledger/subledger-items");
  },
  createSubledgerItem: (payload: {
    item_type: SubledgerItemDTO["item_type"];
    entity_id: number;
    party_id: number;
    doc_date: string;
    due_date?: string | null;
    currency_code: string;
    orig_amount: string;
    exchange_rate: string;
    memo?: string;
    auto_post_journal: boolean;
  }) => req<SubledgerItemDTO>("/api/v1/ledger/subledger-items", { method: "POST", body: JSON.stringify(payload) }),
  settleSubledgerItem: (
    itemId: number,
    payload: { settlement_date: string; settled_orig_amount: string; settlement_rate: string; memo?: string },
  ) =>
    req<SubledgerSettlementDTO>(`/api/v1/ledger/subledger-items/${itemId}/settle`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  settlements: (entityId?: number) =>
    req<SubledgerSettlementDTO[]>(entityId ? `/api/v1/ledger/settlements?entity_id=${entityId}` : "/api/v1/ledger/settlements"),

  approvals: (status?: string) =>
    req<ApprovalRequestDTO[]>(status ? `/api/v1/ledger/approvals?status=${encodeURIComponent(status)}` : "/api/v1/ledger/approvals"),
  approveRequest: (requestId: number, note: string) =>
    req<ApprovalRequestDTO>(`/api/v1/ledger/approvals/${requestId}/approve`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),
  rejectRequest: (requestId: number, note: string) =>
    req<ApprovalRequestDTO>(`/api/v1/ledger/approvals/${requestId}/reject`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),
  cancelRequest: (requestId: number, note: string) =>
    req<ApprovalRequestDTO>(`/api/v1/ledger/approvals/${requestId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),

  trialBalance: (entityId: number, periodYm?: string) => {
    const qs = new URLSearchParams({ entity_id: String(entityId) });
    if (periodYm) qs.set("period_ym", periodYm);
    return req<TrialBalanceDTO>(`/api/v1/ledger/trial-balance?${qs.toString()}`);
  },
};
