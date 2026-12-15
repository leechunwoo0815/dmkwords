# backend/domain/reading_circle/art_mascot.py — 吉祥物（WM15，从 art.py 拆出防 god file）
"""大眼腮红吉祥物：12 种动物的耳/鬃/角/刺/喙特征 + 五官。

与 art.py 是**单向依赖**（本模块 import art；art 不反向引用），避免循环导入。
"""

from __future__ import annotations

import math

from .art import INK, PAPER, SS, Canvas, hex2rgb  # noqa: F401

# 恐龙的 3 片背刺：**基边半径必须 ≤ 1.0r**（落在头圆内、被脸盖住），否则三角形会飘在脸外
DINO_BASE_R = 0.94
DINO_SPIKES = ((-114.0, 14.0, 1.44), (-90.0, 15.0, 1.54), (-66.0, 14.0, 1.44))
# 刺猬的刺群：整圈 14 尖，尖/谷交替（谷 0.96r < 1.0r → 根部落进脸内，不会露缝）
HEDGEHOG_SPIKES = 14
HEDGEHOG_TIP = 1.22
HEDGEHOG_VALLEY = 0.96


def dino_spikes(cx: float, cy: float, r: float) -> list[list[tuple[float, float]]]:
    """恐龙的 3 片背刺多边形（逻辑坐标；抽出来是为了让判据能直接断言"根部在不在头圆上"）。

    2026-11-30（第一百九十九批）：旧实现按固定 x 偏移（-0.56/-0.04/0.48）× 固定 y（-0.82）
    摆三片三角，最右一片的外角在 √(0.98²+0.78²)≈1.25r 处——**整片飘在脸右外侧**，
    甲方原话「绿色的上面的三个三角形，有一个已经在脸外面了」。现在按角度贴在头圆上。
    """
    out: list[list[tuple[float, float]]] = []
    for mid_deg, half_deg, tip in DINO_SPIKES:
        mid = math.radians(mid_deg)
        half = math.radians(half_deg)
        out.append(
            [
                (
                    cx + math.cos(mid - half) * r * DINO_BASE_R,
                    cy + math.sin(mid - half) * r * DINO_BASE_R,
                ),
                (cx + math.cos(mid) * r * tip, cy + math.sin(mid) * r * tip),
                (
                    cx + math.cos(mid + half) * r * DINO_BASE_R,
                    cy + math.sin(mid + half) * r * DINO_BASE_R,
                ),
            ]
        )
    return out


def hedgehog_ring(cx: float, cy: float, r: float) -> list[tuple[float, float]]:
    """刺猬的刺群多边形（尖/谷交替，**整圈闭合**）。

    2026-11-30（第一百九十九批）：旧实现只扫 273°（0.94π 起、扫 1.52π），
    缺口用两个点 (0.80r, 0.66r) / (-0.80r, 0.66r) 直线收口 —— 缺口正好落在**左下**，
    甲方原话「左下角缺少一块鬃毛」。现在整圈均匀闭合，左下不再是缺口。
    """
    pts: list[tuple[float, float]] = []
    for k in range(HEDGEHOG_SPIKES * 2):
        a = -math.pi / 2 + math.pi * k / HEDGEHOG_SPIKES
        rad = r * (HEDGEHOG_TIP if k % 2 == 0 else HEDGEHOG_VALLEY)
        pts.append((cx + math.cos(a) * rad, cy + math.sin(a) * rad))
    return pts


