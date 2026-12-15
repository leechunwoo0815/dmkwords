# backend/domain/reading_circle/art.py — WM15 绘本卡哇伊视觉工具包
"""Pillow 程序化绘制的「绘本卡哇伊」原语，供四类资产共用一套视觉语言：
卡片图（R2 双规格）/ 头像 24 枚（R3）/ 勋章 9 枚（C5）/ 名片海报（R5）。

为什么要独立模块：四类资产必须同源同风格，各画各的必然割裂（用户原话
「现在的毫无绘本风」= 几何色块+文字，没有插画语言）。

技术要点：
- **全程 SS 倍超采样后 LANCZOS 降采样**——曲线/圆角/描边平滑（Pillow 无抗锯齿）
- 卡哇伊三信号：柔和渐变背景 + 云朵/星星/彩虹贴纸 + 大眼高光+腮红的吉祥物
- 字体（**实测选定，勿随意替换**）：
  - 中文 = Hiragino Sans GB **W6**（ttc index 2）——实测 62 个待用汉字 0 缺字；
    丸ゴ W4 圆体看着更可爱但缺 20 字（计/阅/读/测/验/词/馆/级/历…）是日文字体，已排除
  - 数字/字母 = .SF NS Rounded——圆体数字，卡哇伊关键
- 贴纸描边：draw.text(stroke_width/stroke_fill) 白描边+彩字 = 绘本标题感
"""

from __future__ import annotations

import logging
import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

_log = logging.getLogger(__name__)

SS = 3  # 超采样倍数

_FONT_CN = [
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
]
_FONT_ROUND = [
    "/System/Library/Fonts/SFNSRounded.ttf",
    "/System/Library/Fonts/SFCompactRounded.ttf",
]

# 10 类卡 / 头像底 / 勋章 共用的马卡龙色盘（soft pastel，幼儿绘本基调）
PALETTES: dict[str, dict] = {
    "milestone": {"top": "#FFF6D8", "bot": "#FFE0C7", "accent": "#FF8FA3", "deep": "#D9536F"},
    "books_count": {"top": "#E8FBEF", "bot": "#CDEFE0", "accent": "#4FB98A", "deep": "#2E8A63"},
    "level_up": {"top": "#E9F3FF", "bot": "#D8E4FF", "accent": "#6C9BF0", "deep": "#3F6BC7"},
    "perfect_quiz": {"top": "#FFF0F6", "bot": "#FFD9E8", "accent": "#F2789F", "deep": "#C9506F"},
    "streak": {"top": "#E6FBF8", "bot": "#CBF0EC", "accent": "#3FBFB0", "deep": "#2A8C82"},
    "finish_book": {"top": "#FFF1E6", "bot": "#FFDCC2", "accent": "#F2935B", "deep": "#C4693A"},
    "rank_top": {"top": "#FFF9DC", "bot": "#FFE9AE", "accent": "#E8A93B", "deep": "#B57C1E"},
    "rank_up": {"top": "#EAFBF0", "bot": "#D2F2E2", "accent": "#4FBF8B", "deep": "#2F8A5F"},
    "weekly_report": {"top": "#F3EEFF", "bot": "#E4DBFF", "accent": "#8E7BE8", "deep": "#6450C4"},
    "breakthrough": {"top": "#FFF0F0", "bot": "#FFDCDC", "accent": "#F2765E", "deep": "#C24E3C"},
}

INK = "#5B4636"  # 主描边/正文（暖褐，比纯黑柔和）
PAPER = "#FFFDF8"

# ---------------- WM15 资产目录（**后端常量 = 唯一事实源**） ----------------
# 三端资源目录（backend/assets、miniapp/icons、admin-web/public）的文件名集合
# 必须与本常量严格相等——test_wm15_assets 逐目录对拍（D4：消费点清单机械化）

