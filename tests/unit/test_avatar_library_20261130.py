# tests/unit/test_avatar_library_20261130.py — 头像库 v2（主题套装）判据（第两百批）
"""甲方 2026-11-30：「现在的头像我很不满意，相似度太高了，且全是动物，缺少其他类型」。

旧库 = 12 动物 × 2 配色 = 24 枚，问题不在数量：12 只共用同半径眼睛+同款腮红+同款微笑，
远看是一张脸戴不同耳朵；两套配色只是同图色相微调。本批改**主题套装制**（4 组 × 8 枚 = 32），
并按甲方选择题落地四条硬口径：剪影优先 / 物体类不画脸 / 每枚专属主色 / 加背景圆环。

判据只锁**可机械验证的部分**（判定"好不好看"仍靠人工与盲评）：
① 目录结构：4 套 × 8 枚、id 前缀与所属套装一致、组内名称不重复；
② **主色唯一**：32 枚主色两两不同（这条直接对应"别再靠两套配色糊"）；
③ 渲染确定性：同 id 两次渲染字节一致（内容寻址与缓存复用的前提，见 §一百五十五）；
④ 几何：形象**不出币**（不透明度包围盒落在币内）、也不"空图"（包围盒够大）；
⑤ 旧库兼容：24 个旧 id 仍被后端白名单接受，垃圾值仍被拒。
"""

from __future__ import annotations

import io
import math

import pytest
from PIL import Image

from backend.domain.identity.service import ParentService
from backend.domain.reading_circle import art
from backend.domain.reading_circle.art_avatar import (
    AVATAR_SETS,
    ITEMS,
    SET_ORDER,
    draw_avatar,
)

SIZE = 256
COIN_R = SIZE * 0.46
NEW_IDS = list(ITEMS)


def _alpha_bbox(img):
    return img.split()[-1].getbbox()


def test_catalog_shape_is_four_sets_of_eight():
    assert len(AVATAR_SETS) == 4
    assert len(ITEMS) == 32
    for set_id, _label in AVATAR_SETS:
        assert len(SET_ORDER[set_id]) == 8, set_id
        for aid in SET_ORDER[set_id]:
            assert aid.startswith(f"{set_id}_"), f"{aid} 的 id 前缀与套装不符"
            assert ITEMS[aid][0] == set_id


def test_labels_unique_and_non_empty():
    labels = [v[1] for v in ITEMS.values()]
    assert len(set(labels)) == len(labels), "组内/跨组名称重复会让面板分不清"
    assert all(lbl.strip() for lbl in labels)


def test_every_item_has_its_own_main_color():
    """甲方定的「每枚专属主色」：32 枚主色必须两两不同（旧库只有 2 种染色）。"""
    colors = [v[2] for v in ITEMS.values()]
    dup = {c for c in colors if colors.count(c) > 1}
    assert not dup, f"主色重复：{sorted(dup)}"


def test_both_groups_have_objects_and_forest_keeps_animals():
    """结构口径：宇宙/甜点全物体（无脸），海洋/森林有动物也有景物。"""

    def kinds(set_id: str) -> list[bool]:
        return [ITEMS[a][3] for a in SET_ORDER[set_id]]

    assert not any(kinds("cosmos")), "宇宙组应全为物体（不画脸）"
    assert not any(kinds("dessert")), "甜点组应全为物体（不画脸）"
    assert any(kinds("forest")) and not all(kinds("forest")), "森林组应动植物混合"
    assert any(kinds("ocean"))


@pytest.mark.parametrize("avatar_id", NEW_IDS)
def test_avatar_is_deterministic(avatar_id: str):
    """同 id 两次渲染必须字节一致——否则又回到"每次重渲都换名"的老坑。"""
    a, b = draw_avatar(avatar_id, SIZE), draw_avatar(avatar_id, SIZE)
    assert a.tobytes() == b.tobytes(), f"{avatar_id} 渲染不可复现"


@pytest.mark.parametrize("avatar_id", NEW_IDS)
def test_avatar_stays_inside_the_coin(avatar_id: str):
    """形象（含配件）不得越出币底圆，也不能小到看不清。"""
    img = draw_avatar(avatar_id, SIZE)
    bbox = _alpha_bbox(img)
    assert bbox is not None, f"{avatar_id} 渲染空白"
    # 币圈本身画到 COIN_R：把 alpha 缩到 64×64 后扫最远不透明像素（全分辨率逐像素太慢，
    # 64×64 的量化误差 ≤ 4px，足够判"有没有戳出币外"）
    small = img.split()[-1].resize((64, 64), Image.BILINEAR)
    px = small.load()
    scale = SIZE / 64
    far = 0.0
    for y in range(64):
        for x in range(64):
            if px[x, y] > 8:
                far = max(
                    far, math.hypot((x + 0.5) * scale - SIZE / 2, (y + 0.5) * scale - SIZE / 2)
                )
    assert far <= COIN_R + 8, f"{avatar_id} 有元素落在币外（最远 {far:.1f} > {COIN_R + 8:.1f}）"
    x0, y0, x1, y1 = bbox
    assert (x1 - x0) >= SIZE * 0.6 and (y1 - y0) >= SIZE * 0.6, (
        f"{avatar_id} 形象太小（包围盒 {x1 - x0}×{y1 - y0}）"
    )


@pytest.mark.parametrize("avatar_id", NEW_IDS)
def test_coin_ring_renders(avatar_id: str):
    """币底圆环是"小尺寸下的背景信号"：顶部内缘必须能取到非透明像素。"""
    img = draw_avatar(avatar_id, SIZE)
    probe = img.getpixel((SIZE // 2, int(SIZE * 0.06)))
    assert probe[3] > 0, f"{avatar_id} 币底没画出来（顶部像素全透明）"


def test_legacy_ids_still_accepted_by_backend():
    """旧库 24 枚继续合法：孩子的头像不能因为升级而失效。"""
    for legacy in art.AVATAR_IDS:
        assert ParentService.validate_avatar(legacy) == legacy
    for new in NEW_IDS:
        assert ParentService.validate_avatar(new) == new


def test_unknown_avatar_id_rejected():
    from backend.common.exceptions import ValidationError

    for junk in ("ocean_nope", "cat", "", "x" * 70):
        if junk.strip() == "":
            assert ParentService.validate_avatar(junk) is None  # 空 = 清空头像
            continue
        with pytest.raises(ValidationError):
            ParentService.validate_avatar(junk)


def test_png_export_size_sane():
    """三端 PNG 单枚体积要能被小程序包接受（256px + 纸纹实测 48–72KB，阈值 80KB）。"""
    buf = io.BytesIO()
    for avatar_id in NEW_IDS:
        draw_avatar(avatar_id, SIZE).save(buf, "PNG")
        assert buf.tell() < 80 * 1024, f"{avatar_id} PNG 过大：{buf.tell() // 1024}KB"
        buf.seek(0)
        buf.truncate()
