"""children archive flag (batch 274)

Revision ID: c4f7b2e8a9d1
Revises: e8a4c1d9b7f3
Create Date: 2026-12-10 13:30:00.000000

甲方现场：临期孩有订单 → 永久删不掉，管理端又没有"已删除孩子"视图，列表越堆越多。
口径（2026-12-10 甲方拍板）：**加归档，不硬删**——归档只影响管理端列表与写操作提示，
不删任何数据，家长端与历史订单不受影响。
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

revision: str = "c4f7b2e8a9d1"
down_revision: str | Sequence[str] | None = "e8a4c1d9b7f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'children'"
    " AND COLUMN_NAME IN ('is_archived','archived_at');",
    "SELECT INDEX_NAME, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'children'"
    " AND INDEX_NAME = 'ix_children_archived_status' ORDER BY SEQ_IN_INDEX;",
)


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        add_column_if_missing(
            op,
            "children",
            sa.Column(
                "is_archived",
                sa.SmallInteger(),
                nullable=False,
                server_default="0",
                comment="归档标记: 0=正常 1=已归档（仅管理端列表隐藏，不删数据）",
            ),
        )
        add_column_if_missing(
            op,
            "children",
            sa.Column("archived_at", sa.DateTime(), nullable=True, comment="归档时刻"),
        )
        create_index_if_missing(
            op, "ix_children_archived_status", "children", ["is_archived", "member_status"]
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫）。"""
    drop_index_if_exists(op, "ix_children_archived_status", "children")
    drop_column_if_exists(op, "children", "archived_at")
    drop_column_if_exists(op, "children", "is_archived")
