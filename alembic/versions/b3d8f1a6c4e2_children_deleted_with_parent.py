"""children deleted_with_parent marker (batch 281)

Revision ID: b3d8f1a6c4e2
Revises: f1c6a4d8b2e9
Create Date: 2026-12-14 17:10:00.000000

七维质检 P1-2：删家长会级联软删孩子，但没有"被级联"的标记 → 同号重建家长时无法只恢复
该恢复的那批孩子。加列（默认 0，历史已删行不受影响）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from scripts.migration_preflight import add_column_if_missing, diagnose, drop_column_if_exists

revision: str = "b3d8f1a6c4e2"
down_revision: str | Sequence[str] | None = "f1c6a4d8b2e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT COLUMN_NAME, COLUMN_TYPE, COLUMN_DEFAULT FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'children'"
    " AND COLUMN_NAME = 'deleted_with_parent';",
)


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        add_column_if_missing(
            op,
            "children",
            sa.Column(
                "deleted_with_parent",
                sa.SmallInteger(),
                nullable=False,
                server_default="0",
                comment="随家长删除标记: 1=被删家长级联软删（同号重建时自动恢复）",
            ),
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫）。"""
    drop_column_if_exists(op, "children", "deleted_with_parent")
