"""books.deleted_at for deleted-list filtering (batch 275)

Revision ID: e5b3d8c2a7f1
Revises: c4f7b2e8a9d1
Create Date: 2026-12-10 15:10:00.000000

甲方：已删除页要能按删除时间筛、要批量恢复/批量永久删除/清空。
`books` 原先只有 create_time/update_time——删除后若再改过行，update_time 会漂。
本迁移加 `deleted_at` 并在删除/恢复时维护；历史已删除行按 `update_time` 回填（**近似值**，
docs/任务包已注明：删除后若该行又被改过，回填值会晚于真实删除时刻）。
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

revision: str = "e5b3d8c2a7f1"
down_revision: str | Sequence[str] | None = "c4f7b2e8a9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'books' AND COLUMN_NAME = 'deleted_at';",
    "SELECT INDEX_NAME, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'books'"
    " AND INDEX_NAME = 'ix_books_deleted_deleted_at' ORDER BY SEQ_IN_INDEX;",
    "SELECT COUNT(*) AS deleted_rows, SUM(deleted_at IS NULL) AS null_deleted_at"
    " FROM books WHERE is_deleted = 1;",
)

#: 历史行回填（近似：删除后若又被改过，update_time 晚于真实删除时刻）
BACKFILL_SQL = (
    "UPDATE books SET deleted_at = update_time WHERE is_deleted = 1 AND deleted_at IS NULL"
)


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑；回填幂等——只补 NULL）。"""
    with diagnose(op, revision, CHECK_SQL):
        add_column_if_missing(
            op,
            "books",
            sa.Column("deleted_at", sa.DateTime(), nullable=True, comment="软删时刻（恢复时清空）"),
        )
        create_index_if_missing(
            op, "ix_books_deleted_deleted_at", "books", ["is_deleted", "deleted_at"]
        )
        op.execute(sa.text(BACKFILL_SQL))


def downgrade() -> None:
    """Downgrade schema（对称守卫）。"""
    drop_index_if_exists(op, "ix_books_deleted_deleted_at", "books")
    drop_column_if_exists(op, "books", "deleted_at")
