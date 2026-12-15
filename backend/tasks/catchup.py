# backend/tasks/catchup.py — 启动补跑（cron 任务今天该跑没跑）
"""从 `registry.py` 抽出的启动补跑逻辑（2026-12-05 第两百三十九批：registry 到 813 行越 800 红线）。

为什么单独成模块：这段是**启动期一次性**逻辑（查当日 TaskRunLog → 给没跑的 cron 任务排一个
延迟补跑作业），与"任务定义/注册/看板"没有共用状态；`registry.py` 只负责在启动时调一次。

判据不变（原文见 `docs/09`）：当日已有该任务的成功记录 → 不补；查库失败 → 只告警不阻断启动
（数据库慢/不可达不该让整个进程起不来，任务看板会显示它从没跑过）。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


def schedule_cron_catchup(scheduler, *, tasks, delay_seconds: int, guarded_run, due_today) -> None:
    """给"今天该跑但没跑"的 cron 任务排延迟补跑。

    参数全部由调用方（registry）注入，避免与注册表互相 import：
    - `tasks`: `TASKS` 字典（TaskSpec 有 `.name` / `.cron_expr`）
    - `guarded_run`: 任务入口（带单实例锁）
    - `due_today(cron_expr, now) -> datetime | None`: 今天该跑的时刻
    """
    from backend.common.notification_models import TaskRunLog
    from backend.database import get_session

    now = datetime.now()
    for spec in tasks.values():
        if not spec.cron_expr:
            continue
        due = due_today(spec.cron_expr, now)
        if due is None:
            continue
        try:
            session = get_session()
            try:
                done = (
                    session.query(TaskRunLog)
                    .filter(
                        TaskRunLog.task_name == spec.name,
                        TaskRunLog.status == TaskRunLog.STATUS_SUCCESS,
                        TaskRunLog.started_at >= due,
                    )
                    .first()
                )
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001 — 启动期不因查库失败而崩
            logger.warning("cron 补跑检查跳过（查库失败）: %s", exc)
            continue
        if done:
            continue
        scheduler.add_job(
            guarded_run,
            trigger="date",
            run_date=now + timedelta(seconds=delay_seconds),
            args=[spec.name],
            id=f"{spec.name}-catchup",
            max_instances=1,
        )
        logger.info(
            "cron 任务 %s 今日 %s 未跑（休眠或进程当时不在），%d 秒后补跑",
            spec.name,
            due.strftime("%H:%M"),
            delay_seconds,
        )
