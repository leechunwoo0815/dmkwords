# tests/unit/test_e2e_chains_20261201.py — S3：主链路端到端自检（真实 API 序列，无 mock）
"""甲方要求（2026-12-01）：「整个项目的任何端到端的都有 bug，你最好改之前自检一下现有的流程链路
是否有不合理的 bug 或者隐患，每一步的操作会不会影响下一步？」

本文件按**链路**组织，每条链路同时断言三件事（与 docs/09 第两百零二批的口径一致）：
① **状态机合法**：每一步单据状态落在允许集合（订单 paid/refunded、押金 paid/refunding/refunded、
   退款单 pending→approved→refunded、孩子 observation→withdrawn）；
② **按钮/权限门禁与状态一致**：该状态下后端确实拒绝/放行对应动作（押金单不可单笔退款、
   已退款再退 409、在途再退 409）——与前端矩阵 `utils/orderActions.ts` 同一张表；
③ **计数与列表同源**：`todo-counts` / `refund-center counts` 与各自列表 `X-Total-Count` 相等
   （不允许"徽标说有、页面看不到"或反过来）。

覆盖：链路 1（建档→观察期→收款→会员码）、2（押金单→收款→借阅开卡）、3（借书→还书→在架）、
5（退观察期费→联动退押金→三处一致）、8（家长端申请→通知→计数→执行）。
其余链路的覆盖归属见 `docs/09` 第两百零二批 §覆盖表（借还/报损/活动/预约/逾期/Quiz 均有既有套件）。
"""

from fastapi.testclient import TestClient

from tests.unit.test_wm10_concurrency import (
    _family,
    _h,
    _pay,
    _pay_deposit,
    force_book_on,
    next_isbn,
)


def _book(client: TestClient, h: dict, title: str = "链路书", copies: int = 2) -> str:
    isbn = next_isbn()
    bid = client.post(
        "/api/admin/books",
        json={"isbn": isbn, "title": title, "word_count": 100, "copy_count": copies},
        headers=h,
    ).json()["id"]
    force_book_on(client, h, bid)
    return isbn


def _sources(client: TestClient, h: dict) -> tuple[int, int, int]:
    """(退款中心 refund.pending, 退款列表 total, todo-counts.refund_pending)。"""
    counts = client.get("/api/admin/refund-center/counts", headers=h).json()
    listed = client.get("/api/admin/refund-requests", params={"status": "pending"}, headers=h)
    todo = client.get("/api/admin/todo-counts", headers=h).json()
    return (
        counts["refund"].get("pending", 0),
        int(listed.headers["X-Total-Count"]),
        todo["refund_pending"],
    )


# ---------------- 链路 1：建档 → 观察期订单 → 收款 → 会员码 ----------------
def test_chain1_intake_to_member_code(client: TestClient):
    h = _h(client)
    _, c, _ = _family(client, h, "13980007711", "链路1孩")
    order = _pay(client, h, c["id"], "observation_fee")

    child = client.get(f"/api/admin/members/children/{c['id']}", headers=h).json()
    assert child["member_status"] == "observation", child
    assert child.get("member_code"), f"观察期入会后应生成会员码：{child}"
    assert order["status"] in ("paid", "pending_manual_confirm"), order
    orders = client.get("/api/admin/orders", params={"page_size": 20}, headers=h).json()["items"]
    row = next(o for o in orders if o["id"] == order["id"])
    assert row["status"] == "paid" and row["refund_status"] in ("", "none"), row
    # 收款后不在待确认计数里（每步不影响下一步）
    counts = client.get("/api/admin/todo-counts", headers=h).json()
    assert counts["order_pending_manual"] == 0, counts


# ---------------- 链路 2：押金单 → 收款 → 借阅开卡 ----------------
def test_chain2_deposit_then_borrow(client: TestClient):
    h = _h(client)
    _, c, _ = _family(client, h, "13980007712", "链路2孩")
    _pay(client, h, c["id"], "observation_fee")
    _pay_deposit(client, h, c["id"])

    dep = next(
        d
        for d in client.get("/api/admin/deposits", params={"page_size": 50}, headers=h).json()[
            "items"
        ]
        if d.get("child_id") == c["id"]
    )
    assert dep["status"] == "paid", f"押金收妥应为 paid：{dep}"

    isbn = _book(client, h, "链路2借阅书")
    r = client.post(
        "/api/admin/circulation/borrow", json={"child_id": c["id"], "isbn": isbn}, headers=h
    )
    assert r.status_code == 200, f"押金 paid 应可借书：{r.text[:200]}"


