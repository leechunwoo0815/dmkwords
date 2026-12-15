# backend/domain/catalog/deleted_bulk.py — 已删除书目批量恢复/清除（批 275）
"""甲方 2026-12-10：已删除页只有单本「恢复」「永久删除」，几十本要一条条点。

三条口径（与单本同源，不另造规则）：
- **批量恢复**：逐本调用 `restore_book`（ISBN/内部编号冲突、媒体缺失等逐本给原因）；
- **批量永久删除**：逐本调用 `purge_book`——有借阅/预约/阅读进度/打卡/收藏/生词本/测验/积分/晒卡历史的书一律跳过并给原因，
  **绝不整批失败**；每本写 `book.purge` 审计，另写一条 `book.purge_batch` 汇总；
- **清空（只清可删的）**：先 `purge_preview` 给出"可删 N / 被历史挡住 M"，二次确认需输入「清空」。

为什么单独模块：`catalog/service.py` 已 783 行（800 红线），批量逻辑不再往里加。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.models import Book
from backend.domain.catalog.purge import history_conflict_map, purge_book
from backend.domain.catalog.restore import restore_book

ACTION_BATCH_PURGE = "book.purge_batch"


def _outcome(book_id: int, ok: bool, title: str = "", reason: str = "") -> dict[str, Any]:
    return {"id": book_id, "title": title, "ok": ok, "reason": reason}


def batch_restore(db: Session, admin, ids: list[int]) -> dict[str, Any]:
    """逐本恢复；返回 {items, success, failed}。"""
    items: list[dict[str, Any]] = []
    for book_id in ids:
        try:
            book, missing, _inherited = restore_book(db, admin, book_id)
            note = "" if not missing else "已恢复；缺失媒体：" + "、".join(missing)
            items.append(_outcome(book_id, True, book.title, note))
        except (ConflictError, NotFoundError, ValidationError) as exc:
            items.append(_outcome(book_id, False, "", str(exc)))
    success = sum(1 for item in items if item["ok"])
    return {"items": items, "success": success, "failed": len(items) - success}


def batch_purge(db: Session, admin, ids: list[int], reason: str) -> dict[str, Any]:
    """逐本永久删除（有历史即跳过）；成功>0 时写一条汇总审计。"""
    text = (reason or "").strip()
    if not text:
        raise ValidationError("必须填写永久删除原因（留痕）")

    # 批 285：历史冲突一次批量查清（每表一条 GROUP BY），逐本 purge 复用结果，
    # 不再让每本书各跑 11 条 COUNT（N×10 → 常数）。
    conflict_map = history_conflict_map(db, ids)
    items: list[dict[str, Any]] = []
    for book_id in ids:
        try:
            detail = purge_book(
                db,
                admin,
                book_id,
                text,
                known_conflicts=conflict_map.get(int(book_id), []),
            )
            items.append(_outcome(book_id, True, detail.get("title", ""), "已永久删除"))
        except (ConflictError, NotFoundError, ValidationError) as exc:
            items.append(_outcome(book_id, False, "", str(exc)))
    success = sum(1 for item in items if item["ok"])
    failed = len(items) - success
    if success:
        publish_audit(
            db,
            admin=admin,
            action=ACTION_BATCH_PURGE,
            target_type="book",
            target_id="batch",
            detail={"requested": len(ids), "success": success, "failed": failed},
            reason=f"批量永久删除：{text}",
        )
        db.commit()
    return {"items": items, "success": success, "failed": failed}


def purge_preview(db: Session) -> dict[str, int]:
    """清空前的诚实数字：已删除总数 / 可删 / 被历史挡住（批 285 批量冲突查询）。"""
    ids = [int(book_id) for (book_id,) in db.query(Book.id).filter(Book.is_deleted == 1).all()]
    conflict_map = history_conflict_map(db, ids)
    deletable = sum(1 for book_id in ids if not conflict_map.get(book_id))
    return {"total_deleted": len(ids), "deletable": deletable, "blocked": len(ids) - deletable}


def purge_deletable(db: Session, admin, reason: str, confirm_text: str) -> dict[str, Any]:
    """清空所有"可删"书目（有历史的一律跳过）。`confirm_text` 必须为「清空」。"""
    if (confirm_text or "").strip() != "清空":
        raise ValidationError("二次确认失败：请输入「清空」两个字")
    ids = [book_id for (book_id,) in db.query(Book.id).filter(Book.is_deleted == 1).all()]
    return batch_purge(db, admin, ids, reason)
