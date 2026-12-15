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


def history_conflict_map(db: Session, book_ids: list[int]) -> dict[int, list[str]]:
    """批量列出每本书阻止永久删除的历史原因（每表一次 `GROUP BY book_id`）。

    批 285（七维 P2）：预览/清空原先对每本书各跑 11 条 COUNT（N×10 查询）。这里按表
    一次 `IN (...) GROUP BY book_id` 取回全部命中，返回 `{book_id: [原因...]}`；
    单本 `_history_conflicts` 也复用同一实现，保证口径只有一份。
    """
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

    ids = sorted({int(x) for x in book_ids})
    out: dict[int, list[str]] = {bid: [] for bid in ids}
    if not ids:
        return out

    def _grouped(label: str, query) -> None:
        for book_id, cnt in query.all():
            if cnt:
                out.setdefault(int(book_id), []).append(label)

    _grouped(
        "借阅记录",
        db.query(BorrowRecord.book_id, func.count(BorrowRecord.id))
        .filter(BorrowRecord.book_id.in_(ids))
        .group_by(BorrowRecord.book_id),
    )
    _grouped(
        "预约",
        db.query(Reservation.book_id, func.count(Reservation.id))
        .filter(Reservation.book_id.in_(ids))
        .group_by(Reservation.book_id),
    )
    _grouped(
        "阅读进度",
        db.query(ReadingProgress.book_id, func.count(ReadingProgress.id))
        .filter(ReadingProgress.book_id.in_(ids))
        .group_by(ReadingProgress.book_id),
    )
    # 2026-12-11 复验：这三张表也按 book_id 引用；漏查会在物理删除后留下孤儿行
    _grouped(
        "打卡记录",
        db.query(CheckIn.book_id, func.count(CheckIn.id))
        .filter(CheckIn.book_id.in_(ids))
        .group_by(CheckIn.book_id),
    )
    _grouped(
        "收藏",
        db.query(Favorite.book_id, func.count(Favorite.id))
        .filter(Favorite.book_id.in_(ids))
        .group_by(Favorite.book_id),
    )
    _grouped(
        "生词本来源",
        db.query(Vocabulary.book_id, func.count(Vocabulary.id))
        .filter(Vocabulary.book_id.in_(ids))
        .group_by(Vocabulary.book_id),
    )
    _grouped(
        "测验提交",
        db.query(QuizAttempt.book_id, func.count(QuizAttempt.id))
        .filter(QuizAttempt.book_id.in_(ids))
        .group_by(QuizAttempt.book_id),
    )
    _grouped(
        "词数账",
        db.query(WordsLedger.book_id, func.count(WordsLedger.id))
        .filter(WordsLedger.book_id.in_(ids))
        .group_by(WordsLedger.book_id),
    )
    _grouped(
        "积分账",
        db.query(PointLedger.related_id, func.count(PointLedger.id))
        .filter(PointLedger.related_id.in_(ids))
        .group_by(PointLedger.related_id),
    )
    _grouped(
        "阅读圈卡片",
        db.query(CirclePost.ref_id, func.count(CirclePost.id))
        .filter(
            CirclePost.card_type == CirclePost.CARD_FINISH_BOOK,
            CirclePost.ref_id.in_(ids),
        )
        .group_by(CirclePost.ref_id),
    )
    # 批 281（七维质检 P2）：押金赔偿按**副本**记账（`deposit_ledgers.related_copy_id`）。
    # 漏这一项时，物理删书会连带删掉 book_copies，押金扣款的"赔的是哪本书"永久断链——
    # 资金证据比书更该留，故与借阅历史同级拦。
    _grouped(
        "押金赔偿证据（副本）",
        db.query(BookCopy.book_id, func.count(DepositLedger.id))
        .join(BookCopy, DepositLedger.related_copy_id == BookCopy.id)
        .filter(BookCopy.book_id.in_(ids))
        .group_by(BookCopy.book_id),
    )
    return out


def _history_conflicts(db: Session, book_id: int) -> list[str]:
    """列出阻止永久删除的历史记录（每条一个中文原因）——单本入口复用批量映射。"""
    return history_conflict_map(db, [book_id]).get(int(book_id), [])


def purge_book(
    db: Session,
    admin,
    book_id: int,
    reason: str,
    *,
    known_conflicts: list[str] | None = None,
) -> dict:
    """物理删除干净书目；返回审计用的计数。异常语义见模块 docstring。

    `known_conflicts`（批 285）：批量调用方已用 `history_conflict_map` 一次算好全部书的
    历史冲突时传入，避免逐本重复 11 条 COUNT；单本入口不传则现算，口径仍走同函数。
    """
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("必须填写永久删除原因（留痕）")
    book = db.query(Book).filter(Book.id == book_id).with_for_update().populate_existing().first()
    if book is None:
        raise NotFoundError("书目不存在")
    if not book.is_deleted:
        raise ConflictError("只有「已删除」书目可以永久删除（在用书目请先删除）")
    conflicts = known_conflicts if known_conflicts is not None else _history_conflicts(db, book_id)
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
