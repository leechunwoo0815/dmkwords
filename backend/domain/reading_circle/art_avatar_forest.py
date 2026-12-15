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

# ---------------- 森林（景物） ----------------


def _owl(cv, cx, cy, r, color):
    """猫头鹰：圆身 + 耳簇 + 两片眼盘 + V 形喙 + 翅膀（不再套娃娃脸，避免"两张嘴"）。

    盲评原话：旧版是"猫戴了一只鸟嘴"——喙下面还留着通用微笑弧，且眼盘交叉出 X 形破口。
    """
    body = _shade(color, 0.20)
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.035)
    # 耳簇
    for sx in (-1, 1):
        cv.d.polygon(
            [
                cv.p(cx + sx * r * 0.34, cy - r * 0.62),
                cv.p(cx + sx * r * 0.56, cy - r * 0.98),
                cv.p(cx + sx * r * 0.70, cy - r * 0.52),
            ],
            fill=hex2rgb(body) + (255,),
            outline=ink,
            width=lw,
        )
    # 身体
    cv.d.ellipse(
        cv.box(cx - r * 0.70, cy - r * 0.64, cx + r * 0.70, cy + r * 0.80),
        fill=hex2rgb(body) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    # 翅膀
    for sx in (-1, 1):
        cv.d.ellipse(
            cv.box(
                cx + sx * r * 0.62 - r * 0.16,
                cy - r * 0.10,
                cx + sx * r * 0.62 + r * 0.16,
                cy + r * 0.52,
            ),
            fill=hex2rgb(_shade(color, 0.42)) + (255,),
            outline=ink,
            width=_outline_width(r, 0.028),
        )
    # 眼盘（两片连通的心形叶：先两圆再补中间，避免 X 破口）
    for sx in (-1, 1):
        cv.d.ellipse(
            cv.box(
                cx + sx * r * 0.32 - r * 0.30,
                cy - r * 0.40,
                cx + sx * r * 0.32 + r * 0.30,
                cy + r * 0.20,
            ),
            fill=hex2rgb("#FFF6E8") + (255,),
            outline=ink,
            width=_outline_width(r, 0.028),
        )
    for sx in (-1, 1):
        ex, ey = cx + sx * r * 0.32, cy - r * 0.10
        cv.d.ellipse(
            cv.box(ex - r * 0.16, ey - r * 0.16, ex + r * 0.16, ey + r * 0.16),
            fill=hex2rgb(_INK) + (255,),
        )
        cv.d.ellipse(
            cv.box(ex - r * 0.05, ey - r * 0.12, ex + r * 0.05, ey - r * 0.02),
            fill=(255, 255, 255, 255),
        )
    # 喙（V 形）
    cv.d.polygon(
        [
            cv.p(cx - r * 0.10, cy + r * 0.10),
            cv.p(cx + r * 0.10, cy + r * 0.10),
            cv.p(cx, cy + r * 0.34),
        ],
        fill=hex2rgb("#F5A33B") + (255,),
        outline=ink,
        width=_outline_width(r, 0.025),
    )
    # 爪
    for sx in (-1, 1):
        cv.d.line(
            [cv.p(cx + sx * r * 0.24, cy + r * 0.76), cv.p(cx + sx * r * 0.24, cy + r * 0.96)],
            fill=ink,
            width=_outline_width(r, 0.04),
        )


def _squirrel(cv, cx, cy, r, color):
    """小松鼠：大尾巴（比脸更认人）+ 圆耳 + 抱着一颗橡果。"""
    fur = _shade(color, 0.10)
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.035)
    # 大尾巴（S 形，卷到身后上方）
    tail_box = cv.box(cx + r * 0.10, cy - r * 0.86, cx + r * 1.06, cy + r * 0.66)
    cv.d.arc(tail_box, start=250, end=110, fill=ink, width=_outline_width(r, 0.40))
    cv.d.arc(
        tail_box,
        start=250,
        end=110,
        fill=hex2rgb(_shade(color, 0.36)) + (255,),
        width=int(r * 0.30 * SS),
    )
    # 身体 + 头
    cv.d.ellipse(
        cv.box(cx - r * 0.52, cy - r * 0.10, cx + r * 0.36, cy + r * 0.78),
        fill=hex2rgb(fur) + (255,),
        outline=ink,
        width=lw,
    )
    cv.d.ellipse(
        cv.box(cx - r * 0.60, cy - r * 0.66, cx + r * 0.30, cy + r * 0.16),
        fill=hex2rgb(fur) + (255,),
        outline=ink,
        width=lw,
    )
    # 耳朵
    for sx in (-1, 1):
        cv.d.ellipse(
            cv.box(
                cx - r * 0.34 + sx * r * 0.26 - r * 0.12,
                cy - r * 0.86,
                cx - r * 0.34 + sx * r * 0.26 + r * 0.12,
                cy - r * 0.60,
            ),
            fill=hex2rgb(fur) + (255,),
            outline=ink,
            width=lw,
        )
    # 橡果（抱在胸前）
    cv.d.ellipse(
        cv.box(cx - r * 0.10, cy + r * 0.20, cx + r * 0.34, cy + r * 0.62),
        fill=hex2rgb("#C08A4E") + (255,),
        outline=ink,
        width=_outline_width(r, 0.03),
    )
    _eyes(cv, cx - r * 0.28, cy - r * 0.34, r * 0.52, gap=0.30)


