import { useRef, useState } from "react";

export function useErpSplit(total: number, minUpper: number, minLower: number, defaultUpper: number) {
  const [preferredUpper, setPreferredUpper] = useState<number>();
  const maxUpper = Math.max(minUpper, total - minLower);
  const clamp = (value: number) => Math.min(maxUpper, Math.max(minUpper, Math.round(value)));
  const upper = clamp(preferredUpper ?? defaultUpper);
  return {
    upper, lower: total - upper, minUpper, maxUpper,
    resize: (value: number) => setPreferredUpper(clamp(value)),
  };
}

export function ErpSplitHandle({ split, label }: { split: ReturnType<typeof useErpSplit>; label: string }) {
  const drag = useRef<{ pointer: number; y: number; upper: number } | null>(null);
  return (
    <div
      className="coffee-erp-split"
      role="separator"
      aria-orientation="horizontal"
      aria-label={label}
      aria-valuemin={split.minUpper}
      aria-valuemax={split.maxUpper}
      aria-valuenow={split.upper}
      title="上下拖动调整表格高度"
      tabIndex={0}
      onPointerDown={(event) => {
        if (!event.isPrimary || event.button !== 0) return;
        drag.current = { pointer: event.pointerId, y: event.clientY, upper: split.upper };
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        const start = drag.current;
        if (start?.pointer === event.pointerId) split.resize(start.upper + event.clientY - start.y);
      }}
      onLostPointerCapture={(event) => {
        if (drag.current?.pointer === event.pointerId) drag.current = null;
      }}
      onKeyDown={(event) => {
        const next = event.key === "ArrowUp" ? split.upper - 16
          : event.key === "ArrowDown" ? split.upper + 16
          : event.key === "Home" ? split.minUpper
          : event.key === "End" ? split.maxUpper : null;
        if (next !== null) {
          event.preventDefault();
          split.resize(next);
        }
      }}
    ><span aria-hidden="true" /></div>
  );
}
