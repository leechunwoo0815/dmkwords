// 孩子档案筛选区（批 279）— 从 MemberManage 抽出（该页已贴 800 行）
//
// 组成：我的视图（SavedViews）+ 快捷筛选胶囊 + 关键词搜索 + 会员状态下拉。
// 状态仍由父页持有；这里只把"用户意图"归并成 onPatch，避免父页重复写重置逻辑。
import { Input, Select, Space } from "antd";

import FilterChips from "../../components/FilterChips";
import type { AttentionCounts } from "../../api/members";
import { MEMBER_LABEL } from "./memberMeta";
import { ChildrenSavedViews } from "./MemberViews";

export interface ChildrenFilters {
  keyword: string;
  status?: string;
  expiringDays?: number;
  missingProfile: boolean;
  /** 归档与已删除是互斥视图：同一列表只切一个（批 281） */
  archived: "exclude" | "only";
  deleted: "exclude" | "only";
}

export default function ChildrenToolbar({
  value,
  attention,
  onPatch,
}: {
  value: ChildrenFilters;
  attention: AttentionCounts | null;
  onPatch: (next: ChildrenFilters) => void;
}) {
  const patch = (p: Partial<ChildrenFilters>) => onPatch({ ...value, ...p });

  const quickKey = value.deleted === "only"
    ? "deleted"
    : value.missingProfile
      ? "missing"
      : value.expiringDays === 7
        ? "expiring"
        : value.status === "pending_evaluation"
          ? "pending"
          : value.archived === "only"
            ? "archived"
            : "all";

  return (
    <>
      <div style={{ marginBottom: 8 }}>
        <ChildrenSavedViews
          keyword={value.keyword}
          status={value.status}
          expiringDays={value.expiringDays}
          missingProfile={value.missingProfile}
          archived={value.archived}
          deleted={value.deleted}
          onApply={(p) =>
            onPatch({
              keyword: p.keyword,
              status: p.status,
              expiringDays: p.expiringDays,
              missingProfile: p.missingProfile,
              archived: p.archived,
              deleted: p.deleted,
            })
          }
        />
        <FilterChips
          label="快捷筛选："
          value={quickKey}
          onChange={(key) => {
            const base: ChildrenFilters = {
              keyword: value.keyword,
              status: undefined,
              expiringDays: undefined,
              missingProfile: false,
              archived: "exclude",
              deleted: "exclude",
            };
            if (key === "pending") base.status = "pending_evaluation";
            if (key === "expiring") base.expiringDays = 7;
            if (key === "missing") base.missingProfile = true;
            if (key === "archived") base.archived = "only";
            if (key === "deleted") base.deleted = "only";
            onPatch(base);
          }}
          options={[
            { key: "all", label: "全部" },
            { key: "pending", label: "待评估", count: attention ? attention.pending_evaluation : null },
            { key: "expiring", label: "7 天内到期", count: attention ? attention.expiring_7d : null },
            {
              key: "missing",
              label: "资料缺失",
              count: attention ? attention.missing_profile : null,
              title: "生日或性别未填；列表行内会标注具体缺哪项",
            },
            { key: "archived", label: "已归档", count: attention ? attention.archived : null },
            {
              key: "deleted",
              label: "已删除",
              count: attention ? attention.deleted : null,
              title: "软删的孩子；可在此恢复（不删历史数据）",
            },
          ]}
        />
      </div>
      <Space style={{ marginBottom: 12 }}>
        <Input.Search
          key={value.keyword}
          placeholder="孩子姓名 / 英文名 / 家长手机号"
          allowClear
          style={{ width: 260 }}
          defaultValue={value.keyword}
          onChange={(e) => {
            if (e.target.value === "") patch({ keyword: "" });
          }}
          onSearch={(v) => patch({ keyword: v })}
        />
        <Select
          placeholder="会员状态"
          allowClear
          style={{ width: 130 }}
          value={value.status}
          onChange={(v) => patch({ status: v || undefined })}
          options={[
            { value: "", label: "全部" },
            ...Object.entries(MEMBER_LABEL).map(([val, label]) => ({ value: val, label })),
          ]}
        />
      </Space>
    </>
  );
}
