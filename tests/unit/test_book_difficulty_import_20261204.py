# tests/unit/test_book_difficulty_import_20261204.py — AR 档位 + 蓝思 + 导入表头识别
"""客户 3000 本录书（2026-12-04 新需求）的判据。

四条口径：
1. AR 是 8 个离散档位（0-0.9/1-2.4/…/6.4-6.9），新模板导入必须落在表内档位；
2. 蓝思是 13 个档位、互相重叠，BR 前缀记负值（BR70L-10L → -70 ~ 10）；
3. 旧 8 列文件仍可导，单值 AR（3.5）沿用旧规则（不能因为改模板把历史文件打死）；
4. 主题只收 8 个标准值（填「科普」整行报错，不是静默入库）。
"""

from __future__ import annotations

import io
from decimal import Decimal

from fastapi.testclient import TestClient
from openpyxl import Workbook

from backend.domain.catalog.difficulty import (
    clean_lexile,
    find_ar_band,
    find_lexile_band,
    parse_lexile,
)
from tests.unit.helpers import next_isbn

NEW_HEADERS = ["ISBN", "书名", "作者", "AR范围", "蓝思值", "总词数", "主题", "适读阶段", "副本数"]
OLD_HEADERS = ["ISBN", "书名*", "作者", "AR值", "词数*", "主题", "适读阶段", "副本数"]


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _xlsx(headers: list[str], rows: list[list]) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _import(client: TestClient, headers: list[str], rows: list[list]) -> dict:
    r = client.post(
        "/api/admin/books/import",
        files={
            "file": (
                "books.xlsx",
                _xlsx(headers, rows),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        headers=_h(client),
    )
    assert r.status_code == 200, r.text
    return r.json()


def _book(client: TestClient, isbn: str) -> dict:
    r = client.get("/api/admin/books", params={"keyword": isbn}, headers=_h(client))
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    match = [b for b in items if b["isbn"] == isbn]
    assert match, f"未找到刚导入的书 {isbn}: {items}"
    return match[0]


# ---------- 解析器（唯一实现） ----------


def test_parse_lexile_br_and_prefixes():
    assert parse_lexile("BR70L-10L") == (-70, 10)
    assert parse_lexile("br70l–10l") == (-70, 10)  # 小写 + en dash 也要认
    assert parse_lexile("BR40L-160L") == (-40, 160)
    assert parse_lexile("200L") == (200, 200)
    assert parse_lexile("AD200L-300L") == (200, 300)
    assert parse_lexile("约200L") is None
    assert clean_lexile(" br70l～10l ") == "BR70L-10L"


def test_band_lookup_is_exact():
    assert find_ar_band("0-0.9") == (Decimal("0.0"), Decimal("0.9"))
    assert find_ar_band("0-1.5") is None  # 空隙/非表内档位
    assert find_lexile_band("300L-450L") == (300, 450)
    assert find_lexile_band("200L") is None


# ---------- 新模板导入 ----------


def test_new_template_imports_ar_band_and_lexile(client: TestClient):
    isbn = next_isbn()
    body = _import(
        client,
        NEW_HEADERS,
        [[isbn, "Band Book", "Auth", "0-0.9", "BR70L-10L", 120, "自然认知", "3-4岁（幼儿园）", 1]],
    )
    assert body["success_count"] == 1, body
    book = _book(client, isbn)
    assert float(book["ar_min"]) == 0.0
    assert float(book["ar_max"]) == 0.9
    assert book["ar_level"] is None  # 新书不再填单值
    assert book["lexile"] == "BR70L-10L"
    assert book["lexile_min"] == -70
    assert book["lexile_max"] == 10
    assert book["lexile_status"] == 0


def test_new_template_rejects_ar_outside_bands(client: TestClient):
    body = _import(
        client,
        NEW_HEADERS,
        [[next_isbn(), "Bad AR", "", "0-1.5", "", 100, "", "", 1]],
    )
    assert body["success_count"] == 0
    assert body["failed_count"] == 1
    assert "8 档" in body["errors"][0]
    assert "0-0.9" in body["errors"][0]


def test_new_template_rejects_lexile_outside_bands(client: TestClient):
    body = _import(
        client,
        NEW_HEADERS,
        [[next_isbn(), "Bad Lexile", "", "", "200L", 100, "", "", 1]],
    )
    assert body["success_count"] == 0
    assert "13 档" in body["errors"][0]
    assert "300L-450L" in body["errors"][0]


def test_topic_outside_whitelist_is_row_error(client: TestClient):
    body = _import(
        client,
        NEW_HEADERS,
        [[next_isbn(), "Bad Topic", "", "", "", 100, "科普", "", 1]],
    )
    assert body["success_count"] == 0
    assert "主题不在标准值内" in body["errors"][0]
    assert "科普百科" in body["errors"][0]


def test_empty_ar_and_lexile_are_allowed(client: TestClient):
    isbn = next_isbn()
    body = _import(client, NEW_HEADERS, [[isbn, "No Difficulty", "", "", "", 100, "", "", 1]])
    assert body["success_count"] == 1, body
    book = _book(client, isbn)
    assert book["ar_min"] is None and book["ar_max"] is None
    assert book["lexile"] is None
    assert book["lexile_status"] == 0


# ---------- 蓝思自动带 AR（2026-12-07 批 253） ----------


def test_lexile_only_derives_ar(client: TestClient):
    """运营只选蓝思，AR 列留空 → 按对照表自动带入（530L-810L → 2.5-3.5）。"""
    isbn = next_isbn()
    body = _import(
        client,
        NEW_HEADERS,
        [[isbn, "Auto AR", "Auth", "", "530L-810L", 120, "", "", 1]],
    )
    assert body["success_count"] == 1, body
    book = _book(client, isbn)
    assert float(book["ar_min"]) == 2.5 and float(book["ar_max"]) == 3.5
    assert book["lexile"] == "530L-810L"


def test_920_band_requires_explicit_ar_choice(client: TestClient):
    """920L-1120L 跨两个 AR → 留空必须报错，并告诉运营有哪些选项。"""
    body = _import(
        client,
        NEW_HEADERS,
        [[next_isbn(), "920 no AR", "", "", "920L-1120L", 120, "", "", 1]],
    )
    assert body["success_count"] == 0
    assert "跨两个 AR" in body["errors"][0]
    assert "5.6-6.3" in body["errors"][0] and "6.4-6.9" in body["errors"][0]


def test_920_band_accepts_either_ar(client: TestClient):
    isbn = next_isbn()
    body = _import(
        client,
        NEW_HEADERS,
        [[isbn, "920 with AR", "", "5.6-6.3", "920L-1120L", 120, "", "", 1]],
    )
    assert body["success_count"] == 1, body
    book = _book(client, isbn)
    assert float(book["ar_min"]) == 5.6 and float(book["ar_max"]) == 6.3


def test_ar_and_lexile_mismatch_is_row_error(client: TestClient):
    """两个都填但不匹配 → 整行失败（不静默入库错误难度）。"""
    body = _import(
        client,
        NEW_HEADERS,
        [[next_isbn(), "Mismatch", "", "0-0.9", "530L-810L", 120, "", "", 1]],
    )
    assert body["success_count"] == 0
    assert "不匹配" in body["errors"][0]
    assert "2.5-3.5" in body["errors"][0]


# ---------- 旧文件兼容 ----------


def test_old_eight_column_file_still_imports_single_ar(client: TestClient):
    isbn = next_isbn()
    body = _import(
        client,
        OLD_HEADERS,
        [[isbn, "Legacy Book", "Auth", "3.5", 800, "", "7-8岁（小学低年级）", 1]],
    )
    assert body["success_count"] == 1, body
    book = _book(client, isbn)
    assert book["ar_level"] == "3.5"  # 旧规则：单值落 ar_level
    assert book["ar_min"] is None and book["ar_max"] is None


# ---------- 单本录入（后台逃生通道） ----------


def _create(client: TestClient, **over) -> tuple[int, dict]:
    payload = {
        "isbn": next_isbn(),
        "title": "API Book",
        "author": "A",
        "word_count": 100,
        "copy_count": 1,
    }
    payload.update(over)
    r = client.post("/api/admin/books", json=payload, headers=_h(client))
    return r.status_code, (
        r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    )


def test_single_create_accepts_band_and_lexile(client: TestClient):
    status, body = _create(client, ar_min=0, ar_max=0.9, lexile="br70l-10l", topic="自然认知")
    assert status == 200, body
    assert body["ar_level"] is None
    assert float(body["ar_min"]) == 0.0 and float(body["ar_max"]) == 0.9
    assert body["lexile"] == "BR70L-10L"
    assert body["lexile_min"] == -70 and body["lexile_max"] == 10


def test_single_create_allows_custom_range(client: TestClient):
    status, body = _create(client, ar_min=0.1, ar_max=0.8)
    assert status == 200, body
    assert float(body["ar_min"]) == 0.1


def test_single_create_rejects_reversed_range(client: TestClient):
    status, body = _create(client, ar_min=3.0, ar_max=1.0)
    assert status == 422, body


def test_single_create_keeps_unparseable_lexile_with_status(client: TestClient):
    status, body = _create(client, lexile="约200L")
    assert status == 200, body
    assert body["lexile_status"] == 1
    assert body["lexile_min"] is None and body["lexile_max"] is None


# ---------- B-27：ISBN 编辑不可清空（2026-12-04 验收发现） ----------


def test_update_without_isbn_keeps_original(client: TestClient):
    """`isbn` 未提供 = 不修改；此前 null 会被当成“清空”直接置 None。"""
    status, created = _create(client)
    assert status == 200, created
    original = created["isbn"]
    r = client.put(
        f"/api/admin/books/{created['id']}",
        json={"title": "Renamed", "author": "", "word_count": 100},
        headers=_h(client),
    )
    assert r.status_code == 200, r.text
    assert r.json()["isbn"] == original


def test_update_with_empty_isbn_is_rejected(client: TestClient):
    status, created = _create(client)
    assert status == 200, created
    r = client.put(
        f"/api/admin/books/{created['id']}",
        json={"isbn": "", "title": "Renamed", "author": "", "word_count": 100},
        headers=_h(client),
    )
    assert r.status_code == 422, r.text
    assert "ISBN" in r.text
