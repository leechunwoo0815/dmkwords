// 会员管理的两个筛选视图入口（批 279）— 从 MemberManage 抽出（该页已贴 800 行）
import SavedViews, { type ViewParams } from "../../components/SavedViews";
import { EMPTY_ORDER_FILTER, type OrderFilterState } from "./OrderFilters";

export function ChildrenSavedViews({
  keyword,
  status,
  expiringDays,
  missingProfile,
  archived,
  deleted,
  onApply,
}: {
  keyword: string;
  status?: string;
  expiringDays?: number;
  missingProfile: boolean;
  archived: "exclude" | "only";
  deleted: "exclude" | "only";
  onApply: (p: {
    keyword: string;
    status?: string;
    expiringDays?: number;
    missingProfile: boolean;
    archived: "exclude" | "only";
    deleted: "exclude" | "only";
  }) => void;
}) {
  return (
    <SavedViews
      pageKey="children"
      current={{
        keyword: keyword || undefined,
        status,
        expiring_days: expiringDays,
        missing_profile: missingProfile || undefined,
        archived,
        deleted,
      }}
      onApply={(p: ViewParams) =>
        onApply({
          keyword: typeof p.keyword === "string" ? p.keyword : "",
          status: typeof p.status === "string" ? p.status : undefined,
          expiringDays: typeof p.expiring_days === "number" ? p.expiring_days : undefined,
          missingProfile: Boolean(p.missing_profile),
          archived: p.archived === "only" ? "only" : "exclude",
          deleted: p.deleted === "only" ? "only" : "exclude",
        })
      }
    />
  );
}

export function OrdersSavedViews({
  filter,
  onApply,
}: {
  filter: OrderFilterState;
  onApply: (next: OrderFilterState) => void;
}) {
  return (
    <SavedViews
      pageKey="orders"
      current={{ ...filter }}
      onApply={(p: ViewParams) =>
        // 以空筛选为底：视图没存的键必须恢复“不限”，不能沿用当前值
        // （例如保存时没选孩子，应用后不该继续只看当前选中的孩子）
        onApply({ ...EMPTY_ORDER_FILTER, ...(p as Partial<OrderFilterState>) })
      }
    />
  );
}
