# tests/unit/test_wm15_assets.py — WM15 视觉资产三端同步断言（D4 纪律机械化）
"""消费点清单纪律的机械版：**后端常量是唯一事实源**，三端资源目录的文件名集合
必须与之严格相等——任何"只补了一端"或"常量加了没出图"都会在这里被拦下。

为什么值得一条测试：头像/勋章是"本地包资源"（零 token 零网络），一旦三端不一致，
小程序图裂、管理端选择器空白、海报合成失败，而这三处分散在两个语言三个目录里，
靠人眼核对必然漏（媒体消费点断链族已有 7 犯前科）。
"""

from __future__ import annotations

import os
import subprocess

from backend.domain.reading_circle.art import AVATAR_IDS, BADGE_IDS
from backend.domain.reading_circle.art_avatar import ITEMS as AVATAR_LIBRARY

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))

AVATAR_DIRS = [
    os.path.join(ROOT, "backend", "assets", "avatars"),
    os.path.join(ROOT, "miniapp", "icons", "avatars"),
    os.path.join(ROOT, "admin-web", "public", "avatars"),
]
BADGE_DIRS = [
    os.path.join(ROOT, "backend", "assets", "badges"),
    os.path.join(ROOT, "miniapp", "icons", "badges"),
    os.path.join(ROOT, "admin-web", "public", "badges"),
]


def _ids_in(d: str) -> set[str]:
    return {f[:-4] for f in os.listdir(d) if f.endswith(".png")}


def test_avatar_ids_match_all_three_ends() -> None:
    # 第两百批：三端目录 = 新库（主题套装 32）+ 旧库（12 动物 × 2 配色 24）= 56，
    # 旧库文件必须继续在（现有孩子的头像不能因为升级而 404）
    new_ids = set(AVATAR_LIBRARY)
    legacy = set(AVATAR_IDS)
    assert len(legacy) == 24, "旧库 12 动物 × 2 配色 = 24"
    assert len(new_ids) == 32, "新库 4 套装 × 8 枚 = 32"
    expect = new_ids | legacy
    for d in AVATAR_DIRS:
        assert _ids_in(d) == expect, f"{os.path.relpath(d, ROOT)} 与头像目录（新+旧）不一致"


def test_frontend_manifests_match_backend_constant() -> None:
    """两端清单文件（生成物）也必须与后端常量一致——防第 4/5 份手写副本漂移。"""
    import json

    admin = os.path.join(ROOT, "admin-web", "src", "constants", "avatars.json")
    with open(admin, encoding="utf-8") as f:
        data = json.load(f)
    assert set(data["avatars"]) == set(AVATAR_LIBRARY)
    assert set(data["legacy"]) == set(AVATAR_IDS)
    assert [s["id"] for s in data["sets"]] == ["ocean", "cosmos", "forest", "dessert"]
    assert set(data["badges"]) == set(BADGE_IDS)

    # 小程序清单：**行为断言**——用 node 真把 `utils/avatars.js` require 一遍再比对导出，
    # 而不是 grep 源码文本（源码文本断言会被 `check_fake_assertions` 判假绿）。
    probe = subprocess.run(
        [
            "node",
            "-e",
            "const m = require('./miniapp/utils/avatars.js');"
            "console.log(JSON.stringify({"
            "sets: m.AVATAR_SETS.map((s) => s.id),"
            "ids: m.AVATAR_IDS, legacy: m.LEGACY_AVATAR_IDS,"
            "setSizes: m.AVATAR_SETS.map((s) => s.avatars.length),"
            "badges: m.BADGE_IDS}));",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    mini = json.loads(probe.stdout)
    assert mini["sets"] == ["ocean", "cosmos", "forest", "dessert"], mini["sets"]
    assert mini["setSizes"] == [8, 8, 8, 8], mini["setSizes"]
    assert set(mini["ids"]) == set(AVATAR_LIBRARY), "miniapp 新库清单与后端不一致"
    assert set(mini["legacy"]) == set(AVATAR_IDS), "miniapp 旧库清单与后端不一致（会 404）"
    assert set(mini["badges"]) == set(BADGE_IDS), "miniapp 勋章清单与后端常量不一致"


def test_badge_ids_match_all_three_ends() -> None:
    expect = set(BADGE_IDS)
    assert len(expect) == 9, "里程碑 6 + 等级模板 1 + 连击 2 = 9"
    for d in BADGE_DIRS:
        assert _ids_in(d) == expect, f"{os.path.relpath(d, ROOT)} 与 BADGE_IDS 不一致"
