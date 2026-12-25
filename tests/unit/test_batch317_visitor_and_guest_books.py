# tests/unit/test_batch317_visitor_and_guest_books.py — 批 317 访客活动手机号报名/签到/书城 10 本上限
"""覆盖甲方 2026-12-25 口径：

- 访客书城上限 10 本：忽略搜索/筛选/排序/分页；访客详情/封面仅允许这 10 本；家长不受影响；
- 仅 99 元亲子活动（enroll_rule=non_member_once）支持访客微信手机号登记；其他活动 422；
- 手机号由服务端用微信 phone_code 换取（不信任前端直接传号）；重复登记幂等；占名额；
- 后台报名名单返回完整手机号；店员点击签到（沿用签到窗）、取消释放名额；删除活动有访客记录 409；
- 活动取消联动取消未签到访客；活动结束 30 天后自动清理访客手机号记录。
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import func

from backend.config import get_settings
from backend.domain.activity.models import (
    Activity,
    ActivityVisitorEnrollment,
)
from backend.domain.catalog.models import Book
from backend.domain.identity.models import Parent
from tests.unit.helpers import next_isbn


def _h(client: TestClient, username: str = "admin") -> dict:
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _guest_headers(client: TestClient) -> tuple[dict, str]:
    r = client.post("/api/miniapp/guest/session", json={})
    assert r.status_code == 200, r.text
    tok = r.json()["token"]
    return {"Authorization": f"Bearer {tok}"}, tok


def _mk_activity(db, **over):
    start = over.pop("start_at", datetime.now() + timedelta(minutes=30))
    payload = {
        "title": "99 元亲子体验课",
        "activity_type": "parent_child",
        "start_at": start,
        "end_at": start + timedelta(hours=2),
        "location": "馆内一层阅读区",
        "max_quota": 2,
        "fee": Decimal("99"),
        "member_only": 0,
        "status": Activity.STATUS_PUBLISHED,
        "enroll_rule": "non_member_once",
        "description": "",
    }
    payload.update(over)
    a = Activity(**payload)
    db.add(a)
    db.commit()
    db.refresh(a)
    return a


def _patch_phone(monkeypatch, state: dict):
    async def _fake(phone_code: str):
        return state["phone"]

    monkeypatch.setattr(
        "backend.integrations.wechat.auth.WeChatAuth.get_phone_number",
        staticmethod(_fake),
    )


def _parent_headers(client: TestClient, db, phone: str = "13800009991") -> dict:
    db.add(Parent(name="批317家长", phone=phone))
    db.commit()
    r = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_guest_books_capped_to_ten_and_bypass_blocked(client: TestClient, db):
    made: list[Book] = []
    for i in range(12):
        b = Book(isbn=next_isbn(), title=f"批317图书{i:02d}", author="测试", word_count=100)
        db.add(b)
        made.append(b)
    db.commit()
    for b in made:
        db.refresh(b)
    allowed_ids = [b.id for b in reversed(made[-10:])]  # 默认最新（id desc）前 10 本
    blocked = made[0]
    title_dir = os.path.join(os.path.abspath(get_settings().UPLOADS_DIR), "cover", "batch317")
    os.makedirs(title_dir, exist_ok=True)
    cover_file = os.path.join(title_dir, "blocked.jpg")
    with open(cover_file, "wb") as fh:
        fh.write(b"\xff\xd8\xff\xd9")
    blocked.cover_path = "cover/batch317/blocked.jpg"
    db.commit()
    try:
        gh, gtok = _guest_headers(client)
        r = client.get(
            "/api/miniapp/books",
            params={"keyword": "批317图书00", "page": 2, "page_size": 100, "sort": "ar_asc"},
            headers=gh,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["items"]) == 10
        assert body["total"] == 10
        assert [x["id"] for x in body["items"]] == allowed_ids  # 忽略筛选/分页，固定最新前 10
        assert blocked.id not in [x["id"] for x in body["items"]]

        ok = client.get(f"/api/miniapp/books/{allowed_ids[0]}", headers=gh)
        assert ok.status_code == 200, ok.text
        blocked_detail = client.get(f"/api/miniapp/books/{blocked.id}", headers=gh)
        assert blocked_detail.status_code == 404, blocked_detail.text
        blocked_cover = client.get(f"/api/miniapp/covers/{blocked.id}", params={"token": gtok})
        assert blocked_cover.status_code == 404, blocked_cover.text

        # 家长登录不受上限影响：可按关键词查到被访客限制的那本
        ph = _parent_headers(client, db)
        pr = client.get(
            "/api/miniapp/books",
            params={"keyword": "批317图书00", "page": 1, "page_size": 20},
            headers=ph,
        )
        assert pr.status_code == 200, pr.text
        assert blocked.id in [x["id"] for x in pr.json()["items"]]
        assert client.get(f"/api/miniapp/books/{blocked.id}", headers=ph).status_code == 200
    finally:
        if os.path.isfile(cover_file):
            os.remove(cover_file)


def test_visitor_enroll_only_99_activity_with_wechat_phone(client: TestClient, db, monkeypatch):
    state = {"phone": "13800138001"}
    _patch_phone(monkeypatch, state)
    activity = _mk_activity(db)
    normal = _mk_activity(db, title="普通读书会", enroll_rule=None, fee=Decimal("0"))
    gh, _gtok = _guest_headers(client)

    # 非 99 元活动明确拒绝
    r0 = client.post(
        f"/api/miniapp/activities/{normal.id}/visitor-enroll",
        json={"phone_code": "wx-code"},
        headers=gh,
    )
    assert r0.status_code == 422 and "99 元亲子体验活动" in r0.json()["detail"], r0.text
    # 未授权 code
    r_missing = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll", json={}, headers=gh
    )
    assert r_missing.status_code == 422, r_missing.text

    r1 = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-code-1"},
        headers=gh,
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["status"] == "registered" and b1["already"] is False
    assert b1["phone_masked"] == "138****8001"
    assert "13800138001" not in r1.text  # 回执不写真号

    # 重复登记幂等：不再占第二个名额
    r_dup = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-code-1b"},
        headers=gh,
    )
    assert r_dup.status_code == 200 and r_dup.json()["already"] is True
    assert r_dup.json()["id"] == b1["id"]

    db.expire_all()
    assert (
        db.query(func.count(ActivityVisitorEnrollment.id))
        .filter(ActivityVisitorEnrollment.activity_id == activity.id)
        .scalar()
        == 1
    )
    detail = client.get(f"/api/miniapp/activities/{activity.id}", headers=gh).json()
    assert detail["quota_used"] == 1

    # 微信手机号获取失败 → 422
    async def _none(code: str):
        return None

    monkeypatch.setattr(
        "backend.integrations.wechat.auth.WeChatAuth.get_phone_number",
        staticmethod(_none),
    )
    rf = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-bad"},
        headers=gh,
    )
    assert rf.status_code == 422, rf.text

    # 微信接口异常（网络/解析）→ 422 友好提示，不冒 500
    async def _boom(code: str):
        raise RuntimeError("wechat unavailable")

    monkeypatch.setattr(
        "backend.integrations.wechat.auth.WeChatAuth.get_phone_number",
        staticmethod(_boom),
    )
    rb = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-boom"},
        headers=gh,
    )
    assert rb.status_code == 422 and "手机号授权获取失败" in rb.json()["detail"], rb.text

    # 非访客 token（家长）不能调访客登记
    ph = _parent_headers(client, db)
    rp = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-code-2"},
        headers=ph,
    )
    assert rp.status_code == 403, rp.text


def test_visitor_admin_list_signin_cancel_and_quota_delete_cancel(
    client: TestClient, db, monkeypatch
):
    state = {"phone": "13800138002"}
    _patch_phone(monkeypatch, state)
    h = _h(client)
    gh, _ = _guest_headers(client)
    activity = _mk_activity(db, max_quota=2)

    r1 = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-1"},
        headers=gh,
    )
    assert r1.status_code == 200, r1.text
    v1 = r1.json()["id"]
    state["phone"] = "13800138003"
    r2 = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-2"},
        headers=gh,
    )
    assert r2.status_code == 200, r2.text
    v2 = r2.json()["id"]
    # 名额已满
    state["phone"] = "13800138004"
    r3 = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-3"},
        headers=gh,
    )
    assert r3.status_code == 409 and "名额已满" in r3.json()["detail"], r3.text

    # 管理端清单返回完整手机号（店员现场核对）
    lst = client.get(f"/api/admin/activities/{activity.id}/visitor-enrollments", headers=h)
    assert lst.status_code == 200, lst.text
    rows = lst.json()
    assert {r["phone"] for r in rows} == {"13800138002", "13800138003"}
    assert all(r["status"] == "registered" for r in rows)

    # 未登录/家长无权限
    assert client.get(f"/api/admin/activities/{activity.id}/visitor-enrollments").status_code == 401

    # 店员点击签到（现在处于 start_at-60min 窗口内）
    s1 = client.post(
        f"/api/admin/activities/{activity.id}/visitor-enrollments/{v1}/signin", headers=h
    )
    assert s1.status_code == 200, s1.text
    assert s1.json()["status"] == "checked_in" and s1.json()["checked_in_at"]
    assert s1.json()["phone"] == "13800138002"
    # 重复签到 409
    s1b = client.post(
        f"/api/admin/activities/{activity.id}/visitor-enrollments/{v1}/signin", headers=h
    )
    assert s1b.status_code == 409, s1b.text
    # 审计含 visitor_signin 且手机号脱敏
    db.expire_all()
    import json as _json

    from backend.domain.admin.models import AuditLog

    logs = (
        db.query(AuditLog)
        .filter(AuditLog.action == "activity.visitor_signin")
        .order_by(AuditLog.id.desc())
        .all()
    )
    assert logs and "13800138002" not in _json.dumps(logs[0].detail, ensure_ascii=False)
    assert "138****8002" in _json.dumps(logs[0].detail, ensure_ascii=False)

    # 取消未签到访客登记 → 释放名额 → 可再登记
    c2 = client.post(
        f"/api/admin/activities/{activity.id}/visitor-enrollments/{v2}/cancel", headers=h
    )
    assert c2.status_code == 200 and c2.json()["status"] == "cancelled", c2.text
    state["phone"] = "13800138005"
    r4 = client.post(
        f"/api/miniapp/activities/{activity.id}/visitor-enroll",
        json={"phone_code": "wx-4"},
        headers=gh,
    )
    assert r4.status_code == 200, r4.text
    # 已签到不可取消
    bad = client.post(
        f"/api/admin/activities/{activity.id}/visitor-enrollments/{v1}/cancel", headers=h
    )
    assert bad.status_code == 409, bad.text

    # 有访客记录的活动不能删除（409）
    d = client.delete(f"/api/admin/activities/{activity.id}", headers=h)
    assert d.status_code == 409 and "访客报名记录" in d.json()["detail"], d.text

    # 活动取消 → 未签到访客记录置 cancelled（已签到保留 checked_in）
    cancel = client.post(f"/api/admin/activities/{activity.id}/cancel", headers=h)
    assert cancel.status_code == 200, cancel.text
    db.expire_all()
    statuses = {
        r.id: r.status
        for r in db.query(ActivityVisitorEnrollment)
        .filter(ActivityVisitorEnrollment.activity_id == activity.id)
        .all()
    }
    assert statuses[v1] == "checked_in"
    assert statuses[v2] == "cancelled"


def test_visitor_purged_after_30_days_and_signin_window_enforced(
    client: TestClient, db, monkeypatch
):
    state = {"phone": "13800138006"}
    _patch_phone(monkeypatch, state)
    h = _h(client)
    gh, _ = _guest_headers(client)

    # 未到签到窗（活动 5 小时后开始）→ 不可签到
    future = _mk_activity(db, title="未到签到窗", start_at=datetime.now() + timedelta(hours=5))
    r = client.post(
        f"/api/miniapp/activities/{future.id}/visitor-enroll",
        json={"phone_code": "wx-f"},
        headers=gh,
    )
    assert r.status_code == 200, r.text
    early = client.post(
        f"/api/admin/activities/{future.id}/visitor-enrollments/{r.json()['id']}/signin",
        headers=h,
    )
    assert early.status_code == 422 and "签到通道未开启" in early.json()["detail"], early.text

    # 活动结束超过 30 天的访客手机号记录被清理
    old = _mk_activity(db, title="过期活动")
    start = datetime.now() - timedelta(days=40)
    old.start_at = start
    old.end_at = start + timedelta(hours=2)
    db.commit()
    stale = ActivityVisitorEnrollment(activity_id=old.id, phone="13800138099", status="registered")
    db.add(stale)
    db.commit()
    stale_id = stale.id
    lst = client.get(f"/api/admin/activities/{old.id}/visitor-enrollments", headers=h)
    assert lst.status_code == 200, lst.text
    assert all(x["id"] != stale_id for x in lst.json())
    db.expire_all()
    assert (
        db.query(ActivityVisitorEnrollment).filter(ActivityVisitorEnrollment.id == stale_id).first()
        is None
    )


def test_series_sync_protects_session_with_visitor_signup(client: TestClient, db, monkeypatch):
    """自检补丁：访客已登记的常驻场次与会员报名同口径受保护，不被模板同步/改期取消。"""
    state = {"phone": "13800138007"}
    _patch_phone(monkeypatch, state)
    h = _h(client)
    gh, _ = _guest_headers(client)
    fd = date.today() + timedelta(days=2)
    payload = {
        "title": "99 元亲子体验课",
        "activity_type": "parent_child",
        "weekday": fd.isoweekday(),
        "start_time": "10:00",
        "duration_minutes": 90,
        "first_date": fd.isoformat(),
        "end_date": None,
        "location": "馆内一层阅读区",
        "max_quota": 12,
        "fee": "99",
        "enroll_rule": "non_member_once",
        "member_only": False,
        "enroll_deadline_hours_before": 0,
        "description": "非会员专属体验课",
    }
    created = client.post("/api/admin/activity-series", json=payload, headers=h)
    assert created.status_code == 200, created.text
    sid = created.json()["series"]["id"]
    rows = client.get(f"/api/admin/activities?series_id={sid}", headers=h)
    assert rows.status_code == 200, rows.text
    sessions = sorted(rows.json(), key=lambda x: x["start_at"])
    assert len(sessions) == 8
    target_id = sessions[0]["id"]

    vr = client.post(
        f"/api/miniapp/activities/{target_id}/visitor-enroll",
        json={"phone_code": "wx-series"},
        headers=gh,
    )
    assert vr.status_code == 200, vr.text

    # 改名称 + 改排期（10:00 → 15:00）：有访客登记的场次保留原条件，其余 7 场取消并重建 8 场
    upd = client.put(
        f"/api/admin/activity-series/{sid}",
        json={"title": "99 元亲子体验课（改名）", "start_time": "15:00"},
        headers=h,
    )
    assert upd.status_code == 200, upd.text
    body = upd.json()
    assert body["protected"] == 1, body
    assert body["cancelled"] == 7 and body["generated"] == 8, body

    db.rollback()  # 结束旧快照事务，读取 HTTP 请求已提交的最新状态
    target = db.query(Activity).filter(Activity.id == target_id).first()
    assert target.status == Activity.STATUS_PUBLISHED
    assert target.title == "99 元亲子体验课"
    assert target.start_at.hour == 10
