// utils/alertDetail.ts — 运维告警展开行详情（批 293 / P2-10）
//
// 原先只有源码字符串断言 `expandable={{` / `JSON.stringify(record.detail`；
// 把「哪些项可展开 / 展开后显示什么」抽成纯函数，可单测正反例。
export function hasAlertDetail(detail: Record<string, unknown> | null | undefined): boolean {
  return Boolean(detail && Object.keys(detail).length > 0);
}

export function formatAlertDetail(detail: Record<string, unknown> | null | undefined): string {
  return JSON.stringify(detail ?? {}, null, 2);
}
