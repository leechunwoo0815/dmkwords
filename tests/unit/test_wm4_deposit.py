# tests/unit/test_wm4_deposit.py — 押金与赔偿（真实链路）
from decimal import Decimal

from fastapi.testclient import TestClient


def _h(client, username="admin"):
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _paid_child(client, h, phone="13800000301", name="押金孩") -> dict:
    """建家长+孩子+观察期收款，返回孩子。"""
    p = client.post(
        "/api/admin/members/parents", json={"name": "家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": name}, headers=h
    ).json()
    o = client.post(
        "/api/admin/orders", json={"child_id": c["id"], "order_type": "observation_fee"}, headers=h
    ).json()
    client.post(
        f"/api/admin/orders/{o['id']}/confirm-payment", json={"pay_method": "scan"}, headers=h
    )
    return c


def _pay_deposit(client, h, child_id: int):
    r = client.post(f"/api/admin/deposits/children/{child_id}/orders", headers=h)
    assert r.status_code == 200, r.text
    order = r.json()
    r2 = client.post(
        f"/api/admin/orders/{order['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    assert r2.status_code == 200, r2.text
    return order


def test_deposit_pay_flow(client: TestClient):
    h = _h(client)
    c = _paid_child(client, h)
    assert client.get(f"/api/admin/deposits/children/{c['id']}", headers=h).json() is None  # 未缴
    order = _pay_deposit(client, h, c["id"])
    assert Decimal(order["amount"]) == Decimal("1200")
    dep = client.get(f"/api/admin/deposits/children/{c['id']}", headers=h).json()
    assert dep["status"] == "paid"
    assert dep["available_amount"] == "1200.00"
    # 重复缴拒绝
    r = client.post(f"/api/admin/deposits/children/{c['id']}/orders", headers=h)
    assert r.status_code == 422


def test_miniapp_deposit_with_ledger(client: TestClient):
    """C23：家长端押金页端点（R-312/313 守卫 + 流水 ledger；批 289 起返回全部流水）。"""
    h = _h(client)
    c = _paid_child(client, h, phone="13800000410")
    mini = {
        "Authorization": f"Bearer {client.post('/api/miniapp/login', json={'phone': '13800000410', 'code': '1234'}).json()['token']}"
    }
    _pay_deposit(client, h, c["id"])
    body = client.get("/api/miniapp/deposits", params={"child_id": c["id"]}, headers=mini).json()
    assert body["status"] == "paid"
    assert float(body["available_amount"]) == 1200
    assert len(body["ledger"]) >= 1
    assert body["ledger"][0]["entry_type"] in ("pay", "deduct", "supplement", "refund")
    # 未缴孩子：unpaid + 空流水
    c2 = _paid_child(client, h, phone="13800000411")
    mini2 = {
        "Authorization": f"Bearer {client.post('/api/miniapp/login', json={'phone': '13800000411', 'code': '1234'}).json()['token']}"
    }
    body2 = client.get("/api/miniapp/deposits", params={"child_id": c2["id"]}, headers=mini2).json()
    assert body2["status"] == "unpaid"
    assert body2["ledger"] == []


def test_deduct_and_supplement(client: TestClient):
    h = _h(client)
    c = _paid_child(client, h, "13800000302", "赔偿孩")
    _pay_deposit(client, h, c["id"])
    # 赔偿 68 元
    r = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={
            "amount": "68",
            "reason": "遗失《Dog Man》按原价赔偿",
            "client_request_id": "wm4-deduct-68",
        },
        headers=h,
    )
    assert r.status_code == 200
    dep = r.json()
    assert dep["available_amount"] == "1132.00"
    assert dep["status"] == "partially_deducted"
    # 补缴至全额
    r = client.post(f"/api/admin/deposits/children/{c['id']}/supplement-orders", headers=h)
    assert r.status_code == 200
    assert Decimal(r.json()["amount"]) == Decimal("68")
    client.post(
        f"/api/admin/orders/{r.json()['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    dep = client.get(f"/api/admin/deposits/children/{c['id']}", headers=h).json()
    assert dep["status"] == "paid"
    assert dep["available_amount"] == "1200.00"
    assert dep["supplemented_total"] == "68.00"
    # X-17（批 288）：补缴不回冲历史扣除（R-312：deducted_amount 保留历史）
    assert dep["deducted_amount"] == "68.00"
    # 流水可查
    ledgers = client.get(f"/api/admin/deposits/children/{c['id']}/ledgers", headers=h).json()
    types = [entry["entry_type"] for entry in ledgers]
    assert "pay" in types and "deduct" in types and "supplement" in types
    # 批 289 模拟审查补丁：扣 68 + 补缴 68 是正常账务状态，12 条恒等式必须全成立
    from backend.database import get_session
    from backend.domain.admin.finance_invariants import evaluate_invariants

    clean = get_session()
    broken = [r["name"] for r in evaluate_invariants(clean) if r["count"]]
    clean.close()
    assert broken == [], f"扣款+补缴后恒等式误报：{broken}"


def test_deduct_insufficient_creates_unpaid(client: TestClient):
    h = _h(client)
    c = _paid_child(client, h, "13800000303", "超扣孩")
    _pay_deposit(client, h, c["id"])
    # 扣 2000：扣到 0，差 800 待结清
    r = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "2000", "reason": "高价书赔偿", "client_request_id": "wm4-deduct-2000"},
        headers=h,
    )
    dep = r.json()
    assert dep["available_amount"] == "0.00"
    assert dep["status"] == "fully_deducted"
    assert Decimal(dep["unpaid_balance"]) == Decimal("800.00")
    # E-20260909-03（用户裁决「扣多少补多少」）：补缴订单 = 恢复全额 1200 + 待结清 800 = 2000
    # ——原实现只算 1200，且支付后凭空清零待结清（800 分文未收即豁免，真金漏洞）
    r2 = client.post(f"/api/admin/deposits/children/{c['id']}/supplement-orders", headers=h)
    assert r2.status_code == 200, r2.text
    assert Decimal(r2.json()["amount"]) == Decimal("2000"), r2.text
    # 支付后：余额回全额、待结清真结清、状态 paid、累计补缴 2000
    r3 = client.post(
        f"/api/admin/orders/{r2.json()['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    assert r3.status_code == 200, r3.text
    dep2 = client.get(f"/api/admin/deposits/children/{c['id']}", headers=h).json()
    assert dep2["status"] == "paid"
    assert dep2["available_amount"] == "1200.00"
    assert Decimal(dep2["unpaid_balance"]) == Decimal("0.00")
    assert dep2["supplemented_total"] == "2000.00"
    assert dep2["deducted_amount"] == "1200.00"
    # 流水：补缴行业务额 2000、余额快照 1200（与 deduct 行同口径，Σ流水金额=余额可对账）
    ledgers = client.get(f"/api/admin/deposits/children/{c['id']}/ledgers", headers=h).json()
    supp = [e for e in ledgers if e["entry_type"] == "supplement"][-1]
    assert Decimal(supp["amount"]) == Decimal("2000.00")
    assert supp["balance_after"] == "1200.00"
    # 批 289 模拟审查补丁：超扣后补缴（含结清待结清 800）是合法状态，恒等式不得误报
    from backend.database import get_session
    from backend.domain.admin.finance_invariants import evaluate_invariants

    clean = get_session()
    broken = [r["name"] for r in evaluate_invariants(clean) if r["count"]]
    clean.close()
    assert broken == [], f"超扣+补缴后恒等式误报：{broken}"


def test_deduct_without_deposit_rejected(client: TestClient):
    h = _h(client)
    p = client.post(
        "/api/admin/members/parents", json={"name": "家长", "phone": "13800000304"}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "未缴孩"}, headers=h
    ).json()
    r = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "50", "reason": "x", "client_request_id": "wm4-deduct-no-dep"},
        headers=h,
    )
    assert r.status_code == 422


