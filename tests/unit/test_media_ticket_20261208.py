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


def test_ticket_works_for_media_file_and_voucher(client: TestClient):
    """第二阶段：`/api/admin/media/file` 与凭证图也吃 `?ticket=`（P1-08）。"""
    h = _h(client)
    ticket = client.post("/api/admin/media-ticket", headers=h).json()["ticket"]

    # /media/file：造一个 uploads 内的真实文件
    import pathlib

    from backend.config import get_settings

    root = pathlib.Path(get_settings().UPLOADS_DIR)
    probe = root / "cover" / "ticket_probe.txt"
    probe.parent.mkdir(parents=True, exist_ok=True)
    probe.write_text("ticket probe", encoding="utf-8")
    try:
        ok = client.get(
            "/api/admin/media/file", params={"path": "cover/ticket_probe.txt", "ticket": ticket}
        )
        assert ok.status_code == 200, ok.text
        assert ok.content == b"ticket probe"
        bad = client.get(
            "/api/admin/media/file",
            params={"path": "cover/ticket_probe.txt", "ticket": "not-a-ticket"},
        )
        assert bad.status_code == 401, bad.text
    finally:
        probe.unlink(missing_ok=True)

    # 凭证图：鉴权通过后才是业务 404（订单不存在）；坏票据必须 401
    v = client.get("/api/admin/members/orders/999999/voucher-image", params={"ticket": ticket})
    assert v.status_code == 404, v.text
    vbad = client.get(
        "/api/admin/members/orders/999999/voucher-image", params={"ticket": "not-a-ticket"}
    )
    assert vbad.status_code == 401, vbad.text


def test_admin_web_url_builders_prefer_ticket():
    """前端两个 URL 构造器必须走 `mediaAuthQuery`（票据优先，token 只作回退）。

    为什么静态断言：Node 的 `--test` 不能解析 Vite 的无扩展名 import，行为测试会被
    模块解析挡住；真正的鉴权行为由上面两个端点用例证明，这里只钉"没有回退到长期 token"。
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2] / "admin-web" / "src" / "api"
    for name, needle in (("members.ts", "apiVoucherUrl"), ("admin.ts", "apiMediaAdminFileUrl")):
        src = (root / name).read_text(encoding="utf-8")
        start = src.index(needle)
        body = src[start : start + 600]
        assert "mediaAuthQuery(" in body, f"{name}: {needle} 未使用 mediaAuthQuery"
        assert 'set("token"' not in body and "localStorage.getItem" not in body, (
            f"{name}: {needle} 仍直接拼长期 token"
        )
