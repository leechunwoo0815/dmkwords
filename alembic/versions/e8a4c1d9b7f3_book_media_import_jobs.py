"""book media import jobs (batch 272)

Revision ID: e8a4c1d9b7f3
Revises: d7c2e9a4b1f6
Create Date: 2026-12-10 10:00:00.000000

甲方需求：按 ISBN 文件夹打包 zip，一次导入 2000 本书的封面/音频。
同步请求会被转码耗时拖死，故建任务表 + 后台线程，前端轮询进度。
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

revision: str = "e8a4c1d9b7f3"
down_revision: str | Sequence[str] | None = "d7c2e9a4b1f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 半截态核对 SQL（X-06）：失败时 `diagnose` 原样打印，运维照抄即可判断该 stamp 还是清残余
CHECK_SQL = (
    "SELECT TABLE_NAME, TABLE_ROWS FROM information_schema.TABLES"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'book_media_import_jobs';",
    "SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'book_media_import_jobs'"
    " AND INDEX_NAME = 'ix_book_media_import_jobs_status';",
)


def upgrade() -> None:
    """Upgrade schema（可重跑：X-06 守卫，半截态重跑自动越过已生效部分）。"""
    with diagnose(op, revision, CHECK_SQL):
        create_table_if_missing(
            op,
            "book_media_import_jobs",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="主键"),
            sa.Column("status", sa.String(length=16), nullable=False),
            sa.Column("source_name", sa.String(length=255), nullable=False, comment="上传文件名"),
            sa.Column(
                "current_isbn", sa.String(length=32), nullable=False, comment="当前处理的 ISBN"
            ),
            sa.Column(
                "cancel_requested",
                sa.SmallInteger(),
                nullable=False,
                server_default="0",
                comment="1=请求取消",
            ),
            sa.Column("total", sa.Integer(), nullable=False, comment="ISBN 文件夹总数"),
            sa.Column("processed", sa.Integer(), nullable=False, comment="已处理数"),
            sa.Column("succeeded", sa.Integer(), nullable=False, comment="成功数"),
            sa.Column("failed", sa.Integer(), nullable=False, comment="失败数"),
            sa.Column("skipped", sa.Integer(), nullable=False, comment="跳过数（未匹配/无文件）"),
            sa.Column(
                "result_json", sa.Text(), nullable=False, comment="逐 ISBN 结果（失败/跳过明细）"
            ),
            sa.Column("error", sa.Text(), nullable=False, comment="整体失败原因"),
            sa.Column("actor_id", sa.Integer(), nullable=True, comment="发起人 id"),
            sa.Column("actor_name", sa.String(length=64), nullable=False, comment="发起人显示名"),
            sa.Column("started_at", sa.DateTime(), nullable=True, comment="开始处理时间"),
            sa.Column("heartbeat_at", sa.DateTime(), nullable=True, comment="最近心跳时间"),
            sa.Column("finished_at", sa.DateTime(), nullable=True, comment="结束时间"),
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
            op, "ix_book_media_import_jobs_status", "book_media_import_jobs", ["status"]
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫：重复降级不炸）。"""
    drop_index_if_exists(op, "ix_book_media_import_jobs_status", "book_media_import_jobs")
    drop_table_if_exists(op, "book_media_import_jobs")
