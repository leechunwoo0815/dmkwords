from __future__ import annotations

import math

from PIL import Image

from backend.domain.reading_circle.art import SS, hex2rgb
from backend.domain.reading_circle.art_avatar_base import (
    _INK,
    _fill_poly,
    _outline_width,
    _shade,
)

# ---------------- 宇宙 ----------------


def _moon(cv, cx, cy, r, color):
    """弯月：先画整圆，再用偏移圆遮罩挖缺（旧版在一个透明小画布上挖洞，边缘是硬切口）。"""
    from PIL import ImageChops, ImageDraw

    layer = Image.new("RGBA", cv.img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    ld.ellipse(
        cv.box(cx - r * 0.72, cy - r * 0.72, cx + r * 0.72, cy + r * 0.72),
        fill=hex2rgb(color) + (255,),
    )
    mask = Image.new("L", cv.img.size, 255)
    ImageDraw.Draw(mask).ellipse(
        cv.box(cx - r * 0.72 + r * 0.50, cy - r * 0.92, cx + r * 0.72 + r * 0.50, cy + r * 0.52),
        fill=0,
    )
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), mask))
    cv.img.alpha_composite(layer)
    # 外沿描边 + 环形山
    cv.d.arc(
        cv.box(cx - r * 0.70, cy - r * 0.70, cx + r * 0.70, cy + r * 0.70),
        start=95,
        end=265,
        fill=hex2rgb(_INK) + (255,),
        width=_outline_width(r, 0.045),
    )
    for dx, dy, rr in ((-0.34, -0.20, 0.10), (-0.20, 0.26, 0.07)):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * rr,
                cy + r * dy - r * rr,
                cx + r * dx + r * rr,
                cy + r * dy + r * rr,
            ),
            fill=hex2rgb(_shade(color, -0.16, "#B98A2E")) + (170,),
        )


def _sun(cv, cx, cy, r, color):
    for k in range(12):
        a = k * math.pi / 6
        _fill_poly(
            cv,
            [
                (cx + math.cos(a - 0.10) * r * 0.78, cy + math.sin(a - 0.10) * r * 0.78),
                (cx + math.cos(a) * r * 1.02, cy + math.sin(a) * r * 1.02),
                (cx + math.cos(a + 0.10) * r * 0.78, cy + math.sin(a + 0.10) * r * 0.78),
            ],
            _shade(color, 0.16),
            r,
            outline=False,
        )
    cv.d.ellipse(
        cv.box(cx - r * 0.66, cy - r * 0.66, cx + r * 0.66, cy + r * 0.66),
        fill=hex2rgb(color) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    cv.d.arc(
        cv.box(cx - r * 0.44, cy - r * 0.44, cx + r * 0.44, cy + r * 0.44),
        start=200,
        end=320,
        fill=(255, 255, 255, 150),
        width=_outline_width(r, 0.06),
    )


def _planet(cv, cx, cy, r, color):
    """行星：环**穿插**在球体前后（盲评：旧版整圈环压在球上，球像被压扁的南瓜）。"""
    ink = hex2rgb(_INK) + (255,)
    ring = _shade(color, -0.18, "#4A3A7A")
    ring_box = cv.box(cx - r * 0.96, cy - r * 0.24, cx + r * 0.96, cy + r * 0.30)
    # 环：先画整圈（描边+填充），球体随后盖住中段，再补前段
    cv.d.ellipse(ring_box, outline=ink, width=_outline_width(r, 0.085))
    cv.d.ellipse(ring_box, outline=hex2rgb(ring) + (255,), width=_outline_width(r, 0.045))
    cv.d.ellipse(
        cv.box(cx - r * 0.56, cy - r * 0.56, cx + r * 0.56, cy + r * 0.56),
        fill=hex2rgb(color) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.42, cy - r * 0.14, cx - r * 0.04, cy + r * 0.16),
        fill=hex2rgb(_shade(color, 0.30)) + (255,),
    )
    # 前段环（球体下缘之外那半圈）
    cv.d.arc(ring_box, start=10, end=170, fill=ink, width=_outline_width(r, 0.085))
    cv.d.arc(
        ring_box, start=10, end=170, fill=hex2rgb(ring) + (255,), width=_outline_width(r, 0.045)
    )


def _meteor(cv, cx, cy, r, color):
    """流星雨：三道斜向流星（头 + 锥形尾）+ 一颗落地星点（替代"彗星"：单条尾难画得像，盲评已判死）。"""
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.028)
    for i, (ox, oy, k) in enumerate(((-0.44, -0.40, 1.0), (0.10, 0.02, 0.86), (-0.02, 0.46, 0.74))):
        hx, hy = cx + r * ox, cy + r * oy
        cv.d.polygon(
            [
                cv.p(hx + r * 0.16 * k, hy - r * 0.16 * k),
                cv.p(hx - r * 0.86 * k, hy + r * 0.52 * k),
                cv.p(hx - r * 0.60 * k, hy + r * 0.62 * k),
            ],
            fill=hex2rgb(_shade(color, 0.32)) + (255,),
            outline=ink,
            width=lw,
        )
        cv.d.ellipse(
            cv.box(hx - r * 0.20 * k, hy - r * 0.20 * k, hx + r * 0.24 * k, hy + r * 0.24 * k),
            fill=hex2rgb(_shade(color, 0.05 - i * 0.05)) + (255,),
            outline=ink,
            width=_outline_width(r, 0.03),
        )


