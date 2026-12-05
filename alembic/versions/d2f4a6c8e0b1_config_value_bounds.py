"""config value bounds (B-02)

Revision ID: d2f4a6c8e0b1
Revises: c8f1a2b3d4e5
Create Date: 2026-12-05 10:00:00.000000

B-02（外部审查 P1，2026-12-05 专家答复明确为 P0 段唯一欠项）：

`system_configs` 加 `min_value` / `max_value`。此前 `ConfigService._coerce()` 只做类型转换，
`borrow_limit=0`、`deposit_amount=-5`、`quiz_pass_percent=1000` 都能存进库并**立即生效**——
一次手滑就能让全馆借不了书。

两条设计取舍：

1. 列用 `String(32)`：同一列要容纳 int 与 float 两类边界，且边界不参与 SQL 运算；
   接口层转 `float | None` 返回。`NULL` = 该侧不设限。
2. 回填从 `backend/common/config_bounds.py` 取（**迁移内 import，不复制常量**）。
   项目红线是"同一口径只能有一个来源"；复制一份到迁移里，下一次调整边界就会两份漂移。
   已应用过的历史不受未来修改影响（迁移只跑一次）；全新库随后由 `seed_configs` 写入同源边界。

**只加边界，不改业务值**：生产现值若已在值域外（运营期改过），本迁移不动它——
改业务值是运营决策；下一次修改会被服务端 422 拦住，运营可据此判断是否要改回。

downgrade：删两列。旧代码不读它们，回滚后行为回到"只校验类型"。
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2f4a6c8e0b1"
down_revision: str | Sequence[str] | None = "c8f1a2b3d4e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _bound_text(value: float | None) -> str | None:
    if value is None:
        return None
    return str(int(value)) if float(value).is_integer() else str(value)


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "system_configs",
        sa.Column(
            "min_value",
            sa.String(length=32),
            nullable=True,
            comment="允许最小值（数值类型；空=无下界）",
        ),
    )
    op.add_column(
        "system_configs",
        sa.Column(
            "max_value",
            sa.String(length=32),
            nullable=True,
            comment="允许最大值（数值类型；空=无上界）",
        ),
    )

    from backend.common.config_bounds import CONFIG_BOUNDS

    conn = op.get_bind()
    for key, (low, high) in CONFIG_BOUNDS.items():
        low_text = _bound_text(low)
        high_text = _bound_text(high)
        if low_text is not None:
            conn.execute(
                sa.text(
                    "UPDATE system_configs SET min_value = :v "
                    "WHERE config_key = :k AND min_value IS NULL"
                ),
                {"v": low_text, "k": key},
            )
        if high_text is not None:
            conn.execute(
                sa.text(
                    "UPDATE system_configs SET max_value = :v "
                    "WHERE config_key = :k AND max_value IS NULL"
                ),
                {"v": high_text, "k": key},
            )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("system_configs", "max_value")
    op.drop_column("system_configs", "min_value")
