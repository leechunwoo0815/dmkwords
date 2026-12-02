// utils/refundCenterBadge.ts — 侧边栏「退款中心」徽标的唯一计算口径（S1，2026-12-01）
//
// 甲方现场：管理端代发起退款后，退款中心页显示待审 1，但左侧导航没有红点。
// 根因是**计数与列表不同源**：徽标原先取 `todo-counts.refund_pending`（管理待办通知表，
// 只统计"家长端申请"落下的通知），而页面列表读 `RefundRequest` 业务表；管理端代发起、
// 退会结算、转让/联动押金自动生单都不发通知 ⇒ 通知表 0、业务表 1。
//
// 现在徽标直接复用退款中心页面同一份数据 `/api/admin/refund-center/counts`
// （业务表 GROUP BY，与列表同表同过滤），徽标 = 列表待审数，结构性对齐。
//
// 口径：R6（20260907 甲方）——退款待审 + 转让待审；**退会不计**（退会在退款中心有独立 tab）。
// U10 禁假 0：counts 未加载/拉取失败返回 null，调用方不得渲染成 0。
import type { RefundCenterCounts } from "../api/refunds";

export function refundCenterBadgeValue(
  counts: Pick<RefundCenterCounts, "refund" | "transfer"> | null,
): number | null {
  if (!counts) return null;
  return (counts.refund?.pending ?? 0) + (counts.transfer?.pending ?? 0);
}
