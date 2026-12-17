// utils/bookQuery.ts — 书目列表/导出的日期筛选参数（批 293 / P2-10）
//
// P0-11（S631）：已删除 tab 只看删除时间；其它 tab 隐藏的录入日期筛选不得被带进请求
// （列表与导出共用这一份构造，避免两处各写一份漂移）。
export interface DateFormatterLike {
  format: (fmt: string) => string;
}

export type DateRangeLike = readonly [DateFormatterLike | null, DateFormatterLike | null] | null | undefined;

export function bookDateFilterParams(
  tab: string,
  createdRange: DateRangeLike,
  deletedRange: DateRangeLike,
): {
  created_from: string | undefined;
  created_to: string | undefined;
  deleted_from: string | undefined;
  deleted_to: string | undefined;
} {
  const deleted = tab === "deleted";
  return {
    created_from: deleted ? undefined : createdRange?.[0]?.format("YYYY-MM-DD"),
    created_to: deleted ? undefined : createdRange?.[1]?.format("YYYY-MM-DD"),
    deleted_from: deleted ? deletedRange?.[0]?.format("YYYY-MM-DD") : undefined,
    deleted_to: deleted ? deletedRange?.[1]?.format("YYYY-MM-DD") : undefined,
  };
}
