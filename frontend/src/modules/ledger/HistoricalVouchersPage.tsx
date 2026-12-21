import { Button, Modal, Select, Table, Tag, Upload, Alert } from "antd";
import HistoricalClassificationPanel from "./HistoricalClassificationPanel";
import { UploadOutlined, ReloadOutlined } from "@ant-design/icons";
import { useEffect, useState } from "react";
import { apiFetch, notifyIfSessionExpired } from "../../shared/api/client";
import { l1Api, type EntityItem, type UserProfile } from "../../shared/api/l1";

type Line = { subject_code: string; subject_name: string; memo: string; debit: string; credit: string };
type Voucher = { id: number; period: string; date: string; voucher_no: string; debit: string; credit: string; lines: Line[] };
type Detail = { voucher_id: number; line_no: number; period: string; date: string; voucher_no: string; subject_name: string; memo: string; debit: string; credit: string };

export default function HistoricalVouchersPage({ currentUser, onNotify }: {
  currentUser: UserProfile; onNotify: (message: string) => void;
}) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entity, setEntity] = useState<number>();
  const [rows, setRows] = useState<Voucher[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [period, setPeriod] = useState("");
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const [selected, setSelected] = useState<Voucher>();
  const [file, setFile] = useState<File>();
  const [movements, setMovements] = useState<{code: string; name: string; debit: string; credit: string; net: string}[]>();
  const [detailSubject, setDetailSubject] = useState<{code: string; name: string}>();
  const [detailPage, setDetailPage] = useState(1);
  const [detailRows, setDetailRows] = useState<Detail[]>([]);
  const [detailTotal, setDetailTotal] = useState(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const canImport = currentUser.roles.some(r => r === "owner" || r === "finance_approver");
  useEffect(() => {
    l1Api.entities().then(e => { setEntities(e.filter(x => x.is_active)); if (e.filter(x => x.is_active).length === 1) setEntity(e.find(x => x.is_active)!.id); })
      .catch(e => setError(String(e.message || e)));
  }, []);
  useEffect(() => {
    if (!entity) return;
    let active = true;
    setLoading(true); setError("");
    const params = new URLSearchParams({ entity_id: String(entity), offset: String((page - 1) * 50), limit: "50" });
    if (period) params.set("period", period);
    apiFetch<{total: number; rows: Voucher[]}>("/api/v1/ledger/historical?" + params)
      .then(x => { if (active) { setRows(x.rows); setTotal(x.total); } })
      .catch(e => { if (active) { setRows([]); setTotal(0); setError(e.message || String(e)); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [entity, page, period, revision]);
  async function showMovements() {
    if (!entity) return;
    const params = new URLSearchParams({ entity_id: String(entity) });
    if (period) params.set("period", period);
    try {
      setMovements(await apiFetch("/api/v1/ledger/historical/movements?" + params));
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  }
  useEffect(() => {
    if (!entity || !detailSubject) return;
    let active = true;
    setDetailLoading(true);
    const params = new URLSearchParams({ entity_id: String(entity), subject_code: detailSubject.code,
      offset: String((detailPage - 1) * 50), limit: "50" });
    if (period) params.set("period", period);
    apiFetch<{total: number; rows: Detail[]}>("/api/v1/ledger/historical/subject-detail?" + params)
      .then(data => { if (active) { setDetailRows(data.rows); setDetailTotal(data.total); } })
      .catch(e => { if (active) { setDetailRows([]); setDetailTotal(0); setError(e.message || String(e)); setDetailSubject(undefined); } })
      .finally(() => { if (active) setDetailLoading(false); });
    return () => { active = false; };
  }, [entity, period, detailSubject, detailPage]);
  async function submit() {
    if (!file || !entity) return;
    setBusy(true); setError("");
    try {
      const body = new FormData(); body.append("entity_id", String(entity)); body.append("file", file);
      const response = await fetch("/api/v1/ledger/historical/import", { method: "POST", credentials: "include", body });
      notifyIfSessionExpired(response.status, "/api/v1/ledger/historical/import");
      const result = await response.json();
      if (!response.ok) throw new Error(result.message || "导入失败");
      onNotify("新增 " + result.inserted + " 张，重复 " + result.duplicates + " 张");
      setFile(undefined); setPage(1); setRevision(v => v + 1);
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
    finally { setBusy(false); }
  }
  return <section style={{ padding: 20 }}>
    <h2>历史凭证台账</h2>
    <HistoricalClassificationPanel entity={entity}/>
    <Alert type="info" showIcon message="历史凭证保留原始分录及红字金额。导入后可查询，尚不计入正式过账余额。" style={{ marginBottom: 16 }} />
    <div style={{ display: "flex", gap: 10, flexWrap: "wrap", marginBottom: 16 }}>
      <Select placeholder="选择经营主体" style={{ minWidth: 240 }} value={entity} onChange={v => { setEntity(v); setRows([]); setTotal(0); setPage(1); }}
        options={entities.map(e => ({ value: e.id, label: e.name }))} />
      <Select allowClear placeholder="全部期间" style={{ width: 140 }} value={period || undefined} onChange={v => { setPeriod(v || ""); setPage(1); }}
        options={Array.from({length: 120}, (_, i) => { const d = new Date(2030 - Math.floor(i / 12), 11 - i % 12, 1); const p = d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0"); return { value: p, label: p }; })} />
      <Button icon={<ReloadOutlined />} onClick={() => setRevision(v => v + 1)}>刷新</Button>
      <Button disabled={!entity} onClick={showMovements}>科目发生额</Button>
      {canImport && <Upload accept=".json" showUploadList={false} beforeUpload={f => { setFile(f); return false; }}>
        <Button disabled={!entity} icon={<UploadOutlined />}>选择历史凭证文件</Button>
      </Upload>}
    </div>
    {error && <Alert type="error" message={error} style={{ marginBottom: 12 }} />}
    <Table<Voucher> rowKey="id" loading={loading} dataSource={rows} scroll={{ x: 720 }}
      pagination={{ current: page, pageSize: 50, total, onChange: setPage }}
      columns={[
        { title: "日期", dataIndex: "date" }, { title: "期间", dataIndex: "period" },
        { title: "凭证号", dataIndex: "voucher_no" }, { title: "借方", dataIndex: "debit" },
        { title: "贷方", dataIndex: "credit" },
        { title: "操作", render: (_, r) => <Button type="link" onClick={() => setSelected(r)}>查看分录</Button> }
      ]} />
    <Modal open={!!movements} title="历史科目发生额" width={850} footer={null} onCancel={() => setMovements(undefined)}>
      <p>按已导入凭证汇总，不含期初余额。净额为借方减贷方。</p>
      <Table rowKey="code" dataSource={movements || []} pagination={{ pageSize: 20 }}
        columns={[{ title: "科目编码", dataIndex: "code" }, { title: "科目名称", dataIndex: "name" },
          { title: "借方", dataIndex: "debit" }, { title: "贷方", dataIndex: "credit" }, { title: "净额", dataIndex: "net" },
          { title: "操作", render: (_, row) => <Button type="link" onClick={() => { setDetailRows([]); setDetailTotal(0); setDetailPage(1); setDetailSubject({code: row.code, name: row.name}); }}>查看明细</Button> }]} />
    </Modal>
    <Modal open={!!detailSubject} title={`历史科目明细 ${detailSubject?.code || ""} ${detailSubject?.name || ""}`}
      width={1000} footer={null} onCancel={() => setDetailSubject(undefined)}>
      <p>仅展示已导入的历史分录，不含期初余额，也不计入正式账簿余额。</p>
      <Table<Detail> rowKey={r => `${r.voucher_id}-${r.line_no}`} loading={detailLoading} dataSource={detailRows} scroll={{ x: 700 }}
        pagination={{ current: detailPage, pageSize: 50, total: detailTotal, onChange: setDetailPage }}
        columns={[{ title: "日期", dataIndex: "date" }, { title: "期间", dataIndex: "period" },
          { title: "凭证号", dataIndex: "voucher_no" }, { title: "摘要", dataIndex: "memo" },
          { title: "借方", dataIndex: "debit" }, { title: "贷方", dataIndex: "credit" },
          { title: "标记", render: (_, row) => Number(row.debit) < 0 || Number(row.credit) < 0 ? <Tag color="red">红字</Tag> : null }]} />
    </Modal>
    <Modal open={!!selected} title={"凭证分录 " + (selected?.voucher_no || "")} onCancel={() => setSelected(undefined)} footer={null} width={850}>
      <Table rowKey={(_, i) => String(i)} pagination={false} dataSource={selected?.lines || []}
        columns={[{ title: "科目", dataIndex: "subject_name" }, { title: "摘要", dataIndex: "memo" },
          { title: "借方", dataIndex: "debit" }, { title: "贷方", dataIndex: "credit" },
          { title: "标记", render: (_, r) => Number(r.debit) < 0 || Number(r.credit) < 0 ? <Tag color="red">红字</Tag> : null }]} />
    </Modal>
    <Modal open={!!file} title="确认导入历史凭证" onCancel={() => { if (!busy) setFile(undefined); }} onOk={submit} confirmLoading={busy} okText="确认导入">
      <p>文件 {file?.name}</p><p>主体 {entities.find(e => e.id === entity)?.name}</p>
      <p>文件将归档到系统。重复凭证会跳过，内容冲突会停止导入。</p>
    </Modal>
  </section>;
}
