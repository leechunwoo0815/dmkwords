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
import os

import pytest

from backend.domain.identity.service import ParentService
from backend.domain.reading_circle import art
from backend.domain.reading_circle.art import SS
from backend.domain.reading_circle.art_avatar import (
    AVATAR_SETS,
    ITEMS,
    SET_ORDER,
    draw_avatar,
    render_figure,
    scale_figure,
)

# 纯渲染判据（常量 + Pillow，不读库）：跳过 clean_db 重置（第两百一十一批）
pytestmark = pytest.mark.no_db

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
def test_figure_is_normalized_and_inside_the_coin(avatar_id: str):
    """形象层（不是成品）必须：① 缩放到统一跨度 ② 最远半径不出币。

    [Why 测形象层] 成品里币底与纸纹都贡献不透明像素，直接量成品的包围盒/最远半径会
    测到币与噪点（专家复审实测：四个差异极大的 id 包围盒全是整图、最远半径恒 118.65），
    于是"把形象缩小 50%/放大 20%/挪出币"都不会红——断言变成恒真。
    """
    fig = render_figure(avatar_id, SIZE)
    assert max(fig.size) > 0, f"{avatar_id} 形象层空白"
    scaled = scale_figure(fig, SIZE)
    # Canvas 内部 SS 倍超采样：换回最终坐标再断言，避免"拿 SS 空间的数字比最终阈值"
    span_final = max(scaled.size) / SS

    # ① **绝对体量带 0.62–0.82**（硬数字，不引用 FIGURE_SPAN —— M2：引用常量会让"改小常量 →
    #    渲染与阈值同步变小 → 恒绿"）。带宽 = 设计值 0.72 的 ±10% 再放一点：既抓得住"整体缩小"
    #    （终审第二轮实测 0.50 必须红），又不至于让正常微调立刻红；**改设计值必须显式改这条**。
    assert SIZE * 0.62 <= span_final <= SIZE * 0.82, (
        f"{avatar_id} 形象绝对体量越界：{span_final / SIZE:.2f}×画布（允许 0.62–0.82；"
        f"设计值 0.72，改设计值必须同步改本判据）"
    )

    # ② 最远半径不得出币（币半径 = 0.46×画布，硬数字）
    alpha = scaled.split()[-1]
    px = alpha.load()
    far = 0.0
    fcx, fcy = scaled.width / 2, scaled.height / 2
    for y in range(scaled.height):
        for x in range(scaled.width):
            if px[x, y] > 8:
                far = max(far, math.hypot(x - fcx, y - fcy))
    assert far / SS <= SIZE * 0.46, (
        f"{avatar_id} 形象越出币半径（{far / SS:.1f} > {SIZE * 0.46:.1f}）"
    )


def test_scale_figure_shrinks_oversized_inputs():
    """反向用例：把一张巨图喂进 scale_figure，必须被压到币内沿以内。"""
    from PIL import Image as _Image

    big = _Image.new("RGBA", (SIZE * 3, SIZE * 3), (255, 0, 0, 255))
    out = scale_figure(big, SIZE)
    assert max(out.size) <= SIZE * 0.46 * 0.94 * 3 * 2 + 4, f"未收敛：{out.size}"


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
    """三端 PNG 单枚体积要能被小程序包接受（256px + 纸纹实测 54–82KB，阈值 88KB；留余量防形状微调即红）。"""
    buf = io.BytesIO()
    for avatar_id in NEW_IDS:
        draw_avatar(avatar_id, SIZE).save(buf, "PNG")
        assert buf.tell() < 88 * 1024, f"{avatar_id} PNG 过大：{buf.tell() // 1024}KB"
        buf.seek(0)
        buf.truncate()


THREE_DIRS = (
    os.path.join("backend", "assets", "avatars"),
    os.path.join("admin-web", "public", "avatars"),
    os.path.join("miniapp", "icons", "avatars"),
)
ROOT_ABS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


