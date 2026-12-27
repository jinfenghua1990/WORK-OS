import TrialBalancePage from "../finance/TrialBalancePage";
import { useSearchParams } from "react-router-dom";
import { openingTrial, downloadBook } from "./bookTools";
import { useRef, useEffect, useState } from "react";
import { Alert, Button, Card, Input, Modal, Select, Space, Spin, Table, Tabs, Tag, message } from "antd";
import { apiFetch } from "../../shared/api/client";
import { l1Api, type EntityItem } from "../../shared/api/l1";

type AccountOption = { id: number; code: string; name: string; category: string; is_active: boolean };
type BalanceRow = {
  account_id: number;
  account_code: string;
  account_name: string;
  category: string;
  opening_debit: string;
  opening_credit: string;
  period_debit: string;
  period_credit: string;
  ytd_debit: string;
  ytd_credit: string;
  ending_debit: string;
  ending_credit: string;
};
type BalanceSheetResult = {
  entity_id: number;
  period_ym: string;
  rows: BalanceRow[];
  totals: {
    opening_debit: string;
    opening_credit: string;
    opening_balanced: boolean;
    period_debit: string;
    period_credit: string;
    period_balanced: boolean;
    ytd_debit: string;
    ytd_credit: string;
    ytd_balanced: boolean;
    ending_debit: string;
    ending_credit: string;
    ending_balanced: boolean;
  };
};
type LedgerLine = {
  journal_id: number;
  entry_no: string;
  entry_date: string;
  summary: string;
  debit: string;
  credit: string;
  direction: string;
  balance: string;
};
type AccountLedgerResult = {
  entity_id: number;
  account_id: number;
  account_code: string;
  account_name: string;
  period_ym: string;
  opening_direction: string;
  opening_balance: string;
  lines: LedgerLine[];
  period_debit: string;
  period_credit: string;
  ytd_debit: string;
  ytd_credit: string;
  ending_direction: string;
  ending_balance: string;
};
type BsItem = { account_code: string; account_name: string; opening: string; ending: string };
type IsItem = { account_code: string; account_name: string; period: string; ytd: string };
type FinancialStatementsResult = {
  entity_id: number;
  period_ym: string;
  balance_sheet: {
    assets: BsItem[];
    liabilities: BsItem[];
    equity: BsItem[];
    assets_opening_total: string;
    assets_ending_total: string;
    liabilities_ending_total: string;
    equity_ending_total: string;
    liab_equity_opening_total: string;
    liab_equity_ending_total: string;
    balanced: boolean;
  };
  income_statement: {
    revenues: IsItem[];
    expenses: IsItem[];
    revenue_period_total: string;
    revenue_ytd_total: string;
    expense_period_total: string;
    expense_ytd_total: string;
    net_profit_period: string;
    net_profit_ytd: string;
  };
};

function currentYm() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(new Date());
  return `${parts.find((p) => p.type === "year")!.value}-${parts.find((p) => p.type === "month")!.value}`;
}

