# tests/unit/test_card_render_determinism_20261130.py — 卡片渲染必须可复现（第一百九十九批）
"""甲方反馈「远端后台的阅读圈图片还是 10 月 29 日的，没重新生成」——真因不在回填脚本没跑，
而在**渲染本身不可复现**：

`art.paper_grain` 用 `Image.effect_noise`，Pillow 12 里它走一条**进程级随机流**——
同一份 `card_data` 每次渲染得到不同字节。于是
① 文件名是内容指纹（`sha256(字节)[:12]`），内容没变但字节变了 ⇒ 每次重渲都落一张新文件；
② `scripts/rebuild_circle_images.py` 判"要不要重渲"的依据是"渲染名 ≠ 库里名"，而它在
   全新进程里按 id 顺序渲染，噪点序列恰好与当初 seed 时一致 ⇒ **10 帖全判「无变化」，0 张重建**。
线上两张榜单卡因此始终是 10-30 那份（「第」字还被画成横杠）。

判据口径：**同数据 ⇒ 同字节 ⇒ 同名**，同进程与跨进程都要成立。
"""

from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

import pytest

from backend.domain.reading_circle import art, card_render

REPO = Path(__file__).resolve().parents[2]

RANK = {
    "card_type": "rank_top",
    "label": "周榜上榜",
    "title": "周榜上榜！",
    "value_text": "2 名",
    "value_label": "11月23日 周榜 · 480 词",
    "english_name": "小朋友003",
    "date": "2026-11-30",
}
CASES = {
    "rank_new": RANK,
    "rank_legacy": dict(RANK, value_text="第 2 名"),  # 线上存量形状（中文进数字位）
    "finish_book": {
        "card_type": "finish_book",
        "label": "读完一本书",
        "title": "读完啦！",
        "value_text": "1 本",
        "value_label": "《The Mouse and the Motorcycle》",
        "english_name": "小朋友001",
        "date": "2026-11-30",
    },
    "perfect_quiz": {
        "card_type": "perfect_quiz",
        "label": "测验满分",
        "title": "满分！",
        "value_text": "5/5",
        "value_label": "《Frog and Toad》",
        "english_name": "小朋友002",
        "date": "2026-11-30",
    },
}


@pytest.mark.parametrize("name", list(CASES))
def test_same_card_data_renders_to_same_files(name: str):
    """同一份卡片数据渲染两次 → 大图与缩略图文件名都必须相同（可复现）。"""
    data = CASES[name]
    first = card_render.render_card(data)
    second = card_render.render_card(data)
    assert first["image_path"] == second["image_path"], (name, first, second)
    assert first["thumb_path"] == second["thumb_path"], (name, first, second)


def test_render_is_stable_across_processes():
    """跨进程也必须同名——`Image.effect_noise` 正是"每进程一条随机流"的坑。"""
    script = (
        "from backend.domain.reading_circle import card_render\n"
        f"DATA = {RANK!r}\n"
        "out = card_render.render_card(DATA)\n"
        "print(out['image_path'], out['thumb_path'])\n"
    )
    runs = [
        subprocess.run(
            [sys.executable, "-c", script],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        for _ in range(2)
    ]
    assert runs[0] == runs[1], runs


def test_different_content_still_gets_different_name():
    """可复现 ≠ 无差别：内容不同必须换名（否则客户端会吃旧缓存）。"""
    a = card_render.render_card(CASES["rank_new"])["image_path"]
    b = card_render.render_card(CASES["rank_legacy"])["image_path"]
    assert a != b


def test_paper_grain_does_not_use_effect_noise():
    """结构性判据：噪点源不许再退回 Pillow 的进程级随机流（注释里提到不算）。"""
    for fn in (art.paper_grain, art._grain_noise):
        assert "effect_noise(" not in inspect.getsource(fn).split('"""')[-1]
    assert "_grain_noise" in inspect.getsource(art.paper_grain)