def _rocket(cv, cx, cy, r, color):
    _fill_poly(
        cv,
        [(cx, cy - r * 0.86), (cx + r * 0.30, cy + r * 0.20), (cx - r * 0.30, cy + r * 0.20)],
        _shade(color, 0.55),
        r,
    )
    _fill_poly(
        cv,
        [
            (cx - r * 0.30, cy + r * 0.20),
            (cx + r * 0.30, cy + r * 0.20),
            (cx + r * 0.30, cy + r * 0.44),
            (cx - r * 0.30, cy + r * 0.44),
        ],
        _shade(color, 0.30),
        r,
    )
    for sx in (-1, 1):  # 尾翼
        _fill_poly(
            cv,
            [
                (cx + sx * r * 0.30, cy + r * 0.10),
                (cx + sx * r * 0.62, cy + r * 0.52),
                (cx + sx * r * 0.28, cy + r * 0.46),
            ],
            color,
            r,
        )
    cv.d.ellipse(
        cv.box(cx - r * 0.13, cy - r * 0.34, cx + r * 0.13, cy - r * 0.08),
        fill=hex2rgb("#BFE3F5") + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r, 0.035),
    )
    _fill_poly(
        cv,
        [(cx - r * 0.12, cy + r * 0.46), (cx, cy + r * 0.86), (cx + r * 0.12, cy + r * 0.46)],
        "#F5A33B",
        r,
        outline=False,
    )


def _ufo(cv, cx, cy, r, color):
    cv.d.ellipse(
        cv.box(cx - r * 0.40, cy - r * 0.60, cx + r * 0.40, cy + r * 0.10),
        fill=hex2rgb(_shade(color, 0.55)) + (235,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.86, cy - r * 0.04, cx + r * 0.86, cy + r * 0.40),
        fill=hex2rgb(color) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    for dx in (-0.48, 0.0, 0.48):
        cv.d.ellipse(
            cv.box(cx + r * dx - r * 0.07, cy + r * 0.10, cx + r * dx + r * 0.07, cy + r * 0.24),
            fill=hex2rgb("#FFE9AE") + (255,),
            outline=hex2rgb(_INK) + (160,),
            width=_outline_width(r, 0.025),
        )


def _star_item(cv, cx, cy, r, color):
    pts = []
    for k in range(10):
        rad = r * (0.86 if k % 2 == 0 else 0.36)
        a = k * math.pi / 5 - math.pi / 2
        pts.append((cx + math.cos(a) * rad, cy + math.sin(a) * rad))
    _fill_poly(cv, pts, color, r)
    cv.d.arc(
        cv.box(cx - r * 0.30, cy - r * 0.30, cx + r * 0.30, cy + r * 0.30),
        start=205,
        end=315,
        fill=(255, 255, 255, 200),
        width=_outline_width(r, 0.06),
    )


def _astronaut(cv, cx, cy, r, color):
    """宇航员：**肩部 + 领环 + 深色面罩**（盲评：原来只有头盔 + 一个白胶囊，"放大镜/门铃"）。"""
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.035)
    suit = "#DFE4E9"
    # 肩部（比头盔宽，露出左右）
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.86, cy + r * 0.34, cx + r * 0.86, cy + r * 0.92),
        radius=r * 0.26 * SS,
        fill=hex2rgb(suit) + (255,),
        outline=ink,
        width=lw,
    )
    # 领环
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.34, cy + r * 0.20, cx + r * 0.34, cy + r * 0.44),
        radius=r * 0.10 * SS,
        fill=hex2rgb("#B9C3CC") + (255,),
        outline=ink,
        width=lw,
    )
    # 头盔
    cv.d.ellipse(
        cv.box(cx - r * 0.60, cy - r * 0.76, cx + r * 0.60, cy + r * 0.36),
        fill=hex2rgb("#EFF3F6") + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    # 面罩（平底，深色 + 描边）
    cv.d.pieslice(
        cv.box(cx - r * 0.46, cy - r * 0.56, cx + r * 0.46, cy + r * 0.22),
        start=185,
        end=355,
        fill=hex2rgb("#2F3A56") + (255,),
        outline=ink,
        width=lw,
    )
    cv.d.arc(
        cv.box(cx - r * 0.26, cy - r * 0.40, cx + r * 0.08, cy - r * 0.04),
        start=200,
        end=300,
        fill=(255, 255, 255, 255),
        width=_outline_width(r, 0.05),
    )
    # 胸口管（航天服特征）
    cv.d.arc(
        cv.box(cx - r * 0.16, cy + r * 0.42, cx + r * 0.30, cy + r * 0.76),
        start=300,
        end=120,
        fill=hex2rgb("#B9C3CC") + (255,),
        width=_outline_width(r, 0.05),
    )


OBJECTS = {
    "cosmos_moon": _moon,
    "cosmos_sun": _sun,
    "cosmos_planet": _planet,
    "cosmos_meteor": _meteor,
    "cosmos_rocket": _rocket,
    "cosmos_ufo": _ufo,
    "cosmos_star": _star_item,
    "cosmos_astronaut": _astronaut,
}
