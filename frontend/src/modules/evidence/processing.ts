import { l1Api, type ArchiveBatchItem, type EvidenceFileItem, type ImportBatchItem } from "../../shared/api/l1";

export const categories = {
  sales_ledger: { label: "销售单明细账", group: "sales_ledger" },
  bank_statement: { label: "银行流水", group: "bank" },
  invoice_input: { label: "取得发票", group: "input" },
  invoice_output: { label: "开具发票", group: "output" },
} as const;
export type BusinessType = keyof typeof categories;

export async function loadArchiveRows(group: string, filters?: Parameters<typeof l1Api.archiveBatches>[3]): Promise<ArchiveBatchItem[]> {
  const rows: ArchiveBatchItem[] = [];
  for (;;) {
    const page = await l1Api.archiveBatches(group, rows.length, 100, filters, group === "all", false);
    if (group === "all" && !page.processing) {
      // Legacy servers only return counts for "all".
      const groups = [...Object.values(categories).map(c => c.group), "purchase_finished", "purchase_consumable", "items_finished", "items_consumable", "other"];
      const pages = await Promise.all(groups.map(category => loadArchiveRows(category)));
      return pages.flat();
    }
    rows.push(...page.items);
    if (rows.length >= page.total) return rows;
    if (!page.items.length) throw new Error("归档清单有变动，请刷新后重试");
  }
}

// A single original can have a raw parse and several business attempts.
export function originalsOnly(rows: ArchiveBatchItem[]) {
  const byFile = new Map<number, ArchiveBatchItem>();
  for (const row of rows) {
    if (!byFile.has(row.file.id) || row.batch?.batch_type === "archive_raw") byFile.set(row.file.id, row);
  }
  return [...byFile.values()].sort((a,b) => b.file.created_at.localeCompare(a.file.created_at) || b.file.id-a.file.id);
}

export type Task = ArchiveBatchItem & { kind: BusinessType | null };
export function queueOf({batch}: Task) {
  if (!batch || batch.batch_type === "archive_raw") return "imports";
  if (["posted", "dedup_archived", "rejected"].includes(batch.status)) return "history";
  if (batch.error_rows || ["validated","confirmed"].includes(batch.status)) return "review";
  return "imports";
}

export async function loadTasks() {
  const rows = await loadArchiveRows("all");
  const filesWithBatch = new Set<number>();
  const tasks = new Map<string, Task>();
  for (const row of rows) {
    const batch = row.batch;
    if (!batch || batch.batch_type === "archive_raw") continue;
    if (batch.status !== "rejected" || batch.summary_json.processing_outcome !== "manual_cleanup") filesWithBatch.add(row.file.id);
    const kind = batch.batch_type.replace(/^invoice_register_/, "invoice_");
    if (!Object.hasOwn(categories, kind)) continue;
    tasks.set("b"+batch.id, {...row, kind: kind as BusinessType});
  }
  for (const row of originalsOnly(rows)) {
    const {file,batch} = row;
    if (filesWithBatch.has(file.id) || file.storage_backend !== "r2" ||
        !/\.(xlsx|csv|json)$/i.test(file.original_filename) ||
        ["erp_goods_receipt","conference_contract"].includes(file.file_category)) continue;
    const type = file.file_category.replace(/^import_/, "");
    const kind = Object.hasOwn(categories, type) ? type as BusinessType : null;
    if (kind || !batch) tasks.set("f"+file.id, {...row, kind});
  }
  return [...tasks.values()].sort((a,b) => (b.batch?.updated_at ?? b.file.created_at).localeCompare(a.batch?.updated_at ?? a.file.created_at));
}

// Older API deployments return only a raw batch. Recheck before creating a business batch.
export async function ensureBusinessBatch(file: EvidenceFileItem, kind: BusinessType): Promise<ImportBatchItem> {
  const rows = await loadArchiveRows(categories[kind].group);
  const existing = rows.find(r => r.file.id === file.id && r.batch?.batch_type === kind && r.batch.status !== "rejected")?.batch;
  if (!existing) return l1Api.processEvidenceFile(file.id, kind);
  if (existing.status === "uploaded") await l1Api.mapImportBatch(existing.id, kind);
  return ["uploaded", "mapped"].includes(existing.status) ? l1Api.validateImportBatch(existing.id) : existing;
}