#: 12 动物 × 2 配色 = 24 枚头像（Child.avatar 存 avatar_id，如 "cat_sun"）
ANIMALS = (
    "cat",
    "dog",
    "panda",
    "fox",
    "bunny",
    "lion",
    "bear",
    "penguin",
    "owl",
    "deer",
    "hedgehog",
    "dino",
)
#: scheme → (显示名, 染色基准, 圆币底色)
SCHEMES: dict[str, tuple[str, str, str]] = {
    "sun": ("暖阳", "#FFD9A8", "#FFF0DC"),
    "mint": ("薄荷", "#A8DECB", "#E4F6EF"),
}
AVATAR_IDS: tuple[str, ...] = tuple(f"{a}_{s}" for a in ANIMALS for s in SCHEMES)
#: 第两百批：新库 id → 可用的动物 kind（海报/报告的吉祥物用）。
#: 只登记新库里确实有对应动物的；件类（火箭/蘑菇/饼干…）不登记，由调用方兜底。
AVATAR_MASCOT_KIND: dict[str, str] = {
    "forest_fox": "fox",
    "forest_deer": "deer",
    "forest_bunny": "bunny",
    "forest_owl": "owl",
    "forest_squirrel": "bear",  # 松鼠无专属 kind，借熊的圆耳（好过没头）
}
BADGE_IDS: tuple[str, ...] = (
    "milestone_m1",
    "milestone_m2",
    "milestone_m3",
    "milestone_m4",
    "milestone_m5",
    "milestone_m6",
    "level_template",
    "streak_7",
    "streak_30",
)
#: 各动物的基础配色（生成器按配色方案做染色）
KIND_BASE: dict[str, dict[str, str]] = {
    "cat": {"fur": "#FFC98F", "ear": "#FFB472", "blush": "#FF9CB4"},
    "dog": {"fur": "#F6D9B0", "ear": "#D9A96F", "blush": "#FF9CB4"},
    "panda": {"fur": "#FFFFFF", "ear": "#3B3B3B", "blush": "#FF9CB4"},
    "fox": {"fur": "#EE9A55", "ear": "#D97B36", "blush": "#FF9CB4"},
    "bunny": {"fur": "#FFFFFF", "ear": "#FFE3EC", "blush": "#FF9CB4"},
    "lion": {"fur": "#F7C86A", "ear": "#D98F3A", "blush": "#FF9CB4"},
    "bear": {"fur": "#C89A6B", "ear": "#A87748", "blush": "#FF9CB4"},
    "penguin": {"fur": "#41505F", "ear": "#41505F", "blush": "#FF9CB4"},
    "owl": {"fur": "#C9A98A", "ear": "#A8865F", "blush": "#FF9CB4"},
    "deer": {"fur": "#E0B98A", "ear": "#C79A63", "blush": "#FF9CB4"},
    "hedgehog": {"fur": "#E8C9A0", "ear": "#A67C52", "blush": "#FF9CB4"},
    "dino": {"fur": "#9BD9A8", "ear": "#6FBF82", "blush": "#FF9CB4"},
}

_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def hex2rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in range(0, 6, 2))  # type: ignore[return-value]


def font_cn(size: int) -> ImageFont.FreeTypeFont:
    """中文粗体（Hiragino Sans GB W6）。"""
    key = ("cn", size)
    if key not in _font_cache:
        f = None
        for path in _FONT_CN:
            # macOS Hiragino 用 index 2 = W6；Linux WQY 的 index 2 也可用，
            # 但部分 TTC 只有 1-2 个 face——每个候选再兜底 index 0。
            for index in (2, 0):
                try:
                    f = ImageFont.truetype(path, size, index=index)
                    break
                except OSError:
                    continue
            if f is not None:
                break
        if f is None:
            # B8（第九轮审查 P3 族）：候选字体全失败会**静默**降级到 PIL 默认字体（海报字形退化）
            _log.warning("CN 字体全部加载失败，回退默认字体（海报字形会退化）")
        _font_cache[key] = f or ImageFont.load_default(size)
    return _font_cache[key]


