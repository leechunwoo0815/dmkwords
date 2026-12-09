# tests/unit/test_book_band_filters_20261204.py — N3/N4 难度档位筛选与档位下发
"""客户 3000 本录书的检索需求（甲方 2026-12-04 裁决）：

- **AR 精确**：8 档互不重叠，选中某档 = 书的有效范围整段落在该档内；
- **蓝思重叠**：13 档互相重叠，选中某档 = 书带与该带有交集（BR 档是负值）；
- **蓝思待配置**：`lexile` 为空的单独一档（Tab 计数 + 列表都同一口径）；
- **档位后端下发**：前端/小程序不许再抄常量，档位清单只能来自 `GET /api/admin/books/difficulty-options`；
- **新书兼容**：215 之后新书只写 `ar_min/ar_max`、不写 `ar_level`——AR 待配置判定与小程序的
  AR 区间筛选都必须走"有效范围"（否则新书会被当成"无难度"从筛选里整体漏掉）。

本文件钉的正是这几条，包括两条**会静默漏书**的回归：`ar_pending` 旧口径 `CAST(ar_level)`。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.domain.catalog.book_filters import options_payload
from backend.domain.catalog.difficulty import AR_BANDS, LEXILE_BANDS
from tests.unit.helpers import force_book_on


def _book(client: TestClient, h: dict, **kw) -> dict:
    payload = {
        "isbn": kw.pop("isbn"),
        "title": kw.pop("title"),
        "word_count": kw.pop("word_count", 1000),
        **kw,
    }
    r = client.post("/api/admin/books", json=payload, headers=h)
    assert r.status_code == 200, r.text
    book = r.json()
    force_book_on(client, h, book["id"])  # R-30：新书默认下架，小程序可见性用例需上架
    return book


def _ids(client: TestClient, h: dict, **params) -> list[int]:
    r = client.get("/api/admin/books", params={"page_size": 100, **params}, headers=h)
    assert r.status_code == 200, r.text
    return [row["id"] for row in r.json()["items"]]


def test_difficulty_options_endpoint_is_the_only_source(client: TestClient, admin_headers: dict):
    r = client.get("/api/admin/books/difficulty-options", headers=admin_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert [b["value"] for b in data["ar_bands"]] == [b[0] for b in AR_BANDS]
    assert [b["value"] for b in data["lexile_bands"]] == [b[0] for b in LEXILE_BANDS]
    assert len(data["ar_bands"]) == 8
    assert len(data["lexile_bands"]) == 13
    # BR 档必须是负值（"BR = 低于 0L"），下界 -70；并带出自动 AR（2026-12-07）
    first = data["lexile_bands"][0]
    assert (first["value"], first["min"], first["max"]) == ("BR70L-10L", -70.0, 10.0)
    assert first["ar_band"] == "0-0.9" and first["ar_options"] == ["0-0.9"]
    # 920L-1120L 是唯一跨两个 AR 的档（甲方原表两行都有）
    top = data["lexile_bands"][-1]
    assert top["ar_band"] == "6.4-6.9"
    assert top["ar_options"] == ["5.6-6.3", "6.4-6.9"]
    # 后端下发与 difficulty.py 单一来源一致（不是另抄一份常量）
    assert data["ar_bands"] == options_payload()["ar_bands"]
    assert data["lexile_bands"] == options_payload()["lexile_bands"]


def test_options_requires_admin_token(client: TestClient):
    assert client.get("/api/admin/books/difficulty-options").status_code == 401


def test_ar_band_is_exact_band(client: TestClient, admin_headers: dict):
    h = admin_headers
    mid = _book(client, h, isbn="9780000000101", title="AR 2.5-3.5", ar_min="2.5", ar_max="3.5")
    low = _book(client, h, isbn="9780000000102", title="AR 1-2.4", ar_min="1.0", ar_max="2.4")

    assert _ids(client, h, ar_band="2.5-3.5") == [mid["id"]]
    assert _ids(client, h, ar_band="1-2.4") == [low["id"]]
    assert _ids(client, h, ar_band="0-0.9") == []
    # 表外档位不猜：忽略条件而不是"筛出全部"（假筛选比筛不出来更危险）
    assert low["id"] in _ids(client, h, ar_band="9.9-99")


def test_ar_band_matches_legacy_single_value(client: TestClient, admin_headers: dict):
    """存量只有 ar_level 的书按"落在档内"命中（惰性兼容，不改库）。"""
    legacy = _book(client, admin_headers, isbn="9780000000103", title="AR 2.0 单值", ar_level="2.0")
    assert _ids(client, admin_headers, ar_band="1-2.4") == [legacy["id"]]
    assert _ids(client, admin_headers, ar_band="2.5-3.5") == []


def test_lexile_band_overlaps(client: TestClient, admin_headers: dict):
    """蓝思按**重叠**命中：530L-810L 与 510L-620L / 530L-810L / 600L-850L / 660L-930L / 790L-940L 都相交。"""
    h = admin_headers
    book = _book(client, h, isbn="9780000000104", title="蓝思中段", lexile="530L-810L")

    for band in ("530L-810L", "510L-620L", "600L-850L", "660L-930L", "790L-940L"):
        assert _ids(client, h, lexile_band=band) == [book["id"]], f"{band} 应重叠命中"
    for band in ("BR70L-10L", "160L-310L", "300L-450L", "920L-1120L"):
        assert _ids(client, h, lexile_band=band) == [], f"{band} 不应命中"


def test_br_band_is_negative_and_overlaps(client: TestClient, admin_headers: dict):
    h = admin_headers
    br = _book(client, h, isbn="9780000000105", title="BR 起步", lexile="BR70L-10L")
    saved = client.get(f"/api/admin/books/{br['id']}", headers=h).json()
    assert saved["lexile_min"] == -70
    assert saved["lexile_max"] == 10
    # BR70L-10L 与 BR40L-160L 在 -40~10 重叠 → 两档都命中
    assert _ids(client, h, lexile_band="BR70L-10L") == [br["id"]]
    assert _ids(client, h, lexile_band="BR40L-160L") == [br["id"]]
    assert _ids(client, h, lexile_band="160L-310L") == []


def test_lexile_pending_tab_and_filter(client: TestClient, admin_headers: dict):
    h = admin_headers
    filled = _book(client, h, isbn="9780000000106", title="有蓝思", lexile="300L-450L")
    pending = _book(client, h, isbn="9780000000107", title="无蓝思")

    assert _ids(client, h, lexile_pending=True) == [pending["id"]]
    counts = client.get("/api/admin/books", params={"page_size": 1}, headers=h).json()["counts"]
    assert counts["lexile_pending"] == 1
    assert counts["lexile_invalid"] == 0
    assert filled["id"] not in _ids(client, h, lexile_pending=True)


def test_new_book_without_ar_level_is_not_ar_pending(client: TestClient, admin_headers: dict):
    """回归守卫：215 之后新书只填范围、没有 ar_level——绝不能被当成「AR 待配置」。"""
    h = admin_headers
    ranged = _book(client, h, isbn="9780000000108", title="只有范围", ar_min="4.3", ar_max="4.9")
    pending = _book(client, h, isbn="9780000000109", title="既无范围也无单值")

    ar_pending_ids = _ids(client, h, ar_pending=True)
    assert ar_pending_ids == [pending["id"]]
    assert ranged["id"] not in ar_pending_ids
    counts = client.get("/api/admin/books", params={"page_size": 1}, headers=h).json()["counts"]
    assert counts["ar"] == 1


def test_grade_and_topic_filters(client: TestClient, admin_headers: dict):
    h = admin_headers
    a = _book(
        client,
        h,
        isbn="9780000000110",
        title="低年级科普",
        grade="7-8岁（小学低年级）",
        topic="科普百科",
    )
    b = _book(
        client,
        h,
        isbn="9780000000111",
        title="初中成长",
        grade="13-15岁（初中）",
        topic="成长故事",
    )

    assert _ids(client, h, grade="7-8岁（小学低年级）") == [a["id"]]
    assert _ids(client, h, topic="成长故事") == [b["id"]]
    # 组合条件取交集
    assert _ids(client, h, grade="7-8岁（小学低年级）", topic="成长故事") == []


def test_miniapp_range_filter_sees_books_without_ar_level(client: TestClient, admin_headers: dict):
    """小程序按 AR 区间检索必须能看到"只有范围"的新书（原实现只 CAST(ar_level) → 新书全漏）。"""
    h = admin_headers
    ranged = _book(
        client,
        h,
        isbn="9780000000112",
        title="小程序范围书",
        ar_min="3.6",
        ar_max="4.2",
        copy_count=1,
    )
    from backend.database import get_session
    from backend.domain.catalog.service import BookService

    with get_session() as db:
        total, books = BookService(db).list_miniapp_books(ar_min=3.0, ar_max=5.0)
    ids = [b.id for b in books]
    assert ranged["id"] in ids, "只有 ar_min/ar_max 的新书必须能被 AR 区间检索到"
    assert total >= 1
    # 区间外（左闭右开 [6.0, 7.0)）不该出现
    with get_session() as db:
        _t2, outside = BookService(db).list_miniapp_books(ar_min=6.0, ar_max=7.0)
    assert ranged["id"] not in [b.id for b in outside]


# ==================== N5：借书 AR 软提示改区间 ====================


def test_borrow_ar_warning_uses_book_range(client: TestClient, db):
    """N5：书带与孩子 AR 的比较按**区间**判（阈值 ±0.5 落在区间外才提示）。

    旧实现拿 `book.ar_level` 单值比，范围书（2.5-3.5）会被当成 2.5 去比：
    孩子 4.5 借 2.5-3.5 的书（实际差 1.0 以上）本应提示，孩子 2.6 借同一本反而不提示。
    """
    from backend.domain.identity.models import Child
    from tests.unit.helpers import ensure_book_on
    from tests.unit.test_d1_member_gates import (
        _borrow,
        _h,
        _observation_child,
        _pay_deposit,
    )

    h = _h(client)
    child = _observation_child(client, h, "13800000955", "区间提示孩")
    _pay_deposit(client, h, child["id"])
    db.query(Child).filter(Child.id == child["id"]).first().ar_level = "2.0"
    db.commit()

    def _range_book(isbn: str, title: str, ar_min: str, ar_max: str) -> dict:
        body = {
            "isbn": isbn,
            "title": title,
            "word_count": 800,
            "ar_min": ar_min,
            "ar_max": ar_max,
        }
        created = client.post("/api/admin/books", json=body, headers=h).json()
        ensure_book_on(client, h, created["id"])
        return created

    # 孩子 2.0 vs 书带 4.3-4.9：远超 ±0.5 → 提示
    far = _range_book("9780000000131", "区间远书", "4.3", "4.9")
    r1 = _borrow(client, h, child["id"], far["isbn"])
    assert r1.status_code == 200, r1.text
    assert any("AR 超范围" in w for w in r1.json()["warnings"])
    assert "4.3-4.9" in " ".join(r1.json()["warnings"]), "提示里要给出书带区间，不能只给单值"

    # 孩子 2.0 vs 书带 1-2.4：落在区间内 → 不提示
    near = _range_book("9780000000132", "区间近书", "1.0", "2.4")
    r2 = _borrow(client, h, child["id"], near["isbn"])
    assert r2.status_code == 200, r2.text
    assert not any("AR 超范围" in w for w in r2.json()["warnings"])

    # 孩子 2.0 vs 书带 2.5-3.5：阈值边界（2.5-0.5=2.0）→ 恰好不提示（区间含端点）
    edge = _range_book("9780000000133", "区间边界书", "2.5", "3.5")
    r3 = _borrow(client, h, child["id"], edge["isbn"])
    assert r3.status_code == 200, r3.text
    assert not any("AR 超范围" in w for w in r3.json()["warnings"]), (
        "阈值边界应含端点：2.0 >= 2.5-0.5"
    )


# ==================== N6 批 B：小程序侧档位下发与筛选 ====================


def test_miniapp_filter_options_endpoint_serves_same_bands(client: TestClient, admin_headers: dict):
    """小程序档位接口真实可用（家长 token）：返回与后台同一份 8/13/8/6 清单。"""
    from tests.unit.test_audit_batch_a import _parent_token

    parent_h = _parent_token(client, admin_headers, "13800000201")  # 返回的是 headers 字典
    r = client.get("/api/miniapp/books/filter-options", headers=parent_h)
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data["ar_bands"]) == 8
    assert len(data["lexile_bands"]) == 13
    assert data["lexile_bands"][0]["value"] == "BR70L-10L"
    assert data["lexile_bands"][0]["min"] == -70
    assert len(data["topics"]) == 8 and len(data["grades"]) == 6
    # 与后台同源
    admin_opts = client.get("/api/admin/books/difficulty-options", headers=admin_headers).json()
    assert data["ar_bands"] == admin_opts["ar_bands"]


def test_miniapp_band_filter_narrows_list(client: TestClient, admin_headers: dict):
    """小程序按 AR 档位 / 蓝思档位筛选，与后台同一口径（AR 精确档、蓝思重叠）。"""
    from tests.unit.test_audit_batch_a import _parent_token

    parent_h = _parent_token(client, admin_headers, "13800000202")  # 返回的是 headers 字典
    created = client.post(
        "/api/admin/books",
        json={
            "isbn": "9780000000211",
            "title": "小程序筛选书",
            "word_count": 700,
            "ar_min": "5.0",
            "ar_max": "5.5",
            "lexile": "820L-1030L",
        },
        headers=admin_headers,
    ).json()
    from tests.unit.helpers import ensure_book_on

    ensure_book_on(client, admin_headers, created["id"])

    hit = client.get(
        "/api/miniapp/books", params={"ar_band": "5.0-5.5", "page_size": 100}, headers=parent_h
    )
    assert hit.status_code == 200, hit.text
    assert created["id"] in [b["id"] for b in hit.json()["items"]]

    miss = client.get(
        "/api/miniapp/books", params={"ar_band": "0-0.9", "page_size": 100}, headers=parent_h
    )
    assert created["id"] not in [b["id"] for b in miss.json()["items"]]

    # 蓝思重叠：820L-1030L 与 790L-940L / 920L-1120L 都相交
    for band in ("820L-1030L", "790L-940L", "920L-1120L"):
        r = client.get(
            "/api/miniapp/books", params={"lexile_band": band, "page_size": 100}, headers=parent_h
        )
        assert created["id"] in [b["id"] for b in r.json()["items"]], band
    none = client.get(
        "/api/miniapp/books",
        params={"lexile_band": "160L-310L", "page_size": 100},
        headers=parent_h,
    )
    assert created["id"] not in [b["id"] for b in none.json()["items"]]


def test_miniapp_band_filter_backend_parity(client: TestClient, admin_headers: dict):
    """同一份档位清单：后台接口与 `book_filters.options_payload()` 完全一致（小程序直接复用）。"""
    from backend.domain.catalog.book_filters import options_payload

    admin_opts = client.get("/api/admin/books/difficulty-options", headers=admin_headers).json()
    payload = options_payload()
    assert admin_opts["ar_bands"] == payload["ar_bands"]
    assert admin_opts["lexile_bands"] == payload["lexile_bands"]
    assert admin_opts["topics"] == payload["topics"]
    assert admin_opts["grades"] == payload["grades"]


def test_miniapp_book_view_exposes_ar_range_and_lexile(client: TestClient, admin_headers: dict):
    """小程序书目视图必须带 `ar_label`（区间）与 `lexile`——批 B 的展示就靠这两个字段。"""
    from backend.database import get_session
    from backend.domain.catalog.models import Book
    from backend.domain.reading.miniapp_router import _book_view

    created = client.post(
        "/api/admin/books",
        json={
            "isbn": "9780000000210",
            "title": "小程序展示书",
            "word_count": 900,
            "ar_min": "2.5",
            "ar_max": "3.5",
            "lexile": "530L-810L",
        },
        headers=admin_headers,
    ).json()
    with get_session() as db:
        book = db.get(Book, created["id"])
        view = _book_view(book)
    assert view["ar_label"] == "2.5-3.5"
    assert view["ar_min"] == 2.5 and view["ar_max"] == 3.5
    assert view["lexile"] == "530L-810L"
    assert view["ar_level"] is None, "新书不再写单值，视图仍保留该字段给旧客户端"
