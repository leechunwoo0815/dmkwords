# tests/unit/test_mascot_art_geometry_20261130.py — 吉祥物特征形状的几何判据（第一百九十九批）
"""甲方指着两张大图说的真缺陷（不是裁切、也不是没重建）：

- **恐龙**（`breakthrough` 卡）：「绿色的上面的三个三角形，有一个已经在脸外面了」——
  旧实现按固定 x 偏移（-0.56/-0.04/0.48）× 固定 y（-0.82）摆三片三角，最右一片的外角在
  `√(0.98²+0.78²) ≈ 1.25r`，整片飘在脸右外侧。
- **刺猬**（`weekly_report` 卡）：「左下角缺少一块鬃毛」——旧实现只扫 273°
  （`0.94π` 起、扫 `1.52π`），缺口用两个点 `(±0.80r, 0.66r)` 直线收口，缺口正好落在左下。

这两处都是**形状几何**问题，像素级"看起来对不对"靠人眼，但**几何事实**可以机械化：
① 恐龙的每片刺，基边两个顶点必须落在头圆内（`≤1.0r`），否则就是"飘在脸外"；
② 刺猬的刺环必须是**整圈等角闭合**的多边形（相邻顶点角度差恒为 `π/n`，且首尾闭合），
   且所有顶点半径只有"尖/谷"两种取值（任何 `(0.80r, 0.66r)` 这种临时收口点都算复辟）。
"""

from __future__ import annotations

import math

import pytest

from backend.domain.reading_circle import art
from backend.domain.reading_circle.art_mascot import (
    DINO_BASE_R,
    HEDGEHOG_SPIKES,
    HEDGEHOG_TIP,
    HEDGEHOG_VALLEY,
    dino_spikes,
    hedgehog_ring,
)

# 纯形状几何判据（解析顶点坐标，不读库）：跳过 clean_db 重置（第两百一十一批）
pytestmark = pytest.mark.no_db

CX, CY, R = 206.0, 660.0, 88.0


def _dist(x: float, y: float) -> float:
    return math.hypot(x - CX, y - CY)


def test_dino_has_three_spikes_all_anchored_on_head():
    """每片刺的基边两顶点必须在头圆内（被脸盖住 = 长在脸上），否则就是飘在脸外。"""
    spikes = dino_spikes(CX, CY, R)
    assert len(spikes) == 3
    for i, pts in enumerate(spikes):
        base_a, tip, base_b = pts
        for name, (x, y) in (("左基", base_a), ("右基", base_b)):
            assert _dist(x, y) <= R * 1.0 + 1e-6, (
                f"第 {i + 1} 片刺的{name}点距圆心 {_dist(x, y) / R:.2f}r（必须 ≤1.00r）——"
                f"超出头圆就会像旧版那样飘在脸旁边"
            )
        assert _dist(*tip) > R, f"第 {i + 1} 片刺的尖必须露在头外（现在 {_dist(*tip) / R:.2f}r）"
        # 反向：刺不能退化成零宽（专家复审 #8：half_deg=0 时三片零宽三角画不出任何可见刺，
        # 原来的四条断言仍全绿）。用"三角形面积 + 底边张开角"双判。
        base_len = math.dist(base_a, base_b)
        assert base_len >= R * 0.10, f"第 {i + 1} 片刺的底边只有 {base_len / R:.2f}r（太窄）"
        area = 0.5 * abs(
            (base_a[0] - tip[0]) * (base_b[1] - tip[1])
            - (base_b[0] - tip[0]) * (base_a[1] - tip[1])
        )
        assert area >= (R**2) * 0.02, f"第 {i + 1} 片刺面积 {area / (R**2):.3f}r² 太小（退化了）"


def test_dino_spikes_are_symmetric_about_vertical():
    """三片刺关于竖直中线对称（旧版整体右偏，最右一片落到圆外）。"""
    tips = [spike[1][0] - CX for spike in dino_spikes(CX, CY, R)]
    assert tips[0] < 0 < tips[2], tips
    assert abs(tips[0] + tips[2]) < 1e-6, f"左右两片不对称：{tips}"
    assert abs(tips[1]) < 1e-6, f"中间那片应正对头顶：{tips}"


def test_hedgehog_ring_closes_full_circle_with_even_spacing():
    """刺环必须整圈闭合、等角：相邻顶点角度差恒为 π/n，首尾也要接上（旧版缺 86° → 左下缺一块）。"""
    ring = hedgehog_ring(CX, CY, R)
    assert len(ring) == HEDGEHOG_SPIKES * 2
    step = math.pi / HEDGEHOG_SPIKES
    angles = [math.atan2(y - CY, x - CX) for x, y in ring]
    for i in range(len(angles)):
        gap = (angles[(i + 1) % len(angles)] - angles[i]) % (2 * math.pi)
        assert abs(gap - step) < 1e-6, (
            f"第 {i} 与第 {(i + 1) % len(angles)} 个顶点间隔 {gap:.3f} rad ≠ {step:.3f}"
        )


def test_hedgehog_ring_has_no_ad_hoc_chord_points():
    """所有顶点半径只允许"尖/谷"两种取值——旧版那两个 `(±0.80r, 0.66r)` 收口点会露成缺口。"""
    allowed = {round(R * HEDGEHOG_TIP, 6), round(R * HEDGEHOG_VALLEY, 6)}
    for x, y in hedgehog_ring(CX, CY, R):
        r = _dist(x, y)
        assert round(r, 6) in allowed, f"出现了非尖/谷的顶点：半径 {r:.2f}（{r / R:.2f}r）"
    assert HEDGEHOG_VALLEY < 1.0, "谷半径必须 <1.0r，否则刺根会露在脸外形成缝"
    # 反向：尖必须**明显**露在脸外（专家复审 #7：只断言谷 <1.0 时，把 tip 改成 0.99
    # 刺就全被脸盖住、刺猬彻底没有鬃毛，原来的三条断言照样全绿）
    assert HEDGEHOG_TIP >= 1.10, f"刺尖只有 {HEDGEHOG_TIP}r，会被脸盖住（应 ≥1.10r）"
    assert HEDGEHOG_TIP - HEDGEHOG_VALLEY >= 0.15, "尖谷差太小，锯齿会退化成圆边"


@pytest.mark.parametrize("kind", ["dino", "hedgehog"])
def test_fixed_mascots_still_fit_the_card(kind: str) -> None:
    """改形状不许把着墨盒推出插画区（会被缩略图裁到）。"""
    from backend.domain.reading_circle import card_render

    margins = card_render.art_margins(kind)
    tight = {k: round(v, 1) for k, v in margins.items() if v < card_render.THUMB_PAD}
    assert not tight, f"{kind} 修形状后贴边：{tight}（THUMB_PAD={card_render.THUMB_PAD}）"


def test_dino_base_radius_constant_is_inside_head():
    """常量本身也要守：基边半径 >1.0r 就等于允许刺根跑到脸外。"""
    assert 0 < DINO_BASE_R <= 1.0
    assert art.KIND_BASE["dino"] and art.KIND_BASE["hedgehog"]  # 12 动物目录仍在
