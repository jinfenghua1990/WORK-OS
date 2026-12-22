import { CloseOutlined } from "@ant-design/icons";
import { Button, Space, Typography } from "antd";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

interface SplitDetailLayoutProps {
  /** Top master table/list content */
  children: (opts: { bottomHeight: number; isOpen: boolean }) => ReactNode;
  /** Whether the bottom detail pane is open (kept for backwards compatibility) */
  open: boolean;
  /** Keep the bottom pane fixed in place even before a row is clicked */
  alwaysFixed?: boolean;
  expanded?: boolean;
  preserveDetail?: boolean;
  focusRequest?: number;
  /** Title shown in the bottom pane header */
  title: ReactNode;
  /** Extra action buttons shown in the bottom pane header */
  extra?: ReactNode;
  /** Detail content inside the bottom pane */
  detail: ReactNode;
  /** Placeholder shown inside fixed bottom pane when no row is selected */
  emptyText?: string;
  /** Called when user clicks close or presses Escape */
  onClose: () => void;
  /** Storage key for persisting preferred height */
  storageKey?: string;
  /** Default bottom pane height in px */
  defaultHeight?: number;
  availableHeight?: number;
}

const MIN_HEIGHT = 140;
const MAX_HEIGHT = 480;
const COLLAPSED_HEIGHT = 38;

function defaultBottomHeight(): number {
  if (typeof window === "undefined") return 220;
  // 顶部列表约占 70%，底部详情面板约占 30%
  const avail = Math.max(420, window.innerHeight - 200);
  return Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, Math.round(avail * 0.3)));
}

export function SplitDetailLayout({
  children,
  open,
  alwaysFixed = true,
  expanded = false,
  preserveDetail = false,
  focusRequest,
  title,
  extra,
  detail,
  emptyText = "点击上方列表中的任意一行，在此固定查看明细与一键联查",
  onClose,
  storageKey = "workos.splitDetail.height",
  defaultHeight,
  availableHeight,
}: SplitDetailLayoutProps) {
  const [collapsed, setCollapsed] = useState(false);
  const [height, setHeight] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved >= MIN_HEIGHT && saved <= MAX_HEIGHT) {
        return saved;
      }
    } catch {
      // ignore storage errors
    }
    return defaultHeight ?? defaultBottomHeight();
  });
  const draggingRef = useRef(false);
  const startYRef = useRef(0);
  const startHeightRef = useRef(height);
  const visible = alwaysFixed || open;
  const activeHeight = collapsed ? COLLAPSED_HEIGHT : Math.min(height, Math.max(MIN_HEIGHT, availableHeight ?? MAX_HEIGHT));

  useEffect(() => {
    if (open || expanded) {
      setCollapsed(false);
    }
  }, [open, focusRequest, expanded]);

  useEffect(() => {
    if (!visible || collapsed) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape" && open && !e.defaultPrevented && !document.querySelector(".ant-select-open, .ant-modal-wrap:not([style*='display: none'])")) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [visible, collapsed, open, onClose]);

  const onDragStart = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      if (collapsed) setCollapsed(false);
      draggingRef.current = true;
      startYRef.current = e.clientY;
      startHeightRef.current = activeHeight;
      const onMove = (ev: MouseEvent) => {
        if (!draggingRef.current) return;
        const delta = startYRef.current - ev.clientY;
        const next = Math.max(MIN_HEIGHT, Math.min(MAX_HEIGHT, startHeightRef.current + delta));
        setHeight(next);
      };
      const onUp = () => {
        if (!draggingRef.current) return;
        draggingRef.current = false;
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
        setHeight((curr) => {
          try {
            localStorage.setItem(storageKey, String(curr));
          } catch {
            // ignore storage errors
          }
          return curr;
        });
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    },
    [activeHeight, collapsed, storageKey]
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", minHeight: 0 }}>
      {children({ bottomHeight: visible ? activeHeight + 10 : 0, isOpen: visible && !collapsed })}
      {visible && (
        <>
          {expanded && <div aria-hidden style={{position:"fixed",inset:0,zIndex:949,background:"#0f172a80"}}/>}
          <div
            role="separator"
            aria-orientation="horizontal"
            title="拖动调整上下分屏高度"
            onMouseDown={onDragStart}
            style={{
              height: 8,
              cursor: "row-resize",
              background: "linear-gradient(to bottom, transparent 3px, #d0d7e2 3px, #d0d7e2 5px, transparent 5px)",
              flexShrink: 0,
              margin: "2px 0",
            }}
          />
          <div
            style={{
              ...(expanded ? { position:"fixed", inset:"2vh 2vw", zIndex:950, boxShadow:"0 8px 36px #0f172a33" } : {height: activeHeight}),

              border: "1px solid #d9e2ef",
              borderRadius: 8,
              background: "#fafcff",
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              flexShrink: 0,
              ...(!expanded ? {boxShadow: "0 -2px 10px rgba(15, 23, 42, 0.04)"} : {}),
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                padding: "7px 14px",
                borderBottom: collapsed ? "none" : "1px solid #e5ebf3",
                background: "#f1f5fb",
                flexShrink: 0,
                height: COLLAPSED_HEIGHT,
                boxSizing: "border-box",
              }}
            >
              <Typography.Text strong style={{ fontSize: 13, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {title}
              </Typography.Text>
              <Space size={6}>
                {!collapsed && extra}
                {!expanded && <Button
                  size="small"
                  type="text"
                  icon={collapsed ? undefined : <CloseOutlined />}
                  onClick={() => setCollapsed((c) => !c)}
                >
                  {collapsed ? "展开分屏" : "折叠"}
                </Button>}
              </Space>
            </div>
            {(!collapsed || preserveDetail) && (
              <div hidden={collapsed && !expanded} style={{ flex: 1, minHeight:0, overflow: "auto", padding: preserveDetail ? "0" : "10px 14px" }}>
                {open && detail ? (
                  detail
                ) : (
                  <div
                    style={{
                      height: "100%",
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "center",
                      color: "#94a3b8",
                      fontSize: 13,
                    }}
                  >
                    {emptyText}
                  </div>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
