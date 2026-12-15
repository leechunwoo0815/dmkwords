# backend/domain/catalog/book_locks.py — 书目生命周期锁（2026-12-09 批 265，专家 P1-02）
"""删书/上下架与借书/预约/核销共享同一把 **Book 行锁**，消除"已删除/已下架书目上的有效借约"。

锁序（跨域约定，新增）：
    Child → Book → Reservation → Copy

- 借书/预约/核销先锁 Child（各自已有），再锁 Book，之后才锁 Reservation/Copy；
- 删书/上下架没有 Child 上下文，只锁 Book；随后对借阅/预约做**普通读**判断——
  因为所有会新增/改变借约的路径都必须先拿 Book 锁，读到的是"已提交的稳态"。
- 为什么不把 Reservation/Copy 也锁进删书：删书只读计数、不改它们；多锁一级只会扩大锁面。
"""

from __future__ import annotations

from sqlalchemy.orm import Session


def lock_book(db: Session, book_id: int):
    """锁书目行并刷新当前值（`populate_existing` 防身份映射旧快照）。"""
    from backend.domain.catalog.models import Book

    return db.query(Book).filter(Book.id == book_id).with_for_update().populate_existing().first()


def require_book_for_update(db: Session, book_id: int):
    """锁书目；不存在/已软删时抛 NotFoundError（删书/上下架的共用入口）。"""
    from backend.common.exceptions import NotFoundError

    book = lock_book(db, book_id)
    if book is None or book.is_deleted:
        raise NotFoundError("书目不存在")
    return book
