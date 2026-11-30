# backend/domain/reading_circle/art_avatar.py — 主题套装头像库（第两百批，目录 + 编排）
"""头像库 v2：**主题套装制**（甲方 2026-11-30 定稿）。

甲方原话：「现在的头像我很不满意，相似度太高了，且全是动物，缺少其他类型，不是所有儿童都喜欢动物的」。
旧库（`art.py::ANIMALS`，12 动物 × 2 配色 = 24 枚）的问题不是数量，是**同一张脸换帽子**——
子代理盲评给出像素级证据：狐狸的「鼻+嘴」模板在刺猬身上的不匹配率 3/896 = 0.3%；
「双眼+高光月牙」模板在小鹿/刺猬/小兔上仅平移 1–3px。

四条硬口径（甲方选择题全选）：
1. **剪影优先**——方（饼干/蛋糕）、长（火箭）、尖角（星星/杉树）、锥形（冰淇淋）、长条（棒棒糖）；
2. **物体类不画脸**——自然/甜点/交通组只靠轮廓、糖霜、高光、小配件；
3. **每枚专属主色**（`ITEMS` 里一色一枚，判据锁"两两不同"）；
4. **背景圆环**——币底带主色圆环与高光弧，小尺寸下也能分辨。

**模块划分**（god-file 红线 800 行）：本文件只管目录与编排；画法按套装拆到
`art_avatar_ocean/cosmos/forest/dessert.py`，共用原语在 `art_avatar_base.py`。

**兼容**：旧库 24 个 id 继续有效并随生成器重烤（孩子的头像不会因为升级而换人或 404）。
"""

from __future__ import annotations

import math

from PIL import Image

from .art import INK, SS, Canvas
from .art_avatar_base import _coin, _outline_width, _shade  # noqa: F401
from .art_avatar_cosmos import OBJECTS as COSMOS
from .art_avatar_dessert import OBJECTS as DESSERT
from .art_avatar_forest import OBJECTS as FOREST
from .art_avatar_ocean import OBJECTS as OCEAN

#: 套装顺序 = 选择面板 tab 顺序
AVATAR_SETS: tuple[tuple[str, str], ...] = (
    ("ocean", "海洋"),
    ("cosmos", "宇宙"),
    ("forest", "森林"),
    ("dessert", "甜点"),
)

#: 32 枚：id → (套装, 显示名, 主色, 是否画画脸)
ITEMS: dict[str, tuple[str, str, str, bool]] = {
    # ---- 海洋（动物有极简脸：只画眼睛+微笑，不画腮红，和森林区分）----
    "ocean_turtle": ("ocean", "海龟", "#63B98A", False),
    "ocean_whale": ("ocean", "鲸鱼", "#4E8FC7", True),
    "ocean_octopus": ("ocean", "章鱼", "#C98EDB", True),
    "ocean_fish": ("ocean", "小丑鱼", "#F08A5D", True),
    "ocean_starfish": ("ocean", "海星", "#F2A65A", False),
    "ocean_shell": ("ocean", "贝壳", "#F6C7D8", False),
    "ocean_jellyfish": ("ocean", "水母", "#A9A0E8", True),
    "ocean_seahorse": ("ocean", "海马", "#68C3A3", True),
    # ---- 宇宙（全不画脸：天体与飞行器）----
    "cosmos_moon": ("cosmos", "月亮", "#F5CE6B", False),
    "cosmos_sun": ("cosmos", "太阳", "#F5A33B", False),
    "cosmos_planet": ("cosmos", "行星", "#8E7BE8", False),
    "cosmos_meteor": ("cosmos", "流星雨", "#8FA9DE", False),
    "cosmos_rocket": ("cosmos", "火箭", "#F2685C", False),
    "cosmos_ufo": ("cosmos", "飞碟", "#6FA8D9", False),
    "cosmos_star": ("cosmos", "星星", "#FFC94D", False),
    "cosmos_astronaut": ("cosmos", "宇航员", "#D8DEE4", False),
    # ---- 森林（动物走 art_mascot 那套大眼腮红脸；景物不画脸）----
    "forest_fox": ("forest", "小狐狸", "#EE9A55", True),
    "forest_deer": ("forest", "小鹿", "#C9A063", True),
    "forest_bunny": ("forest", "小兔", "#F2D9E4", True),
    "forest_owl": ("forest", "猫头鹰", "#B08A64", False),
    "forest_squirrel": ("forest", "小松鼠", "#C98A52", True),
    "forest_mushroom": ("forest", "蘑菇", "#E4705F", False),
    "forest_pine": ("forest", "杉树", "#4E9A6B", False),
    "forest_acorn": ("forest", "橡果", "#B07A46", False),
    # ---- 甜点（全不画脸：食物类唯一识别靠形状与糖霜）----
    "dessert_pudding": ("dessert", "布丁", "#F5C25E", False),
    "dessert_cake": ("dessert", "草莓蛋糕", "#F2789F", False),
    "dessert_donut": ("dessert", "甜甜圈", "#F49BC1", False),
    "dessert_icecream": ("dessert", "冰淇淋", "#8FD3C7", False),
    "dessert_lollipop": ("dessert", "棒棒糖", "#E4635C", False),
    "dessert_macaron": ("dessert", "马卡龙", "#C6A3E0", False),
    "dessert_cookie": ("dessert", "饼干", "#D9A96F", False),
    "dessert_cocoa": ("dessert", "热可可", "#8A5A44", False),
}

#: 旧库 id（继续可渲染，不进面板）——孩子的头像不因升级换人
AVATAR_LEGACY_IDS: tuple[str, ...] = ()  # 由 art.AVATAR_IDS 注入（见 catalog()）

