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
    # B-39（复审批）：显式限定"钱真的收了"的状态——`paid_at` 有值但状态被改成异常的单不再计入
    # （原先只判 `paid_at`，历史脏数据/人工改状态会把不存在的收款算进来）。
    today_received = (
        db.query(func.coalesce(func.sum(Order.amount), 0))
        .filter(
            Order.is_deleted == 0,
            Order.status.in_([Order.STATUS_PAID, Order.STATUS_REFUNDED]),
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
    # X-12（2026-12-06 终审 P1）：`refunding` 必须计入押金负债。
    # 退会审核一通过押金就进 `refunding`，退款执行成功前这钱**仍在店里**、仍欠家长；
    # 原先只统计 paid/partially_deducted → 在途退款从负债里消失（退款单被卡时永久不可见）。
    # 「在途退款」另给一个字段：总额含它，但运营要能单独看到"有多少正在退"。
    deposit_balance = (
        db.query(func.coalesce(func.sum(Deposit.available_amount), 0))
        .filter(
            Deposit.is_deleted == 0,
            Deposit.status.in_(
                [
                    Deposit.STATUS_PAID,
                    Deposit.STATUS_PARTIALLY_DEDUCTED,
                    Deposit.STATUS_REFUNDING,
                ]
            ),
        )
        .scalar()
        or 0
    )
    deposit_refunding = (
        db.query(func.coalesce(func.sum(Deposit.available_amount), 0))
        .filter(Deposit.is_deleted == 0, Deposit.status == Deposit.STATUS_REFUNDING)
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
    # B-38（复审批）：排除**下架书**（本就不该被借）与**入库不足 30 天的新书**
    # ——原先只排软删，于是每上一本新书就进"滞销清单"，持续噪音把真滞销淹没。
    idle_30d_books = (
        db.query(func.count(Book.id))
        .filter(
            Book.is_deleted == 0,
            Book.status == Book.STATUS_ON,
            Book.create_time <= datetime.now() - timedelta(days=30),
            Book.id.notin_(recent_book_ids),
        )
        .scalar()
        or 0
    )
    # 今日退款**结清**笔数（复审批 B-39）：`refund_requests` 没有独立的打款完成时间列，
    # 用 `update_time`（状态改为 refunded 时必然刷新）近似——字段说明与前端提示都写明是近似值，
    # 只用于解释"今日收了 500 又退了 500"，不作为资金对账依据（对账走退款中心/押金台账）。
    from backend.domain.identity.models import RefundRequest

    today_refund_settled_count = (
        db.query(func.count(RefundRequest.id))
        .filter(
            RefundRequest.is_deleted == 0,
            RefundRequest.status == RefundRequest.STATUS_REFUNDED,
            RefundRequest.update_time >= today_start,
            RefundRequest.update_time < tomorrow_start,  # B-45：与 today_received 对称的**上界**
        )
        .scalar()
        or 0
    )
    # B-46（复审批）：只给"笔数"老板仍判断不出净额（1 笔可能 100 也可能 5000）→ 同时给金额。
    # 同一筛选口径（今日进入 refunded 终态），金额用 `RefundRequest.amount`。
    today_refund_settled_amount = (
        db.query(func.coalesce(func.sum(RefundRequest.amount), 0))
        .filter(
            RefundRequest.is_deleted == 0,
            RefundRequest.status == RefundRequest.STATUS_REFUNDED,
            RefundRequest.update_time >= today_start,
            RefundRequest.update_time < tomorrow_start,
        )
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
        # X-12：在途退款单列（已含在 `deposit_balance_total` 里，不是第二套口径）
        "deposit_refunding_amount": money(deposit_refunding),
        "due_today_count": due_today_count,
        "idle_30d_books": idle_30d_books,
        "expiring_members_30d": expiring_members_30d,
        "today_refund_settled_count": today_refund_settled_count,
        "today_refund_settled_amount": money(today_refund_settled_amount),
    }
