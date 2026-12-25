# backend/domain/activity/quota_ops.py — 活动名额占用口径（批 317 拆出防 service.py 越 800 行）
"""名额 = 会员报名活跃态 + 访客报名活跃态（`activity_visitor_enrollments` registered/checked_in）。

批 317：访客报名（仅 99 元亲子活动，微信手机号授权）与会员报名同池占名额；
单查/批量两处必须同源（P2-39 防 N+1 与口径漂移）。
"""

from __future__ import annotations

from sqlalchemy import func


class ActivityQuotaMixin:
    def _quota_used(self, activity_id: int) -> int:
        from backend.domain.activity.models import ActivityEnrollment, ActivityVisitorEnrollment

        member = (
            self.db.query(func.count(ActivityEnrollment.id))
            .filter(
                ActivityEnrollment.activity_id == activity_id,
                ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                ActivityEnrollment.is_deleted == 0,
            )
            .scalar()
            or 0
        )
        visitor = (
            self.db.query(func.count(ActivityVisitorEnrollment.id))
            .filter(
                ActivityVisitorEnrollment.activity_id == activity_id,
                ActivityVisitorEnrollment.status.in_(ActivityVisitorEnrollment.ACTIVE_STATUSES),
                ActivityVisitorEnrollment.is_deleted == 0,
            )
            .scalar()
            or 0
        )
        return int(member) + int(visitor)

    def _quota_used_map(self, activity_ids: list[int]) -> dict[int, int]:
        """一次 GROUP BY 取全部活动的占名额数（会员活跃报名 + 访客活跃登记）。"""
        if not activity_ids:
            return {}
        from backend.domain.activity.models import ActivityEnrollment, ActivityVisitorEnrollment

        member = dict(
            self.db.query(ActivityEnrollment.activity_id, func.count(ActivityEnrollment.id))
            .filter(
                ActivityEnrollment.activity_id.in_(activity_ids),
                ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                ActivityEnrollment.is_deleted == 0,
            )
            .group_by(ActivityEnrollment.activity_id)
            .all()
        )
        visitor = dict(
            self.db.query(
                ActivityVisitorEnrollment.activity_id,
                func.count(ActivityVisitorEnrollment.id),
            )
            .filter(
                ActivityVisitorEnrollment.activity_id.in_(activity_ids),
                ActivityVisitorEnrollment.status.in_(ActivityVisitorEnrollment.ACTIVE_STATUSES),
                ActivityVisitorEnrollment.is_deleted == 0,
            )
            .group_by(ActivityVisitorEnrollment.activity_id)
            .all()
        )
        out = {aid: int(cnt) for aid, cnt in member.items()}
        for aid, cnt in visitor.items():
            out[aid] = out.get(aid, 0) + int(cnt)
        return out
