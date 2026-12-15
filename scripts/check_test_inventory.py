#!/usr/bin/env python
"""测试清单审计（R11，2026-11-30）：把「删测试 + 同步下调基线」这条路封死。

## 为什么需要（专家复审 R11 实证）
`min_passed` 只核对**数量**：删 3 条测试、把基线从 1524 手动改成 1521，门禁照绿。
B5-1 的"只升不降"只管自动回写，管不住手改。真正要钉的是**身份**而不只是数量：
哪些用例必须存在（按 nodeid），少了哪一条。

## 规则
- 现收集集 ⊂ 清单 → 缺的 nodeid 即**疑似删测**，必须逐条在 `tests/inventory_removals.txt`
  里声明（`nodeid  # 理由`，支持 `fnmatch` 通配——参数化用例改名用 `test_x*` 即可）；
- **过期豁免判红**：清单里写了、但本次并没有真的消失 → 说明豁免没人清理（会掩盖未来的删测）；
- 新增用例**自动入清单**（只增不减，和 `gate_baseline.json` 同一套路），CI 侧
  `git diff --exit-code -- tests/test_inventory.json` 保证清单只能来自一次真实收集。

## 用法
    python scripts/check_test_inventory.py            # 门禁用（= --check）
    python scripts/check_test_inventory.py --check
    python scripts/check_test_inventory.py --write    # 首次落地/大改后重建清单
    python scripts/check_test_inventory.py --self-test

退出码：0=OK / 1=缺测或豁免过期 / 2=用法或收集失败。
"""

from __future__ import annotations

import fnmatch
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
INVENTORY = ROOT / "tests" / "test_inventory.json"
REMOVALS = ROOT / "tests" / "inventory_removals.txt"

#: 批 285（七维 P2）：测试清单/基线不能一起改小到任意值。低于此硬下限直接判红，
#: 需显式修改本常量（代码 review 可见）——与 gate_baseline 的 2200 下限呼应。
MIN_INVENTORY_COUNT = 2200


def collect_nodeids(*, cwd: pathlib.Path = ROOT, timeout: int = 900) -> list[str]:
    """跑一次 `pytest --collect-only` 取全量 nodeid（不执行用例、不连库）。"""
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/unit",
        "-q",
        "--collect-only",
        "-p",
        "no:cacheprovider",
    ]
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    # 2026-12-08 审计 P3-2：原实现只看"有没有 nodeid"，pytest 收集**部分成功**（有 nodeid
    # 但退出码非零，例如某个文件 import 失败）时会继续按残缺清单对比，缺的用例被当成
    # "已删除"或被静默忽略。非零退出 = 收集不完整，直接判红。
    if proc.returncode != 0:
        tail = (proc.stdout[-2000:] + proc.stderr[-2000:]).strip()
        raise RuntimeError(
            f"pytest --collect-only 退出码 {proc.returncode}（收集不完整）：\n{tail}"
        )
    nodeids = sorted(
        {
            line.strip()
            for line in proc.stdout.splitlines()
            if line.startswith("tests/") and "::" in line
        }
    )
    if not nodeids:
        tail = (proc.stdout[-2000:] + proc.stderr[-2000:]).strip()
        raise RuntimeError(f"收集不到任何用例（pytest 退出码 {proc.returncode}）：\n{tail}")
    return nodeids


def parse_removals(text: str) -> list[tuple[str, str]]:
    """解析豁免清单：`pattern  # 理由`；无理由的行直接判为用法错误。"""
    rows: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "#" not in line:
            raise ValueError(f"豁免必须写理由（`nodeid  # 为什么删`）：{line}")
        pattern, _, reason = line.partition("#")
        pattern, reason = pattern.strip(), reason.strip()
        if not pattern or not reason:
            raise ValueError(f"豁免格式不完整：{line}")
        rows.append((pattern, reason))
    return rows


def compare(
    current: list[str], inventory: list[str], removals: list[tuple[str, str]]
) -> dict[str, list[str]]:
    """→ {"added", "missing", "unexplained", "stale_patterns"}。"""
    cur, inv = set(current), set(inventory)
    missing = sorted(inv - cur)
    added = sorted(cur - inv)
    patterns = [p for p, _ in removals]
    unexplained = [n for n in missing if not any(fnmatch.fnmatchcase(n, p) for p in patterns)]
    stale = [p for p in patterns if not any(fnmatch.fnmatchcase(n, p) for n in missing)]
    return {"added": added, "missing": missing, "unexplained": unexplained, "stale_patterns": stale}


