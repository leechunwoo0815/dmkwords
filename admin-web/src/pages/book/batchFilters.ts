// 图书批量上下架的筛选参数构造（批 312）——与图书列表 load/export 同源同义。
import type { BookBulkFilter } from "../../api/catalog";

export interface ResourceFilterValue {
  hasCover: boolean;
  hasAudio: boolean;
  hasQuiz: boolean;
}

export interface BookBulkFilterState {
  tab: string;
  keyword: string;
  grade: string;
  topic: string;
  arBand: string;
  lexileBand: string;
  hasCover: boolean;
  hasAudio: boolean;
  hasQuiz: boolean;
  dates: {
    created_from?: string;
    created_to?: string;
    deleted_from?: string;
    deleted_to?: string;
  };
}

export function buildBookBulkFilters(state: BookBulkFilterState): BookBulkFilter {
  const { tab, dates } = state;
  return {
    keyword: state.keyword || undefined,
    ar_pending: tab === "ar",
    status: tab === "on" ? 1 : tab === "off" ? 0 : undefined,
    no_cover: tab === "no_cover",
    no_audio: tab === "no_audio",
    quiz_incomplete: tab === "quiz_incomplete",
    has_cover: state.hasCover,
    has_audio: state.hasAudio,
    has_quiz: state.hasQuiz,
    lexile_pending: tab === "lexile_pending",
    lexile_invalid: false,
    lexile_todo: tab === "lexile_todo",
    ar_irregular: tab === "ar_irregular",
    grade: state.grade || undefined,
    topic: state.topic || undefined,
    ar_band: state.arBand || undefined,
    lexile_band: state.lexileBand || undefined,
    created_from: dates.created_from,
    created_to: dates.created_to,
    deleted_from: dates.deleted_from,
    deleted_to: dates.deleted_to,
  };
}