export default function AccountingBooksPage({ defaultBook = "balance" }: { defaultBook?: string } = {}) {
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [entityId, setEntityId] = useState<number>();
  const [periodYm, setPeriodYm] = useState(currentYm);
  const [accounts, setAccounts] = useState<AccountOption[]>([]);
  const [accountId, setAccountId] = useState<number>();
  const [params, setParams] = useSearchParams();
  const book = params.get("book") ?? "";
  const activeTab = ["ledger", "statements", "cashflow", "trial"].includes(book)
    ? book
    : ["ledger", "statements", "cashflow", "trial"].includes(defaultBook)
      ? defaultBook
      : "balance";
  const setActiveTab = (key: string) => {
    const next = new URLSearchParams(params);
    if (next.has("tab")) next.set("tab", "books");
    next.delete("entry");
    next.set("book", key);
    setParams(next);
  };
  const [balanceData, setBalanceData] = useState<BalanceSheetResult | null>(null);
  const [ledgerData, setLedgerData] = useState<AccountLedgerResult | null>(null);
  const [fsData, setFsData] = useState<FinancialStatementsResult | null>(null);
  const [cfData, setCfData] = useState<{
    opening_cash: string;
    period_inflow: string;
    period_outflow: string;
    net_change: string;
    ending_cash: string;
    lines: { journal_id: number; entry_date: string; bucket: string; summary: string; amount: string }[];
  } | null>(null);
  const [pnlOpen, setPnlOpen] = useState(false);
  const [pnlPlan, setPnlPlan] = useState<{
    period_ym: string;
    revenue_total: string;
    expense_total: string;
    net_profit: string;
    can_close: boolean;
    blocker: string | null;
    lines: { account_code: string; account_name: string; debit: string; credit: string; memo: string }[];
  } | null>(null);
  const [pnlBusy, setPnlBusy] = useState(false);
  const [smartOpen, setSmartOpen] = useState(false);
  const [smartBusy, setSmartBusy] = useState(false);
  const [smartPlan, setSmartPlan] = useState<{
    candidates: {
      kind: string;
      title: string;
      source_count: number;
      amount: string;
      can_generate: boolean;
      blocker: string | null;
    }[];
  } | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [openingOpen, setOpeningOpen] = useState(false);
  const [openingDate, setOpeningDate] = useState(() => `${currentYm()}-01`);
  const [openingDraft, setOpeningDraft] = useState<Record<number, { debit: string; credit: string }>>({});
  const [openingBusy, setOpeningBusy] = useState(false);

  function closeEntry(kind: "smart" | "opening") {
    if (kind === "smart") setSmartOpen(false);
    else setOpeningOpen(false);
    if (params.get("entry") !== kind || window.location.search !== "?" + params.toString()) return;
    const next = new URLSearchParams(params);
    next.delete("entry");
    setParams(next, {replace: true});
  }
  async function previewSmart() {
    if (!entityId || !periodYm) return;
    setSmartBusy(true);
    setSmartOpen(true);
    setSmartPlan(null);
    try {
      const qs = new URLSearchParams({ entity_id: String(entityId), period_ym: periodYm, kind: "all" });
      setSmartPlan(await apiFetch(`/api/v1/ledger/smart-vouchers/preview?${qs}`));
    } catch (e) {
      message.error(e instanceof Error ? e.message : "智能凭证预览失败");
      closeEntry("smart");
    } finally {
      setSmartBusy(false);
    }
  }
  const entry = params.get("entry");
  const entryHandled = useRef<string | null>(null);
  useEffect(() => {
    if (entryHandled.current !== entry) {
      if (entryHandled.current === "smart") setSmartOpen(false);
      if (entryHandled.current === "opening") setOpeningOpen(false);
      entryHandled.current = null;
    }
    if (!entry || !periodYm) return;
    if (!entityId || entryHandled.current === entry) return;
    if (entry === "opening") {
      if (!accounts.some(a => a.is_active)) return;
      setOpeningOpen(true);
    }
    if (entry === "smart") void previewSmart();
    entryHandled.current = entry;
  }, [entry, entityId, accounts, periodYm]);

  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    setError("");
    let active = true;
    Promise.all([l1Api.entities(), apiFetch<AccountOption[]>("/api/v1/ledger/accounts")])
      .then(([ents, accs]) => {
        if (!active) return;
        const list = ents.filter((e) => e.is_active);
        if (!list.length) throw new Error("没有可用经营主体，请检查主体权限");
        setEntities(list);
        setEntityId(list[0]?.id);
        setAccounts(accs);
        setAccountId(accs[0]?.id);
      })
      .catch((e) => {
        if (active) setError(e instanceof Error ? e.message : "初始化失败");
      });
    return () => {
      active = false;
    };
  }, [attempt]);

  const [revision, setRevision] = useState(0);
  const refresh = () => entityId ? setRevision(n => n + 1) : setAttempt(n => n + 1);
  const request = useRef(0);
  type SourceTable = {title:string; rows:Record<string,string>[]};
  const [originals,setOriginals] = useState<SourceTable[]>([]);
  const historical = entityId === 1 && periodYm >= "2022-01" && periodYm <= "2026-09";
  const sourceView = historical && (activeTab === "statements" || activeTab === "cashflow");
  const scope = [entityId, periodYm, activeTab, accountId, revision].join("/");
  const [loadedScope, setLoadedScope] = useState("");
  useEffect(() => {
    if (!entityId) return;
    const id = ++request.current;
    setOriginals([]);
    setBalanceData(null);
    setLedgerData(null);
    setFsData(null);
    setCfData(null);
    setError("");
    if (!periodYm || (activeTab === "ledger" && !accountId)) {
      setLoading(false);
      setError(!periodYm ? "请选择会计期间" : "请选择科目");
      return;
    }
    setLoading(true);
    const qs = new URLSearchParams({ entity_id: String(entityId), period_ym: periodYm });
    if (activeTab === "ledger") qs.set("account_id", String(accountId));
    async function read<T>(path: string, apply: (result: T) => void) {
      try {
        const result = await apiFetch<T>(`/api/v1/ledger/books/${path}?${qs}`);
        if (id !== request.current) return;
        apply(result);
        setLoadedScope(scope);
      } catch (e) {
        if (id === request.current) setError(e instanceof Error ? e.message : "账表加载失败，请重试");
      } finally {
        if (id === request.current) setLoading(false);
      }
    }
    if (sourceView) {
      const tables = activeTab === "cashflow" ? [["现金流量表","cash-flow-statement"]]
        : [["资产负债表","balance-sheet"],["利润表","income-sheet"]];
      void Promise.all(tables.map(async ([title,kind]) => {
        const rows = await apiFetch<SourceTable["rows"]>(`/api/v1/ledger/historical/trial-balances/statements/${periodYm}/${kind}?entity_id=${entityId}`);
        if (!rows.length) throw new Error(title+"原表为空");
        return { title, rows };
      })).then(result => {
        if (id === request.current) { setOriginals(result); setLoadedScope(scope); }
      }).catch(() => {
        if (id === request.current) setError("柠檬云原表读取失败，请重试。已停止显示复算数据。");
      }).finally(() => { if (id === request.current) setLoading(false); });
      return () => { request.current++; };
    }
    switch (activeTab) {
      case "ledger": void read<AccountLedgerResult>("account-ledger", setLedgerData); break;
      case "statements": void read<FinancialStatementsResult>("financial-statements", setFsData); break;
      case "cashflow": void read<NonNullable<typeof cfData>>("cash-flow", setCfData); break;
      default: void read<BalanceSheetResult>("balance-sheet", setBalanceData);
    }
    return () => { request.current++; };
  }, [scope, activeTab, entityId, accountId, periodYm]);

  const entityName = entities.find(e => e.id === entityId)?.name ?? "";
  const originalView = loadedScope === scope && originals.map(({title,rows}) =>
    <Card key={title} size="small" title={title+" · "+periodYm} extra={<Tag color="blue">柠檬云原表 · 只读</Tag>}>
      <Table size="small" pagination={false} scroll={{x:"max-content"}} dataSource={rows}
        rowKey={(_,i)=>String(i)} columns={Object.keys(rows[0]).map(key=>({
          title:key,dataIndex:key,render:(v:string)=>String(v??"").replaceAll("&nbsp;"," ")
        }))}/>
    </Card>);
  function exportBook() {
    const save = (label: string, rows: string[][]) => downloadBook(entityName, periodYm, label, rows);
    if (sourceView) {
      if (loadedScope !== scope || !originals.length) return;
      save("柠檬云原表-"+originals.map(t=>t.title).join("与"), originals.flatMap(({title,rows})=>{
        const keys=Object.keys(rows[0]);
        return [[title],keys,...rows.map(row=>keys.map(k=>String(row[k]??"").replaceAll("&nbsp;"," "))),[]];
      }));
    } else if (balanceData) {
      const keys = ["opening_debit","opening_credit","period_debit","period_credit","ytd_debit","ytd_credit","ending_debit","ending_credit"] as const;
      save("科目余额表", [
        ["编码","科目","期初借","期初贷","本期借","本期贷","累计借","累计贷","期末借","期末贷"],
        ...balanceData.rows.map(r => [r.account_code,r.account_name,...keys.map(k => r[k])]),
        ["","合计",...keys.map(k => balanceData.totals[k])],
      ]);
    } else if (ledgerData) {
      const d = ledgerData;
      save("明细账-" + d.account_code, [
        [d.account_code,d.account_name],
        ["日期","凭证号","摘要","借方","贷方","方向","余额"],
        ["","","期初","","",d.opening_direction,d.opening_balance],
        ...d.lines.map(r => [r.entry_date,r.entry_no,r.summary,r.debit,r.credit,r.direction,r.balance]),
        ["","","本期合计",d.period_debit,d.period_credit,d.ending_direction,d.ending_balance],
        ["","","本年累计",d.ytd_debit,d.ytd_credit],
      ]);
    } else if (fsData) {
      const {balance_sheet:b,income_statement:i} = fsData;
      save("资产负债表与利润表", [
        ["资产负债表","编码","科目","期初","期末"],
        ...[b.assets,b.liabilities,b.equity].flatMap((group,n) => group.map(r => [["资产","负债","权益"][n],r.account_code,r.account_name,r.opening,r.ending])),
        ["资产合计","","",b.assets_opening_total,b.assets_ending_total],
        ["负债及权益合计","","",b.liab_equity_opening_total,b.liab_equity_ending_total],
        [],["利润表","编码","科目","本期","累计"],
        ...[i.revenues,i.expenses].flatMap((group,n) => group.map(r => [n ? "费用":"收入",r.account_code,r.account_name,r.period,r.ytd])),
        ["收入合计","","",i.revenue_period_total,i.revenue_ytd_total],
        ["费用合计","","",i.expense_period_total,i.expense_ytd_total],
        ["净利润","","",i.net_profit_period,i.net_profit_ytd],
      ]);
    } else if (cfData) {
      save("现金流量表", [
        ["期初","流入","流出","净变动","期末"],
        [cfData.opening_cash,cfData.period_inflow,cfData.period_outflow,cfData.net_change,cfData.ending_cash],
        ["日期","分类","摘要","金额"],
        ...cfData.lines.map(r => [r.entry_date,r.bucket,r.summary,r.amount]),
      ]);
    }
  }

  const activeAccounts = accounts.filter(a => a.is_active);
  const { lines: openingLines, debit, credit, balanced: openingBalanced, problem } = openingTrial(activeAccounts, openingDraft);
  const submitOpeningBalance = async () => {
    if (!entityId || !openingBalanced || !openingDate.startsWith(periodYm + "-")) return;
    setOpeningBusy(true);
    try {
      await apiFetch("/api/v1/ledger/journals", {
        method: "POST",
        body: JSON.stringify({
          entity_id: entityId,
          entry_date: openingDate,
          entry_type: "opening",
          description: `期初余额初始化（${openingDate.slice(0, 7)}）`,
          source_type: "opening_balance",
          source_id: `${entityId}:${openingDate.slice(0, 7)}`,
          lines: openingLines.map((ln) => ({
            account_id: ln.account_id,
            memo: "期初余额",
            currency_code: "CNY",
            orig_debit: ln.debit,
            orig_credit: ln.credit,
            exchange_rate: "1.00000000",
          })),
        }),
      });
      message.success("期初余额凭证已生成（可在「凭证与总分类账」审核过账）");
      closeEntry("opening");
      setOpeningDraft({});
      refresh();
    } catch (e) {
      message.error(e instanceof Error ? e.message : "期初余额保存失败");
    } finally {
      setOpeningBusy(false);
    }
  };

  return (
    <Space direction="vertical" size="middle" style={{ display: "flex" }}>
      <Card size="small">
        <Space wrap>
          <Select
            style={{ minWidth: 220 }}
            value={entityId}
            placeholder="选择经营主体"
            options={entities.map((e) => ({ value: e.id, label: e.name }))}
            onChange={id => { setEntityId(id); setOpeningDraft({}); }}
          />
          <Input
            type="month"
            style={{ width: 160 }}
            value={periodYm}
            onChange={(e) => { setPeriodYm(e.target.value); setOpeningDate(e.target.value + "-01"); setOpeningDraft({}); }}
          />
          {activeTab === "ledger" && (
            <Select
              showSearch
              optionFilterProp="label"
              style={{ minWidth: 260 }}
              value={accountId}
              placeholder="选择科目"
              options={accounts.map((a) => ({ value: a.id, label: `${a.code} ${a.name}` }))}
              onChange={setAccountId}
            />
          )}
          <Button
            type="primary"
            loading={loading}
            onClick={refresh}
          >
            刷新
          </Button>
          <Button disabled={loading || !!error || loadedScope !== scope} onClick={exportBook}>导出当前账表（CSV）</Button>
          <Button onClick={() => setOpeningOpen(true)} disabled={!entityId || !periodYm || !activeAccounts.length}>
            录入期初余额
          </Button>
          <Button
            disabled={!entityId || !periodYm}
            onClick={() => void previewSmart()}
          >
            智能生成凭证
          </Button>
          <Button
            disabled={!entityId || !periodYm}
            onClick={async () => {
              if (!entityId || !periodYm) return;
              setPnlBusy(true);
              setPnlOpen(true);
              setPnlPlan(null);
              try {
                const qs = new URLSearchParams({ entity_id: String(entityId), period_ym: periodYm });
                setPnlPlan(await apiFetch(`/api/v1/ledger/books/close-pnl/preview?${qs}`));
              } catch (e) {
                message.error(e instanceof Error ? e.message : "结转损益预览失败");
                setPnlOpen(false);
              } finally {
                setPnlBusy(false);
              }
            }}
          >
            期末结转损益
          </Button>
          <Button
            disabled={!entityId || !periodYm}
            onClick={() => {
              if (!entityId || !periodYm) return;
              const qs = new URLSearchParams({ entity_id: String(entityId), period_ym: periodYm });
              window.open(`/api/v1/ledger/books/export-vouchers?${qs}`, "_blank", "noopener");
            }}
          >
            导出本期凭证（CSV）
          </Button>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} />}

      <Spin spinning={!error && (loading || !entityId)} tip="正在加载账表…">
      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {key:"trial",label:"科目发生额试算表",children:<TrialBalancePage />},
          {
            key: "balance",
            label: "完整科目余额表（期初/本期/累计/期末）",
            children: (
              <Card size="small">
                {balanceData && (
                  <Space wrap style={{ marginBottom: 12 }}>
                    <Tag color={balanceData.totals.opening_balanced ? "success" : "error"}>
                      期初：借 {balanceData.totals.opening_debit} / 贷 {balanceData.totals.opening_credit}
                    </Tag>
                    <Tag color={balanceData.totals.period_balanced ? "success" : "error"}>
                      本期：借 {balanceData.totals.period_debit} / 贷 {balanceData.totals.period_credit}
                    </Tag>
                    <Tag color={balanceData.totals.ytd_balanced ? "success" : "error"}>
                      累计：借 {balanceData.totals.ytd_debit} / 贷 {balanceData.totals.ytd_credit}
                    </Tag>
                    <Tag color={balanceData.totals.ending_balanced ? "success" : "error"}>
                      期末：借 {balanceData.totals.ending_debit} / 贷 {balanceData.totals.ending_credit}
                    </Tag>
                  </Space>
                )}
                <Table<BalanceRow>
                  size="small"
                  bordered
                  rowKey="account_id"
                  loading={loading}
                  dataSource={balanceData?.rows ?? []}
                  pagination={false}
                  scroll={{ x: 960 }}
                  locale={{ emptyText: "本期暂无已过账科目余额（可先在「期初余额」录入期初或过账凭证）" }}
                  columns={[
                    { title: "科目编码", dataIndex: "account_code", width: 110, fixed: "left" },
                    { title: "科目名称", dataIndex: "account_name", width: 170, fixed: "left" },
                    {
                      title: "期初余额",
                      children: [
                        { title: "借方", dataIndex: "opening_debit", align: "right", width: 100 },
                        { title: "贷方", dataIndex: "opening_credit", align: "right", width: 100 },
                      ],
                    },
                    {
                      title: "本期发生额",
                      children: [
                        { title: "借方", dataIndex: "period_debit", align: "right", width: 100 },
                        { title: "贷方", dataIndex: "period_credit", align: "right", width: 100 },
                      ],
                    },
                    {
                      title: "本年累计",
                      children: [
                        { title: "借方", dataIndex: "ytd_debit", align: "right", width: 100 },
                        { title: "贷方", dataIndex: "ytd_credit", align: "right", width: 100 },
                      ],
                    },
                    {
                      title: "期末余额",
                      children: [
                        { title: "借方", dataIndex: "ending_debit", align: "right", width: 100 },
                        { title: "贷方", dataIndex: "ending_credit", align: "right", width: 100 },
                      ],
                    },
                    {
                      title: "明细",
                      width: 72,
                      render: (_, r) => (
                        <Button
                          type="link"
                          size="small"
                          onClick={() => {
                            setAccountId(r.account_id);
                            setActiveTab("ledger");
                          }}
                        >
                          明细账
                        </Button>
                      ),
                    },
                  ]}
                />
              </Card>
            ),
          },
          {
            key: "ledger",
            label: "总账 / 科目明细账",
            children: (
              <Card
                size="small"
                title={
                  ledgerData
                    ? `${ledgerData.account_code} ${ledgerData.account_name} · ${ledgerData.period_ym} 明细账`
                    : "科目明细账"
                }
                extra={
                  ledgerData && (
                    <Space wrap>
                      <Tag>
                        期初：{ledgerData.opening_direction} {ledgerData.opening_balance}
                      </Tag>
                      <Tag color="blue">
                        期末：{ledgerData.ending_direction} {ledgerData.ending_balance}
                      </Tag>
                    </Space>
                  )
                }
              >
                <Table<LedgerLine>
                  size="small"
                  bordered
                  rowKey={(r) => `${r.journal_id}-${r.entry_no}-${r.debit}-${r.credit}`}
                  loading={loading}
                  dataSource={ledgerData?.lines ?? []}
                  pagination={false}
                  scroll={{ x: 760 }}
                  locale={{ emptyText: "该科目本期无已过账分录" }}
                  columns={[
                    { title: "日期", dataIndex: "entry_date", width: 110 },
                    { title: "凭证号", dataIndex: "entry_no", width: 150 },
                    { title: "摘要", dataIndex: "summary", ellipsis: true },
                    { title: "借方", dataIndex: "debit", align: "right", width: 110 },
                    { title: "贷方", dataIndex: "credit", align: "right", width: 110 },
                    { title: "方向", dataIndex: "direction", align: "center", width: 64 },
                    { title: "余额", dataIndex: "balance", align: "right", width: 120 },
                  ]}
                />
              </Card>
            ),
          },
          {
            key: "statements",
            label: "资产负债表与利润表",
            children: sourceView ? originalView : fsData ? (
              <Space direction="vertical" size="middle" style={{ display: "flex" }}>
                <Card
                  size="small"
                  title={`资产负债表 · ${fsData.period_ym}`}
                  extra={
                    <Tag color={fsData.balance_sheet.balanced ? "success" : "error"}>
                      资产 {fsData.balance_sheet.assets_ending_total} / 负债及权益{" "}
                      {fsData.balance_sheet.liab_equity_ending_total} ·{" "}
                      {fsData.balance_sheet.balanced ? "平衡" : "不平衡"}
                    </Tag>
                  }
                >
                  <Space direction="vertical" size="small" style={{ display: "flex" }}>
                    <Table<BsItem>
                      size="small"
                      bordered
                      rowKey="account_code"
                      pagination={false}
                      title={() => <strong>资产</strong>}
                      dataSource={fsData.balance_sheet.assets}
                      locale={{ emptyText: "暂无资产科目余额" }}
                      columns={[
                        { title: "编码", dataIndex: "account_code", width: 110 },
                        { title: "项目", dataIndex: "account_name" },
                        { title: "期初余额", dataIndex: "opening", align: "right", width: 120 },
                        { title: "期末余额", dataIndex: "ending", align: "right", width: 120 },
                      ]}
                    />
                    <Table<BsItem>
                      size="small"
                      bordered
                      rowKey="account_code"
                      pagination={false}
                      title={() => <strong>负债</strong>}
                      dataSource={fsData.balance_sheet.liabilities}
                      locale={{ emptyText: "暂无负债科目余额" }}
                      columns={[
                        { title: "编码", dataIndex: "account_code", width: 110 },
                        { title: "项目", dataIndex: "account_name" },
                        { title: "期初余额", dataIndex: "opening", align: "right", width: 120 },
                        { title: "期末余额", dataIndex: "ending", align: "right", width: 120 },
                      ]}
                    />
                    <Table<BsItem>
                      size="small"
                      bordered
                      rowKey="account_code"
                      pagination={false}
                      title={() => <strong>所有者权益（含未结转本年净利润）</strong>}
                      dataSource={fsData.balance_sheet.equity}
                      locale={{ emptyText: "暂无权益科目余额" }}
                      columns={[
                        { title: "编码", dataIndex: "account_code", width: 110 },
                        { title: "项目", dataIndex: "account_name" },
                        { title: "期初余额", dataIndex: "opening", align: "right", width: 120 },
                        { title: "期末余额", dataIndex: "ending", align: "right", width: 120 },
                      ]}
                    />
                  </Space>
                </Card>

                <Card
                  size="small"
                  title={`利润表 · ${fsData.period_ym}`}
                  extra={
                    <Tag color="blue">
                      本期净利润：{fsData.income_statement.net_profit_period} · 本年累计净利润：
                      {fsData.income_statement.net_profit_ytd}
                    </Tag>
                  }
                >
                  <Table<IsItem>
                    size="small"
                    bordered
                    rowKey="account_code"
                    pagination={false}
                    dataSource={[
                      ...fsData.income_statement.revenues,
                      ...fsData.income_statement.expenses,
                    ]}
                    locale={{ emptyText: "本期暂无收入或费用科目发生额" }}
                    columns={[
                      { title: "编码", dataIndex: "account_code", width: 110 },
                      { title: "项目", dataIndex: "account_name" },
                      { title: "本期金额", dataIndex: "period", align: "right", width: 130 },
                      { title: "本年累计", dataIndex: "ytd", align: "right", width: 130 },
                    ]}
                  />
                </Card>
              </Space>
            ) : (
              <div style={{ minHeight: 180 }} />
            ),
          },
          {
            key: "cashflow",
            label: "现金流量表",
            children: sourceView ? originalView : cfData ? (
              <Card
                size="small"
                title={`现金流量表（直接法）· ${periodYm}`}
                extra={
                  <Space wrap>
                    <Tag>期初 {cfData.opening_cash}</Tag>
                    <Tag color="green">流入 {cfData.period_inflow}</Tag>
                    <Tag color="red">流出 {cfData.period_outflow}</Tag>
                    <Tag color="blue">期末 {cfData.ending_cash}</Tag>
                  </Space>
                }
              >
                <Table
                  size="small"
                  bordered
                  rowKey={(r) => `${r.journal_id}-${r.entry_date}-${r.amount}`}
                  dataSource={cfData.lines}
                  pagination={false}
                  locale={{ emptyText: "本期暂无现金/银行科目流水凭证" }}
                  columns={[
                    { title: "日期", dataIndex: "entry_date", width: 110 },
                    { title: "活动分类", dataIndex: "bucket", width: 100 },
                    { title: "摘要", dataIndex: "summary", ellipsis: true },
                    { title: "现金净额", dataIndex: "amount", align: "right", width: 120 },
                  ]}
                />
              </Card>
            ) : (
              <div style={{ minHeight: 180 }} />
            ),
          },
        ]}
      />

      </Spin>
      <Modal
        title={`录入期初余额 · ${entityName} · ${periodYm}`}
        open={openingOpen}
        width={760}
        onCancel={() => !openingBusy && closeEntry("opening")}
        footer={
          <Space>
            <Button onClick={() => closeEntry("opening")} disabled={openingBusy}>
              取消
            </Button>
            <Button
              type="primary"
              loading={openingBusy}
              disabled={!openingBalanced || openingBusy || !openingDate.startsWith(periodYm + "-")}
              onClick={() => void submitOpeningBalance()}
            >
              生成期初凭证草稿
            </Button>
          </Space>
        }
      >
        <Space direction="vertical" size="small" style={{ display: "flex" }}>
          <Alert
            type="info"
            showIcon
            message="按复式记账规则保存为 source_type = opening_balance 的期初凭证草稿；借贷试算平衡后方可提交，审核过账后自动计入完整科目余额表期初栏。"
          />
          <Space wrap>
            <label>
              期初日期：
              <Input
                type="date"
                style={{ width: 160, marginLeft: 8 }}
                min={periodYm + "-01"} max={periodYm + "-" + new Date(Number(periodYm.slice(0,4)), Number(periodYm.slice(5)), 0).getDate()} value={openingDate}
                onChange={(e) => setOpeningDate(e.target.value)}
              />
            </label>
            <Tag color={openingBalanced ? "success" : "warning"}>
              借方合计 {debit} / 贷方合计 {credit} ·{" "}
              {openingBalanced ? "借贷平衡" : "待平衡"}
            </Tag>
          </Space>
          {problem && <Alert type="error" showIcon message={problem} />}
          <Table<AccountOption>
            size="small"
            bordered
            rowKey="id"
            dataSource={activeAccounts}
            pagination={{ pageSize: 10, size: "small" }}
            scroll={{ y: 320 }}
            columns={[
              { title: "科目编码", dataIndex: "code", width: 110 },
              { title: "科目名称", dataIndex: "name", width: 180 },
              {
                title: "期初借方",
                width: 140,
                render: (_, a) => (
                  <Input
                    size="small"
                    inputMode="decimal"
                    placeholder="0.00"
                    value={openingDraft[a.id]?.debit ?? ""}
                    onChange={(e) =>
                      setOpeningDraft((prev) => ({
                        ...prev,
                        [a.id]: { debit: e.target.value, credit: prev[a.id]?.credit ?? "" },
                      }))
                    }
                  />
                ),
              },
              {
                title: "期初贷方",
                width: 140,
                render: (_, a) => (
                  <Input
                    size="small"
                    inputMode="decimal"
                    placeholder="0.00"
                    value={openingDraft[a.id]?.credit ?? ""}
                    onChange={(e) =>
                      setOpeningDraft((prev) => ({
                        ...prev,
                        [a.id]: { debit: prev[a.id]?.debit ?? "", credit: e.target.value },
                      }))
                    }
                  />
                ),
              },
            ]}
          />
        </Space>
      </Modal>

      <Modal
        title={`期末结转损益预览 · ${periodYm}`}
        open={pnlOpen}
        width={760}
        onCancel={() => !pnlBusy && setPnlOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setPnlOpen(false)} disabled={pnlBusy}>
              取消
            </Button>
            <Button
              type="primary"
              loading={pnlBusy}
              disabled={!pnlPlan?.can_close || pnlBusy}
              onClick={async () => {
                if (!entityId || !periodYm) return;
                setPnlBusy(true);
                try {
                  const qs = new URLSearchParams({ entity_id: String(entityId), period_ym: periodYm });
                  const res = await apiFetch<{ entry_no: string; net_profit: string }>(
                    `/api/v1/ledger/books/close-pnl?${qs}`,
                    { method: "POST" },
                  );
                  message.success(`已生成结转损益凭证草稿 ${res.entry_no}（净利润 ${res.net_profit}）`);
                  setPnlOpen(false);
                  refresh();
                } catch (e) {
                  message.error(e instanceof Error ? e.message : "生成结转损益凭证失败");
                } finally {
                  setPnlBusy(false);
                }
              }}
            >
              生成结转损益凭证草稿
            </Button>
          </Space>
        }
      >
        {pnlPlan ? (
          <Space direction="vertical" size="small" style={{ display: "flex" }}>
            <Space wrap>
              <Tag color="green">本期收入 {pnlPlan.revenue_total}</Tag>
              <Tag color="red">本期成本费用 {pnlPlan.expense_total}</Tag>
              <Tag color="blue">结转本年利润 {pnlPlan.net_profit}</Tag>
            </Space>
            {pnlPlan.blocker && <Alert type="warning" showIcon message={pnlPlan.blocker} />}
            <Table
              size="small"
              bordered
              rowKey={(r) => `${r.account_code}-${r.debit}-${r.credit}`}
              dataSource={pnlPlan.lines}
              pagination={false}
              columns={[
                { title: "科目编码", dataIndex: "account_code", width: 110 },
                { title: "科目名称", dataIndex: "account_name", width: 160 },
                { title: "摘要", dataIndex: "memo", ellipsis: true },
                { title: "借方", dataIndex: "debit", align: "right", width: 110 },
                { title: "贷方", dataIndex: "credit", align: "right", width: 110 },
              ]}
            />
          </Space>
        ) : (
          <Alert type="info" showIcon message="正在计算本期损益结转分录…" />
        )}
      </Modal>

      <Modal
        title={`智能生成月度凭证草稿 · ${periodYm}`}
        open={smartOpen}
        width={760}
        onCancel={() => !smartBusy && closeEntry("smart")}
        footer={
          <Space>
            <Button onClick={() => closeEntry("smart")} disabled={smartBusy}>
              取消
            </Button>
            <Button
              type="primary"
              loading={smartBusy}
              disabled={!smartPlan?.candidates.some((c) => c.can_generate) || smartBusy}
              onClick={async () => {
                if (!entityId || !periodYm) return;
                setSmartBusy(true);
                try {
                  const qs = new URLSearchParams({ entity_id: String(entityId), period_ym: periodYm, kind: "all" });
                  const res = await apiFetch<{ created: { entry_no: string }[]; skipped: unknown[] }>(
                    `/api/v1/ledger/smart-vouchers/generate?${qs}`,
                    { method: "POST" },
                  );
                  message.success(`已生成 ${res.created.length} 张凭证草稿（请前往「凭证与总分类账」复核过账）`);
                  closeEntry("smart");
                  refresh();
                } catch (e) {
                  message.error(e instanceof Error ? e.message : "智能生成凭证失败");
                } finally {
                  setSmartBusy(false);
                }
              }}
            >
              一键生成凭证草稿
            </Button>
          </Space>
        }
      >
        {smartPlan ? (
          <Space direction="vertical" size="small" style={{ display: "flex" }}>
            <Alert
              type="info"
              showIcon
              message="仅生成「待审核草稿凭证」，不会自动过账；同一期间同类型凭证具备幂等防重保护。"
            />
            <Table
              size="small"
              bordered
              rowKey="kind"
              dataSource={smartPlan.candidates}
              pagination={false}
              columns={[
                { title: "凭证名称", dataIndex: "title" },
                { title: "来源单据数", dataIndex: "source_count", width: 100, align: "right" },
                { title: "汇总金额", dataIndex: "amount", width: 120, align: "right" },
                {
                  title: "状态",
                  width: 220,
                  render: (_, r) =>
                    r.can_generate ? (
                      <Tag color="success">可生成草稿</Tag>
                    ) : (
                      <Tag color="default">{r.blocker || "跳过"}</Tag>
                    ),
                },
              ]}
            />
          </Space>
        ) : (
          <Alert type="info" showIcon message="正在扫描本期销售、采购入库与银行流水…" />
        )}
      </Modal>
    </Space>
  );
}
