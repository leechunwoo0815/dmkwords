from __future__ import annotations

import math

from backend.domain.reading_circle.art import SS, hex2rgb
from backend.domain.reading_circle.art_avatar_base import (
    _INK,
    _fill_poly,
    _outline_width,
    _shade,
)


def _pudding(cv, cx, cy, r, color):
    """布丁：**碟子 + 焦糖流挂 + 顶面椭圆**（盲评：旧版像个倒扣的碗/带盖的桶）。"""
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.03)
    # 碟子
    cv.d.ellipse(
        cv.box(cx - r * 0.82, cy + r * 0.54, cx + r * 0.82, cy + r * 0.78),
        fill=hex2rgb("#F3E7D8") + (255,),
        outline=ink,
        width=lw,
    )
    # 布丁体（上窄下宽的梯形）
    cv.d.polygon(
        [
            cv.p(cx - r * 0.40, cy - r * 0.16),
            cv.p(cx + r * 0.40, cy - r * 0.16),
            cv.p(cx + r * 0.58, cy + r * 0.60),
            cv.p(cx - r * 0.58, cy + r * 0.60),
        ],
        fill=hex2rgb(_shade(color, 0.55)) + (255,),
        outline=ink,
        width=lw,
    )
    # 顶面椭圆（透视）
    cv.d.ellipse(
        cv.box(cx - r * 0.40, cy - r * 0.32, cx + r * 0.40, cy + r * 0.02),
        fill=hex2rgb("#C67A3E") + (255,),
        outline=ink,
        width=lw,
    )
    # 焦糖流挂（两条）
    for sx in (-1, 1):
        cv.d.polygon(
            [
                cv.p(cx + sx * r * 0.22, cy - r * 0.10),
                cv.p(cx + sx * r * 0.34, cy + r * 0.16),
                cv.p(cx + sx * r * 0.12, cy + r * 0.06),
            ],
            fill=hex2rgb("#C67A3E") + (255,),
            outline=ink,
            width=_outline_width(r, 0.022),
        )
    # 奶油（顶部一小坨，完整露出）
    cv.d.ellipse(
        cv.box(cx - r * 0.12, cy - r * 0.40, cx + r * 0.12, cy - r * 0.20),
        fill=(255, 255, 255, 255),
        outline=ink,
        width=_outline_width(r, 0.022),
    )


def _cake(cv, cx, cy, r, color):
    """草莓蛋糕：顶面椭圆 + 三层蛋糕体 + **实心**草莓（盲评：空圈被读成"珠子",倒三角被读成箭头）。"""
    body = hex2rgb(_shade(color, 0.72)) + (255,)
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.03)
    # 蛋糕体（正面）
    cv.d.rectangle(
        cv.box(cx - r * 0.58, cy - r * 0.06, cx + r * 0.58, cy + r * 0.56),
        fill=body,
        outline=ink,
        width=lw,
    )
    # 顶面椭圆（透视感）
    cv.d.ellipse(
        cv.box(cx - r * 0.58, cy - r * 0.30, cx + r * 0.58, cy + r * 0.18),
        fill=hex2rgb(_shade(color, 0.88)) + (255,),
        outline=ink,
        width=lw,
    )
    # 两条分层线（细，不抢戏）
    for y in (0.18, 0.38):
        cv.d.line(
            [cv.p(cx - r * 0.56, cy + r * y), cv.p(cx + r * 0.56, cy + r * y)],
            fill=hex2rgb(_shade(color, 0.30)) + (255,),
            width=_outline_width(r, 0.022),
        )
    # 三颗实心草莓（压在顶面上）
    for dx in (-0.30, 0.0, 0.30):
        sx = cx + r * dx
        cv.d.ellipse(
            cv.box(sx - r * 0.11, cy - r * 0.40, sx + r * 0.11, cy - r * 0.18),
            fill=hex2rgb("#E4635C") + (255,),
            outline=ink,
            width=_outline_width(r, 0.025),
        )
        cv.d.ellipse(
            cv.box(sx - r * 0.04, cy - r * 0.44, sx + r * 0.04, cy - r * 0.38),
            fill=hex2rgb("#4E9A6B") + (255,),
        )


def _donut(cv, cx, cy, r, color):
    cv.d.ellipse(
        cv.box(cx - r * 0.78, cy - r * 0.78, cx + r * 0.78, cy + r * 0.78),
        fill=hex2rgb(_shade(color, 0.10)) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.70, cy - r * 0.70, cx + r * 0.70, cy + r * 0.70),
        fill=hex2rgb(color) + (255,),
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.26, cy - r * 0.26, cx + r * 0.26, cy + r * 0.26),
        fill=hex2rgb("#FFF3E4") + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r, 0.04),
    )
    for k in range(10):  # 糖针
        a = k * math.pi / 5 + 0.3
        x, y = cx + math.cos(a) * r * 0.48, cy + math.sin(a) * r * 0.48
        cv.d.line(
            [cv.p(x, y), cv.p(x + math.cos(a + 1.2) * r * 0.12, y + math.sin(a + 1.2) * r * 0.12)],
            fill=hex2rgb(("#8FD3C7", "#FFE9AE", "#C6A3E0")[k % 3]) + (255,),
            width=_outline_width(r, 0.045),
        )


