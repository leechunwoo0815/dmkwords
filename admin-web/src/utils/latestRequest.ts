// utils/latestRequest.ts — 并发请求序号护栏（批 285）
// 联想搜索/抽屉翻页等场景：只允许**最后一次**请求的结果写界面，旧响应晚到直接丢弃。
export interface LatestRequest {
  begin(): number;
  isLatest(token: number): boolean;
}

export function createLatestRequest(): LatestRequest {
  let seq = 0;
  return {
    begin(): number {
      seq += 1;
      return seq;
    },
    isLatest(token: number): boolean {
      return token === seq;
    },
  };
}
