# backend/tasks/wechat_pending_retry.py — 微信待派发通知补偿重试（批 285）
"""为什么需要：P2-1 的 after_commit 队列在内存里，`pop` 后若进程崩溃或 dispatch 取会话失败，
通知行会停在 `pending`，运营看不到也无人再推。现在初始状态写 `pending`，本任务定时扫描
超过 60 秒仍 `pending` 的行，按 Parent.openid 重新派发（走同一 `_dispatch_pending`）。
`none` 只保留给"未入派发队列/历史未发送"，绝不重试，避免把历史行重新推给家长。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from backend.common.notification_models import Notification
from backend.common.notifications import _dispatch_pending

PENDING_RETRY_MIN_AGE_SECONDS = 60
PENDING_RETRY_BATCH_LIMIT = 200


def retry_pending_wechat(
    db: Session,
    *,
    min_age_seconds: int = PENDING_RETRY_MIN_AGE_SECONDS,
    limit: int = PENDING_RETRY_BATCH_LIMIT,
) -> int:
    """重派超龄 pending 通知；返回本批提交派发的条数（0 = 无可补偿）。"""
    cutoff = datetime.now() - timedelta(seconds=min_age_seconds)
    rows = (
        db.query(
            Notification.id,
            Notification.title,
            Notification.content,
            Notification.scene,
            Notification.parent_id,
        )
        .filter(
            Notification.is_deleted == 0,
            Notification.wechat_status == Notification.WECHAT_PENDING,
            Notification.create_time < cutoff,
        )
        .order_by(Notification.id.asc())
        .limit(limit)
        .all()
    )
    if not rows:
        return 0
    from backend.domain.identity.models import Parent

    parent_ids = sorted({r.parent_id for r in rows})
    openids = dict(
        db.query(Parent.id, Parent.wechat_openid).filter(Parent.id.in_(parent_ids)).all()
    )
    pending = [(r.id, r.title, r.content, openids.get(r.parent_id), r.scene) for r in rows]
    _dispatch_pending(pending)
    return len(pending)
