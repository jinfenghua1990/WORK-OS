export interface HealthResponse {
  status: string;
  app_name: string;
  app_env: "development" | "test" | "production";
  app_version: string;
  schema_epoch: string;
  db_ok: boolean;
  alembic_revision: string | null;
  storage_backend: string;
  base_currency: string;
  app_port: number;
  stage: number;
}

export type CapacityLevel = "normal" | "notice" | "warning" | "critical" | "unknown" | "not_configured";

export interface DatabaseCapacity {
  level: CapacityLevel;
  configured: boolean;
  enabled: boolean;
  used_bytes: number | null;
  budget_bytes: number;
  used_pct: number | null;
  remaining_bytes: number | null;
}

export interface DatabaseCapacityReport {
  checked_at: string;
  measurement: "pg_database_size";
  budget_unit: "decimal_mb";
  thresholds: number[];
  business: DatabaseCapacity;
  raw: DatabaseCapacity;
}

export interface CapacityTrend {
  status: "insufficient" | "stale" | "at_capacity" | "not_growing" | "estimated";
  samples: number;
  last_observed_at: string | null;
  last_used_bytes: number | null;
  growth_bytes_per_day: number | null;
  days_to_budget: number | null;
}

export interface CapacityTrendReport {
  status: "ok" | "unavailable";
  business: CapacityTrend | null;
  raw: CapacityTrend | null;
}

export interface SystemMonitorResponse {
  status: string;
  checked_at: string;
  pid: number;
  app_port: number;
  uptime_seconds: number;
  runtime?: {
    environment: HealthResponse["app_env"];
    service: string;
    server: string;
    region: string | null;
    revision: string | null;
    release: string | null;
    runtime: string;
    database: string;
    storage: string;
    storage_protocol: string | null;
  };
  alembic_revision: string | null;
  db: {
    ok: boolean;
    latency_ms: number;
    size: string;
    version?: string | null;
    connections_active: number;
    connections_idle: number;
    connections_total: number;
  };
  capacity?: DatabaseCapacityReport;
  disk: {
    drive: string;
    free_gb: number;
    total_gb: number;
    used_pct: number;
  };
  operations: {
    import_batches_total: number;
    import_batches_attention: number;
    pending_approvals: number;
    audit_logs_total: number;
    latest_audit_at: string | null;
  };
  queues?: {
    services: {
      key: string;
      label: string;
      port: number;
      mode?: "embedded" | "sidecar";
      listening: boolean;
      pending: number;
      states: { queued: number; running: number; done: number; error: number };
    }[];
    backlog: number;
    errors: number;
  };
  db_pool?: {
    size: number;
    checked_out: number;
    max_overflow: number;
    capacity: number;
    overflow_in_use: number;
    pre_ping: boolean;
    recycle_seconds: number;
    use_lifo: boolean;
  } | null;
  latency?: {
    samples: number;
    p50_ms: number | null;
    p95_ms: number | null;
    max_ms: number | null;
    slowest: { route: string; samples: number; p95_ms: number; max_ms: number }[];
  };
}

export interface RoadmapStage {
  stage: number;
  layer: string;
  title: string;
  acceptance: string;
  status: string;
}

export interface UserProfile {
  id: number;
  username: string;
  display_name: string;
  email: string | null;
  phone?: string | null;
  is_active: boolean;
  roles: string[];
  created_at: string;
}

export interface Membership {
  user_id: number;
  entity_id: number;
  business_line_id: number;
  can_classify: boolean;
  enabled?: boolean;
}

export interface ProjectScope {
  entity_id: number;
  entity_name: string;
  business_line_id: number;
  business_line_code: string;
  business_line_name: string;
  can_classify: boolean;
}

export interface RoleItem {
  id: number;
  code: string;
  name: string;
  description: string;
}

export interface AuditLogItem {
  id: number;
  actor_user_id: number | null;
  actor_username: string;
  action: string;
  resource_type: string;
  resource_id: string;
  before_snapshot: Record<string, unknown> | null;
  after_snapshot: Record<string, unknown> | null;
  ip_address: string | null;
  created_at: string;
}

export interface EntityItem {
  id: number;
  code: string;
  name: string;
  tax_id: string | null;
  taxpayer_type: string;
  base_currency: string;
  is_active: boolean;
  created_at: string;
}

