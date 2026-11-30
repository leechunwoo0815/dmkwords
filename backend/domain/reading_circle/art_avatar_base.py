# backend/domain/reading_circle/art_avatar_base.py — 头像库 v2 的共用绘制原语（第两百批）
"""套装头像四个模块（海洋/宇宙/森林/甜点）共用的颜色与画法小工具。

拆出来的原因：`verify_architecture` 的 god-file 红线是 800 行，32 枚头像的画法合在一个文件里
会直接撞线（实测 1446 行）。目录与编排留在 `art_avatar.py`，各套装各占一个模块。
"""

from __future__ import annotations

from .art import INK, SS, Canvas, hex2rgb  # noqa: F401

_INK = INK


def _shade(color: str, t: float, target: str = "#FFFFFF") -> str:
    """把主色朝 target 混 t（0=原色，1=target）。"""
    a, b = hex2rgb(color), hex2rgb(target)
    return "#" + "".join(f"{max(0, min(255, int(a[i] + (b[i] - a[i]) * t))):02X}" for i in range(3))


def _outline_width(r: float, k: float = 0.045) -> int:
    return max(1, int(r * k * SS))


def _fill_poly(cv: Canvas, pts, color: str, r: float, *, outline: bool = True) -> None:
    cv.d.polygon(
        [cv.p(*p) for p in pts],
        fill=hex2rgb(color) + (255,),
        outline=hex2rgb(_INK) + (255,) if outline else None,
        width=_outline_width(r) if outline else 0,
    )


def _coin(cv: Canvas, cx: float, cy: float, R: float, color: str) -> None:
    """币底：主色浅色圆 + 主色圆环 + 顶部高光弧（小尺寸下的"背景圆环"信号）。"""
    ring = _shade(color, 0.45)
    cv.d.ellipse(
        cv.box(cx - R, cy - R, cx + R, cy + R),
        fill=hex2rgb(_shade(color, 0.82)) + (255,),
        outline=hex2rgb(ring) + (255,),
        width=int(R * 0.075 * SS),
    )
    cv.d.arc(
        cv.box(cx - R * 0.84, cy - R * 0.84, cx + R * 0.84, cy + R * 0.84),
        start=200,
        end=330,
        fill=(255, 255, 255, 255),
        width=int(R * 0.05 * SS),
    )


def _eyes(cv: Canvas, cx: float, cy: float, r: float, gap: float = 0.42) -> None:
    """极简脸：两颗眼白+瞳孔+一条微笑（海洋组用；不画腮红，与森林组的娃娃脸区分）。"""
    for sx in (-1, 1):
        ex, ey = cx + sx * r * gap, cy - r * 0.12
        cv.d.ellipse(
            cv.box(ex - r * 0.20, ey - r * 0.20, ex + r * 0.20, ey + r * 0.20),
            fill=(255, 255, 255, 255),
            outline=hex2rgb(_INK) + (255,),
            width=int(r * 0.035 * SS),
        )
        cv.d.ellipse(
            cv.box(ex - r * 0.09, ey - r * 0.09, ex + r * 0.09, ey + r * 0.09),
            fill=hex2rgb(_INK) + (255,),
        )
    cv.d.arc(
        cv.box(cx - r * 0.22, cy + r * 0.10, cx + r * 0.22, cy + r * 0.40),
        start=20,
        end=160,
        fill=hex2rgb(_INK) + (255,),
        width=int(r * 0.045 * SS),
    )
