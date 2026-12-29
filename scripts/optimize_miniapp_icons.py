#!/usr/bin/env python3
"""小程序主包图标瘦身（E-20260915：主包 2731KB > 2048KB 上限）。

背景：`avatars/` `badges/` `frames/` `special/` 里是 256/440 px 的大图，
而显示尺寸仅 32~100 px（5~8 倍冗余）。`ui/` 是 96px 自家字形但未量化（主包体积闸
`test_miniapp_main_package_under_limit` 统计全部 icons，批 298 门禁暴露此前漏算）；
**文件名与扩展名保持不变**——只降采样 + 优化编码，故零代码改动、零引用变更。

用法：
  python scripts/optimize_miniapp_icons.py            # dry-run，只报告
  python scripts/optimize_miniapp_icons.py --apply    # 落盘
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "miniapp" / "icons"
LIMIT_KB = 2048
#: 5 个包（主包 + 4 分包）各 2048KB 之和；微信整包上限 20MB，这里取 10MB 保守闸。
TOTAL_LIMIT_KB = 10240
SHARED_DIRS = ("components", "utils", "custom-tab-bar", "icons")


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())


def package_breakdown(root: Path | str | None = None) -> dict[str, int]:
    """按 app.json 的 pages / subPackages 分桶统计源码字节。

    口径修正（批 A / S819）：旧实现把 `pages/**` 全部（含 4 个分包）算成主包，
    导致 2045KB 假紧张；这里主包 = 主包页面 + 全局组件/工具/图标，各分包独立统计。
    页面目录先去重（如 pages/circle 下 3 个页面只计一次）；桶合计与旧全量口径逐字节相等。
    """
    base = Path(root) if root is not None else ROOT
    miniapp = base / "miniapp"
    app = json.loads((miniapp / "app.json").read_text(encoding="utf-8"))
    shared = sum(_dir_size(miniapp / x) for x in SHARED_DIRS)
    page_dirs: set[str] = set()
    for p in app.get("pages", []):
        parts = str(p).split("/")
        if len(parts) < 3 or not all(parts[:-1]):
            raise ValueError(f"app.json pages 路径必须为 <目录>/<页面>: {p!r}")
        page_dirs.add("/".join(parts[:-1]))
    main_pages = sum(_dir_size(miniapp / d) for d in page_dirs)
    buckets: dict[str, int] = {"main": shared + main_pages}
    for sub in app.get("subPackages", []):
        name = sub.get("name") or sub["root"]
        buckets[name] = _dir_size(miniapp / sub["root"])
    buckets["total"] = sum(buckets.values())
    return buckets


def package_problems(buckets: dict[str, int]) -> list[str]:
    """主包与各分包各判 2048KB；总计按 10240KB 保守闸（返回问题列表，空=达标）。"""
    problems: list[str] = []
    for name, size in buckets.items():
        if name == "total":
            continue
        if size > LIMIT_KB * 1024:
            problems.append(f"{name} {size / 1024:.0f}KB > {LIMIT_KB}KB")
    total = buckets.get("total", 0)
    if total > TOTAL_LIMIT_KB * 1024:
        problems.append(f"total {total / 1024:.0f}KB > {TOTAL_LIMIT_KB}KB")
    return problems


# 目录 → 目标最长边（显示尺寸的 ~2~3 倍，兼顾 2x/3x 屏）
TARGETS = {
    "avatars": 128,
    "badges": 128,
    "frames": 220,
    "special": 220,
    # 批 298（2026-12-21）：主包体积闸连 `/icons/ui/*.png` 一起统计，原先未量化会漏报/超限
    "ui": 128,
}
APPLY = "--apply" in sys.argv


#: 调色板色数（第两百批）：头像/勋章是**扁平插画**，量化到 128 色肉眼无差，
#: 但体积掉一个数量级（实测 160px/128 色 68KB → 4.6KB）。这是主包不超限的关键一步。
PALETTE_COLORS = 96


def optimize(
    path: Path, max_side: int, *, apply: bool | None = None, colors: int = PALETTE_COLORS
) -> tuple[int, int]:
    """返回 (优化前字节, 优化后字节)。不放大：只降采样 + 调色板量化 + 优化编码。"""
    apply = APPLY if apply is None else apply
    before = path.stat().st_size
    with Image.open(path) as im:
        im.load()
        w, h = im.size
        scale = max_side / max(w, h)
        if scale < 1:
            im = im.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
        if colors and im.mode in ("RGBA", "LA", "P", "RGB"):
            # 保留 alpha：先取 alpha 通道，量化 RGB，再把 alpha 装回调色板图的透明索引
            alpha = im.convert("RGBA").split()[-1]
            quant = (
                im.convert("RGBA").convert("RGB").quantize(colors=colors, method=Image.FASTOCTREE)
            )
            quant = quant.convert("RGBA")
            quant.putalpha(alpha)
            im = quant
        out = ROOT / "tmp-icon-opt.png"
        im.save(out, format="PNG", optimize=True)
    after = out.stat().st_size
    if apply and after < before:
        out.replace(path)
        return before, after
    out.unlink(missing_ok=True)
    return before, after


def main() -> int:
    print("模式:", "APPLY（落盘）" if APPLY else "DRY-RUN（仅报告）")
    total_before = total_after = 0
    for sub, max_side in TARGETS.items():
        d = ICONS / sub
        if not d.is_dir():
            continue
        b = a = 0
        for f in sorted(d.glob("*.png")):
            x, y = optimize(f, max_side)
            b += x
            a += y
        total_before += b
        total_after += a
        print(
            f"  {sub:<10} {len(list(d.glob('*.png'))):>3} 个  {b // 1024:>5}KB → {a // 1024:>5}KB"
        )

    other = sum(f.stat().st_size for f in ICONS.glob("*.png"))
    total_before += other
    total_after += other

    # 分桶统计（批 A / S819）：仅 icons 有 dry-run 瘦身差值，差值全部落在主包桶
    buckets_before = package_breakdown(ROOT)
    delta = total_after - total_before
    buckets_after = dict(buckets_before)
    buckets_after["main"] += delta
    buckets_after["total"] += delta
    print(f"\n  icons 合计 {total_before // 1024}KB → {total_after // 1024}KB")
    labels = {"main": "主包"}
    parts = []
    for name in buckets_before:
        if name == "total":
            continue
        label = labels.get(name, name)
        parts.append(
            f"{label} {buckets_before[name] // 1024}KB→{buckets_after[name] // 1024}KB"
            f"（上限 {LIMIT_KB}KB）"
        )
    print("  分桶估算：" + " / ".join(parts))
    print(
        f"  总计 {buckets_before['total'] // 1024}KB→{buckets_after['total'] // 1024}KB"
        f"（保守上限 {TOTAL_LIMIT_KB}KB）"
    )
    problems = package_problems(buckets_after)
    if problems:
        print("  ❌ 仍超限：" + "；".join(problems))
        return 1
    print("  ✅ 达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
