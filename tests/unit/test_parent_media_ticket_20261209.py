# tests/unit/test_parent_media_ticket_20261209.py — 批 262 家长媒体短票（R-31 第二阶段收尾）
"""判据：
1. 家长登录后可签发 10 分钟媒体票据，`?ticket=` 能通过媒体端点鉴权；
2. 票据不能当 Bearer 登录态；`gen` 变化（退出登录）后立即失效；过期票据 401；
3. demo 票据继续按演示会话处理（观察报告原图 404）；
4. `?ticket=` 的媒体响应必须标 `private`（缓存判据不能只认 token）；
5. 管理端观察报告图 URL 走 `mediaAuthQuery`（票据优先，不再拼长期 token）。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
from fastapi.testclient import TestClient
from starlette.requests import Request

from backend.config import get_settings
from backend.middleware.media_cache import request_has_credentials
from tests.unit.test_wm12_payment import _family


def _ticket(client: TestClient, mh: dict) -> str:
    r = client.post("/api/miniapp/media-ticket", headers=mh)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["expires_in"] == 600
    assert body["ticket"]
    return body["ticket"]


def _revoke(db, parent_id: int) -> None:
    from backend.domain.identity.models import Parent

    row = db.query(Parent).filter(Parent.id == parent_id).first()
    row.token_generation = int(row.token_generation or 0) + 1
    db.commit()


def _probe_request(query: bytes) -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/miniapp/observation-images/x.jpg",
            "query_string": query,
            "headers": [],
        }
    )


def test_parent_ticket_is_short_lived_and_media_only(client: TestClient, db):
    parent, child, mh = _family(client, phone="13900009991")
    ticket = _ticket(client, mh)

    # 媒体端点鉴权通过：文件不存在是业务 404，不是 401
    ok = client.get("/api/miniapp/observation-images/none.jpg", params={"ticket": ticket})
    assert ok.status_code == 404, ok.text
    assert "请先登录" not in ok.text, ok.text

    # 音频端点：票据通过鉴权后才是会员门禁（401 绝不能出现）
    audio = client.get(
        "/api/miniapp/books/999999/audio",
        params={"child_id": child["id"], "ticket": ticket},
    )
    assert audio.status_code != 401, audio.text

    # 票据不能当登录态
    me = client.get("/api/miniapp/children", headers={"Authorization": f"Bearer {ticket}"})
    assert me.status_code == 401, me.text

    # 退出登录（gen +1）后票据立即失效
    _revoke(db, parent["id"])
    revoked = client.get("/api/miniapp/observation-images/none.jpg", params={"ticket": ticket})
    assert revoked.status_code == 401, revoked.text


def test_expired_parent_ticket_rejected(client: TestClient):
    _parent, _child, _mh = _family(client, phone="13900009992")
    payload = {
        "type": "parent_media_ticket",
        "sub": "1",
        "gen": 0,
        "exp": datetime.now(UTC) - timedelta(minutes=1),
    }
    expired = jwt.encode(payload, get_settings().SECRET_KEY, algorithm="HS256")
    r = client.get("/api/miniapp/observation-images/none.jpg", params={"ticket": expired})
    assert r.status_code == 401, r.text


def test_demo_ticket_keeps_demo_scope(client: TestClient, monkeypatch):
    _parent, _child, _mh = _family(client, phone="13900009993")
    monkeypatch.setenv("DEMO_LOGIN_PHONE", "13900009993")
    monkeypatch.setenv("DEMO_LOGIN_ENABLED", "true")
    get_settings.cache_clear()
    try:
        from backend.middleware.rate_limit import _limiter

        _limiter._requests.clear()
        demo = client.post("/api/miniapp/login/demo").json()
        ticket = _ticket(client, {"Authorization": f"Bearer {demo['token']}"})
        r = client.get("/api/miniapp/observation-images/none.jpg", params={"ticket": ticket})
        assert r.status_code == 404, r.text
        assert "演示模式" in r.text, r.text
    finally:
        get_settings.cache_clear()


def test_media_cache_treats_ticket_as_credentials():
    assert request_has_credentials(_probe_request(b"ticket=abc"))
    assert request_has_credentials(_probe_request(b"token=abc"))
    assert not request_has_credentials(_probe_request(b"foo=1"))


def test_admin_observation_url_uses_media_ticket():
    """静态守卫：观察报告图不能再把长期 admin token 拼进 URL。"""
    import pathlib

    src = (
        pathlib.Path(__file__).resolve().parents[2] / "admin-web" / "src" / "api" / "observation.ts"
    ).read_text(encoding="utf-8")
    start = src.index("apiObservationImageUrl")
    body = src[start : start + 400]
    assert "mediaAuthQuery(" in body, "观察报告图未使用媒体票据"
    assert 'set("token"' not in body and "getToken" not in body, "仍在拼长期 token"