def font_round(size: int) -> ImageFont.FreeTypeFont:
    """数字/字母圆体（.SF NS Rounded）。"""
    key = ("round", size)
    if key not in _font_cache:
        f = None
        for path in _FONT_ROUND:
            try:
                f = ImageFont.truetype(path, size)
                break
            except OSError:
                continue
        _font_cache[key] = f or font_cn(size)
    return _font_cache[key]


# ---------------- 画布 ----------------


class Canvas:
    """超采样画布：内部按 SS 倍尺寸绘制，finish() 时 LANCZOS 降采样输出。

    所有坐标都用**最终尺寸**语义（调用方写 W×H 的坐标，内部自动乘 SS）。
    """

    def __init__(self, w: int, h: int, pal: dict, *, transparent: bool = False):
        self.w, self.h = w, h
        self.pal = pal
        self.img = (
            Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
            if transparent
            else vertical_gradient((w * SS, h * SS), pal["top"], pal["bot"]).convert("RGBA")
        )
        self.d = ImageDraw.Draw(self.img, "RGBA")

    def p(self, *pts: float) -> tuple:
        """最终坐标 → 内部超采样坐标（点）。"""
        return tuple(v * SS for v in pts)

    def box(self, x0: float, y0: float, x1: float, y1: float) -> tuple:
        return (x0 * SS, y0 * SS, x1 * SS, y1 * SS)

    def finish(self, path: str, *, quality: int | None = None) -> str:
        """降采样落盘。`quality=None` 出 PNG（需要 alpha 的资产：头像/勋章/图标）；
        给定质量出 **JPEG**（不透明大图：卡片/报告/海报）。

        [Why] 2026-09-17：插画带 `paper_grain` 噪点，PNG 对噪点几乎压不动——卡片 750×1180
        实测 769KB，同图 JPEG q85 仅 67KB（8.8%）。海报早在 fix34-R2 就改过 JPEG，卡片与
        报告是漏网的同类；现统一由本方法收口，禁止调用方自己 `img.save`（避免长出第三套画法）。
        """
        out = self.img.resize((self.w, self.h), Image.LANCZOS)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if quality is None:
            out.save(path, "PNG")
        else:
            out.convert("RGB").save(path, "JPEG", quality=quality, optimize=True, progressive=True)
        return path


def vertical_gradient(size: tuple[int, int], top: str, bottom: str) -> Image.Image:
    """竖向柔和渐变（1px 宽画好再拉伸，比逐行画快且平滑）。"""
    w, h = size
    c0, c1 = hex2rgb(top), hex2rgb(bottom)
    strip = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        strip.putpixel((0, y), tuple(int(c0[i] + (c1[i] - c0[i]) * t) for i in range(3)))
    return strip.resize((w, h), Image.BILINEAR)


# ---------------- 装饰原语 ----------------


def glow(cv: Canvas, cx: float, cy: float, radius: float, color: str, max_alpha: int = 120) -> None:
    """径向柔光（太阳/圣光感）。"""
    r = radius * SS
    cx, cy = cx * SS, cy * SS
    mask = Image.new("L", cv.img.size, 0)
    md = ImageDraw.Draw(mask)
    steps = 28
    for i in range(steps + 1):
        rr = r * (1 - i / steps)
        a = int(max_alpha * (i / steps) ** 1.7)
        md.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=a)
    cv.img.paste(Image.new("RGB", cv.img.size, hex2rgb(color)), (0, 0), mask)


