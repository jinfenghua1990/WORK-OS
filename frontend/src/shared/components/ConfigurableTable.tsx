import { createPortal } from "react-dom";
import { ColumnWidthOutlined, HolderOutlined, ReloadOutlined, SettingOutlined } from "@ant-design/icons";
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type DragEvent as ReactDragEvent,
  type HTMLAttributes,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";
import { l1Api, type TableColumnPref } from "../api/l1";

export interface TableColumnDef<T> {
  key: string;
  label: ReactNode;
  /** Plain text label shown in the column-settings drawer */
  titleText?: string;
  align?: "left" | "right";
  width?: number | string;
  minWidth?: number | string;
  /** If true, column cannot be hidden (e.g. checkbox or primary action) */
  locked?: boolean;
  /** Default visibility when user has no saved preference */
  defaultVisible?: boolean;
  render: (row: T, index: number) => ReactNode;
}

/**
 * Helpers handed to `renderTable` so a custom table (e.g. Ant Design Table) can
 * share the same DIY column layout: resize handles, header drag reorder and auto-fit.
 */
export interface ConfigurableTableRenderApi {
  /** Effective width of a column (user-resized width first, then the column definition). */
  widthOf: (key: string) => number | undefined;
  /** Wrap a header label with a draggable resize handle (double click = fit to content). */
  resizeTitle: (key: string, label: ReactNode) => ReactNode;
  /** Spread onto the header cell (e.g. Ant Design `onHeaderCell`) to enable drag reordering. */
  headerCellProps: (key: string) => HTMLAttributes<HTMLElement>;
  /** Fit every visible column to its content and stretch to fill the table container. */
  autoFit: () => void;
  /** Restore default column order, visibility and widths. */
  resetLayout: () => void;
}

export interface ConfigurableTableRowSelection<T> {
  selectedKeys: Array<string | number>;
  onChange: (nextKeys: Array<string | number>) => void;
  getCheckboxProps?: (row: T) => { disabled?: boolean; title?: string };
}

interface ConfigurableTableProps<T> {
  tableKey: string;
  columns: TableColumnDef<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  emptyText?: string;
  loading?: boolean;
  /** Optional fixed max height for the scroll area; defaults to the global CSS rule. */
  maxHeight?: number | string;
  onRowClick?: (row: T) => void;
  onRowDoubleClick?: (row: T) => void;
  rowClassName?: (row: T) => string;
  /** Optional fixed leftmost checkbox selection column (unaffected by column prefs). */
  rowSelection?: ConfigurableTableRowSelection<T>;
  /** Optional extra content on the left side of the column-config bar */
  settingsHost?: HTMLDivElement | null;
  toolbarExtra?: ReactNode;
  /** Override the default drag/column hint in the config bar */
  hint?: ReactNode;
  /** Default client-side page size (set 0 to disable pagination; defaults to 100). */
  defaultPageSize?: number;
  /** Enable DIY column widths: drag the header edge, double click to fit, one click auto-fit. */
  resizable?: boolean;
  /** Use the column preferences with a table that handles its own pagination. */
  renderTable?: (columns: TableColumnDef<T>[], api: ConfigurableTableRenderApi) => ReactNode;
}

const MIN_COL_WIDTH = 56;
const MAX_COL_WIDTH = 720;
const clampColWidth = (width: number) => Math.round(Math.min(MAX_COL_WIDTH, Math.max(MIN_COL_WIDTH, width)));
const widthStorageKey = (tableKey: string) => `wos.table.column-widths.${tableKey}`;

function readStoredWidths(tableKey: string): Record<string, number> {
  try {
    const parsed = JSON.parse(localStorage.getItem(widthStorageKey(tableKey)) ?? "{}");
    if (!parsed || typeof parsed !== "object") return {};
    const out: Record<string, number> = {};
    for (const [key, value] of Object.entries(parsed)) {
      if (typeof value === "number" && Number.isFinite(value)) out[key] = clampColWidth(value);
    }
    return out;
  } catch {
    return {};
  }
}

