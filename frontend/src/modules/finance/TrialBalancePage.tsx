import { useEffect, useState } from "react";
import { l1Api, type EntityItem } from "../../shared/api/l1";
import { l2Api, type TrialBalanceDTO } from "../../shared/api/l2";

function monthNow() {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit" }).formatToParts(new Date());
  return parts.find(p => p.type === "year")!.value + "-" + parts.find(p => p.type === "month")!.value;
}

export default function TrialBalancePage() {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entity, setEntity] = useState<number>();
  const [month, setMonth] = useState(monthNow);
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
  return <div>
    <div className="wos-page-header"><div><h1 className="wos-page-title">科目发生额试算表</h1><p className="wos-page-subtitle">按主体与期间查看已过账凭证的借贷发生额及净额，未包含期初余额。</p></div></div>
    <div className="card" style={{ marginBottom: 16, display: "flex", gap: 12, flexWrap: "wrap" }}>
      <label>经营主体 <select className="wos-input" value={entity ?? ""} onChange={e => setEntity(Number(e.target.value))}>
        {!entities.length && <option value="">暂无主体</option>}
        {entities.map(e => <option key={e.id} value={e.id}>{e.name}</option>)}
      </select></label>
      <label>期间 <input className="wos-input" type="month" value={month} onChange={e => setMonth(e.target.value)} /></label>
      <button className="btn" onClick={() => setRefresh(n => n + 1)}>刷新</button>
    </div>
    {error && <p role="alert">{error}</p>}
    {loading && <p>正在读取余额表…</p>}
    {!loading && result && <div className="card">
      <p>借方合计 {result.total_debit} · 贷方合计 {result.total_credit} · {result.balanced ? "借贷平衡" : "借贷不平衡"}</p>
      <table className="wos-table"><thead><tr><th>科目编码</th><th>科目名称</th><th>借方</th><th>贷方</th><th>本期净发生额</th></tr></thead>
        <tbody>{result.rows.map(r => <tr key={r.account_id}><td>{r.account_code}</td><td>{r.account_name}</td><td>{r.debit_total}</td><td>{r.credit_total}</td><td>{r.net_balance}</td></tr>)}</tbody>
      </table>
    </div>}
  </div>;
}
