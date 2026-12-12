import { useEffect, useState } from "react";
import { Alert, Button, Card, Descriptions, Input, Select, Space, Typography } from "antd";
import { apiFetch } from "../../shared/api/client";

type Entity = { id: number; code: string; name: string; is_active: boolean };
type Batch = { batch_id: number; batch_code: string; label: string; filename: string; source_rows: number };
type Mode = "replace" | "preserve";
type Plan = {
  mode: Mode; preserved_ids: number; changed_rows: number;
  changes: { table: string; id: number; fields: string[] }[];
  entity_id: number; batch_id: number; label: string; filename: string;
  raw_rows: number; current_records: number; current_lines: number;
  source_records: number; affected_from: string | null;
  blockers: string[]; can_rebuild: boolean; fingerprint: string;
};
type Result = { mode: Mode; preserved_ids?: number; changed_rows?: number; removed: number; rebuilt: number; duplicates_preserved: number; original_preserved: boolean };
const root = "/api/v1/system/data-rebuild";

export default function DataRebuildPage({ isOwner }: { isOwner: boolean }) {
  const [entities, setEntities] = useState<Entity[]>([]);
  const [entity, setEntity] = useState<number>();
  const [batches, setBatches] = useState<Batch[]>([]);
  const [batch, setBatch] = useState<number>();
  const [mode, setMode] = useState<Mode>("preserve");
  const [plan, setPlan] = useState<Plan>();
  const [confirmation, setConfirmation] = useState("");
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [listing, setListing] = useState(false);

  useEffect(() => {
    if (!isOwner) return;
    let active = true;
    void apiFetch<Entity[]>("/api/v1/foundation/entities").then(rows => {
      if (active) setEntities(rows.filter(row => row.is_active));
    }).catch((e: Error) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [isOwner]);

  useEffect(() => {
    if (!entity || !isOwner) return;
    let active = true;
    setListing(true);
    void apiFetch<Batch[]>(root + "/batches?entity_id=" + entity).then(rows => {
      if (active) setBatches(rows);
    }).catch((e: Error) => { if (active) setError(e.message); })
      .finally(() => { if (active) setListing(false); });
    return () => { active = false; };
  }, [entity, isOwner]);

  function resetPreview() {
    setPlan(undefined); setConfirmation(""); setResult(undefined); setError("");
  }

  async function preview() {
    if (!entity || !batch) return;
    resetPreview();
    setLoading(true);
    try {
      setPlan(await apiFetch<Plan>(root + "/preview", { method: "POST", body: JSON.stringify({ entity_id: entity, batch_id: batch, mode }) }));
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }

  async function execute() {
    if (!plan?.can_rebuild || confirmation !== "确认重建") return;
    setLoading(true);
    setError("");
    setPlan(undefined);
    setConfirmation("");
    try {
      setResult(await apiFetch<Result>(root + "/execute", {
        method: "POST", body: JSON.stringify({
          entity_id: plan.entity_id, batch_id: plan.batch_id,
          fingerprint: plan.fingerprint, confirmation, mode: plan.mode,
        }),
      }));
    } catch (e) { setError((e as Error).message); }
    finally { setLoading(false); }
  }

  if (!isOwner) return <Alert type="warning" showIcon message="仅系统所有者有权执行数据重建" />;

  return (
    <Space direction="vertical" size={12} style={{ width: "100%" }}>
      <Card size="small" title="业务数据重建">
        <Typography.Paragraph type="secondary">
          选择原始导入批次，重新生成业务记录。不清除原始文件、原始行、商品档案或审计日志。
        </Typography.Paragraph>
        <Alert type="info" showIcon message="保留关联重建：发票仅恢复核对一致的原始描述；已出库销售核对实发量、实际 FIFO 成本和原凭证后重建订单金额及出库汇总。历史库存和已记账凭证不被重写。" />
        <Space wrap style={{ marginTop: 16 }}>
          <Select<number> placeholder="选择经营主体" style={{ minWidth: 220 }} value={entity} disabled={loading}
            options={entities.map(row => ({ value: row.id, label: row.name + " · " + row.code }))}
            onChange={value => { setEntity(value); setBatch(undefined); setBatches([]); resetPreview(); }} />
          <Select<number> placeholder="选择已确认的原始批次" showSearch optionFilterProp="label"
            style={{ minWidth: 360, maxWidth: 560 }} value={batch} loading={listing} disabled={!entity || loading}
            options={batches.map(row => ({ value: row.batch_id, label: row.label + " · " + row.filename + " · " + row.batch_code }))}
            onChange={value => { setBatch(value); resetPreview(); }} />
          <Select<Mode> style={{ minWidth: 180 }} value={mode} disabled={loading}
            options={[{ value: "preserve", label: "保留关联重建（推荐）" }, { value: "replace", label: "独立批次重建" }]}
            onChange={value => { setMode(value); resetPreview(); }} />
          <Button type="primary" onClick={() => void preview()} loading={loading} disabled={!batch || !entity}>检查影响范围</Button>
        </Space>
      </Card>
      {error && <Alert type="error" showIcon message={error} description="请核对资料后重新检查。执行失败不会提交部分数据。" />}
      {plan && <Card size="small" title="重建影响检查">
        <Descriptions size="small" bordered column={2} items={[
          { key: "kind", label: "业务类型", children: plan.label },
          { key: "file", label: "原始文件", children: plan.filename },
          { key: "raw", label: "原始行数（保留）", children: plan.raw_rows },
          { key: "current", label: "当前业务记录", children: plan.current_records },
          { key: "lines", label: "当前业务明细", children: plan.current_lines },
          { key: "source", label: "原始有效单据数", children: plan.source_records },
          { key: "from", label: "影响起始月份", children: plan.affected_from || "未知" },
          { key: "safe", label: "检查结果", children: plan.can_rebuild ? "可执行重建" : "禁止执行" },
          ...(plan.mode === "preserve" ? [
            { key: "ids", label: "保留单据 ID", children: plan.preserved_ids },
            { key: "changes", label: "待修复记录数（含明细）", children: plan.changed_rows },
          ] : []),
        ]} />
        {plan.mode === "preserve" && plan.changes.length > 0 && <Typography.Paragraph style={{ marginTop: 12 }}>
          <strong>拟更新字段（最多显示 20 条）：</strong>
          <ul>{plan.changes.slice(0, 20).map(row => <li key={row.table + ":" + row.id}>{row.table} #{row.id}: {row.fields.join("、")}</li>)}</ul>
        </Typography.Paragraph>}
        {plan.blockers.length > 0 ? <Alert style={{ marginTop: 12 }} type="warning" showIcon message="存在以下关联或异常"
          description={<ul>{plan.blockers.map((item, i) => <li key={i}>{item}</li>)}</ul>} /> :
          <Space direction="vertical" style={{ marginTop: 12, width: "100%" }}>
            <Alert type="warning" showIcon message={plan.mode === "preserve" ? "保留记录 ID、库存流水、FIFO 批次及历史凭证。不改变出库量或已关联税务金额；不一致则阻止执行。" : "仅重建本批次的未关联业务记录；记录 ID 将重新生成。执行失败整体回滚。"} />
            <Space wrap>
              <Input value={confirmation} onChange={e => setConfirmation(e.target.value)} placeholder="输入 确认重建" disabled={loading} />
              <Button type="primary" danger disabled={confirmation !== "确认重建" || loading} onClick={() => void execute()}>执行重建</Button>
            </Space>
          </Space>}
      </Card>}
      {result && <Alert type="success" showIcon message="业务数据重建完成"
        description={result.mode === "preserve" ? `已核对 ${result.rebuilt} 条业务单据，保留 ${result.preserved_ids} 个单据 ID，修复 ${result.changed_rows} 条记录（含明细）。未删除原始凭证、库存或财务流水。` : `原记录 ${result.removed} 条，重新生成 ${result.rebuilt} 条，保留其他批次重复单据 ${result.duplicates_preserved} 条。原始凭证已保留。`} />}
    </Space>
  );
}
