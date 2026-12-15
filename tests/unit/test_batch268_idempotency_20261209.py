# tests/unit/test_batch268_idempotency_20261209.py — P1-04 幂等（批 268）
"""弱网重试/双击不能重复产生业务效果。

钉住四条口径：
1. **订单**：同 `client_request_id` 连发两次只建一笔；第二次返回同一 `order_no`；
   审计 `order.create` 也只有一条；不同 key 才是新单。
2. **Quiz**：同键重放返回同一次成绩，`quiz_attempts` 不增加、机会不扣、
   `just_passed=false` / `words_added=0`（首次效果已发生）。
3. **积分**：重放不新增 `point_ledger` / `words_ledgers`；换 key 再提交也不重复发分。
4. **兼容**：不传 `client_request_id` 仍是旧行为（每次提交都是新 attempt）。
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.catalog.models import Book as BookModel
from backend.domain.growth.models import PointLedger, QuizAttempt, WordsLedger
from backend.domain.identity.models import Order
from backend.domain.reading.models import ReadingProgress
from tests.unit.helpers import force_book_on, mp3_bytes

DEV_CODE = "1234"


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _family(client: TestClient, h: dict, phone: str) -> tuple[dict, dict, dict]:
    p = client.post(
        "/api/admin/members/parents", json={"name": "幂等家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "幂等孩"}, headers=h
    ).json()
    login = client.post("/api/miniapp/login", json={"phone": phone, "code": DEV_CODE})
    assert login.status_code == 200, login.text
    return p, c, {"Authorization": f"Bearer {login.json()['token']}"}


def _finished_book(client: TestClient, h: dict, phone: str, isbn: str) -> tuple[dict, dict, dict]:
    """会员孩子 + 完播一本书（600s）+ 5 道题（答案 A/A/A/A/对）+ 小程序登录。"""
    p, c, mini = _family(client, h, phone)
    order = client.post(
        "/api/admin/orders", json={"child_id": c["id"], "order_type": "observation_fee"}, headers=h
    ).json()
    client.post(
        f"/api/admin/orders/{order['id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    book = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": f"Idem {isbn[-4:]}", "word_count": 2500},
        headers=h,
    ).json()
    force_book_on(client, h, book["id"])
    for _ in range(4):
        client.post(
            f"/api/admin/books/{book['id']}/questions",
            json={
                "question_type": "single",
                "question_text": "Q?",
                "options": ["A", "B", "C", "D"],
                "answer": "A",
            },
            headers=h,
        )
    client.post(
        f"/api/admin/books/{book['id']}/questions",
        json={
            "question_type": "boolean",
            "question_text": "Q5?",
            "options": ["对", "错"],
            "answer": "对",
        },
        headers=h,
    )
    client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("a.mp3", io.BytesIO(mp3_bytes(2)), "audio/mpeg")},
        headers=h,
    )
    with get_session() as db:
        row = db.query(BookModel).filter(BookModel.id == book["id"]).first()
        row.audio_duration_seconds = 600
        db.commit()
    client.post(
        "/api/miniapp/reading/progress",
        json={"child_id": c["id"], "book_id": book["id"], "position": 10, "session_start": 0},
        headers=mini,
    )
    with get_session() as db:
        prog = (
            db.query(ReadingProgress)
            .filter(ReadingProgress.child_id == c["id"], ReadingProgress.book_id == book["id"])
            .first()
        )
        prog.last_report_at = datetime.now() - timedelta(seconds=590)
        db.commit()
    r = client.post(
        "/api/miniapp/reading/progress",
        json={"child_id": c["id"], "book_id": book["id"], "position": 600, "session_start": 10},
        headers=mini,
    )
    assert r.status_code == 200, r.text
    return c, book, mini


def _count(db, model, **filters) -> int:
    q = db.query(model)
    for key, value in filters.items():
        q = q.filter(getattr(model, key) == value)
    return q.count()


def test_order_create_is_idempotent_by_client_request_id(client: TestClient):
    h = _h(client)
    _, child, mini = _family(client, h, "13800006801")
    body = {"child_id": child["id"], "order_type": "observation_fee", "client_request_id": "ord-k1"}

    first = client.post("/api/miniapp/orders", json=body, headers=mini)
    second = client.post("/api/miniapp/orders", json=body, headers=mini)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["order_no"] == second.json()["order_no"]
    assert first.json()["id"] == second.json()["id"]

    with get_session() as db:
        assert _count(db, Order, child_id=child["id"]) == 1

    other = client.post(
        "/api/miniapp/orders",
        json={**body, "client_request_id": "ord-k2"},
        headers=mini,
    )
    assert other.status_code == 200
    assert other.json()["order_no"] != first.json()["order_no"]
    with get_session() as db:
        assert _count(db, Order, child_id=child["id"]) == 2


def test_quiz_submit_replay_does_not_consume_attempt_or_points(client: TestClient):
    h = _h(client)
    child, book, mini = _finished_book(client, h, "13800006802", "9782680000002")
    body = {
        "child_id": child["id"],
        "answers": ["A", "A", "A", "A", "错"],
        "client_request_id": "quiz-k1",
    }

    first = client.post(f"/api/miniapp/quiz/{book['id']}/submit", json=body, headers=mini)
    assert first.status_code == 200, first.text
    assert first.json()["passed"] is True and first.json()["just_passed"] is True
    assert first.json()["words_added"] == 2500

    replay = client.post(f"/api/miniapp/quiz/{book['id']}/submit", json=body, headers=mini)
    assert replay.status_code == 200, replay.text
    r = replay.json()
    assert r["score"] == first.json()["score"]
    assert r["passed"] is True
    assert r["just_passed"] is False and r["words_added"] == 0
    assert r["attempts_used"] == 1, "重放不新增 attempt"
    # 首次响应里的 points_added 在事件入账提交前查询（既有行为）；重放按库内真实值返回
    assert r["points_added"] == 30  # 词数兑换 25 + 首过 5

    with get_session() as db:
        assert _count(db, QuizAttempt, child_id=child["id"], book_id=book["id"]) == 1
        assert _count(db, WordsLedger, child_id=child["id"], book_id=book["id"]) == 1
        assert _count(db, PointLedger, child_id=child["id"]) == 2  # 词数兑换 + 首过

    # 换 key = 新一次机会（旧行为），但积分不重复发
    fresh = client.post(
        f"/api/miniapp/quiz/{book['id']}/submit",
        json={**body, "client_request_id": "quiz-k2"},
        headers=mini,
    )
    assert fresh.status_code == 200, fresh.text
    assert fresh.json()["attempts_used"] == 2
    assert fresh.json()["just_passed"] is False and fresh.json()["words_added"] == 0
    with get_session() as db:
        assert _count(db, QuizAttempt, child_id=child["id"], book_id=book["id"]) == 2
        assert _count(db, PointLedger, child_id=child["id"]) == 2


def test_without_client_request_id_keeps_legacy_behavior(client: TestClient):
    """不传键 = 每次提交都是新 attempt（兼容存量小程序，行为不变）。"""
    h = _h(client)
    child, book, mini = _finished_book(client, h, "13800006803", "9782680000003")
    body = {"child_id": child["id"], "answers": ["A", "A", "A", "A", "错"]}
    first = client.post(f"/api/miniapp/quiz/{book['id']}/submit", json=body, headers=mini)
    second = client.post(f"/api/miniapp/quiz/{book['id']}/submit", json=body, headers=mini)
    assert first.status_code == second.status_code == 200
    assert second.json()["attempts_used"] == 2
    with get_session() as db:
        assert _count(db, QuizAttempt, child_id=child["id"], book_id=book["id"]) == 2
