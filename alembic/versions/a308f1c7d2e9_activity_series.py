"""activity series (batch 308)

Revision ID: a308f1c7d2e9
Revises: d9a4f2c8e1b7
Create Date: 2026-12-23 15:00:00.000000

常驻活动（99 元亲子课等每周固定场次）：
- 新表 `activity_series`：每周排期模板（星期/时间/时长/首次与结束日期/名额/费用/资格规则/封面）；
- `activities` 增加 `series_id`（常驻规则来源，普通活动为 NULL）、`enroll_rule`（生成时冻结的资格口径）、
  `series_weekly_text`（生成时冻结的「每周六 10:00」展示文案）；
- 唯一索引 `(series_id, start_at)` 防止同一规则同一开始时刻重复生成（普通活动 series_id=NULL，
  MySQL 唯一索引不比较 NULL）。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op
from scripts.migration_preflight import (
    add_column_if_missing,
    create_index_if_missing,
    create_table_if_missing,
    diagnose,
    drop_column_if_exists,
    drop_index_if_exists,
    drop_table_if_exists,
)

revision: str = "a308f1c7d2e9"
down_revision: str | Sequence[str] | None = "d9a4f2c8e1b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT TABLE_NAME FROM information_schema.TABLES"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activity_series';",
    "SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activities'"
    " AND COLUMN_NAME IN ('series_id', 'enroll_rule', 'series_weekly_text');",
    "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'activities'"
    " AND INDEX_NAME IN ('ix_activities_series_id', 'uq_activity_series_start')"
    " ORDER BY INDEX_NAME, SEQ_IN_INDEX;",
)


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        create_table_if_missing(
            op,
            "activity_series",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="主键"),
            sa.Column("title", sa.String(length=120), nullable=False, comment="活动名称"),
            sa.Column(
                "activity_type",
                sa.String(length=30),
                nullable=False,
                comment="活动类型",
            ),
            sa.Column(
                "weekday",
                sa.SmallInteger(),
                nullable=False,
                comment="每周几（1=周一…7=周日）",
            ),
            sa.Column("start_time", sa.Time(), nullable=False, comment="每场开始时间（本地时区）"),
            sa.Column(
                "duration_minutes",
                sa.Integer(),
                nullable=False,
                comment="单场时长（分钟）",
            ),
            sa.Column("first_date", sa.Date(), nullable=False, comment="首次开课日期"),
            sa.Column("end_date", sa.Date(), nullable=True, comment="结束日期（NULL=长期有效）"),
            sa.Column("location", sa.String(length=200), nullable=False, comment="地点"),
            sa.Column("max_quota", sa.Integer(), nullable=False, comment="每场最大报名人数"),
            sa.Column("fee", sa.Numeric(10, 2), nullable=False, comment="每场费用（元）"),
            sa.Column(
                "enroll_rule",
                sa.String(length=24),
                nullable=False,
                comment="报名资格规则：standard / non_member_once",
            ),
            sa.Column(
                "member_only",
                sa.SmallInteger(),
                nullable=False,
                comment="1=仅会员（仅 standard 规则使用；non_member_once 强制 0）",
            ),
            sa.Column(
                "enroll_deadline_hours_before",
                sa.Integer(),
                nullable=False,
                comment="开课前多少小时截止报名（0=开课前均可报）",
            ),
            sa.Column("description", sa.Text(), nullable=True, comment="活动介绍（复制到每场）"),
            sa.Column(
                "cover_path",
                sa.String(length=255),
                nullable=True,
                comment="封面（生成场次时复制路径）",
            ),
            sa.Column(
                "status",
                sa.String(length=16),
                nullable=False,
                comment="active / paused",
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
        create_index_if_missing(op, "ix_activity_series_status", "activity_series", ["status"])
        add_column_if_missing(
            op,
            "activities",
            sa.Column(
                "series_id",
                sa.Integer(),
                nullable=True,
                comment="常驻活动规则 ID（NULL=普通活动）",
            ),
        )
        add_column_if_missing(
            op,
            "activities",
            sa.Column(
                "enroll_rule",
                sa.String(length=24),
                nullable=True,
                comment="报名资格规则快照：standard / non_member_once",
            ),
        )
        add_column_if_missing(
            op,
            "activities",
            sa.Column(
                "series_weekly_text",
                sa.String(length=40),
                nullable=True,
                comment="常驻排期展示文案",
            ),
        )
        create_index_if_missing(op, "ix_activities_series_id", "activities", ["series_id"])
        create_index_if_missing(
            op,
            "uq_activity_series_start",
            "activities",
            ["series_id", "start_at"],
            unique=True,
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫：重复降级不炸）。"""
    drop_index_if_exists(op, "uq_activity_series_start", "activities")
    drop_index_if_exists(op, "ix_activities_series_id", "activities")
    drop_column_if_exists(op, "activities", "series_weekly_text")
    drop_column_if_exists(op, "activities", "enroll_rule")
    drop_column_if_exists(op, "activities", "series_id")
    drop_index_if_exists(op, "ix_activity_series_status", "activity_series")
    drop_table_if_exists(op, "activity_series")
