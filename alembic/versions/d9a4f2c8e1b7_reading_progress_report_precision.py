"""reading_progress.last_report_at millisecond precision (batch 297 / A-P2-02)

Revision ID: d9a4f2c8e1b7
Revises: b3f8c1d9e2a4
Create Date: 2026-12-20 10:00:00.000000

A-P2-02（2026-12-20 甲方拍板）：防刷增速按服务端墙钟差计算，原列 `DATETIME`（秒级）
四舍五入会让合法 2x 心跳在边界少算最多约 0.5 秒（×2.4 容差 ≈ 1.2 秒额度）而误判 422。
升为 `DATETIME(3)` 毫秒精度，不改变 2.4 倍增速红线与首笔预算。

降级会截断毫秒（保留到秒），仅作紧急回退用；列上已有值按 MySQL 规则舍入到秒。
"""

from collections.abc import Sequence

from sqlalchemy.dialects import mysql

from alembic import op
from scripts.migration_preflight import diagnose

revision: str = "d9a4f2c8e1b7"
down_revision: str | Sequence[str] | None = "b3f8c1d9e2a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COMMENT = "上次上报时间（防刷：服务端墙上时钟基准）"
CHECK_SQL = (
    "SELECT COLUMN_NAME, COLUMN_TYPE, DATETIME_PRECISION, IS_NULLABLE, COLUMN_COMMENT"
    " FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'reading_progress'"
    " AND COLUMN_NAME = 'last_report_at';",
)


def upgrade() -> None:
    """Upgrade schema（X-06：单条 ALTER 幂等可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        op.alter_column(
            "reading_progress",
            "last_report_at",
            existing_type=mysql.DATETIME(),
            type_=mysql.DATETIME(fsp=3),
            existing_nullable=True,
            existing_comment=COMMENT,
            comment=COMMENT,
        )


def downgrade() -> None:
    """Downgrade schema（截断毫秒；仅紧急回退）。"""
    with diagnose(op, revision, CHECK_SQL):
        op.alter_column(
            "reading_progress",
            "last_report_at",
            existing_type=mysql.DATETIME(fsp=3),
            type_=mysql.DATETIME(),
            existing_nullable=True,
            existing_comment=COMMENT,
            comment=COMMENT,
        )
