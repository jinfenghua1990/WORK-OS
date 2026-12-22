import { selectedPath, sidebarTarget } from "./yctRoute";
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  AlertOutlined, AppstoreOutlined, ShoppingCartOutlined, SwapOutlined,
  BankOutlined, BookOutlined, FileDoneOutlined, TeamOutlined, LaptopOutlined,
  BarChartOutlined, AuditOutlined, DatabaseOutlined, ApiOutlined, SettingOutlined,
  RightOutlined, ArrowUpOutlined,
} from "@ant-design/icons";
import { apiFetch } from "../../shared/api/client";
import { accountingTabs, accountingPath } from "./accountingTabs";
import catalog from "./demoMenu.json";
import "./YctSidebar.css";

type TodoSummary = {
  entity_id: number;
  period_ym: string;
  open_periods: string[];
  readiness_level: "blocked" | "confirm" | "ready";
  blocker_count: number;
  confirm_count: number;
  total_issue_count: number;
  voucher_count: number;
};

const TODO_BOOKKEEP_PATH = accountingPath("monthly-bookkeep");

type Link = { label: string; path: string; aliases?: string[]; endpoint?: string };
const link = (label: string, path: string, ...aliases: string[]): Link => ({ label, path, aliases });
const tab = (page: string, key: string, label: string, endpoint?: string): Link =>
  ({ label, path: "/yct/" + page + "?tab=" + key, endpoint });
const account = (key: typeof accountingTabs[number]["key"], label?: string): Link =>
  link(label ?? accountingTabs.find(item => item.key === key)!.label, accountingPath(key));

const icons = {
  进销存: ShoppingCartOutlined,
  应收应付: SwapOutlined, 资金管理: BankOutlined, 财务处理: BookOutlined,
  薪酬管理: TeamOutlined, 资产管理: LaptopOutlined, 财务报表: BarChartOutlined,
  税务管理: AuditOutlined, 基础资料: DatabaseOutlined, 系统设置: SettingOutlined,
};
const shortcuts = [
  link("待处理问题与智能做账", TODO_BOOKKEEP_PATH, "待处理", "数据体检", "智能做账", "月度规则做账"),
  tab("overview","cockpit","经营总览"), tab("overview","monthly","月度结算与异常"),
  tab("overview","close-readiness","关账检查与预警","ledger/books/close-readiness"),
];
const connections = [
  tab("connect","lemon-finance","柠檬云财务"), tab("connect","lemon-invoice","柠檬云发票"),
  tab("connect","voucher-push-preview","凭证推送预检（只读）"), tab("connect","skill-matrix","Skill 实测状态"),
];
const invoices = [
  tab("invoices","input","进项发票"), tab("invoices","output","销项发票"),
  tab("invoices","assign","发票分配与认领"), tab("invoices","recon","发票对账"),
  tab("invoices","anomalies","红冲与跨期核销","treasury/invoice-anomalies"),
  tab("invoices","lemon-sync","柠檬云发票核对（只读）"),
];
const books = accountingPath("books");
type Menu = { [K in keyof typeof catalog]: Partial<Record<keyof typeof catalog[K], Link[]>> };
const links: Menu = {
  进销存: {
    进销存汇总: [
      link("进销存汇总表","/yct/inventory-summary","采购汇总","销售利润","库存成本"),
    ],
  },
  应收应付: {
    应收应付单据: [account("subledger")],
    应收应付报表: [tab("finance","recon-ar","往来对账"),tab("finance","aging","应收应付账龄分析","ledger/books/aging")],
  },
  资金管理: {资金管理: [
    {...tab("finance","bank","银行流水认领与人工分摊"), aliases:["银行日记账","手动上传"]},
    tab("finance","advances","个人垫付报销"),tab("finance","expenses","经营费用管理"),
    tab("finance","recon-bank","银行对账"),tab("finance","recon-biz","业务对账"),
  ]},
  财务处理: {
    凭证: [link("新增凭证",accountingPath("journals")+"&entry=create"),link("查看凭证",accountingPath("journals"),"凭证与总分类账"),
      account("historical"),link("原始凭证归档","/evidence/files")],
    智能凭证: [link("业务生成凭证",books + "&book=balance&entry=smart","智能生成凭证")],
    账簿: [link("总账与科目明细账",books+"&book=ledger","总账","明细账"),link("科目余额表",books),account("trial")],
    期末处理: [account("approvals")],
  },
  薪酬管理: {薪酬管理: [link("薪酬与五险一金","/accounting/payroll","薪酬管理","工资","社保")]},
  资产管理: {资产管理: [link("固定资产与折旧","/accounting/fixed-assets","固定资产","折旧")]},
  财务报表: {财务报表: [
    link("资产负债表与利润表",books+"&book=statements","资产负债表","利润表"),
    link("现金流量表",books+"&book=cashflow"),tab("tax","pack","本月处理清单与底稿"),
  ]},
  税务管理: {发票管理: invoices, 税务管理: [
    tab("tax","vat-summary","增值税与附加税底稿","treasury/vat-summary"),tab("tax","tax-recon","未开票与税务对账"),
  ]},
  基础资料: {
    财务资料: [link("科目体系与期间",accountingPath("accounts"),"科目"),link("币别","/foundation/dictionaries?section=currency","币种","基础字典")],
    业务资料: [link("商品","/coffee/items","货品档案"),link("仓库","/coffee/warehouses"),
      link("计量单位","/foundation/dictionaries?section=uom"),
      link("经营主体","/foundation/master-data"),link("往来客商","/foundation/master-data?section=parties","客户","供应商","职员"),
      link("业务线","/foundation/master-data?section=lines")],
    期初录入: [link("科目期初余额",books+"&book=balance&entry=opening","录入期初余额")],
  },
  系统设置: {系统设置: [link("账户与权限","/foundation/users"),link("审计日志","/foundation/audit")]},
};

