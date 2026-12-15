"""refund source link — 退款单联动来源（S2，2026-12-01）

为什么需要：甲方现场核对「会员费退款 → 联动押金退款」时，只能看到押金状态变成"已退款"，
**看不出是哪一笔退款触发的**（R-310 自动生单的押金退款与订单退款之间没有字段关联，
只能从 reason 文案里猜）。订单时间线要"谁触发谁"就必须有显式引用。

口径：**纯新增可空列 + 索引**，不动既有列、不做数据回填——历史退款单没有可信的因果记录，
不猜（时间相邻不等于因果）。新写入点只有 `ensure_deposit_refund_on_withdrawal`
（会员费/观察期费退款成功 → 自动发起押金退款）与权益转让联动（同一函数族）。

Revision ID: b7e2c5a41d90
Revises: a43057e28e47
Create Date: 2026-12-01 14:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7e2c5a41d90"
down_revision: str | Sequence[str] | None = "a43057e28e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "refund_requests",
        sa.Column(
            "source_refund_id",
            sa.Integer(),
            nullable=True,
            comment="联动来源退款单 id",
        ),
    )
    op.create_index(
        "ix_refund_requests_source_refund_id",
        "refund_requests",
        ["source_refund_id"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_refund_requests_source_refund_id", table_name="refund_requests")
    op.drop_column("refund_requests", "source_refund_id")
