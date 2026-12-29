export type RemotePreviewLike = {
  eiscid: string;
  flowId: string;
  batchId: string;
  previewUrl: string;
  markdown?: string;
};

export type BoundInvoicePreview = RemotePreviewLike & { requestJson: string };

// A single revision spans automatic tax resolution and the subsequent preview.
// React state may still be pending when an async continuation reads the session.
export function createInvoicePreviewSession() {
  let revision = 0;
  let current: BoundInvoicePreview | null = null;
  return {
    get current() { return current; },
    invalidate() {
      revision++;
      current = null;
    },
    begin() {
      const started = ++revision;
      const isCurrent = () => revision === started;
      return {
        isCurrent,
        accept(response: RemotePreviewLike, payload: { flow_id: string }) {
          if (!isCurrent() || !response.batchId?.trim() || !response.flowId?.trim()) return null;
          // The server assigns the flow during the first preview.
          current = { ...response, requestJson: JSON.stringify({ ...payload, flow_id: response.flowId }) };
          return current;
        },
      };
    },
    matches(payload: { flow_id: string }) {
      return current !== null && current.requestJson === JSON.stringify(payload);
    },
  };
}

export const REMOTE_DRAFT_SAVED_NOTICE =
  "已推送到柠檬云「立即开票草稿列表」。正式开票需重新点击「发票预览」或「发票开具」生成新的预览批次。";

export const PREVIEW_SAVED_DRAFT_REJECTION_HINT =
  "该预览批次已在柠檬云保存为草稿，不能继续用于正式开票；请先核查柠檬云「立即开票草稿列表」，再重新点击「发票预览」生成新的预览批次后开票。";

export const ISSUE_UNKNOWN_OUTCOME_HINT =
  "开票结果尚未确认，请先核查柠檬云草稿列表或开具发票台账，确认未开具后再重新预览，请勿直接重复提交。";

export type PreviewAfterDraftSave<T extends RemotePreviewLike> = {
  preview: T | null;
  clearLocalPreview: boolean;
  closePreviewModal: boolean;
};

/**
 * After pushing a remote draft, LemonCloud marks the preview batch as "save draft"
 * and it can no longer be used for formal issue. Only clear the cached preview when
 * the preview is still the exact one that was saved. A failed save keeps that preview
 * for retry, but must never resurrect a preview that was invalidated or replaced
 * while the request was in flight.
 */
export function resolvePreviewAfterDraftSave<T extends RemotePreviewLike>(
  current: T | null,
  started: T | null,
  saved: boolean,
): PreviewAfterDraftSave<T> {
  if (current !== started) {
    return { preview: current, clearLocalPreview: false, closePreviewModal: false };
  }
  if (saved) {
    return { preview: null, clearLocalPreview: true, closePreviewModal: true };
  }
  return { preview: current, clearLocalPreview: false, closePreviewModal: false };
}

export function remotePreviewForFormalIssue<T extends RemotePreviewLike>(
  current: T | null,
  generatePreview: () => Promise<T | null>,
): Promise<T | null> {
  return current ? Promise.resolve(current) : generatePreview();
}

export function isPreviewSavedDraftRejection(message: string | null | undefined): boolean {
  const text = String(message || "");
  if (!text) return false;
  return /选择保存草稿|已保存为草稿|已保存草稿|已转为草稿|save[\s_-]*draft/i.test(text);
}
