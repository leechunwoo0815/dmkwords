# backend/domain/activity/quota_ops.py — 活动名额占用口径（批 317 拆出防 service.py 越 800 行）
"""名额 = 会员报名活跃态 + 访客报名活跃态（`activity_visitor_enrollments` registered/checked_in）。

批 317：访客报名（仅 99 元亲子活动，微信手机号授权）与会员报名同池占名额；
单查/批量两处必须同源（P2-39 防 N+1 与口径漂移）。
"""

from __future__ import annotations

from sqlalchemy import func, select, union_all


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
        """一次 SQL 取全部活动占名额数（会员活跃报名 + 访客活跃登记，UNION ALL 后 GROUP BY）。

        批 317：P2-39 性能守护要求两条列表路径合计 ≤4 条 SELECT，故两类报名必须合并成
        **单条**查询（分别查两张表会各多一条 SELECT，实测 6 条触发门禁红）。
        """
        if not activity_ids:
            return {}
        from backend.domain.activity.models import ActivityEnrollment, ActivityVisitorEnrollment

        member = select(
            ActivityEnrollment.activity_id.label("activity_id"),
            ActivityEnrollment.id.label("row_id"),
        ).where(
            ActivityEnrollment.activity_id.in_(activity_ids),
            ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
            ActivityEnrollment.is_deleted == 0,
        )
        visitor = select(
            ActivityVisitorEnrollment.activity_id.label("activity_id"),
            ActivityVisitorEnrollment.id.label("row_id"),
        ).where(
            ActivityVisitorEnrollment.activity_id.in_(activity_ids),
            ActivityVisitorEnrollment.status.in_(ActivityVisitorEnrollment.ACTIVE_STATUSES),
            ActivityVisitorEnrollment.is_deleted == 0,
        )
        combined = union_all(member, visitor).subquery()
        rows = self.db.execute(
            select(combined.c.activity_id, func.count(combined.c.row_id)).group_by(
                combined.c.activity_id
            )
        ).all()
        return {int(aid): int(cnt) for aid, cnt in rows}
