import { useEffect, useState } from "react";
import { l1Api, type EntityItem } from "../../shared/api/l1";
import { l2Api, type SubledgerItemDTO } from "../../shared/api/l2";
import { l3Api, type BankAccountDTO, type BankTxSummaryDTO, type InvoiceDTO, type TaxReconPeriodDTO } from "../../shared/api/l3";

type Statement = { bank_account_id: number; period_ym: string; currency_code: string; opening_balance: string; closing_balance: string; status: string; evidence_file_id: number | null };
type BankCheck = { account: BankAccountDTO; statement?: Statement; summary: BankTxSummaryDTO };
type Data = { banks: BankCheck[]; invoices: InvoiceDTO[]; items: SubledgerItemDTO[]; tax: TaxReconPeriodDTO[] };
type Props = { path: string; onNavigate: (path: string) => void };
const root = "/finance-reconciliation";
const pages = [
  [root, "对账总览"], [root + "/bank", "银行对账"], [root + "/receivables", "往来对账"],
  [root + "/invoices", "发票对账"], [root + "/business", "业务对账"], [root + "/monthly", "月度结账"],
];

function currentMonth() {
  const parts = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit" }).formatToParts(new Date());
  return parts.find(p => p.type === "year")!.value + "-" + parts.find(p => p.type === "month")!.value;
}