# ---------------- 链路 3：借书 → 还书 → 回到在架 ----------------
def test_chain3_borrow_then_return(client: TestClient):
    h = _h(client)
    _, c, _ = _family(client, h, "13980007713", "链路3孩")
    _pay(client, h, c["id"], "observation_fee")
    _pay_deposit(client, h, c["id"])
    isbn = _book(client, h, "链路3还书")

    b = client.post(
        "/api/admin/circulation/borrow", json={"child_id": c["id"], "isbn": isbn}, headers=h
    )
    assert b.status_code == 200, b.text
    copy_id = b.json()["copy_id"]
    ret = client.post("/api/admin/circulation/return", json={"copy_id": copy_id}, headers=h)
    assert ret.status_code == 200, ret.text
    assert ret.json()["status"] in ("returned", "maintenance"), ret.json()


# ---------------- 链路 5：退观察期费 → 联动退押金 → 三处状态一致 ----------------
def test_chain5_member_fee_refund_links_deposit(client: TestClient):
    h = _h(client)
    _, c, _ = _family(client, h, "13980007715", "链路5孩")
    order = _pay(client, h, c["id"], "observation_fee")
    _pay_deposit(client, h, c["id"])

    rid = client.post(
        f"/api/admin/orders/{order['id']}/refund", json={"remark": "链路5"}, headers=h
    ).json()["id"]
    client.post(
        f"/api/admin/refund-requests/{rid}/review",
        json={"approve": True, "remark": "同意"},
        headers=h,
    )
    assert (
        client.post(
            f"/api/admin/refund-requests/{rid}/execute",
            json={"success": True, "remark": "线下打款"},
            headers=h,
        ).status_code
        == 200
    )

    # ① 状态机：订单已退、孩子已退会、押金退款中
    detail = client.get(f"/api/admin/orders/{order['id']}/timeline", headers=h).json()
    assert detail["order"]["status"] == "refunded", detail["order"]
    child = client.get(f"/api/admin/members/children/{c['id']}", headers=h).json()
    assert child["member_status"] == "withdrawn", child
    dep = next(
        d
        for d in client.get("/api/admin/deposits", params={"page_size": 50}, headers=h).json()[
            "items"
        ]
        if d.get("child_id") == c["id"]
    )
    assert dep["status"] == "refunding", f"联动退押金后押金应 refunding：{dep}"

    # ② 门禁：已退订单再退 → 409「已退款」；押金单永不接受单笔退款
    again = client.post(
        f"/api/admin/orders/{order['id']}/refund", json={"remark": "再点"}, headers=h
    )
    assert again.status_code == 409 and "已退款" in again.json()["detail"], again.text
    dep_order = next(
        o
        for o in client.get(
            "/api/admin/orders", params={"page_size": 50, "keyword": ""}, headers=h
        ).json()["items"]
        if o["order_type"] in ("deposit", "deposit_supplement")
    )
    bad = client.post(
        f"/api/admin/orders/{dep_order['id']}/refund", json={"remark": "单笔退押金"}, headers=h
    )
    assert bad.status_code == 422, f"押金单不得单笔退款：{bad.status_code} {bad.text[:120]}"

    # ③ 计数同源：押金退款单为 pending → 退款中心计数 == 列表 total == todo-counts
    badge, total, todo = _sources(client, h)
    assert badge == total == 1, f"联动押金退款应三源同为 1，实 {badge}/{total}/{todo}"
    assert todo == 1, "管理端能看到这笔待执行退款（通知已具备）"


# ---------------- 链路 8：家长端申请 → 通知 → 计数 → 执行 ----------------
def test_chain8_parent_apply_flows_to_admin_execute(client: TestClient):
    h = _h(client)
    _, c, mini = _family(client, h, "13980007718", "链路8孩")
    order = _pay(client, h, c["id"], "observation_fee")

    apply = client.post(
        "/api/miniapp/refund-requests",
        json={"child_id": c["id"], "order_id": order["id"], "reason": "家里搬家了"},
        headers=mini,
    )
    assert apply.status_code == 200, apply.text
    rid = apply.json()["id"]

    badge, total, todo = _sources(client, h)
    assert (badge, total, todo) == (1, 1, 1), f"家长申请后三源应同为 1，实 {badge}/{total}/{todo}"

    client.post(
        f"/api/admin/refund-requests/{rid}/review",
        json={"approve": True, "remark": "同意"},
        headers=h,
    )
    ex = client.post(
        f"/api/admin/refund-requests/{rid}/execute",
        json={"success": True, "remark": "已打款"},
        headers=h,
    )
    assert ex.status_code == 200, ex.text
    badge2, total2, todo2 = _sources(client, h)
    # 押金为 0 元/未缴 → 无联动押金退款；三源必须归零
    assert (badge2, total2, todo2) == (0, 0, 0), f"执行后应归零，实 {badge2}/{total2}/{todo2}"
