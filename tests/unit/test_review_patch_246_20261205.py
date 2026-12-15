# tests/unit/test_review_patch_246_20261205.py — 复审批最小补丁（B-34/B-38/B-39/B-36）
"""外部专家最终复审（20261205）判定 P1a 不能收口，最小补丁 4 项。本文件钉住其中后端三条：

1. **B-34（P1）**：看板藏书五格必须排除**软删书目的副本**（原先只过滤副本软删；
   生产实测 82 本里 26 本属于 23 本软删书 = 32% 虚高，而同屏 `idle_30d_books` 已按书过滤 → 两套口径）。
2. **B-38**：「30 天零借出」排除**下架书**与**入库 <30 天的新书**（原先上新即进滞销清单）。
3. **B-39**：「今日实收」显式限定 `paid`/`refunded` 状态，并给「今日退款结清笔数」（近似口径，注释写明）。
4. **B-36**：MySQL 1205/1213 → **503 + retryable**（可重试语义），不再笼统 500。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.catalog.models import Book, BookCopy
from backend.domain.identity.models import Order
from tests.unit.helpers import force_book_on


def _overview(client: TestClient, h: dict) -> dict:
    r = client.get("/api/admin/dashboard", params={"fresh": "true"}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _book_with_copies(client: TestClient, h: dict, isbn: str, title: str, copies: int = 2) -> dict:
    r = client.post(
        "/api/admin/books", json={"isbn": isbn, "title": title, "word_count": 1000}, headers=h
    )
    assert r.status_code == 200, r.text
    book = r.json()
    force_book_on(client, h, book["id"])  # R-30：新书默认下架
    r = client.post(f"/api/admin/books/{book['id']}/copies?count={copies}", headers=h)
    assert r.status_code == 200, r.text
    return book


# ---------- B-34 ----------


def test_soft_deleted_book_copies_leave_dashboard_counts(client: TestClient, admin_headers: dict):
    """软删一本书 → 它的副本必须从「总藏书量 / 在馆」里消失（B-34 的核心判据）。"""
    h = admin_headers
    _book_with_copies(client, h, "9780000008001", "在册书", copies=2)
    doomed = _book_with_copies(client, h, "9780000008002", "待删书", copies=3)

    before = _overview(client, h)
    assert before["copy_total"] >= 5
    assert before["copy_available"] >= 5

    # 建书时后端会自动建 1 本副本，所以以**实际行数**为准，不硬编码 3
    with get_session() as db:
        doomed_copies = (
            db.query(BookCopy)
            .filter(BookCopy.book_id == doomed["id"], BookCopy.is_deleted == 0)
            .count()
        )
    assert doomed_copies >= 3

    r = client.delete(f"/api/admin/books/{doomed['id']}", headers=h)
    assert r.status_code == 200, r.text

    after = _overview(client, h)
    assert after["copy_total"] == before["copy_total"] - doomed_copies, (
        f"软删书的 {doomed_copies} 本副本必须离开总藏书量"
        f"（before={before['copy_total']} after={after['copy_total']}）"
    )
    assert after["copy_available"] == before["copy_available"] - doomed_copies
    # 在册书不受影响（防"一起减"的过度过滤）
    assert after["copy_total"] >= 2


# ---------- B-38 ----------


def test_idle_30d_excludes_off_shelf_and_new_arrivals(client: TestClient, admin_headers: dict):
    h = admin_headers
    old_idle = _book_with_copies(client, h, "9780000008011", "四十天没人借", copies=1)
    new_book = _book_with_copies(client, h, "9780000008012", "刚入库", copies=1)
    off_shelf = _book_with_copies(client, h, "9780000008013", "下架书", copies=1)

    # 把"四十天没人借"改成 40 天前入库（默认 create_time 是今天 → 新品，不该算滞销）
    with get_session() as db:
        db.query(Book).filter(Book.id == old_idle["id"]).update(
            {Book.create_time: datetime.now() - timedelta(days=40)}
        )
        db.commit()

    # 下架一本（其余两本默认上架）
    r = client.post(f"/api/admin/books/{off_shelf['id']}/toggle-status", headers=h)
    assert r.status_code == 200, r.text
    # 确认 new_book 仍是今天入库（默认）——它不该出现在滞销里
    with get_session() as db:
        created = db.get(Book, new_book["id"]).create_time
    assert created.date() == datetime.now().date()

    idle = _overview(client, h)["idle_30d_books"]
    with get_session() as db:
        eligible = (
            db.query(Book)
            .filter(
                Book.is_deleted == 0,
                Book.status == Book.STATUS_ON,
                Book.create_time <= datetime.now() - timedelta(days=30),
            )
            .count()
        )
    assert idle == eligible, (
        f"零借出必须 = 在架且入库≥30 天的书目数（idle={idle} eligible={eligible}）"
    )


# ---------- B-39 ----------


def test_received_amount_filters_status_and_reports_refund_count(
    client: TestClient, admin_headers: dict
):
    h = admin_headers
    from backend.domain.identity.models import Parent

    with get_session() as db:
        p = Parent(name="状态过滤家长", phone="13981039601")
        db.add(p)
        db.flush()
        pid = p.id
        seq = 0

        def add(amount: str, status: str, paid: bool) -> None:
            nonlocal seq
            seq += 1
            db.add(
                Order(
                    order_no=f"T{datetime.now().strftime('%m%d%H%M%S')}{seq:02d}",
                    order_type=Order.TYPE_FORMAL,
                    parent_id=pid,
                    amount=Decimal(amount),
                    status=status,
                    paid_at=datetime.now() if paid else None,
                )
            )

        add("500.00", Order.STATUS_PAID, True)  # 计入
        add("800.00", Order.STATUS_CANCELLED, True)  # 已撤销但有 paid_at → **不计**（B-39）
        db.commit()

    body = _overview(client, h)
    assert body["today_received_amount"] == "500.00", "取消单即使残留 paid_at 也不许计入今日实收"
    assert body["today_refund_settled_count"] == 0


# ---------- B-36 ----------


def test_lock_wait_maps_to_retryable_503(client: TestClient):
    """真实触发不了 1205（要另一连接持锁 10s），直接构造同形状异常打处理器。"""
    import pymysql

    from backend.main import _mysql_errno

    exc = pymysql.err.OperationalError(
        1205, "Lock wait timeout exceeded; try restarting transaction"
    )
    assert _mysql_errno(exc) == 1205

    # 从 handler 语义上验证：Status 503 + retryable（用 TestClient 的 raise_server_exceptions=False
    # 走不到这里，故直接调用处理器）
    import asyncio

    from starlette.requests import Request

    from backend.main import unhandled_exception_handler

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/admin/books",
        "headers": [],
        "query_string": b"",
    }
    request = Request(scope)
    request.state.request_id = "rid-test"
    resp = asyncio.run(unhandled_exception_handler(request, exc))
    assert resp.status_code == 503
    assert b'"retryable":true' in resp.body
    assert "请重试" in resp.body.decode("utf-8")


# ---------- 复审批第二轮：B-44 / B-45 / B-46 ----------


def test_copy_status_breakdown_sums_to_total(client: TestClient, admin_headers: dict):
    """B-44：五个状态分项必须加得起来（原先漏 `reserved`，生产 56 被看成 54）。"""
    h = admin_headers
    _book_with_copies(client, h, "9780000008101", "分项闭合", copies=2)
    o = _overview(client, h)
    parts = (
        o["copy_available"]
        + o["copy_reserved"]
        + o["copy_borrowed"]
        + o["copy_maintenance"]
        + o["copy_lost"]
    )
    assert parts == o["copy_total"], f"分项合计 {parts} ≠ 总数 {o['copy_total']}"


def test_refund_amount_has_upper_bound_and_sum(client: TestClient, admin_headers: dict):
    """B-45 上界 + B-46 金额：今天的退款单必须同时给出笔数与金额，明天的不能混进来。"""
    from backend.domain.identity.models import Parent, RefundRequest

    with get_session() as db:
        p = Parent(name="退款口径家长", phone="13981039701")
        db.add(p)
        db.flush()
        today = datetime.now()
        db.add(
            RefundRequest(
                kind="order",
                child_id=0,
                amount=Decimal("300.00"),
                status=RefundRequest.STATUS_REFUNDED,
                reviewed_at=today,
                update_time=today,
            )
        )
        # 明天才"进入终态"的（构造未来 update_time）——不该计入今天（B-45 上界）
        db.add(
            RefundRequest(
                kind="order",
                child_id=0,
                amount=Decimal("999.00"),
                status=RefundRequest.STATUS_REFUNDED,
                reviewed_at=today,
                update_time=today + timedelta(days=1),
            )
        )
        db.commit()

    o = _overview(client, admin_headers)
    assert o["today_refund_settled_count"] == 1, "上界生效：未来的行不混进今天"
    assert o["today_refund_settled_amount"] == "300.00", "金额必须与笔数同口径"
