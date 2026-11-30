# tests/unit/test_r10_orphan_coverage_20261130.py — 孤儿巡检覆盖面判据（R10）
"""专家复审 R10（2026-11-30）：B5-5 的 16 条检查只覆盖 15 个"外键样列"，漏掉
`children.parent_id`、`borrow_records.book_id`、`activity_enrollments.activity_id` 等，
"16 条全绿"因此被误读成"跨表引用完整"（过度结论）。

本文件把覆盖面变成**机械判据**，防的是"新增一列引用但巡检没跟上"这类静默漂移：
  1. 从 SQLAlchemy 元数据枚举全部 `*_id` / `*_by` 列，每一列必须**要么有检查、要么在
     豁免表且有非空理由**——新增列两处都不登记即红（核心）；
  2. `children.parent_id`（以及若存在 `book_id` / `activity_id`）必须被覆盖；
  3. 声明的检查数 ≥ 覆盖列数，且 cid 唯一（防止"声明 68 条实际跑 60 条"）；
  4. 运行期：注入一条 `children.parent_id` 孤儿必须被检出（`CHD-1`），
     并跑通脚本自带的 `--self-check`（含本批新列，事务内 + 回滚）。
"""

from __future__ import annotations

from backend.database import engine
from scripts.probe_orphans import (
    CHECKS,
    EXEMPTIONS,
    _scan,
    covered_columns,
    exempt_columns,
    reference_columns,
    self_check,
)


def test_every_reference_column_is_covered_or_exempted_with_reason():
    """R10 核心：元数据里每个 `*_id` / `*_by` 列都被登记；豁免必须写理由。"""
    refs = set(reference_columns())
    registered = covered_columns() | exempt_columns()
    missing = sorted(refs - registered)
    assert missing == [], (
        "以下引用列既无孤儿检查、也未进豁免表（新增列请在 scripts/probe_orphans.py 登记）：\n"
        + "\n".join(f"  {table}.{column}" for table, column in missing)
    )
    blank = sorted(f"{e.table}.{e.column}" for e in EXEMPTIONS if not e.reason.strip())
    assert blank == [], f"豁免列必须写明非空理由：{blank}"


def test_registry_entries_point_at_real_columns_and_do_not_overlap():
    """反向防漂移：检查/豁免指向的列必须真实存在；同一列不能既检查又豁免。"""
    refs = set(reference_columns())
    stale_checks = sorted(
        f"{c.cid} {c.child}.{c.fk}" for c in CHECKS if (c.child, c.fk) not in refs
    )
    stale_exemptions = sorted(
        f"{e.table}.{e.column}" for e in EXEMPTIONS if (e.table, e.column) not in refs
    )
    assert stale_checks == [], f"检查项指向不存在的模型列（改名/删列后忘同步）：{stale_checks}"
    assert stale_exemptions == [], f"豁免项指向不存在的模型列：{stale_exemptions}"
    both = sorted(covered_columns() & exempt_columns())
    assert both == [], f"同一列不能既做检查又豁免：{both}"


def test_children_reference_columns_are_covered():
    """R10 点名的漏网列：`children.parent_id` 必须覆盖；`book_id`/`activity_id` 若存在同样必须。"""
    refs = set(reference_columns())
    by_column = {(c.child, c.fk): c for c in CHECKS}
    required = [
        ("children", col)
        for col in ("parent_id", "book_id", "activity_id")
        if ("children", col) in refs
    ]
    assert ("children", "parent_id") in required, "元数据里应有 children.parent_id"
    for key in required:
        assert key in by_column, f"{key[0]}.{key[1]} 未被孤儿巡检覆盖"
    parent_check = by_column[("children", "parent_id")]
    assert (parent_check.parent, parent_check.parent_col) == ("parents", "id")


def test_check_count_is_not_less_than_covered_columns(capsys):
    """探针**实际跑出来**的检查行数 ≥ 覆盖列数（防止声明 68 条、实际只跑一部分）。"""
    covered = covered_columns()
    assert len(CHECKS) >= len(covered), f"检查数 {len(CHECKS)} < 覆盖列数 {len(covered)}"
    cids = [c.cid for c in CHECKS]
    assert len(cids) == len(set(cids)), f"检查 id 重复：{[x for x in cids if cids.count(x) > 1]}"
    # 干净测试库上 `_scan` 的每条检查恰好打印一行（表头除外，孤儿明细只在超阈值时出现）
    with engine.connect() as conn:
        _scan(conn, tolerance=0)
    out = capsys.readouterr().out
    rows = [line for line in out.splitlines() if line.strip() and not line.startswith("检查")]
    assert len(rows) == len(CHECKS), f"实际执行的检查行数 {len(rows)} != 声明数 {len(CHECKS)}"
    assert len(rows) >= len(covered)


def test_injected_children_parent_orphan_is_detected():
    """运行期反假绿：造一条 `children.parent_id` 孤儿，扫描必须报 CHD-1。"""
    from backend.database import SessionLocal
    from backend.domain.identity.models import Child

    db = SessionLocal()
    try:
        db.add(Child(parent_id=-987654321, name="R10 用例孤儿"))
        db.commit()
    finally:
        db.close()

    with engine.connect() as conn:
        over, details = _scan(conn, tolerance=0)
    joined = "\n".join(details)
    assert over >= 1, f"注入的孩子孤儿未被检出（details={details}）"
    assert "CHD-1" in joined, f"CHD-1 未报告注入的 children.parent_id 孤儿：{joined}"


def test_injected_book_orphan_is_detected():
    """运行期：`book_copies.book_id` 孤儿必须被 CPY-1 检出（书目录入错位是最常见来源）。"""
    from backend.database import SessionLocal
    from backend.domain.catalog.models import BookCopy

    db = SessionLocal()
    try:
        db.add(BookCopy(book_id=-987654321, copy_code="R10-ORPHAN-COPY", status="available"))
        db.commit()
    finally:
        db.close()

    with engine.connect() as conn:
        over, details = _scan(conn, tolerance=0)
    joined = "\n".join(details)
    assert over >= 1, f"注入的副本孤儿未被检出（details={details}）"
    assert "CPY-1" in joined, f"CPY-1 未报告注入的 book_copies.book_id 孤儿：{joined}"


def test_self_check_covers_new_columns_and_rolls_back():
    """`--self-check` 必须通过：本批新列（CHD-1/CPY-1/ENR-1/ENR-2）注入后检出并回滚。"""
    assert self_check() == 0
