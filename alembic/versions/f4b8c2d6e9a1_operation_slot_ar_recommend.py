"""operation slot: AR-based recommendation settings (batch 255)

Revision ID: f4b8c2d6e9a1
Revises: e3a7c9d1f5b2
Create Date: 2026-12-07 14:10:00.000000

首页运营位（B-10）原来只有"手动书目 + 开关"。批 255 增加按孩子 AR 自动推荐：

- `mode`：auto / manual / hybrid（默认 hybrid：手动置顶 + 自动补足）/ off；
- `ar_window`：AR 匹配窗口（默认 ±0.5，不足自动放宽）；
- `display_limit`：首页展示本数（默认 6）；
- `exclude_read`：是否排除已读完/在借/已预约（默认 true）。

**迁移不种数据**：没有行时仍按"未配置 → 回落最新"处理；已有行用 server_default 补齐新列。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f4b8c2d6e9a1"
down_revision: str | Sequence[str] | None = "e3a7c9d1f5b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "operation_slots",
        sa.Column(
            "mode",
            sa.String(length=16),
            nullable=False,
            server_default="hybrid",
            comment="auto/manual/hybrid/off",
        ),
    )
    op.add_column(
        "operation_slots",
        sa.Column(
            "ar_window",
            sa.Numeric(precision=3, scale=1),
            nullable=False,
            server_default=sa.text("0.5"),
            comment="AR 匹配窗口（±）",
        ),
    )
    op.add_column(
        "operation_slots",
        sa.Column(
            "display_limit",
            sa.Integer(),
            nullable=False,
            server_default="6",
            comment="首页展示本数",
        ),
    )
    op.add_column(
        "operation_slots",
        sa.Column(
            "exclude_read",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("1"),
            comment="排除已读完/在借/已预约",
        ),
    )
    # 存量行已按 server_default 回填；随后撤掉默认值，让模型/迁移保持一致
    # （Python 侧 `default=` 仍负责新行的值，避免 alembic check 长期红）。
    for column in ("mode", "ar_window", "display_limit", "exclude_read"):
        op.alter_column("operation_slots", column, server_default=None)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("operation_slots", "exclude_read")
    op.drop_column("operation_slots", "display_limit")
    op.drop_column("operation_slots", "ar_window")
    op.drop_column("operation_slots", "mode")