type Section = { title: string; items: Link[]; pending: string[] };
type Group = { name: string; Icon: typeof BookOutlined; sections: Section[] };
const groups: Group[] = [
  {name:"财务工作台", Icon:AppstoreOutlined, sections:[{title:"",items:shortcuts,pending:[]}]},
  ...Object.entries(catalog).map(([name, parts]) => {
    const key = name as keyof Menu;
    const local: Record<string, Link[]> = links[key];
    return {name, Icon:icons[key], sections:Object.entries(parts).map(([title, names]) => {
      const items = local[title] ?? [];
      const pending = names.filter(label => !items.some(item => item.label === label || item.aliases?.includes(label)));
      return {title, items, pending};
    })};
  }),
  {name:"外部对接", Icon:ApiOutlined, sections:[{title:"",items:connections,pending:[]}]},
];

export function isYctShortcut(page: string, search: string) {
  if (new URLSearchParams(search).get("from") !== "yct") return false;
  return groups.some(group => group.sections.some(section => section.items.some(item => item.path.split("?")[0] === page)));
}

export function YctSidebar({go}: {go:(path:string)=>void}) {
  const {pathname, search} = useLocation();
  const selected = selectedPath(pathname.replace(/\/$/,""), search);
  const active = groups.find(g => g.sections.some(s => s.items.some(l => l.path === selected)))?.name;
  const [closed,setClosed] = useState<Record<string,boolean>>({});
  const [query,setQuery] = useState("");
  const [full,setFull] = useState(false);
  const [missing,setMissing] = useState<string[]>([]);
  const [todo,setTodo] = useState<TodoSummary | null>(null);
  const needle = query.trim().toLowerCase();
  useEffect(() => {
    let active = true;
    const loadTodo = () => {
      apiFetch<TodoSummary>("/api/v1/ledger/monthly-bookkeep/todo-summary?entity_id=1")
        .then(res => { if (active) setTodo(res); })
        .catch(() => {});
    };
    loadTodo();
    const onRefresh = () => loadTodo();
    window.addEventListener("workos:bookkeep-todo-refresh", onRefresh);
    return () => {
      active = false;
      window.removeEventListener("workos:bookkeep-todo-refresh", onRefresh);
    };
  },[]);
  useEffect(() => {
    if (active) setClosed(prev => prev[active] ? {...prev,[active]:false} : prev);
  },[active]);
  useEffect(() => {
    if (location.hostname !== "127.0.0.1" && location.hostname !== "localhost") return;
    const controller = new AbortController();
    // A route that exists rejects unauthenticated reads with 401. Never send session cookies.
    for (const group of groups) for (const section of group.sections) for (const item of section.items) {
      if (!item.endpoint) continue;
      fetch("/api/v1/" + item.endpoint, { credentials: "omit", signal: controller.signal })
        .then(response => {
          if (response.status === 404 && !controller.signal.aborted)
            setMissing(prev => [...prev, item.path]);
        }).catch(() => {});
    }
    return () => controller.abort();
  },[]);
  const match = (s:string) => s.toLowerCase().includes(needle);
  const visible = groups.map(g => ({...g, sections:g.sections.map(s => {
    const all = match(g.name) || match(s.title);
    const items = s.items.filter(l => all || match(l.label) || l.aliases?.some(match));
    const pending = full || needle ? s.pending.filter(l => all || match(l)) : [];
    return {...s,items,pending};
  }).filter(s => s.items.length || s.pending.length)})).filter(g => g.sections.length);
  return <nav className="yct-menu" aria-label="业财税票明细">
    <div className="yct-toolbar">
      <input type="search" aria-label="搜索业财菜单" placeholder="搜索单据、账簿、报表" value={query} onChange={e=>setQuery(e.target.value)} />
      <div className="yct-menu-tools">
        <button aria-pressed={full} onClick={()=>setFull(!full)}>{full?"常用目录":"完整目录"}</button>
        <button onClick={()=>{setQuery("");setClosed({});}}>展开</button>
        <button onClick={()=>{setQuery("");setClosed(Object.fromEntries(groups.map(g=>[g.name,true])));}}>收起</button>
      </div>
      <button
        className="yct-todo"
        data-level={todo?.readiness_level ?? "idle"}
        aria-current={selected===TODO_BOOKKEEP_PATH?"page":undefined}
        title={todo ? `${todo.period_ym} 待处理：红灯阻塞 ${todo.blocker_count} 项，黄灯确认 ${todo.confirm_count} 项` : "查看每月待处理问题并一键智能做账"}
        onClick={()=>{setQuery("");setClosed(p=>({...p,财务工作台:false}));go(sidebarTarget(TODO_BOOKKEEP_PATH));}}
      >
        <AlertOutlined />
        <span className="yct-todo-label">待处理 · 智能做账</span>
        {todo && (
          <span className="yct-todo-badge" data-level={todo.readiness_level}>
            {todo.blocker_count > 0
              ? `${todo.period_ym.slice(5)}月 缺${todo.blocker_count}`
              : todo.confirm_count > 0
                ? `${todo.period_ym.slice(5)}月 核${todo.confirm_count}`
                : `${todo.period_ym.slice(5)}月 可做账`}
          </span>
        )}
        <RightOutlined />
      </button>
      <button className="yct-invoice" onClick={()=>{setQuery("");setClosed(p=>({...p,税务管理:false}));go(invoices[0].path);}}>
        <FileDoneOutlined />发票管理<RightOutlined />
      </button>
    </div>
    {!visible.length && <p>没有匹配的菜单</p>}
    {visible.map(({name,Icon,sections})=>{
      const open = !!needle || !closed[name];
      return <div key={name}>
        <button className="yct-group" aria-expanded={open} data-active={active===name}
          onClick={()=>{setQuery("");setClosed(prev=>({...prev,[name]:open}));}}>
          <Icon />{name}<RightOutlined rotate={open?90:0}/>
        </button>
        <div className="yct-links" hidden={!open}>
          {sections.map(({title,items,pending})=><div key={title}>
            {title && (title!==name || full) && <div className="yct-section">{title}</div>}
            {items.map(({label,path})=>{
              const offline=missing.includes(path);
              const isTodoItem = path === TODO_BOOKKEEP_PATH;
              return <button key={path} disabled={offline} title={offline?"本地服务尚未加载对应接口":label}
                aria-current={selected===path?"page":undefined} onClick={()=>{setQuery("");go(sidebarTarget(path));}}>
                {label}
                {offline ? <small>待更新</small>
                  : isTodoItem && todo ? (
                    <span className="yct-todo-badge" data-level={todo.readiness_level}>
                      {todo.blocker_count > 0 ? `缺${todo.blocker_count}` : todo.confirm_count > 0 ? `核${todo.confirm_count}` : "就绪"}
                    </span>
                  ) : !path.startsWith("/yct/") && <ArrowUpOutlined rotate={45} title="复用现有模块"/>}
              </button>;
            })}
            {pending.map(label=><button key={label} disabled title="尚未配置独立页面">{label}<small>未配置</small></button>)}
          </div>)}
        </div>
      </div>;
    })}
  </nav>;
}
