# tests/unit/test_file_manager_20261203.py — 运维「文件管理」：只读盘点 + 安全清理
"""甲方口径：运维要在一页里看清服务器上的图片/音频/备份/词典，**只读 + 孤儿回收**。

判据：
1. 分类映射：书目封面/活动封面/音频/凭证/回收站各归其位（`cover/activity/` 不能算书目封面）；
2. "谁在用"：被业务列引用的文件标 in_use + 关联对象；未引用的可筛成 orphan；
3. 安全：`/media/file` 只允许 uploads 内相对路径（`../` 攻击 404）；无 token 401；
4. 清理：只删 `uploads/.tmp-upload` 里超龄文件，新鲜文件与业务文件不动；
5. 总览：uploads 分类合计 = 文件数；系统目录（备份/词典/磁盘）字段齐全（不存在时为 0，不报错）。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings


def _admin(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _touch(path: Path, data: bytes = b"x", mtime_minutes_ago: int = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mtime_minutes_ago:
        ts = (datetime.now() - timedelta(minutes=mtime_minutes_ago)).timestamp()
        os.utime(path, (ts, ts))
    return path


@pytest.fixture()
def uploads(tmp_path, monkeypatch):
    root = tmp_path / "uploads"
    root.mkdir()
    monkeypatch.setattr(get_settings(), "UPLOADS_DIR", str(root))
    return root


def test_categories_reference_and_orphan_filter(client: TestClient, uploads: Path):
    h = _admin(client)
    _touch(uploads / "cover/9780/9780000000001_aaaa.jpg", b"book-cover")
    _touch(uploads / "cover/activity/1_bbbb.jpg", b"activity-cover")
    _touch(uploads / "book_audio/9780000000001/audio_cccc.mp3", b"audio")
    _touch(uploads / "voucher/DMK1_dddd.jpg", b"voucher")

    book = client.post(
        "/api/admin/books",
        json={"isbn": "9780000000001", "title": "文件管理样例", "word_count": 1000},
        headers=h,
    ).json()
    from backend.database import get_session
    from backend.domain.catalog.models import Book

    with get_session() as db:
        row = db.query(Book).filter(Book.id == book["id"]).first()
        row.cover_path = "cover/9780/9780000000001_aaaa.jpg"
        db.commit()

    storage = client.get("/api/admin/media/storage", headers=h).json()
    by_key = {c["key"]: c for c in storage["uploads"]["categories"]}
    assert by_key["book_cover"]["files"] == 1
    assert by_key["activity_cover"]["files"] == 1  # 不能被算进书目封面
    assert by_key["book_audio"]["files"] == 1
    assert by_key["voucher"]["files"] == 1

    covers = client.get(
        "/api/admin/media/files", params={"category": "book_cover"}, headers=h
    ).json()
    assert covers["total"] == 1
    item = covers["items"][0]
    assert item["referenced"] is True
    assert item["owner"] == "文件管理样例"

    in_use = client.get("/api/admin/media/files", params={"status": "in_use"}, headers=h).json()
    assert in_use["total"] == 1
    orphans = client.get("/api/admin/media/files", params={"status": "orphan"}, headers=h).json()
    assert orphans["total"] == 3  # 其余三个都没被引用
    assert all(not x["referenced"] for x in orphans["items"])


def test_file_endpoint_path_safety_and_auth(client: TestClient, uploads: Path):
    _touch(uploads / "cover/9780/x.jpg", b"\xff\xd8\xff\xe0fake-jpeg")
    h = _admin(client)

    ok = client.get("/api/admin/media/file", params={"path": "cover/9780/x.jpg"}, headers=h)
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("image/")

    bad = client.get("/api/admin/media/file", params={"path": "../backend/config.py"}, headers=h)
    assert bad.status_code == 404

    absolute = client.get("/api/admin/media/file", params={"path": "/etc/passwd"}, headers=h)
    assert absolute.status_code == 404

    assert (
        client.get("/api/admin/media/file", params={"path": "cover/9780/x.jpg"}).status_code == 401
    )


def test_tmp_clean_only_removes_aged_files(client: TestClient, uploads: Path):
    h = _admin(client)
    old = _touch(uploads / ".tmp-upload/audio-old.src", b"old", mtime_minutes_ago=120)
    fresh = _touch(uploads / ".tmp-upload/audio-new.src", b"new", mtime_minutes_ago=1)
    business = _touch(uploads / "cover/9780/keep.jpg", b"keep", mtime_minutes_ago=240)

    r = client.post("/api/admin/media/tmp/clean", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["removed"] == 1
    assert not old.exists()
    assert fresh.exists()
    assert business.exists()


def test_trash_category_lists_trashed_files(client: TestClient, uploads: Path):
    h = _admin(client)
    _touch(uploads / ".trash/20261203-120000/cover/9780/old.jpg", b"old")
    rows = client.get("/api/admin/media/files", params={"category": "trash"}, headers=h).json()
    assert rows["total"] == 1
    assert rows["items"][0]["rel_path"].startswith(".trash/")
