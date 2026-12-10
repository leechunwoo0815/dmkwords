"""admin saved views (batch 279)

Revision ID: f1c6a4d8b2e9
Revises: e5b3d8c2a7f1
Create Date: 2026-12-10 17:40:00.000000

甲方：每次查同一批筛选条件都要重选。按账号保存筛选组合（只存参数，不存结果）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from scripts.migration_preflight import (
    create_index_if_missing,
    create_table_if_missing,
    diagnose,
    drop_index_if_exists,
    drop_table_if_exists,
)

revision: str = "f1c6a4d8b2e9"
down_revision: str | Sequence[str] | None = "e5b3d8c2a7f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT TABLE_NAME FROM information_schema.TABLES"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'admin_saved_views';",
    "SELECT INDEX_NAME, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'admin_saved_views'"
    " AND INDEX_NAME = 'uq_admin_saved_view_name' ORDER BY SEQ_IN_INDEX;",
)


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        create_table_if_missing(
            op,
            "admin_saved_views",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="主键"),
            sa.Column("admin_id", sa.Integer(), nullable=False, comment="所属账号"),
            sa.Column("page_key", sa.String(length=32), nullable=False, comment="页面标识"),
            sa.Column("name", sa.String(length=32), nullable=False, comment="视图名称"),
            sa.Column("params_json", sa.Text(), nullable=False, comment="筛选参数 JSON"),
            sa.Column(
                "is_default",
                sa.SmallInteger(),
                nullable=False,
                server_default="0",
                comment="1=进入页面自动应用",
            ),
            sa.Column("create_time", sa.DateTime(), nullable=False, comment="创建时间"),
            sa.Column("update_time", sa.DateTime(), nullable=False, comment="更新时间"),
            sa.Column(
                "is_deleted",
                sa.SmallInteger(),
                nullable=False,
                server_default="0",
                comment="软删除标记: 0=正常 1=已删除",
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        create_index_if_missing(
            op, "ix_admin_saved_views_admin_id", "admin_saved_views", ["admin_id"]
        )
        create_index_if_missing(
            op, "ix_admin_saved_views_page_key", "admin_saved_views", ["page_key"]
        )
        create_index_if_missing(
            op,
            "uq_admin_saved_view_name",
            "admin_saved_views",
            ["admin_id", "page_key", "name", "is_deleted"],
            unique=True,
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫）。"""
    drop_index_if_exists(op, "uq_admin_saved_view_name", "admin_saved_views")
    drop_index_if_exists(op, "ix_admin_saved_views_page_key", "admin_saved_views")
    drop_index_if_exists(op, "ix_admin_saved_views_admin_id", "admin_saved_views")
    drop_table_if_exists(op, "admin_saved_views")
