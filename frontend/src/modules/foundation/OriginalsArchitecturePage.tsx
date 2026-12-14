import { useEffect, useState } from "react";
import { Alert, Button, Card, Col, Row, Select, Space, Table, Tag, Typography } from "antd";
import { ArrowRightOutlined, ReloadOutlined } from "@ant-design/icons";
import { l1Api, type ArchiveBatchItem, type EvidenceFileItem } from "../../shared/api/l1";
import { OriginalFileModal } from "../evidence/OriginalArchive";
import "./storage-architecture.css";

const { Text, Title } = Typography;
const categories = [
  { value: "bank", label: "银行流水" },
  { value: "input", label: "取得发票" },
  { value: "output", label: "开具发票" },
  { value: "other", label: "其他原始凭证（含销售明细）" },
];
const flow = [
  ["r2", "Cloudflare R2", "原件及附件归档"],
  ["originals", "Supabase Originals", "原始数据留存"],
  ["business", "Supabase Business", "映射、校验、去重及核算"],
  ["run", "WORK-OS", "业务使用与追溯"],
];
const labels: Record<string, [string, string]> = {
  uploaded: ["default", "已归档"], mapped: ["blue", "已映射"], validated: ["orange", "待复核"],
  confirmed: ["blue", "待入库"], posted: ["green", "已入库"], dedup_archived: ["cyan", "全量去重归档"],
  rejected: ["red", "已驳回"],
};
const fmt = (value: string) => {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? "未获取" : d.toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false });
};
const pageSize = 30;
export default function OriginalsArchitecturePage({ onNavigate }: { onNavigate: (path: string) => void }) {
  const [category, setCategory] = useState("bank");
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [rows, setRows] = useState<ArchiveBatchItem[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState<Record<string, number> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<EvidenceFileItem | null>(null);
  useEffect(() => {
    let ignore = false;
    setCounts(null);
    l1Api.archiveBatches("all", 0, 1).then(r => { if (!ignore) setCounts(r.category_counts ?? null); })
      .catch(() => { if (!ignore) setCounts(null); });
    return () => { ignore = true; };
  }, [refresh]);
  useEffect(() => {
    let ignore = false;
    setBusy(true); setError(""); setRows([]); setTotal(0);
    l1Api.archiveBatches(category, (page - 1) * pageSize, pageSize).then(r => {
      if (!ignore) { setRows(r.items); setTotal(r.total); }
    }).catch(e => { if (!ignore) setError(e instanceof Error ? e.message : "读取归档批次失败"); })
      .finally(() => { if (!ignore) setBusy(false); });
    return () => { ignore = true; };
  }, [category, page, refresh]);
  const choose = (value: string) => { setCategory(value); setPage(1); };
  return <Space className="wos-architecture" direction="vertical" size={12} style={{ width: "100%" }}>
    <Card className="arch-overview" size="small">
      <Row align="middle" justify="space-between" gutter={[12, 8]}>
        <Col><Title level={4} style={{ margin: 0 }}>原始凭证架构</Title><Text type="secondary">原件归档 · 原始数据 · 加工状态 · 业务追溯</Text></Col>
        <Col><Space wrap><Button onClick={() => onNavigate("/evidence/files")}>原始凭证总览 / 上传</Button><Button icon={<ReloadOutlined />} loading={busy} onClick={() => setRefresh(v => v + 1)}>刷新</Button></Space></Col>
      </Row>
    </Card>
    <Card className="arch-panel arch-flow" size="small" title="原始凭证数据链路">
      <Row align="middle" gutter={[8, 8]}>
        {flow.map(([key, name, desc], i) => <Col xs={24} md={6} key={key}>
          <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <Card className={"arch-service arch-" + key} size="small" style={{ flex: 1, minWidth: 0 }}><Text strong>{name}</Text><div><Text type="secondary">{desc}</Text></div></Card>
            {i < flow.length - 1 && <ArrowRightOutlined />}
          </div>
        </Col>)}
      </Row>
      <Alert type="info" showIcon style={{ marginTop: 12 }} message="上图为目标架构；下方为当前应用真实归档与加工记录。独立 Supabase 落库和最终业务引用尚需单独验证，不以批次状态冒充双库连接状态。" />
    </Card>
    <Card className="arch-panel" size="small" title="原始凭证分类">
      <Row gutter={[12, 8]}>
        {categories.map(c => <Col xs={12} md={6} key={c.value}>
          <Button type={category === c.value ? "primary" : "default"} block style={{ height: "auto", padding: 12, textAlign: "left" }} onClick={() => choose(c.value)}>
            <div>{c.label}</div><div style={{ fontSize: 22, fontWeight: 600 }}>{counts?.[c.value] ?? "—"}</div><div style={{ fontSize: 12 }}>归档记录</div>
          </Button>
        </Col>)}
      </Row>
    </Card>
    <Card className="arch-panel arch-runtime" size="small" title="原件与加工批次明细" extra={<Space wrap>
      <Select value={category} options={categories} onChange={choose} style={{ width: 220 }} />
      <Button size="small" onClick={() => onNavigate("/evidence/" + category)}>进入分类归档</Button>
    </Space>}>
      {error && <Alert type="error" showIcon message={error} />}
      <Table<ArchiveBatchItem> size="small" loading={busy} rowKey={r => r.batch ? "b" + r.batch.id : "f" + r.file.id} dataSource={rows}
        scroll={{ x: 1280 }} pagination={{ current: page, total, pageSize, showSizeChanger: false, onChange: setPage }}
        locale={{ emptyText: error ? "读取失败" : "暂无归档记录" }}
        onRow={r => ({ onDoubleClick: () => setSelected(r.file) })}
        columns={[
          { title: "原始文件", width: 230, render: (_, r) => <><Text strong>{r.file.original_filename}</Text><div><Text type="secondary">文件 #{r.file.id} · {r.batch?.batch_code ?? "仅归档"}</Text></div></> },
          { title: "导入时间（北京）", width: 160, render: (_, r) => fmt(r.batch?.created_at ?? r.file.created_at) },
          { title: "原始日期范围", width: 200, render: (_, r) => r.original_summary?.date_start && r.original_summary.date_end ? r.original_summary.date_start + " ～ " + r.original_summary.date_end : "未识别" },
          { title: "原始记录数", width: 100, render: (_, r) => r.original_summary?.record_count ?? r.batch?.total_rows ?? "未获取" },
          { title: "原件归档", width: 120, render: (_, r) => <><Tag color={r.file.storage_backend === "r2" ? "blue" : "default"}>{r.file.storage_backend === "r2" ? "R2 归档记录" : r.file.storage_backend || "未识别"}</Tag><div>{(r.file.byte_size / 1024).toFixed(1)} KB</div></> },
          { title: "原始数据", width: 140, render: (_, r) => r.original_summary ? <Tag color="blue">有原始行记录</Tag> : <Tag>原始行未核实</Tag> },
          { title: "业务加工", width: 145, render: (_, r) => { const status = r.batch?.status; const item = status ? labels[status] : null; return <Tag color={item?.[0] ?? "default"}>{item?.[1] ?? status ?? "未加工"}</Tag>; } },
          { title: "异常 / 重复", width: 125, render: (_, r) => r.batch ? <>{r.batch.error_rows} / {String(r.batch.summary_json.dedup_skipped_rows ?? r.batch.summary_json.duplicates ?? "—")}</> : "—" },
          { title: "明细", width: 160, render: (_, r) => <Space size={4}><Button type="link" size="small" onClick={() => setSelected(r.file)}>原件</Button>{r.batch && !r.batch.batch_type.startsWith("invoice_register_") && <Button type="link" size="small" onClick={() => onNavigate("/evidence/imports?batch=" + r.batch!.id)}>加工</Button>}</Space> },
        ]} />
      <Text type="secondary">双击打开原文件；加工记录显示实际批次状态，不代表已迁移至目标双库。归档数量按原件及批次记录统计。</Text>
    </Card>
    <OriginalFileModal file={selected} onClose={() => setSelected(null)} />
  </Space>;
}
