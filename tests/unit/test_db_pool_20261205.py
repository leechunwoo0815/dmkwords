# tests/unit/test_db_pool_20261205.py — B-05：连接池超时与任务并发上限
"""外部审查 B-05（P1）：建池只给了 size/overflow，**没有**读写超时与显式 pool_timeout，
定时任务与请求共用池且默认并发 10 —— 一条 50s 的锁等待就能把连接占满，管理端全线 500。

本文件钉住四条口径（都在"配置真的落到运行时"这一层，不测并发压测）：
1. `connect_args` 带建连/读/写超时 + `SET SESSION innodb_lock_wait_timeout`（不改服务器全局）；
2. 连接池 `pool_timeout` 与 LIFO 来自配置（不是库默认 30s）；
3. 真实 MySQL 连接上 `@@innodb_lock_wait_timeout` 就是配置值（不是服务器默认 50）；
4. 调度器线程数 = `TASK_WORKERS`（最小 1），任务侧最多占这么多连接。
"""

from __future__ import annotations

from sqlalchemy import text

from backend.config import get_settings
from backend.database import connect_args_from_settings, engine


def test_connect_args_carry_timeouts():
    args = connect_args_from_settings()
    s = get_settings()
    assert args["connect_timeout"] == s.DB_CONNECT_TIMEOUT
    assert args["read_timeout"] == s.DB_READ_TIMEOUT
    assert args["write_timeout"] == s.DB_WRITE_TIMEOUT
    # 行锁等待只在本应用连接上收紧，绝不改服务器全局
    assert (
        args["init_command"] == f"SET SESSION innodb_lock_wait_timeout = {s.DB_LOCK_WAIT_TIMEOUT}"
    )
    assert all(v not in (None, "") for v in args.values()), "五个值都不许是空/None（None=永不超时）"


def test_pool_timeout_and_lifo_from_settings():
    s = get_settings()
    pool = engine.pool
    assert pool._timeout == s.DB_POOL_TIMEOUT, "池满必须按配置快速失败（默认 30s 太长）"
    # LIFO 落在内部队列上（SQLAlchemy 2.x 不在 QueuePool 上暴露同名属性）
    assert pool._pool.use_lifo is True, "LIFO 优先复用最近归还的连接"


def test_session_lock_wait_timeout_is_applied():
    """真实连接上确认 SESSION 值生效——配置写进 connect_args 不等于 MySQL 认了。"""
    s = get_settings()
    with engine.connect() as conn:
        value = conn.execute(text("SELECT @@innodb_lock_wait_timeout")).scalar()
    assert int(value) == int(s.DB_LOCK_WAIT_TIMEOUT), f"实得 {value}"


def test_scheduler_workers_follow_config(monkeypatch):
    from backend.tasks import registry

    s = get_settings()
    assert registry.task_workers() == max(1, int(s.TASK_WORKERS))

    monkeypatch.setattr(s, "TASK_WORKERS", 7)
    assert registry.task_workers() == 7

    monkeypatch.setattr(s, "TASK_WORKERS", 0)
    assert registry.task_workers() == 1, "非法值夹到 1（不许把执行器建成 0 线程）"
