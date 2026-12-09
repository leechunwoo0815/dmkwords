# tests/unit/test_dashboard_money_20261205.py — B-20：看板金额化 + 到期项
"""外部审查 B-20（P2）：`/api/admin/dashboard` 20 个字段一个金额都没有——店外大屏上看不到
今日实收/待收款/押金余额，也看不到今日到期、30 天内到期会员、30 天零借出。

本文件钉住六条口径（数字都从**真实台账**算，不做汇总表、不编造）：
1. 今日实收 = 今日 `paid_at` 的订单金额合计；**退款不抵扣**（收 500 退 500 仍显示 500，流水要看得出）；
2. 待收款 = 线上待支付 + 待人工确认；
3. 押金余额 = 在册押金**可用余额**（全额扣除/已退的不算）；
4. 今日到期只数今天到期的在借/逾期单；
5. 30 天内到期会员只数正式会员，40 天后到期的不算；
6. 30 天零借出是**书目**维度：今天有借阅记录的书不算。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.billing.models import Deposit
from backend.domain.catalog.models import Book
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity.models import Child, Order, Parent
from tests.unit.helpers import force_book_on

#: 订单号尾序号（同一秒插多张时保唯一；order_no 列宽 32）
_ORDER_SEQ = 0


def _overview(client: TestClient, h: dict) -> dict:
    r = client.get("/api/admin/dashboard", params={"fresh": "true"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _parent_child(name: str, phone: str, *, status: str, expire: date | None) -> tuple[int, int]:
    with get_session() as db:
        p = Parent(name=f"家长{name}", phone=phone)
        db.add(p)
        db.flush()
        c = Child(parent_id=p.id, name=name)
        c.member_status = status
        c.member_expire = expire
        db.add(c)
        db.commit()
        return p.id, c.id


def _order(parent_id: int, child_id: int, amount: str, status: str, paid_today: bool) -> None:
    """插一张订单（`order_no` 列宽 32：用时间戳后段 + 序号保证唯一且不超长）。"""
    global _ORDER_SEQ
    _ORDER_SEQ += 1
    with get_session() as db:
        db.add(
            Order(
                order_no=f"T{datetime.now().strftime('%m%d%H%M%S')}{_ORDER_SEQ:02d}",
                order_type=Order.TYPE_FORMAL,
                parent_id=parent_id,
                child_id=child_id,
                amount=Decimal(amount),
                status=status,
                paid_at=datetime.now() if paid_today else None,
            )
        )
        db.commit()


def _borrow(child_id: int, book_id: int, due_at: datetime, borrowed_at: datetime | None = None):
    with get_session() as db:
        db.add(
            BorrowRecord(
                child_id=child_id,
                copy_id=1,
                book_id=book_id,
                borrowed_at=borrowed_at or datetime.now(),
                due_at=due_at,
                status=BorrowRecord.STATUS_ACTIVE,
            )
        )
        db.commit()


def _age_books(days: int = 40) -> None:
    """把库里的书统一改成 N 天前入库（B-38 起：入库 <30 天的新书不算"30 天零借出"）。"""
    with get_session() as db:
        db.query(Book).update({Book.create_time: datetime.now() - timedelta(days=days)})
        db.commit()


def _book(client: TestClient, h: dict, isbn: str, title: str) -> int:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000},
        headers=h,
    )
    assert r.status_code == 200, r.text
    book_id = r.json()["id"]
    force_book_on(client, h, book_id)  # R-30：新书默认下架，看板/在借统计需上架
    return book_id


def test_money_fields_from_ledgers(client: TestClient, admin_headers: dict):
    h = admin_headers
    pid, cid = _parent_child("金额孩", "13981039001", status=Child.MEMBER_FORMAL, expire=None)
    _order(pid, cid, "500.00", Order.STATUS_PAID, paid_today=True)
    # 已退款的历史单：钱**今天确实收了**，退款不在这里抵扣（流水要看得出）
    _order(pid, cid, "800.00", Order.STATUS_REFUNDED, paid_today=True)
    # 昨天收的不算今日实收
    _order(pid, cid, "1000.00", Order.STATUS_PAID, paid_today=False)
    # 待收款：线上待支付 + 待人工确认
    _order(pid, cid, "300.00", Order.STATUS_PENDING_MANUAL, paid_today=False)
    _order(pid, cid, "200.00", Order.STATUS_PENDING_PAYMENT, paid_today=False)

    with get_session() as db:
        db.add(
            Deposit(
                child_id=cid,
                amount=Decimal("1200.00"),
                available_amount=Decimal("1200.00"),
                status=Deposit.STATUS_PAID,
            )
        )
        # 已全额扣除的押金不算余额（否则账面虚高）
        db.commit()

    o = _overview(client, h)
    assert o["today_received_amount"] == "1300.00", (
        "今日实收 = 500 + 800（退款不抵扣）；昨天那张不算"
    )
    assert o["pending_receivable_amount"] == "500.00", "待收款 = 300 + 200"
    assert o["deposit_balance_total"] == "1200.00"

    with get_session() as db:
        d = db.query(Deposit).first()
        d.status = Deposit.STATUS_FULLY_DEDUCTED
        d.available_amount = Decimal("0.00")
        db.commit()
    assert _overview(client, h)["deposit_balance_total"] == "0.00"


def test_due_today_and_expiring_members(client: TestClient, admin_headers: dict):
    h = admin_headers
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    pid, cid = _parent_child(
        "到期孩",
        "13981039011",
        status=Child.MEMBER_FORMAL,
        expire=date.today() + timedelta(days=20),
    )
    _parent_child(
        "远期孩",
        "13981039012",
        status=Child.MEMBER_FORMAL,
        expire=date.today() + timedelta(days=40),
    )
    # 观察期无时限：即使 member_expire 落在窗口内也不计入
    _parent_child(
        "观察孩",
        "13981039013",
        status=Child.MEMBER_OBSERVATION,
        expire=date.today() + timedelta(days=5),
    )
    bid = _book(client, h, "9780000006001", "到期书")

    _borrow(cid, bid, due_at=today_start + timedelta(hours=20))  # 今日到期
    _borrow(cid, bid, due_at=today_start + timedelta(days=3))  # 三天后到期
    _borrow(cid, bid, due_at=today_start - timedelta(hours=2))  # 昨天（已逾期，不算"今日到期"）

    o = _overview(client, h)
    assert o["due_today_count"] == 1, "只数今天到期的在借单"
    assert o["expiring_members_30d"] == 1, "只数正式会员且 30 天内到期（40 天后的与观察期的不算）"


def _book_total() -> int:
    """当前未删除书目总数（零借出的期望值 = 总数 − 今天借过的 1 本）。"""
    from sqlalchemy import func

    from backend.domain.catalog.models import Book

    with get_session() as db:
        return db.query(func.count(Book.id)).filter(Book.is_deleted == 0).scalar() or 0


def test_idle_30d_books_is_book_level(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, cid = _parent_child("零借孩", "13981039021", status=Child.MEMBER_FORMAL, expire=None)
    recent = _book(client, h, "9780000006011", "今天有人借")
    _book(client, h, "9780000006012", "三十天没人借")
    # B-38（复审批）：只看"在架且入库 ≥30 天"的书——先把两本都改成 40 天前入库，
    # 否则今天新建的书本身就不该进滞销清单（该口径由 test_review_patch_246 单独钉住）。
    _age_books(40)
    _borrow(cid, recent, due_at=datetime.now() + timedelta(days=14))

    o = _overview(client, h)
    assert o["idle_30d_books"] == _book_total() - 1, "今天有借阅记录的书不算零借出"
