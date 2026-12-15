# backend/domain/admin/wechat_stats.py — 微信订阅通道成绩单（B-21，2026-12-05）
"""从 `admin/service.py` 抽出（该文件已 790+ 行，god file 红线 800）。

为什么口径写在这里而不是散在看板/导出里：
- `43101`（用户未订阅/已拒收）**不是发送故障**——要单独计数，否则会让人去查 access_token；
- `模板未配置` 是**运营没去微信后台申请/填 ID**（改配置即好），与"家长没授权"是两个动作；
- 两类都记 `skipped`，但看板上必须分开，否则永远不知道该找谁。

`enabled` 由调用方（路由层）按 Settings 覆盖：服务层不读全局开关，用例才能注入。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.sql_utils import escape_like

#: 跳过原因的两个可识别标记——**从写入方 import**，不在这里复制字面串
#: （自检教训：复制一份文案，改文案就会让统计静默归零）。
from backend.integrations.wechat.subscribe import (
    SKIP_MARK_TEMPLATE_MISSING as MARK_TEMPLATE_MISSING,
)
from backend.integrations.wechat.subscribe import (
    SKIP_MARK_UNSUBSCRIBED as MARK_UNSUBSCRIBED,
)


def wechat_stats(db: Session, days: int = 7) -> dict:
    """近 N 天微信订阅通道计数（sent/skipped/failed/queued + 两个跳过子类 + 模板进度）。"""
    from backend.common.notification_models import Notification
    from backend.integrations.wechat.subscribe import _SCENE_TEMPLATE_RULES, template_id

    since = datetime.now() - timedelta(days=max(1, int(days)))
    base = db.query(Notification).filter(
        Notification.is_deleted == 0, Notification.create_time >= since
    )
    total = base.count()

    def _count(status: str) -> int:
        return base.filter(Notification.wechat_status == status).count()

    def _skipped_with(marker: str) -> int:
        return base.filter(
            Notification.wechat_status == Notification.WECHAT_SKIPPED,
            Notification.wechat_error.like(f"%{escape_like(marker)}%", escape="\\"),
        ).count()

    skipped = _count(Notification.WECHAT_SKIPPED)
    unauthorized = _skipped_with(MARK_UNSUBSCRIBED)
    template_missing = _skipped_with(MARK_TEMPLATE_MISSING)
    last_sent = (
        db.query(func.max(Notification.create_time))
        .filter(
            Notification.is_deleted == 0,
            Notification.wechat_status == Notification.WECHAT_SENT,
        )
        .scalar()
    )
    attrs = sorted(set(_SCENE_TEMPLATE_RULES.values()))
    configured = [attr for attr in attrs if template_id(attr)]
    return {
        "enabled": False,  # 路由层按 Settings 覆盖（服务层不读全局开关，便于用例注入）
        "days": days,
        "total": total,
        "sent": _count(Notification.WECHAT_SENT),
        "skipped": skipped,
        "failed": _count(Notification.WECHAT_FAILED),
        "queued": _count(Notification.WECHAT_QUEUED),
        "unauthorized": unauthorized,
        "unauthorized_ratio": round(unauthorized * 100 / skipped, 1) if skipped else 0.0,
        "template_missing": template_missing,
        "templates_configured": len(configured),
        "templates_total": len(attrs),
        "last_sent_at": last_sent.strftime("%Y-%m-%d %H:%M") if last_sent else None,
    }