def _ears(
    cv: Canvas,
    cx: float,
    cy: float,
    r: float,
    kind: str,
    ear_rgb: tuple,
    ink_rgb: tuple,
    blush_rgb: tuple,
    lw: float,
) -> None:
    """耳朵/头部特征（画在头之前）：内耳用**实色**同步缩放，杜绝描边与内层之间露白缝。"""
    d = cv.d
    if kind in ("cat", "fox"):
        for sx in (-1, 1):
            narrow = 1.06 if kind == "fox" else 1.0
            outer = [
                cv.p(cx + sx * r * 0.42, cy - r * 0.76),
                cv.p(cx + sx * r * 1.02 * narrow, cy - r * 1.30),
                cv.p(cx + sx * r * 1.00, cy - r * 0.30),
            ]
            d.polygon(outer, fill=ear_rgb, outline=ink_rgb, width=int(lw * SS))
            inner = [
                cv.p(cx + sx * r * 0.60, cy - r * 0.72),
                cv.p(cx + sx * r * 0.92 * narrow, cy - r * 1.06),
                cv.p(cx + sx * r * 0.90, cy - r * 0.48),
            ]
            d.polygon(inner, fill=blush_rgb)
    elif kind == "bunny":
        for sx in (-1, 1):
            bx = cx + sx * r * 0.30
            tx = bx + sx * r * 0.22
            ty = cy - r * 1.30
            d.ellipse(
                cv.box(min(bx, tx) - r * 0.27, ty, max(bx, tx) + r * 0.27, cy - r * 0.16),
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * SS),
            )
            d.ellipse(
                cv.box(
                    min(bx, tx) - r * 0.13, ty + r * 0.22, max(bx, tx) + r * 0.13, cy - r * 0.34
                ),
                fill=blush_rgb,
            )
    elif kind == "dog":
        # 垂耳：向外下挂出头部轮廓（此前贴在头内侧被头盖住 → 认不出狗）
        for sx in (-1, 1):
            d.rounded_rectangle(
                cv.box(
                    cx + sx * r * 0.92 - r * 0.34,
                    cy - r * 0.74,
                    cx + sx * r * 0.92 + r * 0.34,
                    cy + r * 0.62,
                ),
                radius=r * 0.32 * SS,
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * SS),
            )
    elif kind == "panda":
        for sx in (-1, 1):
            d.ellipse(
                cv.box(
                    cx + sx * r * 0.72 - r * 0.33,
                    cy - r * 0.84 - r * 0.33,
                    cx + sx * r * 0.72 + r * 0.33,
                    cy - r * 0.84 + r * 0.33,
                ),
                fill=hex2rgb("#3B3B3B") + (255,),
                outline=ink_rgb,
                width=int(lw * 0.6 * SS),
            )
    elif kind == "lion":
        # 鬃毛：一圈交叠圆（同色深浅交替）
        for k in range(14):
            a = 2 * math.pi * k / 14
            mx, my = cx + math.cos(a) * r * 1.02, cy + math.sin(a) * r * 1.02
            d.ellipse(
                cv.box(mx - r * 0.34, my - r * 0.34, mx + r * 0.34, my + r * 0.34),
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * 0.7 * SS),
            )
    elif kind == "owl":
        for sx in (-1, 1):
            d.polygon(
                [
                    cv.p(cx + sx * r * 0.30, cy - r * 0.86),
                    cv.p(cx + sx * r * 0.86, cy - r * 1.34),
                    cv.p(cx + sx * r * 0.94, cy - r * 0.60),
                ],
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * SS),
            )
    elif kind == "deer":
        for sx in (-1, 1):
            a = cv.p  # 鹿角：两段折线
            d.line(
                [
                    a(cx + sx * r * 0.34, cy - r * 0.78),
                    a(cx + sx * r * 0.44, cy - r * 1.00),
                    a(cx + sx * r * 0.68, cy - r * 1.14),
                ],
                fill=ink_rgb,
                width=int(lw * 2.8 * SS),
                joint="curve",
            )
            d.line(
                [a(cx + sx * r * 0.46, cy - r * 0.94), a(cx + sx * r * 0.78, cy - r * 1.02)],
                fill=ink_rgb,
                width=int(lw * 2.4 * SS),
            )
            d.ellipse(
                cv.box(
                    cx + sx * r * 0.74 - r * 0.22,
                    cy - r * 0.66 - r * 0.26,
                    cx + sx * r * 0.74 + r * 0.22,
                    cy - r * 0.66 + r * 0.26,
                ),
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * 0.8 * SS),
            )
    elif kind == "hedgehog":
        # 刺群：整圈 14 尖闭合（旧实现留了左下缺口，见 hedgehog_ring 文档）
        d.polygon(
            [cv.p(x, y) for x, y in hedgehog_ring(cx, cy, r)],
            fill=ear_rgb,
            outline=ink_rgb,
            width=int(lw * SS),
        )
    elif kind == "dino":
        # 背刺：3 片大三角，基边贴在头圆上（旧的第三片飘在脸外，见 dino_spikes 文档）
        for pts in dino_spikes(cx, cy, r):
            d.polygon(
                [cv.p(x, y) for x, y in pts],
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * 0.9 * SS),
            )
    else:  # bear / 通用圆耳
        if kind == "penguin":
            return  # 企鹅无耳
        for sx in (-1, 1):
            d.ellipse(
                cv.box(
                    cx + sx * r * 0.74 - r * 0.31,
                    cy - r * 0.80 - r * 0.31,
                    cx + sx * r * 0.74 + r * 0.31,
                    cy - r * 0.80 + r * 0.31,
                ),
                fill=ear_rgb,
                outline=ink_rgb,
                width=int(lw * SS),
            )
            d.ellipse(
                cv.box(
                    cx + sx * r * 0.74 - r * 0.16,
                    cy - r * 0.80 - r * 0.16,
                    cx + sx * r * 0.74 + r * 0.16,
                    cy - r * 0.80 + r * 0.16,
                ),
                fill=blush_rgb,
            )


