# tests/unit/test_batch311_guest_experience.py — 批 311 访客体验与到店会员引导
"""覆盖访客只读体验 + 会员服务页公开引导（HTTP + 真实 MySQL）：

- `POST /api/miniapp/guest/session` 免登录签发短期访客 token（不建家长/孩子）；
- 访客可读：图书列表/筛选/详情/封面、活动列表/详情/往期/封面；
- 访客被拒：音频权限/音频流、媒体短票、报名/个人报名、进度上报、孩子列表、观察报告图；
- 家长登录态不受影响；
- `GET /api/miniapp/membership/guide` 公开返回门店信息 + 两档费用/时长/押金，值全部跟配置中心走。
"""

from __future__ import annotations

import io
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from PIL import Image

from tests.unit.helpers import ensure_book_on, mp3_bytes, next_isbn


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _guest_token(client: TestClient) -> str:
    r = client.post("/api/miniapp/guest/session", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["guest"] is True
    assert body["expires_in"] == 24 * 3600
    assert body["token"]
    return body["token"]


def _guest_headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _jpg_bytes() -> bytes:
    img = Image.new("RGB", (16, 16), color="red")
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _mk_book_with_resources(client: TestClient, h: dict) -> dict:
    r = client.post(
        "/api/admin/books",
        json={
            "isbn": next_isbn(),
            "title": "访客可见的绘本",
            "author": "测试作者",
            "word_count": 320,
            "copy_count": 1,
            "description": "访客也可以查看的简介",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    book = r.json()
    ensure_book_on(client, h, book["id"])
    cover = client.post(
        f"/api/admin/books/{book['id']}/cover",
        files={"file": ("cover.jpg", io.BytesIO(_jpg_bytes()), "image/jpeg")},
        headers=h,
    )
    assert cover.status_code == 200, cover.text
    # 上架辅助会补音频；这里再确保音频路径存在，用于验证访客音频被拒
    audio = client.post(
        f"/api/admin/books/{book['id']}/audio",
        files={"file": ("audio.mp3", io.BytesIO(mp3_bytes(2)), "audio/mpeg")},
        headers=h,
    )
    assert audio.status_code == 200, audio.text
    return book


def _mk_activity(client: TestClient, h: dict) -> dict:
    start = datetime.now() + timedelta(days=2)
    r = client.post(
        "/api/admin/activities",
        json={
            "title": "访客可浏览的亲子活动",
            "activity_type": "parent_child",
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(hours=2)).isoformat(),
            "location": "馆内一层",
            "max_quota": 8,
            "fee": 99,
            "description": "到店亲子活动",
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    act = r.json()
    cover = client.post(
        f"/api/admin/activities/{act['id']}/cover",
        files={"file": ("act.jpg", io.BytesIO(_jpg_bytes()), "image/jpeg")},
        headers=h,
    )
    assert cover.status_code == 200, cover.text
    return act


def _mk_parent_family(
    client: TestClient, h: dict, phone: str, name: str
) -> tuple[dict, dict, dict]:
    parent = client.post(
        "/api/admin/members/parents",
        json={"name": "家长", "phone": phone},
        headers=h,
    )
    assert parent.status_code == 200, parent.text
    child = client.post(
        f"/api/admin/members/parents/{parent.json()['id']}/children",
        json={"name": name},
        headers=h,
    )
    assert child.status_code == 200, child.text
    order = client.post(
        "/api/admin/orders",
        json={"child_id": child.json()["id"], "order_type": "observation_fee"},
        headers=h,
    )
    assert order.status_code == 200, order.text
    paid = client.post(
        f"/api/admin/orders/{order.json()['id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    assert paid.status_code == 200, paid.text
    login = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    assert login.status_code == 200, login.text
    mini = {"Authorization": f"Bearer {login.json()['token']}"}
    return parent.json(), child.json(), mini


def test_guest_can_read_public_catalog_and_activities(client: TestClient):
    h = _h(client)
    book = _mk_book_with_resources(client, h)
    act = _mk_activity(client, h)
    token = _guest_token(client)
    guest = _guest_headers(token)

    # 图书列表/筛选/详情/封面
    books = client.get("/api/miniapp/books", headers=guest)
    assert books.status_code == 200, books.text
    assert any(row["id"] == book["id"] for row in books.json()["items"])

    opts = client.get("/api/miniapp/books/filter-options", headers=guest)
    assert opts.status_code == 200, opts.text
    assert opts.json()["ar_bands"]

    detail = client.get(f"/api/miniapp/books/{book['id']}", headers=guest)
    assert detail.status_code == 200, detail.text
    assert detail.json()["title"] == book["title"]

    cover = client.get(f"/api/miniapp/covers/{book['id']}", params={"token": token})
    assert cover.status_code == 200, cover.text
    assert cover.headers["content-type"].startswith("image/jpeg")

    # 活动列表（无 child_id）/往期/详情/封面
    acts = client.get("/api/miniapp/activities", headers=guest)
    assert acts.status_code == 200, acts.text
    row = next(item for item in acts.json() if item["id"] == act["id"])
    assert row.get("my_enrollment") is None
    assert "ticket_code" not in acts.text

    past = client.get("/api/miniapp/activities/past", headers=guest)
    assert past.status_code == 200, past.text
    assert isinstance(past.json()["items"], list)

    act_detail = client.get(f"/api/miniapp/activities/{act['id']}", headers=guest)
    assert act_detail.status_code == 200, act_detail.text
    assert act_detail.json()["title"] == act["title"]
    assert act_detail.json().get("my_enrollment") is None

    act_cover = client.get(f"/api/miniapp/activities/{act['id']}/cover", params={"token": token})
    assert act_cover.status_code == 200, act_cover.text
    assert act_cover.headers["content-type"].startswith("image/jpeg")


def test_guest_is_rejected_from_audio_personal_and_write_endpoints(client: TestClient):
    h = _h(client)
    book = _mk_book_with_resources(client, h)
    act = _mk_activity(client, h)
    token = _guest_token(client)
    guest = _guest_headers(token)

    # 音频预检/音频流：访客不能播放任何音频
    perm = client.get(
        f"/api/miniapp/books/{book['id']}/audio-permission",
        params={"child_id": 1},
        headers=guest,
    )
    assert perm.status_code == 401, perm.text
    audio = client.get(
        f"/api/miniapp/books/{book['id']}/audio",
        params={"child_id": 1, "token": token},
    )
    assert audio.status_code == 401, audio.text

    # 个人数据 / 写操作 / 媒体短票 / 观察报告图
    assert client.get("/api/miniapp/children", headers=guest).status_code == 401, (
        "访客不能读取孩子列表"
    )
    assert client.post("/api/miniapp/media-ticket", headers=guest).status_code == 401, (
        "访客不能换取家长媒体短票"
    )
    assert (
        client.get(
            f"/api/miniapp/books/{book['id']}/progress", params={"child_id": 1}, headers=guest
        ).status_code
        == 401
    ), "访客不能读取个人阅读进度"
    assert (
        client.post(
            "/api/miniapp/reading/progress",
            json={"child_id": 1, "book_id": book["id"], "position": 10},
            headers=guest,
        ).status_code
        == 401
    ), "访客不能上报阅读进度"
    assert (
        client.post(
            f"/api/miniapp/activities/{act['id']}/enroll",
            json={"child_id": 1},
            headers=guest,
        ).status_code
        == 401
    ), "访客不能报名活动"
    assert (
        client.get("/api/miniapp/enrollments", params={"child_id": 1}, headers=guest).status_code
        == 401
    ), "访客不能读取个人报名"
    assert (
        client.get(
            "/api/miniapp/observation-images/private.jpg", params={"token": token}
        ).status_code
        == 401
    ), "访客不能读取观察报告图片"

    # 无凭证和伪造凭证仍按 401 拒绝
    assert client.get("/api/miniapp/books").status_code == 401
    assert (
        client.get(
            "/api/miniapp/books", headers={"Authorization": "Bearer not-a-real-token"}
        ).status_code
        == 401
    )


def test_parent_flows_unaffected_by_guest_mode(client: TestClient):
    h = _h(client)
    book = _mk_book_with_resources(client, h)
    act = _mk_activity(client, h)
    _, child, mini = _mk_parent_family(client, h, "13973110001", "家长孩子")

    books = client.get("/api/miniapp/books", headers=mini)
    assert books.status_code == 200, books.text
    assert any(row["id"] == book["id"] for row in books.json()["items"])

    detail = client.get(f"/api/miniapp/books/{book['id']}", headers=mini)
    assert detail.status_code == 200, detail.text

    acts = client.get("/api/miniapp/activities", params={"child_id": child["id"]}, headers=mini)
    assert acts.status_code == 200, acts.text
    row = next(item for item in acts.json() if item["id"] == act["id"])
    assert "my_enrollment" in row

    act_detail = client.get(
        f"/api/miniapp/activities/{act['id']}",
        params={"child_id": child["id"]},
        headers=mini,
    )
    assert act_detail.status_code == 200, act_detail.text
    assert "my_enrollment" in act_detail.json()

    # 家长缺 child_id 仍按既有口径 422，不能因为访客分支被放宽
    missing = client.get("/api/miniapp/activities", headers=mini)
    assert missing.status_code == 422, missing.text

    ticket = client.post("/api/miniapp/media-ticket", headers=mini)
    assert ticket.status_code == 200, ticket.text
    assert ticket.json()["ticket"]

    children = client.get("/api/miniapp/children", headers=mini)
    assert children.status_code == 200, children.text
    assert any(c["id"] == child["id"] for c in children.json()["children"])


def test_membership_guide_public_and_follows_config_center(client: TestClient):
    h = _h(client)
    r = client.get("/api/miniapp/membership/guide")
    assert r.status_code == 200, r.text
    assert "public" in r.headers.get("cache-control", "")
    body = r.json()
    assert body["configured"] is False
    assert body["address"] == "" and body["phone"] == "" and body["hours"] == ""

    plans = {p["order_type"]: p for p in body["plans"]}
    assert set(plans) == {"observation_fee", "formal_fee"}
    assert plans["observation_fee"]["label"] == "观察期会员"
    assert plans["observation_fee"]["amount"] == 500
    assert plans["observation_fee"]["period_days"] == 30
    assert plans["formal_fee"]["label"] == "年度正式会员"
    assert plans["formal_fee"]["amount"] == 6000
    assert plans["formal_fee"]["period_days"] == 365
    assert body["deposit_amount"] == 1200
    assert body["first_activity_fee"] == 99
    assert body["second_child_discount_percent"] == 90
    assert "children" not in body and "child_id" not in body

    updates = {
        "store_name": "测试线下阅读馆",
        "store_address": "上海市徐汇区测试路 88 号",
        "store_phone": "021-88886666",
        "store_hours": "周二至周日 09:00-20:00",
        "observation_fee": "520",
        "observation_period_days": "45",
        "formal_fee": "6200",
        "formal_period_days": "400",
        "second_child_discount_percent": "85",
        "deposit_amount": "1300",
        "first_activity_fee": "109",
    }
    for key, value in updates.items():
        rr = client.put(
            f"/api/admin/configs/{key}",
            json={"value": value, "reason": "批311会员引导配置联动"},
            headers=h,
        )
        assert rr.status_code == 200, f"{key}: {rr.status_code} {rr.text}"

    r2 = client.get("/api/miniapp/membership/guide")
    assert r2.status_code == 200, r2.text
    body2 = r2.json()
    assert body2["configured"] is True
    assert body2["store_name"] == updates["store_name"]
    assert body2["address"] == updates["store_address"]
    assert body2["phone"] == updates["store_phone"]
    assert body2["hours"] == updates["store_hours"]
    plans2 = {p["order_type"]: p for p in body2["plans"]}
    assert plans2["observation_fee"]["amount"] == 520
    assert plans2["observation_fee"]["period_days"] == 45
    assert plans2["formal_fee"]["amount"] == 6200
    assert plans2["formal_fee"]["period_days"] == 400
    assert body2["second_child_discount_percent"] == 85
    assert body2["deposit_amount"] == 1300
    assert body2["first_activity_fee"] == 109

    # 访客 token 也能读取会员引导（无需孩子档案）
    guest = _guest_headers(_guest_token(client))
    r3 = client.get("/api/miniapp/membership/guide", headers=guest)
    assert r3.status_code == 200, r3.text
    assert r3.json()["address"] == updates["store_address"]
