# tests/unit/test_c3_card_thumb_geometry_20261130.py — 阅读圈生成图「错位」的几何判据（C 批，2026-11-30）
"""问题（甲方 2026-11-29 验收报障）：阅读圈晒成就生成的图「两张错位」。

取证：缩略图直接沿 `ART_BOX` 裁切，而 `ART_BOX` 正是插画区 6px 强调色描边的**中线**——
  · 描边外侧 3px 与四角圆角被切掉，`soft_shadow` 的 12px 外扩也丢了；
  · 缩略图四周紧贴一条"被切平"的细边，放进信息流卡片（自带 2rpx 边框）= 内外两框贴在一起；
  · 管理端列表还按 72×96 显示 750×1180 的卡片 → `cover` 上下各切约 7.5%（标题/落款被切）。

修法：裁切窗口外扩 `THUMB_PAD`（`THUMB_BOX`），规格版本 v4→v5 触发存量重渲。

判据（去修复即红）：
  · 缩略图必须是正方形，尺寸 = `THUMB_BOX`；
  · 强调色描边**四边都要离图边 ≥ THUMB_PAD-2px**（v4 是 0px：描边就贴在图边）；
  · `THUMB_PAD` 必须 ≥ 描边外半宽 + 阴影外扩（改小就切边，判据不允许"靠运气刚好"）；
  · 10 类卡的吉祥物着墨盒都在插画区内且留白 ≥ 12px（防"固定窗口 vs 元素 bbox"再漂移）。
"""

from __future__ import annotations

from functools import cache

import pytest

from backend.domain.reading_circle import art, card_render

# 纯几何/渲染判据（不读库）：跳过 clean_db 重置（第两百一十一批）
pytestmark = pytest.mark.no_db

# 10 类卡的最小可用快照（与 `scripts/gen_fix34_cards.py` 同形状）
CARDS = {
    "milestone": ("里程碑", "10 万", "累计有效阅读词数"),
    "books_count": ("阅读量", "128 本", "累计读完绘本"),
    "level_up": ("升级", "Lv.9", "阅读等级提升"),
    "perfect_quiz": ("测验满分", "5/5", "《Brown Bear》"),
    "streak": ("连续打卡", "30 天", "每天阅读 坚持到底"),
    "finish_book": ("读完一本", "1 本", "《The Very Hungry Caterpillar》"),
    "rank_top": ("榜单第一", "No.1", "本周阅读榜"),
    "rank_up": ("进步之星", "↑12", "本周进步榜"),
    "weekly_report": ("周报", "7 天", "本周累计阅读 210 分钟"),
    "breakthrough": ("突破", "5000 词", "累计阅读词数突破"),
}


def _snapshot(card_type: str) -> dict:
    label, value, sub = CARDS[card_type]
    return {
        "card_type": card_type,
        "label": label,
        "title": f"{label}达成",
        "value_text": value,
        "value_label": sub,
        "english_name": "Tommy",
        "date": "2026-11-30",
    }


def _is_near(pixel, target, tol: int = 60) -> bool:
    return all(abs(a - b) <= tol for a, b in zip(pixel[:3], target[:3], strict=True))


@cache
def _render(card_type: str):
    """同类型只渲一次（单张卡渲染约 3s，参数化用例共用结果）。"""
    return card_render.card_images(_snapshot(card_type))


def test_thumb_is_padded_square_crop() -> None:
    """缩略图 = 插画区 + 留白的正方形裁切（不是贴边走线）。"""
    full, thumb = _render("milestone")
    x0, y0, x1, y1 = card_render.THUMB_BOX
    assert thumb.size == (x1 - x0, y1 - y0) == (650, 650)
    assert full.size == (card_render.CARD_W, card_render.CARD_H)
    # 裁切窗口必须真的包住插画区（四边各外扩 THUMB_PAD）
    ax0, ay0, ax1, ay1 = card_render.ART_BOX
    assert (ax0 - x0, ay0 - y0, x1 - ax1, y1 - ay1) == (
        card_render.THUMB_PAD,
        card_render.THUMB_PAD,
        card_render.THUMB_PAD,
        card_render.THUMB_PAD,
    )


def test_pad_covers_stroke_and_shadow() -> None:
    """留白必须盖住"描边外半宽 + 阴影外扩"——改小常量就切边，靠运气不算。"""
    need = card_render.ART_STROKE_W / 2 + card_render.ART_SHADOW_BLUR
    assert card_render.THUMB_PAD > need, (
        f"THUMB_PAD={card_render.THUMB_PAD} 不足以盖住描边+阴影（需要 > {need}）"
    )


@pytest.mark.parametrize("card_type", sorted(CARDS))
def test_frame_is_not_clipped_on_any_side(card_type: str) -> None:
    """10 类卡：强调色描边四边都离图边 ≥ THUMB_PAD-2（v4 这里是 0 = 描边被切平）。"""
    pal = art.PALETTES[card_type]
    accent = tuple(art.hex2rgb(pal["accent"]))
    _, thumb = _render(card_type)
    img = thumb.convert("RGB")
    w, h = img.size
    found = {"left": None, "right": None, "top": None, "bottom": None}
    mid_row = [img.getpixel((x, h // 2)) for x in range(w)]
    mid_col = [img.getpixel((w // 2, y)) for y in range(h)]
    found["left"] = next(x for x, p in enumerate(mid_row) if _is_near(p, accent))
    found["right"] = next(x for x, p in enumerate(reversed(mid_row)) if _is_near(p, accent))
    found["top"] = next(y for y, p in enumerate(mid_col) if _is_near(p, accent))
    found["bottom"] = next(y for y, p in enumerate(reversed(mid_col)) if _is_near(p, accent))
    floor = card_render.THUMB_PAD - 2
    for side, dist in found.items():
        assert dist >= floor, f"{card_type} 的 {side} 边描边离图边只有 {dist}px（应 ≥ {floor}）"
    # 四角必须是卡片底色（有留白），不能是描边
    assert not _is_near(img.getpixel((0, 0)), accent), f"{card_type} 左上角仍是描边（留白失效）"
    assert not _is_near(img.getpixel((w - 1, h - 1)), accent), f"{card_type} 右下角仍是描边"


@pytest.mark.parametrize("kind", sorted(art.KIND_BASE))
def test_mascot_stays_inside_art_box(kind: str) -> None:
    """吉祥物的**真实着墨盒**（含耳/鬃/角/尾）必须在插画区内且留白 ≥ 12px。"""
    margins = card_render.art_margins(kind)
    too_tight = {k: round(v, 1) for k, v in margins.items() if v < 12}
    assert not too_tight, f"{kind} 的吉祥物贴边/越界：{too_tight}（会被缩略图裁到）"