def test_sibling_deposits_independent(client: TestClient):
    h = _h(client)
    p = client.post(
        "/api/admin/members/parents", json={"name": "二孩家长", "phone": "13800000305"}, headers=h
    ).json()
    c1 = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "大宝"}, headers=h
    ).json()
    c2 = client.post(
        f"/api/admin/members/parents/{p['id']}/children", json={"name": "二宝"}, headers=h
    ).json()
    _pay_deposit(client, h, c1["id"])
    _pay_deposit(client, h, c2["id"])
    client.post(
        f"/api/admin/deposits/children/{c1['id']}/deduct",
        json={"amount": "100", "reason": "大宝赔偿", "client_request_id": "wm4-deduct-sibling"},
        headers=h,
    )
    dep2 = client.get(f"/api/admin/deposits/children/{c2['id']}", headers=h).json()
    assert dep2["available_amount"] == "1200.00"  # 二宝不受影响


# ---------- P0-F4：赔偿金额 Decimal 校验防负数（20260831 审查） ----------


def test_deduct_negative_amount_rejected(client: TestClient):
    """负数金额原实现 min(-100,200)=-100 反向加钱（available 300）——修复后 422。"""
    h = _h(client)
    c = _paid_child(client, h, "13800000421", "负数孩")
    _pay_deposit(client, h, c["id"])
    r = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "-100", "reason": "负数攻击", "client_request_id": "wm4-deduct-neg"},
        headers=h,
    )
    assert r.status_code == 422, f"负数金额未拦: {r.status_code} {r.text[:120]}"
    dep = client.get("/api/admin/deposits", params={"keyword": "负数孩"}, headers=h).json()[
        "items"
    ][0]
    assert float(dep["available_amount"]) == 1200  # 余额分毫未动


def test_deduct_non_numeric_amount_422_not_500(client: TestClient):
    """非法字符串原实现 decimal.InvalidOperation → 500——修复后 Pydantic 422。"""
    h = _h(client)
    c = _paid_child(client, h, "13800000422", "乱串孩")
    _pay_deposit(client, h, c["id"])
    r = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "abc", "reason": "非法输入", "client_request_id": "wm4-deduct-abc"},
        headers=h,
    )
    assert r.status_code == 422, f"非法金额应 422 而非 {r.status_code}"


def test_deduct_zero_rejected_and_normal_decimal_ok(client: TestClient):
    """边界 0 → 422（gt=0）；正常两位小数 "50.00" → 200 且流水正确。"""
    h = _h(client)
    c = _paid_child(client, h, "13800000423", "边界孩")
    _pay_deposit(client, h, c["id"])
    r0 = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "0", "reason": "零金额", "client_request_id": "wm4-deduct-zero"},
        headers=h,
    )
    assert r0.status_code == 422
    r = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "50.00", "reason": "正常赔偿", "client_request_id": "wm4-deduct-ok"},
        headers=h,
    )
    assert r.status_code == 200, r.text
    dep = r.json()
    assert float(dep["available_amount"]) == 1150
    assert float(dep["deducted_amount"]) == 50
