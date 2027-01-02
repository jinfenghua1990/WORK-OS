import type { ApprovalRequestDTO } from "./l2";

export interface BankAccountDTO {
  id: number;
  entity_id: number;
  account_code: string;
  account_name: string;
  bank_name: string;
  account_number_mask: string;
  currency_code: string;
  gl_account_id: number;
  gl_account_code: string | null;
  is_active: boolean;
  created_at: string;
}

export type BankTxAccountingMode = "subledger" | "direct" | "internal_transfer" | "suspense";

export type BankTxClaimStatus =
  | "unclaimed"
  | "pending_approval"
  | "claimed_subledger"
  | "claimed_suspense"
  | "claimed_direct"
  | "claimed_transfer"
  | "ignored";

export interface BankTxAllocationDTO {
  id: number;
  line_no: number;
  account_id: number;
  account_code: string | null;
  account_name: string | null;
  account_category: string | null;
  amount: string;
  business_line_id: number | null;
  project_id: number | null;
  party_id: number | null;
  party_name: string | null;
  memo: string;
  journal_entry_id: number | null;
}

export interface BankTxAllocationInput {
  account_id: number;
  amount: string;
  business_line_id?: number | null;
  project_id?: number | null;
  party_id?: number | null;
  memo?: string;
}

export interface PostableAccountDTO {
  id: number;
  code: string;
  name: string;
  category: string;
  normal_side: string;
  requires_party: boolean;
  requires_business_line: boolean;
  requires_project: boolean;
}

export interface BankTransactionDTO {
  booked_subjects?:Record<string,string>;
  accounting_account_id?:number|null;
  id: number;
  entity_id: number;
  bank_account_id: number;
  bank_account_code: string | null;
  bank_account_name: string | null;
  import_batch_id: number | null;
  evidence_file_id: number | null;
  original_headers?: string[] | null;
  original_cells?: string[] | null;
  source_batch_code?: string | null;
  source_file_name?: string | null;
  tx_date: string;
  period_ym: string;
  direction: "in" | "out";
  amount: string;
  currency_code: string;
  raw_summary: string;
  counterparty_raw: string;
  raw_account_ref: string;
  source_system: string;
  source_key: string;
  archived?: boolean;
  claim_status: BankTxClaimStatus;
  accounting_mode: BankTxAccountingMode | null;
  counter_bank_account_id: number | null;
  counter_bank_account_code: string | null;
  counter_bank_account_name: string | null;
  business_line_id: number | null;
  project_id: number | null;
  party_id: number | null;
  party_name: string | null;
  claimed_subledger_item_id: number | null;
  subledger_settlement_id: number | null;
  journal_entry_id: number | null;
  allocations: BankTxAllocationDTO[];
  processing_memo: string;
  claimed_by: number | null;
  claimed_at: string | null;
  created_at: string;
}

export interface BankTxDirectionTotalDTO {
  direction: "in" | "out";
  currency_code: string;
  total_amount: string;
}

export interface BankTxPeriodCountDTO {
  period_ym: string;
  count: number;
}

export interface BankTxSummaryDTO {
  total: number;
  by_status: Record<string, number>;
  by_direction: BankTxDirectionTotalDTO[];
  periods: BankTxPeriodCountDTO[];
  earliest_date: string | null;
  latest_date: string | null;
}

export interface InvoiceLineDTO {
  id: number;
  line_no: number;
  item_name: string;
  tax_rate: string;
  amount_excl_tax: string;
  tax_amount: string;
  total_amount: string;
}

