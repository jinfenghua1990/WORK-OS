import { PlusOutlined, StarFilled, StarOutlined } from "@ant-design/icons";
import { Button, Input, Space, Tag, Tooltip } from "antd";
import { useEffect, useState } from "react";

export type FilterPresetValues = Record<string, string | number | undefined | null>;

export interface FilterPreset<T extends FilterPresetValues = FilterPresetValues> {
  id: string;
  label: string;
  values: T;
  builtin?: boolean;
}

interface FilterPresetsBarProps<T extends FilterPresetValues> {
  storageKey: string;
  builtinPresets: FilterPreset<T>[];
  current: T;
  onApply: (values: T) => void;
  onNotify?: (message: string) => void;
}

function normVal(v: unknown): string {
  if (v === undefined || v === null || v === "") return "";
  return String(v);
}

function isMatch<T extends FilterPresetValues>(current: T, presetValues: T): boolean {
  const keys = Array.from(new Set([...Object.keys(current), ...Object.keys(presetValues)]));
  return keys.every((k) => normVal(current[k]) === normVal(presetValues[k]));
}

export function FilterPresetsBar<T extends FilterPresetValues>({
  storageKey,
  builtinPresets,
  current,
  onApply,
  onNotify,
}: FilterPresetsBarProps<T>) {
  const [customPresets, setCustomPresets] = useState<FilterPreset<T>[]>(() => {
    try {
      const raw = localStorage.getItem(storageKey);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch {
      return [];
    }
  });
  const [adding, setAdding] = useState(false);
  const [draftName, setDraftName] = useState("");

  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(customPresets));
    } catch {
      // ignore storage errors
    }
  }, [storageKey, customPresets]);

  const allPresets = [...builtinPresets, ...customPresets];

  const handleSave = () => {
    const name = draftName.trim();
    if (!name) return;
    const item: FilterPreset<T> = {
      id: `custom-${Date.now()}`,
      label: name,
      values: { ...current },
      builtin: false,
    };
    setCustomPresets((prev) => [...prev, item]);
    setDraftName("");
    setAdding(false);
    onNotify?.(`已保存筛选方案「${name}」`);
  };

  const handleDelete = (id: string, label: string) => {
    setCustomPresets((prev) => prev.filter((p) => p.id !== id));
    onNotify?.(`已删除筛选方案「${label}」`);
  };

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 6,
        flexWrap: "wrap",
        padding: "5px 0 2px",
        fontSize: 12,
      }}
    >
      <span style={{ color: "var(--text-muted)", display: "inline-flex", alignItems: "center", gap: 4, marginRight: 2 }}>
        <StarOutlined /> 常用方案：
      </span>
      <Space size={[4, 4]} wrap>
        {allPresets.map((preset) => {
          const active = isMatch(current, preset.values);
          return (
            <Tag
              key={preset.id}
              color={active ? "blue" : "default"}
              closable={!preset.builtin}
              onClose={(e) => {
                e.preventDefault();
                e.stopPropagation();
                handleDelete(preset.id, preset.label);
              }}
              onClick={() => onApply(preset.values)}
              style={{
                cursor: "pointer",
                marginInlineEnd: 0,
                userSelect: "none",
                borderStyle: active ? "solid" : undefined,
              }}
            >
              {active && <StarFilled style={{ marginRight: 3, fontSize: 10 }} />}
              {preset.label}
            </Tag>
          );
        })}
      </Space>
      {adding ? (
        <Space size={4}>
          <Input
            size="small"
            autoFocus
            placeholder="输入方案名称，回车保存"
            style={{ width: 165 }}
            value={draftName}
            onChange={(e) => setDraftName(e.target.value)}
            onPressEnter={handleSave}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setAdding(false);
                setDraftName("");
              }
            }}
          />
          <Button size="small" type="primary" disabled={!draftName.trim()} onClick={handleSave}>
            保存
          </Button>
          <Button
            size="small"
            onClick={() => {
              setAdding(false);
              setDraftName("");
            }}
          >
            取消
          </Button>
        </Space>
      ) : (
        <Tooltip title="把当前筛选条件保存为常用方案（保存在本浏览器）">
          <Button
            size="small"
            type="dashed"
            icon={<PlusOutlined />}
            style={{ height: 22, paddingInline: 8, fontSize: 12 }}
            onClick={() => setAdding(true)}
          >
            保存当前筛选
          </Button>
        </Tooltip>
      )}
    </div>
  );
}
