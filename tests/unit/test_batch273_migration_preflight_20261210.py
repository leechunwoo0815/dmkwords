# tests/unit/test_batch273_migration_preflight_20261210.py — X-06：迁移半截态可重跑
"""外部终审 X-06：MySQL DDL 非事务，迁移中途失败会留下"改了一半 + 版本没前进"的库，
重跑撞 `Duplicate column name`，永远上不去。

本文件钉住四条口径：
1. 守卫幂等：已生效的列/索引/表再次执行 = no-op（返回 False），不抛异常；
2. downgrade 对称：重复删不炸；
3. **真迁移重跑**：对两个待上线迁移各跑两遍 `upgrade()`，第二遍不许抛
   （修复前这里必红：`Duplicate column` / `Table already exists`）；
4. 失败诊断：`diagnose` 打印核对 SQL 与三条出路后**原样重抛**（不吞异常）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from backend.database import engine
from scripts import migration_preflight as pf

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"

#: 待上线（生产迁移头之后）的两个迁移——X-06 的直接受益对象
PENDING = (
    ("b273_mig_d7c2", "d7c2e9a4b1f6_client_request_id.py"),
    ("b273_mig_e8a4", "e8a4c1d9b7f3_book_media_import_jobs.py"),
)


def _load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, VERSIONS / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_guards_are_idempotent():
    """表/列/索引三种 DDL：第二次执行返回 False 且不抛。"""
    table = "tmp_preflight_probe_273"
    with engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        try:
            assert pf.create_table_if_missing(
                ops, table, sa.Column("id", sa.Integer(), primary_key=True)
            )
            assert not pf.create_table_if_missing(
                ops, table, sa.Column("id", sa.Integer(), primary_key=True)
            ), "表已存在 → 跳过（半截态重跑的关键）"

            assert pf.add_column_if_missing(ops, table, sa.Column("name", sa.String(8)))
            assert not pf.add_column_if_missing(ops, table, sa.Column("name", sa.String(8)))
            assert pf.has_column(ops, table, "name")

            assert pf.create_index_if_missing(ops, "ix_tmp_probe_273_name", table, ["name"])
            assert not pf.create_index_if_missing(ops, "ix_tmp_probe_273_name", table, ["name"])
            assert pf.has_index(ops, table, "ix_tmp_probe_273_name")
        finally:
            pf.drop_table_if_exists(ops, table)
        assert not pf.has_table(ops, table)


def test_downgrade_guards_are_idempotent():
    """downgrade 方向重复执行同样不炸（避免"降级失败后卡在半路"）。"""
    table = "tmp_preflight_probe_273b"
    with engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        try:
            pf.create_table_if_missing(ops, table, sa.Column("id", sa.Integer(), primary_key=True))
            pf.add_column_if_missing(ops, table, sa.Column("name", sa.String(8)))
            assert pf.create_index_if_missing(ops, "ix_tmp_probe_273b", table, ["id"])
            assert pf.drop_index_if_exists(ops, "ix_tmp_probe_273b", table)
            assert not pf.drop_index_if_exists(ops, "ix_tmp_probe_273b", table)
            # 删普通列（主键列 MySQL 不允许裸 DROP，与守卫无关）
            assert pf.drop_column_if_exists(ops, table, "name")
            assert not pf.drop_column_if_exists(ops, table, "name")
        finally:
            pf.drop_table_if_exists(ops, table)


def test_pending_migrations_are_rerunnable(capsys):
    """**核心回归**：两个待上线迁移各跑两遍 upgrade()。

    测试库已迁到 head，所以两遍都走"全部已生效"分支——修复前第一遍就会
    撞 `Duplicate column name`（d7c2…）与 `Table already exists`（e8a4…）。
    第二遍还必须打印跳过标记：证明是**守卫在起作用**，而不是迁移碰巧没执行 DDL。
    """
    modules = [_load(name, filename) for name, filename in PENDING]
    # 批 296（全量门禁暴露的测试隔离）：重跑历史迁移 d7c2 会把已被 b3f8 取代的窄唯一索引
    # 重新建回来（head 库上 b3f8 已 drop 它）；不清理则同 xdist worker 后续用例撞旧索引。
    b293 = _load("b293_mig_b3f8", "b3f8c1d9e2a4_scope_idempotency_indexes.py")
    with engine.begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            try:
                for module in modules:
                    module.upgrade()
                    module.upgrade()
            finally:
                b293.upgrade()  # 幂等恢复 head 索引（drop 旧窄索引 / 缺则补新作用域索引）

    out = capsys.readouterr().out
    assert out.count(pf.SKIP_PREFIX) >= 2, "两次重跑都应打印「已生效，跳过」"


def test_diagnose_prints_checks_then_reraises(capsys):
    """诊断只打印、不改语义：异常必须原样抛出（吞掉就等于"迁移静默失败"）。"""
    with engine.begin() as conn:
        ops = Operations(MigrationContext.configure(conn))
        with pytest.raises(RuntimeError, match="boom"):
            with pf.diagnose(ops, "deadbeef273", ["SELECT 1 AS check_sql_for_273"]):
                raise RuntimeError("boom")

    out = capsys.readouterr().out
    assert "迁移失败诊断" in out
    assert "deadbeef273" in out
    assert "SELECT 1 AS check_sql_for_273" in out, "必须打印迁移自己声明的核对 SQL"
    assert "alembic stamp" in out, "第一条出路：全部已生效 → stamp"
    assert "backups/pre-migrate" in out, "第三条出路：用迁移前备份恢复"