export interface InvoiceDTO {
  raw_invoice_fields?: Record<string, string>;
  allocation_status?: "unassigned" | "partial" | "assigned" | "invalid";
  allocation_count?: number;
  project_claim_status?: "unassigned_business" | "available" | "claimed" | "blocked_red" | "not_required";
  coffee_linked_amount?: string | null;
  coffee_available_amount?: string | null;
  coffee_order_links?: {link_id:number;source_id:number;order_no:string;platform_code:string;
    supplier_name:string;status:"active"|"pending_confirm";amount:string|null}[];
  project_claims?: {target_id:number;code:string|null;name:string|null;claimed_at?:string|null}[];
  legacy_only?: boolean;
  id: number;
  entity_id: number;
  direction: "input" | "output";
  invoice_no: string;
  invoice_code: string;
  invoice_type: string;
  is_red: boolean;
  original_invoice_id: number | null;
  original_invoice_no: string | null;
  issue_date: string;
  period_ym: string;
  party_id: number | null;
  counterparty_name: string;
  counterparty_tax_id?: string | null;
  currency_code: string;
  exchange_rate: string;
  amount_excl_tax: string;
  tax_amount: string;
  total_amount: string;
  base_amount_excl_tax: string;
  base_tax_amount: string;
  base_total_amount: string;
  tax_status: "pending" | "verified_deductible" | "non_deductible" | "void";
  tax_cert_period_ym: string | null;
  tax_cert_note: string;
  business_line_id: number | null;
  project_id: number | null;
  accounting_account_id?: number | null;
  accounting_account_code?: string | null;
  historical_subject_hints?:{voucher_no:string;period:string;status:string;subjects:Record<string,string>}[];
  invoice_review?:{label:string;reference:string;note:string;offset:boolean}|null;
  cloud_subject_snapshot?:{status:string;total:string|number;date:string;generated_at:string;
    linked_voucher_lines?:{subject_code:string;subject_name:string;debit:string;credit:string;memo?:string}[];
    group_match?:{voucher_no:string;period:string;status:string;count:number;subject_code:string;
      subject_name:string;net:string;tax:string;gross:string}|null;
    line_comparison?:{cloud_only:{name:string;net:string;tax:string;rate:string;count:number}[];
      local_only:{name:string;net:string;tax:string;rate:string;count:number}[]}|null;
    voucher_context:{number:string;period:string}[];memo_vouchers:{number:string;period:string;status:string}[];
    subjects:{subject_code:string;subject_name:string;debit:string;credit:string}[];
    candidates:{subject_code:string;subject_name:string;debit:string;credit:string}[]}|null;
  accounting_account_name?: string | null;
  booked_subjects?:Record<string,string>;
  booked_account_code?: string | null;
  booked_account_name?: string | null;
  suggested_account_reason?: string;
  suggested_account_samples?: number;
  suggested_account_code?: string | null;
  suggested_account_name?: string | null;
  suggested_matched_rule?: boolean;
  journal_entry_id?: number | null;
  journal_entry_no?: string | null;
  journal_entry_status?: string | null;
  journal_entry_period_ym?: string | null;
  accounting_account_editable?: boolean;
  source_order_refs: string[];
  remark: string;
  import_batch_id: number | null;
  evidence_file_id: number | null;
  linked_subledger_total: string;
  advance_amount?: string | null;
  bound_to_advance: boolean;
  red_offset_status?: "none" | "partial" | "full" | "red";
  red_flushed_amount?: string;
  archive_readonly?: boolean;
  original_lines?: number[];
  pair_candidates?: string[];
  red_offset_invoice_nos?: string[];
  lines: InvoiceLineDTO[];
  created_at: string;
}

export interface InvoicePreviewLineDTO {
  name: string;
  spec: string;
  unit: string;
  quantity: string;
  price: string;
  amount: string;
  rate: string;
  tax: string;
}

export interface InvoicePreviewDTO {
  record: {
    number: string;
    code: string;
    date: string;
    seller: string;
    buyer: string;
    net: string;
    tax: string;
    total: string;
    type: string;
    invoice_status: string;
    is_red: boolean;
  };
  lines: InvoicePreviewLineDTO[];
  source: string;
  restored: boolean;
  extra: { buyer_tax_id: string; seller_tax_id: string; issuer: string; remark: string };
}

export interface ExpenseAllocationDTO {
  id: number;
  allocation_no: string;
  expense_id: number;
  allocation_date: string;
  period_ym: string;
  target_business_line_id: number | null;
  target_business_line_name: string | null;
  target_project_id: number | null;
  allocation_ratio: string;
  allocated_amount: string;
  status: "active" | "recalled";
  journal_entry_id: number | null;
  recall_journal_entry_id: number | null;
  memo: string;
  created_at: string;
}