def _icecream(cv, cx, cy, r, color):
    _fill_poly(
        cv,
        [(cx - r * 0.42, cy + r * 0.02), (cx + r * 0.42, cy + r * 0.02), (cx, cy + r * 0.82)],
        "#E8B77A",
        r,
    )
    for k, dx in enumerate((-0.26, 0.0, 0.26)):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * 0.28,
                cy - r * 0.58 - (r * 0.10 if k == 1 else 0),
                cx + r * dx + r * 0.28,
                cy + r * 0.06 - (r * 0.10 if k == 1 else 0),
            ),
            fill=hex2rgb(_shade(color, 0.05 * k)) + (255,),
            outline=hex2rgb(_INK) + (255,),
            width=_outline_width(r, 0.035),
        )


def _lollipop(cv, cx, cy, r, color):
    cv.d.line(
        [cv.p(cx, cy + r * 0.10), cv.p(cx, cy + r * 0.86)],
        fill=hex2rgb("#E8D5B7") + (255,),
        width=_outline_width(r, 0.14),
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.56, cy - r * 0.86, cx + r * 0.56, cy + r * 0.26),
        fill=hex2rgb(color) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    for k in range(3):  # 螺旋纹
        cv.d.arc(
            cv.box(
                cx - r * (0.42 - k * 0.12),
                cy - r * (0.72 - k * 0.12),
                cx + r * (0.42 - k * 0.12),
                cy + r * (0.12 + k * 0.12),
            ),
            start=40,
            end=250,
            fill=(255, 255, 255, 210),
            width=_outline_width(r, 0.045),
        )


def _macaron(cv, cx, cy, r, color):
    for dy, k in ((-0.30, 0.30), (0.30, 0.30)):
        cv.d.ellipse(
            cv.box(cx - r * 0.62, cy + r * dy - r * 0.30, cx + r * 0.62, cy + r * dy + r * 0.30),
            fill=hex2rgb(_shade(color, k)) + (255,),
            outline=hex2rgb(_INK) + (255,),
            width=_outline_width(r),
        )
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.58, cy - r * 0.10, cx + r * 0.58, cy + r * 0.12),
        radius=r * 0.10 * SS,
        fill=hex2rgb("#FFF3E4") + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r, 0.035),
    )


def _cookie(cv, cx, cy, r, color):
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.66, cy - r * 0.66, cx + r * 0.66, cy + r * 0.66),
        radius=r * 0.26 * SS,
        fill=hex2rgb(color) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    for dx, dy, rr in (
        (-0.30, -0.28, 0.12),
        (0.20, -0.34, 0.10),
        (0.32, 0.14, 0.12),
        (-0.14, 0.22, 0.11),
        (-0.34, 0.34, 0.08),
    ):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * rr,
                cy + r * dy - r * rr,
                cx + r * dx + r * rr,
                cy + r * dy + r * rr,
            ),
            fill=hex2rgb("#5A3D26") + (255,),
        )


def _cocoa(cv, cx, cy, r, color):
    """热可可：上宽下窄的杯 + 杯口椭圆 + **偏置**的棉花糖（盲评：居中两颗圆被读成"两只眼睛"）。"""
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.035)
    # 碟子
    cv.d.ellipse(
        cv.box(cx - r * 0.72, cy + r * 0.56, cx + r * 0.72, cy + r * 0.78),
        fill=hex2rgb(_shade(color, 0.72)) + (255,),
        outline=ink,
        width=lw,
    )
    # 杯身（上宽下窄）
    cv.d.polygon(
        [
            cv.p(cx - r * 0.52, cy - r * 0.28),
            cv.p(cx + r * 0.52, cy - r * 0.28),
            cv.p(cx + r * 0.40, cy + r * 0.58),
            cv.p(cx - r * 0.40, cy + r * 0.58),
        ],
        fill=hex2rgb("#FFF8EE") + (255,),
        outline=ink,
        width=lw,
    )
    # 把手
    cv.d.arc(
        cv.box(cx + r * 0.40, cy - r * 0.10, cx + r * 0.84, cy + r * 0.36),
        start=300,
        end=60,
        fill=ink,
        width=_outline_width(r, 0.055),
    )
    # 杯口 + 可可
    cv.d.ellipse(
        cv.box(cx - r * 0.54, cy - r * 0.44, cx + r * 0.54, cy - r * 0.10),
        fill=hex2rgb("#FFF8EE") + (255,),
        outline=ink,
        width=lw,
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.46, cy - r * 0.40, cx + r * 0.46, cy - r * 0.14),
        fill=hex2rgb(color) + (255,),
    )
    # 棉花糖：三颗不等大、整体偏右（不对称 = 不会被读成眼睛）
    for dx, dy, rr in ((0.16, -0.30, 0.13), (0.34, -0.22, 0.10), (0.04, -0.18, 0.09)):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * rr,
                cy + r * dy - r * rr,
                cx + r * dx + r * rr,
                cy + r * dy + r * rr,
            ),
            fill=(255, 255, 255, 255),
            outline=ink,
            width=_outline_width(r, 0.022),
        )
    # 热气：三条从杯口起的波浪
    for dx in (-0.24, -0.02, 0.20):
        cv.d.arc(
            cv.box(cx + r * dx - r * 0.12, cy - r * 0.86, cx + r * dx + r * 0.12, cy - r * 0.50),
            start=200,
            end=340,
            fill=hex2rgb(_INK) + (255,),
            width=_outline_width(r, 0.03),
        )


OBJECTS = {
    "dessert_pudding": _pudding,
    "dessert_cake": _cake,
    "dessert_donut": _donut,
    "dessert_icecream": _icecream,
    "dessert_lollipop": _lollipop,
    "dessert_macaron": _macaron,
    "dessert_cookie": _cookie,
    "dessert_cocoa": _cocoa,
}
