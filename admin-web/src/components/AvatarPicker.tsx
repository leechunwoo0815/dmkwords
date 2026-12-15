import { Empty } from "antd";
import PageTabs from "./PageTabs";

import manifest from "../constants/avatars.json";

/**
 * 头像选择器 v2（第两百批）：**主题套装**分组（海洋/宇宙/森林/甜点，各 8 枚）。
 *
 * 甲方原话：「现在的头像我很不满意，相似度太高了，且全是动物，缺少其他类型」——
 * 旧版是一条扁平 id 列表（24 枚 = 12 动物 × 2 配色），面板里看不出分组，也挑不出差别。
 *
 * 清单来自 `src/constants/avatars.json`（**生成物**，源 = 后端
 * `reading_circle/art_avatar.py::ITEMS/SET_ORDER`；`gen_wm15_visuals` 产出，
 * `test_avatar_library_20261130` 与后端常量对拍）。图片走 admin-web/public/avatars/，零 token。
 *
 * 旧库 id（`cat_sun` 等 24 枚）仍合法：孩子当前若是旧头像，面板顶部给一条提示，
 * 点任意新头像即切换（**不清空**，避免一点就把已有头像点掉）。
 */
type Props = {
  value?: string;
  onChange?: (v: string) => void;
  disabled?: boolean;
};

type SetPayload = { id: string; label: string; avatars: { id: string; label: string }[] };

function AvatarGrid({
  items,
  value,
  disabled,
  onChange,
}: {
  items: { id: string; label: string }[];
  value?: string;
  disabled?: boolean;
  onChange?: (v: string) => void;
}) {
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
      {items.map(({ id, label }) => {
        const active = value === id;
        return (
          <button
            key={id}
            type="button"
            title={label}
            aria-label={label}
            aria-pressed={active}
            disabled={disabled}
            // 点已选中项 = 无操作（不清空）：清空头像要走显式入口，避免误触把已有头像点没
            onClick={() => {
              if (!active) onChange?.(id);
            }}
            style={{
              width: 46,
              height: 46,
              padding: 0,
              borderRadius: "50%",
              cursor: disabled ? "not-allowed" : "pointer",
              background: "var(--color-bg-container)",
              border: active ? "2px solid var(--color-primary)" : "1px solid var(--color-border)",
              lineHeight: 0,
            }}
          >
            <img
              src={`/avatars/${id}.png`}
              alt=""
              width={38}
              height={38}
              style={{ borderRadius: "50%" }}
            />
          </button>
        );
      })}
    </div>
  );
}

export default function AvatarPicker({ value, onChange, disabled }: Props) {
  const sets: SetPayload[] = manifest.sets ?? [];
  const legacy: string[] = manifest.legacy ?? [];
  const isLegacy = !!value && legacy.includes(value);
  if (!sets.length) {
    return <Empty description="头像库未生成（python -m scripts.gen_wm15_visuals）" />;
  }

  return (
    <div>
      {isLegacy && (
        <div style={{ fontSize: 12, color: "var(--color-text-secondary)", marginBottom: 6 }}>
          当前使用旧版头像 <code>{value}</code>（仍可用）—— 选下面任意一枚即可换成新头像
        </div>
      )}
      <PageTabs
        size="small"
        items={sets.map((s) => ({
          key: s.id,
          label: `${s.label}（${s.avatars.length}）`,
          children: (
            <AvatarGrid items={s.avatars} value={value} disabled={disabled} onChange={onChange} />
          ),
        }))}
      />
    </div>
  );
}
