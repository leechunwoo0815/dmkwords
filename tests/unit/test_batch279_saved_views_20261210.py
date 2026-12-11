# tests/unit/test_batch279_saved_views_20261210.py — 我的筛选视图（批 279）
"""甲方：同一批筛选条件每天重选。视图按**账号**保存，彼此不可见、不可改。

钉住五条：
1. 保存后列表能取到（参数原文回传）；
2. 同页面同名 409；不支持页面 422；
3. **账号隔离**：staff01 看不到 admin 的视图，也改/删不了；
4. 默认唯一：设第二个默认时，第一个自动取消；
5. 删除后列表不再出现（软删）。
"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _create(client: TestClient, h: dict, **over):
    body = {
        "page_key": "books",
        "name": "本周上架",
        "params": {"tab": "on", "keyword": "dog"},
        "is_default": False,
    }
    body.update(over)
    return client.post("/api/admin/saved-views", json=body, headers=h)


def test_create_list_and_params_roundtrip(client: TestClient, admin_headers: dict):
    h = admin_headers
    r = _create(client, h)
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["params"] == {"tab": "on", "keyword": "dog"}
    assert view["is_default"] is False

    rows = client.get("/api/admin/saved-views?page_key=books", headers=h).json()
    assert [x["id"] for x in rows] == [view["id"]]

    assert _create(client, h).status_code == 409, "同页面同名必须拒绝"
    assert _create(client, h, page_key="unknown").status_code == 422, "未支持页面必须拒绝"


def test_views_are_isolated_per_admin(client: TestClient, admin_headers: dict, staff_headers: dict):
    admin_view = _create(client, admin_headers, name="管理员视图").json()

    staff_rows = client.get("/api/admin/saved-views?page_key=books", headers=staff_headers).json()
    assert staff_rows == [], "staff 不应看到管理员的视图"

    # staff 改/删别人的视图：404（不泄露存在性）
    assert (
        client.put(
            f"/api/admin/saved-views/{admin_view['id']}",
            json={"name": "越权改名"},
            headers=staff_headers,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/admin/saved-views/{admin_view['id']}", headers=staff_headers
        ).status_code
        == 404
    )


def test_default_is_unique_per_page(client: TestClient, admin_headers: dict):
    h = admin_headers
    first = _create(client, h, name="默认一", is_default=True).json()
    second = _create(client, h, name="默认二", is_default=True).json()
    rows = client.get("/api/admin/saved-views?page_key=books", headers=h).json()
    defaults = [x["id"] for x in rows if x["is_default"]]
    assert defaults == [second["id"]], "设第二个默认必须取消第一个"
    assert not any(x["id"] == first["id"] and x["is_default"] for x in rows)


def test_delete_removes_from_list(client: TestClient, admin_headers: dict):
    h = admin_headers
    view = _create(client, h, name="待删除").json()
    assert client.delete(f"/api/admin/saved-views/{view['id']}", headers=h).status_code == 200
    rows = client.get("/api/admin/saved-views?page_key=books", headers=h).json()
    assert all(x["id"] != view["id"] for x in rows)

    # 删除后同名可重建（软删行不占唯一索引）
    assert _create(client, h, name="待删除").status_code == 200


def test_delete_recreate_delete_same_name_twice(client: TestClient, admin_headers: dict):
    """同名“删→重建→再删”不能撞墓碑唯一键（2026-12-11 复验实测 500）。"""
    h = admin_headers
    for _ in range(2):
        view = _create(client, h, name="同名墓碑").json()
        assert client.delete(f"/api/admin/saved-views/{view['id']}", headers=h).status_code == 200
    assert client.get("/api/admin/saved-views?page_key=books", headers=h).json() == []
    assert _create(client, h, name="同名墓碑").status_code == 200