def _feature(
    cv: Canvas, cx: float, cy: float, r: float, kind: str, ink_rgb: tuple, alpha: int = 255
) -> None:
    """物种特征（眼睛之后画）：企鹅白脸/橙喙、猫头鹰喙、狐狸白口鼻。"""
    d = cv.d
    if kind == "penguin":
        d.ellipse(
            cv.box(cx - r * 0.62, cy - r * 0.30, cx + r * 0.62, cy + r * 0.74),
            fill=(255, 255, 255, alpha),
        )
        d.polygon(
            [
                cv.p(cx - r * 0.20, cy + r * 0.16),
                cv.p(cx + r * 0.20, cy + r * 0.16),
                cv.p(cx, cy + r * 0.44),
            ],
            fill=hex2rgb("#F59E42") + (alpha,),
            outline=ink_rgb,
            width=int(max(1.2, r * 0.02) * SS),
        )
    elif kind == "owl":
        for sx in (-1, 1):
            d.ellipse(
                cv.box(
                    cx + sx * r * 0.34 - r * 0.40,
                    cy - r * 0.12 - r * 0.42,
                    cx + sx * r * 0.34 + r * 0.40,
                    cy - r * 0.12 + r * 0.42,
                ),
                fill=(255, 250, 238, 235),
            )
        d.polygon(
            [
                cv.p(cx - r * 0.22, cy + r * 0.18),
                cv.p(cx + r * 0.22, cy + r * 0.18),
                cv.p(cx, cy + r * 0.58),
            ],
            fill=hex2rgb("#F59E42") + (alpha,),
            outline=ink_rgb,
            width=int(max(1.2, r * 0.022) * SS),
        )
    elif kind == "fox":
        d.ellipse(
            cv.box(cx - r * 0.56, cy + r * 0.06, cx + r * 0.56, cy + r * 0.72),
            fill=(255, 253, 246, alpha),
        )
        d.polygon(
            [
                cv.p(cx - r * 0.58, cy + r * 0.20),
                cv.p(cx - r * 0.96, cy + r * 0.30),
                cv.p(cx - r * 0.54, cy + r * 0.46),
            ],
            fill=(255, 253, 246, alpha),
        )
        d.polygon(
            [
                cv.p(cx + r * 0.58, cy + r * 0.20),
                cv.p(cx + r * 0.96, cy + r * 0.30),
                cv.p(cx + r * 0.54, cy + r * 0.46),
            ],
            fill=(255, 253, 246, alpha),
        )
    elif kind == "hedgehog":
        d.ellipse(
            cv.box(cx - r * 0.50, cy + r * 0.04, cx + r * 0.50, cy + r * 0.70),
            fill=hex2rgb("#FBE3CB") + (alpha,),
        )
        d.polygon(
            [
                cv.p(cx - r * 0.30, cy + r * 0.30),
                cv.p(cx - r * 0.86, cy + r * 0.14),
                cv.p(cx - r * 0.30, cy + r * 0.52),
            ],
            fill=hex2rgb("#FBE3CB") + (alpha,),
        )
        d.polygon(
            [
                cv.p(cx + r * 0.30, cy + r * 0.30),
                cv.p(cx + r * 0.86, cy + r * 0.14),
                cv.p(cx + r * 0.30, cy + r * 0.52),
            ],
            fill=hex2rgb("#FBE3CB") + (alpha,),
        )


