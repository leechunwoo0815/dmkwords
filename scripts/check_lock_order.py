#!/usr/bin/env python3
"""锁序守卫（2026-12-08 审计 P1-01/P1-02）。

背景：`backend/domain/identity/lock_order.py` 把全局锁序写成
`Child → Order → RefundRequest → Withdrawal → Deposit`，但 2026-12 新增的两个文件
（`order_refund_apply.py` 先锁 Order、`refund_abandon.py` 反向锁）都违反了它——
**成文规则没有执行机制，等于没有**。本检查器把两条判据机械化：

A. **直接行锁只许减少**：`identity/` 下除 `lock_order.py` 外，`.with_for_update()` 的
   出现次数与基线（`scripts/lock_order_baseline.json`）比较；某个文件计数增加或出现新文件
   → 红。新增加锁请走 `lock_order.lock_*` 原语（它会保证 populate_existing 与锁序）。
   计数减少时自动提示更新基线。

B. **下游锁必须在 Child 之后**：同一函数内调用
   `lock_order.lock_order / lock_refund_request / lock_withdrawal / lock_order_for_settle`
   之前，必须先有 `lock_child / lock_child_then_order / lock_child_then_order_by_no`
   （或等价的组合原语）。违反 → 红（这正是 P1-01/P1-02 的形态）。

用法：
    python scripts/check_lock_order.py
    python scripts/check_lock_order.py --self-test
    python scripts/check_lock_order.py --update-baseline   # 计数确实减少后刷新基线
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
IDENTITY = ROOT / "backend" / "domain" / "identity"
BASELINE = ROOT / "scripts" / "lock_order_baseline.json"
SANCTIONED = "lock_order.py"

CHILD_FIRST_CALLS = {
    "lock_child",
    "lock_child_then_order",
    "lock_child_then_order_by_no",
}
DOWNSTREAM_CALLS = {
    "lock_order",
    "lock_order_for_settle",
    "lock_refund_request",
    "lock_withdrawal",
    "lock_deposit",
}


def _attr_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def analyze_source(src: str) -> tuple[int, list[str]]:
    """返回 (直接 with_for_update 次数, 锁序违规描述列表)。"""
    tree = ast.parse(src)
    direct = sum(
        1
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and n.func.attr == "with_for_update"
    )

    violations: list[str] = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        # 按行号排序：`ast.walk` 是 BFS，不能用来判断"谁先调用"
        calls: list[tuple[int, str]] = []
        for node in ast.walk(fn):
            name = _attr_name(node)
            if name in CHILD_FIRST_CALLS or name in DOWNSTREAM_CALLS:
                calls.append((getattr(node, "lineno", 0), name))
        seen_child = False
        for _, name in sorted(calls):
            if name in CHILD_FIRST_CALLS:
                seen_child = True
            elif name in DOWNSTREAM_CALLS and not seen_child:
                violations.append(
                    f"{fn.name}(): 先调用 lock_order.{name}() 而此前没有 lock_child*()"
                )
    return direct, violations


def scan() -> tuple[dict[str, int], list[str]]:
    counts: dict[str, int] = {}
    problems: list[str] = []
    for path in sorted(IDENTITY.rglob("*.py")):
        rel = str(path.relative_to(IDENTITY))
        if rel == SANCTIONED:
            continue
        direct, violations = analyze_source(path.read_text(encoding="utf-8"))
        if direct:
            counts[rel] = direct
        for v in violations:
            problems.append(f"{path.relative_to(ROOT)}: {v}")
    return counts, problems


def load_baseline() -> dict[str, int]:
    if not BASELINE.is_file():
        return {}
    return dict(json.loads(BASELINE.read_text(encoding="utf-8")).get("files", {}))


def compare(counts: dict[str, int], baseline: dict[str, int]) -> tuple[list[str], list[str]]:
    increases: list[str] = []
    decreases: list[str] = []
    for rel, n in sorted(counts.items()):
        old = baseline.get(rel, 0)
        if n > old:
            increases.append(f"{rel}: {old} → {n} 处直接 with_for_update")
    for rel, old in sorted(baseline.items()):
        n = counts.get(rel, 0)
        if n < old:
            decreases.append(f"{rel}: {old} → {n}（可刷新基线）")
    return increases, decreases


def _self_test() -> int:
    problems: list[str] = []

    def expect(name: str, got, want) -> None:
        if got != want:
            problems.append(f"{name}: got {got!r}, want {want!r}")

    direct, bad = analyze_source("def f(db):\n    db.query(Child).with_for_update().first()\n")
    expect("direct-count", direct, 1)

    _, bad = analyze_source(
        "def f(db, oid):\n    lock_order.lock_order(db, oid)\n    lock_order.lock_child(db, 1)\n"
    )
    expect("order-before-child", len(bad), 1)

    _, bad = analyze_source(
        "def f(db, oid):\n    lock_order.lock_child(db, 1)\n    lock_order.lock_order(db, oid)\n"
    )
    expect("child-first", len(bad), 0)

    _, bad = analyze_source(
        "def f(db, oid):\n"
        "    lock_order.lock_child_then_order(db, oid)\n"
        "    lock_order.lock_refund_request(db, 2)\n"
    )
    expect("combined-helper", len(bad), 0)

    expect(
        "compare-increase",
        compare({"a.py": 2}, {"a.py": 1})[0],
        ["a.py: 1 → 2 处直接 with_for_update"],
    )
    expect("compare-new-file", compare({"b.py": 1}, {})[0], ["b.py: 0 → 1 处直接 with_for_update"])

    if problems:
        print("✗ check_lock_order 自检失败：")
        for p in problems:
            print(f"  - {p}")
        return 1
    print("✓ check_lock_order 自检通过（5 条）")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="identity 域锁序守卫")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--update-baseline", action="store_true", help="把当前计数写回基线")
    args = ap.parse_args()

    if args.self_test:
        return _self_test()

    counts, problems = scan()
    if args.update_baseline:
        BASELINE.write_text(
            json.dumps(
                {
                    "_comment": "identity 域直接 with_for_update 的存量计数（只许减少）；新增请用 lock_order.lock_*",
                    "files": counts,
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"✓ 基线已更新：{len(counts)} 个文件 / {sum(counts.values())} 处")
        return 0

    baseline = load_baseline()
    increases, decreases = compare(counts, baseline)
    if problems or increases:
        print("✗ 锁序检查未通过：")
        for p in problems:
            print(f"  - {p}")
        for i in increases:
            print(f"  - 新增直接行锁：{i}")
        if increases:
            print(
                "    改法：使用 backend/domain/identity/lock_order.py 的原语（含 populate_existing）"
            )
        return 1

    print(
        f"✓ 锁序检查通过：{len(counts)} 个文件 / {sum(counts.values())} 处存量直接行锁"
        f"（基线 {sum(baseline.values())}）"
    )
    for d in decreases:
        print(f"  · 存量减少：{d}（可跑 --update-baseline）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
