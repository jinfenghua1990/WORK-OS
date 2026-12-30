import { apiFetch } from "./client";

export interface ConnectionSummary {
  configured: boolean;
  host: string | null;
  port: number | null;
  database: string | null;
  display: string | null;
}

export interface MarkerInfo {
  node_key: string;
  role: string;
  generation: number;
  last_sync_id?: string | null;
  updated_at?: string | null;
}

export interface QuotaWarning {
  level: "normal" | "notice" | "warning" | "critical" | "unknown" | "not_configured";
  used_pct: number | null;
  budget_mb: number;
  remaining_bytes: number | null;
}

export interface DatabaseNodeStatus {
  key: "q4" | "neon" | "supabase";
  name: string;
  short_name: string;
  provider: string;
  is_primary: boolean;
  role: string;
  role_label: string;
  locked: boolean;
  enabled: boolean;
  configured: boolean;
  connection: ConnectionSummary;
  quota_mb: number | null;
  connectivity: "ok" | "error" | "unconfigured" | "locked";
  latency_ms: number | null;
  alembic_revision: string | null;
  size_bytes: number | null;
  size_mb: number | null;
  server_version: string | null;
  quota_warning: QuotaWarning | null;
  marker: MarkerInfo | null;
  last_sync_at: string | null;
  last_sync_status: string | null;
  message: string | null;
}

export interface ConsistencyRow {
  table: string;
  source: number | null;
  target: number | null;
  match: boolean;
}

export interface ConsistencyResult {
  status: "ok" | "mismatch" | "unavailable" | "not_configured" | "locked";
  checked_at?: string;
  message?: string;
  source?: string;
  target?: string;
  table_count?: { source: number | null; target: number | null };
  table_count_match?: boolean;
  key_tables?: ConsistencyRow[];
  mismatches?: string[];
}

export interface SyncJob {
  id: string;
  kind?: string;
  source: string;
  target: string;
  trigger: string;
  actor: string | null;
  status: "running" | "succeeded" | "warning" | "failed";
  started_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  message: string;
  logs: string[];
  consistency?: ConsistencyResult | null;
  snapshot?: { backend: string; object_key: string; byte_size: number; warning?: string } | null;
}

export interface DatabaseCenterConfig {
  active_primary: "q4" | "neon" | "supabase";
  auto_sync_enabled: boolean;
  schedule_frequency: "daily";
  schedule_time: string;
  timezone: string;
  snapshot_enabled: boolean;
  next_run_at: string | null;
}

export interface AntiSplitBrainStatus {
  locked: boolean;
  active_lock: Record<string, unknown> | null;
  active_primary: string;
  markers: Record<string, MarkerInfo | null>;
  guard: "engaged" | "ready";
}

export interface DatabaseCenterStatus {
  checked_at: string;
  config: DatabaseCenterConfig;
  nodes: DatabaseNodeStatus[];
  active_primary: string;
  last_sync: SyncJob | null;
  consistency: ConsistencyResult;
  anti_split_brain: AntiSplitBrainStatus;
  history: SyncJob[];
}

export interface SwitchPrimaryResult {
  status: string;
  active_primary: string;
  previous_primary: string;
  generation: number;
  sync_job: SyncJob | null;
  consistency: ConsistencyResult | null;
  restart_required: boolean;
  restart_instruction: string;
}

export interface ScheduleUpdate {
  auto_sync_enabled: boolean;
  schedule_frequency: "daily";
  schedule_time: string;
  snapshot_enabled: boolean;
}

const BASE = "/api/v1/system/database-center";

export const databaseCenterApi = {
  status: (signal?: AbortSignal) =>
    apiFetch<DatabaseCenterStatus>(`${BASE}/status`, { signal, cache: "no-store" }),
  updateSchedule: (payload: ScheduleUpdate) =>
    apiFetch<{ config: DatabaseCenterConfig }>(`${BASE}/schedule`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  triggerSync: (direction = "auto") =>
    apiFetch<SyncJob>(`${BASE}/sync`, {
      method: "POST",
      body: JSON.stringify({ direction }),
    }),
  getJob: (jobId: string) => apiFetch<SyncJob>(`${BASE}/jobs/${jobId}`, { cache: "no-store" }),
  checkConsistency: () =>
    apiFetch<ConsistencyResult>(`${BASE}/consistency-check`, { method: "POST", body: "{}" }),
  switchPrimary: (targetNode: string, syncFirst = true, verifyConsistency = true) =>
    apiFetch<SwitchPrimaryResult>(`${BASE}/switch-primary`, {
      method: "POST",
      body: JSON.stringify({
        target_node: targetNode,
        sync_first: syncFirst,
        verify_consistency: verifyConsistency,
      }),
    }),
};
