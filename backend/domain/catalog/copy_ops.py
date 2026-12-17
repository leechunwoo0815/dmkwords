# backend/domain/catalog/copy_ops.py — 实体副本作废（批 289 / X-24）
"""X-24（外部终审 2026-12-06）：catalog 有增副本/改状态/报损，但没有「作废/删除副本」端点。

为什么单独成模块：`catalog/service.py` 已 760+ 行贴 800 红线；作废是"库存退场"的独立职责，
与 `damage_ops.py` 同一处置。

口径（不可回退）：
- **有未结清借阅（在借/逾期，含副本已报损但仍未还的情形）或进行中预约 → 拒绝**（409）；
  预约必须先释放/处理，借阅必须先还书或结案；
- **软删**（`is_deleted=1`）：历史借阅记录、押金赔偿证据（`deposit_ledgers.related_copy_id`）
  仍可追溯；副本一旦作废不在在册列表/计数出现，且**不提供恢复入口**（有意）；
- 终局写用**条件 UPDATE**（`id + is_deleted=0 + status=old`）防 TOCTOU：与借书/预约并发时
  副本状态已被改 → rowcount=0 → 显式 409，不静默吞掉别人的新状态；
- 审计 `copy.void`：副本码 / 书目 id / 旧状态 / 作废后剩余在册数 / 原因。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.catalog.models import BookCopy


def void_copy(db: Session, admin, copy_id: int, reason: str) -> dict:
    """作废一个实体副本（软删；见模块头口径）。"""
    text = (reason or "").strip()
    if len(text) < 2:
        raise ValidationError("作废副本必须填写原因（至少 2 个字，进审计）")
    copy = db.query(BookCopy).filter(BookCopy.id == copy_id, BookCopy.is_deleted == 0).first()
    if copy is None:
        raise NotFoundError("副本不存在")

    from backend.domain.circulation.models import BorrowRecord

    active = (
        db.query(BorrowRecord)
        .filter(
            BorrowRecord.copy_id == copy_id,
            BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
            BorrowRecord.is_deleted == 0,
        )
        .order_by(BorrowRecord.id)
        .first()
    )
    if active is not None:
        raise ConflictError(
            f"该副本有未结清借阅（借阅记录 #{active.id}，在借/逾期），请先办理还书或结案后再作废"
        )

    from backend.domain.reading.models import Reservation

    reserved = (
        db.query(Reservation)
        .filter(
            Reservation.copy_id == copy_id,
            Reservation.status == Reservation.STATUS_ACTIVE,
            Reservation.is_deleted == 0,
        )
        .order_by(Reservation.id)
        .first()
    )
    if reserved is not None:
        raise ConflictError(
            f"该副本存在进行中的预约（#{reserved.id}），请先释放锁定或处理预约后再作废"
        )

    old = copy.status
    if old in (BookCopy.STATUS_BORROWED, BookCopy.STATUS_RESERVED):
        raise ConflictError(
            f"副本当前状态为{'借出中' if old == BookCopy.STATUS_BORROWED else '预约锁定'}，"
            "请先办理还书/释放锁定后再作废"
        )
    moved = (
        db.query(BookCopy)
        .filter(
            BookCopy.id == copy_id,
            BookCopy.is_deleted == 0,
            BookCopy.status == old,
        )
        .update({BookCopy.is_deleted: 1}, synchronize_session=False)
    )
    if not moved:
        db.rollback()
        raise ConflictError("副本状态已被并发修改，请刷新后重试")
    remaining = (
        db.query(BookCopy)
        .filter(BookCopy.book_id == copy.book_id, BookCopy.is_deleted == 0)
        .count()
    )
    publish_audit(
        db,
        admin=admin,
        action="copy.void",
        target_type="book_copy",
        target_id=str(copy.id),
        detail={
            "copy_code": copy.copy_code,
            "book_id": copy.book_id,
            "old_status": old,
            "remaining_copies": remaining,
        },
        reason=text,
    )
    db.commit()
    return {"detail": "副本已作废"}
