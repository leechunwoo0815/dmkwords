# tests/unit/test_c31_c34.py — WM2 复测增强（C31-C34 后端契约）
import io

from fastapi.testclient import TestClient

from tests.unit.helpers import mp3_bytes, next_isbn


def _h(client, username="admin"):
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _create_book(client, h, **over) -> dict:
    # 第一百九十七批：ISBN 必填（默认给一个进程内唯一的合法 ISBN）
    body = {
        "isbn": next_isbn(),
        "title": "Test Book",
        "word_count": 1000,
        "copy_count": 1,
        "author": "A",
    }
    body.update(over)
    resp = client.post("/api/admin/books", json=body, headers=h)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_update_book_add_isbn(client: TestClient):
    """C34 口径迁移（第一百九十七批）：无 ISBN 已不能建档，改为验"改号"这一半。

    原用例剧情是"无 ISBN 先建 → 之后补 ISBN、内部编号保留"。甲方 2026-11-30 定稿
    「ISBN 必须有，不能自动生成」后，第一步就 422，剧情不成立；这里保留原用例名，
    验新口径下仍然成立的部分：**已有 ISBN 可改成另一个合法 ISBN，且内部编号仍为空**。
    """
    h = _h(client)
    book = _create_book(client, h, isbn="9780545582001", title="No ISBN Yet")
    assert book["internal_code"] is None  # 有 ISBN ⇒ 无内部编号
    resp = client.put(
        f"/api/admin/books/{book['id']}",
        json={
            "isbn": "9780545582889",
            "title": "No ISBN Yet",
            "author": "A",
            "word_count": 1000,
            "ar_level": None,
            "topic": "",
            "grade": "",
            "description": None,
        },
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["isbn"] == "9780545582889"
    assert data["internal_code"] is None
    assert data["question_count"] == 0


def test_update_book_isbn_unique_and_format(client: TestClient):
    """C34：ISBN 后补/修改需校验唯一性与格式。"""
    h = _h(client)
    _create_book(client, h, isbn="9781111111111", title="B1")
    b2 = _create_book(client, h, title="B2")
    # 与 b1 重复
    resp = client.put(
        f"/api/admin/books/{b2['id']}",
        json={
            "isbn": "9781111111111",
            "title": "B2",
            "author": "A",
            "word_count": 1000,
            "ar_level": None,
            "topic": "",
            "grade": "",
            "description": None,
        },
        headers=h,
    )
    assert resp.status_code == 409
    # 格式错误
    resp = client.put(
        f"/api/admin/books/{b2['id']}",
        json={
            "isbn": "bad-isbn",
            "title": "B2",
            "author": "A",
            "word_count": 1000,
            "ar_level": None,
            "topic": "",
            "grade": "",
            "description": None,
        },
        headers=h,
    )
    assert resp.status_code == 422


def test_search_by_internal_code_and_isbn(client: TestClient):
    """C33：搜索支持内部编号与 ISBN。"""
    h = _h(client)
    book = _create_book(client, h, title="Searchable")
    internal = book["internal_code"]
    # 按内部编号搜
    resp = client.get("/api/admin/books", params={"keyword": internal}, headers=h)
    assert resp.status_code == 200
    assert any(b["id"] == book["id"] for b in resp.json()["items"])
    # 后补 ISBN 再按 ISBN 搜
    client.put(
        f"/api/admin/books/{book['id']}",
        json={
            "isbn": "9782222222222",
            "title": "Searchable",
            "author": "A",
            "word_count": 1000,
            "ar_level": None,
            "topic": "",
            "grade": "",
            "description": None,
        },
        headers=h,
    )
    resp = client.get("/api/admin/books", params={"keyword": "9782222222222"}, headers=h)
    assert any(b["id"] == book["id"] for b in resp.json()["items"])


def test_list_and_detail_include_question_count(client: TestClient):
    """C32：列表与详情返回测验题数量。"""
    h = _h(client)
    book = _create_book(client, h, title="With Questions")
    for i in range(2):
        resp = client.post(
            f"/api/admin/books/{book['id']}/questions",
            json={
                "question_type": "single",
                "question_text": f"Q{i}?",
                "options": ["A", "B", "C", "D"],
                "answer": "A",
            },
            headers=h,
        )
        assert resp.status_code == 200
    resp = client.get("/api/admin/books", headers=h)
    item = next(b for b in resp.json()["items"] if b["id"] == book["id"])
    assert item["question_count"] == 2
    resp = client.get(f"/api/admin/books/{book['id']}", headers=h)
    assert resp.json()["question_count"] == 2


def test_delete_book_success(client: TestClient):
    """C32/C35：书目可删除，删除后列表不再出现，且 uploads 中媒体文件被清理。"""
    import os

    from PIL import Image

    from backend.config import get_settings

    h = _h(client)
    book = _create_book(client, h, title="To Delete")

    # 上传封面
    img = Image.new("RGB", (10, 10), color="red")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    resp = client.post(
        f"/api/admin/books/{book['id']}/cover",
        files={"file": ("x.jpg", buf, "image/jpeg")},
        headers=h,
    )
    assert resp.status_code == 200
    cover_path = resp.json()["cover_path"]

    # 上传音频
    audio = mp3_bytes(2)
    resp = client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("a.mp3", io.BytesIO(audio), "audio/mpeg")},
        headers=h,
    )
    assert resp.status_code == 200
    audio_path = resp.json()["audio_path"]

    root = os.path.abspath(get_settings().UPLOADS_DIR)
    cover_full = os.path.abspath(os.path.join(root, cover_path))
    audio_full = os.path.abspath(os.path.join(root, audio_path))
    assert os.path.isfile(cover_full)
    assert os.path.isfile(audio_full)

    # 删除书目
    resp = client.delete(f"/api/admin/books/{book['id']}", headers=h)
    assert resp.status_code == 200
    resp = client.get("/api/admin/books", headers=h)
    assert not any(b["id"] == book["id"] for b in resp.json()["items"])

    # 2026-12-05（B-13）：软删可逆 → 删除**不再**物理删媒体，文件必须原地保留。
    # 断言方向反转但强度不减：文件不在 = 恢复后必是坏链接，直接判红。
    assert os.path.isfile(cover_full), "软删后封面文件必须保留（否则恢复成坏链接）"
    assert os.path.isfile(audio_full), "软删后音频文件必须保留（否则恢复成坏链接）"