def cloud(
    cv: Canvas,
    cx: float,
    cy: float,
    w: float,
    fill: str = "#FFFFFF",
    alpha: int = 210,
    jitter: float = 0.08,
) -> None:
    """云朵：几个交叠圆 + 底部圆角矩形。

    jitter：按坐标派生的确定性抖动（0=完全对称的数学圆形）——轻微不对称才像手绘，
    纯几何圆会被读作"扁平矢量 UI"而非绘本。
    """
    d, rgb = cv.d, hex2rgb(fill) + (alpha,)
    h = w * 0.55
    seed = int((cx * 7.3 + cy * 3.1) % 97)
    lobes = ((-0.30, 0.05, 0.34), (0.0, -0.10, 0.44), (0.30, 0.06, 0.32))
    for i, (dx, dy, k) in enumerate(lobes):
        j = 1 + jitter * (((seed + i * 37) % 11) / 10 - 0.5)
        rr = w * k * j
        d.ellipse(
            cv.box(cx + w * dx * j - rr, cy + h * dy - rr, cx + w * dx * j + rr, cy + h * dy + rr),
            fill=rgb,
        )
    d.rounded_rectangle(
        cv.box(cx - w * 0.52, cy + h * 0.02, cx + w * 0.52, cy + h * 0.40),
        radius=h * 0.2 * SS,
        fill=rgb,
    )


# 纸纹噪点的固定种子（**不许改**：改了全部卡片图的内容指纹都会变，等于全量重渲）
_GRAIN_SEED = 20260917
_GRAIN_TILE_PX = 256
_grain_tile: Image.Image | None = None
_grain_masks: dict[tuple[int, int, int], tuple[Image.Image, Image.Image]] = {}


def _grain_tile_image() -> Image.Image:
    """固定种子的噪点瓦片（L 模，均值 128、σ≈32）。进程内只生成一次。"""
    global _grain_tile
    if _grain_tile is None:
        rnd = random.Random(_GRAIN_SEED)
        px = [
            max(0, min(255, int(round(rnd.gauss(128, 32)))))
            for _ in range(_GRAIN_TILE_PX * _GRAIN_TILE_PX)
        ]
        _grain_tile = Image.new("L", (_GRAIN_TILE_PX, _GRAIN_TILE_PX))
        _grain_tile.putdata(px)
    return _grain_tile


def _grain_noise(size: tuple[int, int]) -> Image.Image:
    """按瓦片平铺出整幅噪点（确定性：同 size 永远同一张）。"""
    tw = _GRAIN_TILE_PX
    noise = Image.new("L", size)
    tile = _grain_tile_image()
    for y in range(0, size[1], tw):
        for x in range(0, size[0], tw):
            noise.paste(tile, (x, y))
    return noise.crop((0, 0, size[0], size[1]))


def paper_grain(cv: Canvas, alpha: int = 15) -> None:
    """纸纹颗粒（绘本"印在纸上"的质感）——最后一步叠加，罩住所有元素。

    **必须确定性**（2026-11-30，第一百九十九批）：原来用 `Image.effect_noise`，它在
    Pillow 12 里走一条进程级随机流，同一份 `card_data` 每次渲染得到不同字节 →
    ① 内容寻址文件名（`sha256(字节)[:12]`）失去意义，`rebuild_circle_images.py`
    按"路径是否相同"判断永远判「无变化」（线上两张榜单卡因此一直没被重建）；
    ② 每次重渲都多落一张文件。改用固定种子瓦片后，同数据 ⇒ 同字节 ⇒ 同名。
    """
    size = cv.img.size
    key = (size[0], size[1], alpha)
    masks = _grain_masks.get(key)
    if masks is None:
        noise = _grain_noise(size)
        masks = (
            noise.point(lambda v: max(0, int((v - 128) / 127 * alpha))),
            noise.point(lambda v: max(0, int((128 - v) / 127 * alpha))),
        )
        if len(_grain_masks) > 8:  # 尺寸种类有限，满了先清空，避免长驻增长
            _grain_masks.clear()
        _grain_masks[key] = masks
    light, dark = masks
    cv.img.paste(Image.new("RGB", size, (255, 255, 255)), (0, 0), light)
    cv.img.paste(Image.new("RGB", size, (74, 56, 42)), (0, 0), dark)


def star(
    cv: Canvas,
    cx: float,
    cy: float,
    r: float,
    fill: str,
    *,
    outline: str | None = None,
    width: float = 0.0,
    rotate: float = 0.0,
) -> None:
    """胖五角星（圆润感：内径偏大）。"""
    pts = []
    for k in range(10):
        rad = r if k % 2 == 0 else r * 0.52
        a = k * math.pi / 5 - math.pi / 2 + rotate
        pts.append(cv.p(cx + rad * math.cos(a), cy + rad * math.sin(a)))
    cv.d.polygon(
        pts,
        fill=hex2rgb(fill) + (255,),
        outline=hex2rgb(outline) + (255,) if outline else None,
        width=int(width * SS) if outline else 0,
    )


