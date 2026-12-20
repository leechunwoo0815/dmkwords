# backend/domain/catalog/restore.py — 书目软删恢复（B-13，2026-12-05）
"""外部审查 B-13：书目软删后管理端**无法恢复**，文案还写着"删除后不可恢复"——
一人公司没有 DBA，误删只能写 SQL。本模块给超管一个可留痕的恢复入口。

四条口径：
1. **只恢复软删行**：未删除 → 409「无需恢复」；不存在 → 404；
2. **唯一占用防御**：同 ISBN / 同内部编号若存在其它行（含已删除）→ 409。
   正常不会发生（`books.isbn` 全局唯一，软删行仍占值），但历史数据/手工改库可能破坏唯一性，
   恢复前必须把"恢复后会不会撞"说清楚，而不是等 ORM flush 抛 IntegrityError；
3. **媒体诚实**：B-13 之前删除会物理删封面/音频；恢复时**文件不存在的字段直接清空**
   并写进返回值 `missing_media`——宁可告诉运营"要重传"，也不给一个坏链接。
4. **继承副本告知**（B-47，2026-12-09）：软删只动 `books`，副本原样保留；恢复必须返回
   `inherited_copies` 并在审计留痕，运营核对后再决定是否标维护（不自动改状态）。

放在独立模块：`catalog/service.py` 已 780+ 行（800 红线），本模块只做恢复一件事。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.models import Book, BookCopy
from backend.domain.catalog.revival import clear_missing_media, inherited_audit_payload

#: 审计动作（与 `admin/audit_labels.py`、前端标签表同步）
ACTION_BOOK_RESTORE = "book.restore"


def restore_book(db: Session, admin, book_id: int) -> tuple[Book, list[str], list[BookCopy]]:
    """恢复软删书目；返回 (book, missing_media, inherited_copies)。异常语义见模块 docstring。"""
    book = db.query(Book).filter(Book.id == book_id).first()
    if book is None:
        raise NotFoundError(f"书目不存在: {book_id}")
    if not book.is_deleted:
        raise ConflictError("书目未删除，无需恢复")

    # 唯一占用防御：软删行本身也是候选，只查"其它行"
    conflicts: list[str] = []
    if book.isbn:
        dup_isbn = db.query(Book.id).filter(Book.isbn == book.isbn, Book.id != book.id).first()
        if dup_isbn:
            conflicts.append(f"ISBN {book.isbn}")
    if book.internal_code:
        dup_code = (
            db.query(Book.id)
            .filter(Book.internal_code == book.internal_code, Book.id != book.id)
            .first()
        )
        if dup_code:
            conflicts.append(f"内部编号 {book.internal_code}")
    if conflicts:
        raise ConflictError("恢复后会与其它书目重复：" + "、".join(conflicts))

    missing_media: list[str] = []
    missing_media.extend(clear_missing_media(book))
    if "audio" in missing_media:
        # 批 296（A-P1-06）：恢复时音频文件已缺失 → 同事务清零该书进度行
        from backend.domain.reading.progress_utils import recompute_book_progress

        recompute_book_progress(db, book.id, 0)

    # B-47（2026-12-09）：恢复会把软删期间未动的旧副本一并带回——先取清单交给响应/审计核对
    inherited = (
        db.query(BookCopy)
        .filter(BookCopy.book_id == book.id, BookCopy.is_deleted == 0)
        .order_by(BookCopy.id)
        .all()
    )

    previous_status = book.status
    book.is_deleted = 0
    book.deleted_at = None  # 批 275：恢复后不再算「已删除时间」
    # 恢复 ≠ 上架：一律回到下架（媒体可能缺、五项校验要重走），不再自动上架
    book.status = Book.STATUS_OFF
    db.flush()
    publish_audit(
        db,
        admin=admin,
        action=ACTION_BOOK_RESTORE,
        target_type="book",
        target_id=str(book.id),
        detail={
            "title": book.title,
            "isbn": book.isbn,
            "internal_code": book.internal_code,
            "missing_media": missing_media,
            "previous_status": previous_status,
            **inherited_audit_payload(inherited),
        },
        reason="恢复已删除书目",
    )
    # `publish_audit` 的订阅器只 add、跟随发布方事务 —— 这里必须显式收尾
    db.commit()
    return book, missing_media, inherited
