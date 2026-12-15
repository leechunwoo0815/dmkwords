from __future__ import annotations

import math

from backend.domain.reading_circle.art import SS, hex2rgb
from backend.domain.reading_circle.art_avatar_base import (
    _INK,
    _eyes,
    _fill_poly,
    _outline_width,
    _shade,
)

# ---------------- 海洋 ----------------


def _turtle(cv, cx, cy, r, color):
    """海龟：龟壳（六边形分块）+ 头 + 四鳍 + 小尾（替代"海豚"：海豚与鲸/鱼抢剪影，盲评已判死）。"""
    shell = _shade(color, 0.08)
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.035)
    # 四鳍 + 尾
    for dx, dy in ((-0.62, -0.34), (-0.62, 0.34), (0.60, -0.32), (0.60, 0.32)):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * 0.26,
                cy + r * dy - r * 0.14,
                cx + r * dx + r * 0.26,
                cy + r * dy + r * 0.14,
            ),
            fill=hex2rgb(_shade(color, 0.35)) + (255,),
            outline=ink,
            width=lw,
        )
    cv.d.polygon(
        [
            cv.p(cx + r * 0.62, cy + r * 0.06),
            cv.p(cx + r * 0.96, cy - r * 0.04),
            cv.p(cx + r * 0.62, cy + r * 0.18),
        ],
        fill=hex2rgb(_shade(color, 0.35)) + (255,),
        outline=ink,
        width=lw,
    )
    # 头
    cv.d.ellipse(
        cv.box(cx - r * 0.86, cy - r * 0.32, cx - r * 0.30, cy + r * 0.30),
        fill=hex2rgb(_shade(color, 0.30)) + (255,),
        outline=ink,
        width=lw,
    )
    # 壳
    cv.d.ellipse(
        cv.box(cx - r * 0.58, cy - r * 0.62, cx + r * 0.66, cy + r * 0.62),
        fill=hex2rgb(shell) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.40, cy - r * 0.44, cx + r * 0.48, cy + r * 0.44),
        outline=ink,
        width=_outline_width(r, 0.025),
    )
    for k in range(6):  # 壳块分线
        a = k * math.pi / 3 + math.pi / 6
        cv.d.line(
            [
                cv.p(cx + r * 0.04 + math.cos(a) * r * 0.16, cy + math.sin(a) * r * 0.16),
                cv.p(cx + r * 0.04 + math.cos(a) * r * 0.44, cy + math.sin(a) * r * 0.42),
            ],
            fill=ink,
            width=_outline_width(r, 0.022),
        )
    _eyes(cv, cx - r * 0.58, cy - r * 0.06, r * 0.52, gap=0.26)


