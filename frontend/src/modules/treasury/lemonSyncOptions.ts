export type LemonSyncMode = "incremental" | "all" | "range" | "single";
export type LemonRangeGranularity = "date" | "month";
export type LemonInvoiceDirection = "input" | "output";

export type LemonSyncDefaults = {
  mode: LemonSyncMode;
  recheckMonths: number;
  rangeGranularity: LemonRangeGranularity;
  syncBoth: boolean;
  forceAll: boolean;
};

export const DEFAULT_LEMON_SYNC_OPTIONS: Readonly<LemonSyncDefaults> = Object.freeze({
  mode: "incremental",
  recheckMonths: 2,
  rangeGranularity: "date",
  syncBoth: true,
  forceAll: false,
});

export function buildLemonSyncQueuePayload(params: {
  entityId: number;
  mode: Exclude<LemonSyncMode, "single">;
  direction: LemonInvoiceDirection;
  syncBoth: boolean;
  recheckMonths: number;
  forceAll: boolean;
  rangeGranularity?: LemonRangeGranularity;
  startDate?: string;
  endDate?: string;
  startYm?: string;
  endYm?: string;
}): Record<string, unknown> {
  const reqDir = params.syncBoth ? "both" : params.direction;
  if (params.mode === "incremental") {
    return {
      entity_id: params.entityId,
      mode: "incremental",
      months: params.recheckMonths,
      direction: reqDir,
      confirmed: true,
    };
  }
  if (params.mode === "all") {
    return {
      entity_id: params.entityId,
      mode: "all",
      force_all: params.forceAll,
      direction: reqDir,
      confirmed: true,
    };
  }
  return params.rangeGranularity === "month"
    ? {
        entity_id: params.entityId,
        mode: "range",
        start_ym: params.startYm || undefined,
        end_ym: params.endYm || undefined,
        direction: reqDir,
        confirmed: true,
      }
    : {
        entity_id: params.entityId,
        mode: "range",
        start_date: params.startDate || undefined,
        end_date: params.endDate || undefined,
        direction: reqDir,
        confirmed: true,
      };
}
