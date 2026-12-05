# backend/database.py — MySQL-only 会话与引擎（宪法：单一环境）
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import get_settings

settings = get_settings()


def connect_args_from_settings() -> dict:
    """pymysql 层超时与行锁等待（B-05）。

    为什么单独成函数：`create_engine(connect_args=...)` 的值是**建池时快照**，
    测试要断言"这几个键真的进了 connect_args"，直接读函数比反解 engine 更可靠。
    `init_command` 只对本应用的连接生效 —— 不动 MySQL 服务器全局
    `innodb_lock_wait_timeout`（不升配不迁移；专家建议的 50→10 在此落地）。
    """
    return {
        "connect_timeout": settings.DB_CONNECT_TIMEOUT,
        "read_timeout": settings.DB_READ_TIMEOUT,
        "write_timeout": settings.DB_WRITE_TIMEOUT,
        "init_command": f"SET SESSION innodb_lock_wait_timeout = {settings.DB_LOCK_WAIT_TIMEOUT}",
    }


class Base(DeclarativeBase):
    """全局 ORM 声明基类（所有 Model 继承）。"""


engine = create_engine(
    settings.database_url,
    isolation_level="READ COMMITTED",  # E-00（外部审计 20260903）：RR 下锁内 COUNT/SUM 守卫读旧快照，并发失效；RC 每次语句读最新已提交
    pool_pre_ping=True,
    pool_recycle=3600,
    pool_size=10,
    max_overflow=20,
    # B-05（2026-12-05）：池满时 10s 内明确失败（原先默认 30s 且用户只看到 500）；
    # LIFO 让最近归还的连接优先复用——空闲连接最容易被 MySQL 侧回收，LIFO 少踩"拿到死连接"。
    pool_timeout=settings.DB_POOL_TIMEOUT,
    pool_use_lifo=True,
    connect_args=connect_args_from_settings(),
    echo=False,
)

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session]:
    """FastAPI 依赖：请求级会话。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_session() -> Session:
    """非请求上下文（定时任务/后台执行）显式会话，调用方负责 close。"""
    return SessionLocal()
