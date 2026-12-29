"""playback traces (batch 325)

Revision ID: c5f3a8d2e6b1
Revises: c4e7a9b2d6f1
Create Date: 2026-12-29 20:00:00.000000

播放页全流程诊断轨迹：客户端逐事件批量上报，后端按会话时序落库（客户端时间戳 +
服务端接收时间）。保留 14 天由 scripts/purge_soft_deleted.py 清理。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic import op
from scripts.migration_preflight import (
    create_index_if_missing,
    create_table_if_missing,
    diagnose,
    drop_index_if_exists,
    drop_table_if_exists,
)

revision: str = "c5f3a8d2e6b1"
down_revision: str | Sequence[str] | None = "c4e7a9b2d6f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT TABLE_NAME FROM information_schema.TABLES"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'playback_traces';",
    "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'playback_traces' ORDER BY ORDINAL_POSITION;",
    "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'playback_traces'"
    " ORDER BY INDEX_NAME, SEQ_IN_INDEX;",
)


def upgrade() -> None:
    with diagnose(op, revision, CHECK_SQL):
        create_table_if_missing(
            op,
            "playback_traces",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="主键"),
            sa.Column("parent_id", sa.Integer(), nullable=False, comment="家长 ID（鉴权来源）"),
            sa.Column("child_id", sa.Integer(), nullable=True, comment="孩子 ID"),
            sa.Column("book_id", sa.Integer(), nullable=True, comment="书目 ID"),
            sa.Column(
                "session_id", sa.String(length=64), nullable=False, comment="客户端播放会话 ID"
            ),
            sa.Column("seq", sa.Integer(), nullable=False, comment="会话内事件序号（从 1 递增）"),
            sa.Column(
                "client_ts", sa.BigInteger(), nullable=False, comment="客户端事件时间戳（毫秒）"
            ),
            sa.Column("tag", sa.String(length=64), nullable=False, comment="事件名"),
            sa.Column("detail", sa.Text(), nullable=False, comment="事件明细 JSON 字符串"),
            sa.Column(
                "platform",
                sa.String(length=16),
                nullable=False,
                server_default=sa.text("''"),
                comment="平台 ios/android/ohos/devtools",
            ),
            sa.Column(
                "received_at",
                mysql.DATETIME(fsp=3),
                nullable=False,
                comment="服务端接收时间（毫秒精度）",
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
            "uq_playback_traces_parent_session_seq",
            "playback_traces",
            ["parent_id", "session_id", "seq"],
            unique=True,
        )
        create_index_if_missing(
            op,
            "ix_playback_traces_session_ts",
            "playback_traces",
            ["session_id", "client_ts"],
        )
        create_index_if_missing(
            op,
            "ix_playback_traces_book_received",
            "playback_traces",
            ["book_id", "received_at"],
        )
        create_index_if_missing(
            op,
            "ix_playback_traces_child_received",
            "playback_traces",
            ["child_id", "received_at"],
        )
        create_index_if_missing(
            op,
            "ix_playback_traces_received",
            "playback_traces",
            ["received_at"],
        )


def downgrade() -> None:
    drop_index_if_exists(op, "ix_playback_traces_received", "playback_traces")
    drop_index_if_exists(op, "ix_playback_traces_child_received", "playback_traces")
    drop_index_if_exists(op, "ix_playback_traces_book_received", "playback_traces")
    drop_index_if_exists(op, "ix_playback_traces_session_ts", "playback_traces")
    drop_index_if_exists(op, "uq_playback_traces_parent_session_seq", "playback_traces")
    drop_table_if_exists(op, "playback_traces")
