# tests/unit/test_r11_baseline_audit_20261130.py — R11：基线/清单/skip 三条绕过路都得堵住
"""专家复审 R11 实证的两条绕过路径（我方已认账）：

1. **「删 3 条测试 + 同步下调 min_passed」可过门禁**——数量核对比的是"≥ 基线"，
   手改基线就洗绿了；B5-1 的"只升不降"只管自动回写，管不住人。
2. **skip 白名单是文件级**——文件一旦登记，文件内再新增 skip 也不红。

修法：
  · `tests/test_inventory.json` 按 **nodeid** 钉住用例身份；少一条就得在
    `tests/inventory_removals.txt` 写理由（`scripts/check_test_inventory.py`）；
  · `allowed_skips` 改 `{reason, max}`，实际跳过条数超过额度即红（`scripts/gate_skip_audit.py`）。

本文件是这两条判据的**回归锁**：函数行为 + 仓库里的登记形态都必须符合新口径。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import check_test_inventory as inv  # noqa: E402
from scripts import gate_skip_audit as skip  # noqa: E402

BASELINE = ROOT / "scripts" / "gate_baseline.json"


def test_delete_three_and_lower_baseline_is_caught() -> None:
    """R11 的原形状：删 3 条 + 把基线改小 → 现在必须被清单判红（未豁免即红）。"""
    inventory = [f"tests/unit/test_x.py::test_{i}" for i in range(5)]
    current = inventory[:2]  # 删掉 3 条
    result = inv.compare(current, inventory, [])
    assert len(result["unexplained"]) == 3
    assert result["unexplained"] == [f"tests/unit/test_x.py::test_{i}" for i in (2, 3, 4)]


def test_explained_removal_passes_but_stale_exemption_fails() -> None:
    """写了理由的删测放行；理由写了却没用上（用例还在）→ 过期判红。"""
    inventory = ["tests/unit/test_x.py::test_a", "tests/unit/test_x.py::test_b"]
    current = ["tests/unit/test_x.py::test_a"]
    ok = inv.compare(current, inventory, [("tests/unit/test_x.py::test_b", "合并到 test_a")])
    assert ok["unexplained"] == [] and ok["stale_patterns"] == []

    stale = inv.compare(inventory, inventory, [("tests/unit/test_x.py::test_b", "早就恢复了")])
    assert stale["stale_patterns"] == ["tests/unit/test_x.py::test_b"]


def test_added_tests_are_auto_appended(tmp_path: Path) -> None:
    """新增用例自动入清单（只增不减），且内容不变时不落盘。"""
    path = tmp_path / "inventory.json"
    path.write_text(
        json.dumps({"count": 1, "nodeids": ["tests/unit/test_x.py::test_a"]}), encoding="utf-8"
    )
    current = ["tests/unit/test_x.py::test_a", "tests/unit/test_x.py::test_new"]
    assert inv.save_inventory(current, path) is True
    assert inv.load_inventory(path) == current
    assert inv.save_inventory(current, path) is False


def test_skip_quota_blocks_new_skip_inside_allowlisted_file() -> None:
    """R11 的第二条：文件已登记，但文件内新增 skip（1 → 2）必须红。"""
    allowed = {"tests/unit/test_a.py": {"reason": "无 node 时跳过", "max": 1}}
    _, _, over = skip.audit("SKIPPED [1] tests/unit/test_a.py:10: 无 node\n", allowed)
    assert over == []
    _, _, over = skip.audit("SKIPPED [2] tests/unit/test_a.py:10: 无 node\n", allowed)
    assert over and "跳过 2 > 允许 1" in over[0]


def test_repo_allowlist_is_object_shape_with_reason_and_limit() -> None:
    """仓库里的登记必须是 `{reason, max}`（旧字符串格式只保留兼容，不许再新增）。"""
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    entries = data["allowed_skips"]
    assert entries, "allowed_skips 为空会让任何 skip 直接判红——如有意为之请先清空 skip"
    bad = {k: v for k, v in entries.items() if not isinstance(v, dict)}
    assert not bad, f"这些登记还是旧格式（缺 max/理由）：{sorted(bad)}"
    for path, entry in entries.items():
        assert str(entry.get("reason", "")).strip(), f"{path} 没有理由"
        assert int(entry["max"]) >= 1, f"{path} 的额度非法"


def test_removals_file_exists_and_every_entry_has_reason() -> None:
    """豁免清单必须存在（删测要有地方写理由），且非注释行必须带 `# 理由`。"""
    path = ROOT / "tests" / "inventory_removals.txt"
    assert path.exists(), "缺少 tests/inventory_removals.txt：删测将无处声明（R11 会直接判红）"
    rows = skip_free_rows(path.read_text(encoding="utf-8"))
    assert rows == [], f"这些豁免行缺理由或格式不对：{rows}"


def skip_free_rows(text: str) -> list[str]:
    bad: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "#" not in line or not line.partition("#")[2].strip():
            bad.append(line)
    return bad


def test_inventory_has_hard_floor_against_parallel_shrink() -> None:
    """批 285（七维 P2）：清单不能与基线一起改小——硬下限 2200 且本仓清单不低于它。"""
    from scripts import check_test_inventory as inv

    assert inv.MIN_INVENTORY_COUNT >= 2200
    assert (
        len(inv.load_inventory(ROOT / "tests" / "test_inventory.json")) >= inv.MIN_INVENTORY_COUNT
    )