def _deer(cv, cx, cy, r, color):
    """小鹿：**叶形长耳（外撇）+ 长吻 + 深色三角鼻 + 贴头鹿角**。

    盲评原话：「耳朵是正圆熊耳、鹿角像两根天线且根部悬空、圆脸」→ 整张读成"熊"。
    所以小鹿不走 art_mascot 娃娃脸，改画专属头型。
    """
    fur = _shade(color, 0.14)
    light = _shade(color, 0.50)
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.032)
    # 鹿角（分叉处圆头，根部压进头圆 4px）
    for sx in (-1, 1):
        cv.d.line(
            [cv.p(cx + sx * r * 0.30, cy - r * 0.54), cv.p(cx + sx * r * 0.46, cy - r * 0.92)],
            fill=ink,
            width=_outline_width(r, 0.075),
            joint="curve",
        )
        cv.d.line(
            [cv.p(cx + sx * r * 0.40, cy - r * 0.80), cv.p(cx + sx * r * 0.74, cy - r * 0.98)],
            fill=ink,
            width=_outline_width(r, 0.06),
        )
        for x, y in ((0.46, 0.92), (0.74, 0.98)):  # 分叉端头补圆角，避免方切
            cv.d.ellipse(
                cv.box(
                    cx + sx * r * x - r * 0.06,
                    cy - r * y - r * 0.06,
                    cx + sx * r * x + r * 0.06,
                    cy - r * y + r * 0.06,
                ),
                fill=ink,
            )
    for sx in (-1, 1):
        cv.d.polygon(
            [
                cv.p(cx + sx * r * 0.34, cy - r * 0.40),
                cv.p(cx + sx * r * 0.96, cy - r * 0.78),
                cv.p(cx + sx * r * 0.62, cy - r * 0.10),
            ],
            fill=hex2rgb(fur) + (255,),
            outline=ink,
            width=lw,
        )
        cv.d.polygon(
            [
                cv.p(cx + sx * r * 0.46, cy - r * 0.36),
                cv.p(cx + sx * r * 0.80, cy - r * 0.66),
                cv.p(cx + sx * r * 0.60, cy - r * 0.22),
            ],
            fill=hex2rgb(light) + (255,),
        )
    # 头（上宽下窄的长脸）
    cv.d.polygon(
        [
            cv.p(cx - r * 0.56, cy - r * 0.46),
            cv.p(cx + r * 0.56, cy - r * 0.46),
            cv.p(cx + r * 0.34, cy + r * 0.44),
            cv.p(cx - r * 0.34, cy + r * 0.44),
        ],
        fill=hex2rgb(fur) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.34, cy - r * 0.46, cx + r * 0.34, cy + r * 0.44),
        radius=r * 0.30 * SS,
        fill=hex2rgb(fur) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    # 白吻 + 深三角鼻
    cv.d.ellipse(
        cv.box(cx - r * 0.26, cy + r * 0.10, cx + r * 0.26, cy + r * 0.52),
        fill=hex2rgb("#FFF6EC") + (255,),
    )
    cv.d.polygon(
        [
            cv.p(cx - r * 0.14, cy + r * 0.14),
            cv.p(cx + r * 0.14, cy + r * 0.14),
            cv.p(cx, cy + r * 0.34),
        ],
        fill=hex2rgb(_INK) + (255,),
    )
    # 眼（小而圆，间距宽）
    for sx in (-1, 1):
        ex, ey = cx + sx * r * 0.34, cy - r * 0.14
        cv.d.ellipse(
            cv.box(ex - r * 0.13, ey - r * 0.15, ex + r * 0.13, ey + r * 0.15),
            fill=(255, 255, 255, 255),
            outline=ink,
            width=_outline_width(r, 0.026),
        )
        cv.d.ellipse(
            cv.box(ex - r * 0.07, ey - r * 0.08, ex + r * 0.07, ey + r * 0.08),
            fill=hex2rgb(_INK) + (255,),
        )
    # 斑点
    for dx, dy in ((-0.30, 0.30), (0.24, 0.34), (0.0, 0.44)):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * 0.05,
                cy + r * dy - r * 0.05,
                cx + r * dx + r * 0.05,
                cy + r * dy + r * 0.05,
            ),
            fill=hex2rgb(light) + (255,),
        )


