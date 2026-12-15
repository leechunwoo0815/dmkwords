# tests/unit/test_book_restore_20261205.py — B-13：书目软删恢复
"""外部审查 B-13（P2）：软删后管理端无法恢复、文案写"删除后不可恢复"，一人公司误删只能写 SQL。

本文件钉住七条口径：
1. **软删可逆**：删除不再物理删封面/音频（审计 detail `media_retained=true`），文件仍在；
2. 「已删除」筛选与计数同口径（`counts.deleted` 与列表 total 一致）；
3. 恢复后回到**下架**（恢复 ≠ 上架）、回到正常列表、审计 `book.restore`；
4. 仅超管：staff 403；未删除 409；不存在 404；
5. 媒体诚实：文件不在了就清空字段并记 `missing_media`（不给坏链接）；
6. 恢复不扩散媒体字段（`missing_media` 只进审计 detail），前端据 `cover_path/audio_path`
   是否为空提示重传；**B-47（批 267）例外**：`inherited_copies` 是专家要求的强制核对清单，
   只在复活/恢复响应填充（见 `test_batch267_inherited_copies_20261209.py`）；
7. **同 ISBN 重建复活与恢复同口径**：文件在就保留路径、文件没了才清空
   （两条路径共用 `catalog/revival.clear_missing_media`，不允许一边说"在"一边说"不在"）。

唯一占用冲突分支（同 ISBN/内部编号）**无法在测试里构造**：`books.isbn` 与 `internal_code` 都是
数据库级唯一索引，连软删行也占值——要造冲突只能先 DROP 索引（会污染共享测试库）。
该分支保留为防御性代码（历史数据/手工改库可能破坏唯一性），不在用例里假装覆盖。
"""

from __future__ import annotations

import json
import os

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.catalog.models import Book


def _book(client: TestClient, h: dict, isbn: str, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def _list(client: TestClient, h: dict, **params) -> dict:
    r = client.get("/api/admin/books", params={"page_size": 100, **params}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _write_upload(rel: str) -> str:
    """在测试 uploads 目录造一个真实文件，返回相对路径。"""
    root = get_settings().UPLOADS_DIR
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write("x")
    return rel


def _set_media(book_id: int, cover: str | None = None, audio: str | None = None) -> None:
    with get_session() as db:
        row = db.get(Book, book_id)
        if cover is not None:
            row.cover_path = cover
        if audio is not None:
            row.audio_path = audio
        db.commit()


def _delete(client: TestClient, h: dict, book_id: int) -> None:
    r = client.delete(f"/api/admin/books/{book_id}", headers=h)
    assert r.status_code == 200, r.text


def _restore(client: TestClient, h: dict, book_id: int):
    return client.post(f"/api/admin/books/{book_id}/restore", headers=h)


# ---------- 1. 删除保留媒体 ----------


def test_delete_keeps_media_files_and_audits_flag(client: TestClient, admin_headers: dict):
    h = admin_headers
    book = _book(client, h, "9780000004001", "软删保留媒体")
    rel = _write_upload("cover/9780/keep.jpg")
    _set_media(book["id"], cover=rel)

    _delete(client, h, book["id"])
    assert os.path.isfile(os.path.join(get_settings().UPLOADS_DIR, rel)), "软删不许物理删媒体"

    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == "book.delete", AuditLog.target_id == str(book["id"]))
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert row is not None
    assert json.loads(row.detail)["media_retained"] is True


# ---------- 2. 已删除筛选与计数 ----------


def test_deleted_filter_and_counts(client: TestClient, admin_headers: dict):
    h = admin_headers
    keep = _book(client, h, "9780000004011", "保留的书")
    gone = _book(client, h, "9780000004012", "已删的书")
    _delete(client, h, gone["id"])

    deleted = _list(client, h, deleted=True)
    ids = [row["id"] for row in deleted["items"]]
    assert gone["id"] in ids and keep["id"] not in ids
    assert deleted["counts"]["deleted"] == deleted["total"]

    normal = _list(client, h)
    normal_ids = [row["id"] for row in normal["items"]]
    assert keep["id"] in normal_ids and gone["id"] not in normal_ids


# ---------- 3. 恢复 ----------


def test_restore_returns_off_shelf_and_audited(client: TestClient, admin_headers: dict):
    h = admin_headers
    book = _book(client, h, "9780000004021", "待恢复书")
    _delete(client, h, book["id"])

    r = _restore(client, h, book["id"])
    assert r.status_code == 200, r.text
    restored = r.json()
    assert restored["status"] == 0, "恢复 ≠ 上架"
    assert book["id"] in [row["id"] for row in _list(client, h)["items"]]
    assert book["id"] not in [row["id"] for row in _list(client, h, deleted=True)["items"]]

    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == "book.restore", AuditLog.target_id == str(book["id"]))
            .first()
        )
    assert row is not None and "恢复" in row.reason


