#!/usr/bin/env python
"""门禁 skip 审计（W8-D11，2026-10-28 B4 批；R11 加固，2026-11-30）。

## 为什么需要
门禁原先只核对"收集数 ≥ 基线"，**skip 本身不受约束**——把一条测试改成 `pytest.skip()` 或加个
环境判断，收集数不变、门禁照绿，而那条判据从此不再执行。

## R11 的加固（专家实证的绕过路径）
原实现按**文件**登记：`allowed_skips` 里只要有这个文件，文件内**再新增**多少 skip 都不会红。
现在每条登记带**允许条数**（`max`，缺省 1）：

    "tests/unit/test_x.py": {"reason": "无 node 时跳过", "max": 1}

本次实际跳过的条数（`SKIPPED [n]` 的 n 求和）超过 `max` 即判红；`reason` 必填。
旧格式（值是字符串）仍兼容，按 `max = 1` 处理——但**新登记必须写成对象**，理由与额度都留痕。

用法：
    python scripts/gate_skip_audit.py /tmp/pytest.out
    python scripts/gate_skip_audit.py --self-test

退出码：0=全部已登记且在额度内 / 1=有未登记 skip 或超额度 / 2=用法错误。
"""

from __future__ import annotations

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "gate_baseline.json"

SKIP_LINE_RE = re.compile(r"^SKIPPED\s+\[(?P<n>\d+)\]\s+(?P<file>[^:\n]+):\d+:")

#: 旧格式（纯字符串理由）的默认额度：只允许该文件按既有理由跳一次。
LEGACY_MAX = 1


def parse_skip_counts(text: str) -> dict[str, int]:
    """从 pytest 输出里统计每个文件的 skip 条数（`SKIPPED [n] path:line:` 的 n 求和）。"""
    counts: dict[str, int] = {}
    for line in text.splitlines():
        m = SKIP_LINE_RE.match(line.strip())
        if m:
            path = m.group("file").strip()
            counts[path] = counts.get(path, 0) + int(m.group("n"))
    return counts


def _limit(entry: object) -> tuple[int, str]:
    """登记项 →（允许条数, 理由）。兼容旧格式纯字符串。"""
    if isinstance(entry, dict):
        return int(entry.get("max", LEGACY_MAX)), str(entry.get("reason") or "")
    return LEGACY_MAX, str(entry or "")


def audit(text: str, allowed: dict[str, object]) -> tuple[list[str], list[str], list[str]]:
    """→ (已登记且在额度内, 未登记, 超额度)。超额度项形如 `path（跳过 2 > 允许 1）`。"""
    counts = parse_skip_counts(text)
    ok: list[str] = []
    bad: list[str] = []
    over: list[str] = []
    for path, n in sorted(counts.items()):
        if path not in allowed:
            bad.append(path)
            continue
        limit, reason = _limit(allowed[path])
        if not reason.strip():
            bad.append(f"{path}（登记缺少理由）")
            continue
        if n > limit:
            over.append(f"{path}（跳过 {n} > 允许 {limit}）")
        else:
            ok.append(path)
    return ok, bad, over


def self_test() -> int:
    bad = 0
    allowed: dict[str, object] = {
        "tests/unit/test_media_health.py": "按本地时钟：未过 08:00 走 skip",
        "tests/unit/test_multi.py": {"reason": "两种环境各跳一次", "max": 2},
    }
    sample = (
        "SKIPPED [1] tests/unit/test_media_health.py:426: 本地时间未过 08:00\n"
        "SKIPPED [2] tests/unit/test_multi.py:10: 两个环境位\n"
        "1 passed, 3 skipped in 0.1s\n"
    )
    ok, bad_files, over = audit(sample, allowed)
    if ok != ["tests/unit/test_media_health.py", "tests/unit/test_multi.py"]:
        print(f"✗ 已登记且额度内解析错误：{ok}")
        bad += 1
    if bad_files or over:
        print(f"✗ 不应判红却判红：bad={bad_files} over={over}")
        bad += 1
    # 未登记文件
    _, bad_files, _ = audit("SKIPPED [1] tests/unit/test_y.py:10: x\n", allowed)
    if bad_files != ["tests/unit/test_y.py"]:
        print(f"✗ 未登记文件解析错误：{bad_files}")
        bad += 1
    # 文件内新增 skip（旧实现漏掉的形状）：登记 1 条，实际 2 条 → 必须红
    _, _, over = audit("SKIPPED [2] tests/unit/test_media_health.py:10: x\n", allowed)
    if not over:
        print("✗ 文件内新增 skip（1 → 2）没有被判出来——R11 的缺口仍在")
        bad += 1
    # 额度 2 的文件跳到 3 条 → 必须红
    _, _, over = audit("SKIPPED [3] tests/unit/test_multi.py:10: x\n", allowed)
    if not over:
        print("✗ 显式额度被突破却没有判红")
        bad += 1
    # 登记了但没写理由 → 必须红
    _, bad_files, _ = audit(
        "SKIPPED [1] tests/unit/test_z.py:1: x\n",
        {"tests/unit/test_z.py": {"max": 5, "reason": " "}},
    )
    if not bad_files:
        print("✗ 缺少理由的登记没有被拒")
        bad += 1
    # 无 skip
    if audit("3 passed in 0.1s\n", allowed) != ([], [], []):
        print("✗ 无 skip 时应返回空")
        bad += 1
    if bad:
        print(f"✗ S1 注入自检失败 {bad} 项")
        return 1
    print("✓ S1 注入自检通过（额度内/未登记/文件内新增/超额/缺理由/无 skip 六类样本）")
    return 0


def main(argv: list[str]) -> int:
    if "--self-test" in argv:
        return self_test()
    if len(argv) < 1:
        print("用法：python scripts/gate_skip_audit.py <pytest 输出文件>")
        return 2
    text = pathlib.Path(argv[0]).read_text(encoding="utf-8", errors="ignore")
    allowed = json.loads(BASELINE.read_text(encoding="utf-8")).get("allowed_skips", {})
    ok, bad, over = audit(text, allowed)
    if bad or over:
        if bad:
            print(f"✗ 出现未登记的 skip（{len(bad)} 个）：")
            for f in bad:
                print(f"   {f}")
        if over:
            print(f"✗ 有文件跳过条数超过登记额度（{len(over)} 个）：")
            for f in over:
                print(f"   {f}")
        print(
            "  环境性跳过请在 scripts/gate_baseline.json 的 allowed_skips 登记"
            '（`{"reason": "...", "max": N}`）；额度只许按真实环境需要调，不许用上调额度掩盖新 skip'
        )
        return 1
    print(f"✓ skip 判据 OK：{len(ok)} 个文件全部已登记且在额度内（{', '.join(ok) or '无 skip'}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
