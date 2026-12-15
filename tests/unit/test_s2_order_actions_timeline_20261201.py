# tests/unit/test_s2_order_actions_timeline_20261201.py — S2：按钮门禁 + 已退款 409 + 订单时间线
"""甲方现场（2026-12-01）：
1. 退款成功后「押金记录」行还留着**可点的退款按钮**（点下去必然失败），而已退的会员费订单
   操作列**完全空白**——客户想核对时间线无路可走。
2. 要求：已退订单的操作收敛成「查看详细流水」，点开弹窗能看到从下单到结束的全链事件。

判据：
1. 已退款订单再发起退款 → **409** 且文案明确含「已退款」（不是泛化状态冲突）；
2. `GET /api/admin/orders/{id}/timeline` 返回 下单/收款/退款申请/审批/执行 全链，按时间升序；
3. 联动押金退款单在时间线里**互链**（`linked_ref_type=refund_request`，
   `linked_ref_id` = 触发它的会员费退款单 id）；
4. 押金单行的流水包含押金缴纳等 `deposit.*` 事件（押金行不是空白）。
"""

from fastapi.testclient import TestClient

from tests.unit.test_wm10_concurrency import _family, _h, _pay, _pay_deposit


def _refund_chain(client: TestClient, h: dict, order_id: int) -> dict:
    """发起 → 审核通过 → 执行成功，返回退款单 id 链（订单退款 + 联动押金退款）。"""
    r = client.post(
        f"/api/admin/orders/{order_id}/refund", json={"remark": "超管代发起"}, headers=h
    )
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    rv = client.post(
        f"/api/admin/refund-requests/{rid}/review",
        json={"approve": True, "remark": "同意"},
        headers=h,
    )
    assert rv.status_code == 200, rv.text
    ex = client.post(
        f"/api/admin/refund-requests/{rid}/execute",
        json={"success": True, "remark": "线下已打款"},
        headers=h,
    )
    assert ex.status_code == 200, ex.text
    return {"order_refund": rid}


def test_already_refunded_order_rejects_with_explicit_wording(client: TestClient):
    """判据 1：已退款再退 → 409 +「已退款」（去掉修复会落到泛化状态文案/422）。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980009901", "S2已退孩")
    order = _pay(client, h, c["id"], "observation_fee")
    _refund_chain(client, h, order["id"])

    again = client.post(
        f"/api/admin/orders/{order['id']}/refund", json={"remark": "再点一次"}, headers=h
    )
    assert again.status_code == 409, f"已退款订单应 409，实 {again.status_code} {again.text[:120]}"
    assert "已退款" in again.json()["detail"], f"文案须明确说已退款，实 {again.json()['detail']}"


def test_timeline_contains_full_trail(client: TestClient):
    """判据 2：下单/收款/申请/审批/执行 全在，且时间升序。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980009902", "S2流水孩")
    order = _pay(client, h, c["id"], "observation_fee")
    _refund_chain(client, h, order["id"])

    r = client.get(f"/api/admin/orders/{order['id']}/timeline", headers=h)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order"]["order_no"] == order["order_no"]
    assert body["order"]["refund_status"] == "refunded", body["order"]

    kinds = [e["kind"] for e in body["events"]]
    for need in ("order.create", "order.paid", "refund.apply", "refund.review", "refund.execute"):
        assert need in kinds, f"时间线缺事件 {need}，实际 {kinds}"
    ats = [e["at"] for e in body["events"]]
    assert ats == sorted(ats), f"事件必须按时间升序，实 {ats}"
    # 同一事实不得既有结构化事件又有审计事件（自证时实测到重复 refund.review/execute）
    pairs = [(e["kind"], e["ref_id"]) for e in body["events"]]
    assert len(pairs) == len(set(pairs)), f"时间线存在重复事件：{pairs}"
    # 退款执行必须带操作人与金额（客户核对要用）
    ex = next(e for e in body["events"] if e["kind"] == "refund.execute")
    assert ex["actor"], f"执行事件缺操作人：{ex}"
    assert ex["amount"], f"执行事件缺金额：{ex}"


def test_linked_deposit_refund_is_cross_referenced(client: TestClient):
    """判据 3：会员费退款成功 → 联动押金退款，时间线里两条事件互 ref。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980009903", "S2联动孩")
    order = _pay(client, h, c["id"], "observation_fee")
    _pay_deposit(client, h, c["id"])
    chain = _refund_chain(client, h, order["id"])

    r = client.get(f"/api/admin/orders/{order['id']}/timeline", headers=h)
    assert r.status_code == 200, r.text
    linked = [
        e
        for e in r.json()["events"]
        if e["kind"] == "refund.apply" and e["linked_ref_type"] == "refund_request"
    ]
    assert linked, f"未看到联动押金退款事件：{[e['kind'] for e in r.json()['events']]}"
    assert linked[0]["linked_ref_id"] == str(chain["order_refund"]), (
        f"联动互链指向的应是触发它的订单退款单 {chain['order_refund']}，实 {linked[0]}"
    )
    assert linked[0]["title"].startswith("发起退款申请"), linked[0]


def test_deposit_order_timeline_shows_ledger(client: TestClient):
    """判据 4：押金单行也有流水（押金缴纳），不再"已退款但看不到任何明细"。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980009904", "S2押金孩")
    _pay(client, h, c["id"], "observation_fee")
    _pay_deposit(client, h, c["id"])

    orders = client.get(
        "/api/admin/orders", params={"page_size": 50, "keyword": ""}, headers=h
    ).json()["items"]
    dep_order = next(o for o in orders if o["order_type"] in ("deposit", "deposit_supplement"))

    r = client.get(f"/api/admin/orders/{dep_order['id']}/timeline", headers=h)
    assert r.status_code == 200, r.text
    kinds = [e["kind"] for e in r.json()["events"]]
    assert any(k.startswith("deposit.") for k in kinds), f"押金单行缺押金流水：{kinds}"
