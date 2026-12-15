# tests/unit/test_s1_refund_center_count_source_20261201.py — S1：退款中心计数与列表同源
"""甲方现场（2026-12-01）：管理端代发起退款后，退款中心页显示待审 1，左侧导航徽标 0。

根因（代码级）：徽标取 `todo-counts.refund_pending`（`AdminNotification` 通知表计数，
只统计家长端申请落下的通知）；页面列表与页面徽标读 `RefundRequest`（业务表）。
管理端代发起（`OrderService.refund_order`）原先只 publish_audit、**不发通知**；
退会结算 / 权益转让 / 联动押金自动生单同样不发通知 ⇒ 通知表 0、业务表 N。

修法：① 导航徽标改读 `/api/admin/refund-center/counts`（与页面列表同表同过滤，前端
`refundCenterBadgeValue`）；② 管理端代发起同事务补发 `SCENE_REFUND_APPLY` 通知
（通知中心/待办卡可见）。

三条判据（去掉任一条修复即红）：
1. 代发起 → `counts.refund.pending` **+1** 且 == 列表 `?status=pending` 的 `X-Total-Count`；
2. 同刻 `todo-counts.refund_pending` 也 **+1**，且通知中心出现该退款单的待办；
3. 审核通过 + 执行成功后两边**同时归零**（不留"幽灵待审"）。
"""

from fastapi.testclient import TestClient

from tests.unit.test_wm10_concurrency import _family, _h, _pay


def _pending_sources(client: TestClient, h: dict) -> tuple[int, int, int]:
    """返回 (页面徽标源 counts.pending, 列表 total, todo-counts.refund_pending)。"""
    counts = client.get("/api/admin/refund-center/counts", headers=h)
    assert counts.status_code == 200, counts.text
    badge = counts.json()["refund"].get("pending", 0)

    listed = client.get("/api/admin/refund-requests", params={"status": "pending"}, headers=h)
    assert listed.status_code == 200, listed.text
    total = int(listed.headers["X-Total-Count"])

    todo = client.get("/api/admin/todo-counts", headers=h)
    assert todo.status_code == 200, todo.text
    return badge, total, todo.json()["refund_pending"]


def test_admin_refund_keeps_badge_and_list_in_sync(client: TestClient):
    """去修复即红：代发起后 counts.pending=0（无通知表口径）或 ==0（通知未补发）。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980008801", "S1计数孩")
    order = _pay(client, h, c["id"], "observation_fee")

    badge0, total0, todo0 = _pending_sources(client, h)
    assert badge0 == total0 == todo0, f"基线三源应同为 0，实 {badge0}/{total0}/{todo0}"

    r = client.post(
        f"/api/admin/orders/{order['id']}/refund", json={"remark": "超管代发起"}, headers=h
    )
    assert r.status_code == 200, r.text
    refund_id = r.json()["id"]

    badge1, total1, todo1 = _pending_sources(client, h)
    # 判据 1：页面徽标源与列表总数必然相等（同表同过滤；分页后也不能只数本页）
    assert badge1 == total1 == 1, f"退款中心徽标源与列表总数应同为 1，实 {badge1}/{total1}"
    # 判据 2：通知同事务补发 → 待办卡/收件箱计数 +1（原先此处恒 0）
    assert todo1 == 1, f"todo-counts.refund_pending 应 +1（代发起补发通知），实 {todo1}"

    inbox = client.get("/api/admin/admin-notifications", headers=h)
    assert inbox.status_code == 200, inbox.text
    item = next(
        (
            i
            for i in inbox.json()["items"]
            if i["scene"] == "admin.refund_apply" and str(i["ref_id"]) == str(refund_id)
        ),
        None,
    )
    assert item is not None, "退款申请通知缺失：通知中心看不到管理端代发起的退款单"
    assert "代发起" in item["content"], f"通知文案应标明代发起，实 {item['content']}"


def test_refund_execute_clears_badge_list_and_todo(client: TestClient):
    """判据 3：审核通过 + 执行成功 → 三源同时归零（徽标不残留）。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980008802", "S1归零孩")
    order = _pay(client, h, c["id"], "observation_fee")

    refund = client.post(
        f"/api/admin/orders/{order['id']}/refund", json={"remark": "超管代发起"}, headers=h
    ).json()
    assert _pending_sources(client, h) == (1, 1, 1)

    rv = client.post(
        f"/api/admin/refund-requests/{refund['id']}/review",
        json={"approve": True, "remark": "同意"},
        headers=h,
    )
    assert rv.status_code == 200, rv.text
    ex = client.post(
        f"/api/admin/refund-requests/{refund['id']}/execute",
        json={"success": True, "remark": "线下已打款"},
        headers=h,
    )
    assert ex.status_code == 200, ex.text

    badge2, total2, todo2 = _pending_sources(client, h)
    assert (badge2, total2, todo2) == (0, 0, 0), (
        f"执行后三源应同时归零，实 {badge2}/{total2}/{todo2}"
    )


def test_refund_center_counts_equals_list_total_for_three_ledgers(client: TestClient):
    """同族检查：退款中心三个台账的 pending 计数与各自列表 total 同源（不只退款台账）。"""
    h = _h(client)
    _, c, _ = _family(client, h, "13980008803", "S1三台账孩")
    order = _pay(client, h, c["id"], "observation_fee")
    client.post(f"/api/admin/orders/{order['id']}/refund", json={"remark": "超管代发起"}, headers=h)

    counts = client.get("/api/admin/refund-center/counts", headers=h).json()
    for ledger, path in (
        ("refund", "/api/admin/refund-requests"),
        ("withdrawal", "/api/admin/withdrawals"),
        ("transfer", "/api/admin/transfers"),
    ):
        listed = client.get(path, params={"status": "pending"}, headers=h)
        assert listed.status_code == 200, listed.text
        assert counts[ledger].get("pending", 0) == int(listed.headers["X-Total-Count"]), (
            f"{ledger} 台账计数与列表 total 不同源："
            f"counts={counts[ledger].get('pending', 0)} total={listed.headers['X-Total-Count']}"
        )
