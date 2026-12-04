"""book difficulty bands — AR 档位范围 + 蓝思档位（2026-12-04）

为什么需要：客户 3000 本正在按对照表录书。AR 不再是单值而是 8 个离散档位
（0-0.9 / 1-2.4 / … / 6.4-6.9），蓝思是 13 个互相重叠的档位（BR 前缀 = 负值）。
原 `books.ar_level String(10)` 只能存单个数字，且 `CAST(ar_level AS DECIMAL)`
遇到 "0-0.9" 会静默变成 0（失败伪装成 0）。

口径：
- **纯新增可空列**，不动既有列、不强制回填（甲方裁决：存量惰性兼容）。
- `ar_level` 保留为“存量兼容代表值”（老版本小程序仍读它）；新书填 ar_min/ar_max。
- `lexile_status`：0=正常，1=原文无法解析（后台单本录入的逃生通道；导入强制表内档位）。

Revision ID: c8f1a2b3d4e5
Revises: b7e2c5a41d90
Create Date: 2026-12-04 16:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8f1a2b3d4e5"
down_revision: str | Sequence[str] | None = "b7e2c5a41d90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "books",
        sa.Column("ar_min", sa.Numeric(4, 1), nullable=True, comment="AR 档位下界（如 0）"),
    )
    op.add_column(
        "books",
        sa.Column("ar_max", sa.Numeric(4, 1), nullable=True, comment="AR 档位上界（如 0.9）"),
    )
    op.add_column(
        "books",
        sa.Column(
            "lexile",
            sa.String(32),
            nullable=True,
            comment="蓝思档位原文（如 BR70L-10L）",
        ),
    )
    op.add_column(
        "books",
        sa.Column(
            "lexile_min",
            sa.Integer(),
            nullable=True,
            comment="蓝思解析下界（BR 记负值）",
        ),
    )
    op.add_column(
        "books",
        sa.Column("lexile_max", sa.Integer(), nullable=True, comment="蓝思解析上界"),
    )
    op.add_column(
        "books",
        sa.Column(
            "lexile_status",
            sa.SmallInteger(),
            nullable=False,
            server_default="0",
            comment="0=正常 1=原文无法解析（不阻断保存）",
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("books", "lexile_status")
    op.drop_column("books", "lexile_max")
    op.drop_column("books", "lexile_min")
    op.drop_column("books", "lexile")
    op.drop_column("books", "ar_max")
    op.drop_column("books", "ar_min")