export interface OperatingExpenseDTO {
  id: number;
  expense_no: string;
  entity_id: number;
  expense_date: string;
  period_ym: string;
  account_id: number;
  account_code: string | null;
  account_name: string | null;
  business_line_id: number | null;
  business_line_name: string | null;
  party_id: number | null;
  invoice_id: number | null;
  currency_code: string;
  amount: string;
  allocated_amount: string;
  remaining_amount: string;
  allocation_status: "unallocated" | "partial" | "allocated";
  description: string;
  journal_entry_id: number | null;
  allocations: ExpenseAllocationDTO[];
  created_at: string;
}

export interface PersonalAdvanceItemDTO {
  id: number;
  line_no: number;
  invoice_id: number;
  invoice_no: string | null;
  counterparty_name: string | null;
  claim_mode: "expense" | "ap_transfer";
  expense_account_id: number | null;
  expense_account_code: string | null;
  target_ap_subledger_id: number | null;
  business_line_id: number | null;
  project_id: number | null;
  amount: string;
  is_active_binding: boolean;
  memo: string;
}

export interface PersonalAdvanceDTO {
  id: number;
  advance_no: string;
  entity_id: number;
  employee_party_id: number;
  employee_name: string | null;
  claim_date: string;
  period_ym: string;
  currency_code: string;
  total_amount: string;
  status: "draft" | "pending_approval" | "posted" | "settled" | "rejected";
  employee_subledger_item_id: number | null;
  journal_entry_id: number | null;
  memo: string;
  items: PersonalAdvanceItemDTO[];
  created_at: string;
}

export interface TaxUnbilledCohortDTO {
  id: number;
  entity_id: number;
  source_period_ym: string;
  tax_rate: string;
  original_amount: string;
  remaining_amount: string;
  reconciliation_period_id: number | null;
  note: string;
  created_at: string;
}

export interface TaxUnbilledOffsetDTO {
  id: number;
  reconciliation_period_id: number;
  cohort_id: number;
  cohort_source_period_ym: string | null;
  offset_period_ym: string;
  offset_amount: string;
  created_at: string;
}

export interface TaxReconPeriodDTO {
  id: number;
  entity_id: number;
  period_ym: string;
  tax_rate: string;
  taxable_sales_excl_tax: string;
  blue_output_excl_tax: string;
  red_output_excl_tax: string;
  net_invoiced_excl_tax: string;
  unbilled_adjustment: string;
  closing_unbilled_pool: string;
  unbilled_tax_adjustment: string;
  closing_unbilled_tax: string;
  evidence_file_id: number | null;
  status: "draft" | "confirmed";
  journal_entry_id: number | null;
  note: string;
  offsets: TaxUnbilledOffsetDTO[];
  created_at: string;
}

export interface ImportSyncResultDTO {
  batches_scanned: number;
  bank_accounts_created: number;
  bank_transactions_created: number;
  bank_transactions_skipped: number;
  invoices_created: number;
  invoices_skipped: number;
  red_invoices_linked: number;
  parties_created: number;
}

import { notifyIfSessionExpired, requestJson } from "./client";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  return requestJson<T>(url, init, { emptyAsUndefined: true });
}

export interface InvoiceRegisterDTO {
  items: InvoiceDTO[];
  total: number;
  scope_total: number;
  unassigned: number;
  page: number;
  page_size: number;
}

