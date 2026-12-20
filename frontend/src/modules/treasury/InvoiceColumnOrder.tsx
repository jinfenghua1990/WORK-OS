import { HolderOutlined } from "@ant-design/icons";
import { useEffect, useRef, useState } from "react";

interface Props {
  columns: string[];
  onChange: (columns: string[]) => void;
  label: (key: string) => string;
}

function reorder(columns: string[], from: number, to: number) {
  const next = columns.slice();
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

export function InvoiceColumnOrder({ columns, onChange, label }: Props) {
  const list = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; from: number; to: number; y: number; start: number; frame: number } | undefined>(undefined);
  const [preview, setPreview] = useState<{ from: number; to: number }>();
  const visible = preview ? reorder(columns, preview.from, preview.to) : columns;

  function finish(save: boolean) {
    const d = drag.current;
    if (!d) return;
    drag.current = undefined;
    cancelAnimationFrame(d.frame);
    if (list.current?.hasPointerCapture(d.id)) list.current.releasePointerCapture(d.id);
    setPreview(undefined);
    if (save && d.from !== d.to) onChange(reorder(columns, d.from, d.to));
  }

  useEffect(() => {
    const cancel = () => finish(false);
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") cancel(); };
    window.addEventListener("blur", cancel);
    window.addEventListener("keydown", escape);
    return () => {
      window.removeEventListener("blur", cancel);
      window.removeEventListener("keydown", escape);
      if (drag.current) cancelAnimationFrame(drag.current.frame);
    };
  }, []);

  function locate(scroll: boolean) {
    const box = list.current;
    const d = drag.current;
    if (!box || !d || (d.to === d.from && Math.abs(d.y - d.start) < 3)) return;
    const bounds = box.getBoundingClientRect();
    const y = d.y - bounds.top - box.clientTop;
    if (scroll) {
      const edge = Math.min(32, box.clientHeight / 4);
      const speed = y < edge ? y - edge : Math.max(0, y - box.clientHeight + edge);
      box.scrollTop += Math.max(-12, Math.min(12, speed / 2));
    }
    const height = box.firstElementChild!.getBoundingClientRect().height;
    const to = Math.max(0, Math.min(columns.length - 1, Math.floor((y + box.scrollTop) / height)));
    if (to !== d.to) {
      d.to = to;
      setPreview({ from: d.from, to });
    }
  }

  function tick() {
    if (!drag.current) return;
    locate(true);
    drag.current.frame = requestAnimationFrame(tick);
  }

  return <div style={{ marginBottom: 10 }}>
    <div style={{ fontWeight: 600, marginBottom: 6 }}>
      已显示列 <span style={{ fontWeight: 400, color: "#52637d", fontSize: 12 }}>拖动调整顺序，松手保存</span>
    </div>
    <div ref={list} style={{ maxHeight: "min(224px, 32dvh)", overflowY: "auto", overflowAnchor: "none",
      overscrollBehavior: "contain", border: "1px solid #e4e9f1", borderRadius: 6 }}
      onPointerMove={e => { if (drag.current?.id === e.pointerId) drag.current.y = e.clientY; }}
      onPointerUp={e => {
        if (drag.current?.id !== e.pointerId) return;
        drag.current.y = e.clientY;
        locate(false);
        finish(true);
      }}
      onPointerCancel={() => finish(false)} onLostPointerCapture={e => {
        if (drag.current?.id === e.pointerId && e.target === e.currentTarget) finish(false);
      }}>
      {visible.map((key, index) => {
        const active = preview?.to === index;
        return <button key={key} type="button" title="拖动排序，或用方向键、Home、End 移动"
          onPointerDown={e => {
            if (e.button !== 0 || !e.isPrimary || drag.current || !list.current) return;
            e.preventDefault();
            list.current.setPointerCapture(e.pointerId);
            drag.current = { id: e.pointerId, from: index, to: index, y: e.clientY, start: e.clientY, frame: requestAnimationFrame(tick) };
            setPreview({ from: index, to: index });
          }}
          onKeyDown={e => {
            if (drag.current) return;
            const to = ({ ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: columns.length - 1 } as Record<string, number>)[e.key];
            if (to === undefined) return;
            e.preventDefault();
            if (to < 0 || to >= columns.length || to === index) return;
            const button = e.currentTarget;
            onChange(reorder(columns, index, to));
            requestAnimationFrame(() => { button.focus({ preventScroll: true }); button.scrollIntoView({ block: "nearest" }); });
          }}
          style={{ display: "flex", alignItems: "center", width: "100%", height: 32, padding: "0 10px",
            gap: 8, border: 0, fontSize: 13, color: active ? "#294ccf" : "#182138",
            background: active ? "#e7efff" : "transparent", cursor: preview ? "grabbing" : "grab",
            userSelect: "none", touchAction: "none" }}>
          <HolderOutlined style={{ color: active ? "#315bff" : "#8391aa" }}/>
          <span style={{ minWidth: 20, textAlign: "right", color: "#61718a" }}>{index + 1}.</span>
          {label(key)}
        </button>;
      })}
    </div>
  </div>;
}
