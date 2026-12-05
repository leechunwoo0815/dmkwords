# tests/unit/test_reservation_pagination_20261205.py — B-14：预约列表服务端分页
"""外部审查 B-14（P2）：`GET /api/admin/reservations` 无分页，靠 `ADMIN_LIST_LIMIT=200`
硬截断——第 201 条起的历史预约**永远拿不到**，运营看到"最近 200 条"以为就是全部。

本文件钉住四条口径（与退会/转让台账 P1-7 同款，响应体形状不变、元信息走响应头）：
1. `page`/`page_size` 真的切页，`X-Total-Count` 是**筛选后全量**，`X-List-Truncated` 精确
   （`offset + loaded < total`，最后一页必须 false——踩过"最后一页也标 true"的坑）；
2. 排序稳定（`id desc`）：`page_size=1` 逐页走下去能拿全每一行，不重不漏；
3. `status` / `keyword` 与分页组合时 total 按**筛选后**计；
4. 参数越界 422（`page=0` / `page_size=0` / `page_size=201`）。

构造方式：家长/孩子/书目走真实接口，预约行**直接写库**——本文件考的是列表分页（读路径），
不重复测预约创建（额度/押金/锁定那套在 `test_p0b2_t13_reservation_quota.py`）。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.reading.models import Reservation


def _family(client: TestClient, h: dict, phone: str, child: str) -> tuple[dict, dict]:
    r = client.post(
        "/api/admin/members/parents",
        json={"name": f"家长{child}", "phone": phone},
        headers=h,
    )
    assert r.status_code == 200, r.text
    parent = r.json()
    r = client.post(
        f"/api/admin/members/parents/{parent['id']}/children",
        json={"name": child},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return parent, r.json()


def _book(client: TestClient, h: dict, isbn: str, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _reserve(
    child_id: int, book_id: int, copy_id: int, status: str = Reservation.STATUS_ACTIVE
) -> int:
    """直接插一条预约行（列表只 join 孩子/家长，不校验副本）。"""
    with get_session() as db:
        row = Reservation(
            child_id=child_id,
            book_id=book_id,
            copy_id=copy_id,
            expires_at=datetime.now() + timedelta(hours=72),
            status=status,
        )
        db.add(row)
        db.commit()
        return row.id


def _list(client: TestClient, h: dict, **params):
    return client.get("/api/admin/reservations", params=params, headers=h)


# ---------- 1 & 2. 分页 + 总数 + 截断头 + 稳定排序 ----------


def test_pagination_slices_rows_and_reports_total(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, child = _family(client, h, "13981038001", "分页孩")
    book = _book(client, h, "9780000005001", "分页书")
    ids = [
        _reserve(child["id"], book["id"], copy_id=900 + i, status=Reservation.STATUS_CANCELLED)
        for i in range(3)
    ]

    page1 = _list(client, h, page=1, page_size=2, status=Reservation.STATUS_CANCELLED)
    assert page1.status_code == 200, page1.text
    assert len(page1.json()) == 2
    # id desc：最新两行（ids[2], ids[1]）
    assert [row["id"] for row in page1.json()] == [ids[2], ids[1]]
    assert page1.headers.get("X-Total-Count") == "3"
    assert page1.headers.get("X-List-Truncated") == "true", "还有第 2 页 → 必须 true"

    page2 = _list(client, h, page=2, page_size=2, status=Reservation.STATUS_CANCELLED)
    assert [row["id"] for row in page2.json()] == [ids[0]]
    assert page2.headers.get("X-Total-Count") == "3"
    assert page2.headers.get("X-List-Truncated") == "false", "最后一页不得标 true"

    # 逐页走完 = 全量、不重不漏（page_size=1）
    walked: list[int] = []
    for p in (1, 2, 3):
        rows = _list(client, h, page=p, page_size=1, status=Reservation.STATUS_CANCELLED).json()
        assert len(rows) == 1
        walked.append(rows[0]["id"])
    assert walked == [ids[2], ids[1], ids[0]], "排序必须稳定（id desc），逐页不重不漏"


# ---------- 3. 总数按筛选后计 ----------


def test_total_follows_status_and_keyword(client: TestClient, admin_headers: dict):
    h = admin_headers
    _, child_a = _family(client, h, "13981038011", "筛选甲孩")
    _, child_b = _family(client, h, "13981038012", "筛选乙孩")
    book = _book(client, h, "9780000005011", "筛选书")
    _reserve(child_a["id"], book["id"], 901, Reservation.STATUS_ACTIVE)
    _reserve(child_a["id"], book["id"], 902, Reservation.STATUS_ACTIVE)
    _reserve(child_b["id"], book["id"], 903, Reservation.STATUS_CANCELLED)

    all_rows = _list(client, h)
    assert all_rows.headers.get("X-Total-Count") == "3", "无筛选 = 全量"

    active = _list(client, h, status=Reservation.STATUS_ACTIVE)
    assert active.headers.get("X-Total-Count") == "2"

    by_kw = _list(client, h, keyword="筛选甲孩")
    assert by_kw.headers.get("X-Total-Count") == "2"
    assert all(row["child_name"] == "筛选甲孩" for row in by_kw.json())

    # 组合：甲孩 + active = 2；乙孩 + active = 0（空页但 total 仍然给）
    combo = _list(client, h, keyword="筛选乙孩", status=Reservation.STATUS_ACTIVE)
    assert combo.json() == []
    assert combo.headers.get("X-Total-Count") == "0"


# ---------- 4. 参数校验 ----------


def test_pagination_param_validation(client: TestClient, admin_headers: dict):
    h = admin_headers
    assert _list(client, h, page=0).status_code == 422
    assert _list(client, h, page_size=0).status_code == 422
    assert _list(client, h, page_size=201).status_code == 422, "单页上限 200"
