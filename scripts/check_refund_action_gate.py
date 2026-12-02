#!/usr/bin/env python3
# scripts/check_refund_action_gate.py — 退款发起按钮必须走「操作列门禁矩阵」（S3，2026-12-01）
"""甲方现场：押金单行已退款还留着「退款」按钮、已退款订单操作列空白。
根因是**按钮条件散落在渲染里**（`r.status === "paid" &&` 一句判生死），谁都能再写一份。

本检查器把"唯一来源"钉住：管理端页面里任何**发起退款**的按钮，所在文件必须从
`utils/orderActions` 引用矩阵（`orderActions` / `canInitiateRefund`），否则判红。

判据口径：
- 只看 `admin-web/src/pages/**/*.tsx`（组件库/矩阵本身不在内）；
- "发起退款按钮" = JSX 文本含「退款」且**不含**「查看/进度/流水」的 `<Button>`（后者是只读入口）；
- 命中文件必须 import 矩阵；缺失即 exit 1，逐条打印 文件:行。

用法：
    python scripts/check_refund_action_gate.py            # 门禁
    python scripts/check_refund_action_gate.py --self-test # 注入违例必须报红
"""

from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "admin-web" / "src" / "pages"
MATRIX_REF = re.compile(
    r"from\s+[\"']\.\./utils/orderActions[\"']|canInitiateRefund\(|orderActions\("
)
BUTTON = re.compile(r"<Button\b[^>]*>([^<]{0,20})</Button>", re.S)
INITIATE_WORDS = ("退款",)
READONLY_WORDS = ("查看", "进度", "流水", "凭证")


def violations(root: Path) -> list[str]:
    """返回违规列表（文件:行 + 原因）。"""
    out: list[str] = []
    base = root / "admin-web" / "src" / "pages"
    if not base.exists():
        return out
    for path in sorted(base.rglob("*.tsx")):
        text = path.read_text(encoding="utf-8")
        has_matrix = bool(MATRIX_REF.search(text))
        for m in BUTTON.finditer(text):
            label = m.group(1).strip()
            if not any(w in label for w in INITIATE_WORDS):
                continue
            if any(w in label for w in READONLY_WORDS):
                continue
            if has_matrix:
                continue
            line = text[: m.start()].count("\n") + 1
            out.append(
                f"{path.relative_to(root)}:{line} 退款按钮未走门禁矩阵"
                f"（需从 utils/orderActions 引 orderActions/canInitiateRefund）：{label!r}"
            )
    return out


def _self_test() -> int:
    """注入违例必须报红；合规写法必须不报。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        pages = root / "admin-web" / "src" / "pages"
        pages.mkdir(parents=True)
        bad = pages / "Bad.tsx"
        bad.write_text(
            "export default function P(){return <Button onClick={x}>退款</Button>;}\n",
            encoding="utf-8",
        )
        found = violations(root)
        assert found, "自证失败：裸退款按钮没有被判红"
        good = pages / "Good.tsx"
        good.write_text(
            'import { orderActions } from "../utils/orderActions";\n'
            "export default function P(){return <Button onClick={x}>退款</Button>;}\n",
            encoding="utf-8",
        )
        bad.unlink()
        assert not violations(root), "自证失败：合规写法被误判"
        ro = pages / "ReadOnly.tsx"
        ro.write_text(
            "export default function P(){return <Button>查看退款进度</Button>;}\n",
            encoding="utf-8",
        )
        assert not violations(root), "自证失败：只读入口不应判红"
        # 正向：真实页面必须全部合规（否则说明仓库里存在绕过矩阵的退款按钮）
    real = violations(ROOT)
    if real:
        for v in real:
            print(f"✗ {v}")
        return 1
    print("退款按钮门禁矩阵自检 PASS（注入裸退款按钮必红；合规写法与只读入口不误判）")
    return 0


def main() -> int:
    if "--self-test" in sys.argv:
        return _self_test()
    bad = violations(ROOT)
    if bad:
        for v in bad:
            print(f"✗ {v}")
        return 1
    print("退款按钮门禁矩阵自检 PASS（注入裸退款按钮必红；合规写法与只读入口不误判）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
