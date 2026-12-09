"""refund: gateway submit in-flight marker (batch 261)

Revision ID: c1a9f3d7e5b2
Revises: f4b8c2d6e9a1
Create Date: 2026-12-09 10:00:00.000000

P0-01（2026-12-09 专家审计）：退款首次提交的响应未收口时，查单可把 `processing` 单
按 `NOT_FOUND` 置 `failed`，管理员换号重提 → 旧响应迟到时可能把新 attempt 结算为已退款，
两个商户退款单号各出款一次。

`gateway_submitting_at` 与 `out_refund_no` 在 Phase 1 同事务写入、Phase 3 清除：
在途 TTL 内查单拒绝；旧响应锁内复查单号/状态，不一致只写审计不改状态。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c1a9f3d7e5b2"
down_revision: str | Sequence[str] | None = "f4b8c2d6e9a1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "refund_requests",
        sa.Column(
            "gateway_submitting_at",
            sa.DateTime(),
            nullable=True,
            comment="本 attempt 提交在途标记时间",
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("refund_requests", "gateway_submitting_at")
