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

export interface RoadmapStage {
  stage: number;
  layer: string;
  title: string;
  acceptance: string;
  status: "active" | "done" | "planned";
}

export interface RoadmapResponse {
  current_stage: number;
  stages: RoadmapStage[];
  layers: string[];
}

export class ApiError extends Error {
  public readonly status: number;
  public readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export interface ApiRequestInit extends RequestInit {
  /** Abort after this many milliseconds. Pass 0 to disable. */
  timeoutMs?: number;
}

export interface RequestJsonOptions {
  /** Return undefined instead of {} when the response body is empty. */
  emptyAsUndefined?: boolean;
}

// Generous on purpose: remote report exports can take a while, while a truly
// hung request still fails instead of leaving the UI spinning forever.
const DEFAULT_TIMEOUT_MS = 180_000;
// Uploads move far more bytes over a much slower path than a JSON call, so they
// need a longer budget — but still a finite one. An unbounded upload leaves the
// page spinning with no way back when the connection stalls mid-transfer.
const UPLOAD_TIMEOUT_MS = 600_000;
const RETRYABLE_STATUS = new Set([502, 503, 504]);

export function notifyIfSessionExpired(status: number, url: string): void {
  if (status === 401 && !url.endsWith("/auth/login")) {
    window.dispatchEvent(new Event("workos:session-expired"));
  }
}

export const COFFEE_INVOICE_LINKS_CHANGED = "workos:coffee-invoice-links-changed";

export function notifyCoffeeInvoiceLinksChanged(): void {
  window.dispatchEvent(new CustomEvent(COFFEE_INVOICE_LINKS_CHANGED, { detail: { origin: window.location.pathname } }));
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function buildHeaders(init?: ApiRequestInit): HeadersInit | undefined {
  // Never force a JSON content type on multipart uploads.
  if (init?.body instanceof FormData) return init.headers;
  return { "Content-Type": "application/json", ...(init?.headers ?? {}) };
}

function extractMessage(payload: Record<string, unknown>, status: number): string {
  if (typeof payload.message === "string" && payload.message) return payload.message;
  const detail = payload.detail;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail)) {
    const first = detail[0] as { msg?: string } | undefined;
    if (first?.msg) return `请求参数校验失败：${first.msg}`;
  }
  if (status === 422) return "请求参数校验失败（如刚更新过代码，请确认后端服务已重启）";
  return `请求失败 (${status})`;
}

async function fetchOnce(url: string, init: ApiRequestInit, timeoutMs: number): Promise<Response> {
  if (timeoutMs <= 0 || init.signal) {
    return fetch(url, { credentials: "include", ...init, headers: buildHeaders(init) });
  }
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { credentials: "include", ...init, headers: buildHeaders(init), signal: controller.signal });
  } finally {
    window.clearTimeout(timer);
  }
}

async function readResponse<T>(url: string, response: Response, emptyAsUndefined: boolean): Promise<T> {
  notifyIfSessionExpired(response.status, url);
  const text = await response.text();
  let payload: Record<string, unknown> = {};
  if (text) {
    try {
      const decoded = JSON.parse(text);
      if (decoded !== null && typeof decoded === "object") payload = decoded as Record<string, unknown>;
    } catch {
      throw new ApiError(response.status, "INVALID_RESPONSE", response.ok
        ? "服务响应格式异常，请稍后重试"
        : `服务请求失败（HTTP ${response.status}），请稍后重试`);
    }
  }
  if (!response.ok) {
    const code = typeof payload.code === "string" ? payload.code : `HTTP_${response.status}`;
    throw new ApiError(response.status, code, extractMessage(payload, response.status));
  }
  if (!text && emptyAsUndefined) return undefined as T;
  return payload as T;
}

/**
 * Shared JSON request core: timeout, one retry for safe GETs, and structured
 * errors that keep the HTTP status and the backend error code.
 */
export async function requestJson<T>(url: string, init?: ApiRequestInit, options?: RequestJsonOptions): Promise<T> {
  const isUpload = init?.body instanceof FormData;
  const timeoutMs = init?.timeoutMs ?? (isUpload ? UPLOAD_TIMEOUT_MS : DEFAULT_TIMEOUT_MS);
  const method = (init?.method ?? "GET").toUpperCase();
  const maxAttempts = method === "GET" && !isUpload ? 2 : 1;
  const emptyAsUndefined = options?.emptyAsUndefined ?? false;

  for (let attempt = 1; ; attempt++) {
    let response: Response;
    try {
      response = await fetchOnce(url, init ?? {}, timeoutMs);
    } catch (err) {
      if (attempt < maxAttempts) {
        await delay(400 * attempt);
        continue;
      }
      if (err instanceof DOMException && err.name === "AbortError") {
        throw new ApiError(0, "REQUEST_TIMEOUT", "请求超时，请检查网络后重试");
      }
      throw new ApiError(0, "NETWORK_ERROR", "网络异常，无法连接服务，请稍后重试");
    }
    if (attempt < maxAttempts && RETRYABLE_STATUS.has(response.status)) {
      await delay(400 * attempt);
      continue;
    }
    return readResponse<T>(url, response, emptyAsUndefined);
  }
}

export async function apiFetch<T>(url: string, init?: ApiRequestInit): Promise<T> {
  window.dispatchEvent(new Event("workos:request-start"));
  try {
    return await requestJson<T>(url, init);
  } finally {
    window.dispatchEvent(new Event("workos:request-end"));
  }
}

export const systemApi = {
  getHealth: () => apiFetch<HealthResponse>("/api/v1/health"),
  getRoadmap: () => apiFetch<RoadmapResponse>("/api/v1/meta/roadmap"),
};
