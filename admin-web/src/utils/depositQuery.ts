// utils/depositQuery.ts — 押金列表与台账导出共用的筛选参数（批 293 / P2-10）
//
// S692（P0-12）：列表与导出必须使用同一套 child_id / status / keyword 筛选；
// 抽成纯函数后由单测钉住「列表与导出参数逐项一致」。
export function depositFilterParams(opts: {
  keyword?: string;
  childId?: number;
  status?: string;
}): { keyword: string | undefined; child_id: number | undefined; status: string | undefined } {
  return {
    keyword: opts.keyword || undefined,
    child_id: opts.childId,
    status: opts.status || undefined,
  };
}
