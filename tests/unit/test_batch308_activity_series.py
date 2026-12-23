# tests/unit/test_batch308_activity_series.py — 批 308 常驻活动（99 元亲子体验课）
"""覆盖常驻活动规则与 99 元体验课资格守卫（HTTP + 真实 MySQL）：

- 每周固定规则自动生成未来 8 周独立场次；幂等；暂停/恢复补生成；结束日期上限；
- 修改规则只同步未开始且无有效报名的未来场次；已有报名的场次保持原条件；
- `non_member_once`：仅非会员、每孩子限一次（已签到永久锁定；已收款未签到且活动结束也视为已使用）；
  同时只能有一条活跃报名，取消后可再报；家长报名与管理端代建单共用同一守卫；
- 小程序活动列表/详情返回常驻标记、排期文案与不可报名原因；封面上传与引用集。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from io import BytesIO

from fastapi.testclient import TestClient

from backend.domain.activity.models import Activity
from backend.domain.admin.models import AuditLog


def _h(client: TestClient, username: str = "admin") -> dict:
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _mk_family(client: TestClient, h: dict, phone: str, name: str, *, member: bool = False):
    p = client.post(
        "/api/admin/members/parents", json={"name": "家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": name}, headers=h
    ).json()
    if member:
        o = client.post(
            "/api/admin/orders",
            json={"child_id": c["id"], "order_type": "observation_fee"},
            headers=h,
        ).json()
        client.post(
            f"/api/admin/orders/{o['id']}/confirm-payment",
            json={"pay_method": "scan"},
            headers=h,
        )
    r = client.post("/api/miniapp/login", json={"phone": phone, "code": "1234"})
    mini = {"Authorization": f"Bearer {r.json()['token']}"}
    return c, mini


def _first_date() -> date:
    """未来 2 天开课（保证首场在未来，且落在 8 周窗口内恰好生成 8 场）。"""
    return date.today() + timedelta(days=2)


def _series_payload(**over) -> dict:
    fd = _first_date()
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
    payload.update(over)
    return payload


def _create_series(client: TestClient, h: dict, **over) -> dict:
    r = client.post("/api/admin/activity-series", json=_series_payload(**over), headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _series_sessions(client: TestClient, h: dict, series_id: int) -> list[dict]:
    r = client.get(f"/api/admin/activities?series_id={series_id}", headers=h)
    assert r.status_code == 200, r.text
    # 管理端列表按开始时间倒序；测试按时间正序取用
    return sorted(r.json(), key=lambda x: x["start_at"])


def _future(db, series_id: int) -> list[Activity]:
    rows = (
        db.query(Activity)
        .filter(Activity.series_id == series_id, Activity.is_deleted == 0)
        .order_by(Activity.start_at)
        .all()
    )
    return rows


def _enroll(client: TestClient, mini: dict, child_id: int, activity_id: int):
    return client.post(
        f"/api/miniapp/activities/{activity_id}/enroll",
        json={"child_id": child_id},
        headers=mini,
    )


def _confirm(client: TestClient, h: dict, order_id: int) -> None:
    r = client.post(
        f"/api/admin/orders/{order_id}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    assert r.status_code == 200, r.text


def test_create_series_generates_8_sessions_idempotent_and_filterable(client: TestClient, db):
    h = _h(client)
    created = _create_series(client, h)
    assert created["generated"] == 8
    assert created["series"]["future_sessions"] == 8
    assert created["series"]["weekly_text"].startswith("每周")
    assert created["series"]["enroll_rule_label"] == "仅非会员 · 每孩子限一次"
    sid = created["series"]["id"]

    # 场次按周排列、字段从模板复制、记录常驻标记与资格口径
    sessions = _series_sessions(client, h, sid)
    assert len(sessions) == 8
    assert all(s["fee"] == "99.00" for s in sessions)
    assert all(s["member_only"] is False for s in sessions)
    assert all(s["series_id"] == sid for s in sessions)
    assert all(s["enroll_rule"] == "non_member_once" for s in sessions)
    assert all(s["series_weekly_text"] == created["series"]["weekly_text"] for s in sessions)
    starts = [datetime.fromisoformat(s["start_at"]) for s in sessions]
    assert len(set(starts)) == 8
    assert all((b - a) == timedelta(days=7) for a, b in zip(starts, starts[1:], strict=False))

    # 规则列表
    series_list = client.get("/api/admin/activity-series", headers=h)
    assert series_list.status_code == 200
    assert [x["id"] for x in series_list.json()] == [sid]

    # 定时任务重跑幂等：不再新增
    task = client.post("/api/admin/tasks/recurring_activity_generate/run", headers=h)
    assert task.status_code == 200, task.text
    assert task.json()["status"] == "success"
    assert task.json()["processed"] == 0
    assert len(_series_sessions(client, h, sid)) == 8


def test_series_validation_and_end_date_boundary(client: TestClient):
    h = _h(client)
    fd = _first_date()
    bad_weekday = _series_payload(weekday=(fd.isoweekday() % 7) + 1)
    r = client.post("/api/admin/activity-series", json=bad_weekday, headers=h)
    assert r.status_code == 422
    assert "星期" in r.text

    past = _series_payload(
        first_date=(date.today() - timedelta(days=3)).isoformat(),
        weekday=(date.today() - timedelta(days=3)).isoweekday(),
    )
    r = client.post("/api/admin/activity-series", json=past, headers=h)
    assert r.status_code == 422
    assert "不能早于今天" in r.text

    r = client.post(
        "/api/admin/activity-series",
        json=_series_payload(enroll_rule="unknown_rule"),
        headers=h,
    )
    assert r.status_code == 422

    # 结束日期只生成含当天在内的前 3 场（首次 + 7 天 + 14 天）
    end = fd + timedelta(days=14)
    created = _create_series(client, h, end_date=end.isoformat())
    assert created["generated"] == 3
    starts = [s["start_at"][:10] for s in _series_sessions(client, h, created["series"]["id"])]
    assert starts == [fd.isoformat(), (fd + timedelta(days=7)).isoformat(), end.isoformat()]


def test_pause_stops_generation_and_resume_replenishes(client: TestClient, db):
    h = _h(client)
    created = _create_series(client, h)
    sid = created["series"]["id"]

    p = client.post(f"/api/admin/activity-series/{sid}/pause", headers=h)
    assert p.status_code == 200, p.text
    assert p.json()["series"]["status"] == "paused"
    # 已生成场次保留
    assert len(_series_sessions(client, h, sid)) == 8

    # 模拟窗口推进：删掉一场未开始的空闲场次；暂停期间定时任务不补
    victim = _future(db, sid)[0]
    db.query(Activity).filter(Activity.id == victim.id).delete()
    db.commit()
    task = client.post("/api/admin/tasks/recurring_activity_generate/run", headers=h)
    assert task.json()["processed"] == 0
    assert len(_series_sessions(client, h, sid)) == 7

    r = client.post(f"/api/admin/activity-series/{sid}/resume", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["series"]["status"] == "active"
    assert r.json()["generated"] == 1
    assert r.json()["series"]["future_sessions"] == 8

    actions = {
        row[0] for row in db.query(AuditLog.action).filter(AuditLog.target_id == str(sid)).all()
    }
    assert {"activity_series.create", "activity_series.pause", "activity_series.resume"} <= actions


def test_update_series_syncs_free_sessions_but_protects_enrolled(client: TestClient, db):
    h = _h(client)
    created = _create_series(client, h, max_quota=5)
    sid = created["series"]["id"]
    sessions = _series_sessions(client, h, sid)
    first_id = sessions[0]["id"]

    child, mini = _mk_family(client, h, "13800000801", "体验孩")
    r = _enroll(client, mini, child["id"], first_id)
    assert r.status_code == 200, r.text
    assert r.json()["enrollment"]["status"] == "pending_payment"

    # 改名称/费用/地点（排期不变）：7 场空闲未来场次同步，有报名的 1 场保持原条件
    upd = client.put(
        f"/api/admin/activity-series/{sid}",
        json={"title": "99 元亲子课（新）", "fee": "120", "location": "新教室"},
        headers=h,
    )
    assert upd.status_code == 200, upd.text
    body = upd.json()
    assert body["protected"] == 1
    assert body["updated"] == 7
    assert body["generated"] == 0

    rows = {a.id: a for a in _future(db, sid)}
    protected = rows[first_id]
    assert protected.title == "99 元亲子体验课"
    assert str(protected.fee) == "99.00"
    assert protected.location == "馆内一层阅读区"
    others = [a for a in rows.values() if a.id != first_id]
    assert len(others) == 7
    assert all(a.title == "99 元亲子课（新）" and str(a.fee) == "120.00" for a in others)
    assert all(a.location == "新教室" for a in others)

    # 改排期（10:00 → 15:00）：空闲的 7 场取消并新建 8 场；有报名的那场仍保留 10:00
    upd2 = client.put(
        f"/api/admin/activity-series/{sid}",
        json={"start_time": "15:00"},
        headers=h,
    )
    assert upd2.status_code == 200, upd2.text
    b2 = upd2.json()
    assert b2["protected"] == 1
    assert b2["cancelled"] == 7
    assert b2["generated"] == 8
    db.rollback()  # 结束旧快照事务，读取 HTTP 请求已提交的最新状态
    rows2 = _future(db, sid)
    still = [a for a in rows2 if a.id == first_id][0]
    assert still.status == Activity.STATUS_PUBLISHED
    assert still.start_at.hour == 10
    cancelled = [a for a in rows2 if a.status == Activity.STATUS_CANCELLED]
    assert len(cancelled) == 7
    new_ones = [a for a in rows2 if a.status == Activity.STATUS_PUBLISHED and a.id != first_id]
    assert len(new_ones) == 8
    assert all(a.start_at.hour == 15 for a in new_ones)


def test_non_member_once_member_rejected_and_block_reason(client: TestClient):
    h = _h(client)
    created = _create_series(client, h)
    sid = created["series"]["id"]
    first_id = _series_sessions(client, h, sid)[0]["id"]

    member_kid, member_mini = _mk_family(client, h, "13800000802", "会员孩", member=True)
    r = _enroll(client, member_mini, member_kid["id"], first_id)
    assert r.status_code == 422
    assert "仅面向非会员" in r.json()["detail"]

    # 管理端代建活动订单同样被拦（不能绕过资格）
    ao = client.post(
        "/api/admin/orders",
        json={"child_id": member_kid["id"], "order_type": "activity_fee", "activity_id": first_id},
        headers=h,
    )
    assert ao.status_code == 422
    assert "仅面向非会员" in ao.text

    detail = client.get(
        f"/api/miniapp/activities/{first_id}?child_id={member_kid['id']}",
        headers=member_mini,
    ).json()
    assert detail["enroll_rule"] == "non_member_once"
    assert detail["series_id"] == sid
    assert detail["series_weekly_text"]
    assert "仅面向非会员" in detail["enroll_block_reason"]

    # 非会员无阻断原因；管理端可代建单（占名额、待收款）
    non_kid, non_mini = _mk_family(client, h, "13800000803", "非会员孩")
    detail2 = client.get(
        f"/api/miniapp/activities/{first_id}?child_id={non_kid['id']}",
        headers=non_mini,
    ).json()
    assert detail2.get("enroll_block_reason") is None
    ao2 = client.post(
        "/api/admin/orders",
        json={"child_id": non_kid["id"], "order_type": "activity_fee", "activity_id": first_id},
        headers=h,
    )
    assert ao2.status_code == 200, ao2.text
    assert ao2.json()["amount"] == "99.00"


def test_non_member_once_single_active_and_cancel_restores(client: TestClient):
    h = _h(client)
    created = _create_series(client, h, fee="0")
    sid = created["series"]["id"]
    sessions = _series_sessions(client, h, sid)
    assert len(sessions) == 8
    kid, mini = _mk_family(client, h, "13800000804", "免费体验孩")

    e1 = _enroll(client, mini, kid["id"], sessions[0]["id"])
    assert e1.status_code == 200, e1.text
    assert e1.json()["enrollment"]["status"] == "enrolled"

    # 同时只能有一条活跃报名（跨周互斥）
    e2 = _enroll(client, mini, kid["id"], sessions[1]["id"])
    assert e2.status_code == 422
    assert "已有其它场次" in e2.json()["detail"]

    # 取消未参加的报名 → 释放资格，可报下一周
    c = client.post(
        f"/api/miniapp/enrollments/{e1.json()['enrollment']['id']}/cancel",
        json={"child_id": kid["id"]},
        headers=mini,
    )
    assert c.status_code == 200, c.text
    e3 = _enroll(client, mini, kid["id"], sessions[1]["id"])
    assert e3.status_code == 200, e3.text
    assert e3.json()["enrollment"]["status"] == "enrolled"


def test_checked_in_locks_once_and_paid_no_show_consumes(client: TestClient, db):
    h = _h(client)
    created = _create_series(client, h)
    sid = created["series"]["id"]
    sessions = _series_sessions(client, h, sid)
    first_id, second_id = sessions[0]["id"], sessions[1]["id"]

    kid, mini = _mk_family(client, h, "13800000805", "签到孩")
    e = _enroll(client, mini, kid["id"], first_id)
    assert e.status_code == 200, e.text
    _confirm(client, h, e.json()["order_id"])

    # 把场次挪到签到窗内并扫码签到 → 永久锁定
    a = db.query(Activity).filter(Activity.id == first_id).first()
    now = datetime.now()
    a.start_at = now - timedelta(minutes=10)
    a.end_at = now + timedelta(hours=1)
    db.commit()
    ticket = e.json()["enrollment"]["ticket_code"]
    s = client.post("/api/admin/activity-signin", json={"ticket_code": ticket}, headers=h)
    assert s.status_code == 200, s.text

    e_next = _enroll(client, mini, kid["id"], second_id)
    assert e_next.status_code == 422
    assert "每孩子限一次" in e_next.json()["detail"]

    # 管理端代建单同样被“已参加过”拦住
    ao = client.post(
        "/api/admin/orders",
        json={"child_id": kid["id"], "order_type": "activity_fee", "activity_id": second_id},
        headers=h,
    )
    assert ao.status_code == 422
    assert "每孩子限一次" in ao.text

    # 已收款但未签到、活动已结束 → 视为已使用（永久锁定）
    kid2, mini2 = _mk_family(client, h, "13800000806", "未到孩")
    third = sessions[2]["id"]
    e2 = _enroll(client, mini2, kid2["id"], third)
    assert e2.status_code == 200, e2.text
    _confirm(client, h, e2.json()["order_id"])
    c = db.query(Activity).filter(Activity.id == third).first()
    c.start_at = datetime.now() - timedelta(hours=3)
    c.end_at = datetime.now() - timedelta(hours=2)
    c.status = Activity.STATUS_FINISHED
    db.commit()

    e2_next = _enroll(client, mini2, kid2["id"], second_id)
    assert e2_next.status_code == 422
    assert "每孩子限一次" in e2_next.json()["detail"]


def test_series_list_marks_sessions_and_cover_upload_propagates(client: TestClient, db):
    h = _h(client)
    created = _create_series(client, h)
    sid = created["series"]["id"]

    # 小程序近期活动列表带常驻标记与资格规则
    kid, mini = _mk_family(client, h, "13800000807", "列表孩")
    listing = client.get(f"/api/miniapp/activities?child_id={kid['id']}", headers=mini)
    assert listing.status_code == 200, listing.text
    mine = [x for x in listing.json() if x.get("series_id") == sid]
    assert len(mine) == 8
    assert all(x["enroll_rule"] == "non_member_once" for x in mine)
    assert all(x["series_weekly_text"] for x in mine)

    # 封面上传 → 同步到未开始且无报名的未来场次；媒体端点可取；进入媒体引用集
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (400, 260), (180, 140, 100)).save(buf, "PNG")
    up = client.post(
        f"/api/admin/activity-series/{sid}/cover",
        files={"file": ("cover.png", buf.getvalue(), "image/png")},
        headers=h,
    )
    assert up.status_code == 200, up.text
    rel = up.json()["cover_path"]
    assert rel.startswith("cover/activity_series/")
    assert all(a.cover_path == rel for a in _future(db, sid))

    token = h["Authorization"].split(" ", 1)[1]
    media = client.get(f"/api/admin/activity-series/{sid}/cover-media?token={token}")
    assert media.status_code == 200
    assert media.headers["content-type"].startswith("image/jpeg")

    from backend.domain.admin.media_service import collect_referenced

    assert rel in collect_referenced(db)


def test_regular_activity_unaffected_by_series_guard(client: TestClient):
    h = _h(client)
    # 普通活动（无 series）仍按 member_only 口径：非会员可报免费开放活动
    start = datetime.now() + timedelta(days=5)
    r = client.post(
        "/api/admin/activities",
        json={
            "title": "普通读书会",
            "activity_type": "book_club",
            "start_at": start.isoformat(),
            "end_at": (start + timedelta(hours=2)).isoformat(),
            "location": "馆内",
            "max_quota": 5,
            "fee": "0",
            "member_only": False,
        },
        headers=h,
    )
    assert r.status_code == 200, r.text
    aid = r.json()["id"]
    kid, mini = _mk_family(client, h, "13800000808", "普孩")
    e = _enroll(client, mini, kid["id"], aid)
    assert e.status_code == 200, e.text
    assert e.json()["enrollment"]["status"] == "enrolled"
    detail = client.get(f"/api/miniapp/activities/{aid}?child_id={kid['id']}", headers=mini).json()
    assert detail["series_id"] is None
    assert detail["enroll_rule"] is None
    # 报名记录仍在
    assert (
        client.get(f"/api/miniapp/enrollments?child_id={kid['id']}", headers=mini).json()[0][
            "activity_id"
        ]
        == aid
    )
