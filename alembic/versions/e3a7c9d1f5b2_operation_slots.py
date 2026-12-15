"""operation slots (B-10)

Revision ID: e3a7c9d1f5b2
Revises: d2f4a6c8e0b1
Create Date: 2026-12-05 18:10:00.000000

B-10（外部审查 P1）：首页「今日推荐」原先就是书库 `id` 倒序前 6 本，运营**完全不可控**。

表 `operation_slots`：一个位置一行，`slot_key` 唯一；
- `book_ids` 存 JSON 数组文本（保序 —— 运营排的顺序就是展示顺序）；
- `enabled` 关掉 = 回落默认排序（**一键回滚**：配置留着，事后可再打开）。

**迁移不种数据**：没有 `home_recommend` 行时，读取逻辑就按"未配置 → 回落最新 6 本"处理
（= 改造前行为）。种一行空配置反而会让"未配置"和"配了但为空"两种状态混在一起。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e3a7c9d1f5b2"
down_revision: str | Sequence[str] | None = "d2f4a6c8e0b1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "operation_slots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False, comment="主键"),
        sa.Column(
            "slot_key",
            sa.String(length=32),
            nullable=False,
            comment="位置标识（home_recommend）",
        ),
        sa.Column("book_ids", sa.Text(), nullable=False, comment="书目 ID 列表（JSON，保序）"),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            comment="关掉 = 回落默认排序",
        ),
        sa.Column("note", sa.String(length=200), nullable=False, comment="运营备注（便于回看）"),
        sa.Column("create_time", sa.DateTime(), nullable=False, comment="创建时间"),
        sa.Column("update_time", sa.DateTime(), nullable=False, comment="更新时间"),
        sa.Column(
            "is_deleted",
            sa.SmallInteger(),
            nullable=False,
            server_default=sa.text("0"),
            comment="软删除标记: 0=正常 1=已删除",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("slot_key", name="uq_operation_slot_key"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("operation_slots")
