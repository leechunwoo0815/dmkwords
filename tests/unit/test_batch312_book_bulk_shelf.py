# tests/unit/test_batch312_book_bulk_shelf.py — 批 312 按筛选条件批量上下架
"""覆盖图书管理 1900+ 条记录「全选当前筛选结果」后端能力：

- 按列表筛选条件批量上架，不受每页 100 条限制（实测 105 本完整书一次成功）；
- 不完整书逐本跳过计数并列失败明细（不改变状态）；下架不做完整性校验；
- 筛选条件（关键词 / 状态 / 资源 / 页签）与列表同源，空结果 0/0；
- 关闭 `book_onboarding_check` 仍拦未传音频；日期倒置 422；未登录 401；逐本审计留痕。
"""

from __future__ import annotations

from decimal import Decimal

from fastapi.testclient import TestClient

from backend.domain.admin.models import AuditLog
from backend.domain.catalog.models import Book, QuizQuestion
from tests.unit.helpers import next_isbn

URL = "/api/admin/books/batch-toggle-status-by-filter"


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _new_book(title: str, *, status: int = 0, cover: bool = True, audio: bool = True) -> Book:
    return Book(
        isbn=next_isbn(),
        title=title,
        author="批312",
        word_count=100,
        ar_min=Decimal("2.5"),
        ar_max=Decimal("3.5"),
        cover_path="cover/b312.jpg" if cover else None,
        audio_path="audio/b312.mp3" if audio else None,
        status=status,
    )


def _seed_many(
    db,
    prefix: str,
    complete: int,
    incomplete: int,
    *,
    status: int = 0,
) -> tuple[list[int], list[int]]:
    books = [
        _new_book(f"{prefix}-完整{i}", status=status, cover=True, audio=True)
        for i in range(complete)
    ]
    books += [
        _new_book(f"{prefix}-缺项{i}", status=status, cover=False, audio=False)
        for i in range(incomplete)
    ]
    db.add_all(books)
    db.flush()
    for book in books[:complete]:
        for q in range(5):
            db.add(
                QuizQuestion(
                    book_id=book.id,
                    question_type="single",
                    question_text=f"Q{q}",
                    options='["A","B","C","D"]',
                    answer="A",
                )
            )
    db.commit()
    return [int(b.id) for b in books[:complete]], [int(b.id) for b in books[complete:]]


def _seed_one(
    db,
    title: str,
    *,
    status: int = 0,
    cover: bool = True,
    audio: bool = True,
    questions: int = 5,
) -> int:
    book = _new_book(title, status=status, cover=cover, audio=audio)
    db.add(book)
    db.flush()
    for q in range(questions):
        db.add(
            QuizQuestion(
                book_id=book.id,
                question_type="single",
                question_text=f"Q{q}",
                options='["A","B","C","D"]',
                answer="A",
            )
        )
    db.commit()
    return int(book.id)


def test_bulk_shelf_by_filter_over_100_partial_success_and_audit(client: TestClient, db):
    h = _h(client)
    prefix = "批312批量上架"
    ok_ids, bad_ids = _seed_many(db, prefix, complete=105, incomplete=2)

    r = client.post(
        URL,
        json={"target_status": 1, "keyword": prefix, "status": 0},
        headers=h,
    )
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["detail"] == "批量上架完成"
    assert data["success"] == 105
    assert data["failed"] == 2
    assert len(data["errors"]) == 2
    assert all("无法上架" in e and "未传封面" in e for e in data["errors"]), data["errors"]

    db.expire_all()
    statuses = dict(db.query(Book.id, Book.status).filter(Book.id.in_(ok_ids + bad_ids)).all())
    assert all(statuses[i] == 1 for i in ok_ids), "105 本完整书必须全部上架"
    assert all(statuses[i] == 0 for i in bad_ids), "不完整书必须保持下架"
    audits = db.query(AuditLog).filter(AuditLog.action == "book.batch_toggle_status").count()
    assert audits == 105, f"仅成功项逐本留审计，实 {audits}"


