"""scope idempotency unique indexes by business dimension (batch 293 / P3-06)

Revision ID: b3f8c1d9e2a4
Revises: c4f8a2d6e1b3
Create Date: 2026-12-17 20:30:00.000000

P3-06（上线前最终审查）：Quiz 与在线订单的幂等唯一索引作用域偏宽——
`uq_quiz_client_request(child_id, client_request_id)` 未带 book_id；
`uq_orders_client_request(parent_id, client_request_id)` 未带 child_id/order_type。
同一孩子换书、同一家长换孩子/换订单类型复用同一 key 时会误命中旧记录/撞唯一索引。
本迁移把唯一索引扩为业务维度：
- quiz_attempts: (child_id, book_id, client_request_id)
- orders: (parent_id, child_id, order_type, client_request_id)

新索引是旧索引的**超集**（upgrade 不会因存量数据失败）；downgrade 前先检查
是否存在跨作用域复用同 key 的存量行——有则明确中止，不恢复会撞唯一键的旧索引。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from scripts.migration_preflight import (
    create_index_if_missing,
    diagnose,
    drop_index_if_exists,
)

revision: str = "b3f8c1d9e2a4"
down_revision: str | Sequence[str] | None = "c4f8a2d6e1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND ((TABLE_NAME = 'orders'"
    " AND INDEX_NAME IN ('uq_orders_client_request', 'uq_orders_client_request_scope'))"
    " OR (TABLE_NAME = 'quiz_attempts'"
    " AND INDEX_NAME IN ('uq_quiz_client_request', 'uq_quiz_client_request_book')))"
    " ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX;",
)


def _assert_downgrade_safe(bind: sa.engine.Connection) -> None:
    """旧唯一索引是更窄的作用域：存量有跨作用域同 key 时降级会撞键，先中止。"""
    quiz_dups = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM ("
            " SELECT 1 FROM quiz_attempts WHERE client_request_id IS NOT NULL"
            " GROUP BY child_id, client_request_id HAVING COUNT(*) > 1"
            ") t"
        )
    ).scalar()
    order_dups = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM ("
            " SELECT 1 FROM orders WHERE client_request_id IS NOT NULL"
            " GROUP BY parent_id, client_request_id HAVING COUNT(*) > 1"
            ") t"
        )
    ).scalar()
    if (quiz_dups or 0) > 0 or (order_dups or 0) > 0:
        raise RuntimeError(
            "存在跨作用域复用同一 client_request_id 的存量行"
            f"（quiz_attempts={quiz_dups}, orders={order_dups}），"
            "无法恢复更窄的旧唯一索引；请先处理重复行再降级"
        )


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        drop_index_if_exists(op, "uq_orders_client_request", "orders")
        create_index_if_missing(
            op,
            "uq_orders_client_request_scope",
            "orders",
            ["parent_id", "child_id", "order_type", "client_request_id"],
            unique=True,
        )
        drop_index_if_exists(op, "uq_quiz_client_request", "quiz_attempts")
        create_index_if_missing(
            op,
            "uq_quiz_client_request_book",
            "quiz_attempts",
            ["child_id", "book_id", "client_request_id"],
            unique=True,
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫：降级前检查窄作用域唯一键是否安全恢复）。"""
    with diagnose(op, revision, CHECK_SQL):
        _assert_downgrade_safe(op.get_bind())
        drop_index_if_exists(op, "uq_quiz_client_request_book", "quiz_attempts")
        create_index_if_missing(
            op,
            "uq_quiz_client_request",
            "quiz_attempts",
            ["child_id", "client_request_id"],
            unique=True,
        )
        drop_index_if_exists(op, "uq_orders_client_request_scope", "orders")
        create_index_if_missing(
            op,
            "uq_orders_client_request",
            "orders",
            ["parent_id", "client_request_id"],
            unique=True,
        )
