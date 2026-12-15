# tests/unit/test_task_log_retention_20261205.py — B-32：任务执行日志保留期
"""外部审查 B-32：`task_run_logs` 是唯一有容量风险的表（日增 ~1500 行，半年 30 万+），
但没有清理策略——看板查一次全表扫，备份也跟着变大。

本文件钉住四条口径：
1. 成功/跳过记录按 `TASK_LOG_KEEP_DAYS` 删，**失败**按 `TASK_LOG_KEEP_FAILED_DAYS` 删（失败留久）；
2. 未到期的记录一条都不许删（宁可多留，不许误删）；
3. 用 `started_at` 判定（失败记录可能没有 `finished_at`，按它判会把失败永久留下）；
4. 单轮删除量封顶（`MAX_BATCHES × BATCH_SIZE`），不会一次删几十万行把库锁住。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.common.notification_models import TaskRunLog
from backend.database import get_session
from backend.domain.admin import task_log_retention
from backend.domain.admin.task_log_retention import purge_task_logs


def _log(task: str, status: str, started_at: datetime) -> None:
    with get_session() as db:
        db.add(
            TaskRunLog(
                task_name=task,
                started_at=started_at,
                finished_at=started_at if status != TaskRunLog.STATUS_FAILED else None,
                status=status,
                processed=0,
            )
        )
        db.commit()


def _remaining() -> list[str]:
    with get_session() as db:
        return [row.task_name for row in db.query(TaskRunLog).order_by(TaskRunLog.id).all()]


def _purge(keep=30, keep_failed=90) -> int:
    with get_session() as db:
        return purge_task_logs(db, keep_days=keep, keep_failed_days=keep_failed)


def test_success_and_failure_have_different_retention():
    now = datetime.now()
    _log("old_success", TaskRunLog.STATUS_SUCCESS, now - timedelta(days=31))
    _log("old_failed", TaskRunLog.STATUS_FAILED, now - timedelta(days=91))
    _log("mid_failed", TaskRunLog.STATUS_FAILED, now - timedelta(days=45))
    _log("new_success", TaskRunLog.STATUS_SUCCESS, now - timedelta(days=1))

    deleted = _purge()
    assert deleted == 2, f"只该删 31 天前的成功 + 91 天前的失败，实删 {deleted}"
    assert _remaining() == ["mid_failed", "new_success"], "45 天前的失败仍在保留期（90 天）内"


def test_nothing_removed_when_all_within_retention():
    now = datetime.now()
    _log("fresh_success", TaskRunLog.STATUS_SUCCESS, now - timedelta(days=29))
    _log("fresh_failed", TaskRunLog.STATUS_FAILED, now - timedelta(days=89))
    assert _purge() == 0
    assert _remaining() == ["fresh_success", "fresh_failed"]


def test_uses_started_at_not_finished_at():
    """失败记录通常没有 finished_at：按它判会永远删不掉（本用例正是钉这个）。"""
    now = datetime.now()
    _log("no_finish_failed", TaskRunLog.STATUS_FAILED, now - timedelta(days=120))
    with get_session() as db:
        assert db.query(TaskRunLog).first().finished_at is None, (
            "夹具应造出无 finished_at 的失败记录"
        )
    assert _purge() == 1


def test_batch_cap_limits_one_run(monkeypatch):
    """单轮最多删 MAX_BATCHES × BATCH_SIZE：把批量参数调小后，一次只删一批。"""
    monkeypatch.setattr(task_log_retention, "BATCH_SIZE", 2)
    monkeypatch.setattr(task_log_retention, "MAX_BATCHES", 1)
    old = datetime.now() - timedelta(days=60)
    for i in range(5):
        _log(f"old_{i}", TaskRunLog.STATUS_SUCCESS, old)
    assert _purge() == 2, "封顶后一轮只删一批（余下的下一轮再删）"
    assert len(_remaining()) == 3


def test_task_registered_with_daily_cron(client: TestClient):
    """任务已注册且是固定钟点（不是 interval——重启会漂移）。"""
    from backend.tasks.registry import TASKS

    spec = TASKS["task_log_cleanup"]
    assert spec.cron_expr == "30 4 * * *"
    assert spec.group == "系统"
    # 看板上真的会出现（/tasks 读的就是 TASKS；响应形状是 {items:[...], ...}）
    r = client.get("/api/admin/tasks", headers=_h(client))
    assert r.status_code == 200, r.text
    rows = r.json()["items"]
    assert rows, "看板应有任务行"
    assert any("task_log_cleanup" in str(row) for row in rows), "看板缺 task_log_cleanup"


def _h(client: TestClient) -> dict:
    from tests.unit.test_wm10_concurrency import _h as _helper

    return _helper(client)
