// 通知中心的场景表、关联对象路由与单元格渲染（第两百一十二批：从 Notifications.tsx 抽出）
//
// 两张场景表必须与后端常量逐一对齐（`backend/common/admin_notification_models.AdminNotification`
// 18 个场景 + 里程碑知会），改后端场景常量时**必须同步这里**——`tests/unit/test_audit8_e4_admin_scenes_20261020.py` 钉住。
import { Tag } from "antd";

import type { AdminNotification } from "../../api/admin";

export const SCENE_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "全部场景" },
  { value: "money.order_paid", label: "付款成功" },
  { value: "money.refund_result", label: "退款审核结果" },
  { value: "money.refund_received", label: "退款到账" },
  { value: "money.refund_failed", label: "退款失败" },
  { value: "money.deposit_paid", label: "押金缴纳/补缴" },
  { value: "borrow.success", label: "借书成功" },
  { value: "borrow.returned", label: "还书成功" },
  { value: "borrow.due_remind", label: "借阅到期提醒" },
  { value: "borrow.overdue", label: "图书已逾期" },
  { value: "reading.quiz_result", label: "测验成绩" },
  { value: "reading.milestone", label: "达成里程碑" },
  { value: "reading.level_up", label: "等级升级" },
  { value: "member.expire_remind", label: "会员到期提醒" },
  { value: "member.withdraw_result", label: "退会审核结果" },
  { value: "activity.enroll", label: "活动报名成功" },
  { value: "activity.remind", label: "活动开始提醒" },
  { value: "activity.cancel", label: "活动取消" },
  { value: "reservation.expiring", label: "预约即将到期" },
  { value: "reservation.released", label: "预约已释放" },
  { value: "report.generated", label: "报告生成" },
  { value: "other.evaluation_uploaded", label: "评估报告上传" },
  { value: "other.transfer_result", label: "权益转让审核" },
];

// G9（2026-10-13）：里程碑达成是**知会**（馆员线下表扬/朋友圈/颁奖候选），不是待审事项——
// 后端 `NOTICE_SCENES` 已把它从待办墙默认名单里摘出去，这里给它一个**独立视图**（第三个下拉项），
// 免得混在"待处理/已处理"里看着乱（用户 2026-10-13 明确要求分开）。
export const MILESTONE_SCENE = "admin.milestone_achieved";

// WM13 管理待办事项类型。
//
// P2-59（2026-10-20 第八轮）：原先只列 7 个（6 场景 + 里程碑），而
// `backend/common/admin_notification_models.AdminNotification` 里有 **18 个**场景 →
// 另外 10 个场景的通知在待办墙里**筛不出来**、且场景列显示**裸英文**（如
// `admin.pending_evaluation`），运营看不懂。现在与后端常量**逐一对齐**（含 2 个超时类）。
// 改后端场景常量时**必须同步这里**（`tests/unit/test_audit8_e4_admin_scenes_20261020.py` 钉住）。
export const ADMIN_SCENE_OPTIONS: { value: string; label: string }[] = [
  { value: "", label: "全部事项" },
  { value: "admin.refund_apply", label: "退款申请" },
  { value: "admin.withdrawal_apply", label: "退会申请" },
  { value: "admin.transfer_apply", label: "权益转让" },
  { value: "admin.activity_batch_refund", label: "活动批量退款" },
  { value: "admin.transfer_expiring", label: "转让临近超时" },
  { value: "admin.refund_execute_failed", label: "退款执行失败" },
  // ↓ P2-59 补齐的 10 个（后端有、前端原先没有）
  { value: "admin.activity_enroll_manual", label: "活动报名待确认" },
  { value: "admin.member_follow_up", label: "会员跟进" },
  { value: "admin.activity_order_voided", label: "活动订单作废" },
  { value: "admin.copy_damage_compensation", label: "副本损坏赔偿" },
  { value: "admin.payment_anomaly", label: "支付异常留痕" },
  { value: "admin.pending_evaluation", label: "待评估跟进" },
  { value: "admin.deposit_settle", label: "押金结清" },
  { value: "admin.reservation_exception", label: "预约转异常" },
  { value: "admin.refund_review_timeout", label: "退款审核超时" },
  { value: "admin.withdrawal_review_timeout", label: "退会审核超时" },
  { value: MILESTONE_SCENE, label: "里程碑达成" },
];

