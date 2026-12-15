# backend/domain/catalog/purge.py — 永久删除「已删除」书目（批 272，甲方拍板）
"""已删除页的「永久删除」：只允许**没有任何业务历史**的书目。

为什么收得这么紧：本库无外键，借阅/阅读/测验/积分/晒卡都按 `book_id` 存引用；
物理删 Book 会让历史记录指向不存在的行（报表、借阅列表、卡片全变空白）——这不是"清理"，
是毁证据。因此永久删除只用于"建错了/导入错了"的干净书目；有历史的书继续留在「已删除」，
需要清理时走人工评估。

口径：
- 仅超管；仅 `is_deleted=1`；原因必填（进审计 `book.purge`）；
- 阻止条件（任一存在即 409）：借阅记录 / 预约 / 阅读进度 / 打卡 / 收藏 / 生词本来源 / 测验提交 / 词数账 / 积分账 / 阅读圈卡片；
- 通过后物理删：`quiz_questions` → `book_copies` → `books`（媒体文件不删，留给媒体体检/回收站）；
- 审计 detail 记录书名/ISBN/删掉的副本与题目数量，媒体保留标记。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.models import Book, BookCopy, QuizQuestion

ACTION_BOOK_PURGE = "book.purge"


def _history_conflicts(db: Session, book_id: int) -> list[str]:
    """列出阻止永久删除的历史记录（每条一个中文原因）。"""
    from backend.domain.billing.models import DepositLedger
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.growth.models import PointLedger, QuizAttempt, WordsLedger
    from backend.domain.reading.models import (
        CheckIn,
        Favorite,
        ReadingProgress,
        Reservation,
        Vocabulary,
    )
    from backend.domain.reading_circle.models import CirclePost

    checks = [
        ("借阅记录", db.query(func.count(BorrowRecord.id)).filter(BorrowRecord.book_id == book_id)),
        ("预约", db.query(func.count(Reservation.id)).filter(Reservation.book_id == book_id)),
        (
            "阅读进度",
            db.query(func.count(ReadingProgress.id)).filter(ReadingProgress.book_id == book_id),
        ),
        # 2026-12-11 复验：这三张表也按 book_id 引用；漏查会在物理删除后留下孤儿行
        ("打卡记录", db.query(func.count(CheckIn.id)).filter(CheckIn.book_id == book_id)),
        ("收藏", db.query(func.count(Favorite.id)).filter(Favorite.book_id == book_id)),
        (
            "生词本来源",
            db.query(func.count(Vocabulary.id)).filter(Vocabulary.book_id == book_id),
        ),
        ("测验提交", db.query(func.count(QuizAttempt.id)).filter(QuizAttempt.book_id == book_id)),
        ("词数账", db.query(func.count(WordsLedger.id)).filter(WordsLedger.book_id == book_id)),
        (
            "积分账",
            db.query(func.count(PointLedger.id)).filter(PointLedger.related_id == book_id),
        ),
        (
            "阅读圈卡片",
            db.query(func.count(CirclePost.id)).filter(
                CirclePost.card_type == CirclePost.CARD_FINISH_BOOK,
                CirclePost.ref_id == book_id,
            ),
        ),
        # 批 281（七维质检 P2）：押金赔偿按**副本**记账（`deposit_ledgers.related_copy_id`）。
        # 漏这一项时，物理删书会连带删掉 book_copies，押金扣款的"赔的是哪本书"永久断链——
        # 资金证据比书更该留，故与借阅历史同级拦。
        (
            "押金赔偿证据（副本）",
            db.query(func.count(DepositLedger.id)).filter(
                DepositLedger.related_copy_id.in_(
                    db.query(BookCopy.id).filter(BookCopy.book_id == book_id)
                )
            ),
        ),
    ]
    return [label for label, query in checks if (query.scalar() or 0) > 0]


def purge_book(db: Session, admin, book_id: int, reason: str) -> dict:
    """物理删除干净书目；返回审计用的计数。异常语义见模块 docstring。"""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("必须填写永久删除原因（留痕）")
    book = db.query(Book).filter(Book.id == book_id).with_for_update().populate_existing().first()
    if book is None:
        raise NotFoundError("书目不存在")
    if not book.is_deleted:
        raise ConflictError("只有「已删除」书目可以永久删除（在用书目请先删除）")
    conflicts = _history_conflicts(db, book_id)
    if conflicts:
        raise ConflictError(
            "该书存在历史记录（" + "、".join(conflicts) + "），不能永久删除；"
            "请保留在「已删除」列表，避免借阅/阅读/积分记录指向不存在的书目"
        )

    copies = (
        db.query(BookCopy).filter(BookCopy.book_id == book_id).delete(synchronize_session=False)
    )
    questions = (
        db.query(QuizQuestion)
        .filter(QuizQuestion.book_id == book_id)
        .delete(synchronize_session=False)
    )
    detail = {
        "title": book.title,
        "isbn": book.isbn,
        "internal_code": book.internal_code,
        "copies_deleted": int(copies or 0),
        "questions_deleted": int(questions or 0),
        "media_retained": True,
    }
    db.delete(book)
    publish_audit(
        db,
        admin=admin,
        action=ACTION_BOOK_PURGE,
        target_type="book",
        target_id=str(book_id),
        detail=detail,
        reason=f"永久删除：{reason}",
    )
    db.commit()
    return detail
