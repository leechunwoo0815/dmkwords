# backend/domain/admin/task_log_retention.py — 任务执行日志保留期（B-32，2026-12-05）
"""外部审查 B-32：`task_run_logs` 是当前**唯一有容量风险**的表（5.4 万行 / 日增 1527，半年 ≈ 33 万行）。

口径（保守，宁可留久一点）：
- **成功/跳过**记录保留 `TASK_LOG_KEEP_DAYS`（默认 30 天）——足够回答"昨天/上周这个任务跑没跑"；
- **失败**记录保留 `TASK_LOG_KEEP_FAILED_DAYS`（默认 90 天）——失败是排障证据，不能和成功同寿；
- 单轮最多删 `MAX_BATCHES × BATCH_SIZE` 行（默认 10×2000 = 2 万），**不一次删几十万**：
  大批 DELETE 会长时间持锁，把"清理任务"本身变成一次故障）；
- 用 `started_at` 判定（不是 `finished_at`：失败记录可能没有 finished_at）。

为什么不做"按数量裁剪"（只留最近 N 行）：任务看板要回答"上周三 08:00 那次媒体体检跑了吗"，
按数量裁会在积压时把**昨天**的记录也裁掉——时间是可解释的，数量不是。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

BATCH_SIZE = 2000
MAX_BATCHES = 10


def purge_task_logs(
    db: Session,
    *,
    keep_days: int,
    keep_failed_days: int,
    now: datetime | None = None,
) -> int:
    """删除过期任务日志，返回删除行数（最多 `MAX_BATCHES * BATCH_SIZE`）。"""
    from backend.common.notification_models import TaskRunLog

    now = now or datetime.now()
    deleted = 0
    for _ in range(MAX_BATCHES):
        # 两段裁剪合并成一条：成功类按 keep_days，失败类按 keep_failed_days
        success_cutoff = now - timedelta(days=max(1, int(keep_days)))
        failed_cutoff = now - timedelta(days=max(1, int(keep_failed_days)))
        ids = [
            row[0]
            for row in db.query(TaskRunLog.id)
            .filter(
                (
                    (TaskRunLog.status != TaskRunLog.STATUS_FAILED)
                    & (TaskRunLog.started_at < success_cutoff)
                )
                | (
                    (TaskRunLog.status == TaskRunLog.STATUS_FAILED)
                    & (TaskRunLog.started_at < failed_cutoff)
                )
            )
            .order_by(TaskRunLog.id)
            .limit(BATCH_SIZE)
            .all()
        ]
        if not ids:
            break
        removed = (
            db.query(TaskRunLog).filter(TaskRunLog.id.in_(ids)).delete(synchronize_session=False)
        )
        deleted += int(removed or 0)
    # B-42（2026-12-09）：只在真有删除时写一条持久审计——TaskRunLog 自身 30 天后会被清，
    # 没有这条就再也回答不了"哪天按什么口径删了多少行"。与删除同事务。
    if deleted:
        from backend.common.system_actor import system_actor
        from backend.domain.catalog.audit_events import publish_audit

        publish_audit(
            db,
            admin=system_actor(),
            action="task_log.purge",
            target_type="task",
            target_id="task_log_retention",
            detail={
                "deleted": deleted,
                "keep_days": keep_days,
                "keep_failed_days": keep_failed_days,
            },
            reason="保留期自动清理",
        )
    db.commit()
    return deleted