def mascot(
    cv: Canvas,
    cx: float,
    cy: float,
    r: float,
    *,
    kind: str = "cat",
    fur: str = "#FFC98F",
    ear: str | None = None,
    ink: str = INK,
    blush: str = "#FF9CB4",
    alpha: int = 255,
    nose: bool = True,
    eye_scale: float = 1.0,
    blush_on: bool = True,
) -> None:
    """大眼腮红吉祥物（卡哇伊核心信号）：耳 / 头 / 眼+双高光 / 鼻 / 腮红 / 小 w 嘴。

    `eye_scale` / `blush_on` 是**头像库 v2（第两百批）**加的差异化开关：森林组五只动物若共用
    同一套五官，凑在一起又是一张脸（甲方原话「相似度太高」）。默认值保持旧观感不变，
    卡片/旧头像 id 的渲染结果不受影响。
    """
    d = cv.d
    fur_rgb = hex2rgb(fur) + (alpha,)
    ear_rgb = hex2rgb(ear or fur) + (alpha,)
    ink_rgb = hex2rgb(ink) + (alpha,)
    blush_rgb = hex2rgb(blush) + (alpha,)
    lw = max(2.0, r * 0.048)

    _ears(cv, cx, cy, r, kind, ear_rgb, ink_rgb, blush_rgb, lw)

    # 头
    d.ellipse(
        cv.box(cx - r, cy - r, cx + r, cy + r), fill=fur_rgb, outline=ink_rgb, width=int(lw * SS)
    )

    # 熊猫黑眼圈（大眼窝）
    if kind == "panda":
        for sx in (-1, 1):
            d.ellipse(
                cv.box(
                    cx + sx * r * 0.36 - r * 0.29,
                    cy - r * 0.14 - r * 0.33,
                    cx + sx * r * 0.36 + r * 0.29,
                    cy - r * 0.14 + r * 0.33,
                ),
                fill=hex2rgb("#3B3B3B") + (alpha,),
            )

    # 物种特征（白脸/喙/口鼻）
    _feature(cv, cx, cy, r, kind, ink_rgb, alpha)

    # 眼睛：白底 + 瞳孔 + 双高光（画在特征之后，保证不被白脸遮住）
    for sx in (-1, 1):
        ex, ey = cx + sx * r * 0.33, cy - r * 0.10
        er = r * 0.21 * eye_scale
        d.ellipse(
            cv.box(ex - er, ey - er * 1.12, ex + er, ey + er * 1.12),
            fill=(255, 255, 255, alpha),
            outline=ink_rgb,
            width=int(max(1.5, r * 0.028) * SS),
        )
        pr = er * 0.58
        d.ellipse(
            cv.box(ex - pr, ey - pr * 0.92, ex + pr, ey + pr * 1.08), fill=hex2rgb(ink) + (alpha,)
        )
        hr = er * 0.30
        d.ellipse(
            cv.box(
                ex + pr * 0.10, ey - pr * 0.80, ex + pr * 0.10 + hr * 2, ey - pr * 0.80 + hr * 2
            ),
            fill=(255, 255, 255, alpha),
        )

    # 鼻子（物种辨识度关键）
    if nose:
        ny = cy + r * 0.20
        if kind == "panda":
            d.ellipse(
                cv.box(cx - r * 0.15, ny - r * 0.10, cx + r * 0.15, ny + r * 0.11),
                fill=hex2rgb("#3B3B3B") + (alpha,),
            )
        elif kind == "bunny":
            d.polygon(
                [
                    cv.p(cx - r * 0.12, ny - r * 0.07),
                    cv.p(cx + r * 0.12, ny - r * 0.07),
                    cv.p(cx, ny + r * 0.11),
                ],
                fill=blush_rgb,
            )
        else:
            d.ellipse(
                cv.box(cx - r * 0.11, ny - r * 0.08, cx + r * 0.11, ny + r * 0.09),
                fill=hex2rgb(ink) + (alpha,),
            )
            d.arc(
                cv.box(cx - r * 0.11, ny - r * 0.02, cx + r * 0.11, ny + r * 0.20),
                start=20,
                end=160,
                fill=hex2rgb(ink) + (alpha,),
                width=int(max(1.4, r * 0.026) * SS),
            )

    # 腮红（`blush_on=False` 用于猫头鹰/刺猬这类"不该有腮红"的动物）
    for sx in (-1, 1) if blush_on else ():
        bx, by = cx + sx * r * 0.64, cy + r * 0.32
        d.ellipse(
            cv.box(bx - r * 0.21, by - r * 0.13, bx + r * 0.21, by + r * 0.13),
            fill=hex2rgb(blush) + (int(alpha * 0.6),),
        )

    # 嘴：小 w 弧（熊猫/兔已有鼻，嘴下移）
    my = cy + r * 0.40 if kind in ("panda", "bunny") else cy + r * 0.44
    d.arc(
        cv.box(cx - r * 0.20, my - r * 0.18, cx + r * 0.20, my + r * 0.14),
        start=18,
        end=162,
        fill=ink_rgb,
        width=int(max(1.5, r * 0.034) * SS),
    )


# ---------------- 文字与容器 ----------------
