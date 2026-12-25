import { useEffect } from "react";
import { useTabActive } from "../components/TabActivity";

/**
 * Bind ArrowUp / ArrowDown to move the active split-detail row selection
 * whenever focus is not inside an editable control or open dialog.
 */
export function useRowArrowNav<T extends { id: number }>(
  rows: readonly T[],
  active: T | null,
  onSelect: (row: T) => void,
  disabled = false
) {
  const tabActive = useTabActive();
  useEffect(() => {
    if (!tabActive || disabled || !rows.length) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
      if (e.ctrlKey || e.metaKey || e.altKey || e.shiftKey) return;
      const target = e.target as HTMLElement | null;
      if (target) {
        const tag = target.tagName;
        if (
          tag === "INPUT" ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          target.isContentEditable ||
          target.closest(".ant-modal-root, .ant-drawer, .ant-select-dropdown")
        ) {
          return;
        }
      }
      e.preventDefault();
      const idx = active ? rows.findIndex((r) => r.id === active.id) : -1;
      const nextIdx =
        e.key === "ArrowDown"
          ? idx < 0
            ? 0
            : Math.min(rows.length - 1, idx + 1)
          : idx < 0
            ? rows.length - 1
            : Math.max(0, idx - 1);
      if (nextIdx !== idx && rows[nextIdx]) {
        onSelect(rows[nextIdx]);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [rows, active, onSelect, disabled, tabActive]);
}
