# tests/unit/test_batch273_public_cache_headers_20261210.py — B-43：公开 GET 缓存头
"""外部复审 B-43（P3）：`/api/miniapp/brand` 与 `/operation-slots` 是公开 GET、无 `Cache-Control`，
每次请求都打到后端（`ConfigService` 明明有 60s TTL）。

本文件钉住三条口径：
1. `brand` 无身份差异 → `public, max-age=60`；
2. `operation-slots` 游客 → `public`，带凭证 → **`private`**（按孩子 AR 个性化，不能进共享缓存）；
3. 两个端点都声明 `Vary: Authorization`（operation-slots）或至少不改响应体形状——
   头是附加信号，契约形状不变。
"""

from __future__ import annotations

from fastapi.testclient import TestClient

DEV_CODE = "1234"  # .env 默认 LOGIN_DEV_CODE


def _parent_token(client: TestClient, admin_headers: dict) -> str:
    phone = "13800007713"
    p = client.post(
        "/api/admin/members/parents",
        json={"name": "缓存头家长", "phone": phone},
        headers=admin_headers,
    )
    assert p.status_code in (200, 201), p.text
    login = client.post("/api/miniapp/login", json={"phone": phone, "code": DEV_CODE})
    assert login.status_code == 200, login.text
    return login.json()["token"]


def test_brand_is_publicly_cacheable(client: TestClient):
    r = client.get("/api/miniapp/brand")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "public, max-age=60"
    # 契约形状不变：仍是原来那 7 个字段
    assert set(r.json()) >= {
        "name",
        "subtitle",
        "store_name",
        "address",
        "phone",
        "hours",
        "configured",
    }


def test_operation_slots_visitor_vs_parent(client: TestClient, admin_headers: dict):
    guest = client.get("/api/miniapp/operation-slots")
    assert guest.status_code == 200, guest.text
    assert guest.headers["cache-control"] == "public, max-age=60"
    assert guest.headers["vary"] == "Authorization", "游客结果也不能被共享缓存复用给登录请求"
    assert "items" in guest.json()

    token = _parent_token(client, admin_headers)
    authed = client.get(
        "/api/miniapp/operation-slots",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert authed.status_code == 200, authed.text
    assert authed.headers["cache-control"] == "private, max-age=60", (
        "带凭证时结果按孩子 AR 个性化，必须是 private（public 会让共享缓存把 A 孩子的推荐发给 B）"
    )
    assert authed.headers["vary"] == "Authorization"
    assert "items" in authed.json()


def test_cache_header_contract_declared():
    """响应头必须进契约（B-37 教训）：两个端点都要声明 Cache-Control；op-slots 还要 Vary。"""
    import json
    from pathlib import Path

    snapshot = json.loads(
        (Path(__file__).resolve().parents[2] / "docs/api/openapi.json").read_text(encoding="utf-8")
    )
    brand_headers = snapshot["paths"]["/api/miniapp/brand"]["get"]["responses"]["200"].get(
        "headers", {}
    )
    assert "Cache-Control" in brand_headers
    slot_headers = snapshot["paths"]["/api/miniapp/operation-slots"]["get"]["responses"]["200"].get(
        "headers", {}
    )
    assert "Cache-Control" in slot_headers
    assert "Vary" in slot_headers


def test_list_meta_checker_tolerates_other_response_headers():
    """`Cache-Control` 不是列表元信息头：B-37 检查器不能因此要求补三头（批 273 实测误判）。

    原先它"只要 200 声明了任何 headers 就必须带齐 X-List-*"，两个公开 GET 加缓存头后
    直接判红。现在以"声明了三头中任一个"为入口——本用例钉住这个收窄。
    """
    from scripts.check_list_meta_contract import check_snapshot

    assert check_snapshot() == []