def test_cover_media_endpoint_returns_file(client: TestClient):
    """C31/C25：封面媒体端点可正常返回图片（大图预览前置条件）。"""
    from PIL import Image

    h = _h(client)
    book = _create_book(client, h, title="Cover Media")
    # 生成一张真实 10x10 RGB 图并转为 JPG
    img = Image.new("RGB", (10, 10), color="red")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    resp = client.post(
        f"/api/admin/books/{book['id']}/cover",
        files={"file": ("x.jpg", buf, "image/jpeg")},
        headers=h,
    )
    assert resp.status_code == 200
    resp = client.get(
        f"/api/admin/books/{book['id']}/cover-media?token={h['Authorization'].split()[1]}"
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/jpeg"


def test_batch_delete_books(client: TestClient):
    """F2：批量删除书目；成功后列表不再出现，失败项返回原因。"""
    h = _h(client)
    b1 = _create_book(client, h, title="Batch A")
    b2 = _create_book(client, h, title="Batch B")
    resp = client.post(
        "/api/admin/books/batch-delete",
        json={"ids": [b1["id"], b2["id"]]},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] == 2, data
    assert data["failed"] == 0, data
    resp = client.get("/api/admin/books", headers=h)
    ids = {b["id"] for b in resp.json()["items"]}
    assert b1["id"] not in ids
    assert b2["id"] not in ids


def test_filter_no_cover_no_audio_quiz_incomplete(client: TestClient):
    """F3：列表支持未传封面/未传音频/测验未录满 5 道筛选。"""
    h = _h(client)
    b_cover = _create_book(client, h, title="Has Cover")
    b_audio = _create_book(client, h, title="Has Audio")
    b_quiz = _create_book(client, h, title="Has Quiz")
    b_empty = _create_book(client, h, title="Empty Book")

    # 给 b_cover 传封面
    from PIL import Image

    img = Image.new("RGB", (10, 10), color="blue")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    assert (
        client.post(
            f"/api/admin/books/{b_cover['id']}/cover",
            files={"file": ("x.jpg", buf, "image/jpeg")},
            headers=h,
        ).status_code
        == 200
    )

    # 给 b_audio 传音频
    audio = mp3_bytes(2)
    assert (
        client.post(
            f"/api/admin/books/{b_audio['id']}/audio",
            files={"file": ("a.mp3", io.BytesIO(audio), "audio/mpeg")},
            headers=h,
        ).status_code
        == 200
    )

    # 给 b_quiz 录 5 道题
    for i in range(5):
        assert (
            client.post(
                f"/api/admin/books/{b_quiz['id']}/questions",
                json={
                    "question_type": "single",
                    "question_text": f"Q{i}?",
                    "options": ["A", "B", "C", "D"],
                    "answer": "A",
                },
                headers=h,
            ).status_code
            == 200
        )

    # 未传封面筛选
    resp = client.get("/api/admin/books", params={"no_cover": True}, headers=h)
    ids = {b["id"] for b in resp.json()["items"]}
    assert b_empty["id"] in ids
    assert b_audio["id"] in ids
    assert b_quiz["id"] in ids
    assert b_cover["id"] not in ids

    # 未传音频筛选
    resp = client.get("/api/admin/books", params={"no_audio": True}, headers=h)
    ids = {b["id"] for b in resp.json()["items"]}
    assert b_empty["id"] in ids
    assert b_cover["id"] in ids
    assert b_quiz["id"] in ids
    assert b_audio["id"] not in ids

    # 测验未满 5 道筛选
    resp = client.get("/api/admin/books", params={"quiz_incomplete": True}, headers=h)
    ids = {b["id"] for b in resp.json()["items"]}
    assert b_empty["id"] in ids
    assert b_cover["id"] in ids
    assert b_audio["id"] in ids
    assert b_quiz["id"] not in ids


def test_reupload_media_creates_new_path_and_removes_old(client: TestClient):
    """重传封面/音频应生成新文件路径（URL 换新，浏览器缓存失效）并删除旧文件。"""
    import os

    from PIL import Image

    from backend.config import get_settings

    h = _h(client)
    book = _create_book(client, h, title="Reupload Media")

    # 第一次上传封面
    img = Image.new("RGB", (10, 10), color="red")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    resp1 = client.post(
        f"/api/admin/books/{book['id']}/cover",
        files={"file": ("x.jpg", buf, "image/jpeg")},
        headers=h,
    )
    assert resp1.status_code == 200
    path1 = resp1.json()["cover_path"]

    # 第二次上传封面（不同内容）
    img2 = Image.new("RGB", (10, 10), color="blue")
    buf2 = io.BytesIO()
    img2.save(buf2, format="JPEG")
    buf2.seek(0)
    resp2 = client.post(
        f"/api/admin/books/{book['id']}/cover",
        files={"file": ("y.jpg", buf2, "image/jpeg")},
        headers=h,
    )
    assert resp2.status_code == 200
    path2 = resp2.json()["cover_path"]
    assert path1 != path2

    root = os.path.abspath(get_settings().UPLOADS_DIR)
    assert not os.path.isfile(os.path.join(root, path1)), "旧封面文件应被删除"
    assert os.path.isfile(os.path.join(root, path2))

    # 第一次上传音频
    audio1 = mp3_bytes(2)
    r1 = client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("a.mp3", io.BytesIO(audio1), "audio/mpeg")},
        headers=h,
    )
    assert r1.status_code == 200
    ap1 = r1.json()["audio_path"]

    # 第二次上传音频（时长不同）
    audio2 = mp3_bytes(4)
    r2 = client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("b.mp3", io.BytesIO(audio2), "audio/mpeg")},
        headers=h,
    )
    assert r2.status_code == 200
    ap2 = r2.json()["audio_path"]
    assert ap1 != ap2
    assert not os.path.isfile(os.path.join(root, ap1)), "旧音频文件应被删除"
    assert os.path.isfile(os.path.join(root, ap2))
