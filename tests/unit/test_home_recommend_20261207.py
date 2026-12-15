# tests/unit/test_home_recommend_20261207.py — 首页今日推荐（批 255）
"""按孩子 AR 推荐 + 运营位置顶 + 排除已读/在借/预约 + 无 AR 回落。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.catalog.models import Book
from backend.domain.catalog.operation_slots import (
    SLOT_HOME_RECOMMEND,
    OperationSlot,
    resolve_slot_books,
)
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity.models import Child
from backend.domain.reading.models import ReadingProgress, Reservation
from tests.unit.helpers import next_isbn


def _h(client, username="admin"):
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _child(client, h, ar="2.6", phone="13800002600"):
    p = client.post(
        "/api/admin/members/parents", json={"name": "推荐家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "推荐孩"}, headers=h
    ).json()
    with get_session() as db:
        row = db.query(Child).filter(Child.id == c["id"]).first()
        row.ar_level = ar
        db.commit()
    return c


def _book(db, title, ar_min, ar_max, status=1):
    b = Book(
        isbn=next_isbn(),
        title=title,
        word_count=10,
        status=status,
        ar_min=Decimal(str(ar_min)),
        ar_max=Decimal(str(ar_max)),
        lexile="510L-620L",
        lexile_min=510,
        lexile_max=620,
        lexile_status=0,
    )
    db.add(b)
    db.flush()
    return b


def _slot(db, *, mode="hybrid", window=0.5, limit=6, ids=None, exclude=True):
    slot = db.query(OperationSlot).filter(OperationSlot.slot_key == SLOT_HOME_RECOMMEND).first()
    if slot is None:
        slot = OperationSlot(slot_key=SLOT_HOME_RECOMMEND)
        db.add(slot)
    slot.book_ids = json.dumps(ids or [])
    slot.enabled = True
    slot.mode = mode
    slot.ar_window = Decimal(str(window))
    slot.display_limit = limit
    slot.exclude_read = exclude
    db.flush()
    return slot


def test_auto_picks_ar_window_and_excludes_read_borrowed_reserved(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002610")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        # 清掉历史推荐位，避免跨用例污染
        db.query(OperationSlot).delete()
        near = _book(db, "Near", 2.5, 3.5)
        far = _book(db, "Far", 5.0, 5.5)
        read_done = _book(db, "ReadDone", 2.5, 3.5)
        on_loan = _book(db, "OnLoan", 2.5, 3.5)
        reserved = _book(db, "Reserved", 2.5, 3.5)
        # limit=1：只让 AR 自动选 1 本，避免"不足时兜底最新"把远处的书补进来
        _slot(db, mode="auto", window=0.5, limit=1)
        db.add(
            ReadingProgress(
                child_id=child.id,
                book_id=read_done.id,
                intervals="[[0,10]]",
                coverage_seconds=10,
                total_seconds=10,
                finished=1,
                last_position=10,
                reading_minutes=10,
            )
        )
        db.add(
            BorrowRecord(
                child_id=child.id,
                copy_id=999,
                book_id=on_loan.id,
                due_at=datetime.now() + timedelta(days=7),
                status=BorrowRecord.STATUS_ACTIVE,
            )
        )
        db.add(
            Reservation(
                child_id=child.id,
                book_id=reserved.id,
                copy_id=998,
                status=Reservation.STATUS_ACTIVE,
                expires_at=datetime.now() + timedelta(hours=24),
            )
        )
        db.commit()
        result = resolve_slot_books(db, child=child, limit=6)
        ids = [b.id for b in result["books"]]
        assert near.id in ids
        assert far.id not in ids
        assert read_done.id not in ids and on_loan.id not in ids and reserved.id not in ids
        assert result["source"] == "ar_auto"
        assert result["child_ar"] == 2.6


def test_hybrid_manual_first_then_auto(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002611")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        db.query(OperationSlot).delete()
        manual = _book(db, "Manual", 5.0, 5.5)  # 远离孩子 AR，但运营置顶
        near = _book(db, "Near2", 2.5, 3.5)
        _slot(db, mode="hybrid", window=0.5, limit=3, ids=[manual.id])
        db.commit()
        result = resolve_slot_books(db, child=child, limit=6)
        assert [b.id for b in result["books"]][0] == manual.id
        assert near.id in [b.id for b in result["books"]]
        assert result["source"] == "slot"
        assert result["counts"]["manual"] == 1


def test_window_relaxes_when_pool_is_small(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002612")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        db.query(OperationSlot).delete()
        _book(db, "Wide", 3.6, 4.2)  # 距 2.6 约 1.0
        _slot(db, mode="auto", window=0.5, limit=1)
        db.commit()
        result = resolve_slot_books(db, child=child, limit=6)
        assert result["relaxed"] is True
        assert result["window"] > 0.5
        assert len(result["books"]) == 1


def test_child_without_ar_falls_back_with_reason(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar=None, phone="13800002613")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        child.ar_level = None
        db.query(OperationSlot).delete()
        _slot(db, mode="auto", window=0.5, limit=3)
        db.commit()
        result = resolve_slot_books(db, child=child, limit=6)
        assert result["child_ar"] is None
        assert result["reason"] == "child_ar_missing"
        assert result["source"] in ("fallback", "slot")


def test_same_day_order_is_stable(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002614")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        db.query(OperationSlot).delete()
        for i in range(5):
            _book(db, f"Stable{i}", 2.5, 3.5)
        _slot(db, mode="auto", window=0.5, limit=5)
        db.commit()
        day = date(2026, 12, 7)
        first = [b.id for b in resolve_slot_books(db, child=child, limit=6, day=day)["books"]]
        second = [b.id for b in resolve_slot_books(db, child=child, limit=6, day=day)["books"]]
        assert first == second


def test_daily_pool_rotation_changes_selection(client: TestClient):
    """2026-12-08 审计 P2-07：相关性窗口内按 child/day 轮换——次日集合必须真的会变。

    原实现只按 (距离, 日哈希) 排序，距离几乎不并列，日哈希永远不影响结果。
    """
    h = _h(client)
    c = _child(client, h, ar="3.0", phone="13800002615")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        db.query(OperationSlot).delete()
        # 8 本，距离各不相同（2.6/2.7/.../3.3），need=3 → 窗口 = 最近 9 本（全部）
        for i in range(8):
            _book(db, f"Rotate{i}", 3.0 - i * 0.1, 3.0 - i * 0.1)
        _slot(db, mode="auto", window=1.5, limit=3)
        db.commit()

        start = date(2026, 12, 7)
        picked = {}
        for offset in range(7):
            d = start + timedelta(days=offset)
            picked[d] = frozenset(
                b.id for b in resolve_slot_books(db, child=child, limit=3, day=d)["books"]
            )
        # 7 天内必须出现过不同的集合（日期哈希固定，这组数据是确定性的，不会 flaky）
        assert len(set(picked.values())) > 1, "7 天内集合从不变化 = 轮换没实现"
        # 每批都是 3 本（不会为了轮换多给/少给）
        assert all(len(s) == 3 for s in picked.values())


# ---------- API 契约 ----------


def test_public_endpoint_personalizes_with_token(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002601")
    with get_session() as db:
        db.query(OperationSlot).delete()
        _book(db, "ApiNear", 2.5, 3.5)
        _slot(db, mode="auto", window=0.5, limit=3)
        db.commit()
    mini = client.post("/api/miniapp/login", json={"phone": "13800002601", "code": "1234"}).json()
    guest = client.get("/api/miniapp/operation-slots")
    assert guest.status_code == 200
    assert guest.json()["child_ar"] is None
    me = client.get(
        f"/api/miniapp/operation-slots?child_id={c['id']}",
        headers={"Authorization": f"Bearer {mini['token']}"},
    )
    assert me.status_code == 200, me.text
    body = me.json()
    assert body["child_ar"] == 2.6
    assert body["source"] == "ar_auto"
    assert any(item["title"] == "ApiNear" for item in body["items"])


def test_admin_preview_endpoint(client: TestClient):
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002602")
    with get_session() as db:
        db.query(OperationSlot).delete()
        _book(db, "PreviewNear", 2.5, 3.5)
        _slot(db, mode="auto", window=0.5, limit=3)
        db.commit()
    r = client.get(
        f"/api/admin/operation-slots/home_recommend/preview?child_id={c['id']}", headers=h
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["child_ar"] == 2.6
    assert body["source"] == "ar_auto"
    assert any(item["title"] == "PreviewNear" for item in body["items"])


def test_auto_includes_legacy_single_value_ar(client: TestClient):
    """旧模板导入/存量书只有 ar_level（无区间）也必须能进 AR 推荐（2026-12-07 自检补强）。"""
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002630")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        db.query(OperationSlot).delete()
        legacy = Book(isbn=next_isbn(), title="LegacyAr", word_count=10, status=1, ar_level="2.8")
        db.add(legacy)
        db.flush()
        _slot(db, mode="auto", window=0.5, limit=1)
        db.commit()
        result = resolve_slot_books(db, child=child, limit=6)
        assert legacy.id in [b.id for b in result["books"]]
        assert result["source"] == "ar_auto"


def test_child_ar_out_of_range_reports_reason(client: TestClient):
    """老师误填超过书目最高档（6.9）的 AR 时，预览必须说清原因，而不是静默空推荐。"""
    h = _h(client)
    c = _child(client, h, ar="9.0", phone="13800002632")
    with get_session() as db:
        child = db.query(Child).filter(Child.id == c["id"]).first()
        db.query(OperationSlot).delete()
        _book(db, "OutOfRangeNear", 2.5, 3.5)
        _slot(db, mode="auto", window=0.5, limit=3)
        db.commit()
        result = resolve_slot_books(db, child=child, limit=6)
        assert result["child_ar"] is None
        assert result["reason"] == "child_ar_out_of_range"
        assert result["source"] == "fallback"


def test_admin_preview_shows_legacy_ar_value(client: TestClient):
    """预览里旧单值 AR 的书显示真实 AR（不能显示“待配置”）。"""
    h = _h(client)
    c = _child(client, h, ar="2.6", phone="13800002631")
    with get_session() as db:
        db.query(OperationSlot).delete()
        legacy = Book(
            isbn=next_isbn(), title="LegacyPreview", word_count=10, status=1, ar_level="2.8"
        )
        db.add(legacy)
        db.flush()
        _slot(db, mode="auto", window=0.5, limit=1)
        db.commit()
    r = client.get(
        f"/api/admin/operation-slots/home_recommend/preview?child_id={c['id']}", headers=h
    )
    assert r.status_code == 200, r.text
    hit = [item for item in r.json()["items"] if item["title"] == "LegacyPreview"]
    assert hit and hit[0]["ar_min"] == 2.8 and hit[0]["ar_max"] == 2.8


def test_slot_children_picker_requires_only_book_manage(client: TestClient):
    """运营位孩子选择器：轻量接口（id/姓名/AR），不要求 member.manage。"""
    h = _h(client)
    c = _child(client, h, ar="3.2", phone="13800002620")
    r = client.get("/api/admin/operation-slots/children?keyword=推荐", headers=h)
    assert r.status_code == 200, r.text
    rows = r.json()
    hit = [row for row in rows if row["id"] == c["id"]]
    assert hit and hit[0]["ar_level"] == "3.2"
