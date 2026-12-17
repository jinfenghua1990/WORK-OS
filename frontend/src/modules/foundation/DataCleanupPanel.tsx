import { useEffect, useMemo, useState } from "react";
import { Alert, Button, Card, Checkbox, Descriptions, Input, Modal, Select, Space, Table, Tag, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";

type Entity = { id: number; name: string; is_active: boolean };
const categories = [
  { value: "sales_ledger", label: "销售单及明细", color: "blue" },
  { value: "purchase_finished", label: "正品采购入库及库存", color: "green" },
  { value: "purchase_consumable", label: "耗材采购入库及库存", color: "cyan" },
  { value: "bank", label: "银行流水", color: "purple" },
  { value: "input", label: "取得发票", color: "orange" },
  { value: "output", label: "开具发票", color: "magenta" },
] as const;
type CategoryValue = (typeof categories)[number]["value"];
const categoryMap: Record<string, { label: string; color: string }> = Object.fromEntries(
  categories.map(c => [c.value, { label: c.label, color: c.color }]),
);

const names: Record<string, string> = {
  sales_order_ledger: "销售单", sales_order_ledger_lines: "销售单明细",
  purchase_sources: "采购来源", goods_receipts: "采购入库单", goods_receipt_lines: "采购入库明细",
  inventory_lots: "库存批次", inventory_movements: "库存流水",
  bank_transactions: "银行流水", invoices: "发票", invoice_lines: "发票明细",
  evidence_links: "业务附件关联", import_staged_rows: "加工明细",
};

type Source = { id: number; filename: string; period: string | null; active_batches: number };
type SourcePage = { items: Source[]; next_after_id: number | null };
type Layer = "business" | "originals" | "r2";
const ALL_LAYERS: Layer[] = ["r2", "originals", "business"];
const layerNames: Record<Layer, string> = {
  business: "Supabase Business",
  originals: "Supabase Originals",
  r2: "Cloudflare R2",
};

type Plan = {
  layers: Layer[];
  raw_rows_to_delete: number;
  raw_batches_to_delete: number;
  raw_chunks_to_delete: number;
  r2_objects_to_delete: number;
  ok?: boolean;
  layer_status?: Record<Layer, string>;
  message?: string;
  entity_id: number;
  category: string;
  file_ids: number[];
  files: { id: number; filename: string }[];
  raw_rows_retained: number;
  batches_reset: number;
  deleted: Record<string, number>;
  purchase_sources_retained: number;
  can_cleanup: boolean;
  blockers: string[];
  fingerprint: string;
};

type FlatRow = {
  rowKey: string;
  entity_id: number;
  entity_name: string;
  category: CategoryValue;
  id: number;
  filename: string;
  period: string | null;
  active_batches: number;
  detailStatus: "loading" | "ready" | "error";
  detailError?: string;
  plan?: Plan;
};

type AuditItem = {
  batch_id: number;
  batch_type: string;
  file_id: number;
  status: "verified" | "inconsistent" | "not_verified";
  issues: string[];
  raw_rows: number | null;
  archived_rows: number | null;
};
type AuditPage = { items: AuditItem[]; next_after_id: number | null };
type ChunkPage = { scanned_chunks: number; candidates: { batch_id: number; sha256: string }[]; next_after_sha: string | null };

const issueLabels: Record<string, string> = {
  FILE_RECORD_MISSING: "缺少原件记录", FILE_ENTITY_MISMATCH: "原件主体不一致",
  RAW_ROWS_MISSING: "缺少原始行", MIXED_RAW_STORAGE: "原始行归档状态混合",
  RAW_COUNT_MISMATCH: "原始行数不一致", STAGED_ROW_REFERENCE_MISMATCH: "加工行引用不一致",
  SOURCE_LINK_MISSING: "缺少批次原件关联", AUDIT_LIMIT_EXCEEDED: "超出单次检查范围",
  BATCH_CHANGED_DURING_CHECK: "检查期间批次发生变化", RAW_ROW_SEQUENCE_MISMATCH: "原始行号不连续",
  RAW_BATCH_TOKEN_MISMATCH: "跨库批次标识不一致", FILE_SIZE_MISMATCH: "原件大小不一致",
  FILE_UNAVAILABLE_OR_CORRUPT: "原件无法读取或校验失败", ORIGINAL_PARSE_FAILED: "原件无法解析",
  RAW_FILE_CONTENT_MISMATCH: "原始行与原件内容不一致", RAW_DATABASE_UNAVAILABLE_OR_CORRUPT: "原始库不可用或校验失败",
};

type RebuildMode = "replace" | "preserve";
type RebuildBatch = { batch_id: number; batch_code: string; file_id?: number; label: string; filename: string; source_rows: number };
type RebuildPlan = {
  mode: RebuildMode; preserved_ids: number; changed_rows: number;
  changes: { table: string; id: number; fields: string[] }[];
  entity_id: number; batch_id: number; label: string; filename: string;
  raw_rows: number; current_records: number; current_lines: number;
  source_records: number; affected_from: string | null;
  blockers: string[]; can_rebuild: boolean; fingerprint: string;
};
type RebuildResult = { mode: RebuildMode; preserved_ids?: number; changed_rows?: number; removed: number; rebuilt: number; duplicates_preserved: number; original_preserved: boolean };

const root = "/api/v1/system/data-rebuild/cleanup";
const rebuildRoot = "/api/v1/system/data-rebuild";
const confirmWord = "确认清理所选层";

async function fetchAllCategoryFiles(entityId: number, category: CategoryValue, signal: AbortSignal): Promise<Source[]> {
  const all: Source[] = [];
  let afterId = 0;
  for (let guard = 0; guard < 10; guard++) {
    const url = `${root}/files?entity_id=${entityId}&category=${category}${afterId ? `&after_id=${afterId}` : ""}`;
    const page = await apiFetch<SourcePage>(url, { signal, cache: "no-store" });
    all.push(...page.items);
    if (page.next_after_id === null) break;
    afterId = page.next_after_id;
  }
  return all;
}

export default function DataCleanupPanel({ entities }: { entities: Entity[] }) {
  const [filterEntity, setFilterEntity] = useState<number | "ALL">("ALL");
  const [filterCategory, setFilterCategory] = useState<CategoryValue | "ALL">("ALL");
  const [keyword, setKeyword] = useState("");
  const [rows, setRows] = useState<FlatRow[]>([]);
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [deletingTarget, setDeletingTarget] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [results, setResults] = useState<Plan[]>([]);
  const [refresh, setRefresh] = useState(0);

  const [pendingPlans, setPendingPlans] = useState<Plan[]>([]);
  const [open, setOpen] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [reason, setReason] = useState("");
  const [word, setWord] = useState("");

  // 一致性检查弹窗状态（归档在操作列内）
  const [auditOpen, setAuditOpen] = useState(false);
  const [auditRow, setAuditRow] = useState<FlatRow | null>(null);
  const [auditItems, setAuditItems] = useState<AuditItem[]>([]);
  const [auditNext, setAuditNext] = useState<number | null>(0);
  const [auditScopeAll, setAuditScopeAll] = useState(false);
  const [auditChunks, setAuditChunks] = useState<ChunkPage>();
  const [auditLoading, setAuditLoading] = useState(false);
  const [auditError, setAuditError] = useState("");

  // 业务数据重建弹窗状态（归档在操作列内）
  const [rebuildOpen, setRebuildOpen] = useState(false);
  const [rebuildRow, setRebuildRow] = useState<FlatRow | null>(null);
  const [rebuildBatches, setRebuildBatches] = useState<RebuildBatch[]>([]);
  const [rebuildBatchId, setRebuildBatchId] = useState<number>();
  const [rebuildMode, setRebuildMode] = useState<RebuildMode>("preserve");
  const [rebuildPlan, setRebuildPlan] = useState<RebuildPlan>();
  const [rebuildResult, setRebuildResult] = useState<RebuildResult>();
  const [rebuildConfirm, setRebuildConfirm] = useState("");
  const [rebuildLoading, setRebuildLoading] = useState(false);
  const [rebuildError, setRebuildError] = useState("");

  useEffect(() => {
    if (!entities.length) return;
    let active = true;
    const controller = new AbortController();
    setLoading(true);
    setError("");
    setSelectedKeys([]);

    const tasks = entities.flatMap(ent =>
      categories.map(async cat => {
        const items = await fetchAllCategoryFiles(ent.id, cat.value, controller.signal);
        return items.map<FlatRow>(item => ({
          rowKey: `${ent.id}:${cat.value}:${item.id}`,
          entity_id: ent.id,
          entity_name: ent.name,
          category: cat.value,
          id: item.id,
          filename: item.filename,
          period: item.period,
          active_batches: item.active_batches,
          detailStatus: "loading",
        }));
      }),
    );

    void Promise.all(tasks)
      .then(async groups => {
        if (!active) return;
        const flat = groups.flat();
        setRows(flat);
        setLoading(false);

        const queue = [...flat];
        const worker = async () => {
          while (active && queue.length > 0) {
            const target = queue.shift();
            if (!target) break;
            try {
              const plan = await apiFetch<Plan>(root + "/layers/preview", {
                method: "POST",
                signal: controller.signal,
                body: JSON.stringify({
                  entity_id: target.entity_id,
                  category: target.category,
                  file_ids: [target.id],
                  layers: ALL_LAYERS,
                }),
              });
              if (!active) return;
              setRows(prev => prev.map(r => r.rowKey === target.rowKey ? { ...r, detailStatus: "ready", plan } : r));
            } catch (e) {
              if (!active) return;
              const msg = (e as Error).message || "状态加载失败";
              setRows(prev => prev.map(r => r.rowKey === target.rowKey ? { ...r, detailStatus: "error", detailError: msg } : r));
            }
          }
        };
        await Promise.all([worker(), worker(), worker(), worker()]);
      })
      .catch(e => {
        if (active && (e as Error).name !== "AbortError") {
          setError((e as Error).message);
          setLoading(false);
        }
      });

    return () => { active = false; controller.abort(); };
  }, [entities, refresh]);

  const visibleRows = useMemo(() => {
    const q = keyword.trim().toLowerCase();
    return rows.filter(r => {
      if (filterEntity !== "ALL" && r.entity_id !== filterEntity) return false;
      if (filterCategory !== "ALL" && r.category !== filterCategory) return false;
      if (q && !r.filename.toLowerCase().includes(q) && !(r.period || "").toLowerCase().includes(q)) return false;
      return true;
    });
  }, [rows, filterEntity, filterCategory, keyword]);

  async function openDeleteModal(targets: FlatRow[], targetKey: string) {
    if (!targets.length) return;
    setError("");
    setResults([]);
    setBusy(true);
    setDeletingTarget(targetKey);
    try {
      const grouped = new Map<string, { entity_id: number; category: CategoryValue; rows: FlatRow[] }>();
      for (const row of targets) {
        const gKey = `${row.entity_id}:${row.category}`;
        const existing = grouped.get(gKey);
        if (existing) existing.rows.push(row);
        else grouped.set(gKey, { entity_id: row.entity_id, category: row.category, rows: [row] });
      }
      const plans = await Promise.all(
        Array.from(grouped.values()).map(async group => {
          if (group.rows.length > 20) {
            throw new Error("同一分类单次最多批量删除 20 份原件");
          }
          return apiFetch<Plan>(root + "/layers/preview", {
            method: "POST",
            body: JSON.stringify({
              entity_id: group.entity_id,
              category: group.category,
              file_ids: group.rows.map(r => r.id),
              layers: ALL_LAYERS,
            }),
          });
        }),
      );
      const blockers = plans.flatMap(p => p.blockers);
      if (blockers.length > 0 || plans.some(p => !p.can_cleanup)) {
        setError("部分所选数据源受保护，暂不可删除：" + blockers.join("；"));
        return;
      }
      setPendingPlans(plans);
      setConfirmed(false);
      setReason("");
      setWord("");
      setOpen(true);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      setDeletingTarget(null);
    }
  }

  async function execute() {
    if (!pendingPlans.length || !confirmed || !reason.trim() || word !== confirmWord) return;
    setBusy(true);
    setError("");
    const done: Plan[] = [];
    try {
      for (const plan of pendingPlans) {
        const out = await apiFetch<Plan>(root + "/layers/execute", {
          method: "POST",
          body: JSON.stringify({
            entity_id: plan.entity_id,
            category: plan.category,
            file_ids: plan.file_ids,
            layers: plan.layers,
            fingerprint: plan.fingerprint,
            confirmation: word,
            reason: reason.trim(),
            source_backup_confirmed: confirmed,
          }),
        });
        done.push(out);
      }
      setOpen(false);
      setPendingPlans([]);
      setSelectedKeys([]);
      setResults(done);
      setRefresh(v => v + 1);
    } catch (e) {
      setOpen(false);
      setPendingPlans([]);
      if (done.length) setResults(done);
      setError((e as Error).message);
      setRefresh(v => v + 1);
    } finally {
      setBusy(false);
    }
  }

  async function runAuditScan(reset: boolean, fileId: number | null) {
    setAuditLoading(true);
    setAuditError("");
    try {
      const afterId = reset ? 0 : (auditNext ?? 0);
      const fileParam = fileId ? `&file_id=${fileId}` : "";
      const out = await apiFetch<AuditPage>(`/api/v1/evidence/consistency/batches?limit=5&after_id=${afterId}${fileParam}`, { cache: "no-store" });
      setAuditItems(old => reset ? out.items : [...old, ...out.items]);
      setAuditNext(out.next_after_id);
    } catch (e) {
      setAuditError((e as Error).message);
    } finally {
      setAuditLoading(false);
    }
  }

  async function scanUnreferencedChunks(reset = false) {
    setAuditLoading(true);
    setAuditError("");
    try {
      const sha = reset ? "" : (auditChunks?.next_after_sha ?? "");
      setAuditChunks(await apiFetch<ChunkPage>("/api/v1/evidence/consistency/unreferenced-chunks?after_sha=" + encodeURIComponent(sha), { cache: "no-store" }));
    } catch (e) {
      setAuditError((e as Error).message);
    } finally {
      setAuditLoading(false);
    }
  }

  function openAuditModal(row: FlatRow) {
    setAuditRow(row);
    setAuditItems([]);
    setAuditNext(0);
    setAuditScopeAll(false);
    setAuditChunks(undefined);
    setAuditError("");
    setAuditOpen(true);
    void runAuditScan(true, row.id);
  }

  async function openRebuildModal(row: FlatRow) {
    setRebuildRow(row);
    setRebuildBatches([]);
    setRebuildBatchId(undefined);
    setRebuildMode("preserve");
    setRebuildPlan(undefined);
    setRebuildResult(undefined);
    setRebuildConfirm("");
    setRebuildError("");
    setRebuildOpen(true);
    setRebuildLoading(true);
    try {
      const list = await apiFetch<RebuildBatch[]>(`${rebuildRoot}/batches?entity_id=${row.entity_id}`, { cache: "no-store" });
      const matched = list.filter(b => (b.file_id !== undefined ? b.file_id === row.id : b.filename === row.filename));
      setRebuildBatches(matched);
      if (matched.length) setRebuildBatchId(matched[0].batch_id);
    } catch (e) {
      setRebuildError((e as Error).message);
    } finally {
      setRebuildLoading(false);
    }
  }

  async function previewRebuild() {
    if (!rebuildRow || !rebuildBatchId) return;
    setRebuildPlan(undefined);
    setRebuildResult(undefined);
    setRebuildConfirm("");
    setRebuildError("");
    setRebuildLoading(true);
    try {
      setRebuildPlan(await apiFetch<RebuildPlan>(rebuildRoot + "/preview", {
        method: "POST",
        body: JSON.stringify({ entity_id: rebuildRow.entity_id, batch_id: rebuildBatchId, mode: rebuildMode }),
      }));
    } catch (e) {
      setRebuildError((e as Error).message);
    } finally {
      setRebuildLoading(false);
    }
  }

  async function executeRebuild() {
    if (!rebuildPlan?.can_rebuild || rebuildConfirm !== "确认重建") return;
    setRebuildLoading(true);
    setRebuildError("");
    try {
      const res = await apiFetch<RebuildResult>(rebuildRoot + "/execute", {
        method: "POST",
        body: JSON.stringify({
          entity_id: rebuildPlan.entity_id,
          batch_id: rebuildPlan.batch_id,
          fingerprint: rebuildPlan.fingerprint,
          confirmation: rebuildConfirm,
          mode: rebuildPlan.mode,
        }),
      });
      setRebuildPlan(undefined);
      setRebuildConfirm("");
      setRebuildResult(res);
      setRefresh(v => v + 1);
    } catch (e) {
      setRebuildError((e as Error).message);
    } finally {
      setRebuildLoading(false);
    }
  }

  const locked = busy || loading || open;
  const selectedRows = useMemo(() => visibleRows.filter(r => selectedKeys.includes(r.rowKey)), [visibleRows, selectedKeys]);

  const modalSummary = useMemo(() => {
    const fileCount = pendingPlans.reduce((s, p) => s + p.files.length, 0);
    const r2Count = pendingPlans.reduce((s, p) => s + p.r2_objects_to_delete, 0);
    const rawBatches = pendingPlans.reduce((s, p) => s + p.raw_batches_to_delete, 0);
    const rawRows = pendingPlans.reduce((s, p) => s + p.raw_rows_to_delete, 0);
    const rawChunks = pendingPlans.reduce((s, p) => s + p.raw_chunks_to_delete, 0);
    const batchesReset = pendingPlans.reduce((s, p) => s + p.batches_reset, 0);
    const deleted: Record<string, number> = {};
    for (const p of pendingPlans) {
      for (const [k, v] of Object.entries(p.deleted || {})) {
        if (v > 0) deleted[k] = (deleted[k] || 0) + v;
      }
    }
    return { fileCount, r2Count, rawBatches, rawRows, rawChunks, batchesReset, deleted };
  }, [pendingPlans]);

  return (
    <Card size="small" title={`三层数据源总览与清理（共 ${visibleRows.length} 份 · 同步清理 Business / Originals / R2）`}>
      <Space wrap style={{ marginBottom: 12 }}>
        {entities.length > 1 && (
          <Select<number | "ALL">
            style={{ minWidth: 180 }}
            value={filterEntity}
            disabled={locked}
            options={[
              { value: "ALL", label: "全部经营主体" },
              ...entities.map(e => ({ value: e.id, label: e.name })),
            ]}
            onChange={v => { setFilterEntity(v); setSelectedKeys([]); }}
          />
        )}
        <Select<CategoryValue | "ALL">
          style={{ minWidth: 180 }}
          value={filterCategory}
          disabled={locked}
          options={[
            { value: "ALL", label: "全部业务分类" },
            ...categories.map(c => ({ value: c.value, label: c.label })),
          ]}
          onChange={v => { setFilterCategory(v); setSelectedKeys([]); }}
        />
        <Input
          allowClear
          placeholder="搜索文件名或期间"
          style={{ width: 200 }}
          value={keyword}
          disabled={locked}
          onChange={e => setKeyword(e.target.value)}
        />
        <Button disabled={locked} onClick={() => setRefresh(v => v + 1)}>刷新</Button>
        <Button
          type="primary"
          danger
          disabled={locked || selectedRows.length === 0}
          loading={deletingTarget === "batch"}
          onClick={() => void openDeleteModal(selectedRows, "batch")}
        >
          批量删除{selectedRows.length > 0 ? ` (${selectedRows.length})` : ""}
        </Button>
      </Space>

      {error && <Alert type="error" showIcon style={{ marginBottom: 12 }} message={error} />}
      {results.length > 0 && (
        <Alert
          type={results.every(r => r.ok) ? "success" : "warning"}
          style={{ marginBottom: 12 }}
          showIcon
          message={`已完成 ${results.reduce((s, r) => s + r.files.length, 0)} 份数据源的三层清理`}
          description={results.map((r, i) => (
            <div key={i}>
              {categoryMap[r.category]?.label || r.category}（{r.files.length} 份）：
              {r.layers.map(x => `${layerNames[x]}：${r.layer_status?.[x] === "done" ? "完成" : r.layer_status?.[x] === "needs_verification" ? "待核验" : "未执行"}`).join("；")}
            </div>
          ))}
        />
      )}

      <Table<FlatRow>
        size="small"
        bordered
        rowKey="rowKey"
        dataSource={visibleRows}
        loading={loading}
        pagination={false}
        scroll={{ x: 960 }}
        locale={{ emptyText: "暂无数据源原件记录" }}
        rowSelection={{
          columnWidth: 40,
          selectedRowKeys: selectedKeys,
          preserveSelectedRowKeys: true,
          getCheckboxProps: record => ({
            disabled: locked || record.detailStatus !== "ready" || !record.plan?.can_cleanup || (record.plan?.blockers.length ?? 0) > 0,
          }),
          onChange: keys => setSelectedKeys(keys.map(String)),
        }}
        columns={[
          ...(entities.length > 1 ? [{ title: "经营主体", dataIndex: "entity_name", width: 120 }] : []),
          {
            title: "业务分类",
            dataIndex: "category",
            width: 132,
            render: (val: CategoryValue) => {
              const meta = categoryMap[val];
              return <Tag color={meta?.color} style={{ marginInlineEnd: 0 }}>{meta?.label || val}</Tag>;
            },
          },
          {
            title: "原始文件 / 期间",
            dataIndex: "filename",
            width: 190,
            render: (_, r) => (
              <div>
                <div style={{ fontWeight: 500, wordBreak: "break-all" }}>{r.filename}</div>
                <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                  ID #{r.id} · 期间 {r.period || "待核验"} · 加工批次 {r.active_batches}
                </Typography.Text>
              </div>
            ),
          },
          {
            title: "1. Business（业务库）",
            key: "business",
            width: 185,
            render: (_, r) => {
              if (r.detailStatus === "loading") return <Typography.Text type="secondary">检查中...</Typography.Text>;
              if (r.detailStatus === "error" || !r.plan) return <Tag color="red">读取失败</Tag>;
              const entries = Object.entries(r.plan.deleted || {}).filter(([, c]) => c > 0);
              const total = entries.reduce((s, [, c]) => s + c, 0);
              return (
                <div>
                  <Tag color={total > 0 || r.plan.batches_reset > 0 ? "blue" : "default"}>
                    {total > 0 || r.plan.batches_reset > 0 ? `有数据（${total} 行）` : "无业务记录"}
                  </Tag>
                  <div style={{ fontSize: 12, color: "#595959", marginTop: 2 }}>
                    {entries.length > 0
                      ? entries.map(([k, c]) => `${names[k] || k} ${c}`).join(" · ")
                      : "业务明细 0"}
                    {r.plan.batches_reset > 0 ? ` · 批次 ${r.plan.batches_reset}` : ""}
                  </div>
                </div>
              );
            },
          },
          {
            title: "2. Originals（原始库）",
            key: "originals",
            width: 135,
            render: (_, r) => {
              if (r.detailStatus === "loading") return <Typography.Text type="secondary">检查中...</Typography.Text>;
              if (r.detailStatus === "error" || !r.plan) return <Tag color="red">读取失败</Tag>;
              const hasData = r.plan.raw_rows_to_delete > 0 || r.plan.raw_chunks_to_delete > 0 || r.plan.raw_batches_to_delete > 0;
              return (
                <div>
                  <Tag color={hasData ? "purple" : "default"}>{hasData ? "已归档" : "无原始行"}</Tag>
                  <div style={{ fontSize: 12, color: "#595959", marginTop: 2 }}>
                    批次 {r.plan.raw_batches_to_delete} · 原始行 {r.plan.raw_rows_to_delete} · 分块 {r.plan.raw_chunks_to_delete}
                  </div>
                </div>
              );
            },
          },
          {
            title: "3. Cloudflare R2",
            key: "r2",
            width: 95,
            render: (_, r) => {
              if (r.detailStatus === "loading") return <Typography.Text type="secondary">检查中...</Typography.Text>;
              if (r.detailStatus === "error" || !r.plan) return <Tag color="red">读取失败</Tag>;
              const hasObj = r.plan.r2_objects_to_delete > 0;
              return (
                <div>
                  <Tag color={hasObj ? "cyan" : "default"}>{hasObj ? "存在原件" : "无对象"}</Tag>
                  <div style={{ fontSize: 12, color: "#595959", marginTop: 2 }}>
                    对象 {r.plan.r2_objects_to_delete} 个
                  </div>
                </div>
              );
            },
          },
          {
            title: "清理状态",
            key: "status",
            width: 105,
            render: (_, r) => {
              if (r.detailStatus === "loading") return <Typography.Text type="secondary">检查中...</Typography.Text>;
              if (r.detailStatus === "error") return <Typography.Text type="danger" style={{ fontSize: 12 }}>{r.detailError}</Typography.Text>;
              if (!r.plan) return null;
              if (r.plan.can_cleanup && r.plan.blockers.length === 0) {
                return <Tag color="success" style={{ marginInlineEnd: 0 }}>可三层同步删除</Tag>;
              }
              return (
                <div>
                  <Tag color="warning">受保护</Tag>
                  <div style={{ fontSize: 12, color: "#d46b08", marginTop: 2 }}>
                    {r.plan.blockers.join("；") || "暂不可清理"}
                  </div>
                </div>
              );
            },
          },
          {
            title: "操作",
            key: "action",
            width: 112,
            align: "center",
            render: (_, r) => {
              const delDisabled = locked || r.detailStatus !== "ready" || !r.plan?.can_cleanup || (r.plan?.blockers.length ?? 0) > 0;
              const canRebuildCategory = r.category === "sales_ledger" || r.category === "input" || r.category === "output";
              return (
                <Space size={0}>
                  <Button type="link" size="small" style={{ paddingInline: 4 }} disabled={locked} onClick={() => openAuditModal(r)}>检查</Button>
                  <Button
                    type="link"
                    size="small"
                    style={{ paddingInline: 4 }}
                    disabled={locked || !canRebuildCategory}
                    title={canRebuildCategory ? undefined : "仅销售单、取得发票和开具发票支持业务数据重建"}
                    onClick={() => void openRebuildModal(r)}
                  >
                    重建
                  </Button>
                  <Button
                    type="link"
                    danger
                    size="small"
                    style={{ paddingInline: 4 }}
                    loading={deletingTarget === r.rowKey}
                    disabled={delDisabled}
                    onClick={() => void openDeleteModal([r], r.rowKey)}
                  >
                    删除
                  </Button>
                </Space>
              );
            },
          },
        ]}
      />

      {/* 三层同步删除确认弹窗 */}
      <Modal
        title={`确认三层同步删除（${modalSummary.fileCount} 份数据源）`}
        open={open}
        onCancel={() => { if (!busy) setOpen(false); }}
        maskClosable={false}
        closable={!busy}
        keyboard={!busy}
        onOk={() => void execute()}
        confirmLoading={busy}
        okText="确认删除"
        cancelText="取消"
        okButtonProps={{ danger: true, disabled: !confirmed || !reason.trim() || word !== confirmWord }}
      >
        <Space direction="vertical" style={{ width: "100%" }}>
          <Alert
            type="warning"
            showIcon
            message="即将同步清理 Business / Originals / Cloudflare R2 三层数据，操作不可撤销。"
            description={
              <div style={{ fontSize: 12 }}>
                <div>· Business：{Object.entries(modalSummary.deleted).map(([k, c]) => `${names[k] || k} ${c}`).join("、") || "无业务明细"}（重置批次 {modalSummary.batchesReset}）</div>
                <div>· Originals：批次 {modalSummary.rawBatches} / 原始行 {modalSummary.rawRows} / 分块 {modalSummary.rawChunks}</div>
                <div>· Cloudflare R2：原件对象 {modalSummary.r2Count} 个</div>
              </div>
            }
          />
          <Checkbox checked={confirmed} disabled={busy} onChange={e => setConfirmed(e.target.checked)}>
            我已备份数据库，并确认有原始资料可重新导入
          </Checkbox>
          <Input.TextArea value={reason} maxLength={500} rows={2} placeholder="填写清理原因" disabled={busy} onChange={e => setReason(e.target.value)} />
          <Input value={word} placeholder={"输入 " + confirmWord} disabled={busy} onChange={e => setWord(e.target.value)} />
        </Space>
      </Modal>

      {/* 原始凭证一致性检查弹窗 */}
      <Modal
        title={`原始凭证一致性检查${auditRow ? ` · ${auditRow.filename}` : ""}`}
        open={auditOpen}
        width={760}
        onCancel={() => { if (!auditLoading) setAuditOpen(false); }}
        footer={<Button onClick={() => setAuditOpen(false)} disabled={auditLoading}>关闭</Button>}
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 12 }}>
          逐批校验原始文件、原始行、跨库引用和加工关联。只读检查，不改变业务、库存或财务记录。
        </Typography.Paragraph>
        <Space wrap style={{ marginBottom: 12 }}>
          <Button
            loading={auditLoading}
            disabled={auditLoading}
            onClick={() => { setAuditScopeAll(false); void runAuditScan(true, auditRow?.id ?? null); }}
          >
            检查当前文件
          </Button>
          <Button
            loading={auditLoading}
            disabled={auditLoading || (auditScopeAll && auditNext === null)}
            onClick={() => {
              const reset = !auditScopeAll;
              setAuditScopeAll(true);
              void runAuditScan(reset, null);
            }}
          >
            {auditScopeAll && auditItems.length ? "检查下一批（全库）" : "扫描全库批次"}
          </Button>
          <Button
            loading={auditLoading}
            disabled={auditLoading || auditChunks?.next_after_sha === null}
            onClick={() => void scanUnreferencedChunks(false)}
          >
            {auditChunks ? "下一页未引用分块" : "检查未引用分块"}
          </Button>
        </Space>
        {auditError && <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={auditError} />}
        <Typography.Paragraph style={{ marginBottom: 8 }}>
          已检查 {auditItems.length} 个批次 · 通过 {auditItems.filter(x => x.status === "verified").length} · 异常 {auditItems.filter(x => x.status === "inconsistent").length} · 未确认 {auditItems.filter(x => x.status === "not_verified").length}
        </Typography.Paragraph>
        <Table<AuditItem>
          size="small"
          bordered
          rowKey="batch_id"
          pagination={false}
          loading={auditLoading}
          dataSource={auditItems}
          scroll={{ y: 260 }}
          columns={[
            { title: "批次", dataIndex: "batch_id", width: 80, render: v => `#${v}` },
            { title: "类型", dataIndex: "batch_type", width: 150 },
            { title: "原始行 / 跨库行", width: 130, render: (_, r) => `${r.raw_rows ?? "—"} / ${r.archived_rows ?? "—"}` },
            {
              title: "结果",
              render: (_, r) => (
                <>
                  <Tag color={r.status === "verified" ? "success" : r.status === "inconsistent" ? "error" : "default"}>
                    {r.status === "verified" ? "通过" : r.status === "inconsistent" ? "异常" : "未确认"}
                  </Tag>
                  {r.issues.length > 0 && <span style={{ fontSize: 12 }}>{r.issues.map(x => issueLabels[x] ?? x).join("、")}</span>}
                </>
              ),
            },
          ]}
        />
        {auditChunks && (
          <Alert
            style={{ marginTop: 12 }}
            type={auditChunks.candidates.length ? "warning" : "info"}
            showIcon
            message={`本次扫描 ${auditChunks.scanned_chunks} 个分块，发现 ${auditChunks.candidates.length} 个未引用候选`}
            description={
              auditChunks.candidates.length > 0 ? (
                <ul style={{ maxHeight: 120, overflow: "auto", margin: 0 }}>
                  {auditChunks.candidates.map(x => <li key={x.sha256}>批次 #{x.batch_id} · {x.sha256}</li>)}
                </ul>
              ) : "全部原始分块引用正常。"
            }
          />
        )}
      </Modal>

      {/* 业务数据重建弹窗 */}
      <Modal
        title={`业务数据重建${rebuildRow ? ` · ${rebuildRow.filename}` : ""}`}
        open={rebuildOpen}
        width={720}
        onCancel={() => { if (!rebuildLoading) setRebuildOpen(false); }}
        footer={<Button onClick={() => setRebuildOpen(false)} disabled={rebuildLoading}>关闭</Button>}
      >
        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
          选择原始导入批次，重新生成业务记录。不清除原始文件、原始行、商品档案或审计日志。
        </Typography.Paragraph>
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="保留关联重建：发票仅恢复核对一致的原始描述；已出库销售核对实发量、实际出库成本和原凭证后重建订单金额及出库汇总。历史库存和已记账凭证不被重写。"
        />
        <Space wrap style={{ marginBottom: 12 }}>
          <Select<number>
            placeholder="选择可重建的已确认批次"
            style={{ minWidth: 320 }}
            value={rebuildBatchId}
            loading={rebuildLoading}
            disabled={rebuildLoading || !rebuildBatches.length}
            options={rebuildBatches.map(b => ({ value: b.batch_id, label: `${b.label} · ${b.filename} · ${b.batch_code}` }))}
            onChange={v => { setRebuildBatchId(v); setRebuildPlan(undefined); setRebuildResult(undefined); setRebuildConfirm(""); }}
          />
          <Select<RebuildMode>
            style={{ minWidth: 180 }}
            value={rebuildMode}
            disabled={rebuildLoading}
            options={[
              { value: "preserve", label: "保留关联重建（推荐）" },
              { value: "replace", label: "独立批次重建" },
            ]}
            onChange={v => { setRebuildMode(v); setRebuildPlan(undefined); setRebuildResult(undefined); setRebuildConfirm(""); }}
          />
          <Button type="primary" loading={rebuildLoading} disabled={!rebuildBatchId || rebuildLoading} onClick={() => void previewRebuild()}>
            检查影响范围
          </Button>
        </Space>
        {!rebuildLoading && !rebuildBatches.length && !rebuildError && (
          <Alert type="info" showIcon message="当前文件暂无支持重建的已确认批次（仅已确认的销售订单、取得发票、开具发票批次支持重建）" />
        )}
        {rebuildError && <Alert type="error" showIcon style={{ marginBottom: 12 }} message={rebuildError} />}
        {rebuildPlan && (
          <Card size="small" title="重建影响检查">
            <Descriptions
              size="small"
              bordered
              column={2}
              items={[
                { key: "kind", label: "业务类型", children: rebuildPlan.label },
                { key: "file", label: "原始文件", children: rebuildPlan.filename },
                { key: "raw", label: "原始行数（保留）", children: rebuildPlan.raw_rows },
                { key: "current", label: "当前业务记录", children: rebuildPlan.current_records },
                { key: "lines", label: "当前业务明细", children: rebuildPlan.current_lines },
                { key: "source", label: "原始有效单据数", children: rebuildPlan.source_records },
                { key: "from", label: "影响起始月份", children: rebuildPlan.affected_from || "未知" },
                { key: "safe", label: "检查结果", children: rebuildPlan.can_rebuild ? "可执行重建" : "禁止执行" },
              ]}
            />
            {rebuildPlan.blockers.length > 0 ? (
              <Alert
                style={{ marginTop: 12 }}
                type="warning"
                showIcon
                message="存在以下关联或异常"
                description={<ul>{rebuildPlan.blockers.map((item, i) => <li key={i}>{item}</li>)}</ul>}
              />
            ) : (
              <Space style={{ marginTop: 12 }} wrap>
                <Input value={rebuildConfirm} onChange={e => setRebuildConfirm(e.target.value)} placeholder="输入 确认重建" disabled={rebuildLoading} />
                <Button type="primary" danger loading={rebuildLoading} disabled={rebuildConfirm !== "确认重建" || rebuildLoading} onClick={() => void executeRebuild()}>
                  执行重建
                </Button>
              </Space>
            )}
          </Card>
        )}
        {rebuildResult && (
          <Alert
            style={{ marginTop: 12 }}
            type="success"
            showIcon
            message="业务数据重建完成"
            description={
              rebuildResult.mode === "preserve"
                ? `已核对 ${rebuildResult.rebuilt} 条业务单据，保留 ${rebuildResult.preserved_ids} 个单据 ID，修复 ${rebuildResult.changed_rows} 条记录（含明细）。`
                : `原记录 ${rebuildResult.removed} 条，重新生成 ${rebuildResult.rebuilt} 条，保留其他批次重复单据 ${rebuildResult.duplicates_preserved} 条。`
            }
          />
        )}
      </Modal>
    </Card>
  );
}
