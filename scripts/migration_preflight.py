# scripts/migration_preflight.py — 迁移可重跑守卫与半截态诊断（X-06，批 273）
"""MySQL 的 DDL **不是事务性的**：一条迁移里有多条语句时，中途失败会留下"半截态"——
前面的 `ADD COLUMN` / `CREATE TABLE` 已经生效，但 `alembic_version` 没前进。
下次重跑会在第一条已生效的语句上撞 `Duplicate column name` / `Duplicate key name`，
迁移**永远上不去**，而库里已经是"改了一半"的结构。

守卫的做法：每条 DDL 前先用 inspector 判"是不是已经生效"，已生效打印跳过、继续下一条。
于是三种状态都能安全重跑：

| 库当前状态 | 行为 |
|---|---|
| 完全没跑过 | 全部执行（与原始迁移一致） |
| 跑了一半 | 跳过已生效的，补齐剩下的 |
| 全部已生效（只是版本没前进） | 全部 no-op，再 `alembic stamp <rev>` 即可对齐 |

用法（迁移文件）：

    from alembic import op
    from scripts.migration_preflight import add_column_if_missing, diagnose

    CHECK_SQL = ["SELECT ... FROM information_schema.COLUMNS WHERE ..."]

    def upgrade() -> None:
        with diagnose(op, revision, CHECK_SQL):
            add_column_if_missing(op, "orders", sa.Column(...))

边界：
- 守卫**不改变迁移的目标结构**，只让"重复执行"安全；结构仍由 `alembic check` 与模型比对守护。
- `diagnose` 只在出错时打印核对 SQL 与三条出路，然后**原样重抛**——绝不吞异常。
- 助手放 `scripts/`：`alembic/` 目录不是可导入包（`alembic` 是第三方库），而
  `alembic.ini` 的 `prepend_sys_path = .` 让仓库根可导入，与 `env.py` 的 `backend.*` 导入同理。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Sequence
from typing import Any

import sqlalchemy as sa

#: 已生效时的统一前缀（运维在日志里一眼能看出"这是跳过、不是失败"）
SKIP_PREFIX = "[preflight] 已生效，跳过"


def _inspector(op: Any) -> sa.engine.Inspector:
    """每次现取 inspector：DDL 之后旧 inspector 的缓存会过期。"""
    return sa.inspect(op.get_bind())


def has_table(op: Any, table: str) -> bool:
    return bool(_inspector(op).has_table(table))


def has_column(op: Any, table: str, column: str) -> bool:
    if not has_table(op, table):
        return False
    return any(col["name"] == column for col in _inspector(op).get_columns(table))


def has_index(op: Any, table: str, name: str) -> bool:
    if not has_table(op, table):
        return False
    return any(idx["name"] == name for idx in _inspector(op).get_indexes(table))


def add_column_if_missing(op: Any, table: str, column: sa.Column) -> bool:
    """加列；列已存在则跳过。返回 True = 本次真的执行了 DDL。"""
    if has_column(op, table, column.name):
        print(f"{SKIP_PREFIX} {table}.{column.name}", flush=True)
        return False
    op.add_column(table, column)
    return True


def create_index_if_missing(
    op: Any, name: str, table: str, columns: Sequence[str], *, unique: bool = False
) -> bool:
    """建索引；同名索引已存在则跳过。返回 True = 本次真的执行了 DDL。"""
    if has_index(op, table, name):
        print(f"{SKIP_PREFIX} 索引 {table}.{name}", flush=True)
        return False
    op.create_index(name, table, list(columns), unique=unique)
    return True


def create_table_if_missing(op: Any, name: str, *columns: Any, **kwargs: Any) -> bool:
    """建表；表已存在则跳过（索引由调用方另行守卫）。返回 True = 本次真的执行了 DDL。"""
    if has_table(op, name):
        print(f"{SKIP_PREFIX} 表 {name}", flush=True)
        return False
    op.create_table(name, *columns, **kwargs)
    return True


def drop_column_if_exists(op: Any, table: str, column: str) -> bool:
    """删列；列不存在则跳过（downgrade 重复执行的对称守卫）。"""
    if not has_column(op, table, column):
        print(f"{SKIP_PREFIX} 无需删列 {table}.{column}", flush=True)
        return False
    op.drop_column(table, column)
    return True


def drop_index_if_exists(op: Any, name: str, table: str) -> bool:
    """删索引；索引不存在则跳过。"""
    if not has_index(op, table, name):
        print(f"{SKIP_PREFIX} 无需删索引 {table}.{name}", flush=True)
        return False
    op.drop_index(name, table_name=table)
    return True


def drop_table_if_exists(op: Any, table: str) -> bool:
    """删表；表不存在则跳过。"""
    if not has_table(op, table):
        print(f"{SKIP_PREFIX} 无需删表 {table}", flush=True)
        return False
    op.drop_table(table)
    return True


def _current_revision(op: Any) -> str:
    """读 `alembic_version`（只读；读不到就如实说读不到，不猜）。"""
    try:
        row = op.get_bind().execute(sa.text("SELECT version_num FROM alembic_version")).first()
        return row[0] if row else "(空)"
    except Exception as exc:  # 首次迁移时表还不存在；诊断阶段不允许再抛
        return f"(读取失败: {type(exc).__name__})"


@contextlib.contextmanager
def diagnose(op: Any, revision: str, checks: Sequence[str]) -> Iterator[None]:
    """迁移体包一层：出错时打印核对 SQL 与三条出路，然后**原样重抛**。

    为什么要有：原先失败只留一句 alembic 的 `Duplicate column name`，运维得自己猜
    "到底哪几条 DDL 生效了"。这里把"当前版本 + 该迁移涉及的表/列/索引核对 SQL + 出路"
    一次打全，照抄即可判断该 `stamp` 还是该清理残余。
    """
    try:
        yield
    except Exception as exc:
        print("\n===== 迁移失败诊断（X-06）=====", flush=True)
        print(f"迁移 revision : {revision}", flush=True)
        print(f"库内版本      : {_current_revision(op)}", flush=True)
        print(f"异常          : {type(exc).__name__}: {exc}", flush=True)
        print("\n-- 用下面这些 SQL 核对本迁移是否已部分生效（照抄执行）--", flush=True)
        for sql in checks:
            print(sql, flush=True)
        print(
            "\n-- 三条出路（按优先级）--\n"
            "1) 核对结果显示全部已生效 → `alembic stamp <revision>` 对齐版本即可；\n"
            "2) 只生效了一部分 → 手工删掉残余（DROP COLUMN/INDEX/TABLE），再 `alembic upgrade head`；\n"
            "   （本批之后的迁移都有可重跑守卫，重跑会自动越过已生效部分，通常无需手工清理）\n"
            "3) 拿不准或涉及数据改写 → 用部署时 pre-migrate 备份（backups/pre-migrate/）恢复后重来。\n"
            "处置结论写进 docs/25 部署记录；详见 docs/20「迁移半截态处置」。",
            flush=True,
        )
        print("===== 诊断结束（原异常继续抛出）=====\n", flush=True)
        raise
