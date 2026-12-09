import { useEffect, useMemo, useState } from "react";
import {
  ArrowRightOutlined,
  BankOutlined,
  BookOutlined,
  CalendarOutlined,
  ClusterOutlined,
  ContainerOutlined,
  DeploymentUnitOutlined,
  FileDoneOutlined,
  FileSearchOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  InboxOutlined,
  ProjectOutlined,
  ShopOutlined,
  ShoppingCartOutlined,
  StarFilled,
  StarOutlined,
} from "@ant-design/icons";
import "./workbench.css";

/** 纸张与文件夹插画，纯 CSS 绘制，零依赖。 */
function PaperStack() {
  return (
    <div className="wb-paper-stack" aria-hidden="true">
      <i className="wb-file-back" />
      <i className="wb-paper wb-far" />
      <i className="wb-paper wb-near">
        <b />
        <b />
        <b />
      </i>
      <i className="wb-file-front">
        <b />
        <b />
      </i>
      <i className="wb-file-clip" />
    </div>
  );
}

type WorkbenchEntry = { path: string; label: string; detail: string; icon: React.ReactNode };

/** 业务分组，全部指向 8380 已有路由。平铺展示，不折叠。 */
const GROUPS: { key: string; label: string; rows: WorkbenchEntry[] }[] = [
  {
    key: "ledger",
    label: "凭证与财务",
    rows: [
      {
        path: "/evidence/files",
        label: "原始凭证归档",
        detail: "收件留档与关联单据",
        icon: <FileSearchOutlined />,
      },
      {
        path: "/treasury/bank",
        label: "银行流水认领",
        detail: "账户交易与核销",
        icon: <BankOutlined />,
      },
      {
        path: "/treasury/invoices-in",
        label: "进项-取得发票",
        detail: "查验取得发票",
        icon: <FileDoneOutlined />,
      },
      {
        path: "/treasury/invoices-out",
        label: "销项-开具发票",
        detail: "开具并交付发票",
        icon: <FileTextOutlined />,
      },
      {
        path: "/ledger/journals",
        label: "凭证与总分类账",
        detail: "分录、审核与过账",
        icon: <BookOutlined />,
      },
      {
        path: "/ledger/approvals",
        label: "双人审批与关账",
        detail: "制单复核分离与月结",
        icon: <FolderOpenOutlined />,
      },
      {
        path: "/ledger/subledger",
        label: "应收应付核销",
        detail: "AR/AP 子账与账龄",
        icon: <ShoppingCartOutlined />,
      },
      {
        path: "/evidence/imports",
        label: "自动加工与入账复核",
        detail: "六段式导入确认",
        icon: <FolderOpenOutlined />,
      },
    ],
  },
  {
    key: "supply",
    label: "采购与销售",
    rows: [
      {
        path: "/coffee/purchase/finished",
        label: "采购正品",
        detail: "成品采购、到货建批与运费资本化",
        icon: <ShoppingCartOutlined />,
      },
      {
        path: "/coffee/purchase/consumable",
        label: "采购耗材",
        detail: "包材耗材采购与到货入库",
        icon: <ShoppingCartOutlined />,
      },
      {
        path: "/coffee/inventory",
        label: "FIFO 库存批次",
        detail: "批次余量与成本",
        icon: <ContainerOutlined />,
      },
      {
        path: "/coffee/sales",
        label: "31列销售明细账",
        detail: "订单事实与销售明细",
        icon: <ShopOutlined />,
      },
      {
        path: "/coffee/items",
        label: "货品档案",
        detail: "成品 / 耗材 / 仓库主档",
        icon: <InboxOutlined />,
      },
      {
        path: "/coffee/recipes",
        label: "预包装配方",
        detail: "成品入库的耗材扣减规则",
        icon: <InboxOutlined />,
      },
    ],
  },
  {
    key: "projects",
    label: "项目与外部系统",
    rows: [
      {
        path: "/projects/exhibitions",
        label: "会议管理",
        detail: "酒店会务、预算及执行",
        icon: <ProjectOutlined />,
      },
      {
        path: "/projects/meetings/overview",
        label: "会务经营总览",
        detail: "按主体核对各会议已归属损益",
        icon: <ProjectOutlined />,
      },
      {
        path: "/projects/alsvid",
        label: "ALSVID 业务对接",
        detail: "外部系统事件入账",
        icon: <ClusterOutlined />,
      },
      {
        path: "/external/boundaries",
        label: "独立系统边界台账",
        detail: "跨库直连边界声明",
        icon: <DeploymentUnitOutlined />,
      },
    ],
  },
];

const ALL_ROWS = GROUPS.flatMap((g) => g.rows);
const PIN_STORAGE_KEY = "wos-workbench-pins";
const DEFAULT_PINS = ["/evidence/imports", "/treasury/bank", "/coffee/inventory"];

