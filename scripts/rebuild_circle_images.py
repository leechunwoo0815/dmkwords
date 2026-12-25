#!/usr/bin/env python
"""重建阅读圈卡片图（大图 + 缩略图）——渲染逻辑或卡片快照变更后的回填工具。

为什么需要：卡片图是**内容寻址**落盘（`sha256(字节)[:12]`），内容一变文件名就变。
`ensure_post_images` 只在**被访问时逐帖自愈**；代码改了渲染（字体/描边/噪点源）以后，
需要一次性把存量全部推到新渲染——这就是本脚本。

安全口径（2026-11-30 专家复审后加固）：
- **dry-run 不写盘**：先把图渲在内存里算指纹（`card_images` + `jpeg_bytes` + `content_tag`），
  只报 `changed / missing / would_write`；旧实现 dry-run 会经 `save_generated_media` 落盘（实测写了 23 个文件）。
- **删旧文件在 commit 之后**：旧实现先 flush→删文件→commit，commit 失败就出现"库里指向已删文件"。
  现在先收集待删清单，`db.commit()` 成功后才删。
- **环境指纹闸**：渲染字节依赖**环境**（CJK 字体、Pillow、libjpeg），不是纯内容属性。
  `--apply` 前先渲一张探针卡比对仓里 `scripts/card_render_env.json` 的 golden 指纹；
  不一致直接拒绝（除非显式 `--force-env`），否则会把线上全部卡片换成另一套渲染并删掉原图。
- 只按**当前代码**重渲，不碰 `card_data` 快照本身；删前检查：① 在 uploads/circle 内 ② 无其它活跃帖引用。

用法：
    python scripts/rebuild_circle_images.py            # dry-run：只列出将变化的帖子（不写盘）
    python scripts/rebuild_circle_images.py --apply    # 真正重建
    python scripts/rebuild_circle_images.py --write-env  # 记录当前环境的 golden 指纹
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from backend.common.file_storage import generated_jpeg_quality
from backend.common.media_paths import is_within, norm_rel
from backend.database import SessionLocal
from backend.domain.reading_circle import card_render
from backend.domain.reading_circle.models import CirclePost


def _delete_if_unreferenced(db, rel: str, post_id: int, circle_dir: str) -> bool:
    """删旧图：必须仍在 circle 目录内，且没有其它活跃帖引用。返回是否删除。"""
    if not rel:
        return False
    full = os.path.abspath(os.path.join(card_render._uploads_root(), norm_rel(rel)))
    if not is_within(circle_dir, full) or not os.path.isfile(full):
        return False
    shared = (
        db.query(CirclePost.id)
        .filter(
            CirclePost.id != post_id,
            CirclePost.is_deleted == 0,
            (CirclePost.image_path == rel) | (CirclePost.thumb_path == rel),
        )
        .first()
    )
    if shared is not None:
        return False
    try:
        os.remove(full)
        return True
    except OSError:
        return False


ENV_FILE = os.path.join(os.path.dirname(__file__), "card_render_env.json")

#: 探针卡：只用渲染管线的稳定输入，用来算"当前环境会渲出什么"的指纹
_PROBE_CARD = {
    "card_type": "rank_top",
    "label": "周榜上榜",
    "title": "周榜上榜！",
    "value_text": "第 2 名",
    "value_label": "探针 · 环境指纹",
    "english_name": "probe",
    "date": "2026-01-01",
}


def env_fingerprint() -> dict:
    """当前环境渲染探针卡的指纹（字体命中路径 + Pillow 版本 + 图片字节 sha256）。"""
    import hashlib

    from PIL import __version__ as pillow_version

    from backend.domain.reading_circle import art

    full, _thumb = card_render.card_images(_PROBE_CARD)
    digest = hashlib.sha256(card_render.jpeg_bytes(full, 85)).hexdigest()[:16]
    return {
        "pillow": pillow_version,
        "font_cn": next((p for p in art._FONT_CN if os.path.isfile(p)), None),
        "font_round": next((p for p in art._FONT_ROUND if os.path.isfile(p)), None),
        "probe_sha256_16": digest,
    }


def _planned_names(data: dict, quality: int) -> dict:
    """**不落盘**地算出一帖的目标文件名（dry-run 用；旧实现经 render_card 会写盘）。"""
    from backend.common.file_storage import content_tag

    full, thumb = card_render.card_images(data)
    return {
        "image_path": (
            f"circle/card_{card_render.CARD_RENDER_VERSION}_{data.get('card_type', 'x')}"
            f"_{content_tag(card_render.jpeg_bytes(full, quality))}.jpg"
        ),
        "thumb_path": (
            f"circle/thumb_{card_render.THUMB_SPEC_VERSION}_{data.get('card_type', 'x')}"
            f"_{content_tag(card_render.jpeg_bytes(thumb, quality))}.jpg"
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建阅读圈卡片图（默认 dry-run，且不写盘）")
    parser.add_argument("--apply", action="store_true", help="真正写库并落盘（默认只预览）")
    parser.add_argument("--write-env", action="store_true", help="把当前环境指纹写入 golden 文件")
    parser.add_argument("--force-env", action="store_true", help="环境指纹不一致也继续（危险）")
    args = parser.parse_args(argv)

    current = env_fingerprint()
    if args.write_env:
        with open(ENV_FILE, "w", encoding="utf-8") as fh:
            json.dump(current, fh, ensure_ascii=False, indent=2)
        print(f"已写入环境指纹：{ENV_FILE}\n  {current}")
        return 0

    if args.apply and not args.force_env:
        try:
            with open(ENV_FILE, encoding="utf-8") as fh:
                golden = json.load(fh)
        except FileNotFoundError:
            print(
                f"✗ 缺环境指纹文件 {ENV_FILE}；先跑 --write-env 并提交（防跨机重渲换掉线上全部卡片）"
            )
            return 2
        if golden.get("probe_sha256_16") != current["probe_sha256_16"]:
            print(
                "✗ 环境指纹不一致，拒绝 --apply：\n"
                f"  golden={golden.get('probe_sha256_16')} (pillow {golden.get('pillow')})\n"
                f"  now   ={current['probe_sha256_16']} (pillow {current['pillow']})\n"
                "  渲染依赖 CJK 字体/Pillow/libjpeg，换机器渲出的字节不同；强跑会把线上图全换一遍。\n"
                "  确要认真要重渲：加 --force-env（并先备份 uploads/circle）"
            )
            return 2

    db = SessionLocal()
    try:
        quality = generated_jpeg_quality(db, card_render.DEFAULT_JPEG_QUALITY)
        root = card_render._uploads_root()
        circle_dir = os.path.join(root, "circle") + os.sep
        posts = db.query(CirclePost).filter(CirclePost.is_deleted == 0).all()
        changed = missing = failed = 0
        pending_delete: list[tuple[str, int]] = []
        for post in posts:
            try:
                data = json.loads(post.card_data or "{}")
                if not isinstance(data, dict) or not data.get("card_type"):
                    print(f"  跳过 #{post.id}：card_data 快照损坏（不重渲，保持可见的 404）")
                    failed += 1
                    continue
                if args.apply:
                    paths = card_render.render_card(data, jpeg_quality=quality)
                else:
                    paths = _planned_names(data, quality)
            except Exception as exc:  # 单帖失败不影响整批
                print(f"  ✗ #{post.id} 渲染失败：{exc}")
                failed += 1
                continue
            old_full, old_thumb = post.image_path, post.thumb_path
            if paths["image_path"] == old_full and paths["thumb_path"] == old_thumb:
                continue
            changed += 1
            gone = not os.path.isfile(os.path.join(root, norm_rel(old_full or "")))
            if gone:
                missing += 1
            print(
                f"  #{post.id} {post.card_type}: {old_full} → {paths['image_path']}"
                f"{'（原文件已丢，重渲补回）' if gone else ''}"
            )
            if not args.apply:
                continue
            post.image_path = paths["image_path"]
            post.thumb_path = paths["thumb_path"]
            pending_delete.extend((rel, post.id) for rel in (old_full, old_thumb) if rel)

        deleted = 0
        if args.apply:
            db.commit()  # 先提交库，再删文件：commit 失败就不会出现"库里指向已删文件"
            for rel, post_id in pending_delete:
                if _delete_if_unreferenced(db, rel, post_id, circle_dir):
                    deleted += 1

        mode = "已重建" if args.apply else "将重建（dry-run，未写盘未写库）"
        print(
            f"\n{mode}：{changed} 张（其中原文件已丢 {missing} 张），跳过/失败 {failed} 张，"
            f"共扫描 {len(posts)} 帖" + (f"，已删旧文件 {deleted} 个" if args.apply else "")
        )
        if changed and not args.apply:
            print("确认无误后加 --apply 执行")
        return 0 if failed == 0 else 1
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