// Monetary API values are decimal strings with at most four fractional digits.
function units(value: string): bigint {
  const match = /^(-?)(\d+)(?:\.(\d{1,4}))?$/.exec(value);
  if (!match) throw new Error("金额格式异常，无法核对");
  const n = BigInt(match[2]) * 10000n + BigInt((match[3] || "").padEnd(4, "0"));
  return match[1] ? -n : n;
}
function amount(value: bigint) {
  const sign = value < 0n ? "-" : "";
  const n = value < 0n ? -value : value;
  return sign + (n / 10000n).toString() + "." + (n % 10000n).toString().padStart(4, "0");
}
async function read<T>(url: string): Promise<T> {
  const response = await fetch(url, { credentials: "include" });
  if (!response.ok) throw new Error(response.status === 403 ? "当前账号无财务查看权限" : "对账数据加载失败，请稍后重试");
  return response.json() as Promise<T>;
}
function bankDifference(row: BankCheck): bigint | null {
  if (!row.statement || row.summary.total === 0) return null;
  const totals = row.summary.by_direction.filter(d => d.currency_code === row.statement!.currency_code);
  if (totals.length !== row.summary.by_direction.length) return null;
  const incoming = totals.filter(d => d.direction === "in").reduce((a, d) => a + units(d.total_amount), 0n);
  const outgoing = totals.filter(d => d.direction === "out").reduce((a, d) => a + units(d.total_amount), 0n);
  return units(row.statement.opening_balance) + incoming - outgoing - units(row.statement.closing_balance);
}
export default function FinancialReconciliationPage({ path, onNavigate }: Props) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entity, setEntity] = useState<number>();
  const [month, setMonth] = useState(currentMonth);
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(false);
  const view = pages.find(([p]) => p === path)?.[0] || root;
  useEffect(() => {
    let active = true;
    l1Api.entities().then(rows => {
      if (!active) return;
      const valid = rows.filter(e => e.is_active);
      setEntities(valid);
      setEntity(old => old ?? valid[0]?.id);
    }).catch(e => { if (active) setError(e instanceof Error ? e.message : "主体加载失败"); });
    return () => { active = false; };
  }, [refresh]);
  useEffect(() => {
    if (!entity || !month) return;
    let active = true;
    setLoading(true); setData(null); setError("");
    const needBanks = view === root || view === root + "/bank";
    const needInvoices = view === root || view === root + "/invoices";
    const needItems = view === root + "/receivables";
    const needTax = view === root || view === root + "/monthly";
    const query = new URLSearchParams({ entity_id: String(entity), period_ym: month });
    async function load() {
      const [banks, input, output, items, tax] = await Promise.all([
        needBanks ? (async () => {
          const [accounts, statements] = await Promise.all([
            l3Api.bankAccounts(entity),
            read<Statement[]>("/api/v1/treasury/bank-statements?entity_id=" + entity),
          ]);
          return Promise.all(accounts.map(async account => ({
            account,
            statement: statements.find(s => s.bank_account_id === account.id && s.period_ym === month),
            summary: await l3Api.bankTxSummary({ entity_id: entity, bank_account_id: account.id, period_ym: month }),
          })));
        })() : Promise.resolve([] as BankCheck[]),
        needInvoices ? read<InvoiceDTO[]>("/api/v1/treasury/invoices/input?" + query + "&limit=1000") : Promise.resolve([] as InvoiceDTO[]),
        needInvoices ? read<InvoiceDTO[]>("/api/v1/treasury/invoices/output?" + query + "&limit=1000") : Promise.resolve([] as InvoiceDTO[]),
        needItems ? l2Api.subledgerItems({ entity_id: entity }) : Promise.resolve([] as SubledgerItemDTO[]),
        needTax ? l3Api.taxReconciliations(entity) : Promise.resolve([] as TaxReconPeriodDTO[]),
      ]);
      if (active) setData({ banks, invoices: [...input, ...output], items, tax: tax.filter(t => t.period_ym === month) });
    }
    load().catch(e => { if (active) setError(e instanceof Error ? e.message : "对账加载失败"); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [entity, month, view, refresh]);

  function link(label: string, target: string) {
    return <button className="btn btn-sm" onClick={() => onNavigate(target)}>{label}</button>;
  }
  const bankRows = data?.banks ?? [];
  const invoiceRows = data?.invoices ?? [];
  return <div>
    <div className="wos-page-header"><div><h1 className="wos-page-title">财务对账</h1>
      <p className="wos-page-subtitle">按经营主体与期间核对，差异回到原业务处理。</p></div></div>
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="wos-toolbar" style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
        <label>经营主体 <select className="wos-input" value={entity ?? ""} onChange={e => setEntity(Number(e.target.value))}>
          {!entities.length && <option value="">暂无主体</option>}
          {entities.map(e => <option key={e.id} value={e.id}>{e.name}</option>)}
        </select></label>
        <label>期间 <input className="wos-input" type="month" value={month} onChange={e => setMonth(e.target.value)} /></label>
        <button className="btn" onClick={() => setRefresh(n => n + 1)}>刷新</button>
      </div>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 12 }}>
        {pages.map(([p, label]) => <button key={p} className={view === p ? "btn btn-primary" : "btn"} onClick={() => onNavigate(p)}>{label}</button>)}
      </div>
    </div>
    {error && <p role="alert">{error}</p>}
    {loading && <p>正在读取对账数据…</p>}
    {!loading && !error && data && <>
      {view === root && <div className="card">
        <h2>核对入口</h2>
        <p>银行账户 {bankRows.length} 个，余额差异 {bankRows.filter(b => bankDifference(b) !== null && bankDifference(b) !== 0n).length} 个，待核实 {bankRows.filter(b => bankDifference(b) === null).length} 个。</p>
        <p>本期已读取发票 {invoiceRows.length} 张（每个方向最多 1000 张）。税务对账草稿 {data.tax.filter(t => t.status === "draft").length} 条。</p>
        <p>余额算术一致仍需核实银行账面余额、未达账项与资料完整性。</p>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{pages.slice(1).map(([p, label]) => <span key={p}>{link(label, p)}</span>)}</div>
      </div>}
      {view === root + "/bank" && <div className="card"><h2>银行余额核对</h2>
        <p>期初 + 收入 − 支出与对账单期末余额比较。流水完整性和账面余额仍需财务核实。</p>
        <table className="wos-table"><thead><tr><th>账户</th><th>期初</th><th>期末</th><th>差额</th><th>状态</th></tr></thead><tbody>
          {bankRows.map(b => { const diff = bankDifference(b); return <tr key={b.account.id}>
            <td>{b.account.account_name}</td><td>{b.statement?.opening_balance ?? "—"}</td><td>{b.statement?.closing_balance ?? "—"}</td>
            <td>{diff === null ? "—" : amount(diff)}</td><td>{diff === null ? "资料待核实" : diff === 0n ? "算术一致" : "存在差额"}</td>
          </tr>; })}
        </tbody></table><p>{link("处理银行流水", "/treasury/bank")}</p>
      </div>}
      {view === root + "/receivables" && <div className="card"><h2>往来余额</h2>
        <p>当前子账余额，含部分核销。历史月末余额需结合核销日期核实。</p>
        <table className="wos-table"><thead><tr><th>单号</th><th>往来单位</th><th>类型</th><th>币种</th><th>剩余金额</th></tr></thead><tbody>
          {data.items.filter(i => i.status === "open" || i.status === "partial").map(i => <tr key={i.id}>
            <td>{i.item_no}</td><td>{i.party_name ?? "—"}</td><td>{{ ar: "应收", ap: "应付", employee_ap: "个人应付", advance_in: "预收", advance_out: "预付" }[i.item_type]}</td>
            <td>{i.currency_code}</td><td>{i.remaining_orig_amount}</td>
          </tr>)}
        </tbody></table><p>{link("进入应收应付核销", "/ledger/subledger")}</p>
      </div>}
      {view === root + "/invoices" && <div className="card"><h2>本期发票核对</h2>
        {(invoiceRows.filter(i => i.direction === "input").length >= 1000 || invoiceRows.filter(i => i.direction === "output").length >= 1000) && <p role="alert">结果可能达到接口上限，请在发票台账进一步核实。</p>}
        <table className="wos-table"><thead><tr><th>发票号码</th><th>方向</th><th>往来单位</th><th>价税合计</th><th>业务分配</th><th>红票</th></tr></thead><tbody>
          {invoiceRows.map(i => <tr key={i.id}><td>{i.invoice_no}</td><td>{i.direction === "input" ? "取得" : "开具"}</td>
            <td>{i.counterparty_name}</td><td>{i.total_amount} {i.currency_code}</td><td>{i.allocation_status ? ({ unassigned: "未分配", partial: "部分分配", assigned: "已分配", invalid: "异常" }[i.allocation_status]) : "待核实"}</td><td>{i.is_red ? "是" : "否"}</td></tr>)}
        </tbody></table><p>{link("取得发票", "/treasury/invoices-in")} {link("开具发票", "/treasury/invoices-out")}</p>
      </div>}
      {view === root + "/business" && <div className="card"><h2>业务核对入口</h2>
        <p>查看来源单据并处理差异。</p>
        <p>咖啡 {link("采购入库记录", "/coffee/purchase/records")} {link("销售单", "/coffee/sales")}</p>
        <p>会务 {link("会务清单", "/projects/exhibitions")}</p>
      </div>}
      {view === root + "/monthly" && <div className="card"><h2>月度税务与结账</h2>
        {data.tax.length === 0 ? <p>本期暂无税务对账记录。</p> : <table className="wos-table">
          <thead><tr><th>税率</th><th>应税未税销售</th><th>净开票</th><th>未开票调整</th><th>状态</th></tr></thead>
          <tbody>{data.tax.map(t => <tr key={t.id}><td>{t.tax_rate}</td><td>{t.taxable_sales_excl_tax}</td><td>{t.net_invoiced_excl_tax}</td><td>{t.unbilled_adjustment}</td><td>{t.status === "confirmed" ? "已确认" : "草稿"}</td></tr>)}</tbody>
        </table>}
        <p>{link("税务对账", "/treasury/tax-recon")} {link("月度资料", "/treasury/accountant-pack")} {link("审批与关账", "/ledger/approvals")}</p>
      </div>}
    </>}
  </div>;
}
