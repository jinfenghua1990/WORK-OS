import test from "node:test";
import assert from "node:assert/strict";

import {
  REMOTE_DRAFT_SAVED_NOTICE,
  createInvoicePreviewSession,
  remotePreviewForFormalIssue,
  resolvePreviewAfterDraftSave,
} from "../src/modules/treasury/lemonInvoiceDraftFlow.ts";

const preview = {
  eiscid: "e-1",
  flowId: "flow-1",
  batchId: "batch-1",
  previewUrl: "https://example.invalid/preview",
};

const newerPreview = {
  eiscid: "e-1",
  flowId: "flow-2",
  batchId: "batch-2",
  previewUrl: "https://example.invalid/preview-2",
};

const payload = {
  buyer_name: "测试甲", remark: "A", flow_id: "",
  lines: [{ item_name: "咖啡", quantity: 1, amount: "10.00", item_tax_classification_code: "mock-code" }],
};

test("editing while preview is pending discards its batch and stops direct issue confirmation", async () => {
  const session = createInvoicePreviewSession();
  const deferred = Promise.withResolvers();
  const result = remotePreviewForFormalIssue(session.current, async () => {
    const request = session.begin();
    return request.accept(await deferred.promise, payload);
  });
  session.invalidate();
  deferred.resolve(preview);
  assert.equal(await result, null);
  assert.equal(session.current, null);
});

test("a line edit invalidates outstanding tax resolution even when the edit is undone", () => {
  const session = createInvoicePreviewSession();
  const request = session.begin();
  session.invalidate();
  session.invalidate();
  assert.equal(request.isCurrent(), false);
  const next = session.begin();
  assert.equal(next.isCurrent(), true);
  const accepted = next.accept(newerPreview, payload);
  assert.ok(accepted);
  assert.equal(request.accept(preview, payload), null);
  assert.equal(session.current, accepted);
});

test("formal issue requires the exact resolved invoice, including server flow and tax code", () => {
  const session = createInvoicePreviewSession();
  const request = session.begin();
  assert.equal(request.accept({ ...preview, batchId: "" }, payload), null);
  assert.equal(request.accept({ ...preview, flowId: "" }, payload), null);
  const accepted = request.accept(preview, payload);
  const body = { ...payload, flow_id: preview.flowId };
  assert.ok(accepted);
  assert.equal(session.matches(body), true);
  assert.equal(session.matches(payload), false);
  assert.equal(session.matches({ ...body, remark: "B" }), false);
  assert.equal(session.matches({ ...body, buyer_name: "另一位" }), false);
  assert.equal(session.matches({ ...body, lines: [{ ...body.lines[0], quantity: 2 }] }), false);
  assert.equal(session.matches({ ...body, lines: [{ ...body.lines[0], item_tax_classification_code: "" }] }), false);
  const saved = resolvePreviewAfterDraftSave(session.current, accepted, true);
  if (saved.clearLocalPreview) session.invalidate();
  assert.equal(session.matches(body), false);
  assert.equal(session.current, null);
});

test("successful remote draft save clears the cached preview and closes the preview modal", () => {
  const next = resolvePreviewAfterDraftSave(preview, preview, true);
  assert.deepEqual(next, { preview: null, clearLocalPreview: true, closePreviewModal: true });
  assert.match(REMOTE_DRAFT_SAVED_NOTICE, /重新/);
});

test("failed remote draft save keeps the old preview for retry", () => {
  const next = resolvePreviewAfterDraftSave(preview, preview, false);
  assert.deepEqual(next, { preview, clearLocalPreview: false, closePreviewModal: false });
});

test("stale draft save response does not clear or resurrect a replaced preview", () => {
  const savedStale = resolvePreviewAfterDraftSave(newerPreview, preview, true);
  assert.deepEqual(savedStale, { preview: newerPreview, clearLocalPreview: false, closePreviewModal: false });
  const failedStale = resolvePreviewAfterDraftSave(null, preview, false);
  assert.deepEqual(failedStale, { preview: null, clearLocalPreview: false, closePreviewModal: false });
});

test("formal issue reuses an existing preview but generates a fresh one after the preview is cleared", async () => {
  let generated = 0;
  const generate = async () => {
    generated += 1;
    return newerPreview;
  };
  const reused = await remotePreviewForFormalIssue(preview, generate);
  assert.equal(reused?.batchId, "batch-1");
  assert.equal(generated, 0);

  const cleared = resolvePreviewAfterDraftSave(preview, preview, true);
  const fresh = await remotePreviewForFormalIssue(cleared.preview, generate);
  assert.equal(fresh?.batchId, "batch-2");
  assert.equal(generated, 1);
});
