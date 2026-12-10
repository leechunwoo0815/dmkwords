"""idempotency: client_request_id for online orders & quiz attempts (batch 268)

Revision ID: d7c2e9a4b1f6
Revises: c1a9f3d7e5b2
Create Date: 2026-12-09 16:30:00.000000

P1-04（2026-12-09 专家审计）：家长端下单与 Quiz 提交都没有幂等键——
弱网重试/双击会建出多笔待支付订单，或重复耗一次测验机会并发第二条成绩通知。
本迁移加两个可空列 + 唯一索引（MySQL 唯一索引允许多个 NULL，历史行不受影响）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from scripts.migration_preflight import (
    add_column_if_missing,
    create_index_if_missing,
    diagnose,
    drop_column_if_exists,
    drop_index_if_exists,
)

# revision identifiers, used by Alembic.
revision: str = "d7c2e9a4b1f6"
down_revision: str | Sequence[str] | None = "c1a9f3d7e5b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 半截态核对 SQL（X-06）：失败时 `diagnose` 原样打印，运维照抄即可判断该 stamp 还是清残余
CHECK_SQL = (
    "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND ((TABLE_NAME = 'orders'"
    " AND COLUMN_NAME = 'client_request_id') OR (TABLE_NAME = 'quiz_attempts'"
    " AND COLUMN_NAME = 'client_request_id'));",
    "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND ((TABLE_NAME = 'orders'"
    " AND INDEX_NAME = 'uq_orders_client_request') OR (TABLE_NAME = 'quiz_attempts'"
    " AND INDEX_NAME = 'uq_quiz_client_request')) ORDER BY TABLE_NAME, SEQ_IN_INDEX;",
)


def upgrade() -> None:
    """Upgrade schema（可重跑：X-06 守卫，半截态重跑自动越过已生效部分）。"""
    with diagnose(op, revision, CHECK_SQL):
        add_column_if_missing(
            op,
            "orders",
            sa.Column(
                "client_request_id",
                sa.String(length=64),
                nullable=True,
                comment="客户端幂等键（下单重试同键返回同一单）",
            ),
        )
        create_index_if_missing(
            op,
            "uq_orders_client_request",
            "orders",
            ["parent_id", "client_request_id"],
            unique=True,
        )
        add_column_if_missing(
            op,
            "quiz_attempts",
            sa.Column(
                "client_request_id",
                sa.String(length=64),
                nullable=True,
                comment="客户端幂等键（提交重试同键不新增 attempt）",
            ),
        )
        create_index_if_missing(
            op,
            "uq_quiz_client_request",
            "quiz_attempts",
            ["child_id", "client_request_id"],
            unique=True,
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫：重复降级不炸）。"""
    drop_index_if_exists(op, "uq_quiz_client_request", "quiz_attempts")
    drop_column_if_exists(op, "quiz_attempts", "client_request_id")
    drop_index_if_exists(op, "uq_orders_client_request", "orders")
    drop_column_if_exists(op, "orders", "client_request_id")