// 关联对象中文标签 + 管理端跳转路由（N1：order/activity/report 等可跳；
// borrow_record 无明细列表，归入详情展开，不跳转——审查 Q1/Q3 裁决）
export const REF_META: Record<string, { label: string; route?: (r: AdminNotification) => string }> = {
  order: { label: "订单", route: () => "/members?tab=orders" },
  activity: { label: "活动", route: () => "/activities" },
  report: { label: "报告", route: (r) => (r.child_id ? `/growth?child_id=${r.child_id}` : "/growth") },
  reservation: { label: "预约", route: () => "/reservations" },
  // T20f：与管理待办操作列同款 URL（tab+highlight），两入口最终一致
  transfer: { label: "权益转让", route: (r) => `/refund-center?tab=transfers&highlight=${r.ref_id}` },
  withdrawal_request: { label: "退会申请", route: (r) => `/refund-center?tab=withdrawals&highlight=${r.ref_id}` },
  refund_request: { label: "退款申请", route: (r) => `/refund-center?tab=refunds&highlight=${r.ref_id}` },
  deposit: { label: "押金", route: () => "/deposits" },
  activity_enrollment: { label: "活动报名", route: () => "/members?tab=orders" },
  child: { label: "孩子", route: () => "/members" },
  borrow_record: { label: "借阅记录（详情见上）" },
  parent: { label: "家长" },
};

// WM13 管理待办跳转（最后一公里）：定位 tab + highlight 单据 id（RefundCenter 只读解析）
export const ADMIN_REF_ROUTE: Record<string, { path: string; tab: string }> = {
  refund_request: { path: "/refund-center", tab: "refunds" },
  withdrawal_request: { path: "/refund-center", tab: "withdrawals" },
  transfer: { path: "/refund-center", tab: "transfers" },
  activity: { path: "/activities", tab: "" },
  // R10：活动报名待确认——"处理"=确认收款（/members 订单 tab 为 confirm-payment
  // 唯一入口；活动中心报名名单区无收款动作，故跳订单 tab。简报声明选择）
  activity_enrollment: { path: "/members", tab: "orders" },
};

export function wechatTag(status: string): React.ReactNode {
  switch (status) {
    case "sent":
      return <Tag color="green">微信已送达</Tag>;
    case "pending":
      // 批 285：已入库等待提交后派发；超 60s 未派发由补偿任务重派
      return <Tag color="cyan">待派发</Tag>;
    case "queued":
      // P2-24（2026-10-17 第六十九批）：异步通道的「已提交、结果未知」中间态——
      // 拿到微信回执后由后台线程回写 sent/failed，这里不许显示成「已送达」
      return <Tag color="blue">微信已提交·待回执</Tag>;
    case "failed":
      return <Tag color="red">微信失败</Tag>;
    case "skipped":
      return <Tag color="orange">微信跳过</Tag>;
    default:
      return <Tag color="default">未发送</Tag>;
  }
}

// WM13 等待时长（Q11 裁定：<1h 刚提交 / 1-24h 小时 / >24h 红字天+小时）
export function waitCell(created: string): React.ReactNode {
  const ms = Date.now() - new Date(created).getTime();
  if (!(ms > 0)) return "—";
  const hours = ms / 3600000;
  if (hours < 1) return "刚刚提交";
  if (hours < 24) return `已等待 ${Math.floor(hours)} 小时`;
  const days = Math.floor(hours / 24);
  const h = Math.floor(hours % 24);
  return (
    <span style={{ color: "var(--color-danger)", fontWeight: 600 }}>
      已等待 {days} 天 {h} 小时
    </span>
  );
}
