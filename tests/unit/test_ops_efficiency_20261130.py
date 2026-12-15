# tests/unit/test_ops_efficiency_20261130.py — 管理端运营效率批（第一百九十五批）
"""甲方 2026-11-30 五条反馈 + 四项效率改造的**后端判据**（前端另有 tsc/构建与目视）。

覆盖三块：
  ① 会员门禁：评估报告（列表/上传/图片）与阅读档案只对
     **观察期 / 待评估 / 未到期正式会员**开放（复用 `Child.is_active_member`）；
     未入会 / 已过期 / 已退会 → 403（前端置灰之外的第二道）。
  ② 待办计数：`GET /members/children/attention-counts` 三个数字，
     且必须**不能被 `/members/children/{child_id}` 抢先匹配**（路由顺序坑）。
  ③ 列表筛选：`expiring_days`（N 天内到期，只算未过期正式）与 `missing_profile`（生日/性别缺），
     并与计数端点口径一致（徽标与列表不许各说一套）。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from backend.domain.identity.models import Child


def _parent(client, admin_headers, phone: str) -> int:
    r = client.post(
        "/api/admin/members/parents",
        json={"name": "运营效率家长", "phone": phone},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _child(client, admin_headers, parent_id: int, name: str, **extra) -> int:
    r = client.post(
        f"/api/admin/members/parents/{parent_id}/children",
        json={"name": name, **extra},
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _set_state(db, child_id: int, status: str, expire: date | None = None) -> None:
    row = db.query(Child).filter(Child.id == child_id).first()
    assert row is not None
    row.member_status = status
    row.member_expire = expire
    db.commit()


def _archive_endpoints(child_id: int) -> list[tuple[str, str]]:
    return [
        ("GET", f"/api/admin/children/{child_id}/observation-reports"),
        ("GET", f"/api/admin/children/{child_id}/reading"),
        ("GET", f"/api/admin/children/{child_id}/observation-images/observation/x.jpg"),
    ]


@pytest.mark.parametrize(
    "status", [Child.MEMBER_NONE, Child.MEMBER_EXPIRED, Child.MEMBER_WITHDRAWN]
)
def test_archive_blocked_for_non_members(client, admin_headers, db, status):
    """未入会 / 已过期 / 已退会：评估报告与阅读档案一律 403（不是空列表）。"""
    pid = _parent(client, admin_headers, "13800009801")
    cid = _child(client, admin_headers, pid, f"非会员-{status}")
    _set_state(db, cid, status)

    for method, url in _archive_endpoints(cid):
        r = client.request(method, url, headers=admin_headers)
        assert r.status_code == 403, f"{url} 应为 403（{status}），实际 {r.status_code}: {r.text}"

    # 上传也必须拦住（同一个门禁，不是只有读接口）
    r = client.post(
        f"/api/admin/children/{cid}/observation-reports",
        files=[("files", ("a.jpg", b"\xff\xd8\xff\xe0fake", "image/jpeg"))],
        data={"remark": ""},
        headers=admin_headers,
    )
    assert r.status_code == 403, r.text


@pytest.mark.parametrize(
    ("status", "expire_delta"),
    [
        (Child.MEMBER_OBSERVATION, None),
        (Child.MEMBER_PENDING_EVALUATION, None),
        (Child.MEMBER_FORMAL, 30),  # 未到期
    ],
)
def test_archive_allowed_for_active_members(client, admin_headers, db, status, expire_delta):
    """观察期 / 待评估 / 未到期正式：两个入口都放行（空数据也是 200）。"""
    pid = _parent(client, admin_headers, "13800009802")
    cid = _child(client, admin_headers, pid, f"有效会员-{status}")
    expire = date.today() + timedelta(days=expire_delta) if expire_delta else None
    _set_state(db, cid, status, expire)

    r = client.get(f"/api/admin/children/{cid}/observation-reports", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json() == []
    r = client.get(f"/api/admin/children/{cid}/reading", headers=admin_headers)
    assert r.status_code == 200, r.text
    assert r.json()["child_id"] == cid


def test_formal_member_expired_today_is_blocked(client, admin_headers, db):
    """正式会员到期日 = 今天 → 仍算有效（`>= today`）；昨天到期 → 403。"""
    pid = _parent(client, admin_headers, "13800009803")
    today_child = _child(client, admin_headers, pid, "今天到期")
    _set_state(db, today_child, Child.MEMBER_FORMAL, date.today())
    assert (
        client.get(f"/api/admin/children/{today_child}/reading", headers=admin_headers).status_code
        == 200
    )

    y_child = _child(client, admin_headers, pid, "昨天到期")
    _set_state(db, y_child, Child.MEMBER_FORMAL, date.today() - timedelta(days=1))
    assert (
        client.get(f"/api/admin/children/{y_child}/reading", headers=admin_headers).status_code
        == 403
    )


def test_attention_counts_endpoint_is_not_shadowed(client, admin_headers, db):
    """`attention-counts` 必须被自己的路由命中（被 `{child_id}` 抢先会 422）。"""
    pid = _parent(client, admin_headers, "13800009804")
    cid = _child(client, admin_headers, pid, "待评估孩")
    _set_state(db, cid, Child.MEMBER_PENDING_EVALUATION)

    r = client.get("/api/admin/members/children/attention-counts", headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {
        "pending_evaluation",
        "expiring_7d",
        "missing_profile",
        "archived",
        "deleted",
    }
    assert body["pending_evaluation"] >= 1


def test_counts_agree_with_list_filters(client, admin_headers, db):
    """徽标数字与列表 total 必须同口径（同一 `children_query` 实现）。"""
    pid = _parent(client, admin_headers, "13800009805")
    pending = _child(client, admin_headers, pid, "待评估甲")
    _set_state(db, pending, Child.MEMBER_PENDING_EVALUATION)
    soon = _child(client, admin_headers, pid, "即将到期乙")
    _set_state(db, soon, Child.MEMBER_FORMAL, date.today() + timedelta(days=3))
    far = _child(client, admin_headers, pid, "很久到期丙")
    _set_state(db, far, Child.MEMBER_FORMAL, date.today() + timedelta(days=60))

    counts = client.get(
        "/api/admin/members/children/attention-counts", headers=admin_headers
    ).json()
    by_status = client.get(
        "/api/admin/members/children?status=pending_evaluation&page=1&page_size=100",
        headers=admin_headers,
    ).json()
    expiring = client.get(
        "/api/admin/members/children?expiring_days=7&page=1&page_size=100", headers=admin_headers
    ).json()
    assert counts["pending_evaluation"] == by_status["total"]
    assert counts["expiring_7d"] == expiring["total"]

    ids = [row["id"] for row in expiring["items"]]
    assert soon in ids and far not in ids, "60 天后到期的孩子不该出现在「7 天内到期」里"


def test_missing_profile_filter(client, admin_headers, db):
    """资料缺失 = 生日或性别为空（性别本批起建档必填，老数据仍有空洞）。"""
    pid = _parent(client, admin_headers, "13800009806")
    blank = _child(client, admin_headers, pid, "资料空")
    complete = _child(
        client, admin_headers, pid, "资料全", gender=1, birthday="2020-05-01", grade="一年级"
    )
    assert blank and complete

    r = client.get(
        "/api/admin/members/children?missing_profile=true&page=1&page_size=100",
        headers=admin_headers,
    )
    assert r.status_code == 200, r.text
    ids = [row["id"] for row in r.json()["items"]]
    assert blank in ids and complete not in ids


def test_counts_require_member_manage(client):
    """未登录不能读待办计数（与其他会员接口同一权限）。"""
    assert client.get("/api/admin/members/children/attention-counts").status_code == 401
