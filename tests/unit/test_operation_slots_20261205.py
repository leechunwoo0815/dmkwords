# tests/unit/test_operation_slots_20261205.py — B-10：首页运营位
"""外部审查 B-10（P1）：首页「今日推荐」= 书库 `id` 倒序前 6 本，运营**完全不可控**。

本文件钉住六条口径：
1. **未配置 = 回落**（与改造前一致）：`source=fallback`、最新入库 N 本、`configured=false`；
2. **配置生效且保序**：配 3 本按配置顺序返回，`source=slot`；
3. **不静默少书**：其中一本下架 → 仍返回其余书，并在 `missing_book_ids` 里如实列出；
4. **一键回滚**：`enabled=false` → 立刻回到 `source=fallback`（配置不删）；
5. **配不存在的书 422**（不让运营配出一个永远缺书的位）；数量上限 20；
6. **留痕**：保存写 `operation_slot.update` 审计（老值/新值含 enabled）。
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog
from tests.unit.helpers import force_book_on


def _book(client: TestClient, h: dict, isbn: str, title: str) -> dict:
    r = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 1000},
        headers=h,
    )
    assert r.status_code == 200, r.text
    book = r.json()
    force_book_on(client, h, book["id"])  # R-30：新书默认下架；_take_off_shelf 再显式下架
    return book


def _take_off_shelf(client: TestClient, h: dict, book_id: int) -> None:
    """下架一本（测试基建：本模块新建的书**默认上架**，见 conftest.books_on_shelf_by_default）。"""
    r = client.post(f"/api/admin/books/{book_id}/toggle-status", headers=h)
    assert r.status_code == 200, r.text


def _save(client: TestClient, h: dict, book_ids=None, enabled=None):
    body: dict = {"reason": "B10 用例"}
    if book_ids is not None:
        body["book_ids"] = book_ids
    if enabled is not None:
        body["enabled"] = enabled
    return client.put("/api/admin/operation-slots/home_recommend", json=body, headers=h)


def _mini(client: TestClient) -> dict:
    r = client.get("/api/miniapp/operation-slots")
    assert r.status_code == 200, r.text
    return r.json()


# ---------- 1. 未配置 → 回落 ----------


def test_unconfigured_falls_back_to_newest(client: TestClient, admin_headers: dict):
    h = admin_headers
    _book(client, h, "9780000007001", "老书")
    second = _book(client, h, "9780000007002", "新书")

    body = _mini(client)
    assert body["source"] == "fallback", "没配运营位就必须走默认（改造前行为）"
    assert body["configured"] is False
    assert [row["id"] for row in body["items"]][0] == second["id"], "默认按 id 倒序（最新在前）"


# ---------- 2 & 3. 配置生效、保序、不静默少书 ----------


def test_slot_order_and_missing_books_reported(client: TestClient, admin_headers: dict):
    h = admin_headers
    a = _book(client, h, "9780000007011", "运营位A")
    b = _book(client, h, "9780000007012", "运营位B")
    c = _book(client, h, "9780000007013", "运营位C")

    r = _save(client, h, book_ids=[c["id"], a["id"], b["id"]])
    assert r.status_code == 200, r.text
    body = _mini(client)
    assert body["source"] == "slot"
    assert body["configured"] is True
    assert [row["id"] for row in body["items"]] == [c["id"], a["id"], b["id"]], "顺序=配置顺序"
    assert body["missing_book_ids"] == []

    # 把中间那本下架 → 不带它，但如实报告被跳过的 ID（不静默少书）
    _take_off_shelf(client, h, a["id"])
    body = _mini(client)
    assert [row["id"] for row in body["items"]] == [c["id"], b["id"]]
    assert body["missing_book_ids"] == [a["id"]]


def test_all_configured_books_unavailable_still_reports_ids(
    client: TestClient, admin_headers: dict
):
    """配置了书但**全部**不可用（下架）→ 回落默认，但必须把不可用的 ID 报出来。

    自检补的口径：回落分支原先固定 `missing_book_ids=[]`，运营只看到"走默认推荐"，
    不知道自己配的书全下架了。
    """
    h = admin_headers
    a = _book(client, h, "9780000007041", "全下架A")
    b = _book(client, h, "9780000007042", "全下架B")
    assert _save(client, h, book_ids=[a["id"], b["id"]]).status_code == 200
    _take_off_shelf(client, h, a["id"])
    _take_off_shelf(client, h, b["id"])

    body = _mini(client)
    assert body["source"] == "fallback", "全不可用 → 回落（不是展示空列表）"
    assert body["configured"] is True, "配置还在"
    assert sorted(body["missing_book_ids"]) == sorted([a["id"], b["id"]]), "不可用的书必须如实报出"


# ---------- 4. 一键回滚 ----------


def test_disable_rolls_back_without_losing_config(client: TestClient, admin_headers: dict):
    h = admin_headers
    book = _book(client, h, "9780000007021", "回滚书")
    _save(client, h, book_ids=[book["id"]])
    assert _mini(client)["source"] == "slot"

    assert _save(client, h, enabled=False).status_code == 200
    body = _mini(client)
    assert body["source"] == "fallback", "关掉后立刻回落到默认排序"
    assert body["configured"] is True, "配置还在（只是没启用），便于事后恢复"

    rows = client.get("/api/admin/operation-slots", headers=h).json()
    slot = [row for row in rows if row["slot_key"] == "home_recommend"][0]
    assert slot["book_ids"] == [book["id"]], "关闭不删配置"


# ---------- 5. 校验 ----------


def test_validation_rejects_unknown_and_too_many(client: TestClient, admin_headers: dict):
    h = admin_headers
    assert _save(client, h, book_ids=[99999999]).status_code == 422, "不存在的书不许配"
    too_many = list(range(1, 22))
    assert _save(client, h, book_ids=too_many).status_code == 422, "上限 20 本"
    assert (
        client.put(
            "/api/admin/operation-slots/unknown_slot", json={"book_ids": []}, headers=h
        ).status_code
        == 404
    )


# ---------- 6. 留痕 ----------


def test_update_is_audited(client: TestClient, admin_headers: dict):
    h = admin_headers
    book = _book(client, h, "9780000007031", "留痕书")
    _save(client, h, book_ids=[book["id"]])

    with get_session() as db:
        row = (
            db.query(AuditLog)
            .filter(AuditLog.action == "operation_slot.update")
            .order_by(AuditLog.id.desc())
            .first()
        )
    assert row is not None and row.target_id == "home_recommend"
    detail = json.loads(row.detail)
    assert detail["new"]["book_ids"] == [book["id"]]
    assert detail["new"]["enabled"] is True
