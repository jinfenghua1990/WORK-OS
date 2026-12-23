import { selectedPath, sidebarTarget } from "./yctRoute";
import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";
import {
  AppstoreOutlined, ShoppingCartOutlined, SwapOutlined,
  BankOutlined, BookOutlined,
  BarChartOutlined, AuditOutlined,
  RightOutlined,
} from "@ant-design/icons";
import { apiFetch } from "../../shared/api/client";
import { accountingTabs, accountingPath } from "./accountingTabs";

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

const books = accountingPath("books");
type Section = { title: string; items: Link[] };
type Group = { name: string; Icon: typeof BookOutlined; sections: Section[] };
const groups: Group[] = [
  {name:"财务工作台", Icon:AppstoreOutlined, sections:[{title:"",items:[
    link("智能做账", TODO_BOOKKEEP_PATH, "待处理问题与智能做账", "待处理", "数据体检", "月度规则做账"),
    tab("overview","monthly","月度结算与异常"),

  ]}]},
  {name:"对账管理", Icon:BankOutlined, sections:[{title:"",items:[
    link("财务对账","/finance-reconciliation","对账总览","往来对账","发票对账","业务对账","银行对账"),
  ]}]},
  {name:"凭证管理", Icon:BookOutlined, sections:[{title:"",items:[
    link("凭证管理",accountingPath("journals"),"查看凭证","新增凭证","凭证与总分类账"),
  ]}]},
  {name:"账簿与报表", Icon:BarChartOutlined, sections:[{title:"",items:[
    link("账簿查询",books,"总账","明细账","科目余额表","科目发生额试算表"),
    link("财务报表",books+"&book=statements","资产负债表","利润表","现金流量表"),
  ]}]},
  {name:"应收应付", Icon:SwapOutlined, sections:[{title:"",items:[
    account("subledger"),tab("finance","aging","应收应付账龄分析","ledger/books/aging"),
  ]}]},
  {name:"期末与税务", Icon:AuditOutlined, sections:[{title:"",items:[
    account("approvals"),
    tab("tax","pack","本月处理清单与底稿"),
    tab("tax","vat-summary","增值税与附加税底稿","treasury/vat-summary"),
    tab("tax","tax-recon","未开票与税务对账"),
  ]}]},
  {name:"其他业务", Icon:ShoppingCartOutlined, sections:[{title:"",items:[
    link("进销存汇总表","/yct/inventory-summary","采购汇总","销售利润","库存成本"),
    link("薪酬与五险一金","/accounting/payroll","薪酬管理","工资","社保"),
    link("固定资产与折旧","/accounting/fixed-assets","固定资产","折旧"),
    link("科目体系与期间",accountingPath("accounts"),"科目"),
    link("科目期初余额",books+"&book=balance&entry=opening","录入期初余额"),
    tab("connect","lemon-finance","柠檬云财务"),
    tab("connect","voucher-push-preview","凭证推送预检（只读）"),
  ]}]},
];

export function isYctShortcut(page: string, search: string) {
  if (new URLSearchParams(search).get("from") !== "yct") return false;
  if (page.startsWith("/finance-reconciliation")) return true;
  return groups.some(group => group.sections.some(section => section.items.some(item => item.path.split("?")[0] === page)));
}

function menuPath(pathname: string, search: string) {
  const selected = selectedPath(pathname.replace(/\/$/,""), search);
  return selected.startsWith("/finance-reconciliation") || selected.startsWith("/yct/finance?tab=recon-") ? "/finance-reconciliation"
    : selected.endsWith("&entry=opening") ? selected
    : selected.startsWith("/yct/accounting?tab=books") ? (selected.includes("&book=statements") || selected.includes("&book=cashflow") ? books+"&book=statements" : books)
    : selected.startsWith("/yct/accounting?tab=journals") ? accountingPath("journals")
    : selected === "/yct/overview?tab=close-readiness" ? "/yct/overview?tab=monthly" : selected;
}

export function yctWorkspaceTab(page: string, search: string) {
  if (!page.startsWith("/yct/") && !isYctShortcut(page, search)) return;
  const path = menuPath(page, search);
  const item = groups.flatMap(g => g.sections.flatMap(s => s.items)).find(i => i.path === path);
  if (item) return { path: sidebarTarget(item.path), label: item.label };
}

export function YctSidebar({go}: {go:(path:string)=>void}) {
  const {pathname, search} = useLocation();
  const menuSelected = menuPath(pathname, search);
  const active = groups.find(g => g.sections.some(s => s.items.some(l => l.path === menuSelected)))?.name;
  const [closed,setClosed] = useState<Record<string,boolean>>({});
  const [query,setQuery] = useState("");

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
    const all = match(g.name) || (!!s.title && match(s.title));
    const items = s.items.filter(l => all || match(l.label) || l.aliases?.some(match));
    return {...s,items};
  }).filter(s => s.items.length)})).filter(g => g.sections.length);
  return <nav className="yct-menu" aria-label="业财税票明细">
    <div className="yct-toolbar">
      <input type="search" aria-label="搜索业财菜单" placeholder="搜索单据、账簿、报表" value={query} onChange={e=>setQuery(e.target.value)} />
      <div className="yct-menu-tools">
        <button onClick={()=>{setQuery("");setClosed({});}}>展开</button>
        <button onClick={()=>{setQuery("");setClosed(Object.fromEntries(groups.map(g=>[g.name,true])));}}>收起</button>
      </div>
    </div>
    {!visible.length && <p>没有匹配的菜单</p>}
    {visible.map(({name,Icon,sections})=>{
      const open = !!needle || !closed[name];
      return <div key={name}>
        <button className="yct-group" aria-expanded={open} data-active={active===name}
          onClick={()=>{setQuery("");setClosed(prev=>({...prev,[name]:open}));}}>
          <Icon />{name}<RightOutlined className="yct-chevron" rotate={open?90:0}/>
        </button>
        <div className="yct-links" hidden={!open}>
          {sections.map(({title,items})=><div key={title}>
            {sections.length>1&&title&&<div className="yct-section-title">{title}</div>}
            {items.map(({label,path})=>{
              const offline=missing.includes(path);
              const isTodoItem = path === TODO_BOOKKEEP_PATH;
              return <button key={path} title={offline?"本地接口待刷新，点击仍可进入页面":label}
                aria-current={menuSelected===path?"page":undefined} onClick={()=>{setQuery("");go(sidebarTarget(path));}}>
                <span className="yct-label">{label}</span>
                {offline ? <small>待更新</small>
                  : isTodoItem && todo ? (
                    <span className="yct-todo-badge" data-level={todo.readiness_level}
                      title={`${todo.period_ym} 待处理 ${todo.blocker_count} 项，待确认 ${todo.confirm_count} 项`}>
                      {todo.blocker_count ? `待处理 ${todo.blocker_count}` : todo.confirm_count ? `待确认 ${todo.confirm_count}` : "就绪"}
                    </span>
                  ) : null}
              </button>;
            })}
          </div>)}
        </div>
      </div>;
    })}
  </nav>;
}