export interface InvoiceImportRecord {
  row:number; invoice_no:string; invoice_code:string; issue_date:string; counterparty_name:string;
  net:string; tax:string; gross:string; status:"new"|"duplicate"|"conflict"; is_red:boolean; original_invoice_no:string|null;
}
export interface InvoiceImportPreview {
  batch_id:number; filename:string; direction:"input"|"output"; entity_id:number; status:string;
  invoices:InvoiceImportRecord[]; errors:string[]; new_count:number; duplicate_count:number;
}
export interface InvoiceImportBatch {
  batch_id:number; filename:string; entity_id:number; status:string; total:number; error_count:number;
}
export const l3Api = {
  previewInvoiceImport: async (direction:"input"|"output",file:File,entityId:number) => {
    const fd=new FormData(); fd.append("file",file); fd.append("entity_id",String(entityId));
    const previewUrl = `/api/v1/treasury/invoice-import/${direction}/preview`;
    const res = await fetch(previewUrl, { method: "POST", credentials: "include", body: fd });
    notifyIfSessionExpired(res.status, previewUrl);
    const result=await res.json().catch(() => ({}));
    if(!res.ok)throw new Error(typeof result.message==="string"?result.message:typeof result.detail==="string"?result.detail:`导入预览失败 (${res.status})`);
    return result as InvoiceImportPreview;
  },
  previewArchivedInvoice: (fileId:number) => req<InvoiceImportPreview>(`/api/v1/treasury/invoice-import/archived/${fileId}`, {method:"POST"}),
  invoiceImportBatches: (direction:"input"|"output")=>req<InvoiceImportBatch[]>(`/api/v1/treasury/invoice-import/${direction}/batches`),
  invoiceImportBatch: (id:number)=>req<InvoiceImportPreview>(`/api/v1/treasury/invoice-import/batch/${id}`),
  confirmInvoiceImport: (id:number)=>req<{created:number;duplicates:number;already_confirmed:boolean}>(`/api/v1/treasury/invoice-import/${id}/confirm`,{method:"POST"}),

  invoiceRegister: (direction: "input" | "output", params: {entity_id?:number; business_line_id?:number; year?:number; month?:number; is_red?:boolean; subject_state?:string; assignment:string; search:string; page:number; page_size:number}) => {
    const query = new URLSearchParams();
    for (const [key,value] of Object.entries(params)) if (value !== undefined && value !== "") query.set(key, String(value));
    return req<InvoiceRegisterDTO>(`/api/v1/treasury/invoice-register/${direction}?${query}`);
  },
  invoiceFacePreview: (id: number) => req<InvoicePreviewDTO>(`/api/v1/treasury/invoices/${id}/preview`),
  updateInvoiceBusinessLine: (id: number, business_line_id: number | null) =>
    req<InvoiceDTO>(`/api/v1/treasury/invoices/${id}/business-line`, {
      method: "PATCH",
      body: JSON.stringify({ business_line_id }),
    }),
  batchUpdateInvoiceBusinessLine: (invoice_ids: number[], business_line_id: number | null) =>
    req<{ updated: InvoiceDTO[]; updated_count: number; skipped: { id: number; invoice_no: string; reason: string }[] }>(
      "/api/v1/treasury/invoices/business-line/batch",
      {
        method: "POST",
        body: JSON.stringify({ invoice_ids, business_line_id }),
      },
    ),
  syncFromImports: (entityId?: number) =>
    req<ImportSyncResultDTO>(
      entityId ? `/api/v1/treasury/sync-from-imports?entity_id=${entityId}` : "/api/v1/treasury/sync-from-imports",
      { method: "POST" },
    ),

  bankAccounts: (entityId?: number) =>
    req<BankAccountDTO[]>(entityId ? `/api/v1/treasury/bank-accounts?entity_id=${entityId}` : "/api/v1/treasury/bank-accounts"),
  createBankAccount: (payload: {
    entity_id: number;
    account_code: string;
    account_name: string;
    bank_name?: string;
    account_number_mask?: string;
    currency_code: string;
  }) => req<BankAccountDTO>("/api/v1/treasury/bank-accounts", { method: "POST", body: JSON.stringify(payload) }),

  bankTransactions: (params?: { entity_id?: number; bank_account_id?: number; claim_status?: string; direction?: string; period_ym?: string; keyword?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.entity_id) qs.set("entity_id", String(params.entity_id));
    if (params?.bank_account_id) qs.set("bank_account_id", String(params.bank_account_id));
    if (params?.claim_status) qs.set("claim_status", params.claim_status);
    if (params?.direction) qs.set("direction", params.direction);
    if (params?.period_ym) qs.set("period_ym", params.period_ym);
    if (params?.keyword) qs.set("keyword", params.keyword);
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.offset) qs.set("offset", String(params.offset));
    const q = qs.toString();
    return req<BankTransactionDTO[]>(q ? `/api/v1/treasury/bank-transactions?${q}` : "/api/v1/treasury/bank-transactions");
  },
  bankTxSummary: (params?: { entity_id?: number; bank_account_id?: number; claim_status?: string; direction?: string; period_ym?: string; keyword?: string }) => {
    const qs = new URLSearchParams();
    if (params?.entity_id) qs.set("entity_id", String(params.entity_id));
    if (params?.bank_account_id) qs.set("bank_account_id", String(params.bank_account_id));
    if (params?.claim_status) qs.set("claim_status", params.claim_status);
    if (params?.direction) qs.set("direction", params.direction);
    if (params?.period_ym) qs.set("period_ym", params.period_ym);
    if (params?.keyword) qs.set("keyword", params.keyword);
    const q = qs.toString();
    return req<BankTxSummaryDTO>(q ? `/api/v1/treasury/bank-transactions/summary?${q}` : "/api/v1/treasury/bank-transactions/summary");
  },
  claimBankTx: (
    txId: number,
    payload: {
      accounting_mode: BankTxAccountingMode;
      subledger_item_id?: number | null;
      counter_bank_account_id?: number | null;
      allocations?: BankTxAllocationInput[];
      settlement_rate?: string;
      business_line_id?: number | null;
      project_id?: number | null;
      party_id?: number | null;
      note?: string;
      auto_approve?: boolean;
    },
  ) =>
    req<Record<string, unknown>>(`/api/v1/treasury/bank-transactions/${txId}/claim`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reclassifyBankTx: (txId: number, payload: { allocations: BankTxAllocationInput[]; note?: string; auto_approve?: boolean }) =>
    req<Record<string, unknown>>(`/api/v1/treasury/bank-transactions/${txId}/reclassify`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  postableAccounts: (category?: string) => {
    const q = category ? `?category=${encodeURIComponent(category)}` : "";
    return req<PostableAccountDTO[]>(`/api/v1/treasury/postable-accounts${q}`);
  },
  updateBankTxDimensions: (
    txId: number,
    payload: {
      business_line_id?: number | null;
      project_id?: number | null;
      party_id?: number | null;
      processing_memo?: string;
    },
  ) =>
    req<BankTransactionDTO>(`/api/v1/treasury/bank-transactions/${txId}/dimensions`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),

  inputInvoices: (params?: { entity_id?: number; period_ym?: string; tax_status?: string; only_available_for_advance?: boolean; employee_party_id?: number; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.entity_id) qs.set("entity_id", String(params.entity_id));
    if (params?.period_ym) qs.set("period_ym", params.period_ym);
    if (params?.tax_status) qs.set("tax_status", params.tax_status);
    if (params?.employee_party_id) qs.set("employee_party_id", String(params.employee_party_id));
    if (params?.only_available_for_advance) qs.set("only_available_for_advance", "true");
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.offset) qs.set("offset", String(params.offset));
    const q = qs.toString();
    return req<InvoiceDTO[]>(q ? `/api/v1/treasury/invoices/input?${q}` : "/api/v1/treasury/invoices/input");
  },
  createInputInvoice: (payload: Record<string, unknown>) =>
    req<InvoiceDTO>("/api/v1/treasury/invoices/input", { method: "POST", body: JSON.stringify(payload) }),

  outputInvoices: (params?: { entity_id?: number; period_ym?: string; tax_status?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params?.entity_id) qs.set("entity_id", String(params.entity_id));
    if (params?.period_ym) qs.set("period_ym", params.period_ym);
    if (params?.tax_status) qs.set("tax_status", params.tax_status);
    if (params?.limit) qs.set("limit", String(params.limit));
    if (params?.offset) qs.set("offset", String(params.offset));
    const q = qs.toString();
    return req<InvoiceDTO[]>(q ? `/api/v1/treasury/invoices/output?${q}` : "/api/v1/treasury/invoices/output");
  },
  allInvoices: async (
    direction: "input" | "output",
    params?: { entity_id?: number; period_ym?: string; tax_status?: string; pageSize?: number },
  ): Promise<InvoiceDTO[]> => {
    const pageSize = Math.max(1, Math.min(1000, params?.pageSize ?? 500));
    const all: InvoiceDTO[] = [];
    let offset = 0;
    for (;;) {
      const batch =
        direction === "input"
          ? await l3Api.inputInvoices({
              entity_id: params?.entity_id,
              period_ym: params?.period_ym,
              tax_status: params?.tax_status,
              limit: pageSize,
              offset,
            })
          : await l3Api.outputInvoices({
              entity_id: params?.entity_id,
              period_ym: params?.period_ym,
              tax_status: params?.tax_status,
              limit: pageSize,
              offset,
            });
      all.push(...batch);
      if (batch.length < pageSize) break;
      offset += batch.length;
    }
    return all;
  },
  createOutputInvoice: (payload: Record<string, unknown>) =>
    req<InvoiceDTO>("/api/v1/treasury/invoices/output", { method: "POST", body: JSON.stringify(payload) }),

  submitInvoiceTaxCertChange: (
    invoiceId: number,
    payload: { to_status: InvoiceDTO["tax_status"]; event_date: string; tax_period_ym: string; note?: string; auto_approve?: boolean },
  ) =>
    req<ApprovalRequestDTO>(`/api/v1/treasury/invoices/${invoiceId}/tax-cert-change`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  linkInvoiceSubledger: (invoiceId: number, payload: { subledger_item_id: number; linked_amount: string; memo?: string }) =>
    req<Record<string, unknown>>(`/api/v1/treasury/invoices/${invoiceId}/link-subledger`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  expenses: (entityId?: number) =>
    req<OperatingExpenseDTO[]>(entityId ? `/api/v1/treasury/expenses?entity_id=${entityId}` : "/api/v1/treasury/expenses"),
  createExpense: (payload: {
    entity_id: number;
    expense_date: string;
    account_id: number;
    business_line_id?: number | null;
    currency_code: string;
    amount: string;
    description: string;
  }) => req<OperatingExpenseDTO>("/api/v1/treasury/expenses", { method: "POST", body: JSON.stringify(payload) }),
  allocateExpense: (
    expenseId: number,
    payload: {
      allocation_date: string;
      splits: Array<{ target_business_line_id?: number | null; target_project_id?: number | null; allocated_amount: string; memo?: string }>;
    },
  ) =>
    req<ExpenseAllocationDTO[]>(`/api/v1/treasury/expenses/${expenseId}/allocate`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  recallAllocation: (allocationId: number, payload: { recall_date: string; reason: string }) =>
    req<Record<string, unknown>>(`/api/v1/treasury/expense-allocations/${allocationId}/recall`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  personalAdvances: (entityId?: number) =>
    req<PersonalAdvanceDTO[]>(entityId ? `/api/v1/treasury/personal-advances?entity_id=${entityId}` : "/api/v1/treasury/personal-advances"),
  createPersonalAdvance: (payload: {
    entity_id: number;
    employee_party_id: number;
    claim_date: string;
    currency_code: string;
    memo?: string;
    auto_approve?: boolean;
    items: Array<{
      invoice_id: number;
      project_id?: number | null;
      business_line_id?: number | null;
      claim_mode: "expense" | "ap_transfer";
      expense_account_id?: number | null;
      target_ap_subledger_id?: number | null;
      amount: string;
      memo?: string;
    }>;
  }) =>
    req<{ advance: PersonalAdvanceDTO; approval_request: ApprovalRequestDTO }>("/api/v1/treasury/personal-advances", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  taxReconciliations: (entityId?: number) =>
    req<TaxReconPeriodDTO[]>(entityId ? `/api/v1/treasury/tax-reconciliations?entity_id=${entityId}` : "/api/v1/treasury/tax-reconciliations"),
  createTaxReconciliation: (payload: {
    entity_id: number;
    period_ym: string;
    tax_rate: string;
    taxable_sales_excl_tax: string;
    evidence_file_id?: number | null;
    note?: string;
  }) => req<TaxReconPeriodDTO>("/api/v1/treasury/tax-reconciliations", { method: "POST", body: JSON.stringify(payload) }),
  confirmTaxReconciliation: (reconId: number, payload: { evidence_file_id?: number | null; note?: string }) =>
    req<TaxReconPeriodDTO>(`/api/v1/treasury/tax-reconciliations/${reconId}/confirm`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  taxCohorts: (entityId?: number) =>
    req<TaxUnbilledCohortDTO[]>(entityId ? `/api/v1/treasury/tax-unbilled-cohorts?entity_id=${entityId}` : "/api/v1/treasury/tax-unbilled-cohorts"),
  setInvoiceAccountingAccount: (invoiceId: number, accountingAccountId: number | null) =>
    req<{
      id: number;
      accounting_account_id: number | null;
      accounting_account_code: string | null;
      accounting_account_name: string | null;
    }>(`/api/v1/treasury/invoices/${invoiceId}/accounting-account`, {
      method: "PATCH",
      body: JSON.stringify({ accounting_account_id: accountingAccountId }),
    }),
};
