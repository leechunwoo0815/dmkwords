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

/** 批 313：编辑弹窗回填活动真实类型（不能沿用创建默认「读书会」）。 */
export function activityEditType(a: { activity_type: string }): string {
  return a.activity_type;
}

export function canExtendActivityEnd(
  a: { status: string; start_at: string },
  now: number = Date.now(),
): boolean {
  if (a.status !== "published") return false;
  const start = Date.parse(a.start_at);
  return Number.isFinite(start) && start <= now;
}

export type ActivityDisplayStatus = "报名中" | "进行中" | "已结束" | "已取消";

/** 列表/详情状态展示：`published` 按开始时间细分——未开始「报名中」、已开始「进行中」；
 *  `finished`/`cancelled` 用终态文案。时间非法按已开始处理（与编辑模式安全口径一致）。 */
export function activityStatusLabel(
  a: { status: string; start_at: string },
  now: number = Date.now(),
): ActivityDisplayStatus {
  if (a.status === "cancelled") return "已取消";
  if (a.status === "finished") return "已结束";
  const start = Date.parse(a.start_at);
  if (Number.isFinite(start) && start > now) return "报名中";
  return "进行中";
}

/** 批 310：四种状态用互不相同的颜色（原先报名中/已结束/进行中集中在蓝绿灰）。 */
export function activityStatusColor(label: ActivityDisplayStatus): string {
  if (label === "报名中") return "green";
  if (label === "进行中") return "orange";
  if (label === "已结束") return "default";
  return "red";
}
