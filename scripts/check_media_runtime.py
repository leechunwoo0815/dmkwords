#!/usr/bin/env python
"""运行期媒体渲染依赖自检（2026-12-21 批 301 生产晒成就 500 热修）。

为什么需要：Pillow 依赖系统 FreeType。CentOS 7 的 FreeType 2.8 缺 `FT_Done_MM_Var`；
Pillow 13 在此环境源码编译后 `import PIL.Image` 正常，直到首次 `ImageFont.truetype`/
卡片渲染才抛 `ImportError`（`/api/miniapp/circle/posts` 500）。`/ready`、pytest、CI 都发现不了。

本脚本在部署期真实加载中文/圆体字体并画一次文字，失败即非 0 → deploy.sh 中止。
只读：不写库、不落盘、不改文件。
"""

from __future__ import annotations

import sys


def main() -> int:
    try:
        from PIL import Image, ImageDraw, features
        from PIL import __version__ as pillow_version

        from backend.domain.reading_circle import art

        font_cn = art.font_cn(24)
        font_round = art.font_round(24)
        img = Image.new("RGB", (140, 48), "white")
        draw = ImageDraw.Draw(img)
        draw.text((4, 4), "晒成就", font=font_cn, fill="black")
        draw.text((4, 26), "123", font=font_round, fill="black")
    except Exception as exc:  # noqa: BLE001 — 任何底层失败都应拦住部署
        print(f"✗ 媒体渲染运行时自检失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        print(
            "  典型原因：CentOS 7 glibc 2.17 + Pillow 13 源码编译链到旧 FreeType → 缺 FT_Done_MM_Var；"
            "需按 scripts/sync_deps.sh 的 glibc<2.27 约束安装 Pillow 12.0.0 manylinux2014 wheel",
            file=sys.stderr,
        )
        return 1
    print(
        f"✓ 媒体渲染运行时自检通过：Pillow {pillow_version} / "
        f"FreeType {features.version('freetype2')}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