def sparkle(
    cv: Canvas, cx: float, cy: float, r: float, color: str = "#FFFFFF", alpha: int = 230
) -> None:
    """四角闪光（小十字星）。"""
    d = cv.d
    rgb = hex2rgb(color) + (alpha,)
    d.polygon(
        [
            cv.p(cx, cy - r),
            cv.p(cx + r * 0.26, cy - r * 0.26),
            cv.p(cx + r, cy),
            cv.p(cx + r * 0.26, cy + r * 0.26),
            cv.p(cx, cy + r),
            cv.p(cx - r * 0.26, cy + r * 0.26),
            cv.p(cx - r, cy),
            cv.p(cx - r * 0.26, cy - r * 0.26),
        ],
        fill=rgb,
    )


def rainbow(
    cv: Canvas, cx: float, cy: float, r: float, width: float = 9.0, alpha: int = 200
) -> None:
    """彩虹弧（半圆，3 道）。"""
    colors = ["#FF9BB3", "#FFD166", "#7ED0C1"]
    for i, c in enumerate(colors):
        rr = r - i * width * 1.5
        cv.d.arc(
            cv.box(cx - rr, cy - rr, cx + rr, cy + rr),
            start=180,
            end=360,
            fill=hex2rgb(c) + (alpha,),
            width=int(width * SS),
        )


def dotted_arc(
    cv: Canvas, cx: float, cy: float, r: float, color: str = "#FFFFFF", alpha: int = 150, n: int = 9
) -> None:
    """珠点弧（装饰）。"""
    for k in range(n):
        a = math.pi * (0.15 + 0.7 * k / (n - 1))
        x, y = cx + r * math.cos(a), cy + r * math.sin(a)
        rr = r * 0.035
        cv.d.ellipse(cv.box(x - rr, y - rr, x + rr, y + rr), fill=hex2rgb(color) + (alpha,))


# ---------------- 吉祥物 ----------------


def bezier3(p0: tuple, p1: tuple, p2: tuple, p3: tuple, n: int = 14) -> list[tuple]:
    """三次贝塞尔采样（有机曲线的标准做法）。"""
    out = []
    for k in range(n + 1):
        t = k / n
        u = 1 - t
        x = u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0]
        y = u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]
        out.append((x, y))
    return out


def flame_outline(cx: float, cy: float, w: float, h: float, n: int = 14) -> list[tuple]:
    """火焰轮廓：**三簇火苗**（中高、右中、左中 + 两处凹谷），圆底。

    首版用极坐标扰动生成的是"水滴/团块"（judge 实锤不读作火），改为显式
    三尖 + 凹谷的手绘路径——这是"一眼认出火焰"的关键。
    """
    bottom = (cx, cy + h)
    top = (cx, cy - h)
    right_tip = (cx + w * 0.70, cy - h * 0.40)
    left_tip = (cx - w * 0.70, cy - h * 0.40)
    r_valley = (cx + w * 0.30, cy - h * 0.46)
    l_valley = (cx - w * 0.30, cy - h * 0.46)
    pts: list[tuple] = []
    pts += bezier3(
        bottom, (cx + w * 1.00, cy + h * 0.42), (cx + w * 0.98, cy - h * 0.02), right_tip, n
    )
    pts += bezier3(
        right_tip, (cx + w * 0.62, cy - h * 0.34), (cx + w * 0.44, cy - h * 0.40), r_valley, n
    )
    pts += bezier3(r_valley, (cx + w * 0.26, cy - h * 0.72), (cx + w * 0.10, cy - h * 0.86), top, n)
    pts += bezier3(top, (cx - w * 0.10, cy - h * 0.86), (cx - w * 0.26, cy - h * 0.72), l_valley, n)
    pts += bezier3(
        l_valley, (cx - w * 0.44, cy - h * 0.40), (cx - w * 0.62, cy - h * 0.34), left_tip, n
    )
    pts += bezier3(
        left_tip, (cx - w * 0.98, cy - h * 0.02), (cx - w * 1.00, cy + h * 0.42), bottom, n
    )
    return pts


