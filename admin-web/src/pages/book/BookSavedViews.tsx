// 图书管理的筛选视图入口（批 279b）— 上线验收发现图书页漏接
//
// `BookManage` 已 798 行，所以日期区间仍以 Dayjs 传入/回传，序列化只在本组件做；
// 页面侧只挂一行，避免把视图参数映射塞进 god file。
import dayjs, { type Dayjs } from "dayjs";

import SavedViews, { type ViewParams } from "../../components/SavedViews";

export interface BookViewFilters {
  tab: string;
  keyword: string;
  grade: string;
  topic: string;
  arBand: string;
  lexileBand: string;
  hasCover: boolean;
  hasAudio: boolean;
  hasQuiz: boolean;
  dateRange: [Dayjs | null, Dayjs | null] | null;
  deletedRange: [Dayjs | null, Dayjs | null] | null;
}

function rangeOf(from: unknown, to: unknown): [Dayjs | null, Dayjs | null] | null {
  const f = typeof from === "string" ? from : "";
  const t = typeof to === "string" ? to : "";
  if (!f && !t) return null;
  return [f ? dayjs(f) : null, t ? dayjs(t) : null];
}

export default function BookSavedViews({
  current,
  onApply,
}: {
  current: BookViewFilters;
  onApply: (next: BookViewFilters) => void;
}) {
  return (
    <SavedViews
      pageKey="books"
      current={{
        tab: current.tab !== "all" ? current.tab : undefined,
        keyword: current.keyword || undefined,
        grade: current.grade || undefined,
        topic: current.topic || undefined,
        ar_band: current.arBand || undefined,
        lexile_band: current.lexileBand || undefined,
        has_cover: current.hasCover || undefined,
        has_audio: current.hasAudio || undefined,
        has_quiz: current.hasQuiz || undefined,
        created_from: current.dateRange?.[0]?.format("YYYY-MM-DD"),
        created_to: current.dateRange?.[1]?.format("YYYY-MM-DD"),
        deleted_from: current.deletedRange?.[0]?.format("YYYY-MM-DD"),
        deleted_to: current.deletedRange?.[1]?.format("YYYY-MM-DD"),
      }}
      onApply={(p: ViewParams) =>
        onApply({
          tab: typeof p.tab === "string" ? p.tab : "all",
          keyword: typeof p.keyword === "string" ? p.keyword : "",
          grade: typeof p.grade === "string" ? p.grade : "",
          topic: typeof p.topic === "string" ? p.topic : "",
          arBand: typeof p.ar_band === "string" ? p.ar_band : "",
          lexileBand: typeof p.lexile_band === "string" ? p.lexile_band : "",
          hasCover: p.has_cover === true || p.has_cover === "true",
          hasAudio: p.has_audio === true || p.has_audio === "true",
          hasQuiz: p.has_quiz === true || p.has_quiz === "true",
          dateRange: rangeOf(p.created_from, p.created_to),
          deletedRange: rangeOf(p.deleted_from, p.deleted_to),
        })
      }
    />
  );
}
