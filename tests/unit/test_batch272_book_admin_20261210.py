# tests/unit/test_batch272_book_admin_20261210.py — 批 272 图书管理四项
"""① 录入日期区间筛选；② 批量导出（含筛选与页脚）；③ 永久删除（仅干净书目）；④ 封面/音频 zip 导入。"""

from __future__ import annotations

import io
import time
import zipfile
from datetime import datetime

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.catalog.models import Book, BookCopy, QuizQuestion
from backend.domain.growth.models import QuizAttempt


def _h(client: TestClient, username="admin") -> dict:
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _book(client, h, isbn: str, title: str, copies: int = 1) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000, "copy_count": copies},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _set_created(book_id: int, when: datetime) -> None:
    with get_session() as db:
        book = db.get(Book, book_id)
        book.create_time = when
        db.commit()


def test_created_date_range_filter_and_export(client: TestClient):
    h = _h(client)
    b1 = _book(client, h, "9782720000001", "区间一月")
    b2 = _book(client, h, "9782720000002", "区间二月")
    b3 = _book(client, h, "9782720000003", "区间三月")
    _set_created(b1["id"], datetime(2026, 12, 1, 9, 0, 0))
    _set_created(b2["id"], datetime(2026, 12, 5, 23, 59, 0))
    _set_created(b3["id"], datetime(2026, 12, 10, 0, 1, 0))

    r = client.get(
        "/api/admin/books",
        params={"created_from": "2026-12-04", "created_to": "2026-12-06"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    ids = [x["id"] for x in r.json()["items"]]
    assert ids == [b2["id"]], ids

    bad = client.get(
        "/api/admin/books",
        params={"created_from": "2026-12-10", "created_to": "2026-12-01"},
        headers=h,
    )
    assert bad.status_code == 422

    out = client.get(
        "/api/admin/books/export",
        params={"created_from": "2026-12-04", "created_to": "2026-12-06"},
        headers=h,
    )
    assert out.status_code == 200, out.text
    assert "spreadsheetml" in out.headers["content-type"]
    wb = load_workbook(io.BytesIO(out.content))
    ws = wb.active
    values = [str(c.value or "") for row in ws.iter_rows() for c in row]
    assert any("区间二月" in v for v in values)
    assert not any("区间一月" in v for v in values)
    assert any("筛选条件" in v for v in values), "导出必须带页脚"

    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == "book.export")
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert row is not None


def test_purge_requires_clean_book_and_super_admin(client: TestClient):
    h = _h(client)
    staff = _h(client, "staff01")
    book = _book(client, h, "9782720000011", "待永久删除", copies=2)
    client.post(
        f"/api/admin/books/{book['id']}/questions",
        json={
            "question_type": "boolean",
            "question_text": "Q?",
            "options": ["对", "错"],
            "answer": "对",
        },
        headers=h,
    )
    client.delete(f"/api/admin/books/{book['id']}", headers=h)

    denied = client.post(
        f"/api/admin/books/{book['id']}/purge",
        json={"reason": "导入错误"},
        headers=staff,
    )
    assert denied.status_code == 403

    ok = client.post(
        f"/api/admin/books/{book['id']}/purge",
        json={"reason": "导入错误"},
        headers=h,
    )
    assert ok.status_code == 200, ok.text
    with get_session() as db:
        assert db.get(Book, book["id"]) is None
        assert db.query(BookCopy).filter(BookCopy.book_id == book["id"]).count() == 0
        assert db.query(QuizQuestion).filter(QuizQuestion.book_id == book["id"]).count() == 0
        audit = (
            db.query(AuditLog)
            .filter(AuditLog.action == "book.purge")
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert audit is not None and "导入错误" in audit.reason

    # 有历史（测验提交）→ 拒绝
    kept = _book(client, h, "9782720000012", "有历史不能删")
    with get_session() as db:
        db.add(
            QuizAttempt(
                child_id=1,
                book_id=kept["id"],
                score=3,
                total_questions=5,
                passed=1,
                snapshot="[]",
            )
        )
        db.commit()
    client.delete(f"/api/admin/books/{kept['id']}", headers=h)
    refused = client.post(
        f"/api/admin/books/{kept['id']}/purge",
        json={"reason": "试用"},
        headers=h,
    )
    assert refused.status_code == 409
    assert "历史记录" in refused.text


def _png() -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (400, 600), (30, 60, 90)).save(buf, "PNG")
    return buf.getvalue()


def test_media_import_zip_job_and_latest(client: TestClient):
    h = _h(client)
    matched = _book(client, h, "9782720000021", "有封面")
    _book(client, h, "9782720000022", "无素材")

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("9782720000021/cover.png", _png())
        zf.writestr("9782720000022/readme.txt", "no media")
        zf.writestr("0000000000000/cover.png", _png())
    r = client.post(
        "/api/admin/books/media-import",
        files={"file": ("books.zip", buf.getvalue(), "application/zip")},
        headers=h,
    )
    assert r.status_code == 200, r.text
    job_id = r.json()["id"]

    latest = None
    for _ in range(100):
        latest = client.get(f"/api/admin/books/media-import/{job_id}", headers=h).json()
        if latest["status"] in ("done", "failed", "cancelled"):
            break
        time.sleep(0.1)
    assert latest and latest["status"] == "done", latest
    assert latest["total"] == 3
    assert latest["succeeded"] == 1
    assert latest["skipped"] == 2
    assert latest["heartbeat_at"], "必须有心跳供前端判断卡死"

    cover = client.get(f"/api/admin/books/{matched['id']}", headers=h).json()["cover_path"]
    assert cover, "封面应已写入"

    recent = client.get("/api/admin/books/media-import/latest", headers=h)
    assert recent.status_code == 200
    assert recent.json()["id"] == job_id
