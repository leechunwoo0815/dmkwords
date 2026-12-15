# tests/unit/test_batch274_member_archive_20261210.py — 归档 + 订单便捷性（批 274）
"""甲方 2026-12-10：临期孩有订单 → 永久删不掉，列表越堆越多；订单页不能按孩子筛。

本文件钉住七条口径：
1. 归档：有订单也能归档；默认列表不含、`archived=only` 可见、可恢复；审计带原因；
2. 归档**不改数据**：订单/押金/会员状态原样，删除守卫仍是 409（不因归档而放开）；
3. 冻结中（转让/退会审核）禁归档（422）；
4. 订单按孩子/类型/日期筛，口径与计数同源；
5. 快捷视图计数（今日新单 / 退款在途）；
6. 订单导出 = 当前筛选 + `order.export` 审计；
7. 审计 `target_id`、借阅记录 `child_id` 两个新参数真的生效（抽屉依赖它们）。
"""

from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient

from backend.database import get_session
from backend.domain.admin.models import AuditLog
from backend.domain.identity.models import Child, Order

DEV_CODE = "1234"


def _h(client: TestClient) -> dict:
    r = client.post("/api/admin/login", json={"username": "admin", "password": "dmkwords-dev-only"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _family(client: TestClient, h: dict, phone: str, name: str = "归档孩") -> tuple[dict, dict]:
    p = client.post(
        "/api/admin/members/parents", json={"name": "归档家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": name}, headers=h
    ).json()
    return p, c


def _order(client: TestClient, h: dict, child_id: int, order_type: str = "observation_fee") -> dict:
    r = client.post(
        "/api/admin/orders", json={"child_id": child_id, "order_type": order_type}, headers=h
    )
    assert r.status_code == 200, r.text
    return r.json()


def _archive(
    client: TestClient, h: dict, child_id: int, archived: bool, reason: str = "临期孩收纳"
):
    path = "archive" if archived else "unarchive"
    return client.post(
        f"/api/admin/members/children/{child_id}/{path}", json={"reason": reason}, headers=h
    )


def test_archive_child_with_orders_keeps_data_and_filters_list(client: TestClient):
    h = _h(client)
    _, child = _family(client, h, "13800007401")
    _order(client, h, child["id"])

    # 有订单 → 删除仍被拒（守卫不因归档需求而放开）
    assert client.delete(f"/api/admin/members/children/{child['id']}", headers=h).status_code == 409

    r = _archive(client, h, child["id"], True)
    assert r.status_code == 200, r.text
    assert r.json()["is_archived"] is True

    # 默认列表不含；only 可见
    default_ids = [
        c["id"]
        for c in client.get("/api/admin/members/children?page=1&page_size=50", headers=h).json()[
            "items"
        ]
    ]
    assert child["id"] not in default_ids
    archived_ids = [
        c["id"]
        for c in client.get(
            "/api/admin/members/children?page=1&page_size=50&archived=only", headers=h
        ).json()["items"]
    ]
    assert child["id"] in archived_ids

    # 数据不变：订单还在、会员状态没动
    with get_session() as db:
        row = db.get(Child, child["id"])
        assert row.is_deleted == 0 and row.is_archived == 1
        assert row.member_status == child["member_status"]
        assert db.query(Order).filter(Order.child_id == child["id"]).count() == 1
        log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "child.archive", AuditLog.target_id == str(child["id"]))
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert log is not None and "临期孩收纳" in (log.reason or "")

    # 恢复
    assert _archive(client, h, child["id"], False).status_code == 200
    back_ids = [
        c["id"]
        for c in client.get("/api/admin/members/children?page=1&page_size=50", headers=h).json()[
            "items"
        ]
    ]
    assert child["id"] in back_ids


def test_archive_requires_reason_and_blocks_locked_child(client: TestClient):
    h = _h(client)
    _, child = _family(client, h, "13800007402")

    assert _archive(client, h, child["id"], True, reason="  ").status_code == 422

    with get_session() as db:
        row = db.get(Child, child["id"])
        row.operation_locked = 1
        db.commit()
    r = _archive(client, h, child["id"], True)
    assert r.status_code == 422
    assert "冻结" in r.json()["detail"] or "转让" in r.json()["detail"]


def test_attention_counts_exclude_archived(client: TestClient):
    h = _h(client)
    before = client.get("/api/admin/members/children/attention-counts", headers=h).json()
    _, child = _family(client, h, "13800007403")
    # 资料缺失（生日/性别未填）→ 进 missing_profile 计数
    mid = client.get("/api/admin/members/children/attention-counts", headers=h).json()
    assert mid["missing_profile"] == before["missing_profile"] + 1
    assert _archive(client, h, child["id"], True).status_code == 200
    after = client.get("/api/admin/members/children/attention-counts", headers=h).json()
    assert after["missing_profile"] == before["missing_profile"], "归档后不应再进待办"
    # 批 276：归档 chip 要有数字（否则运营点进去不知道有没有东西）
    assert after["archived"] == before["archived"] + 1


def test_order_filters_child_type_and_dates(client: TestClient):
    h = _h(client)
    _, c1 = _family(client, h, "13800007404", name="订单筛A")
    _, c2 = _family(client, h, "13800007405", name="订单筛B")
    o1 = _order(client, h, c1["id"], "observation_fee")
    _order(client, h, c2["id"], "deposit")

    r = client.get(f"/api/admin/orders?page=1&page_size=50&child_id={c1['id']}", headers=h)
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert [i["id"] for i in items] == [o1["id"]], "按孩子筛只应出该孩子的单"

    r = client.get("/api/admin/orders?page=1&page_size=50&order_type=deposit", headers=h)
    assert all(i["order_type"] == "deposit" for i in r.json()["items"])

    today = date.today().isoformat()
    r = client.get(
        f"/api/admin/orders?page=1&page_size=50&date_from={today}&date_to={today}", headers=h
    )
    assert r.json()["total"] >= 2, "今日区间应包含刚建的两单"
    r = client.get("/api/admin/orders?page=1&page_size=50&date_to=2020-01-01", headers=h)
    assert r.json()["total"] == 0


def test_order_counts_quick_views(client: TestClient):
    h = _h(client)
    _, child = _family(client, h, "13800007406")
    order = _order(client, h, child["id"])
    counts = client.get("/api/admin/orders/counts", headers=h).json()
    assert counts["today_new"] >= 1
    assert counts["refund_in_flight"] == 0

    with get_session() as db:
        row = db.get(Order, order["id"])
        row.refund_status = Order.REFUND_STATUS_PENDING
        db.commit()
    counts = client.get("/api/admin/orders/counts", headers=h).json()
    assert counts["refund_in_flight"] == 1
    r = client.get("/api/admin/orders?page=1&page_size=50&refund_status=in_flight", headers=h)
    assert [i["id"] for i in r.json()["items"]] == [order["id"]]


def test_order_counts_follow_context_filters(client: TestClient):
    """批 279b：快捷视图计数跟随当前上下文（孩子/类型/日期），不因 status/refund 锁死。"""
    h = _h(client)
    _, c1 = _family(client, h, "13800007408", name="计数A")
    _, c2 = _family(client, h, "13800007409", name="计数B")
    _order(client, h, c1["id"], "observation_fee")
    _order(client, h, c2["id"], "deposit")

    def counts(query: str = "") -> dict:
        r = client.get(f"/api/admin/orders/counts{query}", headers=h)
        assert r.status_code == 200, r.text
        return r.json()

    only_c1 = counts(f"?child_id={c1['id']}")
    assert only_c1["total"] == 1
    assert only_c1["pending_manual_confirm"] == 1
    assert only_c1["today_new"] == 1
    assert counts(f"?child_id={c2['id']}")["total"] == 1
    assert counts("?child_id=999999")["total"] == 0

    assert counts(f"?child_id={c1['id']}&order_type=deposit")["total"] == 0
    assert counts(f"?child_id={c1['id']}&date_to=2020-01-01")["total"] == 0


def test_orders_export_uses_filter_and_audits(client: TestClient):
    h = _h(client)
    _, child = _family(client, h, "13800007407")
    _order(client, h, child["id"])
    r = client.get(f"/api/admin/orders/export?child_id={child['id']}", headers=h)
    assert r.status_code == 200, r.text
    assert r.content[:2] == b"PK", "应是 xlsx（zip）内容"

    with get_session() as db:
        log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "order.export")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert log is not None, "导出必须留痕（order.export）"
        assert log.target_type == "order"