def _mushroom(cv, cx, cy, r, color):
    """蘑菇：菌盖压住菌柄上沿（盲评：旧版柄与盖只一条直线相接，像帽子浮在盒子上）。"""
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.032)
    cv.d.rounded_rectangle(
        cv.box(cx - r * 0.26, cy - r * 0.16, cx + r * 0.26, cy + r * 0.70),
        radius=r * 0.14 * SS,
        fill=hex2rgb("#FFF3E4") + (255,),
        outline=ink,
        width=lw,
    )
    cv.d.pieslice(
        cv.box(cx - r * 0.78, cy - r * 0.68, cx + r * 0.78, cy + r * 0.32),
        start=180,
        end=360,
        fill=hex2rgb(color) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    for dx, dy, rr in ((-0.34, -0.34, 0.10), (0.00, -0.48, 0.085), (0.34, -0.32, 0.10)):
        cv.d.ellipse(
            cv.box(
                cx + r * dx - r * rr,
                cy + r * dy - r * rr,
                cx + r * dx + r * rr,
                cy + r * dy + r * rr,
            ),
            fill=(255, 255, 255, 255),
        )


def _pine(cv, cx, cy, r, color):
    for k, (dy, w) in enumerate(((-0.58, 0.52), (-0.22, 0.68), (0.16, 0.84))):
        _fill_poly(
            cv,
            [
                (cx, cy + r * (dy - 0.40)),
                (cx + r * w, cy + r * (dy + 0.16)),
                (cx - r * w, cy + r * (dy + 0.16)),
            ],
            _shade(color, 0.10 + 0.06 * k),
            r,
        )
    cv.d.rectangle(
        cv.box(cx - r * 0.11, cy + r * 0.32, cx + r * 0.11, cy + r * 0.66),
        fill=hex2rgb("#A9754A") + (255,),
        outline=hex2rgb(_INK) + (255,),
        width=_outline_width(r, 0.035),
    )


def _acorn(cv, cx, cy, r, color):
    """橡果：**壳斗压住果实上 1/3**、果实底部收尖、竖纹贴轮廓（盲评：旧版壳果完全分离像两个图形）。"""
    ink = hex2rgb(_INK) + (255,)
    lw = _outline_width(r, 0.032)
    # 果实：底部收尖的水滴
    cv.d.polygon(
        [
            cv.p(cx - r * 0.44, cy - r * 0.10),
            cv.p(cx + r * 0.44, cy - r * 0.10),
            cv.p(cx + r * 0.30, cy + r * 0.52),
            cv.p(cx, cy + r * 0.72),
            cv.p(cx - r * 0.30, cy + r * 0.52),
        ],
        fill=hex2rgb(_shade(color, 0.42)) + (255,),
        outline=ink,
        width=lw,
    )
    # 壳斗（半圆 + 下沿弧线包住果实上 1/3）
    cv.d.pieslice(
        cv.box(cx - r * 0.56, cy - r * 0.70, cx + r * 0.56, cy + r * 0.22),
        start=180,
        end=360,
        fill=hex2rgb(color) + (255,),
        outline=ink,
        width=_outline_width(r),
    )
    # 竖纹（从壳斗顶到壳斗下沿，贴轮廓）
    for k in range(5):
        a = math.pi + (k + 0.5) * math.pi / 5
        x0 = cx + math.cos(a) * r * 0.50
        y0 = cy + math.sin(a) * r * 0.46
        cv.d.line(
            [cv.p(cx + (x0 - cx) * 0.34, cy - r * 0.62), cv.p(x0, y0)],
            fill=hex2rgb(_shade(color, -0.25, "#7A4F27")) + (255,),
            width=_outline_width(r, 0.028),
        )
    # 果柄（垂直、加粗）
    cv.d.line(
        [cv.p(cx, cy - r * 0.66), cv.p(cx, cy - r * 0.96)], fill=ink, width=_outline_width(r, 0.07)
    )


OBJECTS = {
    "forest_deer": _deer,
    "forest_owl": _owl,
    "forest_squirrel": _squirrel,
    "forest_mushroom": _mushroom,
    "forest_pine": _pine,
    "forest_acorn": _acorn,
}