function mergePrefs<T>(defs: TableColumnDef<T>[], saved: TableColumnPref[]): TableColumnPref[] {
  const defMap = new Map(defs.map((d) => [d.key, d]));
  const seen = new Set<string>();
  const merged: TableColumnPref[] = [];

  const sortedSaved = [...saved].sort((a, b) => a.order - b.order);
  for (const s of sortedSaved) {
    const def = defMap.get(s.key);
    if (!def || seen.has(s.key)) continue;
    seen.add(s.key);
    merged.push({
      key: s.key,
      visible: def.locked ? true : s.visible,
      order: merged.length,
    });
  }

  for (const def of defs) {
    if (!seen.has(def.key)) {
      merged.push({
        key: def.key,
        visible: def.locked ? true : def.defaultVisible !== false,
        order: merged.length,
      });
    }
  }
  return merged;
}

export function ConfigurableTable<T>({
  tableKey,
  columns,
  rows,
  rowKey,
  emptyText = "暂无数据",
  loading = false,
  maxHeight,
  onRowClick,
  onRowDoubleClick,
  rowClassName,
  rowSelection,
  settingsHost,
  toolbarExtra,
  hint,
  defaultPageSize = 100,
  resizable = false,
  renderTable,
}: ConfigurableTableProps<T>) {
  const [prefs, setPrefs] = useState<TableColumnPref[]>(() => mergePrefs(columns, []));
  const columnsRef = useRef(columns);
  columnsRef.current = columns;
  const [panelOpen, setPanelOpen] = useState(false);
  const [dragKey, setDragKey] = useState<string | null>(null);
  const [dragOverKey, setDragOverKey] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(defaultPageSize);
  const wrapRef = useRef<HTMLDivElement>(null);

  // DIY column widths live in localStorage so every browser keeps its own layout
  // without needing a backend change; order/visibility stay in the saved prefs.
  const [widths, setWidths] = useState<Record<string, number>>(() => (resizable ? readStoredWidths(tableKey) : {}));
  const widthsRef = useRef(widths);
  widthsRef.current = widths;

  useEffect(() => {
    if (resizable) setWidths(readStoredWidths(tableKey));
  }, [resizable, tableKey]);

  const persistWidths = useCallback(
    (next: Record<string, number>) => {
      if (!resizable) return;
      try {
        localStorage.setItem(widthStorageKey(tableKey), JSON.stringify(next));
      } catch {
        // keep local UI state even when storage is unavailable
      }
    },
    [resizable, tableKey],
  );

  const totalPages = pageSize > 0 ? Math.max(1, Math.ceil(rows.length / pageSize)) : 1;
  const safePage = Math.min(page, totalPages);
  const startIdx = pageSize > 0 ? (safePage - 1) * pageSize : 0;
  const pagedRows = pageSize > 0 ? rows.slice(startIdx, startIdx + pageSize) : rows;

  useEffect(() => {
    setPage(1);
  }, [rows.length]);

  // Sync with backend saved preference & adapt automatically when code adds/removes columns
  useEffect(() => {
    let cancelled = false;
    l1Api
      .getTablePreference(tableKey)
      .then((res) => {
        if (!cancelled) {
          setPrefs(mergePrefs(columnsRef.current, res.columns || []));
        }
      })
      .catch(() => {
        if (!cancelled) {
          setPrefs(mergePrefs(columnsRef.current, []));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [tableKey]);

  const persistPrefs = useCallback(
    (next: TableColumnPref[]) => {
      const normalized = next.map((p, idx) => ({ ...p, order: idx }));
      setPrefs(normalized);
      setSaving(true);
      l1Api
        .saveTablePreference(tableKey, normalized)
        .catch(() => {
          // keep local UI state even if network hiccups
        })
        .finally(() => setSaving(false));
    },
    [tableKey],
  );

  const defMap = useMemo(() => new Map(columns.map((c) => [c.key, c])), [columns]);

  const orderedDefs = useMemo(
    () =>
      prefs
        .map((p) => ({ pref: p, def: defMap.get(p.key) }))
        .filter((x): x is { pref: TableColumnPref; def: TableColumnDef<T> } => Boolean(x.def)),
    [prefs, defMap],
  );

  const visibleDefs = useMemo(
    () => orderedDefs.filter((x) => x.pref.visible).map((x) => x.def),
    [orderedDefs],
  );

  const moveColumn = (fromKey: string, toKey: string) => {
    if (fromKey === toKey) return;
    const next = [...prefs];
    const fromIdx = next.findIndex((p) => p.key === fromKey);
    const toIdx = next.findIndex((p) => p.key === toKey);
    if (fromIdx < 0 || toIdx < 0) return;
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    persistPrefs(next);
  };

  const toggleVisibility = (key: string) => {
    const def = defMap.get(key);
    if (def?.locked) return;
    const visibleCount = prefs.filter((p) => p.visible).length;
    const target = prefs.find((p) => p.key === key);
    if (target?.visible && visibleCount <= 1) return;
    const next = prefs.map((p) => (p.key === key ? { ...p, visible: !p.visible } : p));
    persistPrefs(next);
  };

  const widthOf = useCallback(
    (key: string): number | undefined => {
      const saved = widths[key];
      if (typeof saved === "number") return saved;
      const def = defMap.get(key);
      return typeof def?.width === "number" ? def.width : undefined;
    },
    [widths, defMap],
  );

  // ---- DIY column width: pointer drag on the header edge -------------------
  const resizeRef = useRef<{ key: string; startX: number; startWidth: number; pointerId: number } | null>(null);

  const startResize = (event: ReactPointerEvent<HTMLSpanElement>, key: string) => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.stopPropagation();
    const th = event.currentTarget.closest("th");
    const current = Math.round(th?.getBoundingClientRect().width ?? widthOf(key) ?? 120);
    resizeRef.current = { key, startX: event.clientX, startWidth: current, pointerId: event.pointerId };
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      // pointer capture is best-effort
    }
  };

  const moveResize = (event: ReactPointerEvent<HTMLSpanElement>) => {
    const drag = resizeRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    const next = clampColWidth(drag.startWidth + event.clientX - drag.startX);
    if (widthsRef.current[drag.key] === next) return;
    setWidths((prev) => ({ ...prev, [drag.key]: next }));
  };

  const endResize = (event: ReactPointerEvent<HTMLSpanElement>) => {
    const drag = resizeRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    resizeRef.current = null;
    try {
      if (event.currentTarget.hasPointerCapture(event.pointerId)) {
        event.currentTarget.releasePointerCapture(event.pointerId);
      }
    } catch {
      // ignore
    }
    persistWidths(widthsRef.current);
  };

  // ---- DIY auto-fit: measure header + visible cell text with a canvas ------
  const measureColumnWidths = useCallback((keys: string[]): Record<string, number> => {
    const root = wrapRef.current;
    const table = root?.querySelector("table");
    if (!root || !table) return {};
    const ths = Array.from(table.querySelectorAll("thead th"));
    const keyIndex = new Map<string, number>();
    ths.forEach((th, index) => {
      const marker = th.querySelector("[data-col-key]");
      const markerKey = marker?.getAttribute("data-col-key");
      if (markerKey) keyIndex.set(markerKey, index);
    });
    const bodyRows = Array.from(table.querySelectorAll("tbody tr")).slice(0, 80);
    const sample = table.querySelector("tbody td") as HTMLElement | null;
    const font = sample ? getComputedStyle(sample).font : "12px sans-serif";
    const ctx = document.createElement("canvas").getContext("2d");
    if (ctx) ctx.font = font;
    const textWidth = (text: string) => (ctx ? ctx.measureText(text).width : text.length * 7);
    const out: Record<string, number> = {};
    for (const key of keys) {
      const index = keyIndex.get(key);
      if (index === undefined) continue;
      const th = ths[index];
      // header text + cell padding + resize handle / sort arrow room
      let needed = textWidth((th.textContent ?? "").trim()) + 44;
      for (const tr of bodyRows) {
        const td = tr.children[index] as HTMLElement | undefined;
        if (!td) continue;
        const text = (td.innerText ?? "").trim();
        if (!text) continue;
        if (td.classList.contains("ant-table-cell-ellipsis") && td.scrollWidth > td.clientWidth + 1) {
          needed = Math.max(needed, td.scrollWidth + 4);
        } else {
          const widest = Math.max(...text.split(/\n+/).map((line) => textWidth(line.trim())));
          const widgets = td.querySelectorAll("button, .ant-tag, a").length * 12;
          needed = Math.max(needed, widest + 28 + widgets);
        }
      }
      out[key] = clampColWidth(needed);
    }
    return out;
  }, []);

  const autoFitColumn = useCallback(
    (key: string) => {
      const measured = measureColumnWidths([key]);
      if (measured[key] === undefined) return;
      const next = { ...widthsRef.current, [key]: measured[key] };
      setWidths(next);
      persistWidths(next);
    },
    [measureColumnWidths, persistWidths],
  );

  function autoFitAll() {
    const keys = visibleDefs.map((def) => def.key);
    const measured = measureColumnWidths(keys);
    const next: Record<string, number> = { ...widthsRef.current, ...measured };
    const fitted = keys.filter((key) => typeof next[key] === "number");
    const total = fitted.reduce((sum, key) => sum + next[key], 0);
    const container = wrapRef.current ? Math.max(360, wrapRef.current.clientWidth - 2) : 0;
    // Stretch proportionally to fill the table viewport so no useless horizontal scroll remains.
    if (container > 0 && total > 0 && total < container) {
      const extra = container - total;
      let used = 0;
      fitted.forEach((key, index) => {
        const add = index === fitted.length - 1 ? extra - used : Math.round(extra * (next[key] / total));
        used += add;
        next[key] = clampColWidth(next[key] + add);
      });
    }
    setWidths(next);
    persistWidths(next);
  }

  function resetLayout() {
    setPrefs(mergePrefs(columnsRef.current, []));
    l1Api.resetTablePreference(tableKey).catch(() => {});
    setWidths({});
    try {
      localStorage.removeItem(widthStorageKey(tableKey));
    } catch {
      // ignore
    }
  }

  const resizeTitle = (key: string, label: ReactNode) => {
    const def = defMap.get(key);
    const name = def?.titleText || (typeof def?.label === "string" ? def.label : key);
    return (
      <span className="diy-col-title" data-col-key={key}>
        <span className="diy-col-label">{label}</span>
        <span
          role="separator"
          aria-label={`调整${name}列宽`}
          aria-orientation="vertical"
          tabIndex={0}
          className="diy-col-resize-handle"
          title="拖动调整列宽；双击自适应"
          draggable={false}
          onPointerDown={(event) => startResize(event, key)}
          onPointerMove={moveResize}
          onPointerUp={endResize}
          onPointerCancel={endResize}
          onDoubleClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            autoFitColumn(key);
          }}
          onClick={(event) => event.stopPropagation()}
          onDragStart={(event) => {
            event.preventDefault();
            event.stopPropagation();
          }}
          onKeyDown={(event) => {
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
            event.preventDefault();
            event.stopPropagation();
            const th = event.currentTarget.closest("th");
            const base = widthOf(key) ?? Math.round(th?.getBoundingClientRect().width ?? 120);
            const next = {
              ...widthsRef.current,
              [key]: clampColWidth(base + (event.key === "ArrowLeft" ? -10 : 10)),
            };
            setWidths(next);
            persistWidths(next);
          }}
        />
      </span>
    );
  };

  const headerCellProps = (key: string): HTMLAttributes<HTMLElement> => ({
    draggable: true,
    className: dragOverKey === key ? "diy-col-drag-over" : dragKey === key ? "diy-col-dragging" : undefined,
    onDragStart: (event: ReactDragEvent<HTMLElement>) => {
      event.dataTransfer.effectAllowed = "move";
      setDragKey(key);
    },
    onDragOver: (event: ReactDragEvent<HTMLElement>) => {
      event.preventDefault();
      if (dragOverKey !== key) setDragOverKey(key);
    },
    onDrop: (event: ReactDragEvent<HTMLElement>) => {
      event.preventDefault();
      if (dragKey) moveColumn(dragKey, key);
      setDragKey(null);
      setDragOverKey(null);
    },
    onDragEnd: () => {
      setDragKey(null);
      setDragOverKey(null);
    },
  });

  const renderApi: ConfigurableTableRenderApi = { widthOf, resizeTitle, headerCellProps, autoFit: autoFitAll, resetLayout };

  const defaultHint = resizable
    ? "提示：拖动表头调顺序，拖表头右缘调列宽，双击手柄自适应；列设置可自定义字段（自动保存）"
    : "提示：可直接拖动表头调整列顺序，或在右侧自定义显示字段（后端自动保存）";

  const controls = (
      <div className={settingsHost ? "inline-column-settings" : undefined}
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          padding: "6px 14px",
          borderBottom: "1px solid var(--border-hairline)",
          background: "#fafbfd",
          fontSize: "var(--wos-size-caption)",
          color: "var(--text-muted)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0 }}>
          {toolbarExtra}
          <span>{hint ?? defaultHint}</span>
        </div>
        <div style={{ position: "relative", display: "flex", alignItems: "center", gap: 6, flex: "none" }}>
          {saving && <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--brand-primary)" }}>保存中...</span>}
          {resizable && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={autoFitAll}
              title="按表头与当前内容自动计算列宽，总宽不足时铺满表格"
            >
              <ColumnWidthOutlined /> 自动调整
            </button>
          )}
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setPanelOpen((v) => !v)}
            title="自定义列顺序与显示字段"
          >
            <SettingOutlined /> 列设置 ({visibleDefs.length}/{orderedDefs.length})
          </button>

          {panelOpen && (
            <div
              className="card"
              style={{
                position: "absolute",
                right: 0,
                top: 34,
                zIndex: 50,
                width: 280,
                maxHeight: 380,
                overflowY: "auto",
                padding: 12,
                boxShadow: "var(--shadow-float)",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 8 }}>
                <strong style={{ fontSize: "var(--wos-size-body)", color: "var(--text-primary)" }}>自定义显示字段与顺序</strong>
                <button type="button" className="btn btn-sm" style={{ height: 24, fontSize: "var(--wos-size-caption)" }} onClick={resetLayout}>
                  <ReloadOutlined /> 恢复默认
                </button>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                {orderedDefs.map(({ pref, def }, idx) => (
                  <div
                    key={def.key}
                    draggable
                    onDragStart={() => setDragKey(def.key)}
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDragOverKey(def.key);
                    }}
                    onDrop={() => {
                      if (dragKey) moveColumn(dragKey, def.key);
                      setDragKey(null);
                      setDragOverKey(null);
                    }}
                    onDragEnd={() => {
                      setDragKey(null);
                      setDragOverKey(null);
                    }}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      padding: "5px 8px",
                      borderRadius: 6,
                      background: dragOverKey === def.key ? "#eff6ff" : "#f8fafc",
                      border: "1px solid var(--border-hairline)",
                      cursor: "grab",
                    }}
                  >
                    <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer", fontSize: "var(--wos-size-body)", color: "var(--text-primary)" }}>
                      <HolderOutlined style={{ color: "var(--text-subtle)" }} />
                      <input
                        type="checkbox"
                        checked={pref.visible}
                        disabled={def.locked}
                        onChange={() => toggleVisibility(def.key)}
                      />
                      <span>{def.titleText || (typeof def.label === "string" ? def.label : def.key)}</span>
                    </label>
                    <div style={{ display: "flex", gap: 2 }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 22, padding: "0 5px", fontSize: "var(--wos-size-caption)" }}
                        disabled={idx === 0}
                        onClick={() => moveColumn(def.key, orderedDefs[idx - 1].def.key)}
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        style={{ height: 22, padding: "0 5px", fontSize: "var(--wos-size-caption)" }}
                        disabled={idx === orderedDefs.length - 1}
                        onClick={() => moveColumn(def.key, orderedDefs[idx + 1].def.key)}
                      >
                        ↓
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              <div style={{ marginTop: 8, textAlign: "right" }}>
                <button type="button" className="btn btn-primary btn-sm" onClick={() => setPanelOpen(false)}>
                  完成
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
  );
  const selectedKeySet = useMemo(
    () => new Set(rowSelection?.selectedKeys ?? []),
    [rowSelection?.selectedKeys],
  );
  const selectablePageKeys = useMemo(() => {
    if (!rowSelection) return [];
    return pagedRows
      .filter((row) => !rowSelection.getCheckboxProps?.(row)?.disabled)
      .map((row) => rowKey(row));
  }, [pagedRows, rowSelection, rowKey]);
  const allPageSelected =
    selectablePageKeys.length > 0 && selectablePageKeys.every((k) => selectedKeySet.has(k));
  const somePageSelected =
    selectablePageKeys.some((k) => selectedKeySet.has(k)) && !allPageSelected;
  const headerCheckboxRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (headerCheckboxRef.current) {
      headerCheckboxRef.current.indeterminate = somePageSelected;
    }
  }, [somePageSelected]);

  const toggleAllPageRows = (checked: boolean) => {
    if (!rowSelection) return;
    const pageKeySet = new Set(selectablePageKeys);
    if (checked) {
      const merged = new Set(rowSelection.selectedKeys);
      selectablePageKeys.forEach((k) => merged.add(k));
      rowSelection.onChange(Array.from(merged));
    } else {
      rowSelection.onChange(rowSelection.selectedKeys.filter((k) => !pageKeySet.has(k)));
    }
  };

  const toggleSingleRow = (key: string | number, checked: boolean) => {
    if (!rowSelection) return;
    if (checked) {
      if (selectedKeySet.has(key)) return;
      rowSelection.onChange([...rowSelection.selectedKeys, key]);
    } else {
      rowSelection.onChange(rowSelection.selectedKeys.filter((k) => k !== key));
    }
  };

  return (
    <div ref={wrapRef} style={{ position: "relative" }}>
      {settingsHost ? createPortal(controls, settingsHost) : controls}

      {renderTable ? renderTable(visibleDefs, renderApi) : <>
      <div className="wos-table-wrap" style={maxHeight !== undefined ? { maxHeight } : undefined}>
        <table className="wos-table">
          <thead>
            <tr>
              {rowSelection && (
                <th
                  style={{ width: 38, minWidth: 38, textAlign: "center", padding: "0 6px" }}
                  onClick={(e) => e.stopPropagation()}
                >
                  <input
                    ref={headerCheckboxRef}
                    type="checkbox"
                    aria-label="全选本页可选项"
                    disabled={selectablePageKeys.length === 0}
                    checked={allPageSelected}
                    onChange={(e) => toggleAllPageRows(e.target.checked)}
                    style={{ cursor: selectablePageKeys.length === 0 ? "not-allowed" : "pointer" }}
                  />
                </th>
              )}
              {visibleDefs.map((col) => {
                const dragProps = headerCellProps(col.key);
                return (
                <th
                  key={col.key}
                  {...dragProps}
                  className={[col.align === "right" ? "align-right" : "", dragProps.className ?? ""].filter(Boolean).join(" ") || undefined}
                  style={{
                    width: resizable ? widthOf(col.key) : col.width,
                    minWidth: resizable ? undefined : col.minWidth,
                    cursor: "grab",
                    background: dragOverKey === col.key ? "#dbeafe" : undefined,
                    userSelect: "none",
                  }}
                  title="拖动表头可调整列位置"
                >
                  {resizable ? resizeTitle(col.key, col.label) : col.label}
                </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {pagedRows.map((row, rIdx) => {
              const key = rowKey(row);
              const cbProps = rowSelection?.getCheckboxProps?.(row);
              const isChecked = rowSelection ? selectedKeySet.has(key) : false;
              return (
              <tr
                key={key}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onDoubleClick={onRowDoubleClick ? () => onRowDoubleClick(row) : undefined}
                className={rowClassName ? rowClassName(row) : undefined}
              >
                {rowSelection && (
                  <td
                    style={{ width: 38, textAlign: "center", padding: "0 6px" }}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <input
                      type="checkbox"
                      aria-label={`选择行 ${String(key)}`}
                      disabled={cbProps?.disabled}
                      title={cbProps?.title}
                      checked={isChecked}
                      onChange={(e) => toggleSingleRow(key, e.target.checked)}
                      style={{ cursor: cbProps?.disabled ? "not-allowed" : "pointer" }}
                    />
                  </td>
                )}
                {visibleDefs.map((col) => (
                  <td key={col.key} className={col.align === "right" ? "align-right" : undefined}>
                    {col.render(row, startIdx + rIdx)}
                  </td>
                ))}
              </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td colSpan={Math.max(1, visibleDefs.length + (rowSelection ? 1 : 0))} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                  {loading ? "正在加载数据..." : emptyText}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {pageSize > 0 && rows.length > pageSize && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 8,
            padding: "8px 14px",
            borderTop: "1px solid var(--border-hairline)",
            fontSize: "var(--wos-size-body)",
            color: "var(--text-muted)",
          }}
        >
          <span>
            共 {rows.length.toLocaleString("zh-CN")} 条 · 第 {safePage} / {totalPages} 页
          </span>
          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
            <select
              className="wos-input"
              aria-label="每页条数"
              style={{ height: 26, padding: "0 8px", fontSize: "var(--wos-size-caption)" }}
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
            >
              <option value={50}>50 条/页</option>
              <option value={100}>100 条/页</option>
              <option value={200}>200 条/页</option>
            </select>
            <button type="button" className="btn btn-sm" disabled={safePage <= 1} onClick={() => setPage(1)}>
              首页
            </button>
            <button type="button" className="btn btn-sm" disabled={safePage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
              上一页
            </button>
            <button type="button" className="btn btn-sm" disabled={safePage >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>
              下一页
            </button>
            <button type="button" className="btn btn-sm" disabled={safePage >= totalPages} onClick={() => setPage(totalPages)}>
              末页
            </button>
          </div>
        </div>
      )}</>}
    </div>
  );
}
