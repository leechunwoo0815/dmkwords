# tests/unit/test_batch275_deleted_books_20261210.py — 已删除图书批量（批 275）
"""甲方 2026-12-10：已删除页只能一本本恢复/永久删除；没有删除时间可筛。

本文件钉住六条口径：
1. 删除写 `deleted_at`、恢复清空；历史行由迁移回填（不为空）；
2. 已删除列表可按删除日期区间与关键词筛；
3. 批量恢复逐本给结果（已恢复/冲突都有原因）；
4. 批量永久删除：干净书删掉、有历史书跳过并给原因（**不整批失败**）；
5. 清空只清可删的：错误确认词 422；正确时只删可删的、其余列原因；
6. 批量删除有汇总审计 `book.purge_batch`（每本另有 `book.purge`）。
"""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.catalog.models import Book
from backend.domain.reading.models import CheckIn, Favorite, ReadingProgress, Vocabulary


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _book(client: TestClient, h: dict, isbn: str, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000, "copy_count": 1},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _delete(client: TestClient, h: dict, book_id: int) -> None:
    r = client.delete(f"/api/admin/books/{book_id}", headers=h)
    assert r.status_code == 200, r.text


def test_delete_sets_deleted_at_and_restore_clears(client: TestClient):
    h = _h(client)
    book = _book(client, h, "9780000000701", "删除时间测试")
    _delete(client, h, book["id"])

    with get_session() as db:
        row = db.get(Book, book["id"])
        assert row.is_deleted == 1
        assert row.deleted_at is not None, "删除必须写 deleted_at（用于已删除页筛选/排序）"
        stamp = row.deleted_at.date()

    # 已删除列表能按今天筛到，且返回 deleted_at
    r = client.get(
        "/api/admin/books?deleted=true&deleted_from="
        + date.today().isoformat()
        + "&deleted_to="
        + date.today().isoformat(),
        headers=h,
    )
    assert r.status_code == 200, r.text
    hit = [x for x in r.json()["items"] if x["id"] == book["id"]]
    assert hit and hit[0]["deleted_at"] is not None
    assert stamp == date.today()

    # 恢复后清空
    assert client.post(f"/api/admin/books/{book['id']}/restore", headers=h).status_code == 200
    with get_session() as db:
        row = db.get(Book, book["id"])
        assert row.is_deleted == 0 and row.deleted_at is None


def test_deleted_list_keyword_and_date_range(client: TestClient):
    h = _h(client)
    b1 = _book(client, h, "9780000000702", "区间内的书")
    b2 = _book(client, h, "9780000000703", "区间外的书")
    _delete(client, h, b1["id"])
    _delete(client, h, b2["id"])

    r = client.get("/api/admin/books?deleted=true&keyword=区间内", headers=h)
    assert [x["id"] for x in r.json()["items"]] == [b1["id"]]

    r = client.get("/api/admin/books?deleted=true&deleted_to=2020-01-01", headers=h)
    assert r.json()["total"] == 0

    bad = client.get(
        "/api/admin/books?deleted=true&deleted_from=2026-12-10&deleted_to=2026-12-01", headers=h
    )
    assert bad.status_code == 422


def test_batch_restore_reports_each_item(client: TestClient):
    h = _h(client)
    b1 = _book(client, h, "9780000000704", "批量恢复A")
    b2 = _book(client, h, "9780000000705", "批量恢复B")
    _delete(client, h, b1["id"])
    _delete(client, h, b2["id"])

    r = client.post(
        "/api/admin/books/batch-restore", json={"ids": [b1["id"], b2["id"], 999999]}, headers=h
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] == 2 and body["failed"] == 1
    ok_ids = {i["id"] for i in body["items"] if i["ok"]}
    assert ok_ids == {b1["id"], b2["id"]}
    missing = [i for i in body["items"] if not i["ok"]][0]
    assert missing["id"] == 999999 and missing["reason"]