function readPins(): string[] {
  try {
    const raw = localStorage.getItem(PIN_STORAGE_KEY);
    if (raw) {
      const parsed: unknown = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        return parsed.filter((p): p is string => typeof p === "string");
      }
    }
  } catch {
    /* 隐私模式下 localStorage 可能不可用，回退默认值。 */
  }
  return DEFAULT_PINS;
}

export function WorkbenchPage({
  onNavigate,
  openTabs,
}: {
  onNavigate: (path: string) => void;
  openTabs: string[];
}) {
  const [showRecent, setShowRecent] = useState(false);
  const [pins, setPins] = useState<string[]>(readPins);

  useEffect(() => {
    try {
      localStorage.setItem(PIN_STORAGE_KEY, JSON.stringify(pins));
    } catch {
      /* 忽略写入失败。 */
    }
  }, [pins]);

  const togglePin = (path: string) => {
    setPins((prev) => (prev.includes(path) ? prev.filter((p) => p !== path) : [...prev, path]));
  };

  /** 最近访问直接取自工作台的标签页历史，不额外维护存储。 */
  const recentRows = useMemo(
    () =>
      openTabs
        .filter((p) => p !== "/" && p !== "/workbench")
        .slice(-8)
        .reverse()
        .map((p) => ALL_ROWS.find((row) => row.path === p))
        .filter((row): row is WorkbenchEntry => Boolean(row)),
    [openTabs],
  );

  const pinnedRows = useMemo(
    () => pins.map((p) => ALL_ROWS.find((row) => row.path === p)).filter((row): row is WorkbenchEntry => Boolean(row)),
    [pins],
  );

  const sideRows = showRecent ? recentRows : pinnedRows;
  const today = new Intl.DateTimeFormat("zh-CN", {
    month: "long",
    day: "numeric",
    weekday: "long",
  }).format(new Date());

  return (
    <div className="wb-root">
      <section className="wb-cover">
        <div className="wb-cover-copy">
          <div className="wb-cover-date">
            <CalendarOutlined />
            {today}
          </div>
          <h1>经营工作台</h1>
          <div className="wb-cover-actions">
            <button type="button" className="wb-cover-primary" onClick={() => onNavigate("/ledger/approvals")}>
              我的待办
              <ArrowRightOutlined />
            </button>
            <button type="button" onClick={() => onNavigate("/evidence/files")}>
              查看原始凭证
            </button>
          </div>
        </div>
        <div className="wb-cover-art">
          <PaperStack />
        </div>
      </section>

      <section className="wb-card">
        <div className="wb-card-heading">
          <span className="wb-head-symbol">
            <BookOutlined />
          </span>
          <h2>业务工作簿</h2>
          <span className="wb-head-count">{ALL_ROWS.length} 个业务入口</span>
        </div>

        <div className="wb-groups">
          {GROUPS.map((group) => (
            <div key={group.key} className="wb-group">
              <div className="wb-group-label">{group.label}</div>
              <div className="wb-tiles">
                {group.rows.map((row) => {
                  const saved = pins.includes(row.path);
                  return (
                    <div key={row.path} className="wb-tile">
                      <button type="button" className="wb-tile-open" onClick={() => onNavigate(row.path)}>
                        <span className="wb-tile-icon">{row.icon}</span>
                        <strong>{row.label}</strong>
                        <small>{row.detail}</small>
                      </button>
                      <button
                        type="button"
                        className="wb-pin"
                        aria-label={`${saved ? "取消收藏" : "收藏"}${row.label}`}
                        aria-pressed={saved}
                        onClick={() => togglePin(row.path)}
                      >
                        {saved ? <StarFilled /> : <StarOutlined />}
                      </button>
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </section>

      <section className="wb-card">
        <div className="wb-card-heading">
          <span className="wb-head-symbol wb-ochre">
            <FolderOpenOutlined />
          </span>
          <h2>我的工作区</h2>
          <div className="wb-tabs" role="tablist" aria-label="工作区视图">
            <button
              type="button"
              role="tab"
              aria-selected={!showRecent}
              aria-pressed={!showRecent}
              onClick={() => setShowRecent(false)}
            >
              常用入口
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={showRecent}
              aria-pressed={showRecent}
              onClick={() => setShowRecent(true)}
            >
              最近访问
            </button>
          </div>
        </div>

        {sideRows.length > 0 ? (
          <div className="wb-saved-grid">
            {sideRows.map((row) => (
              <button key={row.path} type="button" className="wb-saved-tile" onClick={() => onNavigate(row.path)}>
                <span className="wb-tile-icon">{row.icon}</span>
                <strong>{row.label}</strong>
                <ArrowRightOutlined className="wb-saved-arrow" />
              </button>
            ))}
          </div>
        ) : (
          <p className="wb-empty">
            {showRecent ? "打开业务页面后，可在这里再次访问。" : "点击业务入口右上角星标，把常用页面固定在这里。"}
          </p>
        )}
      </section>
    </div>
  );
}
