# tests/unit/test_batch252_reading_records_20261207.py — 批 252（甲方六条需求）
"""覆盖：
1. 蓝思→AR 对照（13 档全覆盖；920L-1120L 默认 6.4-6.9、可选 5.6-6.3）；
2. 逐书阅读记录接口（进度/完播 100%/有效词数/积分/测验）；
3. 阅读小结「本周/本月至今」区间（周一/1 号起，标签带“截至今日”）；
4. 管理端取消预约（原因必填、副本释放、通知家长、审计留痕）。
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.common.notification_models import Notification
from backend.database import get_session
from backend.domain.catalog.difficulty import (
    AR_BAND_LABELS,
    LEXILE_AR_OPTIONS,
    LEXILE_BAND_LABELS,
    LEXILE_TO_AR,
)
from backend.domain.catalog.models import BookCopy
from backend.domain.growth.models import PointLedger, QuizAttempt, WordsLedger
from backend.domain.growth.report_service import ReportService
from backend.domain.reading.models import ReadingProgress, Reservation
from backend.domain.reading.service import ReadingService
from tests.unit.helpers import force_book_on, mp3_bytes


def _h(client, username="admin"):
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _setup(client, h, phone="13800002520", isbn="9780545582520"):
    """会员孩子 + 押金 + 带音频的书 + 小程序 token（与 WM6 用例同链路）。"""
    p = client.post(
        "/api/admin/members/parents", json={"name": "家长252", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "阅读孩252"}, headers=h
    ).json()
    o = client.post(
        "/api/admin/orders", json={"child_id": c["id"], "order_type": "observation_fee"}, headers=h
    ).json()
    client.post(
        f"/api/admin/orders/{o['id']}/confirm-payment", json={"pay_method": "scan"}, headers=h
    )
    do = client.post(f"/api/admin/deposits/children/{c['id']}/orders", headers=h).json()
    client.post(
        f"/api/admin/orders/{do['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    book = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": "Dog Man 252", "word_count": 2500},
        headers=h,
    ).json()
    force_book_on(client, h, book["id"])
    client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("a.mp3", io.BytesIO(mp3_bytes(2)), "audio/mpeg")},
        headers=h,
    )
    from backend.domain.catalog.models import Book as BookModel

    with get_session() as db:
        b = db.query(BookModel).filter(BookModel.id == book["id"]).first()
        b.audio_duration_seconds = 100
        db.commit()
    r = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    assert r.status_code == 200, r.text
    return c, book, {"Authorization": f"Bearer {r.json()['token']}"}


# ---------- 1. 蓝思 → AR 对照 ----------


def test_lexile_to_ar_covers_all_13_bands():
    assert set(LEXILE_TO_AR) == set(LEXILE_BAND_LABELS)
    assert set(LEXILE_TO_AR.values()) <= set(AR_BAND_LABELS)
    assert set(LEXILE_AR_OPTIONS) == {"920L-1120L"}
    assert LEXILE_TO_AR["920L-1120L"] == "6.4-6.9"
    assert LEXILE_AR_OPTIONS["920L-1120L"] == ("5.6-6.3", "6.4-6.9")
    # 甲方确认过的两个关键行
    assert LEXILE_TO_AR["600L-850L"] == "2.5-3.5"
    assert LEXILE_TO_AR["BR70L-10L"] == "0-0.9"


# ---------- 2. 逐书阅读记录 ----------


def test_reading_records_aggregate_and_finished_is_100(client: TestClient):
    h = _h(client)
    child, book, mini = _setup(client, h)
    now = datetime.now()
    with get_session() as db:
        db.add(
            ReadingProgress(
                child_id=child["id"],
                book_id=book["id"],
                intervals="[[0,97]]",
                coverage_seconds=97,
                total_seconds=100,
                finished=1,
                finished_at=now,
                last_position=97,
                last_report_at=now,
                reading_minutes=100,
            )
        )
        db.add(
            WordsLedger(child_id=child["id"], book_id=book["id"], word_count=2500, source="quiz")
        )
        db.add(
            QuizAttempt(
                child_id=child["id"],
                book_id=book["id"],
                score=8,
                total_questions=10,
                passed=1,
                snapshot="[]",
                submitted_at=now,
            )
        )
        db.add(
            PointLedger(
                child_id=child["id"],
                points=20,
                reason_type="quiz_first_pass",
                detail="Dog Man 252",
                related_id=book["id"],
            )
        )
        db.commit()

    r = client.get(
        f"/api/miniapp/reading-records?child_id={child['id']}&page=1&page_size=20", headers=mini
    )
    assert r.status_code == 200, r.text
    rows = r.json()
    assert len(rows) == 1
    row = rows[0]
    assert row["book_id"] == book["id"]
    assert row["title"] == "Dog Man 252"
    assert row["finished"] is True
    # 2026-12-07 口径：读完就是 100%（不再出现 97%）
    assert row["progress_percent"] == 100
    assert row["words"] == 2500
    assert row["points"] == 20
    assert row["quiz"]["passed"] is True
    assert row["quiz"]["best_score"] == 8
    assert row["quiz"]["attempts"] == 1
    assert row["has_audio"] is True


def test_reading_record_best_score_uses_its_own_total(client: TestClient):
    """题库题数改过（5→3）时，最好成绩的分母必须是那一次的成绩，不能显示 4/3。"""
    h = _h(client)
    child, book, mini = _setup(client, h, phone="13800002523", isbn="9780545582523")
    now = datetime.now()
    with get_session() as db:
        db.add(
            ReadingProgress(
                child_id=child["id"],
                book_id=book["id"],
                intervals="[[0,50]]",
                coverage_seconds=50,
                total_seconds=100,
                finished=0,
                last_position=50,
                last_report_at=now,
                reading_minutes=50,
            )
        )
        db.add(
            QuizAttempt(
                child_id=child["id"],
                book_id=book["id"],
                score=4,
                total_questions=5,
                passed=1,
                snapshot="[]",
                submitted_at=now - timedelta(minutes=5),
            )
        )
        db.add(
            QuizAttempt(
                child_id=child["id"],
                book_id=book["id"],
                score=2,
                total_questions=3,
                passed=0,
                snapshot="[]",
                submitted_at=now,
            )
        )
        db.commit()

    r = client.get(
        f"/api/miniapp/reading-records?child_id={child['id']}&page=1&page_size=20", headers=mini
    )
    assert r.status_code == 200, r.text
    q = r.json()[0]["quiz"]
    assert q["attempts"] == 2
    assert q["best_score"] == 4
    assert q["total_questions"] == 5


def test_reading_records_rejects_other_parents_child(client: TestClient):
    h = _h(client)
    child, _book, _mini = _setup(client, h, phone="13800002521", isbn="9780545582521")
    p2 = client.post(
        "/api/admin/members/parents", json={"name": "别的家长", "phone": "13800002522"}, headers=h
    ).json()
    client.post(
        f"/api/admin/members/parents/{p2['id']}/children", json={"name": "别的孩子"}, headers=h
    )
    r2 = client.post("/api/miniapp/login", json={"phone": "13800002522", "code": "1234"})
    other = {"Authorization": f"Bearer {r2.json()['token']}"}
    r = client.get(f"/api/miniapp/reading-records?child_id={child['id']}", headers=other)
    assert r.status_code in (403, 422), r.text


# ---------- 3. 阅读小结本周/本月 ----------


def test_current_period_ranges_start_at_monday_and_first_day():
    svc = ReportService.__new__(ReportService)  # period_range 不用 db
    now = datetime.now()
    start, end, label = svc.period_range("weekly_current")
    assert start.date() == now.date() - timedelta(days=now.weekday())
    assert start.weekday() == 0
    assert end <= datetime.now() + timedelta(seconds=5)
    assert "截至今日" in label

    start_m, end_m, label_m = svc.period_range("monthly_current")
    assert start_m.day == 1
    assert start_m.month == now.month and start_m.year == now.year
    assert end_m <= datetime.now() + timedelta(seconds=5)
    assert "截至今日" in label_m


def test_finished_progress_view_is_100_percent():
    svc = ReadingService.__new__(ReadingService)
    from types import SimpleNamespace

    p = SimpleNamespace(
        coverage_seconds=97,
        total_seconds=100,
        finished=1,
        last_position=97,
        intervals="[[0,97]]",
        reading_minutes=100,
    )
    view = svc._progress_view(p)
    assert view["coverage_percent"] == 100.0
    # 未完播仍按真实覆盖（不虚报）
    p.finished = 0
    assert svc._progress_view(p)["coverage_percent"] == 97.0


# ---------- 4. 管理端取消预约 ----------


def test_admin_cancel_reservation_releases_copy_and_notifies(client: TestClient):
    h = _h(client)
    child, book, mini = _setup(client, h, phone="13800002530", isbn="9780545582530")
    r = client.post(
        "/api/miniapp/reservations",
        json={"child_id": child["id"], "book_id": book["id"]},
        headers=mini,
    )
    assert r.status_code == 200, r.text
    rid = r.json()["id"]

    # 原因必填
    empty = client.post(f"/api/admin/reservations/{rid}/cancel", json={"reason": " "}, headers=h)
    assert empty.status_code == 422, empty.text

    ok = client.post(
        f"/api/admin/reservations/{rid}/cancel",
        json={"reason": "家长临时不来"},
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == Reservation.STATUS_CANCELLED

    with get_session() as db:
        res = db.query(Reservation).filter(Reservation.id == rid).first()
        assert res.status == Reservation.STATUS_CANCELLED
        copy = db.query(BookCopy).filter(BookCopy.id == res.copy_id).first()
        assert copy.status == BookCopy.STATUS_AVAILABLE
        note = (
            db.query(Notification)
            .filter(
                Notification.scene == "reservation.cancelled",
                Notification.ref_type == "reservation",
                Notification.ref_id == str(rid),
                Notification.is_deleted == 0,
            )
            .first()
        )
        assert note is not None and "取消" in note.title

    # 再取消一次 → 状态不可取消
    again = client.post(
        f"/api/admin/reservations/{rid}/cancel", json={"reason": "再来一次"}, headers=h
    )
    assert again.status_code == 422, again.text


def test_admin_cancel_requires_borrow_permission(client: TestClient):
    h = _h(client)
    child, book, mini = _setup(client, h, phone="13800002531", isbn="9780545582531")
    rid = client.post(
        "/api/miniapp/reservations",
        json={"child_id": child["id"], "book_id": book["id"]},
        headers=mini,
    ).json()["id"]
    staff = _h(client, "staff01")
    r = client.post(
        f"/api/admin/reservations/{rid}/cancel", json={"reason": "馆员代取消"}, headers=staff
    )
    # 2026-12-08 审计 P2-09：原断言 `status_code < 500` 是假绿——"没权限被拒"和"居然成功"
    # 都算通过。按角色字典 staff01 **持有** borrow.operate（seed_admin.STAFF_PERMISSIONS），
    # 所以正确期望是 200，并且必须核实数据库状态真的变了（不是 200 但没动）。
    assert r.status_code == 200, r.text
    from backend.database import get_session
    from backend.domain.reading.models import Reservation

    with get_session() as db:
        row = db.query(Reservation).filter(Reservation.id == rid).first()
        assert row is not None and row.status == Reservation.STATUS_CANCELLED

    # 权限闸本身要生效：未登录一律 401（否则上面的 200 只能证明"接口是通的"）
    anon = client.post(f"/api/admin/reservations/{rid}/cancel", json={"reason": "未登录"})
    assert anon.status_code == 401
