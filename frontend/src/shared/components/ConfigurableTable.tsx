import { createPortal } from "react-dom";
import { HolderOutlined, ReloadOutlined, SettingOutlined } from "@ant-design/icons";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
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
  /** Optional extra content on the left side of the column-config bar */
  settingsHost?: HTMLDivElement | null;
  toolbarExtra?: ReactNode;
  /** Override the default drag/column hint in the config bar */
  hint?: ReactNode;
  /** Default client-side page size (set 0 to disable pagination; defaults to 100). */
  defaultPageSize?: number;
  /** Use the column preferences with a table that handles its own pagination. */
  renderTable?: (columns: TableColumnDef<T>[]) => ReactNode;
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
  settingsHost,
  toolbarExtra,
  hint,
  defaultPageSize = 100,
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

  const handleReset = () => {
    setPrefs(mergePrefs(columns, []));
    l1Api.resetTablePreference(tableKey).catch(() => {});
  };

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
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          {toolbarExtra}
          <span>{hint ?? "提示：可直接拖动表头调整列顺序，或在右侧自定义显示字段（后端自动保存）"}</span>
        </div>
        <div style={{ position: "relative", display: "flex", alignItems: "center", gap: 6 }}>
          {saving && <span style={{ fontSize: "var(--wos-size-caption)", color: "var(--brand-primary)" }}>保存中...</span>}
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
                <button type="button" className="btn btn-sm" style={{ height: 24, fontSize: "var(--wos-size-caption)" }} onClick={handleReset}>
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
  return (
    <div style={{ position: "relative" }}>
      {settingsHost ? createPortal(controls, settingsHost) : controls}

      {renderTable ? renderTable(visibleDefs) : <>
      <div className="wos-table-wrap" style={maxHeight !== undefined ? { maxHeight } : undefined}>
        <table className="wos-table">
          <thead>
            <tr>
              {visibleDefs.map((col) => (
                <th
                  key={col.key}
                  draggable
                  onDragStart={() => setDragKey(col.key)}
                  onDragOver={(e) => {
                    e.preventDefault();
                    setDragOverKey(col.key);
                  }}
                  onDrop={() => {
                    if (dragKey) moveColumn(dragKey, col.key);
                    setDragKey(null);
                    setDragOverKey(null);
                  }}
                  onDragEnd={() => {
                    setDragKey(null);
                    setDragOverKey(null);
                  }}
                  className={col.align === "right" ? "align-right" : undefined}
                  style={{
                    width: col.width,
                    minWidth: col.minWidth,
                    cursor: "grab",
                    background: dragOverKey === col.key ? "#dbeafe" : undefined,
                    userSelect: "none",
                  }}
                  title="拖动表头可调整列位置"
                >
                  {col.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pagedRows.map((row, rIdx) => (
              <tr
                key={rowKey(row)}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onDoubleClick={onRowDoubleClick ? () => onRowDoubleClick(row) : undefined}
                className={rowClassName ? rowClassName(row) : undefined}
              >
                {visibleDefs.map((col) => (
                  <td key={col.key} className={col.align === "right" ? "align-right" : undefined}>
                    {col.render(row, startIdx + rIdx)}
                  </td>
                ))}
              </tr>
            ))}
            {rows.length === 0 && (
              <tr>
                <td colSpan={Math.max(1, visibleDefs.length)} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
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
