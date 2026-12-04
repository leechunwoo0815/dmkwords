// 会员域共用文案与门禁（第两百一十一批：从 MemberManage.tsx 抽出）
//
// 三个 tab 的列定义、弹窗标题与徽标都要用同一份标签/颜色，放在这里避免"改一处漏两处"。
// `archiveAccessAllowed` 与后端 `Child.is_active_member` 同口径（评估报告 / 阅读档案门禁）。
import dayjs from "dayjs";

import type { Child } from "../../api/members";

export const MEMBER_LABEL: Record<string, string> = {
  none: "未入会",
  observation: "观察期",
  pending_evaluation: "待评估",
  formal: "正式会员",
  expired: "已过期",
  withdrawn: "已退会",
};

export const MEMBER_COLOR: Record<string, string> = {
  none: "default",
  observation: "blue",
  pending_evaluation: "orange",
  formal: "green",
  expired: "red",
  withdrawn: "default",
};

/**
 * 评估报告 / 阅读档案门禁（与后端 `Child.is_active_member` 同口径，第一百九十五批）。
 *
 * 放行：观察期、待评估、未到期的正式会员；禁止：未入会 / 已过期 / 已退会。
 * 后端在 service 层同样拦（`ensure_member_archive_access`），这里只是让按钮"看得见不可点"。
 */
export function archiveAccessAllowed(r: Child): boolean {
  if (r.member_status === "observation" || r.member_status === "pending_evaluation") return true;
  if (r.member_status !== "formal") return false;
  return !!r.member_expire && r.member_expire >= dayjs().format("YYYY-MM-DD");
}

export const ORDER_TYPE_LABEL: Record<string, string> = {
  first_activity_fee: "首场亲子活动",
  observation_fee: "观察期会员费",
  formal_fee: "正式年费",
  activity_fee: "活动费",
  deposit: "押金",
  deposit_supplement: "押金补缴",
  custom: "自定义",
};

export const ORDER_STATUS_LABEL: Record<string, string> = {
  pending_payment: "待支付",
  pending_manual_confirm: "待人工确认",
  paid: "已支付",
  cancelled: "已取消",
  refunded: "已退款",
};
