"""media import result_json -> MEDIUMTEXT + list/count indexes (batch 282)

Revision ID: d4e9b2c7f1a6
Revises: b3d8f1a6c4e2
Create Date: 2026-12-14 18:05:00.000000

七维质检 P1-6：`result_json` 原为 TEXT（64KB），约 640 本导入结果即溢出（MySQL 严格模式报错，
异常未 rollback → 任务永卡 running）。扩为 MEDIUMTEXT（16MB，5000 条明细约 600KB）。
同时补 P2 索引：订单收款方式/退款状态/收款时间、通知创建时间/已读时间/微信状态。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TEXT

from alembic import op
from scripts.migration_preflight import create_index_if_missing, diagnose, drop_index_if_exists

revision: str = "d4e9b2c7f1a6"
down_revision: str | Sequence[str] | None = "b3d8f1a6c4e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECK_SQL = (
    "SELECT DATA_TYPE FROM information_schema.COLUMNS"
    " WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'book_media_import_jobs'"
    " AND COLUMN_NAME = 'result_json';",
    "SELECT TABLE_NAME, INDEX_NAME FROM information_schema.STATISTICS"
    " WHERE TABLE_SCHEMA = DATABASE()"
    " AND INDEX_NAME IN ('ix_orders_pay_method','ix_orders_refund_status','ix_orders_paid_at',"
    "'ix_notifications_create_time','ix_notifications_read_at','ix_notifications_wechat_status');",
)


def _result_json_type() -> str:
    row = op.get_bind().execute(sa.text(CHECK_SQL[0])).scalar()
    return (row or "").lower()


def upgrade() -> None:
    """Upgrade schema（X-06 守卫：半截态可重跑）。"""
    with diagnose(op, revision, CHECK_SQL):
        # 只扩不缩；已是 MEDIUMTEXT 则跳过（重复执行安全）
        # 注释必须与模型一致：否则 `alembic check` 会判 modify_comment 漂移
        # （CI 全新库实测；dev 库此前手工补过注释，掩盖了这一点）。
        if _result_json_type() != "mediumtext":
            op.alter_column(
                "book_media_import_jobs",
                "result_json",
                existing_type=TEXT(),
                type_=MEDIUMTEXT(),
                existing_nullable=False,
                existing_comment=None,
                comment="逐 ISBN 结果（失败/跳过明细）",
            )
        else:
            op.alter_column(
                "book_media_import_jobs",
                "result_json",
                existing_type=MEDIUMTEXT(),
                comment="逐 ISBN 结果（失败/跳过明细）",
            )
        create_index_if_missing(op, "ix_orders_pay_method", "orders", ["pay_method", "is_deleted"])
        create_index_if_missing(
            op, "ix_orders_refund_status", "orders", ["refund_status", "is_deleted"]
        )
        create_index_if_missing(op, "ix_orders_paid_at", "orders", ["is_deleted", "paid_at"])
        create_index_if_missing(
            op, "ix_notifications_create_time", "notifications", ["create_time"]
        )
        create_index_if_missing(op, "ix_notifications_read_at", "notifications", ["read_at"])
        create_index_if_missing(
            op, "ix_notifications_wechat_status", "notifications", ["wechat_status"]
        )


def downgrade() -> None:
    """Downgrade schema（对称守卫；超 64KB 数据时拒绝缩列，不静默截断）。"""
    max_len = (
        op.get_bind()
        .execute(
            sa.text("SELECT COALESCE(MAX(CHAR_LENGTH(result_json)), 0) FROM book_media_import_jobs")
        )
        .scalar()
        or 0
    )
    if max_len > 65535:
        raise RuntimeError(
            "result_json 已有超过 64KB 的行，降级回 TEXT 会截断数据；请先归档/清理再降级"
        )
    drop_index_if_exists(op, "ix_notifications_wechat_status", "notifications")
    drop_index_if_exists(op, "ix_notifications_read_at", "notifications")
    drop_index_if_exists(op, "ix_notifications_create_time", "notifications")
    drop_index_if_exists(op, "ix_orders_paid_at", "orders")
    drop_index_if_exists(op, "ix_orders_refund_status", "orders")
    drop_index_if_exists(op, "ix_orders_pay_method", "orders")
    if _result_json_type() != "text":
        op.alter_column(
            "book_media_import_jobs",
            "result_json",
            existing_type=MEDIUMTEXT(),
            type_=TEXT(),
            existing_nullable=False,
        )
