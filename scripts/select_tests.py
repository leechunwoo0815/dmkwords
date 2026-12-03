#!/usr/bin/env python
"""测试选择器（`gate.sh smart` 的核心）：按本次改动挑出**真正需要跑**的单测。

为什么需要（2026-12-03 甲方：改一点就跑 33 分钟，一天光跑门禁）：
全量套件 1873 条、33 分钟；而绝大多数改动只影响少数模块。业界三种做法——
test-impact 映射（Azure TIA / Bazel）、运行期覆盖映射（pytest-testmon）、
预测模型（Meta PTS）——共同底线都是：**宁多勿漏 + 共享层兜底 + 定期全量**。

本选择器（无外部依赖、纯静态，秒级）：
  1. 改动文件 → 模块 → **import 反向索引**（测试文件的传递闭包）；
  2. **域→测试文件**显式映射（沿用 impact 档的口径，避免 -k 模糊选择）；
  3. **兜底**：命中"全量红线"（models/迁移/main/config/契约/conftest/依赖锁）→ 直接要求 full；
  4. **上次失败**的用例一律再跑（TIA 标准做法）；
  5. 变更的测试文件本身、以及引用改动脚本名的测试。

用法：
  python scripts/select_tests.py                 # 只看选择结果（diff 基准 origin/main）
  python scripts/select_tests.py --base HEAD     # 未提交改动
  python scripts/select_tests.py --run           # 直接跑选中的测试（--no-cov）
  python scripts/select_tests.py --json          # 机器可读（gate.sh 用）

**质量声明**：选择器是"快"的一档，不替代全量。推送由 CI 跑 full（同一套 gate.sh），
部署以 CI 全绿为准；本地 full 只在 C 级改动/无 CI 时手动跑。
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP_FILE = ROOT / "scripts" / "test_impact.json"


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=False
    ).stdout


def changed_files(base: str) -> list[str]:
    out = set()
    for line in _git("diff", "--name-only", base).splitlines():
        if line.strip():
            out.add(line.strip())
    for line in _git("ls-files", "--others", "--exclude-standard").splitlines():
        if line.strip():
            out.add(line.strip())
    return sorted(out)


def module_for(path: str) -> str | None:
    """仓库相对路径 → 内部模块名（仅 backend/ 与 tests/）。"""
    p = Path(path)
    if p.suffix != ".py":
        return None
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        return None
    return ".".join(parts)


def resolve_imports(path: Path) -> set[str]:
    """收集文件里所有内部 import（含函数内 import；相对 import 按包名展开）。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return set()
    pkg = list(path.relative_to(ROOT).with_suffix("").parts)
    if pkg and pkg[-1] == "__init__":
        pkg = pkg[:-1]
    else:
        pkg = pkg[:-1]

    out: set[str] = set()

    def add_module(name: str) -> None:
        if name.startswith(("backend", "tests", "scripts", "features")):
            out.add(name)
            # `from pkg import name` 里 name 可能是子模块
            out.add(f"{name}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                add_module(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                keep = len(pkg) - (node.level - 1)
                base_parts = pkg[:keep] if keep >= 0 else []
                if node.module:
                    base_parts = base_parts + node.module.split(".")
                base = ".".join(base_parts)
            else:
                base = node.module or ""
            if base:
                add_module(base)
                for alias in node.names:
                    add_module(f"{base}.{alias.name}")
    return out


def build_graph() -> tuple[dict[str, set[str]], dict[str, Path]]:
    modules: dict[str, Path] = {}
    for base in ("backend", "tests", "scripts", "features"):
        root = ROOT / base
        if not root.is_dir():
            continue
        for path in root.rglob("*.py"):
            mod = module_for(str(path.relative_to(ROOT)))
            if mod:
                modules[mod] = path
    graph = {mod: resolve_imports(path) for mod, path in modules.items()}
    return graph, modules


def closure(start: str, graph: dict[str, set[str]]) -> set[str]:
    seen: set[str] = set()
    stack = [start]
    while stack:
        mod = stack.pop()
        if mod in seen:
            continue
        seen.add(mod)
        for dep in graph.get(mod, ()):
            if dep in graph and dep not in seen:
                stack.append(dep)
    return seen


def last_failed() -> list[str]:
    path = ROOT / ".pytest_cache" / "v" / "cache" / "lastfailed"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [k for k, v in data.items() if v]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="按改动选择单测")
    ap.add_argument("--base", default="", help="diff 基准（默认 origin/main，缺失则 HEAD）")
    ap.add_argument("--run", action="store_true", help="直接跑选中的测试")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument(
        "--changed",
        default="",
        help="诊断用：直接给改动文件（逗号分隔），跳过 git diff",
    )
    args = ap.parse_args(argv)

    cfg = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    base = args.base or (
        "origin/main" if _git("rev-parse", "--verify", "-q", "origin/main") else "HEAD"
    )
    changed = (
        [x for x in args.changed.split(",") if x.strip()] if args.changed else changed_files(base)
    )

    def match_force(path: str) -> str | None:
        for pattern in cfg["force_full"]:
            if fnmatch.fnmatch(path, pattern):
                return pattern
        return None

    forced = [(p, match_force(p)) for p in changed]
    forced = [(p, pat) for p, pat in forced if pat]
    if forced:
        payload = {
            "mode": "full",
            "reason": "命中全量红线：" + ", ".join(f"{p}（{pat}）" for p, pat in forced[:5]),
            "changed": changed,
            "files": [],
            "tests": 0,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False))
        else:
            print(f"⚠ {payload['reason']}")
            print("   → 走 `bash scripts/gate.sh full`（或推送交给 CI 跑 full）")
        return 3

    graph, modules = build_graph()
    test_modules = {m: p for m, p in modules.items() if m.startswith("tests.")}

    # 反向索引：模块 → 依赖它的测试模块
    reverse: dict[str, set[str]] = {}
    for tm in test_modules:
        for dep in closure(tm, graph):
            reverse.setdefault(dep, set()).add(tm)

    selected: dict[str, set[str]] = {}  # 测试文件 → 原因集合

    def add(tm: str, reason: str) -> None:
        rel = str(test_modules[tm].relative_to(ROOT))
        selected.setdefault(rel, set()).add(reason)

    domains = cfg.get("domains", {})
    for path in changed:
        if path.startswith("tests/") and path.endswith(".py"):
            rel = path
            if (ROOT / rel).is_file():
                selected.setdefault(rel, set()).add("改动的是测试本身")
            continue
        mod = module_for(path)
        if mod and mod in reverse:
            for tm in reverse[mod]:
                add(tm, f"直接/传递依赖 {path}")
        # 域映射（端口/服务层改动常常只被 API 用例覆盖，纯 import 图抓不全）
        for domain, tests in domains.items():
            if f"backend/domain/{domain}/" in path:
                for rel in tests:
                    if (ROOT / rel).is_file():
                        selected.setdefault(rel, set()).add(f"域映射 {domain}")
        # 脚本改动：引用脚本名的测试
        if path.startswith("scripts/") and path.endswith(".py"):
            name = Path(path).name
            for tm, p in test_modules.items():
                try:
                    if name in p.read_text(encoding="utf-8"):
                        add(tm, f"引用脚本 {name}")
                except OSError:
                    continue

    # 上次失败一律再跑（TIA 标准口径）
    failed_files = set()
    for nodeid in last_failed():
        rel = nodeid.split("::", 1)[0]
        if (ROOT / rel).is_file():
            selected.setdefault(rel, set()).add("上次失败")
            failed_files.add(rel)

    payload = {
        "mode": "selected" if selected else "none",
        "base": base,
        "changed": changed,
        "files": sorted(selected),
        "reasons": {k: sorted(v) for k, v in sorted(selected.items())},
        "tests": len(selected),
        "total_test_files": len(test_modules),
        "last_failed_files": sorted(failed_files),
        "bdd": sorted(
            {
                feature
                for domain, features in cfg.get("bdd", {}).items()
                if any(f"backend/domain/{domain}/" in p for p in changed)
                for feature in features
                if (ROOT / feature).is_file()
            }
        ),
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False))
    elif not selected:
        print(f"改动 {len(changed)} 个文件：没有匹配到单测（文档/前端样式类改动由 quick 覆盖）")
    else:
        print(
            f"改动 {len(changed)} 个文件 → 选中 {len(selected)}/{len(test_modules)} 个测试文件"
            f"（{len(selected) * 100 // max(1, len(test_modules))}%）"
        )
        if not args.quiet:
            for rel in sorted(selected):
                print(f"  {rel}  ← {'; '.join(sorted(selected[rel]))[:120]}")
        if payload["bdd"]:
            print("受影响 BDD：" + " ".join(payload["bdd"]))

    if args.run and selected:
        import os

        cmd = [
            sys.executable,
            "-m",
            "pytest",
            *sorted(selected),
            "-q",
            "--tb=short",
            "-rs",
            "--no-cov",
            "-n",
            os.environ.get("PYTEST_WORKERS", "4"),
            "--dist",
            "load",
        ]
        return subprocess.run(cmd, cwd=ROOT).returncode
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
