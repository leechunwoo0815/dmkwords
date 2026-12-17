# tests/unit/test_batch293_deferred_engineering_20261217.py — 批 293 后置工程项
"""上线前最终审查后置项（P2-10 / P2-11 / P3-01~06）的后端行为回归。

- P2-11：`/api/miniapp/enrollments` 下发 `activity_is_past`（与活动详情 `is_past` 同口径）；
- P3-06：订单/Quiz 幂等键作用域补业务维度（换孩子/换类型/换书不误重放，同作用域仍幂等）；
- P2-10：`test_batch290c` 的源码/权限断言改为真实 API 权限行为（staff 调超管接口 403）。
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta

import sqlalchemy as sa
from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.activity.models import Activity
from backend.domain.catalog.models import Book as BookModel
from backend.domain.growth.models import QuizAttempt
from backend.domain.identity.models import Order
from backend.domain.reading.models import ReadingProgress
from tests.unit.helpers import force_book_on, mp3_bytes
from tests.unit.test_batch268_idempotency_20261209 import _family, _h


def _make_finished_book(
    client: TestClient, h: dict, child: dict, mini: dict, isbn: str, title: str
) -> int:
    """给同一孩子造一本已完播 + 5 道题的书（与 test_batch268._finished_book 同口径）。"""
    book = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 2500},
        headers=h,
    )
    assert book.status_code == 200, book.text
    book_id = book.json()["id"]
    force_book_on(client, h, book_id)
    for _ in range(4):
        r = client.post(
            f"/api/admin/books/{book_id}/questions",
            json={
                "question_type": "single",
                "question_text": "Q?",
                "options": ["A", "B", "C", "D"],
                "answer": "A",
            },
            headers=h,
        )
        assert r.status_code == 200, r.text
    r = client.post(
        f"/api/admin/books/{book_id}/questions",
        json={
            "question_type": "boolean",
            "question_text": "Q5?",
            "options": ["对", "错"],
            "answer": "对",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"/api/admin/books/{book_id}/audio",
        files={"file": ("a.mp3", io.BytesIO(mp3_bytes(2)), "audio/mpeg")},
        headers=h,
    )
    assert r.status_code == 200, r.text
    with get_session() as db:
        row = db.query(BookModel).filter(BookModel.id == book_id).first()
        row.audio_duration_seconds = 600
        db.commit()
    r = client.post(
        "/api/miniapp/reading/progress",
        json={"child_id": child["id"], "book_id": book_id, "position": 10, "session_start": 0},
        headers=mini,
    )
    assert r.status_code == 200, r.text
    with get_session() as db:
        prog = (
            db.query(ReadingProgress)
            .filter(ReadingProgress.child_id == child["id"], ReadingProgress.book_id == book_id)
            .first()
        )
        prog.last_report_at = datetime.now() - timedelta(seconds=590)
        db.commit()
    r = client.post(
        "/api/miniapp/reading/progress",
        json={"child_id": child["id"], "book_id": book_id, "position": 600, "session_start": 10},
        headers=mini,
    )
    assert r.status_code == 200, r.text
    return book_id


def test_order_idempotency_scoped_by_child_and_type(client: TestClient):
    h = _h(client)
    p, c1, mini = _family(client, h, "13800029301")
    c2 = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "二孩"}, headers=h
    ).json()
    body = {"child_id": c1["id"], "order_type": "observation_fee", "client_request_id": "scope-k1"}

    first = client.post("/api/miniapp/orders", json=body, headers=mini)
    replay = client.post("/api/miniapp/orders", json=body, headers=mini)
    assert first.status_code == replay.status_code == 200, (first.text, replay.text)
    assert first.json()["id"] == replay.json()["id"], "同作用域同 key 必须仍重放原单"

    other_child = client.post(
        "/api/miniapp/orders",
        json={**body, "child_id": c2["id"]},
        headers=mini,
    )
    assert other_child.status_code == 200, other_child.text
    assert other_child.json()["id"] != first.json()["id"], "换孩子复用同 key 不得误重放旧单"

    other_type = client.post(
        "/api/miniapp/orders",
        json={"child_id": c1["id"], "order_type": "formal_fee", "client_request_id": "scope-k1"},
        headers=mini,
    )
    assert other_type.status_code == 200, other_type.text
    assert other_type.json()["id"] != first.json()["id"], "换订单类型复用同 key 不得误重放旧单"

    with get_session() as db:
        rows = (
            db.query(Order)
            .filter(Order.client_request_id == "scope-k1", Order.is_deleted == 0)
            .all()
        )
        assert len(rows) == 3, [(r.child_id, r.order_type, r.id) for r in rows]


def test_quiz_idempotency_scoped_by_book(client: TestClient):
    h = _h(client)
    _p, child, mini = _family(client, h, "13800029302")
    order = client.post(
        "/api/admin/orders",
        json={"child_id": child["id"], "order_type": "observation_fee"},
        headers=h,
    ).json()
    assert (
        client.post(
            f"/api/admin/orders/{order['id']}/confirm-payment",
            json={"pay_method": "scan"},
            headers=h,
        ).status_code
        == 200
    )
    b1 = _make_finished_book(client, h, child, mini, "9782930000001", "Scope Book 1")
    b2 = _make_finished_book(client, h, child, mini, "9782930000002", "Scope Book 2")
    answers = ["A", "A", "A", "A", "错"]

    r1 = client.post(
        f"/api/miniapp/quiz/{b1}/submit",
        json={"child_id": child["id"], "answers": answers, "client_request_id": "quiz-scope-k1"},
        headers=mini,
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["attempts_used"] == 1

    r2 = client.post(
        f"/api/miniapp/quiz/{b2}/submit",
        json={"child_id": child["id"], "answers": answers, "client_request_id": "quiz-scope-k1"},
        headers=mini,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["attempts_used"] == 1, "换书复用同 key 不得重放上一本的成绩（应新耗本书 1 次）"

    replay = client.post(
        f"/api/miniapp/quiz/{b2}/submit",
        json={"child_id": child["id"], "answers": answers, "client_request_id": "quiz-scope-k1"},
        headers=mini,
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["attempts_used"] == 1, "同一本书同 key 仍应重放"
    assert replay.json()["just_passed"] is False

    with get_session() as db:
        assert (
            db.query(QuizAttempt)
            .filter(
                QuizAttempt.child_id == child["id"],
                QuizAttempt.book_id == b1,
                QuizAttempt.is_deleted == 0,
            )
            .count()
            == 1
        )
        assert (
            db.query(QuizAttempt)
            .filter(
                QuizAttempt.child_id == child["id"],
                QuizAttempt.book_id == b2,
                QuizAttempt.is_deleted == 0,
            )
            .count()
            == 1
        )


def test_my_enrollments_reports_activity_is_past(client: TestClient):
    from tests.unit.test_wm9_activity import _mk_activity, _mk_child

    h = _h(client)
    child, mini = _mk_child(client, h, "13800029303", "跨期孩")
    upcoming = _mk_activity(client, h, quota=5, fee=0, hours_later=72, title="未来活动")
    past = _mk_activity(client, h, quota=5, fee=0, hours_later=72, title="已过活动")
    for act in (upcoming, past):
        r = client.post(
            f"/api/miniapp/activities/{act['id']}/enroll",
            json={"child_id": child["id"]},
            headers=mini,
        )
        assert r.status_code == 200, r.text
    with get_session() as db:
        row = db.query(Activity).filter(Activity.id == past["id"]).first()
        row.start_at = datetime.now() - timedelta(hours=48)
        db.commit()
    rows = client.get(
        "/api/miniapp/enrollments", params={"child_id": child["id"]}, headers=mini
    ).json()
    by_activity = {r["activity_id"]: r for r in rows}
    assert by_activity[past["id"]]["activity_is_past"] is True
    assert by_activity[upcoming["id"]]["activity_is_past"] is False


def test_idempotency_unique_index_scope_matches_models():
    with get_session() as db:
        insp = sa.inspect(db.get_bind())
        quiz_idx = {i["name"]: i["column_names"] for i in insp.get_indexes("quiz_attempts")}
        order_idx = {i["name"]: i["column_names"] for i in insp.get_indexes("orders")}
    assert quiz_idx.get("uq_quiz_client_request_book") == [
        "child_id",
        "book_id",
        "client_request_id",
    ]
    assert "uq_quiz_client_request" not in quiz_idx
    assert order_idx.get("uq_orders_client_request_scope") == [
        "parent_id",
        "child_id",
        "order_type",
        "client_request_id",
    ]
    assert "uq_orders_client_request" not in order_idx


def test_staff_cannot_use_superadmin_endpoints(client: TestClient, staff_headers):
    """P2-10（原 test_batch290c 源码断言）：超管/运维面接口由真实权限中间件拦截。"""
    assert client.get("/api/admin/dead-letters", headers=staff_headers).status_code == 403
    assert client.get("/api/admin/books/purge-preview", headers=staff_headers).status_code == 403
    assert (
        client.post(
            "/api/admin/orders/1/refund", json={"remark": "越权"}, headers=staff_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/admin/refund-requests/1/execute",
            json={"success": True},
            headers=staff_headers,
        ).status_code
        == 403
    )
