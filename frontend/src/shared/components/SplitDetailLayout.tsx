import { CloseOutlined } from "@ant-design/icons";
import { Button, Space, Typography } from "antd";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

interface SplitDetailLayoutProps {
  /** Top master table/list content */
  children: (opts: { bottomHeight: number; isOpen: boolean }) => ReactNode;
  /** Whether the bottom detail pane is open */
  open: boolean;
  /** Title shown in the bottom pane header */
  title: ReactNode;
  /** Extra action buttons shown in the bottom pane header */
  extra?: ReactNode;
  /** Detail content inside the bottom pane */
  detail: ReactNode;
  /** Called when user clicks close or presses Escape */
  onClose: () => void;
  /** Storage key for persisting preferred height */
  storageKey?: string;
  /** Default bottom pane height in px */
  defaultHeight?: number;
}

const MIN_HEIGHT = 160;
const MAX_HEIGHT = 480;

export function SplitDetailLayout({
  children,
  open,
  title,
  extra,
  detail,
  onClose,
  storageKey = "workos.splitDetail.height",
  defaultHeight = 250,
}: SplitDetailLayoutProps) {
  const [height, setHeight] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem(storageKey));
      if (Number.isFinite(saved) && saved >= MIN_HEIGHT && saved <= MAX_HEIGHT) {
        return saved;
      }
    } catch {
      // ignore storage errors
    }
    return defaultHeight;
  });
  const draggingRef = useRef(false);
  const startYRef = useRef(0);
  const startHeightRef = useRef(height);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  const onDragStart = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      draggingRef.current = true;
      startYRef.current = e.clientY;
      startHeightRef.current = height;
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
    [height, storageKey]
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", minHeight: 0 }}>
      {children({ bottomHeight: open ? height + 10 : 0, isOpen: open })}
      {open && (
        <>
          <div
            role="separator"
            aria-orientation="horizontal"
            title="拖动调整分屏高度"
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
              height,
              border: "1px solid #d9e2ef",
              borderRadius: 8,
              background: "#fafcff",
              display: "flex",
              flexDirection: "column",
              overflow: "hidden",
              flexShrink: 0,
              boxShadow: "0 -2px 10px rgba(15, 23, 42, 0.04)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                padding: "7px 14px",
                borderBottom: "1px solid #e5ebf3",
                background: "#f1f5fb",
                flexShrink: 0,
              }}
            >
              <Typography.Text strong style={{ fontSize: 13 }}>
                {title}
              </Typography.Text>
              <Space size={6}>
                {extra}
                <Button size="small" type="text" icon={<CloseOutlined />} onClick={onClose}>
                  收起分屏
                </Button>
              </Space>
            </div>
            <div style={{ flex: 1, overflow: "auto", padding: "10px 14px" }}>{detail}</div>
          </div>
        </>
      )}
    </div>
  );
}
