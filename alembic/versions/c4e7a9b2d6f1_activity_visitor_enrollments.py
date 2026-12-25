"""activity visitor enrollments (batch 317)

Revision ID: c4e7a9b2d6f1
Revises: a308f1c7d2e9
Create Date: 2026-12-25 16:00:00.000000

访客活动报名（仅 99 元亲子活动）：手机号由微信快捷授权获取，独立于孩子报名/订单/退款/入场券；
同一活动同一手机号活跃态唯一（生成列 active_uniq_key + 唯一索引）。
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

revision: str = "c4e7a9b2d6f1"
down_revision: str | Sequence[str] | None = "a308f1c7d2e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACTIVE_VISITOR_UNIQ_KEY_SQL = (
    "IF(is_deleted = 0 AND status IN ('registered','checked_in'),"
    " CONCAT(activity_id, '-', phone), NULL)"
)

CHECK_SQL = (
    "SELECT TABLE_NAME FROM information_schema.TABLES"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activity_visitor_enrollments';",
    "SELECT COLUMN_NAME, COLUMN_TYPE, EXTRA, GENERATION_EXPRESSION FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activity_visitor_enrollments'"
    " AND COLUMN_NAME IN ('phone', 'status', 'active_uniq_key');",
    "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activity_visitor_enrollments'"
    " ORDER BY INDEX_NAME, SEQ_IN_INDEX;",
)


def upgrade() -> None:
    with diagnose(op, revision, CHECK_SQL):
        create_table_if_missing(
            op,
            "activity_visitor_enrollments",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="主键"),
            sa.Column("activity_id", sa.Integer(), nullable=False, comment="活动 ID"),
            sa.Column(
                "phone",
                sa.String(length=20),
                nullable=False,
                comment="微信授权手机号（仅用于活动签到核验）",
            ),
            sa.Column(
                "status",
                sa.String(length=24),
                nullable=False,
                comment="registered / checked_in / cancelled",
            ),
            sa.Column("checked_in_at", sa.DateTime(), nullable=True, comment="签到时间"),
            sa.Column("checked_in_by", sa.Integer(), nullable=True, comment="签到操作管理员"),
            sa.Column("cancel_reason", sa.String(length=200), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, comment="报名时间"),
            sa.Column(
                "active_uniq_key",
                sa.String(length=48),
                sa.Computed(ACTIVE_VISITOR_UNIQ_KEY_SQL, persisted=True),
                nullable=True,
                comment="活跃访客唯一键（生成列：活跃态=活动-手机号，其余 NULL）",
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
            op,
            "ix_activity_visitor_enrollments_activity_id",
            "activity_visitor_enrollments",
            ["activity_id"],
        )
        create_index_if_missing(
            op, "ix_activity_visitor_enrollments_status", "activity_visitor_enrollments", ["status"]
        )
        create_index_if_missing(
            op,
            "uq_activity_visitor_active_phone",
            "activity_visitor_enrollments",
            ["active_uniq_key"],
            unique=True,
        )


def downgrade() -> None:
    drop_index_if_exists(op, "uq_activity_visitor_active_phone", "activity_visitor_enrollments")
    drop_index_if_exists(
        op, "ix_activity_visitor_enrollments_activity_id", "activity_visitor_enrollments"
    )
    drop_index_if_exists(
        op, "ix_activity_visitor_enrollments_status", "activity_visitor_enrollments"
    )
    drop_table_if_exists(op, "activity_visitor_enrollments")
