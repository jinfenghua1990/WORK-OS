import { Alert, Button, Input, Space, Table, Tag } from "antd";
import { useEffect, useState } from "react";
import { apiFetch } from "../../shared/api/client";

type Project = {
  id: number;
  name: string;
  project_no: string;
  entity_name: string | null;
  starts_on: string | null;
  accounting_currency: string | null;
  accounting_line_count: number;
  accounting_revenue: string | null;
  accounting_expense: string | null;
  accounting_profit: string | null;
};

function amount(value: string | null, row: Project) {
  if (!row.accounting_line_count || value == null || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString("zh-CN", {minimumFractionDigits: 2, maximumFractionDigits: 4});
}

export default function ProjectProfitPage() {
  const [rows, setRows] = useState<Project[]>([]);
  const [query, setQuery] = useState("");
  const [revision, refresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    setLoading(true);
    setError("");
    apiFetch<Project[]>("/api/v1/projects/exhibitions/projects")
      .then(data => { if (current) setRows(data); })
      .catch(e => {
        if (current) {
          setRows([]);
          setError(e instanceof Error ? e.message : "读取项目利润失败");
        }
      })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [revision]);

  const term = query.trim().toLowerCase();
  const filtered = rows.filter(r => [r.name, r.project_no, r.entity_name].some(v => v?.toLowerCase().includes(term)));
  const accounted = filtered.filter(r => r.accounting_line_count > 0).length;
  return <>
    <Space wrap style={{marginBottom: 12}}>
      <h1 className="wos-page-title">会务项目利润核算</h1>
      <Input allowClear aria-label="筛选会务项目" placeholder="项目名称、编号或主体" value={query}
        onChange={e => setQuery(e.target.value)} style={{width: 260}} />
      <Button loading={loading} onClick={() => refresh(v => v + 1)}>刷新</Button>
      {!loading && !error && <Tag>共 {filtered.length} 个项目，已有分录 {accounted} 个</Tag>}
    </Space>
    <p>按项目累计汇总损益分录，利润为收入减费用。未归入项目的费用不计入，暂无分录的项目用“—”表示。</p>
    {error ? <Alert type="error" showIcon message={error} /> :
      <Table<Project> rowKey="id" size="small" loading={loading} dataSource={filtered}
        pagination={{defaultPageSize: 25, showSizeChanger: true}} scroll={{x: 1080}}
        columns={[
          {title:"项目编号", dataIndex:"project_no", width:160},
          {title:"会务项目", dataIndex:"name", width:240, ellipsis:true},
          {title:"经营主体", dataIndex:"entity_name", width:190, ellipsis:true},
          {title:"开始日期", dataIndex:"starts_on", width:110},
          {title:"币种", dataIndex:"accounting_currency", width:70},
          {title:"收入", dataIndex:"accounting_revenue", align:"right", render:amount},
          {title:"费用", dataIndex:"accounting_expense", align:"right", render:amount},
          {title:"利润", dataIndex:"accounting_profit", align:"right", render:amount},
          {title:"分录", dataIndex:"accounting_line_count", width:95, render:n=>n || "暂无分录"},
        ]}/>}
  </>;
}