def test_audit_target_id_and_borrow_child_id_filters(client: TestClient):
    h = _h(client)
    _, child = _family(client, h, "13800007408")
    assert _archive(client, h, child["id"], True, reason="抽屉时间线").status_code == 200

    r = client.get(
        f"/api/admin/audit-logs?page=1&page_size=50&target_type=child&target_id={child['id']}",
        headers=h,
    )
    assert r.status_code == 200, r.text
    ids = {i["action"] for i in r.json()["items"]}
    assert "child.archive" in ids
    assert all(i["target_id"] == str(child["id"]) for i in r.json()["items"])

    # 借阅记录按孩子筛：新孩子无记录 → 0；参数不被忽略（响应 200 且结构正确）
    r = client.get(
        f"/api/admin/circulation/records?page=1&page_size=10&child_id={child['id']}", headers=h
    )
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 0


def test_archive_does_not_block_new_orders(client: TestClient):
    """归档只是管理端收纳：不拦建单（家长端/后台写操作都不受影响）。

    口径（2026-12-10 甲方拍板）：归档 = 列表隐藏，不是退会/停用。
    """
    h = _h(client)
    _, child = _family(client, h, "13800007409")
    assert _archive(client, h, child["id"], True).status_code == 200
    r = client.post(
        "/api/admin/orders",
        json={"child_id": child["id"], "order_type": "observation_fee"},
        headers=h,
    )
    assert r.status_code == 200, r.text


def test_child_detail_includes_parent_fields(client: TestClient):
    """批 277：详情接口必须带家长姓名/手机号。

    现场 bug：抽屉「家长」渲染成空的「 · 」——因为详情返回 `ChildResponse`（无 parent 字段），
    而列表返回的是 `ChildWithParentResponse`。同一实体两个读接口字段集不一致，前端必踩。
    """
    h = _h(client)
    parent, child = _family(client, h, "13800007420", name="详情家长字段")
    r = client.get(f"/api/admin/members/children/{child['id']}", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["parent_name"] == parent["name"]
    assert body["parent_phone"] == "13800007420"
    assert body["has_orders"] is False


def test_export_incomplete_profiles_audits(client: TestClient):
    """批 278：资料待补名单可导出（xlsx），并写 `child.export_incomplete` 审计。"""
    h = _h(client)
    _family(client, h, "13800007430", name="待补名单孩")
    r = client.get("/api/admin/members/children/incomplete/export", headers=h)
    assert r.status_code == 200, r.text
    assert r.content[:2] == b"PK", "应是 xlsx（zip）内容"

    with get_session() as db:
        log = (
            db.query(AuditLog)
            .filter(AuditLog.action == "child.export_incomplete")
            .order_by(AuditLog.id.desc())
            .first()
        )
        assert log is not None, "导出资料待补必须留痕"
        assert log.target_type == "child"