def load_inventory(path: pathlib.Path = INVENTORY) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    ids = data.get("nodeids")
    if not isinstance(ids, list) or not ids:
        raise ValueError("tests/test_inventory.json 里没有 nodeids（清单为空 = 判据恒绿）")
    return sorted(str(x) for x in ids)


def merged_inventory(
    current: list[str], old: list[str], removals: list[tuple[str, str]]
) -> list[str]:
    """`--write` 的落盘内容 = 老清单 ∪ 本次收集 − **已声明豁免**的 nodeid。

    X-11（2026-12-06 终审 P1）：原先 `--write` 直接用本次收集覆盖清单 → 删测后跑一次
    `--write` 就把"删除"写成了"从来不存在"，检查转绿（审查已实测复现）。现在：
    · 新增自动入清单（老行为不变）；
    · 删除**不许**被 `--write` 抹掉——老 nodeid 会留在清单里，下一次 `--check` 继续判红，
      直到有人把它写进 `tests/inventory_removals.txt`（有理由、可审计）；
    · 写了豁免的条目才允许从清单移除（否则"豁免+--write"会永久堵住清单）。
    """
    cur = set(current)
    keep = set(old) | cur
    patterns = [p for p, _ in removals]
    for nodeid in list(keep):
        if nodeid not in cur and any(fnmatch.fnmatchcase(nodeid, p) for p in patterns):
            keep.discard(nodeid)
    return sorted(keep)


