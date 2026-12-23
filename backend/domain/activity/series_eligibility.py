# backend/domain/activity/series_eligibility.py — 99 元亲子体验课资格守卫（批 308）
"""`enroll_rule=non_member_once` 场次的资格口径（唯一来源）：

1. 仅非会员：`child.is_active_member == False`（未入会 / 已过期 / 已退会可报；
   观察期 / 待评估 / 正式会员不可报）；
2. 每个孩子终身只能实际参加一次：任一场次 `checked_in` 后永久锁定；
   已收款（`enrolled`）但未签到且活动已结束也视为已使用；
3. 同时只能有一条活跃报名（待收款 / 已报名 / 已签到 / 退款待审），跨场次互斥；
   取消/退款且未签到 → 恢复资格。

调用入口：家长小程序报名（`ActivityService.enroll`）与管理端代建活动订单
（`OrderService.create`），两处共用本模块；已收款订单的确认收款不再因会员状态变化拦截。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.domain.activity.models import Activity, ActivityEnrollment, ActivitySeries

NON_MEMBER_ONCE = ActivitySeries.ENROLL_RULE_NON_MEMBER_ONCE
_DEFAULT_ACTIVITY_HOURS = 3

MSG_MEMBER_ONLY = "该活动仅面向非会员报名（当前已是有效会员）"
MSG_USED = "该孩子已参加过 99 元亲子体验课（每孩子限一次）"
MSG_ACTIVE_ELSEWHERE = "该孩子已有其它场次的有效报名，请先完成或取消后再报名"


def _ended(a: Activity, now: datetime) -> bool:
    if a.status == Activity.STATUS_FINISHED:
        return True
    end_at = a.end_at or (a.start_at + timedelta(hours=_DEFAULT_ACTIVITY_HOURS))
    return end_at <= now


def non_member_once_status(db: Session, child) -> dict:
    """汇总孩子在本体验课体系下的资格状态（一次查询）。"""
    status = {"member": bool(child.is_active_member), "used": False, "active_ids": set()}
    if status["member"]:
        return status
    now = datetime.now()
    rows = (
        db.query(ActivityEnrollment, Activity)
        .join(Activity, ActivityEnrollment.activity_id == Activity.id)
        .filter(
            ActivityEnrollment.child_id == child.id,
            ActivityEnrollment.is_deleted == 0,
            Activity.is_deleted == 0,
            Activity.enroll_rule == NON_MEMBER_ONCE,
        )
        .all()
    )
    for e, a in rows:
        if e.status in ActivityEnrollment.ACTIVE_STATUSES:
            status["active_ids"].add(a.id)
        if e.status == ActivityEnrollment.STATUS_CHECKED_IN:
            status["used"] = True
        elif e.status == ActivityEnrollment.STATUS_ENROLLED and _ended(a, now):
            status["used"] = True
    return status


def block_reason(status: dict, activity_id: int) -> str | None:
    if status["member"]:
        return MSG_MEMBER_ONLY
    if status["used"]:
        return MSG_USED
    if status["active_ids"] - {activity_id}:
        return MSG_ACTIVE_ELSEWHERE
    return None


def assert_non_member_once_allowed(db: Session, child, activity: Activity) -> None:
    """报名 / 代建单前的资格守卫；非 `non_member_once` 场次直接放行。"""
    if activity.enroll_rule != NON_MEMBER_ONCE:
        return
    reason = block_reason(non_member_once_status(db, child), activity.id)
    if reason:
        raise ValidationError(reason)
