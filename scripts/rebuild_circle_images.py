#!/usr/bin/env python
"""重建阅读圈卡片图（大图 + 缩略图）——渲染逻辑或卡片快照变更后的回填工具。

为什么需要：卡片图是**内容寻址**落盘（`sha256(字节)[:12]`），内容一变文件名就变；
但存量帖的 `image_path/thumb_path` 仍指向旧文件。缩略图侧有 `ensure_circle_thumbs`
按规格版本号自愈，**大图没有对应机制**——2026-11-30 的榜单卡「第」字被画成横杠（字体缺 CJK）
就是靠本脚本重建后才修好的。

安全口径：
- **默认 dry-run**（M3 精神：清理/回填类脚本不许一上来就写），`--apply` 才落库落盘；
- 只按**当前代码**重渲（同一 `render_card` 管线），不碰 `card_data` 快照本身；
- 旧文件删除前检查：① 路径在 uploads/circle 内（`is_within`）② 没有其它活跃帖仍引用它。

用法：
    python scripts/rebuild_circle_images.py            # 只列出将变化的帖子
    python scripts/rebuild_circle_images.py --apply    # 真正重建
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from backend.common.file_storage import generated_jpeg_quality
from backend.common.media_paths import is_within
from backend.database import SessionLocal
from backend.domain.reading_circle import card_render
from backend.domain.reading_circle.models import CirclePost


def _delete_if_unreferenced(db, rel: str, post_id: int, circle_dir: str) -> bool:
    """删旧图：必须仍在 circle 目录内，且没有其它活跃帖引用。返回是否删除。"""
    if not rel:
        return False
    full = os.path.abspath(os.path.join(card_render._uploads_root(), rel))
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="重建阅读圈卡片图（默认 dry-run）")
    parser.add_argument("--apply", action="store_true", help="真正写库并落盘（默认只预览）")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        quality = generated_jpeg_quality(db, card_render.DEFAULT_JPEG_QUALITY)
        root = card_render._uploads_root()
        circle_dir = os.path.join(root, "circle") + os.sep
        posts = db.query(CirclePost).filter(CirclePost.is_deleted == 0).all()
        changed = failed = 0
        for post in posts:
            try:
                data = json.loads(post.card_data or "{}")
                if not isinstance(data, dict) or not data.get("card_type"):
                    print(f"  跳过 #{post.id}：card_data 快照损坏（不重渲，保持可见的 404）")
                    failed += 1
                    continue
                paths = card_render.render_card(data, jpeg_quality=quality)
            except Exception as exc:  # 单帖失败不影响整批
                print(f"  ✗ #{post.id} 渲染失败：{exc}")
                failed += 1
                continue
            old_full, old_thumb = post.image_path, post.thumb_path
            if paths["image_path"] == old_full and paths["thumb_path"] == old_thumb:
                continue
            changed += 1
            print(f"  #{post.id} {post.card_type}: {old_full} → {paths['image_path']}")
            if not args.apply:
                continue
            post.image_path = paths["image_path"]
            post.thumb_path = paths["thumb_path"]
            db.flush()
            for old in (old_full, old_thumb):
                if old and old != paths["image_path"] and old != paths["thumb_path"]:
                    _delete_if_unreferenced(db, old, post.id, circle_dir)
        if args.apply:
            db.commit()
        mode = "已重建" if args.apply else "将重建（dry-run，未写库）"
        print(f"\n{mode}：{changed} 张，跳过/失败 {failed} 张，共扫描 {len(posts)} 帖")
        if changed and not args.apply:
            print("确认无误后加 --apply 执行")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
