// 子级筛选标签（批 276）— 待办 chip / 快捷视图 chip 的统一实现
//
// 与主标签页（`PageTabs`，矩形 card 页签）刻意用**不同形状**：这里是圆角胶囊、字号更小、
// 选中是实心主色。目标是"一眼分清层级"：主标签切成大块功能区，子标签是同一区内的筛选条件。
import type { ReactNode } from "react";

export interface FilterChipOption {
  key: string;
  label: ReactNode;
  /** 右对齐的计数；null/undefined 显示「—」（未知不冒充 0） */
  count?: number | string | null;
  disabled?: boolean;
  title?: string;
}

export default function FilterChips({
  label,
  options,
  value,
  onChange,
  className,
}: {
  /** 左侧说明，如「待办：」「快捷视图：」 */
  label?: ReactNode;
  options: FilterChipOption[];
  /** 当前选中项 key（可空 = 都不选） */
  value?: string;
  onChange: (key: string) => void;
  className?: string;
}) {
  return (
    <div className={["chip-tabs", className].filter(Boolean).join(" ")}>
      {label != null && <span className="chip-tabs__label">{label}</span>}
      {options.map((opt) => {
        const active = value === opt.key;
        return (
          <button
            key={opt.key}
            type="button"
            title={opt.title}
            disabled={opt.disabled}
            aria-pressed={active}
            className={`chip-tabs__item${active ? " chip-tabs__item--active" : ""}`}
            onClick={() => onChange(opt.key)}
          >
            <span>{opt.label}</span>
            {opt.count !== undefined && (
              <span className="chip-tabs__count">{opt.count ?? "—"}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
