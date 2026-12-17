"""refund request manual_override persistence (batch 290A)

Revision ID: c4f8a2d6e1b3
Revises: d4e9b2c7f1a6
Create Date: 2026-12-17 15:00:00.000000

P0-13（S686）：线上原路退款由微信回调/查单异步落终态时，原先把 `manual_override`
固定传 False，导致审计 `refund.execute` 丢失人工放行标记。把本次执行的放行标记
持久化在退款单上，回调/查单落终态时按该值写审计。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from scripts.migration_preflight import add_column_if_missing, diagnose, drop_column_if_exists

revision: str = "c4f8a2d6e1b3"
down_revision: str | Sequence[str] | None = "d4e9b2c7f1a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT COLUMN_NAME, COLUMN_TYPE, COLUMN_DEFAULT FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'refund_requests'"
    " AND COLUMN_NAME = 'manual_override';",
)


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        add_column_if_missing(
            op,
            "refund_requests",
            sa.Column(
                "manual_override",
                sa.Boolean(),
                nullable=False,
                server_default="0",
                comment="本次执行是否人工放行（跨异步终态保留审计标记）",
            ),
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫）。"""
    with diagnose(op, revision, CHECK_SQL):
        drop_column_if_exists(op, "refund_requests", "manual_override")