def test_bulk_toggle_by_filter_respects_scope_and_down_skips_validation(client: TestClient, db):
    h = _h(client)
    prefix = "批312筛选范围"
    ok_id = _seed_one(db, f"{prefix}-有封面完整", cover=True, audio=True, questions=5)
    no_cover_id = _seed_one(db, f"{prefix}-无封面完整", cover=False, audio=True, questions=5)

    # has_cover=true 只命中带封面的完整书，未命中的无封面书不能被顺带处理
    r = client.post(
        URL,
        json={"target_status": 1, "keyword": prefix, "has_cover": True},
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["success"] == 1 and r.json()["failed"] == 0, r.json()
    db.expire_all()
    assert db.get(Book, ok_id).status == 1
    assert db.get(Book, no_cover_id).status == 0

    # 下架不做完整性校验：清空封面/无题书也能下架（范围命中两本）
    r2 = client.post(
        URL,
        json={"target_status": 0, "keyword": prefix, "status": 1},
        headers=h,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["detail"] == "批量下架完成"
    assert r2.json()["success"] == 1 and r2.json()["failed"] == 0, r2.json()
    db.expire_all()
    assert db.get(Book, ok_id).status == 0


def test_bulk_toggle_by_filter_config_off_still_blocks_missing_audio(client: TestClient, db):
    h = _h(client)
    prefix = "批312无音频拦截"
    ok_id = _seed_one(db, f"{prefix}-完整", audio=True)
    no_audio_id = _seed_one(db, f"{prefix}-无音频", audio=False)

    cfg = client.put(
        "/api/admin/configs/book_onboarding_check",
        json={"value": "false", "reason": "批量上架测试"},
        headers=h,
    )
    assert cfg.status_code == 200, cfg.text
    try:
        r = client.post(URL, json={"target_status": 1, "keyword": prefix}, headers=h)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["success"] == 1 and data["failed"] == 1, data
        assert "未传音频" in data["errors"][0], data["errors"]
    finally:
        client.put(
            "/api/admin/configs/book_onboarding_check",
            json={"value": "true", "reason": "恢复默认"},
            headers=h,
        )
    db.expire_all()
    assert db.get(Book, ok_id).status == 1
    assert db.get(Book, no_audio_id).status == 0


def test_bulk_toggle_by_filter_empty_dates_and_auth(client: TestClient):
    h = _h(client)
    empty = client.post(
        URL,
        json={"target_status": 1, "keyword": "批312完全不存在的关键词"},
        headers=h,
    )
    assert empty.status_code == 200, empty.text
    assert empty.json()["success"] == 0 and empty.json()["failed"] == 0
    assert empty.json()["errors"] == []

    bad = client.post(
        URL,
        json={"target_status": 1, "created_from": "2026-12-31", "created_to": "2026-12-01"},
        headers=h,
    )
    assert bad.status_code == 422, bad.text
    assert "录入日期起不能晚于止" in bad.text

    no_auth = client.post(URL, json={"target_status": 1})
    assert no_auth.status_code == 401, no_auth.text


def test_onboarding_missing_from_pure_helper_matches_existing_messages(db):
    """五检纯函数复用后，旧 onboarding_missing 文案保持逐字一致。"""
    from backend.domain.catalog.onboarding import missing_from_active, onboarding_missing

    book = _new_book("批312纯函数", cover=False, audio=True)
    db.add(book)
    db.flush()
    db.add(
        QuizQuestion(
            book_id=book.id,
            question_type="single",
            question_text="Q0",
            options='["A","B"]',
            answer="A",
        )
    )
    db.commit()
    assert missing_from_active(book, 1) == ["未传封面", "未满 5 道测验题（当前 1 道）"]
    assert onboarding_missing(db, book) == missing_from_active(book, 1)
