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
    this.status = status;
    this.code = code;
  }
}

export async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  const text = await response.text();
  const payload = text ? (JSON.parse(text) as Record<string, unknown>) : {};

  if (!response.ok) {
    const code = typeof payload.code === "string" ? payload.code : `HTTP_${response.status}`;
    const detail = Array.isArray(payload.detail) ? (payload.detail[0] as { msg?: string } | undefined) : undefined;
    const message =
      typeof payload.message === "string"
        ? payload.message
        : response.status === 422
          ? `请求参数校验失败${detail?.msg ? `：${detail.msg}` : ""}（如刚更新过代码，请确认后端服务已重启）`
          : `请求失败 (${response.status})`;
    throw new ApiError(response.status, code, message);
  }

  return payload as T;
}

export const systemApi = {
  getHealth: () => apiFetch<HealthResponse>("/api/v1/health"),
  getRoadmap: () => apiFetch<RoadmapResponse>("/api/v1/meta/roadmap"),
};