def test_restore_requires_super_admin(client: TestClient, admin_headers: dict, staff_headers: dict):
    book = _book(client, admin_headers, "9780000004031", "专员不能恢复")
    _delete(client, admin_headers, book["id"])
    r = _restore(client, staff_headers, book["id"])
    assert r.status_code == 403, r.text
    assert "超级管理员" in r.text


def test_restore_rejects_alive_and_unknown(client: TestClient, admin_headers: dict):
    h = admin_headers
    alive = _book(client, h, "9780000004041", "没删的书")
    r = _restore(client, h, alive["id"])
    assert r.status_code == 409
    assert "无需恢复" in r.text

    assert _restore(client, h, 99999999).status_code == 404


# ---------- 5. 媒体诚实 ----------


def test_restore_clears_missing_media(client: TestClient, admin_headers: dict):
    """历史删除曾物理删文件：恢复时必须清空坏链接并记 missing_media。"""
    h = admin_headers
    book = _book(client, h, "9780000004051", "媒体已丢的书")
    rel = _write_upload("cover/9780/gone.jpg")
    _set_media(book["id"], cover=rel, audio=rel)
    _delete(client, h, book["id"])
    os.remove(os.path.join(get_settings().UPLOADS_DIR, rel))

    r = _restore(client, h, book["id"])
    assert r.status_code == 200, r.text
    assert r.json()["cover_path"] is None
    assert r.json()["audio_path"] is None

    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == "book.restore", AuditLog.target_id == str(book["id"]))
            .first()
        )
    detail = json.loads(row.detail)
    assert set(detail["missing_media"]) == {"cover", "audio"}


def test_restore_keeps_existing_media(client: TestClient, admin_headers: dict):
    h = admin_headers
    book = _book(client, h, "9780000004061", "媒体还在的书")
    rel = _write_upload("cover/9780/here.jpg")
    _set_media(book["id"], cover=rel)
    _delete(client, h, book["id"])

    r = _restore(client, h, book["id"])
    assert r.status_code == 200, r.text
    assert r.json()["cover_path"] == rel


# ---------- 6. 同 ISBN 重建（复活）与恢复同口径 ----------


def _recreate(client: TestClient, h: dict, isbn: str, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()


def test_same_isbn_recreate_keeps_media_when_file_present(client: TestClient, admin_headers: dict):
    """软删保留媒体后，同 ISBN 重建复活**不该**把还在的封面清掉（同一本书，路径仍有效）。"""
    h = admin_headers
    book = _book(client, h, "9780000004071", "复活保留媒体")
    rel = _write_upload("cover/9780/revive.jpg")
    _set_media(book["id"], cover=rel)
    _delete(client, h, book["id"])

    again = _recreate(client, h, "9780000004071", "复活保留媒体·重入库")
    assert again["id"] == book["id"], "同 ISBN 必须复活原行"
    assert again["cover_path"] == rel, "文件还在就不许清空（否则运营被迫重传）"


def test_same_isbn_recreate_clears_media_when_file_gone(client: TestClient, admin_headers: dict):
    """B-13 之前删除会物理删文件：历史软删行复活时必须清空坏链接。"""
    h = admin_headers
    book = _book(client, h, "9780000004081", "复活清理坏链接")
    rel = _write_upload("cover/9780/revive-gone.jpg")
    _set_media(book["id"], cover=rel, audio=rel)
    _delete(client, h, book["id"])
    os.remove(os.path.join(get_settings().UPLOADS_DIR, rel))

    again = _recreate(client, h, "9780000004081", "复活清理坏链接·重入库")
    assert again["cover_path"] is None
    assert again["audio_path"] is None
