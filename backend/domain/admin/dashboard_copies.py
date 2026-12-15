# backend/domain/admin/dashboard_copies.py — 看板藏书统计（B-34，2026-12-05 复审批）
"""外部专家复审 B-34（P1）：看板 5 处藏书 count 只过滤 `BookCopy.is_deleted == 0`，
**不 join Book 过滤 `Book.is_deleted == 0`**；而 `delete_book` 只软删 Book、不动副本 ——
软删书的全部副本仍被算进"总藏书量 / 在馆 / 借出 / 维护 / 遗失"。

生产实测（2026-12-05）：82 本总藏书里 **26 本属于 23 本软删书**（32% 虚高），
而同屏的 `idle_30d_books` 已按 `Book.is_deleted=0` 统计 —— **同一块看板两套口径**，
B-13 把"删除"从不敢用变成常规操作后，这个数字会越错越多。

口径（五格同一实现，避免再出现"有的一处漏 join"）：
- 分母是**在册书目下的副本**（`books.is_deleted=0`）；
- 副本自身软删照旧排除（`book_copies.is_deleted=0`）；
- 状态口径不变（在馆/借出/维护/遗失按 `book_copies.status`）。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session


def copy_counts(db: Session) -> dict:
    """返回五个状态分项 + 总数；**五格必须加得起来**（B-44 复审批）。

    原本漏了 `reserved`（预约锁定）——生产上 56 = 51 + 1 + 0 + 2 + **2 本 reserved**，
    老板按格子相加得 54，会以为看板算错。
    """
    from backend.domain.catalog.models import Book, BookCopy

    def _count(status: str | None = None) -> int:
        q = (
            db.query(func.count(BookCopy.id))
            .join(Book, BookCopy.book_id == Book.id)
            .filter(BookCopy.is_deleted == 0, Book.is_deleted == 0)
        )
        if status is not None:
            q = q.filter(BookCopy.status == status)
        return q.scalar() or 0

    return {
        "copy_total": _count(),
        "copy_available": _count(BookCopy.STATUS_AVAILABLE),
        "copy_borrowed": _count(BookCopy.STATUS_BORROWED),
        "copy_reserved": _count(BookCopy.STATUS_RESERVED),
        "copy_maintenance": _count(BookCopy.STATUS_MAINTENANCE),
        "copy_lost": _count(BookCopy.STATUS_LOST),
    }