@pytest.mark.parametrize("avatar_id", NEW_IDS[:6])  # 抽 6 枚即可，全量太慢
def test_disk_assets_match_fresh_render(avatar_id: str):
    """磁盘上的 PNG 必须与当前代码重渲染的一致（防"改了画法忘重烤" / "只烤了一端"）。"""
    from PIL import Image as _Image

    fresh = draw_avatar(avatar_id, SIZE).convert("RGBA")
    for rel in THREE_DIRS:
        path = os.path.join(ROOT_ABS, rel, f"{avatar_id}.png")
        assert os.path.isfile(path), f"缺文件：{rel}/{avatar_id}.png"
        disk = _Image.open(path).convert("RGBA")
        # 小程序端是瘦身版（128px/96 色）：**先降到同一尺寸再比像素**。
        #   [Why] 外部终审 M8 实测：原实现"尺寸不同就 continue"，把 whale 的旧图塞进
        #   turtle 的文件也能 1 passed。降采样后逐像素比（容差放宽到受量化影响的程度）。
        cmp_fresh = fresh
        if disk.size != fresh.size:
            assert max(disk.size) <= 128, f"{rel}/{avatar_id}.png 尺寸异常 {disk.size}"
            cmp_fresh = fresh.resize(disk.size, _Image.LANCZOS)
        diff = sum(
            1
            for a, b in zip(disk.getdata(), cmp_fresh.getdata(), strict=True)
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2]) > 24
        )
        assert diff < cmp_fresh.size[0] * cmp_fresh.size[1] * 0.06, (
            f"{rel}/{avatar_id}.png 与重渲染差异过大（{diff} 像素）——是否忘了重烤？"
        )


def test_miniapp_main_package_under_limit():
    """按 app.json 分桶：主包与各分包各 ≤2048KB、总计 ≤10240KB（批 A 口径修正，不弱化）。
    同时校验分桶合计 == 旧全量口径（icons+pages+components+utils+custom-tab-bar），
    防止漏算/重复计算；超限分包注入见下一条用例。"""
    from scripts.optimize_miniapp_icons import (
        LIMIT_KB,
        TOTAL_LIMIT_KB,
        package_breakdown,
        package_problems,
    )

    buckets = package_breakdown(ROOT_ABS)
    assert not package_problems(buckets), (
        f"分桶超限：{ {k: round(v / 1024) for k, v in buckets.items()} }"
        f"（单包上限 {LIMIT_KB}KB，总计 {TOTAL_LIMIT_KB}KB）"
    )
    legacy = 0
    for sub in ("icons", "pages", "components", "utils", "custom-tab-bar"):
        base = os.path.join(ROOT_ABS, "miniapp", sub)
        for dp, _, fs in os.walk(base):
            legacy += sum(os.path.getsize(os.path.join(dp, f)) for f in fs)
    assert buckets["total"] == legacy, (
        f"分桶合计 {buckets['total']} != 旧全量口径 {legacy}（分桶漏算/重复计算）"
    )


def test_miniapp_package_breakdown_buckets_and_oversize_injection(tmp_path):
    """批 A：主包页面目录去重 + 分桶口径 + 注入超限分包必红（不靠改阈值）。"""
    from scripts.optimize_miniapp_icons import (
        LIMIT_KB,
        TOTAL_LIMIT_KB,
        package_breakdown,
        package_problems,
    )

    m = tmp_path / "miniapp"
    m.mkdir(parents=True, exist_ok=True)
    (m / "app.json").write_text(
        '{"pages":["pages/home/home","pages/circle/a","pages/circle/b"],'
        '"subPackages":[{"root":"pages/sub","name":"sub"}]}',
        encoding="utf-8",
    )
    for rel, size in {
        "pages/home/home.js": 100,
        "pages/circle/a.js": 50,
        "pages/circle/b.js": 50,
        "pages/sub/sub.js": 100,
        "components/c.js": 10,
        "utils/u.js": 10,
        "custom-tab-bar/t.js": 10,
        "icons/i.png": 10,
    }.items():
        p = m / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
    buckets = package_breakdown(tmp_path)
    assert buckets == {"main": 240, "sub": 100, "total": 340}, buckets
    assert package_problems(buckets) == []
    # 注入一个超限分包：必须判红且点名分包（证明闸没被调松）
    (m / "pages/sub/huge.bin").write_bytes(b"x" * (LIMIT_KB * 1024))
    buckets = package_breakdown(tmp_path)
    problems = package_problems(buckets)
    assert any(p.startswith("sub ") for p in problems), problems
    assert any(
        p.startswith("total ")
        for p in package_problems({"main": 0, "total": TOTAL_LIMIT_KB * 1024 + 1})
    )
    # 非法页面路径（根级 pages/foo）必须显式报错，不能退化成把整个 pages 目录计入主包
    bad = tmp_path / "bad"
    (bad / "miniapp").mkdir(parents=True)
    (bad / "miniapp" / "app.json").write_text('{"pages":["pages/foo"]}', encoding="utf-8")
    with pytest.raises(ValueError, match="pages 路径"):
        package_breakdown(bad)
