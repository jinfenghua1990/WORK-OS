import { useSearchParams } from "react-router-dom";
import { PlusOutlined, ReloadOutlined, SafetyCertificateOutlined } from "@ant-design/icons";
import { Input, Modal } from "antd";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { downloadCsv } from "../../shared/utils/csv";
import { localTodayISO } from "../../shared/utils/date";
import {
  l1Api,
  type AuditLogItem,
  type BusinessLineItem,
  type CurrencyItem,
  type EntityItem,
  type Membership,
  type PartyItem,
  type ProjectScope,
  type RoleItem,
  type TaxRateItem,
  type UomItem,
  type UserProfile,
} from "../../shared/api/l1";

interface NotifyProps {
  onNotify: (msg: string) => void;
}

export function MasterDataPage({ onNotify }: NotifyProps) {
  const [params, setParams] = useSearchParams();
  const [localTab, setLocalTab] = useState<"entities" | "parties" | "lines">("entities");
  const section = params.get("section");
  const linked = params.get("from") === "yct";
  const tab = linked ? (section === "parties" || section === "lines" ? section : "entities") : localTab;
  function setTab(key: typeof localTab) {
    if (!linked) return setLocalTab(key);
    const next = new URLSearchParams(params);
    if (key === "entities") next.delete("section");
    else next.set("section", key);
    setParams(next);
  }
  const [entities, setEntities] = useState<EntityItem[]>([]);
  const [parties, setParties] = useState<PartyItem[]>([]);
  const [lines, setLines] = useState<BusinessLineItem[]>([]);
  const [loading, setLoading] = useState(false);

  const [entName, setEntName] = useState("");
  const [entTaxId, setEntTaxId] = useState("");
  const [entType, setEntType] = useState<"general" | "small_scale">("general");

  const [partyCode, setPartyCode] = useState("");
  const [partyName, setPartyName] = useState("");
  const [partyRole, setPartyRole] = useState("supplier");
  const [partyTaxId, setPartyTaxId] = useState("");
  const [entityModalOpen, setEntityModalOpen] = useState(false);
  const [partyModalOpen, setPartyModalOpen] = useState(false);
  const [bindTarget, setBindTarget] = useState<PartyItem | null>(null);
  const [bindUsername, setBindUsername] = useState("");
  const [bindBusy, setBindBusy] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [e, p, b] = await Promise.all([l1Api.entities(), l1Api.parties(), l1Api.businessLines()]);
      setEntities(e);
      setParties(p);
      setLines(b);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载主数据失败");
    } finally {
      setLoading(false);
    }
  }, [onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const [submitting, setSubmitting] = useState(false);

  const handleCreateEntity = async (ev: FormEvent) => {
    ev.preventDefault();
    if (submitting) return;
    const normalizedTaxId = entTaxId.replace(/[^A-Za-z0-9]/g, "").toUpperCase();
    if (normalizedTaxId.length < 2 || normalizedTaxId.length > 32) {
      onNotify("请输入有效的纳税人识别号（2-32位）");
      return;
    }
    setSubmitting(true);
    try {
      await l1Api.createEntity({
        code: normalizedTaxId,
        name: entName,
        tax_id: normalizedTaxId,
        taxpayer_type: entType,
        base_currency: "CNY",
      });
      setEntName("");
      setEntTaxId("");
      setEntityModalOpen(false);
      onNotify("已新建经营主体并写入只追加审计日志");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建主体失败");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCreateParty = async (ev: FormEvent) => {
    ev.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    try {
      await l1Api.createParty({
        code: partyCode,
        name: partyName,
        party_roles: [partyRole],
        tax_id: partyTaxId || undefined,
        default_currency: "CNY",
      });
      setPartyCode("");
      setPartyName("");
      setPartyTaxId("");
      setPartyModalOpen(false);
      onNotify("已新建往来客商（税号自动归一化）并写入审计日志");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "创建往来单位失败");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">客商与主体主数据</h1>
          </div>
        </div>
        <div className="wos-header-actions">
          <button className="btn" onClick={() => void loadAll()} disabled={loading}>
            <ReloadOutlined /> 刷新数据
          </button>
          {tab === "entities" && (
            <button className="btn btn-primary" onClick={() => setEntityModalOpen(true)}>
              <PlusOutlined /> 新增主体
            </button>
          )}
          {tab === "parties" && (
            <button className="btn btn-primary" onClick={() => setPartyModalOpen(true)}>
              <PlusOutlined /> 新增客商
            </button>
          )}
        </div>
      </div>

      <div className="kpi-grid-3">
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>经营主体 (entities)</span>
            <span className="pill pill-info">实时</span>
          </div>
          <div className="kpi-value">{entities.length}</div>
          <div className="kpi-foot">干净空库起步，按实际纳税主体建档</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>往来客商 (parties)</span>
            <span className="pill pill-info">实时</span>
          </div>
          <div className="kpi-value">{parties.length}</div>
          <div className="kpi-foot">税号自动归一化去空格与符号</div>
        </div>
        <div className="card kpi-card">
          <div className="kpi-top">
            <span>启用业务线 (business_lines)</span>
            <span className="pill pill-success">已初始化</span>
          </div>
          <div className="kpi-value">{lines.length}</div>
          <div className="kpi-foot">咖啡 / 会务 / 自行车 / 公共分摊</div>
        </div>
      </div>

      <div className="card">
        <div className="wos-toolbar">
          <div className="segmented-group">
            <button className={`segmented-btn ${tab === "entities" ? "active" : ""}`} onClick={() => setTab("entities")}>
              经营主体 <span className="segmented-count">{entities.length}</span>
            </button>
            <button className={`segmented-btn ${tab === "parties" ? "active" : ""}`} onClick={() => setTab("parties")}>
              往来客商 <span className="segmented-count">{parties.length}</span>
            </button>
            <button className={`segmented-btn ${tab === "lines" ? "active" : ""}`} onClick={() => setTab("lines")}>
              业务线 <span className="segmented-count">{lines.length}</span>
            </button>
          </div>
        </div>

        {tab === "entities" && (
          <div style={{ padding: 16 }}>
            <div className="wos-table-wrap">
              <table className="wos-table">
                <thead>
                  <tr>
                    <th>税号</th>
                    <th>经营主体名称</th>
                    <th>纳税类型</th>
                    <th>本位币</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {entities.length === 0 ? (
                    <tr>
                      <td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>
                        当前为空库，请点击右上角「新增主体」添加您的真实法人主体（如：浙江柴本网络科技有限公司）
                      </td>
                    </tr>
                  ) : (
                    entities.map((e) => (
                      <tr key={e.id}>
                        <td className="mono cell-primary">{e.tax_id || e.code}</td>
                        <td className="cell-primary">{e.name}</td>
                        <td>{e.taxpayer_type === "general" ? "一般纳税人" : "小规模纳税人"}</td>
                        <td className="mono">{e.base_currency}</td>
                        <td>
                          <span className="pill pill-success">启用</span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "parties" && (
          <div style={{ padding: 16 }}>
            <div className="wos-table-wrap">
              <table className="wos-table">
                <thead>
                  <tr>
                    <th>编码</th>
                    <th>客商名称</th>
                    <th>角色标记</th>
                    <th>归一化税号</th>
                    <th>默认币种</th>
                  </tr>
                </thead>
                <tbody>
                  {parties.length === 0 ? (
                    <tr>
                      <td colSpan={5} style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>
                        暂无往来客商记录，可在上方新增供应商、客户、平台或员工档案
                      </td>
                    </tr>
                  ) : (
                    parties.map((p) => (
                      <tr key={p.id}>
                        <td className="mono cell-primary">{p.code}</td>
                        <td className="cell-primary">{p.name}</td>
                        <td>{p.party_roles.join(", ")}
                          {p.party_roles.includes("employee") && (p.employee_user_id ? ` · 账号 #${p.employee_user_id}` :
                            <button type="button" className="btn" onClick={() => {
                              setBindTarget(p);
                              setBindUsername("");
                            }}>绑定账号</button>)}</td>
                        <td className="mono">{p.normalized_tax_id || "—"}</td>
                        <td className="mono">{p.default_currency}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {tab === "lines" && (
          <div className="wos-table-wrap">
            <table className="wos-table">
              <thead>
                <tr>
                  <th>业务线编码</th>
                  <th>业务线名称</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {lines.map((l) => (
                  <tr key={l.id}>
                    <td className="mono cell-primary">{l.code}</td>
                    <td className="cell-primary">{l.name}</td>
                    <td>
                      <span className="pill pill-success">启用</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <Modal open={entityModalOpen} title="新增经营主体" footer={null} onCancel={() => setEntityModalOpen(false)} width={520}>
        <form
          onSubmit={handleCreateEntity}
          style={{ display: "grid", gap: 10, marginTop: 8 }}
        >
          <input className="wos-input" placeholder="主体名称 (如 浙江柴本网络科技)" value={entName} onChange={(e) => setEntName(e.target.value)} required />
          <input className="wos-input" placeholder="纳税人识别号 / 统一社会信用代码（作为唯一标识）" value={entTaxId} onChange={(e) => setEntTaxId(e.target.value)} required />
          <select className="wos-input" value={entType} onChange={(e) => setEntType(e.target.value as "general" | "small_scale")}>
            <option value="general">一般纳税人 (13%)</option>
            <option value="small_scale">小规模纳税人</option>
          </select>
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setEntityModalOpen(false)}>取消</button>
            <button className="btn btn-primary" type="submit"><PlusOutlined /> 确认新增</button>
          </div>
        </form>
      </Modal>

      <Modal open={partyModalOpen} title="新增往来客商" footer={null} onCancel={() => setPartyModalOpen(false)} width={520}>
        <form onSubmit={handleCreateParty} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <input className="wos-input" placeholder="客商编码 (如 SUP001)" value={partyCode} onChange={(e) => setPartyCode(e.target.value)} required />
          <input className="wos-input" placeholder="客商全称" value={partyName} onChange={(e) => setPartyName(e.target.value)} required />
          <select className="wos-input" value={partyRole} onChange={(e) => setPartyRole(e.target.value)}>
            <option value="supplier">供应商</option>
            <option value="customer">客户</option>
            <option value="platform">电商平台</option>
            <option value="employee">员工</option>
          </select>
          <input className="wos-input" placeholder="税号（自动归一化）" value={partyTaxId} onChange={(e) => setPartyTaxId(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setPartyModalOpen(false)}>取消</button>
            <button className="btn btn-primary" type="submit"><PlusOutlined /> 确认新增</button>
          </div>
        </form>
      </Modal>
      <Modal
        open={bindTarget !== null}
        title={bindTarget ? `绑定员工账号 · ${bindTarget.name}` : "绑定员工账号"}
        okText="确认绑定"
        cancelText="取消"
        confirmLoading={bindBusy}
        okButtonProps={{ disabled: !bindUsername.trim() }}
        onCancel={() => { if (!bindBusy) setBindTarget(null); }}
        onOk={async () => {
          if (!bindTarget || !bindUsername.trim()) return;
          setBindBusy(true);
          try {
            await l1Api.bindEmployee(bindTarget.id, bindUsername.trim());
            onNotify(`已将员工 ${bindTarget.name} 绑定至 ${bindUsername.trim()}`);
            setBindTarget(null);
            setBindUsername("");
            await loadAll();
          } catch (e) {
            onNotify(e instanceof Error ? e.message : "绑定失败");
          } finally {
            setBindBusy(false);
          }
        }}
      >
        <p style={{ marginBottom: 8 }}>请输入该员工对应的系统登录名，绑定后将用于个人垫付报销与权限归属核对：</p>
        <Input
          placeholder="例如：linyue"
          value={bindUsername}
          onChange={(e) => setBindUsername(e.target.value)}
          disabled={bindBusy}
          autoFocus
        />
      </Modal>
    </div>
  );
}

export function DictionariesPage({ onNotify }: NotifyProps) {
  const [params] = useSearchParams();
  const section = params.get("section");
  useEffect(() => {
    if (section === "currency" || section === "uom") {
      document.getElementById("dictionary-" + section)?.scrollIntoView({block:"nearest"});
    }
  }, [section]);
  const [currencies, setCurrencies] = useState<CurrencyItem[]>([]);
  const [uoms, setUoms] = useState<UomItem[]>([]);
  const [taxRates, setTaxRates] = useState<TaxRateItem[]>([]);

  const [taxCode, setTaxCode] = useState("");
  const [taxName, setTaxName] = useState("");
  const [taxRateVal, setTaxRateVal] = useState("0.01");
  const [taxBasis, setTaxBasis] = useState("财税政策依据");
  const [taxModalOpen, setTaxModalOpen] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [c, u, t] = await Promise.all([l1Api.currencies(), l1Api.uoms(), l1Api.taxRates()]);
      setCurrencies(c);
      setUoms(u);
      setTaxRates(t);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载字典失败");
    }
  }, [onNotify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const [taxSubmitting, setTaxSubmitting] = useState(false);

  const handleAddTax = async (ev: FormEvent) => {
    ev.preventDefault();
    if (taxSubmitting) return;
    setTaxSubmitting(true);
    try {
      await l1Api.createTaxRate({
        code: taxCode,
        name: taxName,
        rate: taxRateVal,
        tax_basis: taxBasis,
        effective_from: "2026-01-01",
      });
      setTaxCode("");
      setTaxName("");
      setTaxModalOpen(false);
      onNotify("已新增高精度税率字典（NUMERIC(10,6)）");
      await loadAll();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "新增税率失败");
    } finally {
      setTaxSubmitting(false);
    }
  };

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">币种、单位与税率</h1>
          </div>
        </div>
      </div>

      <div className="cockpit-grid">
        <div className="card">
          <div className="section-card-head">
            <div id="dictionary-currency" className="section-card-title">币种与辅币精度 (currencies)</div>
          </div>
          <div className="wos-table-wrap">
            <table className="wos-table">
              <thead>
                <tr>
                  <th>ISO 代码</th>
                  <th>名称 / 符号</th>
                  <th className="align-right">minor_unit</th>
                </tr>
              </thead>
              <tbody>
                {currencies.map((c) => (
                  <tr key={c.code}>
                    <td className="mono cell-primary">{c.code}</td>
                    <td>
                      {c.name} ({c.symbol})
                    </td>
                    <td className="align-right mono">{c.minor_unit} 位小数</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="section-card-head">
            <div id="dictionary-uom" className="section-card-title">计量单位小数位 (uoms)</div>
          </div>
          <div className="wos-table-wrap">
            <table className="wos-table">
              <thead>
                <tr>
                  <th>编码</th>
                  <th>单位名称</th>
                  <th className="align-right">decimal_places</th>
                </tr>
              </thead>
              <tbody>
                {uoms.map((u) => (
                  <tr key={u.code}>
                    <td className="mono cell-primary">{u.code}</td>
                    <td>
                      {u.name}（{u.category}）
                    </td>
                    <td className="align-right mono">{u.decimal_places} 位</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div className="card">
        <div className="section-card-head">
          <div className="section-card-title">增值税与税率字典 (tax_rates · NUMERIC(10,6))</div>
          <button className="btn btn-primary" onClick={() => setTaxModalOpen(true)}>
            <PlusOutlined /> 新增税率
          </button>
        </div>
        <div style={{ padding: 16 }}>
          <div className="wos-table-wrap">
            <table className="wos-table">
              <thead>
                <tr>
                  <th>税率代码</th>
                  <th>名称</th>
                  <th className="align-right">库内小数 (6位)</th>
                  <th>生效日期</th>
                  <th>税务依据</th>
                </tr>
              </thead>
              <tbody>
                {taxRates.map((t) => (
                  <tr key={t.id}>
                    <td className="mono cell-primary">{t.code}</td>
                    <td className="cell-primary">{t.name}</td>
                    <td className="align-right mono">{t.rate}</td>
                    <td className="mono">{t.effective_from}</td>
                    <td>{t.tax_basis}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <Modal open={taxModalOpen} title="新增税率字典" footer={null} onCancel={() => setTaxModalOpen(false)} width={520}>
        <form onSubmit={handleAddTax} style={{ display: "grid", gap: 10, marginTop: 8 }}>
          <input className="wos-input" placeholder="税率代码 (如 VAT_1)" value={taxCode} onChange={(e) => setTaxCode(e.target.value)} required />
          <input className="wos-input" placeholder="税率名称" value={taxName} onChange={(e) => setTaxName(e.target.value)} required />
          <input className="wos-input mono" placeholder="小数如 0.01" value={taxRateVal} onChange={(e) => setTaxRateVal(e.target.value)} required />
          <input className="wos-input" placeholder="税务依据" value={taxBasis} onChange={(e) => setTaxBasis(e.target.value)} />
          <div style={{ display: "flex", justifyContent: "flex-end", gap: 8, marginTop: 6 }}>
            <button type="button" className="btn" onClick={() => setTaxModalOpen(false)}>取消</button>
            <button className="btn btn-primary" type="submit"><PlusOutlined /> 确认新增</button>
          </div>
        </form>
      </Modal>
    </div>
  );
}

export function AuditLogPage({ onNotify }: NotifyProps) {
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [logSearch, setLogSearch] = useState("");
  const reload = useCallback(async () => {
    try {
      setLogs(await l1Api.auditLogs(120));
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载审计日志失败");
    }
  }, [onNotify]);

  useEffect(() => { void reload(); }, [reload]);

  const filteredLogs = useMemo(() => {
    const q = logSearch.trim().toLowerCase();
    if (!q) return logs;
    return logs.filter((l) =>
      `${l.id} ${l.actor_username} ${l.action} ${l.resource_type} ${l.resource_id} ${JSON.stringify(l.after_snapshot || {})}`
        .toLowerCase()
        .includes(q),
    );
  }, [logs, logSearch]);

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">操作审计日志</h1>
            <span className="pill pill-info">{filteredLogs.length} / {logs.length} 条</span>
          </div>
        </div>
        <div className="wos-header-actions">
          <input
            className="wos-input"
            style={{ width: 200 }}
            placeholder="搜索操作人 / 动作 / 资源"
            value={logSearch}
            onChange={(e) => setLogSearch(e.target.value)}
          />
          <button
            className="btn btn-export"
            disabled={filteredLogs.length === 0}
            onClick={() => {
              downloadCsv(
                `审计日志-${localTodayISO()}.csv`,
                ["ID", "时间", "操作人", "动作", "资源类型", "资源ID", "变更快照"],
                filteredLogs.map((l) => [
                  l.id,
                  new Date(l.created_at).toLocaleString("zh-CN", { hour12: false }),
                  l.actor_username,
                  l.action,
                  l.resource_type,
                  l.resource_id,
                  JSON.stringify(l.after_snapshot || {}),
                ]),
              );
              onNotify(`已导出 ${filteredLogs.length} 条审计日志 CSV`);
            }}
          >
            导出 CSV ({filteredLogs.length})
          </button>
          <button className="btn" onClick={() => void reload()}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      <div className="card">
        <div className="wos-table-wrap">
          <table className="wos-table">
            <thead>
              <tr>
                <th>ID / 时间</th>
                <th>操作人</th>
                <th>动作</th>
                <th>目标资源</th>
                <th>变更快照</th>
              </tr>
            </thead>
            <tbody>
              {filteredLogs.map((log) => (
                <tr key={log.id}>
                  <td className="mono">
                    #{log.id} · {new Date(log.created_at).toLocaleString("zh-CN")}
                  </td>
                  <td className="cell-primary">{log.actor_username}</td>
                  <td>
                    <span className="pill pill-info mono">{log.action}</span>
                  </td>
                  <td className="mono">
                    {log.resource_type}#{log.resource_id}
                  </td>
                  <td className="mono" style={{ maxWidth: 460, wordBreak: "break-all", color: "var(--text-muted)" }}>
                    {JSON.stringify(log.after_snapshot || {})}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

type UserDraft = {
  username: string;
  display_name: string;
  email: string;
  phone: string;
  is_active: boolean;
  roles: string[];
};

export function RbacUsersPage({ onNotify }: NotifyProps) {
  const [creating, setCreating] = useState(false);
  const [newUser, setNewUser] = useState({username:"", display_name:"", email:"", phone:"", password:"", role:""});
  const [users, setUsers] = useState<UserProfile[]>([]);
  const [roles, setRoles] = useState<RoleItem[]>([]);
  const [memberships, setMemberships] = useState<Membership[]>([]);
  const [scopes, setScopes] = useState<ProjectScope[]>([]);
  const [scopeFor, setScopeFor] = useState<UserProfile | null>(null);
  const [scopeKey, setScopeKey] = useState<string>("");
  const [scopeMode, setScopeMode] = useState("read");
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState<UserDraft | null>(null);
  const [passwordFor, setPasswordFor] = useState<number | null>(null);
  const [deleteFor, setDeleteFor] = useState<number | null>(null);
  const [newPassword, setNewPassword] = useState("");
  const [passwordReason, setPasswordReason] = useState("");
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    try {
      const [u, r, m, s] = await Promise.all([
        l1Api.users(), l1Api.roles(),
        l1Api.memberships().catch(() => [] as Membership[]),
        l1Api.projectScopes().catch(() => [] as ProjectScope[]),
      ]);
      setUsers(u);
      setRoles(r);
      setMemberships(m);
      setScopes(s);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "加载账号与角色失败");
    }
  }, [onNotify]);

  useEffect(() => { void reload(); }, [reload]);

  const roleName = (code: string) => roles.find((r) => r.code === code)?.name ?? code;
  const scopeLabel = (m: Membership) => {
    const s = scopes.find((x) => x.entity_id === m.entity_id && x.business_line_id === m.business_line_id);
    return s ? `${s.entity_name} / ${s.business_line_name}` : `${m.entity_id} / ${m.business_line_id}`;
  };

  function beginScope(u: UserProfile) {
    setScopeFor(u);
    const first = memberships.find((m) => m.user_id === u.id);
    setScopeKey(first ? `${first.entity_id}:${first.business_line_id}` : "");
    setScopeMode("read");
  }

  async function createUser() {
    if (newUser.username.trim().length < 2 || !newUser.display_name.trim() || newUser.password.length < 8 || !newUser.role) {
      onNotify("请填写用户名、姓名、至少 8 位密码并选择角色"); return;
    }
    setBusy(true);
    try {
      const user = await l1Api.createUser({username:newUser.username.trim(), display_name:newUser.display_name.trim(), email:newUser.email.trim()||undefined, phone:newUser.phone.trim()||undefined, password:newUser.password, roles:[newUser.role]});
      setNewUser({username:"",display_name:"",email:"",phone:"",password:"",role:""});
      setCreating(false);
      onNotify(`账号 ${user.username} 已创建，请为其配置业务权限`);
      await reload();
    } catch (err) { onNotify(err instanceof Error ? err.message : "创建账号失败"); }
    finally { setBusy(false); }
  }

  async function saveScope() {
    if (!scopeFor || !scopeKey) return;
    const s = scopes.find((x) => `${x.entity_id}:${x.business_line_id}` === scopeKey);
    if (!s) return;
    setBusy(true);
    try {
      await l1Api.setMembership({ user_id: scopeFor.id, entity_id: s.entity_id, business_line_id: s.business_line_id, can_classify: scopeMode === "write", enabled: true });
      onNotify(`已为 ${scopeFor.username} 配置项目权限`);
      await reload();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存项目权限失败");
    } finally {
      setBusy(false);
    }
  }

  async function revokeScope(m: Membership) {
    setBusy(true);
    try {
      await l1Api.setMembership({ ...m, enabled: false });
      onNotify("项目权限已撤销");
      await reload();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "撤销项目权限失败");
    } finally {
      setBusy(false);
    }
  }

  function beginEdit(u: UserProfile) {
    setEditing(u.id);
    setDraft({ username: u.username, display_name: u.display_name, email: u.email ?? "", phone: u.phone ?? "", is_active: u.is_active, roles: [...u.roles] });
  }

  async function saveEdit(u: UserProfile) {
    if (!draft || !draft.username.trim() || !draft.display_name.trim() || !draft.roles.length) return;
    setBusy(true);
    try {
      await l1Api.updateUser(u.id, {
        username: draft.username.trim(),
        display_name: draft.display_name.trim(),
        email: draft.email.trim() || null,
        phone: draft.phone.trim() || null,
        is_active: draft.is_active,
        roles: draft.roles,
      });
      onNotify(`账号 ${u.username} 已更新`);
      setEditing(null);
      setDraft(null);
      await reload();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "保存账号失败");
    } finally {
      setBusy(false);
    }
  }

  async function removeUser(u: UserProfile) {
    setBusy(true);
    try {
      await l1Api.deleteUser(u.id);
      onNotify(`账号 ${u.username} 已删除`);
      setDeleteFor(null);
      await reload();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "删除账号失败");
    } finally {
      setBusy(false);
    }
  }

  async function savePassword(u: UserProfile) {
    if (newPassword.length < 8 || !passwordReason.trim()) return;
    setBusy(true);
    try {
      await l1Api.resetUserPassword(u.id, newPassword, passwordReason.trim());
      onNotify(`账号 ${u.username} 的密码已重置，其现有会话已全部失效`);
      setPasswordFor(null);
      setNewPassword("");
      setPasswordReason("");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "重置密码失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <div className="wos-page-header">
        <div>
          <div className="wos-page-title-row">
            <h1 className="wos-page-title">账户与权限</h1>
            <span className="pill pill-info">
              <SafetyCertificateOutlined /> {users.length} 账号 · {roles.length} 角色
            </span>
          </div>
        </div>
        <div><button className="btn btn-primary" onClick={() => setCreating(true)}>新增账号</button>{" "}<button className="btn" onClick={() => void reload()}>
          <ReloadOutlined /> 刷新
        </button></div>
      </div>

      {creating && <div className="card" style={{padding:16,marginBottom:16}}>
        <h3>新增账户</h3>
        <div style={{display:"flex",gap:12,flexWrap:"wrap",alignItems:"end"}}>
          <label>用户名<input className="wos-input" value={newUser.username} onChange={e=>setNewUser({...newUser,username:e.target.value})} placeholder="登录用户名" maxLength={64}/></label>
          <label>姓名<input className="wos-input" value={newUser.display_name} onChange={e=>setNewUser({...newUser,display_name:e.target.value})} placeholder="人员姓名" maxLength={64}/></label>
          <label>手机号（选填）<input className="wos-input" type="tel" value={newUser.phone} onChange={e=>setNewUser({...newUser,phone:e.target.value})} maxLength={32}/></label>
          <label>邮箱（选填）<input className="wos-input" type="email" value={newUser.email} onChange={e=>setNewUser({...newUser,email:e.target.value})} maxLength={128}/></label>
          <label>初始密码<input className="wos-input" type="password" autoComplete="new-password" value={newUser.password} onChange={e=>setNewUser({...newUser,password:e.target.value})} placeholder="至少 8 位" maxLength={128}/></label>
          <label>角色<select className="wos-input" value={newUser.role} onChange={e=>setNewUser({...newUser,role:e.target.value})}><option value="">请选择角色</option>{roles.map(r=><option key={r.code} value={r.code}>{r.name}</option>)}</select></label>
          <button className="btn btn-primary" disabled={busy} onClick={()=>void createUser()}>保存</button>
          <button className="btn" disabled={busy} onClick={()=>{setCreating(false);setNewUser({username:"",display_name:"",email:"",phone:"",password:"",role:""})}}>取消</button>
        </div>
      </div>}

      <div className="card">
        <div style={{ padding: 16 }}>
          <div className="wos-table-wrap" style={{ marginBottom: 16 }}>
            <table className="wos-table">
              <thead>
                <tr>
                  <th>用户名</th>
                  <th>姓名</th>
                  <th>手机号</th>
                  <th>邮箱</th>
                  <th>RBAC 角色</th>
                  <th>状态</th>
                  <th style={{ width: 240 }}>项目权限</th>
                  <th style={{ width: 280 }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => editing === u.id && draft ? (
                  <tr key={u.id}>
                    <td><input className="wos-input mono" style={{ width: 150 }} value={draft.username} onChange={(e) => setDraft({ ...draft, username: e.target.value })} /></td>
                    <td><input className="wos-input" style={{ width: 120 }} value={draft.display_name} onChange={(e) => setDraft({ ...draft, display_name: e.target.value })} /></td>
                    <td><input className="wos-input" type="tel" style={{ width: 145, minWidth: 0 }} value={draft.phone} onChange={(e) => setDraft({ ...draft, phone: e.target.value })} maxLength={32} /></td>
                    <td><input className="wos-input" type="email" style={{ width: 190, minWidth: 0 }} value={draft.email} onChange={(e) => setDraft({ ...draft, email: e.target.value })} /></td>
                    <td>
                      <select
                        className="wos-input"
                        style={{ width: 190 }}
                        value={draft.roles[0] ?? ""}
                        onChange={(e) => setDraft({ ...draft, roles: [e.target.value] })}
                      >
                        {roles.map((r) => <option key={r.code} value={r.code}>{r.name}</option>)}
                      </select>
                    </td>
                    <td>
                      <select
                        className="wos-input"
                        style={{ width: 90 }}
                        value={draft.is_active ? "active" : "inactive"}
                        onChange={(e) => setDraft({ ...draft, is_active: e.target.value === "active" })}
                      >
                        <option value="active">正常</option>
                        <option value="inactive">停用</option>
                      </select>
                    </td>
                    <td style={{ color: "var(--text-muted)", fontSize: 12 }}>保存后可配置</td>
                    <td>
                      <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void saveEdit(u)}>保存</button>{" "}
                      <button className="btn btn-sm" disabled={busy} onClick={() => { setEditing(null); setDraft(null); }}>取消</button>
                    </td>
                  </tr>
                ) : (
                  <tr key={u.id}>
                    <td className="mono cell-primary">{u.username}</td>
                    <td className="cell-primary">{u.display_name}</td>
                    <td style={{ color: "var(--text-secondary)" }}>{u.phone ?? "—"}</td>
                    <td style={{ color: "var(--text-secondary)" }}>{u.email ?? "—"}</td>
                    <td>
                      {u.roles.map((rc) => (
                        <span key={rc} className="pill pill-info" style={{ marginRight: 6 }} title={rc}>
                          {roleName(rc)}
                        </span>
                      ))}
                    </td>
                    <td>
                      <span className={`pill ${u.is_active ? "pill-success" : "pill-warning"}`}>{u.is_active ? "正常" : "停用"}</span>
                    </td>
                    <td>
                      {(() => {
                        const ms = memberships.filter((m) => m.user_id === u.id);
                        if (!ms.length) return <span style={{ color: "var(--text-muted)", fontSize: 12 }}>未授权</span>;
                        const brief = ms.slice(0, 2).map(scopeLabel).join("、");
                        return <span title={ms.map(scopeLabel).join("；")} style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                          {brief}{ms.length > 2 ? ` 等 ${ms.length} 项` : ""}
                          {ms.some((m) => m.can_classify) ? <span style={{ color: "#9a6700", marginLeft: 4 }}>· 可归类</span> : null}
                        </span>;
                      })()}
                    </td>
                    <td>
                      <button className="btn btn-sm" disabled={busy} onClick={() => beginScope(u)}>配置权限</button>{" "}
                      <button className="btn btn-sm" disabled={busy} onClick={() => beginEdit(u)}>编辑</button>{" "}
                      <button className="btn btn-sm" disabled={busy} onClick={() => { setPasswordFor(u.id); setNewPassword(""); setPasswordReason(""); }}>重置密码</button>{" "}
                      {deleteFor === u.id ? (
                        <>
                          <button className="btn btn-sm btn-primary" disabled={busy} onClick={() => void removeUser(u)}>确认删除</button>{" "}
                          <button className="btn btn-sm" disabled={busy} onClick={() => setDeleteFor(null)}>取消</button>
                        </>
                      ) : (
                        <button className="btn btn-sm" disabled={busy} onClick={() => setDeleteFor(u.id)}>删除</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {users.map((u) => passwordFor === u.id ? (
            <div key={u.id} className="wos-form-section" style={{ marginBottom: 16 }}>
              <div className="wos-form-section-title">为「{u.display_name}（{u.username}）」重置密码</div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                <input className="wos-input" type="password" style={{ width: 220 }} placeholder="新密码（至少 8 位）" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} />
                <input className="wos-input" style={{ width: 280 }} placeholder="重置原因（计入审计）" value={passwordReason} onChange={(e) => setPasswordReason(e.target.value)} />
                <button className="btn btn-primary" disabled={busy || newPassword.length < 8 || !passwordReason.trim()} onClick={() => void savePassword(u)}>确认重置</button>
                <button className="btn" disabled={busy} onClick={() => setPasswordFor(null)}>取消</button>
                <span style={{ color: "var(--text-muted)", fontSize: 12 }}>重置后该账号所有会话立即失效，需重新登录。</span>
              </div>
            </div>
          ) : null)}

          {scopeFor && (
            <div className="wos-form-section" style={{ marginBottom: 16 }}>
              <div className="wos-form-section-title">配置「{scopeFor.display_name}（{scopeFor.username}）」的项目权限</div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
                <select className="wos-input" style={{ width: 300 }} value={scopeKey} onChange={(e) => setScopeKey(e.target.value)}>
                  <option value="">选择经营主体 / 业务线</option>
                  {scopes.map((s) => <option key={`${s.entity_id}:${s.business_line_id}`} value={`${s.entity_id}:${s.business_line_id}`}>{s.entity_name} / {s.business_line_name}</option>)}
                </select>
                <select className="wos-input" style={{ width: 150 }} value={scopeMode} onChange={(e) => setScopeMode(e.target.value)}>
                  <option value="read">仅查看</option>
                  <option value="write">查看及内部归类</option>
                </select>
                <button className="btn btn-primary" disabled={busy || !scopeKey} onClick={() => void saveScope()}>保存授权</button>
                <button className="btn" disabled={busy} onClick={() => setScopeFor(null)}>关闭</button>
                <span style={{ color: "var(--text-muted)", fontSize: 12 }}>允许内部归类还需 ops_clerk 角色；撤销后该账号将无法看到对应范围数据。</span>
              </div>
              <table className="wos-table">
                <thead><tr><th>授权范围</th><th>权限</th><th style={{ width: 100 }}>操作</th></tr></thead>
                <tbody>
                  {memberships.filter((m) => m.user_id === scopeFor.id).length === 0
                    ? <tr><td colSpan={3} style={{ color: "var(--text-muted)" }}>暂无授权</td></tr>
                    : memberships.filter((m) => m.user_id === scopeFor.id).map((m) => (
                      <tr key={`${m.entity_id}:${m.business_line_id}`}>
                        <td>{scopeLabel(m)}</td>
                        <td>{m.can_classify ? "查看及内部归类" : "仅查看"}</td>
                        <td><button className="btn btn-sm" disabled={busy} onClick={() => void revokeScope(m)}>撤销</button></td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          )}

          <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 8 }}>{roles.length} 级标准 RBAC 角色矩阵</div>
          <div className="wos-table-wrap">
            <table className="wos-table">
              <thead>
                <tr>
                  <th>角色名称</th>
                  <th>角色代码</th>
                  <th>权限边界说明</th>
                </tr>
              </thead>
              <tbody>
                {roles.map((r) => (
                  <tr key={r.id}>
                    <td className="cell-primary">{r.name}</td>
                    <td className="mono" style={{ color: "var(--text-muted)" }}>{r.code}</td>
                    <td style={{ color: "var(--text-secondary)" }}>{r.description}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