export interface BusinessLineItem {
  id: number;
  code: string;
  name: string;
  is_active: boolean;
}

export interface PartyItem {
  employee_user_id?: number | null;
  id: number;
  entity_id: number | null;
  code: string;
  name: string;
  party_roles: string[];
  tax_id: string | null;
  normalized_tax_id: string | null;
  default_currency: string;
  is_active: boolean;
  created_at: string;
}

export interface CurrencyItem {
  code: string;
  name: string;
  symbol: string;
  minor_unit: number;
  is_active: boolean;
}

export interface UomItem {
  code: string;
  name: string;
  category: string;
  decimal_places: number;
  is_active: boolean;
}

export interface TaxRateItem {
  id: number;
  code: string;
  name: string;
  rate: string;
  tax_basis: string;
  effective_from: string;
  effective_to: string | null;
  is_active: boolean;
}

export interface SummaryCounts {
  users: number;
  entities: number;
  business_lines: number;
  parties: number;
  evidence_files: number;
  import_batches: number;
  audit_logs: number;
}

export interface TableColumnPref {
  key: string;
  visible: boolean;
  order: number;
}

export interface EvidenceProcessingInfo {
  batch_id: number;
  batch_code: string;
  batch_type: string;
  status: "uploaded" | "mapped" | "validated" | "confirmed" | "posted" | "dedup_archived" | "rejected";
  total_rows: number;
  effective_new_rows: number;
  dedup_skipped_rows: number;
  non_dedup_warning_rows: number;
  error_rows: number;
  cross_year_warning?: string | null;
  outcome_note?: string | null;
}

export interface EvidenceFileItem {
  id: number;
  entity_id: number | null;
  sha256: string;
  storage_backend: string;
  object_key: string;
  original_filename: string;
  content_type: string;
  byte_size: number;
  file_category: string;
  uploaded_by: number;
  verified_at: string | null;
  created_at: string;
  processing?: EvidenceProcessingInfo | null;
  period_code?: string | null;
  period_source?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  period_rows?: number | null;
  storage_exists?: boolean | null;
}