def test_batch_purge_skips_books_with_history(client: TestClient):
    h = _h(client)
    clean = _book(client, h, "9780000000706", "干净书")
    dirty = _book(client, h, "9780000000707", "有阅读记录的书")
    _delete(client, h, clean["id"])
    _delete(client, h, dirty["id"])
    # 造一条阅读进度 → 该书不允许物理删（历史指向 book_id）
    with get_session() as db:
        db.add(
            ReadingProgress(
                child_id=1,
                book_id=dirty["id"],
                intervals="[]",
                coverage_seconds=0,
                total_seconds=0,
                last_position=0,
            )
        )
        db.commit()

    r = client.post(
        "/api/admin/books/batch-purge",
        json={"ids": [clean["id"], dirty["id"]], "reason": "清理无效书目"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] == 1 and body["failed"] == 1, body
    blocked = [i for i in body["items"] if not i["ok"]][0]
    assert blocked["id"] == dirty["id"] and "历史" in blocked["reason"]

    with get_session() as db:
        assert db.get(Book, clean["id"]) is None, "干净书应被物理删除"
        assert db.get(Book, dirty["id"]) is not None, "有历史的书必须保留"
        batch_log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "book.purge_batch")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert batch_log is not None, "批量删除必须留汇总审计"
        assert db.query(AuditLog).filter(AuditLog.action == "book.purge").count() >= 1


def test_purge_deletable_requires_confirm_and_only_clean(client: TestClient):
    h = _h(client)
    clean = _book(client, h, "9780000000708", "可删的书")
    dirty = _book(client, h, "9780000000709", "有历史不可删")
    _delete(client, h, clean["id"])
    _delete(client, h, dirty["id"])
    with get_session() as db:
        db.add(
            ReadingProgress(
                child_id=1,
                book_id=dirty["id"],
                intervals="[]",
                coverage_seconds=0,
                total_seconds=0,
                last_position=0,
            )
        )
        db.commit()

    preview = client.get("/api/admin/books/purge-preview", headers=h)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert data["total_deleted"] >= 2
    assert data["deletable"] >= 1 and data["blocked"] >= 1

    bad = client.post(
        "/api/admin/books/purge-deletable",
        json={"reason": "清空", "confirm_text": "清空吧"},
        headers=h,
    )
    assert bad.status_code == 422

    ok = client.post(
        "/api/admin/books/purge-deletable",
        json={"reason": "清空", "confirm_text": "清空"},
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    with get_session() as db:
        assert db.get(Book, clean["id"]) is None
        assert db.get(Book, dirty["id"]) is not None


def test_batch_purge_and_restore_require_superadmin(
    client: TestClient, admin_headers: dict, staff_headers: dict
):
    """批量恢复/永久删除/清空与单本入口同权限：staff 一律 403（不能靠 UI 隐藏兜底）。"""
    assert client.get("/api/admin/books/purge-preview", headers=staff_headers).status_code == 403
    assert (
        client.post(
            "/api/admin/books/batch-restore", json={"ids": [1]}, headers=staff_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/admin/books/batch-purge",
            json={"ids": [1], "reason": "越权测试"},
            headers=staff_headers,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/admin/books/purge-deletable",
            json={"reason": "越权测试", "confirm_text": "清空"},
            headers=staff_headers,
        ).status_code
        == 403
    )
    # 超管仍可预览
    assert client.get("/api/admin/books/purge-preview", headers=admin_headers).status_code == 200


def test_purge_blocks_checkin_favorite_vocabulary(client: TestClient):
    """复验（2026-12-11）：打卡/收藏/生词本也按 book_id 引用，不能留下孤儿行。"""
    h = _h(client)
    book = _book(client, h, "9780000000710", "有打卡收藏生词的书")
    _delete(client, h, book["id"])
    with get_session() as db:
        db.add(CheckIn(child_id=987654, book_id=book["id"], checkin_date=date.today()))
        db.add(Favorite(child_id=987654, book_id=book["id"]))
        db.add(Vocabulary(child_id=987654, word="orphancheck", book_id=book["id"]))
        db.commit()

    r = client.post(
        "/api/admin/books/batch-purge",
        json={"ids": [book["id"]], "reason": "复验"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] == 0 and body["failed"] == 1
    reason = body["items"][0]["reason"]
    assert "打卡" in reason and "收藏" in reason and "生词本" in reason
    with get_session() as db:
        assert db.get(Book, book["id"]) is not None, "有引用的书必须保留"
