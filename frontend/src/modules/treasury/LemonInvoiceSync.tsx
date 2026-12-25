import { useState } from "react";
import { Alert, Button, Modal, Select, Space, Table, Tag } from "antd";
import { apiFetch } from "../../shared/api/client";

type Period = { id: number; year: string | number; month: string | number };
type Item = { invoice_no: string; issue_date: string; counterparty_name: string; cloud_total: string; classification: string; reason: string; digest: string | null };
type Preview = { items: Item[]; truncated: boolean; summary: Record<string, number> };
type SyncHistoryRow = { id: number; period_ym: string; direction: string; status: string; created_at: string | null };
type RecentSyncOut = {
  periods_checked: number;
  imported_count: number;
  duplicate_count: number;
  mismatch_count: number;
  review_count: number;
  failed_count: number;
};

const base = "/api/v1/tax-integration/cloud-finance";

export function LemonInvoiceSync({
  entity,
  direction,
  onDone,
  onNotify,
}: {
  entity?: number;
  direction: "input" | "output";
  onDone: () => void;
  onNotify: (s: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [periods, setPeriods] = useState<Period[]>([]);
  const [history, setHistory] = useState<SyncHistoryRow[]>([]);
  const [period, setPeriod] = useState<number>();
  const [preview, setPreview] = useState<Preview>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<string[]>([]);

  async function start() {
    if (!entity) {
      onNotify("请先选择需要取票的主体");
      return;
    }
    setOpen(true);
    setPreview(undefined);
    setPeriod(undefined);
    setPeriods([]);
    setHistory([]);
    setError("");
    setBusy(true);
    try {
      const [ps, hist] = await Promise.all([
        apiFetch<Period[]>(base + "/periods?entity_id=" + entity),
        apiFetch<SyncHistoryRow[]>(base + "/invoice-sync-history?entity_id=" + entity + "&limit=5").catch(() => []),
      ]);
      setPeriods(ps);
      setHistory(hist);
      if (ps.length > 0) {
        setPeriod(ps[ps.length - 1].id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "读取期间失败");
    } finally {
      setBusy(false);
    }
  }

  async function read() {
    if (!entity || period === undefined) return;
    setBusy(true);
    setError("");
    setPreview(undefined);
    try {
      const q = new URLSearchParams({ entity_id: String(entity), period_id: String(period), direction });
      const data = await apiFetch<Preview>(base + "/invoice-sync-preview?" + q);
      setPreview(data);
      setSelected(data.items.filter((x) => x.classification === "new" && x.digest).map((x) => x.invoice_no));
    } catch (e) {
      setError(e instanceof Error ? e.message : "取票失败");
    } finally {
      setBusy(false);
    }
  }

  async function syncRecent() {
    if (!entity) return;
    setBusy(true);
    setError("");
    try {
      const r = await apiFetch<RecentSyncOut>(base + "/invoice-sync-recent", {
        method: "POST",
        body: JSON.stringify({ entity_id: entity, months: 2, direction, confirmed: true }),
      });
      onNotify(
        `近 2 月${direction === "input" ? "进项" : "销项"}同步完成：新增 ${r.imported_count} 张，重复 ${r.duplicate_count} 张，待核对 ${r.mismatch_count + r.review_count} 张，失败 ${r.failed_count} 张`,
      );
      setOpen(false);
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "近 2 月一键同步失败");
    } finally {
      setBusy(false);
    }
  }

  async function confirm() {
    if (!entity || period === undefined || !preview) return;
    const items = preview.items.filter((x) => selected.includes(x.invoice_no) && x.classification === "new" && x.digest);
    if (!items.length) return;
    setBusy(true);
    setError("");
    let added = 0;
    let skipped = 0;
    let failed = 0;
    try {
      for (let i = 0; i < items.length; i += 200) {
        const r = await apiFetch<{ imported_count: number; skipped_duplicate_count: number; failed_count: number }>(
          base + "/invoice-sync-confirm",
          {
            method: "POST",
            body: JSON.stringify({
              entity_id: entity,
              period_id: period,
              direction,
              confirmed: true,
              items: items.slice(i, i + 200).map((x) => ({ number: x.invoice_no, digest: x.digest })),
            }),
          },
        );
        added += r.imported_count;
        skipped += r.skipped_duplicate_count;
        failed += r.failed_count;
      }
      onNotify(`取票完成，新增 ${added} 张，重复 ${skipped} 张，失败 ${failed} 张`);
      setOpen(false);
    } catch (e) {
      setError((e instanceof Error ? e.message : "同步失败") + `，已新增 ${added} 张，请重新预检`);
    } finally {
      setBusy(false);
      onDone();
    }
  }

  const labels: Record<string, string> = { new: "可新增", duplicate: "重复", mismatch: "金额差异", review: "需核对" };
  const lastSync = history[0];

  return (
    <>
      <Button onClick={() => void start()}>柠檬云一键取票</Button>
      <Modal
        open={open}
        title={direction === "input" ? "柠檬云进项取票" : "柠檬云销项取票"}
        width={880}
        onCancel={() => !busy && setOpen(false)}
        footer={
          <Space>
            <Button disabled={busy} onClick={() => setOpen(false)}>取消</Button>
            <Button type="primary" loading={busy} disabled={!selected.length || !preview} onClick={() => void confirm()}>
              确认同步 {selected.length} 张
            </Button>
          </Space>
        }
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message={
            lastSync
              ? `系统已配置每日 06:00 自动拉取近 2 月进销项发票（严格只读柠檬云）。上次同步：${lastSync.created_at?.slice(0, 16).replace("T", " ") ?? "—"} · ${lastSync.period_ym} (${lastSync.status})`
              : "系统已配置每日 06:00 自动拉取近 2 月进销项发票（严格只读柠檬云）。您也可在下方一键同步近 2 月或按期间预检导入。"
          }
        />
        <Space wrap style={{ marginBottom: 12 }}>
          <Select
            style={{ width: 180 }}
            placeholder="选择云端会计期间"
            value={period}
            onChange={(v) => {
              setPeriod(v);
              setPreview(undefined);
              setSelected([]);
            }}
            options={[...periods].reverse().map((p) => ({ value: p.id, label: p.year + "-" + String(p.month).padStart(2, "0") }))}
          />
          <Button loading={busy} disabled={period === undefined} onClick={() => void read()}>
            读取并查重
          </Button>
          <Button type="primary" ghost loading={busy} disabled={!periods.length} onClick={() => void syncRecent()}>
            一键同步近 2 月{direction === "input" ? "进项" : "销项"}
          </Button>
        </Space>
        {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 10 }} />}
        {preview && (
          <>
            <Alert type="info" showIcon style={{ marginBottom: 8 }} message="仅同步选中的新增发票，重复和差异记录保留供核对。" />
            {preview.truncated && <Alert type="warning" style={{ marginBottom: 8 }} message="云端结果超过读取上限，本次结果可能不完整。" />}
            <Table
              size="small"
              rowKey="invoice_no"
              dataSource={preview.items}
              pagination={{ pageSize: 10 }}
              rowSelection={{
                selectedRowKeys: selected,
                onChange: (k) => setSelected(k.map(String)),
                getCheckboxProps: (r) => ({ disabled: r.classification !== "new" || !r.digest }),
              }}
              columns={[
                { title: "发票号码", dataIndex: "invoice_no" },
                { title: "日期", dataIndex: "issue_date" },
                { title: "往来单位", dataIndex: "counterparty_name" },
                { title: "价税合计", dataIndex: "cloud_total" },
                {
                  title: "状态",
                  render: (_, r) => <Tag color={r.classification === "new" ? "green" : "default"}>{labels[r.classification] || r.classification}</Tag>,
                },
              ]}
            />
          </>
        )}
      </Modal>
    </>
  );
}
