# tests/unit/test_batch313_activity_delete.py — 批 313 活动类型落库与活动删除（含媒体清理）
"""覆盖：

- 活动创建按所选 `activity_type` 落库并在列表/详情返回（修复前端编辑回显问题的后端基线）；
- 删除无报名活动：软删 + 审计 `activity.delete` + 封面/图文配图物理删除 + 媒体引用集清理；
- 任意报名记录（含已取消）均拦截删除（409），活动/图片保留；
- 权限（未登录 401）、不存在 404、重复删除 404；
- 常驻场次删除后不重建（软删占位），共享常驻封面不被误删。
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta
from io import BytesIO

from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.domain.activity.models import Activity, ActivityEnrollment, ActivitySeries
from backend.domain.activity.series_service import ActivitySeriesService
from backend.domain.admin.media_service import collect_referenced
from backend.domain.admin.models import AuditLog
from tests.unit.test_wm10_concurrency import _family


def _h(client: TestClient, username: str = "admin") -> dict:
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _png() -> bytes:
    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (120, 80), (140, 180, 200)).save(buf, "PNG")
    return buf.getvalue()


def _mk_activity(client: TestClient, h: dict, title: str, **over) -> dict:
    start = datetime.now() + timedelta(days=5)
    payload = {
        "title": title,
        "activity_type": "book_club",
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(hours=2)).isoformat(),
        "location": "馆内一层",
        "max_quota": 5,
        "fee": 0,
        "member_only": False,
        "description": "删除测试活动",
    }
    payload.update(over)
    r = client.post("/api/admin/activities", json=payload, headers=h)
    assert r.status_code == 200, r.text
    return r.json()


def _upload_cover(client: TestClient, h: dict, activity_id: int) -> str:
    r = client.post(
        f"/api/admin/activities/{activity_id}/cover",
        files={"file": ("cover.png", _png(), "image/png")},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()["cover_path"]


def _upload_detail_image(client: TestClient, h: dict, activity_id: int) -> str:
    r = client.post(
        f"/api/admin/activities/{activity_id}/detail-images",
        files={"file": ("detail.png", _png(), "image/png")},
        headers=h,
    )
    assert r.status_code == 200, r.text
    return r.json()["path"]


def _abs_upload(rel: str) -> str:
    root = os.path.abspath(get_settings().UPLOADS_DIR)
    return os.path.abspath(os.path.join(root, rel))


def _series_payload() -> dict:
    fd = date.today() + timedelta(days=2)
    return {
        "title": "常驻删除测试场次",
        "activity_type": "parent_child",
        "weekday": fd.isoweekday(),
        "start_time": "10:00",
        "duration_minutes": 90,
        "first_date": fd.isoformat(),
        "end_date": None,
        "location": "馆内一层阅读区",
        "max_quota": 10,
        "fee": "0",
        "enroll_rule": "standard",
        "member_only": False,
        "enroll_deadline_hours_before": 0,
        "description": "常驻删除测试",
    }


def test_activity_create_persists_requested_types(client: TestClient):
    h = _h(client)
    types = [
        "lecture",
        "book_club",
        "experience_sharing",
        "award_ceremony",
        "theme_reading",
        "parent_child",
    ]
    ids = {}
    for t in types:
        created = _mk_activity(client, h, f"类型测试-{t}", activity_type=t)
        ids[t] = created["id"]

    listed = {
        row["id"]: row["activity_type"]
        for row in client.get("/api/admin/activities", headers=h).json()
    }
    for t, aid in ids.items():
        assert listed[aid] == t, f"{t} 落库/列表类型不符：{listed[aid]}"
        detail = client.get(f"/api/admin/activities/{aid}", headers=h)
        assert detail.status_code == 200, detail.text
        assert detail.json()["activity_type"] == t


def test_delete_activity_cleans_media_refs_and_audit(client: TestClient, db):
    h = _h(client)
    act = _mk_activity(client, h, "待删除活动", activity_type="lecture")
    aid = act["id"]
    cover_rel = _upload_cover(client, h, aid)
    detail_rel = _upload_detail_image(client, h, aid)
    blocks = [
        {"type": "paragraph", "text": "活动介绍"},
        {"type": "image", "path": detail_rel, "caption": "现场图"},
    ]
    put = client.put(
        f"/api/admin/activities/{aid}/detail-blocks", json={"blocks": blocks}, headers=h
    )
    assert put.status_code == 200, put.text
    assert os.path.isfile(_abs_upload(cover_rel))
    assert os.path.isfile(_abs_upload(detail_rel))

    _p, child, mini = _family(client, h, "13900031301", "删除孩")
    before = client.get(
        f"/api/miniapp/activities/{aid}", params={"child_id": child["id"]}, headers=mini
    )
    assert before.status_code == 200, before.text

    r = client.delete(f"/api/admin/activities/{aid}", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {
        "id": aid,
        "title": "待删除活动",
        "deleted": True,
        "cover_removed": True,
        "detail_images_removed": 1,
    }
    assert not os.path.exists(_abs_upload(cover_rel)), "封面文件应被删除"
    assert not os.path.exists(_abs_upload(detail_rel)), "图文配图应被删除"

    db.expire_all()
    row = db.query(Activity).filter(Activity.id == aid).first()
    assert row is not None and row.is_deleted == 1
    assert row.cover_path is None and row.detail_blocks is None
    assert cover_rel not in collect_referenced(db)
    assert detail_rel not in collect_referenced(db)

    listed_ids = [x["id"] for x in client.get("/api/admin/activities", headers=h).json()]
    assert aid not in listed_ids
    assert client.get(f"/api/admin/activities/{aid}", headers=h).status_code == 404
    after = client.get(
        f"/api/miniapp/activities/{aid}", params={"child_id": child["id"]}, headers=mini
    )
    assert after.status_code == 404
    # 再删一次 → 404（软删后不可见）
    assert client.delete(f"/api/admin/activities/{aid}", headers=h).status_code == 404
    # 封面/配图媒体端点也不可再取
    token = h["Authorization"].split(" ", 1)[1]
    assert client.get(f"/api/admin/activities/{aid}/cover-media?token={token}").status_code == 404
    audits = (
        db.query(AuditLog)
        .filter(AuditLog.action == "activity.delete", AuditLog.target_id == str(aid))
        .all()
    )
    assert len(audits) == 1
    assert "待删除活动" in str(audits[0].detail)


def test_delete_activity_blocked_when_any_enrollment(client: TestClient, db):
    h = _h(client)
    act = _mk_activity(client, h, "有报名活动", fee=0)
    aid = act["id"]
    cover_rel = _upload_cover(client, h, aid)
    _p, child, mini = _family(client, h, "13900031302", "报名孩")
    enroll = client.post(
        f"/api/miniapp/activities/{aid}/enroll", json={"child_id": child["id"]}, headers=mini
    )
    assert enroll.status_code == 200, enroll.text
    eid = enroll.json()["enrollment"]["id"]

    r = client.delete(f"/api/admin/activities/{aid}", headers=h)
    assert r.status_code == 409, r.text
    assert "报名记录" in r.json()["detail"]
    assert os.path.isfile(_abs_upload(cover_rel))
    assert aid in [x["id"] for x in client.get("/api/admin/activities", headers=h).json()]

    # 取消报名后仍有历史记录 → 依然拦截删除
    cancel = client.post(
        f"/api/miniapp/enrollments/{eid}/cancel",
        json={"child_id": child["id"]},
        headers=mini,
    )
    assert cancel.status_code == 200, cancel.text
    r2 = client.delete(f"/api/admin/activities/{aid}", headers=h)
    assert r2.status_code == 409, r2.text
    db.expire_all()
    assert db.query(ActivityEnrollment).filter(ActivityEnrollment.activity_id == aid).count() == 1
    assert db.query(Activity).filter(Activity.id == aid).first().is_deleted == 0


def test_delete_activity_auth_and_not_found(client: TestClient):
    h = _h(client)
    assert client.delete("/api/admin/activities/99999").status_code == 401
    assert client.delete("/api/admin/activities/99999", headers=h).status_code == 404


def test_delete_series_session_keeps_shared_cover_and_not_regenerated(client: TestClient, db):
    h = _h(client)
    created = client.post("/api/admin/activity-series", json=_series_payload(), headers=h)
    assert created.status_code == 200, created.text
    sid = created.json()["series"]["id"]
    assert created.json()["generated"] == 8
    up = client.post(
        f"/api/admin/activity-series/{sid}/cover",
        files={"file": ("series.png", _png(), "image/png")},
        headers=h,
    )
    assert up.status_code == 200, up.text
    cover_rel = up.json()["cover_path"]
    assert cover_rel.startswith("cover/activity_series/")
    assert os.path.isfile(_abs_upload(cover_rel))

    sessions = (
        db.query(Activity)
        .filter(Activity.series_id == sid, Activity.is_deleted == 0)
        .order_by(Activity.start_at)
        .all()
    )
    assert len(sessions) == 8
    assert all(a.cover_path == cover_rel for a in sessions)
    target_id = sessions[0].id

    r = client.delete(f"/api/admin/activities/{target_id}", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["cover_removed"] is False, "共享的常驻规则封面不能删"
    assert os.path.isfile(_abs_upload(cover_rel)), "共享封面文件必须保留"

    db.expire_all()
    deleted = db.query(Activity).filter(Activity.id == target_id).first()
    assert deleted.is_deleted == 1 and deleted.cover_path is None
    assert cover_rel in collect_referenced(db)
    remaining = (
        db.query(Activity).filter(Activity.series_id == sid, Activity.is_deleted == 0).count()
    )
    assert remaining == 7

    # 触发常驻场次生成：软删场次占据唯一槽位，不重建、不报唯一索引冲突
    generated = ActivitySeriesService(db).generate_for_active_series()
    assert generated == 0
    db.expire_all()
    after = db.query(Activity).filter(Activity.series_id == sid, Activity.is_deleted == 0).count()
    assert after == 7
    assert db.query(ActivitySeries).filter(ActivitySeries.id == sid).first().cover_path == cover_rel