#: 套装内顺序（面板按此排列）
SET_ORDER: dict[str, tuple[str, ...]] = {
    set_id: tuple(i for i, v in ITEMS.items() if v[0] == set_id) for set_id, _ in AVATAR_SETS
}

_INK = INK


AVATAR_LEGACY_IDS: tuple[str, ...] = ()  # 由 art.AVATAR_IDS 注入（见兼容口径）


_OBJECTS: dict[str, object] = {**OCEAN, **COSMOS, **FOREST, **DESSERT}
#: 森林组只有 3 只走 art_mascot 娃娃脸（甲方裁定：3 动物 + 5 物件，物件不画脸）
#: → (mascot kind, 眼型倍率, 是否腮红)
FOREST_FACES: dict[str, tuple[str, float, bool]] = {
    "forest_fox": ("fox", 0.92, True),
    "forest_bunny": ("bunny", 1.02, True),
}


#: 形象统一视觉跨度（占画布边长）。盲评实测旧版动物 73–89%、物件 37–61%，
#: 并排会严重失衡；统一到 72% 后两类的读图体量一致，且**保证不出币**（0.72 < 2×0.46×0.92）。
FIGURE_SPAN = 0.72


def render_figure(avatar_id: str, size: int = 256) -> Image.Image:
    """只画**形象层**（透明底、未贴币、未加纸纹）——给判据量体量/居中/越界用。

    为什么要单独暴露：`draw_avatar` 的成品里币底 + 纸纹都会贡献不透明像素，
    直接对成品测"形象有多大/有没有出币"会测到纸纹（子代理复审实测：alpha 1–6 的噪点
    铺满整幅，包围盒恒等于整图，断言变成恒真）。
    """
    from .art import KIND_BASE

    if avatar_id not in ITEMS:
        raise KeyError(f"未知头像 id：{avatar_id}（见 art_avatar.ITEMS）")
    _, _, color, _ = ITEMS[avatar_id]
    fig_cv = Canvas(size, size, {"top": "#FFFFFF", "bot": "#FFFFFF"}, transparent=True)
    cx = cy = size * 0.5
    r = size * 0.30
    if avatar_id in FOREST_FACES:
        from .art_mascot import mascot as art_mascot

        kind, eye_scale, blush_on = FOREST_FACES[avatar_id]
        base = KIND_BASE[kind]
        art_mascot(
            fig_cv,
            cx,
            cy + size * 0.015,
            r,
            kind=kind,
            fur=_shade(base["fur"], 0.10),
            ear=base["ear"],
            blush=base["blush"],
            eye_scale=eye_scale,
            blush_on=blush_on,
        )
    else:
        _OBJECTS[avatar_id](fig_cv, cx, cy, r, color)
    bbox = fig_cv.img.split()[-1].getbbox()
    if bbox is None:
        raise ValueError(f"{avatar_id} 没有画出任何像素")
    return fig_cv.img.crop(bbox)


def scale_figure(fig: Image.Image, size: int) -> Image.Image:
    """把形象层缩放到**统一视觉跨度**并保证不出币（纯函数，判据直接测它）。

    两段：① 等比缩放到 `FIGURE_SPAN`（体量一致）；② 真实最远半径复核，
    超 `0.46*0.94` 币半径就再等比回缩（狐狸耳朵、布丁/蛋糕的角会戳出币外）。
    """
    span = max(fig.width, fig.height)
    scale = (size * FIGURE_SPAN * SS) / span
    out = fig.resize(
        (max(1, round(fig.width * scale)), max(1, round(fig.height * scale))), Image.LANCZOS
    )
    limit = size * 0.46 * 0.94 * SS
    far, px = 0.0, out.split()[-1].load()
    fcx, fcy = out.width / 2, out.height / 2
    for y in range(out.height):
        for x in range(out.width):
            if px[x, y] > 8:
                d = math.hypot(x - fcx, y - fcy)
                if d > far:
                    far = d
    if far > limit:
        k = limit / far
        out = out.resize(
            (max(1, round(out.width * k)), max(1, round(out.height * k))), Image.LANCZOS
        )
    return out


def draw_avatar(avatar_id: str, size: int = 256) -> Image.Image:
    """按 id 出 size×size RGBA 头像（币底 + 统一体量的形象 + 纸纹）。"""

    if avatar_id not in ITEMS:
        raise KeyError(f"未知头像 id：{avatar_id}（见 art_avatar.ITEMS）")
    _, _, color, _ = ITEMS[avatar_id]

    # 1) 形象层 → 统一体量 + 不出币（见 scale_figure）
    fig = scale_figure(render_figure(avatar_id, size), size)

    # 2) 币底 + 贴形象（居中）
    cx = cy = size * 0.5
    cv = Canvas(size, size, {"top": "#FFFFFF", "bot": "#FFFFFF"}, transparent=True)
    _coin(cv, cx, cy, size * 0.46, color)
    box_w, box_h = cv.img.size
    cv.img.alpha_composite(fig, ((box_w - fig.width) // 2, (box_h - fig.height) // 2))

    # 3) **不加纸纹**（第两百批，专家复审 #P0 后定稿）：头像显示尺寸 32–100px，噪点肉眼不可见，
    #    但噪点让 PNG 几乎压不动（实测 128px 单枚 21KB vs 去噪后 ~4KB），而小程序主包上限 2048KB。
    #    卡片图仍保留纸纹（750×1180 的大图质感需要它）。
    return cv.img.resize((size, size), Image.LANCZOS)
