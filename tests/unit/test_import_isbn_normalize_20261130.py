# tests/unit/test_import_isbn_normalize_20261130.py — ISBN 统一清洗（第一百九十七批）
"""甲方反馈：Excel 里客户可能把 ISBN 写成 `'2000000000022`（Excel 文本标记/手输前缀），
或「ISBN 978-0-545-58288-9 (pbk)」、全角数字——要求后台统一"只保留有效 ISBN 字符"。

口径（只删不加）：全角→半角（NFKC）后**只保留 0-9 与 X**，删完长度必须仍是 10/13 位；
系统从不补数字，所以不会把垃圾洗成"看起来有效"的号（`12345` 洗完还是 5 位 → 行级报错）。
三条路径共用同一实现：`constants.clean_isbn`（create / update / Excel 导入）。
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.domain.catalog.constants import clean_isbn


def _h(client) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("'2000000000022", "2000000000022"),  # Excel 文本标记
        ("978-0-545-58288-9 (pbk)", "9780545582889"),  # 连字符 + 括注
        ("ISBN 9780545582889", "9780545582889"),  # 前缀
        ("９７８０５４５５８２８８９", "9780545582889"),  # 全角数字
        (" 978 0545 582889 ", "9780545582889"),  # 空白分隔
        ("978054558288X", "978054558288X"),  # 10 位校验位 X
        ("abc", ""),  # 没有可用字符
        ("12345", "12345"),  # 洗不出 10/13 位 → 由调用方判非法
    ],
)
def test_clean_isbn_strips_everything_but_isbn_chars(raw: str, want: str) -> None:
    assert clean_isbn(raw) == want


def test_create_api_accepts_prefixed_isbn(client: TestClient) -> None:
    """单本入库同样清洗：粘 `'2000000000022` 进来也能存成纯 ISBN。"""
    h = _h(client)
    r = client.post(
        "/api/admin/books",
        json={
            "isbn": "'2000000000022",
            "title": "带前缀的单本",
            "word_count": 100,
            "copy_count": 1,
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    assert r.json()["isbn"] == "2000000000022"


def test_import_normalizes_dirty_isbn_rows(client: TestClient) -> None:
    """Excel 导入：脏 ISBN 行照常入库（存成纯 ISBN），真正非法的行落行级错误，不整批失败。"""
    h = _h(client)
    wb = Workbook()
    ws = wb.active
    ws.append(["ISBN", "书名", "作者", "AR值", "总词数", "主题", "年级", "副本数量"])
    ws.append(["'2000000000022", "文本标记前缀", "", "", 500, "", "", 1])
    ws.append(["ISBN 978-0-545-58288-9 (pbk)", "带前缀与括注", "", "", 600, "", "", 1])
    ws.append(["９７８０５４５５８２９１０", "全角数字", "", "", 700, "", "", 1])
    ws.append(["12345", "洗不出来的短号", "", "", 800, "", "", 1])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    r = client.post(
        "/api/admin/books/import",
        files={"file": ("books.xlsx", buf, "application/octet-stream")},
        headers=h,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success_count"] == 3, body
    assert body["failed_count"] == 1, body
    assert "12345" in body["errors"][0] and "清洗后" not in body["errors"][0]

    # 三条都以纯 ISBN 落库（故意用三个不同 ISBN：同号行会走"加副本"而不是新建书目）
    for keyword, want in (
        ("文本标记前缀", "2000000000022"),
        ("带前缀与括注", "9780545582889"),
        ("全角数字", "9780545582910"),
    ):
        rows = client.get("/api/admin/books", params={"keyword": keyword}, headers=h).json()
        assert rows["total"] == 1, (keyword, rows)
        assert rows["items"][0]["isbn"] == want, (keyword, rows["items"][0]["isbn"])