def sticker_text(
    cv: Canvas,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: str,
    *,
    anchor: str = "mm",
    stroke: str = "#FFFFFF",
    stroke_w: float = 0.0,
    alpha: int = 255,
) -> None:
    """贴纸字（白描边 + 彩字 = 绘本标题感）；anchor 用 Pillow 标准锚点。

    **字号必须随 SS 放大**：画布是 SS 倍超采样、坐标已乘 SS，若字号不放大，
    文字实际只有预期的 1/SS（首版"字太小不可读"的真根因）。
    """
    scaled = font.font_variant(size=max(1, int(getattr(font, "size", 0) or 0) * SS))
    cv.d.text(
        cv.p(*xy),
        text,
        font=scaled,
        fill=hex2rgb(fill) + (alpha,),
        anchor=anchor,
        stroke_width=int(stroke_w * SS) if stroke_w else 0,
        stroke_fill=hex2rgb(stroke) + (alpha,),
    )


def sticker_pair(
    cv: Canvas,
    center: tuple[float, float],
    num: str,
    num_font: ImageFont.FreeTypeFont,
    unit: str,
    unit_font: ImageFont.FreeTypeFont,
    fill: str,
    *,
    gap_ratio: float = 0.07,
    dy_unit: float = 16.0,
    stroke: str = "#FFFFFF",
    stroke_w: float = 0.0,
    alpha: int = 255,
) -> None:
    """数字 + 量词作为**一个词**整体居中（避免「7」与「天」被拆散、间距失控）。"""
    fn = num_font.font_variant(size=int(num_font.size * SS))
    fu = unit_font.font_variant(size=int(unit_font.size * SS))
    nw = cv.d.textlength(num, font=fn)
    uw = cv.d.textlength(unit, font=fu)
    gap = gap_ratio * fn.size
    left = center[0] * SS - (nw + gap + uw) / 2
    kw = dict(
        fill=hex2rgb(fill) + (alpha,),
        stroke_width=int(stroke_w * SS) if stroke_w else 0,
        stroke_fill=hex2rgb(stroke) + (alpha,),
    )
    cv.d.text((left + nw / 2, center[1] * SS), num, font=fn, anchor="mm", **kw)
    cv.d.text((left + nw + gap, center[1] * SS + dy_unit * SS), unit, font=fu, anchor="lm", **kw)


def bubble(
    cv: Canvas,
    box: tuple[float, float, float, float],
    *,
    radius: float = 40,
    fill: str = PAPER,
    outline: str | None = INK,
    width: float = 5,
    alpha: int = 255,
) -> None:
    """圆角气泡容器（白卡+粗描边的贴纸感）；outline=None 表示无描边。"""
    cv.d.rounded_rectangle(
        cv.box(*box),
        radius=radius * SS,
        fill=hex2rgb(fill) + (alpha,),
        outline=hex2rgb(outline) + (alpha,) if outline else None,
        width=int(width * SS) if outline else 0,
    )


def soft_shadow(
    cv: Canvas,
    box: tuple[float, float, float, float],
    *,
    radius: float = 40,
    blur: float = 9,
    alpha: int = 55,
) -> None:
    """柔和投影（贴纸浮起来）。"""
    layer = Image.new("L", cv.img.size, 0)
    ImageDraw.Draw(layer).rounded_rectangle(cv.box(*box), radius=radius * SS, fill=alpha)
    layer = layer.filter(ImageFilter.GaussianBlur(blur * SS))
    cv.img.paste(Image.new("RGB", cv.img.size, hex2rgb(INK)), (0, 0), layer)
