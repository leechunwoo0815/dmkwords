# backend/domain/catalog/revival.py — 书目复活/恢复的共用口径（B-13 媒体诚实 / B-47 继承副本）
"""两条复活路径（同 ISBN 新建复活、软删恢复）必须给出同一套告知：

1. **媒体诚实**（B-13）：文件真的不在了才清空字段；文件在就保留（同一 ISBN = 同一本书）。
   此前 `service.create_book` 与 `restore.py` 各抄一遍，本模块是唯一实现。
2. **继承副本告知**（B-47）：软删只动 `books` 不动 `book_copies`，复活后旧副本原样回来
   （状态可能仍是 available）——必须把清单交给运营核对，不能静默当作新库存。

本模块不写库、不提交事务；只做纯计算与审计载荷裁剪。
"""

from __future__ import annotations

from backend.common.media_paths import media_exists

#: 审计 detail 最多带多少条继承副本（防止一次复活上百本时审计行过大；超出记 truncated）
MAX_INHERITED_AUDIT = 50


def clear_missing_media(book) -> list[str]:
    """清空文件已不存在的封面/音频字段，返回缺失项清单（`cover`/`audio`）。"""
    missing: list[str] = []
    if book.cover_path and not media_exists(book.cover_path):
        missing.append("cover")
        book.cover_path = None
    if book.audio_path and not media_exists(book.audio_path):
        missing.append("audio")
        book.audio_path = None
        book.audio_duration_seconds = None
    return missing


def inherited_audit_payload(copies) -> dict:
    """把继承副本转成审计 detail 片段（数量 + 最多 50 条副本码/状态）。"""
    items = [{"copy_code": c.copy_code, "status": c.status} for c in copies[:MAX_INHERITED_AUDIT]]
    payload: dict = {"inherited_count": len(copies), "inherited_copies": items}
    if len(copies) > MAX_INHERITED_AUDIT:
        payload["truncated"] = True
    return payload
