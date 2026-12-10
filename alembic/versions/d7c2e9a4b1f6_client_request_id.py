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

# revision identifiers, used by Alembic.
revision: str = "d7c2e9a4b1f6"
down_revision: str | Sequence[str] | None = "c1a9f3d7e5b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "orders",
        sa.Column(
            "client_request_id",
            sa.String(length=64),
            nullable=True,
            comment="客户端幂等键（下单重试同键返回同一单）",
        ),
    )
    op.create_index(
        "uq_orders_client_request",
        "orders",
        ["parent_id", "client_request_id"],
        unique=True,
    )
    op.add_column(
        "quiz_attempts",
        sa.Column(
            "client_request_id",
            sa.String(length=64),
            nullable=True,
            comment="客户端幂等键（提交重试同键不新增 attempt）",
        ),
    )
    op.create_index(
        "uq_quiz_client_request",
        "quiz_attempts",
        ["child_id", "client_request_id"],
        unique=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("uq_quiz_client_request", table_name="quiz_attempts")
    op.drop_column("quiz_attempts", "client_request_id")
    op.drop_index("uq_orders_client_request", table_name="orders")
    op.drop_column("orders", "client_request_id")
