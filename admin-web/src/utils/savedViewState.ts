// utils/savedViewState.ts — 默认视图“本次页面生命周期只应用一次”的跨挂载记录（批 285）
// 会员页按 tab 条件渲染 SavedViews，切换 tab 会重挂组件；若把已应用状态放 useRef，
// 每次切回来都会重新套用默认视图，覆盖用户当前筛选。这里按 账号:pageKey 记在模块级；
// 整页刷新（模块重新加载）或换账号会重新应用一次。
const applied = new Set<string>();

export function claimDefaultViewApplication(
  adminId: number | string | null | undefined,
  pageKey: string,
): boolean {
  const key = `${adminId ?? "anon"}:${pageKey}`;
  if (applied.has(key)) return false;
  applied.add(key);
  return true;
}

export function resetSavedViewStateForTests(): void {
  applied.clear();
}
