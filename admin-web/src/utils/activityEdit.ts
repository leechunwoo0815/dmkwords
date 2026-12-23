// utils/activityEdit.ts — 活动编辑模式判据（批 307）
//
// 活动生命周期与可编辑范围：
// - none：已取消活动全部只读；
// - full：已发布且尚未开始，可编辑全部白名单字段（activity_type 仍由表单/后端禁止修改）；
// - content：已开始或已结束，只允许维护展示内容（标题/活动介绍/封面/图文详情）；
//   进行中（published + 已开始）还允许延长 end_at（只能向后延且晚于当前时间）；
//   已结束不再改结束时间；时间/地点/名额/费用/报名设置继续锁定。
export type ActivityEditMode = "none" | "full" | "content";

export function activityEditMode(
  a: { status: string; start_at: string },
  now: number = Date.now(),
): ActivityEditMode {
  if (a.status === "cancelled") return "none";
  const start = Date.parse(a.start_at);
  if (!Number.isFinite(start)) return "content";
  const started = start <= now;
  if (a.status === "published" && !started) return "full";
  return "content";
}

export function canExtendActivityEnd(
  a: { status: string; start_at: string },
  now: number = Date.now(),
): boolean {
  if (a.status !== "published") return false;
  const start = Date.parse(a.start_at);
  return Number.isFinite(start) && start <= now;
}
