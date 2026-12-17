# backend/tasks/finance_invariant_task.py — X-20 每日资金/库存恒等式校验任务（批 289）
"""从 `registry.py` 抽出的任务体（registry 已贴 800 行红线，与 `wechat_pending_retry.py` 同处置）。

口径：只读探针（`admin/finance_invariants.py` 与 CLI 脚本共用同一份 SQL）：0 反例返回 0。
发现反例 → 写一条管理待办（复用「资金异常·待核查」场景，按日 dedup）并**抛错**——
让任务运行记录在看板标红、告警页 `finance_invariants` 置 critical（只报不改账）。
"""

from __future__ import annotations

import logging
from datetime import datetime

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


def run_finance_invariant_check(db: Session) -> int:
    """每日资金/库存跨表恒等式校验任务入口（X-20）。"""
    from backend.common.admin_notification_models import AdminNotification
    from backend.common.admin_notifications import AdminNotifyService
    from backend.domain.admin.finance_invariants import (
        INVARIANTS,
        broken_summary,
        evaluate_invariants,
    )

    results = evaluate_invariants(db)
    broken = [r for r in results if r["count"]]
    if not broken:
        return 0
    summary = broken_summary(results)
    content = (
        f"【资金/库存恒等式异常】发现 {len(broken)}/{len(INVARIANTS)} 条不变量反例："
        f"{summary[:380]}——请到任务看板查看运行日志并人工核对（校验只读，不会自动改账）"
    )
    try:
        AdminNotifyService(db).send(
            scene=AdminNotification.SCENE_PAYMENT_ANOMALY,
            title="【资金恒等式异常】",
            content=content[:500],
            ref_type=AdminNotification.REF_CHILD,
            ref_id="finance-invariants",
            applicant_name="系统",
            dedup_key=f"invariants:{datetime.now():%Y-%m-%d}",
            ignore_handled=True,
        )
        db.commit()
    except Exception:  # noqa: BLE001 — 待办写入失败不能掩盖校验失败本身
        db.rollback()
        logger.exception("finance_invariant_check 写管理待办失败")
    raise RuntimeError(content[:2000])
