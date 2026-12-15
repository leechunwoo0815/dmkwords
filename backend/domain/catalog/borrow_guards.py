# backend/domain/catalog/borrow_guards.py — 删书前的未结清借阅判据（2026-12-09 批 262）
"""P1-01（专家审计）：`delete_book` 原先只数 `BookCopy.status == borrowed`。
报损/遗失会把副本改成 maintenance/lost，且明确**不动借阅记录**——只看副本状态会漏掉
"副本已报损、借阅仍 active/overdue"的书，删掉后还书与赔偿义务一起消失。

判据直接查**未软删的借阅记录**，与副本状态解耦；放在独立模块是为了不让
`catalog/service.py` 越过 800 行 god-file 红线。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.domain.circulation.models import BorrowRecord


def count_open_borrows(db: Session, book_id: int) -> int:
    """该书目未结清的借阅数（在借/逾期，未软删）。"""
    return (
        db.query(BorrowRecord)
        .filter(
            BorrowRecord.book_id == book_id,
            BorrowRecord.status.in_((BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE)),
            BorrowRecord.is_deleted == 0,
        )
        .count()
    )
