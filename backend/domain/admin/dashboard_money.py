# backend/domain/admin/dashboard_money.py — 看板金额与到期项（B-20，2026-12-05）
"""B-20 的六个字段单独成模块：`admin/service.py` 已贴 800 行红线（god file 禁止）。

为什么这些口径要写死在一处（不散落前端/报表）：
- **今日实收**只认 `orders.paid_at ∈ 今日`，退款**不抵扣**——"今天收 500 又退 500"若互相
  抵消会显示 0，店外大屏看不出当天有流水；退款额在退款中心/押金台账看；
- **押金余额**用 `available_amount` 而不是 `amount`（全额扣除/已退的押金若按标准额算，账面虚高）；
- **今日到期**只数今天到期的在借/逾期单（昨天到期的已进逾期名单，不该重复出现在"今天要催谁"）；
- **30 天零借出**是**书目**维度（采购/陈列决策看"哪本书没人看"，不是副本）；
- **30 天内到期会员**只数正式会员（观察期/待评估无时限，`member_expire` 不作失效判定）；
- 金额统一两位小数字符串（与 `DepositResponse.amount: str` 同口径，Decimal 不进 JSON float）。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def money(value) -> str:
    """Decimal/None → 两位小数字符串（`500` 也要显示成 `500.00`）。"""
    return f"{Decimal(value or 0):.2f}"


def money_and_due_metrics(db: Session, today_start: datetime) -> dict:
    """返回 B-20 六个字段（见模块 docstring 的口径）。"""
    from backend.domain.billing.models import Deposit
    from backend.domain.circulation.models import BorrowRecord
    from backend.domain.identity.models import Child, Order

    tomorrow_start = today_start + timedelta(days=1)
    today_received = (
        db.query(func.coalesce(func.sum(Order.amount), 0))
        .filter(
            Order.is_deleted == 0,
            Order.paid_at.isnot(None),
            Order.paid_at >= today_start,
            Order.paid_at < tomorrow_start,
        )
        .scalar()
        or 0
    )
    pending_receivable = (
        db.query(func.coalesce(func.sum(Order.amount), 0))
        .filter(
            Order.is_deleted == 0,
            Order.status.in_([Order.STATUS_PENDING_PAYMENT, Order.STATUS_PENDING_MANUAL]),
        )
        .scalar()
        or 0
    )
    deposit_balance = (
        db.query(func.coalesce(func.sum(Deposit.available_amount), 0))
        .filter(
            Deposit.is_deleted == 0,
            Deposit.status.in_([Deposit.STATUS_PAID, Deposit.STATUS_PARTIALLY_DEDUCTED]),
        )
        .scalar()
        or 0
    )
    due_today_count = (
        db.query(func.count(BorrowRecord.id))
        .filter(
            BorrowRecord.is_deleted == 0,
            BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
            BorrowRecord.due_at >= today_start,
            BorrowRecord.due_at < tomorrow_start,
        )
        .scalar()
        or 0
    )
    from backend.domain.catalog.models import Book

    recent_book_ids = (
        select(BorrowRecord.book_id)
        .where(
            BorrowRecord.is_deleted == 0,
            BorrowRecord.borrowed_at >= datetime.now() - timedelta(days=30),
        )
        .scalar_subquery()
    )
    idle_30d_books = (
        db.query(func.count(Book.id))
        .filter(Book.is_deleted == 0, Book.id.notin_(recent_book_ids))
        .scalar()
        or 0
    )
    today = datetime.now().date()
    expiring_members_30d = (
        db.query(func.count(Child.id))
        .filter(
            Child.is_deleted == 0,
            Child.member_status == Child.MEMBER_FORMAL,
            Child.member_expire.isnot(None),
            Child.member_expire >= today,
            Child.member_expire <= today + timedelta(days=30),
        )
        .scalar()
        or 0
    )
    return {
        "today_received_amount": money(today_received),
        "pending_receivable_amount": money(pending_receivable),
        "deposit_balance_total": money(deposit_balance),
        "due_today_count": due_today_count,
        "idle_30d_books": idle_30d_books,
        "expiring_members_30d": expiring_members_30d,
    }
