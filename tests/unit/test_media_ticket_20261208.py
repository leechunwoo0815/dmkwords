# tests/unit/test_media_ticket_20261208.py — 媒体短时票据（2026-12-08 审计 P1-08）
"""判据：
1. 登录后可签发 10 分钟媒体票据，`?ticket=` 能通过媒体端点鉴权；
2. 票据**只能**用于媒体：当 Bearer 调 `/api/admin/me` 必须 401（不能当登录态）；
3. 无效票据 401；`?token=` 双通道仍可用（0.1.24/旧管理端兼容）。
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _h(client, username="admin"):
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _book(client, h) -> int:
    from tests.unit.helpers import next_isbn

    r = client.post(
        "/api/admin/books",
        json={"isbn": next_isbn(), "title": "票据测试书", "word_count": 100},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_media_ticket_is_short_lived_and_media_only(client: TestClient):
    h = _h(client)
    book_id = _book(client, h)

    r = client.post("/api/admin/media-ticket", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expires_in"] == 600
    ticket = body["ticket"]

    # 鉴权通过（书没有封面 → 404 业务错，不是 401）；无效票据必须 401
    ok = client.get(f"/api/admin/books/{book_id}/cover-media?ticket={ticket}")
    assert ok.status_code == 404, ok.text
    bad = client.get(f"/api/admin/books/{book_id}/cover-media?ticket=not-a-ticket")
    assert bad.status_code == 401, bad.text

    # 票据不能当登录态：直接当 Bearer 调 /me 必须被拒（401 或 403 均可，取决于哪道闸先命中）
    me = client.get("/api/admin/me", headers={"Authorization": f"Bearer {ticket}"})
    assert me.status_code in (401, 403), me.text

    # 旧双通道仍可用（兼容期，管理端切换完成后再退役）
    token = h["Authorization"].removeprefix("Bearer ")
    legacy = client.get(f"/api/admin/books/{book_id}/cover-media?token={token}")
    assert legacy.status_code == 404, legacy.text
