// 图书管理·资源正向筛选（批 310）：从 BookManage 抽出，避免逼近 800 行红线。
// 批 312 修正：三项改为与「快捷筛选」一致的圆角胶囊按钮（不再用方形 Checkbox）。
import type { ResourceFilterValue } from "./batchFilters";

export type { ResourceFilterValue };

const ITEMS: Array<{ key: keyof ResourceFilterValue; label: string }> = [
  { key: "hasCover", label: "已传封面" },
  { key: "hasAudio", label: "已传音频" },
  { key: "hasQuiz", label: "已有测验题" },
];

export default function ResourceFilters({
  value,
  onChange,
}: {
  value: ResourceFilterValue;
  onChange: (next: ResourceFilterValue) => void;
}) {
  return (
    <div className="chip-tabs resource-filter-chips" role="group" aria-label="资源筛选">
      <span className="chip-tabs__label">资源筛选：</span>
      {ITEMS.map((item) => {
        const active = value[item.key];
        return (
          <button
            key={item.key}
            type="button"
            aria-pressed={active}
            className={`chip-tabs__item${active ? " chip-tabs__item--active" : ""}`}
            onClick={() => onChange({ ...value, [item.key]: !active })}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}