export interface ImportBatchItem {
  id: number;
  batch_code: string;
  entity_id: number | null;
  batch_type: string;
  evidence_file_id: number;
  template_id: number | null;
  status: "uploaded" | "mapped" | "validated" | "confirmed" | "posted" | "dedup_archived" | "rejected";
  total_rows: number;
  valid_rows: number;
  error_rows: number;
  summary_json: Record<string, unknown>;
  created_by: number;
  confirmed_by: number | null;
  confirmed_at: string | null;
  posted_by: number | null;
  posted_at: string | null;
  rejected_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface ImportStagedRowItem {
  id: number;
  raw_row_id: number;
  row_number: number;
  source_system: string;
  source_key: string | null;
  normalized_data: Record<string, unknown>;
  validation_status: "pending" | "valid" | "warning" | "error";
  validation_messages: string[];
  user_acknowledged: boolean;
}

export interface ArchiveBatchItem {
  file: EvidenceFileItem;
  batch: ImportBatchItem | null;
  original_summary: { record_count: number; date_start: string | null; date_end: string | null; amounts: Record<string, Record<string, string | null>> } | null;
}
export interface EvidenceRemovalBusinessImpact {
  bank_transactions: number;
  invoices: number;
  sales_orders: number;
  goods_receipts: number;
  inventory_lots: number;
  inventory_movements: number;
  items: number;
}
export interface EvidenceRemovalPlan {
  file_ids: number[];
  files: { id: number; filename: string; storage_backend: string; batch_count: number }[];
  batch_count: number;
  raw_rows: number;
  staged_rows: number;
  link_count: number;
  business_impact?: EvidenceRemovalBusinessImpact;
  can_remove: boolean;
  blockers: string[];
  original_object_retained: boolean;
  fingerprint: string;
}
export interface EvidenceRemovalResult {
  removed_files: number;
  removed_batches: number;
  removed_raw_rows: number;
  removed_staged_rows: number;
  business_impact?: EvidenceRemovalBusinessImpact;
  deleted_storage_objects?: number;
  storage_delete_warnings?: string[];
  original_object_retained: boolean;
}
export interface OriginalGrid {
  sheets: string[]; sheet_index: number; total_rows: number; column_count: number; offset: number; rows: string[][];
}
export interface ImportBatchDetail {
  batch: ImportBatchItem;
  evidence_file: EvidenceFileItem;
  raw_rows: Array<{ id: number; row_number: number; raw_data: Record<string, unknown> }>;
  staged_rows: ImportStagedRowItem[];
}

import { notifyIfSessionExpired } from "./client";

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: "include",
    ...init,
    headers:
      init?.body instanceof FormData
        ? init?.headers
        : { "Content-Type": "application/json", ...(init?.headers || {}) },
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

// The shell and dashboard mount together. Share only the in-flight request.
let pendingHealth: Promise<HealthResponse> | undefined;

const CACHE_TTL_MS = 60_000;
const apiCache = new Map<string, { ts: number; promise: Promise<unknown> }>();

function cachedReq<T>(key: string, loader: () => Promise<T>): Promise<T> {
  const hit = apiCache.get(key);
  if (hit && Date.now() - hit.ts < CACHE_TTL_MS) {
    return hit.promise as Promise<T>;
  }
  const promise = loader().catch((err) => {
    apiCache.delete(key);
    throw err;
  });
  apiCache.set(key, { ts: Date.now(), promise });
  return promise;
}

export function clearL1Cache(prefix?: string) {
  if (!prefix) {
    apiCache.clear();
    return;
  }
  for (const key of apiCache.keys()) {
    if (key.startsWith(prefix)) apiCache.delete(key);
  }
}

export const l1Api = {
  health: () => pendingHealth ??= req<HealthResponse>("/api/v1/health")
    .finally(() => { pendingHealth = undefined; }),
  monitor: () => req<SystemMonitorResponse>("/api/v1/system/monitor"),
  databaseCapacity: () => req<DatabaseCapacityReport>("/api/v1/system/database-capacity", { cache: "no-store" }),
  capacityTrend: () => req<CapacityTrendReport>("/api/v1/system/capacity-trend", { cache: "no-store" }),
  roadmap: () => req<{ current_stage: number; stages: RoadmapStage[] }>("/api/v1/meta/roadmap"),
  me: () => req<UserProfile>("/api/v1/foundation/auth/me"),
  login: async (username: string, password: string) => {
    clearL1Cache();
    return req<UserProfile>("/api/v1/foundation/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
  },
  logout: async () => {
    clearL1Cache();
    return req<{ status: string }>("/api/v1/foundation/auth/logout", { method: "POST" });
  },
  summary: () => req<SummaryCounts>("/api/v1/foundation/summary"),

  entities: () => cachedReq("entities", () => req<EntityItem[]>("/api/v1/foundation/entities")),
  createEntity: async (payload: {
    code: string;
    name: string;
    tax_id?: string;
    taxpayer_type: "general" | "small_scale";
    base_currency: string;
  }) => {
    const res = await req<EntityItem>("/api/v1/foundation/entities", { method: "POST", body: JSON.stringify(payload) });
    clearL1Cache("entities");
    return res;
  },

  businessLines: () => cachedReq("businessLines", () => req<BusinessLineItem[]>("/api/v1/foundation/business-lines")),
  bindEmployee: (id: number, username: string) => req<PartyItem>(`/api/v1/foundation/parties/${id}/employee`, { method: "PUT", body: JSON.stringify({ username }) }),
  parties: () => req<PartyItem[]>("/api/v1/foundation/parties"),
  createParty: (payload: {
    entity_id?: number;
    code: string;
    name: string;
    party_roles: string[];
    tax_id?: string;
    default_currency: string;
  }) => req<PartyItem>("/api/v1/foundation/parties", { method: "POST", body: JSON.stringify(payload) }),

  currencies: () => cachedReq("currencies", () => req<CurrencyItem[]>("/api/v1/foundation/currencies")),
  uoms: () => cachedReq("uoms", () => req<UomItem[]>("/api/v1/foundation/uoms")),
  taxRates: () => req<TaxRateItem[]>("/api/v1/foundation/tax-rates"),
  createTaxRate: (payload: {
    code: string;
    name: string;
    rate: string;
    tax_basis: string;
    effective_from: string;
  }) => req<TaxRateItem>("/api/v1/foundation/tax-rates", { method: "POST", body: JSON.stringify(payload) }),

  users: () => req<UserProfile[]>("/api/v1/foundation/users"),
  updateUser: (id: number, payload: { username: string; display_name: string; email: string | null; phone?: string | null; is_active: boolean; roles: string[] }) =>
    req<UserProfile>(`/api/v1/foundation/users/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  resetUserPassword: (id: number, password: string, reason: string) =>
    req<UserProfile>(`/api/v1/foundation/users/${id}/reset-password`, { method: "POST", body: JSON.stringify({ password, reason }) }),
  deleteUser: (id: number) =>
    req<{ ok: boolean }>(`/api/v1/foundation/users/${id}`, { method: "DELETE" }),
  memberships: (userId?: number) =>
    req<Membership[]>(`/api/v1/business-bridge/admin/memberships${userId !== undefined ? `?user_id=${userId}` : ""}`),
  setMembership: (payload: Membership) =>
    req<{ ok: boolean }>("/api/v1/business-bridge/admin/memberships", { method: "PUT", body: JSON.stringify(payload) }),
  projectScopes: () =>
    req<ProjectScope[]>("/api/v1/business-bridge/project/scopes"),
  createUser: (payload: {
    username: string;
    display_name: string;
    email?: string;
    phone?: string;
    password: string;
    roles: string[];
  }) => req<UserProfile>("/api/v1/foundation/users", { method: "POST", body: JSON.stringify(payload) }),
  roles: () => req<RoleItem[]>("/api/v1/foundation/roles"),
  auditLogs: (limit = 60) => req<AuditLogItem[]>(`/api/v1/foundation/audit-logs?limit=${limit}`),

  monthlyEvidenceProgress: (year: number) => req<{year:number; periods:Record<string, Record<string, {files:number; verified:number; processed:number; errors:number}>>; reviews:Record<string,{valid:boolean; no_activity:string[]; confirmed_at:string; confirmed_by:string}>; can_confirm:boolean}>(`/api/v1/evidence/monthly-progress?year=${year}`),
  confirmMonthlyEvidence: (period:string,noActivity:string[]) => req<{confirmed:boolean}>(`/api/v1/evidence/monthly-progress/${encodeURIComponent(period)}/confirm`,{method:"POST",body:JSON.stringify({no_activity:noActivity})}),
  archiveBatches: (category: string, offset: number, limit = 50, filters?: {year: number; period: string; search: string; status: string}, processing = false, verifyStorage = true, filesOnly = false) => {
    const params = new URLSearchParams({category, offset: String(offset), limit: String(limit)});
    if (processing) params.set("processing", "true");
    if (filesOnly) params.set("files_only", "true");
    if (!verifyStorage) params.set("verify_storage", "false");
    if (filters) { params.set("year", String(filters.year)); params.set("period", filters.period); params.set("search", filters.search); params.set("status", filters.status); }
    return req<{total: number; items: ArchiveBatchItem[]; processing?: boolean; counts_by_file?: boolean; category_counts?: Record<string,number>}>("/api/v1/evidence/archive-batches?" + params.toString());
  },
  evidenceStorageStatus: (fileIds: number[]) => {
    const qs = new URLSearchParams();
    fileIds.forEach(id => qs.append("file_ids", String(id)));
    return req<Record<string, boolean | null>>("/api/v1/evidence/storage-status?" + qs.toString());
  },
  previewEvidenceRemoval: (fileIds: number[]) => req<EvidenceRemovalPlan>("/api/v1/evidence/removal/preview", {
    method: "POST", body: JSON.stringify({file_ids: fileIds}),
  }),
  executeEvidenceRemoval: (plan: EvidenceRemovalPlan, reason: string, confirmation: string) =>
    req<EvidenceRemovalResult>("/api/v1/evidence/removal/execute", {
      method: "POST", body: JSON.stringify({file_ids: plan.file_ids, fingerprint: plan.fingerprint, reason, confirmation}),
    }),
  originalGrid: (id: number, sheet: number, offset: number, limit = 100) => req<OriginalGrid>(`/api/v1/evidence/files/${id}/original-grid?sheet=${sheet}&offset=${offset}&limit=${limit}`),
  evidenceFiles: () => req<EvidenceFileItem[]>("/api/v1/evidence/files"),
  previewEvidencePeriod: (file: File, fileCategory: string) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("file_category", fileCategory);
    return req<{period_code: string; period_source: string; period_start: string; period_end: string; period_rows: number}>(
      "/api/v1/evidence/files/period-preview", {method:"POST", body:fd});
  },
  uploadEvidence: (file: File, fileCategory: string, autoProcess = true, requireR2 = false, periodCode?: string, entityId?: number) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("file_category", fileCategory);
    fd.append("auto_process", autoProcess ? "true" : "false");
    if (requireR2) fd.append("require_r2", "true");
    if (entityId !== undefined) fd.append("entity_id", String(entityId));
    if (periodCode) fd.append("period_code", periodCode);
    return req<{ file: EvidenceFileItem; deduplicated: boolean; auto_processed_batch: ImportBatchItem | null; archive_parse_error?: string | null }>(
      "/api/v1/evidence/files/upload",
      {
        method: "POST",
        body: fd,
      },
    );
  },
  parseOriginal: (fileId: number) =>
    req<ImportBatchItem>("/api/v1/evidence/files/" + fileId + "/parse-original", { method: "POST" }),
  processEvidenceFile: (fileId: number, batchType?: string) =>
    req<ImportBatchItem>(`/api/v1/evidence/files/${fileId}/process`, {
      method: "POST",
      body: JSON.stringify({ batch_type: batchType || null }),
    }),
  importBatches: () => req<ImportBatchItem[]>("/api/v1/evidence/import-batches"),
  uploadImportBatch: (file: File, batchType: string, autoProcess = true) => {
    const fd = new FormData();
    fd.append("file", file);
    fd.append("batch_type", batchType);
    fd.append("auto_process", autoProcess ? "true" : "false");
    return req<ImportBatchItem>("/api/v1/evidence/import-batches/upload", {
      method: "POST",
      body: fd,
    });
  },
  importBatchDetail: (batchId: number) => req<ImportBatchDetail>(`/api/v1/evidence/import-batches/${batchId}`),
  mapImportBatch: (batchId: number, sourceSystem: string) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/map`, {
      method: "POST",
      body: JSON.stringify({ source_system: sourceSystem }),
    }),
  validateImportBatch: (batchId: number) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/validate`, { method: "POST" }),
  acknowledgeImportRow: (batchId: number, rowId: number) =>
    req<ImportStagedRowItem>(`/api/v1/evidence/import-batches/${batchId}/rows/${rowId}/acknowledge`, {
      method: "POST",
      body: JSON.stringify({ acknowledged: true }),
    }),
  acknowledgeAllWarnings: (batchId: number) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/acknowledge-all`, {
      method: "POST",
    }),
  confirmImportBatch: (batchId: number, note: string) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/confirm`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),
  postImportBatch: (batchId: number) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/post`, { method: "POST" }),
  confirmAndPostImportBatch: (batchId: number, note: string, acknowledgeWarnings = false) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/confirm-and-post`, {
      method: "POST",
      body: JSON.stringify({ note, acknowledge_warnings: acknowledgeWarnings }),
    }),
  rejectImportBatch: (batchId: number, reason: string) =>
    req<ImportBatchItem>(`/api/v1/evidence/import-batches/${batchId}/reject`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  getTablePreference: (tableKey: string) =>
    cachedReq(`table_pref:${tableKey}`, () =>
      req<{ table_key: string; columns: TableColumnPref[] }>(
        `/api/v1/foundation/table-preferences/${encodeURIComponent(tableKey)}`,
      ),
    ),
  saveTablePreference: async (tableKey: string, columns: TableColumnPref[]) => {
    const res = await req<{ table_key: string; columns: TableColumnPref[] }>(
      `/api/v1/foundation/table-preferences/${encodeURIComponent(tableKey)}`,
      { method: "PUT", body: JSON.stringify({ columns }) },
    );
    clearL1Cache(`table_pref:${tableKey}`);
    return res;
  },
  resetTablePreference: async (tableKey: string) => {
    const res = await req<{ table_key: string; columns: TableColumnPref[] }>(
      `/api/v1/foundation/table-preferences/${encodeURIComponent(tableKey)}`,
      { method: "DELETE" },
    );
    clearL1Cache(`table_pref:${tableKey}`);
    return res;
  },
};