def save_inventory(nodeids: list[str], path: pathlib.Path = INVENTORY) -> bool:
    """写清单（内容不变则不落盘，避免无意义 diff）。返回是否改动。"""
    old = []
    if path.exists():
        try:
            old = load_inventory(path)
        except (ValueError, json.JSONDecodeError):
            old = []
    if old == nodeids:
        return False
    payload = {
        "note": "单测 nodeid 清单（R11）：删测必须写进 tests/inventory_removals.txt；"
        "新增用例由门禁自动追加，请随本批提交。",
        "count": len(nodeids),
        "nodeids": nodeids,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return True


def _self_test() -> int:
    problems: list[str] = []

    def expect(name: str, got, want) -> None:
        if got != want:
            problems.append(f"{name}: got {got!r}, want {want!r}")

    inv = ["tests/unit/test_a.py::test_one", "tests/unit/test_a.py::test_two"]
    # ① 无变化
    r = compare(inv, inv, [])
    expect("no-change", (r["added"], r["unexplained"], r["stale_patterns"]), ([], [], []))
    # ② 删一条且未豁免 → 判红
    r = compare(inv[:1], inv, [])
    expect("unexplained", r["unexplained"], ["tests/unit/test_a.py::test_two"])
    # ③ 删一条且有豁免 → 放行
    r = compare(inv[:1], inv, [("tests/unit/test_a.py::test_two", "合并到 test_one")])
    expect("explained", (r["unexplained"], r["stale_patterns"]), ([], []))
    # ④ 参数化改名用通配
    inv_p = ["tests/unit/test_a.py::test_p[x-1]", "tests/unit/test_a.py::test_p[x-2]"]
    cur_p = ["tests/unit/test_a.py::test_p[y-1]", "tests/unit/test_a.py::test_p[y-2]"]
    r = compare(cur_p, inv_p, [("tests/unit/test_a.py::test_p*", "参数改名")])
    expect("wildcard", r["unexplained"], [])
    # ⑤ 豁免写了但没真的消失 → 过期判红
    r = compare(inv, inv, [("tests/unit/test_a.py::test_two", "早就恢复了")])
    expect("stale", r["stale_patterns"], ["tests/unit/test_a.py::test_two"])
    # ⑥ 新增自动入清单
    r = compare(inv + ["tests/unit/test_a.py::test_new"], inv, [])
    expect("added", r["added"], ["tests/unit/test_a.py::test_new"])
    # ⑦ 豁免行缺理由 → 用法错误
    try:
        parse_removals("tests/unit/test_a.py::test_two\n")
    except ValueError:
        pass
    else:
        problems.append("no-reason: 缺理由的豁免没有被拒")
    # ⑧ X-11：「删测 + --write」仍必须红——写清单只许追加，除非写了豁免
    merged = merged_inventory(current=["tests/unit/test_a.py::test_one"], old=inv, removals=[])
    r = compare(["tests/unit/test_a.py::test_one"], merged, [])
    expect("write-keeps-removed", r["unexplained"], ["tests/unit/test_a.py::test_two"])
    # ⑨ 写了豁免的删除，--write 才允许从清单移除（否则豁免永远清不掉）
    merged = merged_inventory(
        current=["tests/unit/test_a.py::test_one"],
        old=inv,
        removals=[("tests/unit/test_a.py::test_two", "合并进 test_one")],
    )
    expect("write-honors-exemption", merged, ["tests/unit/test_a.py::test_one"])

    if problems:
        print("✗ S1 注入自检失败：")
        for p in problems:
            print(f"   {p}")
        return 1
    print(
        "✓ S1 注入自检通过（无变化/删测/豁免/通配/过期/新增/缺理由/写清单不可删测/豁免可清 九类样本）"
    )
    return 0


def main(argv: list[str]) -> int:
    if "--self-test" in argv:
        return _self_test()
    write_mode = "--write" in argv
    try:
        current = collect_nodeids()
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"✗ 收集失败：{exc}")
        return 2

    if write_mode:
        # X-11：写清单 = 追加（新增入清单），**不许**用本次收集覆盖掉"凭空消失"的用例；
        # 只有写进 inventory_removals.txt 的删除才允许从清单移除。
        try:
            old = load_inventory() if INVENTORY.exists() else []
        except (ValueError, json.JSONDecodeError):
            old = []
        try:
            removals = (
                parse_removals(REMOVALS.read_text(encoding="utf-8")) if REMOVALS.exists() else []
            )
        except ValueError as exc:
            print(f"✗ tests/inventory_removals.txt 格式错：{exc}")
            return 2
        merged = merged_inventory(current, old, removals)
        changed = save_inventory(merged)
        kept = len(set(old) - set(merged))
        print(
            f"{'已写入' if changed else '无变化'}：tests/test_inventory.json"
            f"（{len(merged)} 条；新增 {len(set(merged) - set(old))}，"
            f"按豁免移除 {kept}）"
        )
        missing = sorted(set(old) - set(current))
        unexplained = [n for n in missing if n in set(merged)]
        if unexplained:
            print(
                f"⚠ 有 {len(unexplained)} 条用例本次未收集到且未写豁免——清单**保留**了它们，"
                "下次 `--check` 仍会判红（要删请写 tests/inventory_removals.txt）"
            )
        return 0

    if len(current) < MIN_INVENTORY_COUNT:
        print(
            f"✗ 本次只收集到 {len(current)} 条用例，低于硬下限 {MIN_INVENTORY_COUNT}"
            "（删测不能靠同步下调清单/基线洗绿；确属大规模删测请显式改 MIN_INVENTORY_COUNT）"
        )
        return 1
    try:
        inventory = load_inventory()
    except (ValueError, json.JSONDecodeError, FileNotFoundError) as exc:
        print(
            f"✗ 清单不可用（{exc}）——首次落地请跑 `python scripts/check_test_inventory.py --write`"
        )
        return 2
    try:
        removals = parse_removals(REMOVALS.read_text(encoding="utf-8")) if REMOVALS.exists() else []
    except ValueError as exc:
        print(f"✗ tests/inventory_removals.txt 格式错：{exc}")
        return 2

    result = compare(current, inventory, removals)
    if result["unexplained"]:
        print(f"✗ 有 {len(result['unexplained'])} 条用例凭空消失（既不在清单里、也没有豁免）：")
        for nodeid in result["unexplained"][:20]:
            print(f"   {nodeid}")
        print("  确属删测/改名：在 tests/inventory_removals.txt 写 `nodeid  # 理由`")
        return 1
    if result["stale_patterns"]:
        print(f"✗ 有 {len(result['stale_patterns'])} 条豁免已过期（对应的用例并没有消失）：")
        for pattern in result["stale_patterns"]:
            print(f"   {pattern}")
        print("  过期豁免会掩盖未来的删测——请删掉这些行")
        return 1

    if result["added"]:
        save_inventory(current)
        print(
            f"✓ 新增 {len(result['added'])} 条用例已入清单（共 {len(current)} 条）"
            "——请随本批提交 tests/test_inventory.json"
        )
    else:
        print(f"✓ 测试清单 OK：{len(current)} 条，无缺失、无过期豁免")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
