import { useEffect, useMemo, useState } from "react";
import { l1Api, type EntityItem } from "../../shared/api/l1";
import { l2Api, type TrialBalanceDTO } from "../../shared/api/l2";
import { downloadCsv } from "../../shared/utils/csv";

function monthNow() {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit" }).formatToParts(new Date());
  return parts.find(p => p.type === "year")!.value + "-" + parts.find(p => p.type === "month")!.value;
}

export default function TrialBalancePage() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entity, setEntity] = useState<number>();
  const [month, setMonth] = useState(monthNow);
  const [search, setSearch] = useState("");
  const [result, setResult] = useState<TrialBalanceDTO | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    l1Api.entities().then(rows => {
      if (!active) return;
      const list = rows.filter(e => e.is_active);
      setEntities(list); setEntity(list[0]?.id);
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : "主体加载失败"); });
    return () => { active = false; };
  }, []);
  useEffect(() => {
    if (!entity || !month) return;
    let active = true;
    setLoading(true); setError(""); setResult(null);
    l2Api.trialBalance(entity, month).then(r => { if (active) setResult(r); })
      .catch(e => { if (active) setError(e instanceof Error ? e.message : "余额表加载失败"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [entity, month, refresh]);

  const rows = useMemo(() => {
    const list = result?.rows ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return list;
    return list.filter(r => r.account_code.toLowerCase().includes(q) || r.account_name.toLowerCase().includes(q));
  }, [result, search]);

  return <div>
    <div className="wos-page-header">
      <div>
        <div className="wos-page-title-row">
          <h1 className="wos-page-title">科目发生额试算表</h1>
          {result && (
            <span className={`pill ${result.balanced ? "pill-success" : "pill-danger"}`}>
              {result.balanced ? "借贷平衡" : "借贷不平"}
            </span>
          )}
        </div>
      </div>
      <div className="wos-header-actions">
        <select className="wos-input" value={entity ?? ""} onChange={e => setEntity(Number(e.target.value))}>
          {!entities.length && <option value="">暂无主体</option>}
          {entities.map(e => <option key={e.id} value={e.id}>{e.name}</option>)}
        </select>
        <input className="wos-input mono" type="month" value={month} onChange={e => setMonth(e.target.value)} />
        <input className="wos-input" style={{ width: 165 }} placeholder="搜索科目编码 / 名称" value={search} onChange={e => setSearch(e.target.value)} />
        <button
          className="btn btn-export"
          disabled={rows.length === 0}
          onClick={() => {
            const entName = entities.find(e => e.id === entity)?.name ?? "当前主体";
            downloadCsv(
              `试算表-${entName}-${month}.csv`,
              ["科目编码", "科目名称", "借方发生额", "贷方发生额", "本期净发生额"],
              rows.map(r => [r.account_code, r.account_name, r.debit_total, r.credit_total, r.net_balance]),
            );
          }}
        >
          导出 CSV ({rows.length})
        </button>
        <button className="btn" onClick={() => setRefresh(n => n + 1)}>刷新</button>
      </div>
    </div>
    {error && <p role="alert">{error}</p>}
    {!loading && result && (
      <div className="kpi-grid-3" style={{ marginBottom: 14 }}>
        <div className="card kpi-card">
          <div className="kpi-top"><span>借方合计</span></div>
          <div className="kpi-value mono-num">¥ {result.total_debit}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>贷方合计</span></div>
          <div className="kpi-value mono-num">¥ {result.total_credit}</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top"><span>科目数</span></div>
          <div className="kpi-value mono-num">{rows.length}</div>
        </div>
      </div>
    )}
    {loading && <div className="card" style={{ padding: 24, color: "var(--text-muted)" }}>加载中…</div>}
    {!loading && result && <div className="card">
      <div className="wos-table-wrap">
        <table className="wos-table">
          <thead>
            <tr>
              <th>科目编码</th>
              <th>科目名称</th>
              <th className="align-right">借方</th>
              <th className="align-right">贷方</th>
              <th className="align-right">本期净发生额</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr><td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>暂无发生额记录</td></tr>
            ) : rows.map(r => (
              <tr key={r.account_id}>
                <td className="mono cell-primary">{r.account_code}</td>
                <td>{r.account_name}</td>
                <td className="align-right mono-num">{r.debit_total}</td>
                <td className="align-right mono-num">{r.credit_total}</td>
                <td className="align-right mono-num" style={{ fontWeight: 600 }}>{r.net_balance}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>}
  </div>;
}
