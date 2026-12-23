# backend/tasks/activity_series_task.py — 常驻活动场次生成任务（从 registry.py 拆出，控 800 行）
"""批 308：为启用的常驻活动规则补齐未来 8 周场次（幂等；已有场次跳过）。"""

from __future__ import annotations

from sqlalchemy.orm import Session


def run_recurring_activity_generate(db: Session) -> int:
    from backend.domain.activity.series_service import ActivitySeriesService

    return ActivitySeriesService(db).generate_for_active_series()
