# tests/unit/test_rank_card_font_20261130.py — 榜单卡「第」字被画成横杠（第一百九十七批）
"""线上实况：阅读圈的**两张榜单卡**（周榜第 1 名 / 第 2 名）大数字位置是一摞横杠。

根因：卡片快照里 `value_text = "第 2 名"`，渲染器按空格切成 `num="第"` + `unit="2 名"`，
而数字位用的是**圆体（拉丁字形子集）**——没有「第」的字形，PIL 用缺字块（一摞横杠）画出来。

修法两层：
  ① 渲染器按内容选字体：数字位含 CJK → 中文字体（`value_font_kind`）；
  ② 数据侧榜单卡只放名次（`"2 名"`），「第」交给标题/副标题。
这样**旧快照也不会再出现横杠**，新卡更干净。
"""

from __future__ import annotations

import pytest

from backend.domain.reading_circle import card_render

LEGACY = {
    "card_type": "rank_top",
    "label": "周榜上榜",
    "title": "周榜上榜！",
    "value_text": "第 2 名",  # 线上存量快照的真实形状
    "value_label": "11月23日 周榜 · 480 词",
    "english_name": "小朋友003",
    "date": "2026-11-30",
}


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("第", "cjk"),
        ("第 2", "cjk"),
        ("2", "round"),
        ("480", "round"),
        ("No.1", "round"),
        ("↑", "round"),
        ("Lv.9", "round"),
        ("5/5", "round"),
        ("+120", "round"),
        ("", "round"),
    ],
)
def test_value_font_kind(text: str, kind: str):
    """数字位字体选择：含中文一律走中文字体（圆体没有 CJK 字形）。"""
    assert card_render.value_font_kind(text) == kind


def test_legacy_rank_snapshot_renders_without_tofu():
    """存量快照（"第 2 名"）仍能正常出图：不抛异常、尺寸符合规格。

    横杠是"缺字形"的视觉症状，像素级断言不可靠；这里锁住的是**换字体后渲染链路正常**，
    视觉结论以 `docs/04` 手工验收（S489）与 `scripts/rebuild_circle_images.py` 重建后的样图为准。
    """
    full, thumb = card_render.card_images(LEGACY)
    assert full.size == (card_render.CARD_W, card_render.CARD_H)
    assert thumb.size == (650, 650)


def test_new_rank_value_has_no_ordinal_prefix():
    """数据侧：榜单卡大数字只放名次（「第」在标题/副标题里），避免再落到"中文进数字位"。"""
    data = dict(LEGACY, value_text="2 名")
    assert card_render.value_font_kind(data["value_text"].partition(" ")[0]) == "round"
    full, _ = card_render.card_images(data)
    assert full.size == (card_render.CARD_W, card_render.CARD_H)
