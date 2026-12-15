# tests/unit/test_book_band_repair_20261205.py — Q6 跨档标红 + Q7 蓝思待处理合并
"""专家 2026-12-05 答复的执行判据：

**Q6（跨档脏数据）取 ③**——不猜、不进档位筛选，但：
1. 判定单一实现（`difficulty.classify_ar_band`，列表与详情同源）；
2. **仍然必须能被关键词搜到**（否则运营会以为"书丢了"）；
3. 详情页标「档位不规范」并给建议档，支持一键修（显式动作 + 审计）。

**Q7（蓝思待处理）合并**——一个清单含"未填 + 无法解析"：
- 两个子集互斥，并集 = 两类之和；
- 保留原因（前端列）与原文（解析失败必须显示客户填了什么）；
- 默认未填优先（先处理"没填"的，再处理"填错"的）。

本文件同时钉住旧键不回归（`lexile_pending` / `lexile_invalid` 仍只返回自己那类）。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.catalog.difficulty import AR_BAND_LABELS


def _book(client: TestClient, h: dict, **kw) -> dict:
    payload = {
        "isbn": kw.pop("isbn"),
        "title": kw.pop("title"),
        "word_count": kw.pop("word_count", 1000),
        **kw,
    }
    r = client.post("/api/admin/books", json=payload, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _list(client: TestClient, h: dict, **params) -> dict:
    r = client.get("/api/admin/books", params={"page_size": 100, **params}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _ids(client: TestClient, h: dict, **params) -> list[int]:
    return [row["id"] for row in _list(client, h, **params)["items"]]


# ---------- Q6：AR 档位不规范 ----------


def test_ar_irregular_only_books_with_ar_but_no_exact_band(client: TestClient, admin_headers: dict):
    h = admin_headers
    cross = _book(client, h, isbn="9780000000201", title="跨档书", ar_min="2.0", ar_max="5.0")
    exact = _book(client, h, isbn="9780000000202", title="精确档书", ar_min="2.5", ar_max="3.5")
    pending = _book(client, h, isbn="9780000000203", title="无 AR 书")

    data = _list(client, h, ar_irregular=True)
    ids = [row["id"] for row in data["items"]]
    assert cross["id"] in ids
    assert exact["id"] not in ids, "精确档不是不规范"
    assert pending["id"] not in ids, "没配 AR 属于「AR 待配置」，不算不规范"
    assert data["total"] == data["counts"]["ar_irregular"]


def test_cross_band_book_is_searchable_though_not_in_any_band(
    client: TestClient, admin_headers: dict
):
    """Q6 约束 2：档位筛不到 ≠ 书丢了——关键词搜索必须仍能命中。"""
    h = admin_headers
    cross = _book(client, h, isbn="9780000000211", title="跨档可搜书", ar_min="2.0", ar_max="5.0")

    for label in AR_BAND_LABELS:
        assert cross["id"] not in _ids(client, h, ar_band=label), f"不应出现在 {label} 档"
    assert cross["id"] in _ids(client, h, keyword="跨档可搜书")

    # 关键词 + 档位两个条件叠加时，档位条件仍然排除它（搜索不是绕过档位的后门）
    assert cross["id"] not in _ids(client, h, keyword="跨档可搜书", ar_band="2.5-3.5")


def test_detail_classifies_exact_cross_and_outside(client: TestClient, admin_headers: dict):
    h = admin_headers
    exact = _book(client, h, isbn="9780000000221", title="精确档", ar_min="2.5", ar_max="3.5")
    cross = _book(client, h, isbn="9780000000222", title="跨档", ar_min="2.0", ar_max="5.0")
    outside = _book(client, h, isbn="9780000000223", title="超出档位表", ar_min="7.5", ar_max="8.0")

    d_exact = client.get(f"/api/admin/books/{exact['id']}", headers=h).json()
    assert d_exact["ar_band"] == "2.5-3.5"
    assert d_exact["ar_band_irregular"] is False
    assert d_exact["ar_band_suggested"] is None

    d_cross = client.get(f"/api/admin/books/{cross['id']}", headers=h).json()
    assert d_cross["ar_band"] is None
    assert d_cross["ar_band_irregular"] is True
    assert d_cross["ar_band_outside"] is False
    # 2.0–5.0 与 2.5-3.5 重叠 1.0（最大）、与 3.6-4.2 / 4.3-4.9 各重叠 0.6
    assert d_cross["ar_band_suggested"] == "2.5-3.5"

    d_out = client.get(f"/api/admin/books/{outside['id']}", headers=h).json()
    assert d_out["ar_band_irregular"] is True
    assert d_out["ar_band_outside"] is True
    assert d_out["ar_band_suggested"] is None, "完全不重叠就不许编一个建议档"


def test_fix_ar_band_rewrites_range_and_audits(client: TestClient, admin_headers: dict):
    h = admin_headers
    cross = _book(client, h, isbn="9780000000231", title="待修书", ar_min="2.0", ar_max="5.0")

    r = client.post(f"/api/admin/books/{cross['id']}/fix-ar-band", headers=h)
    assert r.status_code == 200, r.text
    fixed = r.json()
    assert float(fixed["ar_min"]) == 2.5 and float(fixed["ar_max"]) == 3.5
    assert fixed["ar_band"] == "2.5-3.5"
    assert fixed["ar_band_irregular"] is False
    assert fixed["ar_level"] is None

    with get_session() as db:
        rows = (
            db.query(AuditLog)
            .filter(
                AuditLog.action == "book.ar_band_fix",
                AuditLog.target_id == str(cross["id"]),
            )
            .all()
        )
    assert rows, "一键修必须留痕"
    detail = json.loads(rows[-1].detail)
    assert detail["old"]["ar_min"] in ("2.0", "2.00", "2")
    assert detail["new"]["ar_band"] == "2.5-3.5"
    assert rows[-1].reason == "档位不规范一键修正"


def test_fix_ar_band_rejects_normal_outside_and_unknown(client: TestClient, admin_headers: dict):
    h = admin_headers
    exact = _book(client, h, isbn="9780000000241", title="正常书", ar_min="2.5", ar_max="3.5")
    outside = _book(client, h, isbn="9780000000242", title="越界书", ar_min="7.5", ar_max="8.0")

    r = client.post(f"/api/admin/books/{exact['id']}/fix-ar-band", headers=h)
    assert r.status_code == 422 and "档位正常" in r.text

    r = client.post(f"/api/admin/books/{outside['id']}/fix-ar-band", headers=h)
    assert r.status_code == 422 and "没有可建议的档位" in r.text

    assert client.post("/api/admin/books/99999999/fix-ar-band", headers=h).status_code == 404


def test_staff_with_book_manage_can_fix(client: TestClient, staff_headers: dict):
    h = staff_headers
    cross = _book(client, h, isbn="9780000000251", title="专员修的书", ar_min="2.0", ar_max="5.0")
    r = client.post(f"/api/admin/books/{cross['id']}/fix-ar-band", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["ar_band"] == "2.5-3.5"


# ---------- Q7：蓝思待处理合并 ----------


def test_lexile_todo_is_the_union_of_pending_and_invalid(client: TestClient, admin_headers: dict):
    h = admin_headers
    pending = _book(client, h, isbn="9780000000261", title="蓝思未填书")
    invalid = _book(client, h, isbn="9780000000262", title="蓝思乱填书", lexile="ABC")
    ok = _book(client, h, isbn="9780000000263", title="蓝思正常书", lexile="530L-810L")

    assert invalid["lexile_status"] == 1
    todo = _ids(client, h, lexile_todo=True)
    assert pending["id"] in todo and invalid["id"] in todo
    assert ok["id"] not in todo

    pending_only = _ids(client, h, lexile_pending=True)
    invalid_only = _ids(client, h, lexile_invalid=True)
    assert pending["id"] in pending_only and invalid["id"] not in pending_only
    assert invalid["id"] in invalid_only and pending["id"] not in invalid_only
    # 两个子集互斥；并集 = 两类之和
    assert set(todo) == set(pending_only) | set(invalid_only)
    assert len(todo) == len(pending_only) + len(invalid_only)

    data = _list(client, h, lexile_todo=True)
    assert data["total"] == data["counts"]["lexile_todo"]
    assert data["counts"]["lexile_todo"] == (
        data["counts"]["lexile_pending"] + data["counts"]["lexile_invalid"]
    )


def test_lexile_todo_lists_pending_first(client: TestClient, admin_headers: dict):
    """未填优先：运营先处理"没填"的，再处理"填错"的（Q7 排序口径）。"""
    h = admin_headers
    _book(client, h, isbn="9780000000271", title="先建乱填书", lexile="XYZ")
    _book(client, h, isbn="9780000000272", title="后建未填书")

    items = _list(client, h, lexile_todo=True)["items"]
    assert items, "至少要有一本待处理"
    assert items[0]["lexile"] in (None, ""), "未填必须排在前面"


def test_invalid_book_keeps_original_text_visible(client: TestClient, admin_headers: dict):
    """解析失败必须显示客户填的原文（否则运营不知道要改成什么）。"""
    h = admin_headers
    bad = _book(client, h, isbn="9780000000281", title="原文保留书", lexile="随便写的")
    row = next(r for r in _list(client, h, lexile_todo=True)["items"] if r["id"] == bad["id"])
    assert row["lexile"] == "随便写的"
    assert row["lexile_status"] == 1
