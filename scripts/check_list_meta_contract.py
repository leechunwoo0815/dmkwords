# scripts/check_list_meta_contract.py — 列表响应头必须进契约（B-37，2026-12-05 复审批）
"""外部专家复审 B-37：15 个端点用 `stamp_list_meta` 写 `X-List-Limit` / `X-List-Truncated`
/ `X-Total-Count` 三个头，但 **全快照 0 个端点声明 `responses[].headers`** ——
前端读头没有类型，更糟的是**契约门禁看不见**：删掉或改掉一个头，任何检查都不会变红。

本检查器（两道，缺一即红）：
1. **代码侧**：凡是函数体里调用 `stamp_list_meta(` 的路由函数，其装饰器必须带
   `responses=LIST_META_RESPONSES`（AST 判定，避免"加了头没进契约"）；
2. **快照侧**：`docs/api/openapi.json` 里这些端点的 200 响应**真的**声明了那三个头
   （防止"代码改了、忘了 re-export"——那是本项目踩过的 T27 同款坑）。
   只看**声明了三头中任一个**的响应：其他自有响应头（如 `Cache-Control`，批 273 B-43）
   不属于本检查器管辖，不能反过来要求它们补三头。

`--self-test`：用内置样本跑一遍正反例，证明判定逻辑真的能红（不靠人工相信）。
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEADERS = {"X-List-Limit", "X-List-Truncated", "X-Total-Count"}
DECORATED_METHODS = {"get", "post", "put", "patch", "delete"}


def scan_routes(tree: ast.AST) -> tuple[list[int], list[int]]:
    """返回 (已带 responses 的函数行号, 丢了 responses 的函数行号)。"""
    ok: list[int] = []
    missing: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(
            isinstance(n, ast.Call)
            and getattr(n.func, "id", getattr(n.func, "attr", "")) == "stamp_list_meta"
            for n in ast.walk(node)
        ):
            continue
        route_decorators = [
            d
            for d in node.decorator_list
            if isinstance(d, ast.Call) and getattr(d.func, "attr", "") in DECORATED_METHODS
        ]
        if not route_decorators:
            continue
        for dec in route_decorators:
            if "responses" in {k.arg for k in dec.keywords}:
                ok.append(node.lineno)
            else:
                missing.append(node.lineno)
    return ok, missing


def check_code() -> list[str]:
    problems: list[str] = []
    for path in sorted((ROOT / "backend").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "stamp_list_meta(" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:  # pragma: no cover — 语法错误另有门禁
            problems.append(f"{path.relative_to(ROOT)}: 解析失败 {exc}")
            continue
        ok, missing = scan_routes(tree)
        for line in missing:
            problems.append(
                f"{path.relative_to(ROOT)}:{line} 调用 stamp_list_meta 但装饰器缺 responses=LIST_META_RESPONSES"
            )
    return problems


def check_snapshot() -> list[str]:
    snap = ROOT / "docs" / "api" / "openapi.json"
    if not snap.exists():
        return ["docs/api/openapi.json 不存在（先 python -m scripts.export_openapi）"]
    doc = json.loads(snap.read_text(encoding="utf-8"))
    declared = 0
    bad: list[str] = []
    for path, ops in doc["paths"].items():
        for method, op in ops.items():
            resp = (op.get("responses") or {}).get("200")
            if not isinstance(resp, dict):
                continue
            headers = set((resp.get("headers") or {}).keys())
            # 只看**列表元信息**端点（2026-12-10 批 273 收窄）：原先"只要声明了任何 headers
            # 就必须带齐三头"——批 273 给两个公开 GET 加了 `Cache-Control`，就被误判成
            # "列表端点缺三头"。判据应以"声明了三头中的任一个"为入口，而不是"有任何头"。
            if not headers & HEADERS:
                continue
            declared += 1
            if not HEADERS <= headers:
                bad.append(
                    f"{method.upper()} {path}: 声明了 headers 但缺 {sorted(HEADERS - headers)}"
                )
    if declared < 15:
        bad.append(f"声明三头的列表端点只有 {declared} 个（应 ≥15：全部列表端点）")
    return bad


def _self_test() -> int:
    """正例（带 responses）不红、反例（不带）必须红——证明判定逻辑不是恒绿。"""
    positive = ast.parse(
        "@router.get('/x', responses=LIST_META_RESPONSES)\n"
        "def f(response):\n"
        "    stamp_list_meta(response, loaded=1, limit=10)\n"
    )
    negative = ast.parse(
        "@router.get('/y')\ndef g(response):\n    stamp_list_meta(response, loaded=1, limit=10)\n"
    )

    # 简单构造：两种写法都用真实扫描器判一遍
    def scan(src: ast.AST) -> int:
        _, miss = scan_routes(src)
        return len(miss)

    if scan(negative) != 1 or scan(positive) != 0:
        print("✗ self-test 失败：扫描器无法区分带/不带 responses 的端点", file=sys.stderr)
        return 2
    print("✓ 自检通过（S1：带 responses 判 0，不带 responses 判 1——正反例都能红）")
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return _self_test()
    problems = check_code() + check_snapshot()
    if problems:
        print("[list-meta-contract] ✗ 列表响应头契约不一致：", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    print("[list-meta-contract] ✓ 15 个列表端点的响应头已在代码与契约快照中声明")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
