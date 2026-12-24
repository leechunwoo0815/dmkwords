# backend/domain/catalog/bulk_status.py — 按当前筛选条件批量上下架（批 312）
"""为什么单独成模块：`catalog/service.py` 已 785 行（800 红线），本能力又要复用列表
筛选唯一入口并处理上千本书；放独立模块，Router 只做鉴权与响应包装。

语义：
- 筛选范围与 `GET /api/admin/books` 同一实现（`BookService._filtered_query`）；
- 逐本保留既有上架五检（`missing_from_active`，关闭开关时音频仍不可绕过）与
  `book.batch_toggle_status` 审计；校验失败跳过并计入 failed/errors（errors 最多 50 条）；
- 目标下架不校验（与单本/按 id 批量一致）；
- 先取匹配 id（按 id 升序），再对该批 Book 行加锁，避免上千本一次 join 锁表；
- 事务上整批一次提交：校验失败是业务跳过，不抛异常；数据库错误由调用方全局兜底。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.common.exceptions import ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.models import Book, QuizQuestion
from backend.domain.catalog.onboarding import missing_from_active
from backend.domain.catalog.schemas import BatchToggleStatusByFilterRequest
from backend.domain.catalog.service import BookService

ERROR_LIMIT = 50


def _validate_dates(req: BatchToggleStatusByFilterRequest) -> None:
    if req.created_from and req.created_to and req.created_from > req.created_to:
        raise ValidationError("录入日期起不能晚于止")
    if req.deleted_from and req.deleted_to and req.deleted_from > req.deleted_to:
        raise ValidationError("删除日期起不能晚于止")


def _matching_ids(db: Session, req: BatchToggleStatusByFilterRequest) -> list[int]:
    svc = BookService(db)
    q = svc._filtered_query(
        keyword=req.keyword,
        ar_pending=req.ar_pending,
        status=req.status,
        no_cover=req.no_cover,
        no_audio=req.no_audio,
        quiz_incomplete=req.quiz_incomplete,
        has_cover=req.has_cover,
        has_audio=req.has_audio,
        has_quiz=req.has_quiz,
        grade=req.grade,
        topic=req.topic,
        ar_band=req.ar_band,
        lexile_band=req.lexile_band,
        lexile_pending=req.lexile_pending,
        lexile_invalid=req.lexile_invalid,
        ar_irregular=req.ar_irregular,
        lexile_todo=req.lexile_todo,
        deleted=False,
        created_from=req.created_from,
        created_to=req.created_to,
        deleted_from=req.deleted_from,
        deleted_to=req.deleted_to,
    )
    return [int(row[0]) for row in q.with_entities(Book.id).order_by(Book.id.asc()).all()]


def _active_quiz_counts(db: Session, ids: list[int]) -> dict[int, int]:
    rows = (
        db.query(QuizQuestion.book_id, func.count(QuizQuestion.id))
        .filter(
            QuizQuestion.book_id.in_(ids),
            QuizQuestion.is_deleted == 0,
            QuizQuestion.is_active == 1,
        )
        .group_by(QuizQuestion.book_id)
        .all()
    )
    return {int(book_id): int(count) for book_id, count in rows}


def batch_toggle_by_filter(
    db: Session, admin, req: BatchToggleStatusByFilterRequest
) -> dict[str, Any]:
    """按筛选条件批量上/下架；返回 `{success, failed, errors}`（与按 ids 批量同形）。"""
    _validate_dates(req)
    ids = _matching_ids(db, req)
    if not ids:
        return {"success": 0, "failed": 0, "errors": []}

    books = (
        db.query(Book)
        .filter(Book.id.in_(ids), Book.is_deleted == 0)
        .order_by(Book.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    by_id = {int(book.id): book for book in books}
    target = int(req.target_status)
    check_on = ConfigService(db).get_value("book_onboarding_check", "true").lower() == "true"
    active_counts = _active_quiz_counts(db, ids) if target == 1 else {}

    success = 0
    errors: list[str] = []
    for book_id in ids:
        book = by_id.get(book_id)
        if book is None:
            if len(errors) < ERROR_LIMIT:
                errors.append(f"ID {book_id}: 书目不存在或已删除")
            continue
        if target == 1:
            if check_on:
                missing = missing_from_active(book, active_counts.get(book_id, 0))
            else:
                missing = [] if book.audio_path else ["未传音频"]
            if missing:
                if len(errors) < ERROR_LIMIT:
                    errors.append(f"ID {book_id}: 无法上架：《{book.title}》{'、'.join(missing)}")
                continue
        book.status = target
        publish_audit(
            db,
            admin=admin,
            action="book.batch_toggle_status",
            target_type="book",
            target_id=str(book.id),
            detail={"new_status": target},
            reason="图书管理",
        )
        success += 1

    db.commit()
    return {"success": success, "failed": len(ids) - success, "errors": errors}
