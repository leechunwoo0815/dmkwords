// utils/requestRace.ts — 管理端并发请求的「当前序号 + 目标」判据（批 293 / P2-10）
//
// 原先这些判定散落在页面条件里、靠读源码字符串守护；抽成纯函数后可直接单测：
//   · 只有序号仍是最新（期间没有新选择/新请求）才允许落结果；
//   · refresh 这类后台刷新还要求当前目标仍是发起时那个孩子/退款单。
export function isCurrentSeq(requestSeq: number, currentSeq: number): boolean {
  return requestSeq === currentSeq;
}

export function isCurrentSeqAndTarget(
  requestSeq: number,
  currentSeq: number,
  expectedTarget: number | string | null | undefined,
  actualTarget: number | string | null | undefined,
): boolean {
  if (expectedTarget === null || expectedTarget === undefined) return false;
  return requestSeq === currentSeq && expectedTarget === actualTarget;
}