def _whale(cv, cx, cy, r, color):
    """鲸鱼：**大头圆身** + 尾鳍 + 喷水柱（海豚是弯身，鲸是胖圆，剪影上不撞）。"""
    body = _shade(color, 0.14)
    cv.d.ellipse(
        cv.box(cx - r * 0.70, cy - r * 0.30, cx + r * 0.34, cy + r * 0.52),
        fill=hex2rgb(body) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    _fill_poly(
        cv,
        [
            (cx + r * 0.26, cy + r * 0.02),
            (cx + r * 0.80, cy - r * 0.34),
            (cx + r * 0.82, cy + r * 0.30),
            (cx + r * 0.30, cy + r * 0.20),
        ],
        body,
        r,
    )
    for dx, h in ((-0.12, 0.62), (0.02, 0.80), (0.16, 0.62)):  # 喷水
        cv.d.line(
            [cv.p(cx - r * 0.34 + r * dx, cy - r * 0.30), cv.p(cx - r * 0.42 + r * dx, cy - r * h)],
            fill=hex2rgb("#BFE3F5") + (255,),
            width=_outline_width(r, 0.05),
        )
    _fill_poly(
        cv,
        [
            (cx - r * 0.28, cy + r * 0.20),
            (cx + r * 0.02, cy + r * 0.36),
            (cx - r * 0.30, cy + r * 0.44),
        ],
        _shade(color, 0.45),
        r,
    )  # 腹部浅色
    _eyes(cv, cx - r * 0.40, cy + r * 0.02, r * 0.62, gap=0.32)


def _octopus(cv, cx, cy, r, color):
    body = _shade(color, 0.08)
    cv.d.ellipse(
        cv.box(cx - r * 0.52, cy - r * 0.62, cx + r * 0.52, cy + r * 0.30),
        fill=hex2rgb(body) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    for k in range(4):  # 触手
        for sx in (-1, 1):
            x0 = cx + sx * r * (0.14 + 0.13 * k)
            cv.d.arc(
                cv.box(x0 - r * 0.16, cy + r * 0.16, x0 + r * 0.16, cy + r * 0.78),
                start=190 if sx < 0 else 350,
                end=350 if sx < 0 else 510,
                fill=hex2rgb(_INK) + (230,),
                width=_outline_width(r, 0.05),
            )
    _eyes(cv, cx, cy - r * 0.22, r * 0.85, gap=0.40)


def _fish(cv, cx, cy, r, color):
    body = _shade(color, 0.05)
    cv.d.ellipse(
        cv.box(cx - r * 0.52, cy - r * 0.44, cx + r * 0.46, cy + r * 0.44),
        fill=hex2rgb(body) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    _fill_poly(
        cv,
        [(cx + r * 0.42, cy), (cx + r * 0.86, cy - r * 0.38), (cx + r * 0.86, cy + r * 0.38)],
        body,
        r,
    )
    for k in range(2):  # 白条纹（小丑鱼）
        x = cx - r * (0.10 + 0.26 * k)
        cv.d.rectangle(
            cv.box(x - r * 0.06, cy - r * 0.36, x + r * 0.06, cy + r * 0.36),
            fill=(255, 255, 255, 235),
        )
    _eyes(cv, cx - r * 0.24, cy - r * 0.04, r * 0.78, gap=0.32)


def _starfish(cv, cx, cy, r, color):
    pts = []
    for k in range(10):
        rad = r * (0.92 if k % 2 == 0 else 0.42)
        a = k * math.pi / 5 - math.pi / 2
        pts.append((cx + math.cos(a) * rad, cy + math.sin(a) * rad))
    _fill_poly(cv, pts, color, r)
    for k in range(5):
        a = k * 2 * math.pi / 5 - math.pi / 2
        cv.d.ellipse(
            cv.box(
                cx + math.cos(a) * r * 0.52 - r * 0.05,
                cy + math.sin(a) * r * 0.52 - r * 0.05,
                cx + math.cos(a) * r * 0.52 + r * 0.05,
                cy + math.sin(a) * r * 0.52 + r * 0.05,
            ),
            fill=hex2rgb(_shade(color, 0.45)) + (255,),
        )


def _shell(cv, cx, cy, r, color):
    """贝壳：扇形壳体 + 波浪唇缘 + 三条实心棱（盲评：旧版像扇子，且下方有个悬空小圆）。"""
    body = _shade(color, 0.05)
    ink = hex2rgb(_INK) + (255,)
    cv.d.pieslice(
        cv.box(cx - r * 0.84, cy - r * 0.70, cx + r * 0.84, cy + r * 0.74),
        start=180,
        end=360,
        fill=hex2rgb(body) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    # 波浪唇缘（沿底边四个小半圆）
    for k in range(4):
        x = cx - r * 0.60 + k * r * 0.40
        cv.d.pieslice(
            cv.box(x - r * 0.20, cy + r * 0.02, x + r * 0.20, cy + r * 0.30),
            start=0,
            end=180,
            fill=hex2rgb(body) + (255,),
            outline=ink,
            width=_outline_width(r, 0.028),
        )
    # 三条实心棱
    for dx in (-0.34, 0.0, 0.34):
        cv.d.line(
            [cv.p(cx, cy + r * 0.06), cv.p(cx + r * dx * 1.9, cy - r * 0.62)],
            fill=hex2rgb(_shade(color, -0.22, "#B36A80")) + (255,),
            width=_outline_width(r, 0.035),
        )
    # 铰合部
    cv.d.pieslice(
        cv.box(cx - r * 0.16, cy - r * 0.10, cx + r * 0.16, cy + r * 0.20),
        start=180,
        end=360,
        fill=hex2rgb(_shade(color, 0.45)) + (255,),
        outline=ink,
        width=_outline_width(r, 0.025),
    )


def _jellyfish(cv, cx, cy, r, color):
    """水母：厚伞盖 + 波浪下沿 + 珠链触手（旧版只画了一条细弧，看着像空盘）。"""
    body = _shade(color, 0.12)
    cv.d.pieslice(
        cv.box(cx - r * 0.68, cy - r * 0.70, cx + r * 0.68, cy + r * 0.30),
        start=180,
        end=360,
        fill=hex2rgb(body) + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r),
    )
    for k in range(4):  # 下沿波浪
        x = cx - r * 0.51 + k * r * 0.34
        cv.d.pieslice(
            cv.box(x - r * 0.17, cy + r * 0.10, x + r * 0.17, cy + r * 0.40),
            start=0,
            end=180,
            fill=hex2rgb(body) + (255,),
            outline=hex2rgb(_INK) + (255,),
            width=_outline_width(r, 0.03),
        )
    for dx in (-0.40, -0.14, 0.14, 0.40):  # 珠链触手
        x = cx + r * dx
        for k in range(3):
            cy2 = cy + r * (0.34 + 0.18 * k)
            cv.d.line(
                [cv.p(x, cy2 - r * 0.10), cv.p(x + r * 0.04, cy2)],
                fill=hex2rgb(_INK) + (200,),
                width=_outline_width(r, 0.03),
            )
            cv.d.ellipse(
                cv.box(x - r * 0.05, cy2 - r * 0.05, x + r * 0.05, cy2 + r * 0.05),
                fill=hex2rgb(_shade(color, 0.30)) + (230,),
            )
    for dx in (-0.22, 0.06):  # 伞盖高光
        cv.d.ellipse(
            cv.box(cx + r * dx - r * 0.07, cy - r * 0.54, cx + r * dx + r * 0.07, cy - r * 0.40),
            fill=(255, 255, 255, 190),
        )


def _seahorse(cv, cx, cy, r, color):
    """海马：**S 形连续体**（管状长吻 + 头顶小冠 + 卷尾）。

    盲评原话：「由 4–5 个圆球堆叠的身体，读作毛毛虫/虾」——旧版用递减圆拼，节间描边全露。
    现在先画一条粗的连续弧当身体，再用同色叠掉内部接缝。
    """
    body = _shade(color, 0.08)
    blue = hex2rgb(body) + (255,)
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.03)
    # 身体：外描边弧 + 内实心弧（宽笔画，S 形）
    box = cv.box(cx - r * 0.34, cy - r * 0.46, cx + r * 0.44, cy + r * 0.80)
    cv.d.arc(box, start=250, end=130, fill=ink, width=_outline_width(r, 0.34))
    cv.d.arc(box, start=250, end=130, fill=blue, width=int(r * 0.26 * SS))
    # 卷尾
    cv.d.arc(
        cv.box(cx - r * 0.30, cy + r * 0.46, cx + r * 0.20, cy + r * 0.86),
        start=20,
        end=300,
        fill=ink,
        width=lw,
    )
    cv.d.arc(
        cv.box(cx - r * 0.26, cy + r * 0.50, cx + r * 0.16, cy + r * 0.82),
        start=20,
        end=300,
        fill=blue,
        width=int(r * 0.20 * SS),
    )
    # 头 + 管状吻
    cv.d.ellipse(
        cv.box(cx - r * 0.44, cy - r * 0.70, cx + r * 0.12, cy - r * 0.16),
        fill=blue,
        outline=ink,
        width=lw,
    )
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.92, cy - r * 0.54, cx - r * 0.36, cy - r * 0.34),
        radius=r * 0.10 * SS,
        fill=blue,
        outline=ink,
        width=lw,
    )
    # 头顶小冠
    cv.d.polygon(
        [
            cv.p(cx - r * 0.30, cy - r * 0.62),
            cv.p(cx - r * 0.16, cy - r * 0.96),
            cv.p(cx - r * 0.02, cy - r * 0.62),
        ],
        fill=blue,
        outline=ink,
        width=lw,
    )
    # 背鳍
    cv.d.polygon(
        [
            cv.p(cx + r * 0.30, cy - r * 0.10),
            cv.p(cx + r * 0.56, cy + r * 0.14),
            cv.p(cx + r * 0.26, cy + r * 0.22),
        ],
        fill=_shade(color, 0.35),
        outline=ink,
        width=lw,
    )
    _eyes(cv, cx - r * 0.22, cy - r * 0.44, r * 0.55, gap=0.28)


OBJECTS = {
    "ocean_turtle": _turtle,
    "ocean_whale": _whale,
    "ocean_octopus": _octopus,
    "ocean_fish": _fish,
    "ocean_starfish": _starfish,
    "ocean_shell": _shell,
    "ocean_jellyfish": _jellyfish,
    "ocean_seahorse": _seahorse,
}
