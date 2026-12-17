# backend/tasks/media_import_cleanup.py — 媒体导入僵尸任务周期清理（批 290A / P0-04）
"""S652：`fail_stale_running_jobs` 原先只在进程启动和新建导入前调用。

异常发生在 commit 失败路径时任务会停在 running；若之后既不重启也不再新建导入，
“超过 30 分钟必转失败”就不成立。这里注册为 5 分钟周期任务，保证僵尸任务有周期兜底。
"""

from __future__ import annotations

from sqlalchemy.orm import Session


def cleanup_stale_media_imports(db: Session) -> int:
    """把心跳超过阈值的 running 导入任务置 failed；返回处理条数。"""
    from backend.domain.catalog.media_import import fail_stale_running_jobs

    return fail_stale_running_jobs(db)
