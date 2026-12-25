import { CloseOutlined } from "@ant-design/icons";
import { Button, Space, Typography } from "antd";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { useTabActive } from "./TabActivity";

interface SplitDetailLayoutProps {
  /** Top master table/list content */
  children: (opts: { bottomHeight: number; isOpen: boolean }) => ReactNode;
  /** Whether the bottom detail pane is open (kept for backwards compatibility) */
  open: boolean;
  /** Keep the bottom pane fixed in place even before a row is clicked */
  alwaysFixed?: boolean;
  expanded?: boolean;
  windowed?: boolean;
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
const COLLAPSED_HEIGHT = 38;

export function SplitDetailLayout({
  children,
  open,
  alwaysFixed = true,
  expanded = false,
  windowed = false,
  preserveDetail = false,
  focusRequest,
  title,
  extra,
  detail,
  emptyText = "点击上方列表中的任意一行，在此固定查看明细与一键联查",
  onClose,
}: SplitDetailLayoutProps) {
  const tabActive = useTabActive();
  const [collapsed, setCollapsed] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);
  const [remainingHeight, setRemainingHeight] = useState(() => Math.max(240, window.innerHeight - 200));
  const visible = alwaysFixed || open;
  const activeHeight = collapsed ? COLLAPSED_HEIGHT : Math.max(MIN_HEIGHT, Math.round((remainingHeight - 10) * 0.5));
  useEffect(() => {
    if (!tabActive) return;
    const measure = () => {
      const top = containerRef.current?.getBoundingClientRect().top ?? 200;
      setRemainingHeight(Math.max(240, window.innerHeight - top - 18));
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [visible, tabActive]);

  useEffect(() => {
    if (open || expanded) {
      setCollapsed(false);
    }
  }, [open, focusRequest, expanded]);

  useEffect(() => {
    if (!tabActive || !visible || collapsed) return;
    const onKeyDown = (e: KeyboardEvent) => {
      const overlayOpen = Array.from(document.querySelectorAll(".ant-select-open, .ant-modal-wrap"))
        .some(el => el.getClientRects().length > 0);
      if (e.key === "Escape" && open && !e.defaultPrevented && !overlayOpen) onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [visible, collapsed, open, onClose, tabActive]);

  return (
    <div ref={containerRef} style={{ display: "flex", flexDirection: "column", minHeight: 0 }}>
      {children({ bottomHeight: visible ? activeHeight + 10 : 0, isOpen: visible && !collapsed })}
      {visible && (
        <>
          {expanded && <div aria-hidden style={{position:"fixed",inset:0,zIndex:949,background:"#0f172a80"}}/>}
          <div
            role="separator"
            aria-orientation="horizontal"
            title="上下分屏"
            style={{
              height: 8,
              cursor: "default",
              background: "linear-gradient(to bottom, transparent 3px, #d0d7e2 3px, #d0d7e2 5px, transparent 5px)",
              flexShrink: 0,
              margin: "2px 0",
            }}
          />
          <div
            style={{
              ...(expanded ? { position:"fixed", inset:0, ...(windowed ? {width:"min(85vw, 1680px)",height:"fit-content",maxHeight:"85vh",margin:"auto",boxSizing:"border-box"} : {}), zIndex:950, boxShadow:"0 8px 36px #0f172a33" } : {height: activeHeight}),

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
              <div className={windowed?"split-detail-window":undefined} hidden={collapsed && !expanded} style={{ flex: windowed?"0 1 auto":1, minHeight:0, overflow: "auto", padding: preserveDetail ? "0" : "10px 14px" }}>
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
