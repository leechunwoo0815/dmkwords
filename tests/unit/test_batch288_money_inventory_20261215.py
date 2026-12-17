# tests/unit/test_batch288_money_inventory_20261215.py — 批 288 资金与库存挂账收口
"""外部终审 X-15/X-16/X-17/X-18/X-23 的回归判据（每条固定行为，不锁源码文本）。"""

from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from tests.unit.helpers import next_isbn
from tests.unit.test_p0_batch4 import _member_refund_to_approved
from tests.unit.test_wm10_state_machines import _family, _h, _pay, _pay_deposit
from tests.unit.test_wm13_admin_inbox import _db

# ---------- X-15：显式人工放行只认超管 + 显式参数（备注文本不再豁免） ----------


def test_x15_manual_override_requires_superadmin_at_service(client: TestClient):
    from backend.common.exceptions import ValidationError
    from backend.domain.identity.models import RefundRequest
    from backend.domain.identity.wm10_service import RefundService

    h = _h(client)
    _p, c, mini = _family(client, h, "13800002815", "放行服务员")
    o = _pay(client, h, c["id"], "observation_fee")
    rid = _member_refund_to_approved(client, h, mini, c, o["id"])
    staff = type("A", (), {"id": 1, "display_name": "运营", "role": "staff"})()
    with _db() as db:
        with pytest.raises(ValidationError, match="仅限超级管理员"):
            RefundService(db).execute(staff, rid, True, "人工放行", manual_override=True)
        db.rollback()
    with _db() as db:
        assert db.query(RefundRequest).filter(RefundRequest.id == rid).first().status == (
            RefundRequest.STATUS_APPROVED
        )


# ---------- X-16：退会 review 必须用锁定读后的最新押金余额 ----------


def test_x16_withdrawal_review_rechecks_locked_deposit_balance(client: TestClient, monkeypatch):
    from backend.database import get_session
    from backend.domain.billing.models import Deposit
    from backend.domain.identity.models import RefundRequest
    from backend.domain.identity.wm10_withdrawal_service import WithdrawalService

    h = _h(client)
    _p, c, mini = _family(client, h, "13800002816", "退会锁押金孩")
    _pay(client, h, c["id"], "formal_fee")
    _pay_deposit(client, h, c["id"])
    dep_info = client.get(f"/api/admin/deposits/children/{c['id']}", headers=h).json()
    dep_id = dep_info["id"]

    w = client.post(
        "/api/miniapp/withdrawals",
        json={"child_id": c["id"], "reason": "X-16 并发"},
        headers=mini,
    )
    assert w.status_code == 200, w.text
    wid = w.json()["id"]

    orig = WithdrawalService._settle_items

    def stale_then_concurrent_deduct(self, child):
        items = orig(self, child)
        # 模拟 _settle_items 预估值（1200）之后、review 锁押金之前，另一事务扣了 300
        with get_session() as other:
            other.query(Deposit).filter(Deposit.id == dep_id).update(
                {
                    Deposit.available_amount: Decimal("900.00"),
                    Deposit.deducted_amount: Decimal("300.00"),
                },
                synchronize_session=False,
            )
            other.commit()
        return items

    monkeypatch.setattr(WithdrawalService, "_settle_items", stale_then_concurrent_deduct)
    rv = client.post(
        f"/api/admin/withdrawals/{wid}/review",
        json={"approve": True, "remark": "同意"},
        headers=h,
    )
    assert rv.status_code == 200, rv.text

    with _db() as db:
        rows = (
            db.query(RefundRequest)
            .filter(
                RefundRequest.withdrawal_id == wid,
                RefundRequest.kind == RefundRequest.KIND_DEPOSIT,
                RefundRequest.is_deleted == 0,
            )
            .all()
        )
        assert len(rows) == 1, rows
        assert rows[0].amount == Decimal("900.00"), (
            f"应退锁定后的最新余额 900.00（旧快照 1200=RED），实 {rows[0].amount}"
        )
        dep = db.query(Deposit).filter(Deposit.id == dep_id).first()
        assert dep.status == Deposit.STATUS_REFUNDING


# ---------- X-17：补缴只增 available，deducted_amount 保留历史不回冲 ----------


def test_x17_supplement_preserves_deducted_history_when_config_raised(client: TestClient):
    from backend.domain.billing.models import Deposit

    h = _h(client)
    _p, c, _mini = _family(client, h, "13800002817", "补缴历史孩")
    _pay_deposit(client, h, c["id"])
    ded = client.post(
        f"/api/admin/deposits/children/{c['id']}/deduct",
        json={"amount": "68", "reason": "损伤赔偿", "client_request_id": "x17-deduct-68"},
        headers=h,
    )
    assert ded.status_code == 200, ded.text
    assert ded.json()["deducted_amount"] == "68.00"

    try:
        up = client.put(
            "/api/admin/configs/deposit_amount",
            json={"value": "1500", "reason": "X-17 配置上调"},
            headers=h,
        )
        assert up.status_code == 200, up.text
        sup = client.post(f"/api/admin/deposits/children/{c['id']}/supplement-orders", headers=h)
        assert sup.status_code == 200, sup.text
        assert Decimal(sup.json()["amount"]) == Decimal("368.00"), sup.text
        paid = client.post(
            f"/api/admin/orders/{sup.json()['order_id']}/confirm-payment",
            json={"pay_method": "scan"},
            headers=h,
        )
        assert paid.status_code == 200, paid.text
        dep = client.get(f"/api/admin/deposits/children/{c['id']}", headers=h).json()
        assert dep["available_amount"] == "1500.00"
        assert dep["supplemented_total"] == "368.00"
        assert dep["deducted_amount"] == "68.00", (
            f"补缴不得回冲历史扣除（旧实现会变 0=RED）：{dep['deducted_amount']}"
        )
        assert dep["status"] == "paid"
        assert dep["unpaid_balance"] == "0.00"
        with _db() as db:
            row = db.query(Deposit).filter(Deposit.child_id == c["id"]).first()
            assert row.deducted_amount == Decimal("68.00")
        # 批 289 模拟审查补丁：X-17 保留历史扣除后，X-20 的 DEP-2 必须仍把该账户判为自洽
        # （旧判据 amount = available + deducted 会把「补缴后」的正常账户误报成资金恒等式异常）
        from backend.tasks.registry import run_task

        inv = run_task("finance_invariant_check")
        assert inv["status"] == "success" and inv["processed"] == 0, inv
    finally:
        client.put(
            "/api/admin/configs/deposit_amount",
            json={"value": "1200", "reason": "X-17 回归复原"},
            headers=h,
        )


# ---------- X-18：扣款幂等键必填 + 重放核对归属/金额/副本 + UI 关联副本 ----------


def _deposit_child(client, h, phone: str, name: str) -> dict:
    _p, c, _mini = _family(client, h, phone, name)
    _pay_deposit(client, h, c["id"])
    return c


def test_x18_deduct_requires_key_and_replay_checks_scope_amount_copy(client: TestClient):
    h = _h(client)
    c1 = _deposit_child(client, h, "13800002818", "幂等甲孩")
    c2 = _deposit_child(client, h, "13800002819", "幂等乙孩")
    url1 = f"/api/admin/deposits/children/{c1['id']}/deduct"
    url2 = f"/api/admin/deposits/children/{c2['id']}/deduct"

    missing = client.post(url1, json={"amount": "100", "reason": "无键"}, headers=h)
    assert missing.status_code == 422, missing.text
    blank = client.post(
        url1,
        json={"amount": "100", "reason": "空白键", "client_request_id": "   "},
        headers=h,
    )
    assert blank.status_code == 422, blank.text

    body = {"amount": "200.00", "reason": "书页损坏", "client_request_id": "x18-key-1"}
    first = client.post(url1, json=body, headers=h)
    assert first.status_code == 200, first.text
    assert Decimal(first.json()["available_amount"]) == Decimal("1000.00")
    replay = client.post(url1, json=body, headers=h)
    assert replay.status_code == 200, replay.text
    assert Decimal(replay.json()["available_amount"]) == Decimal("1000.00")

    other_amount = client.post(url1, json={**body, "amount": "150.00"}, headers=h)
    assert other_amount.status_code == 409, other_amount.text
    assert "不同金额" in other_amount.json()["detail"]
    other_child = client.post(url2, json=body, headers=h)
    assert other_child.status_code == 409, other_child.text
    assert "其他孩子" in other_child.json()["detail"]
    assert Decimal(
        client.get(url2.replace("/deduct", ""), headers=h).json()["available_amount"]
    ) == (Decimal("1200.00"))

    copy_body = {
        "amount": "50.00",
        "reason": "副本赔偿",
        "copy_id": 424242,
        "client_request_id": "x18-key-copy",
    }
    with_copy = client.post(url1, json=copy_body, headers=h)
    assert with_copy.status_code == 200, with_copy.text
    from backend.domain.billing.models import DepositLedger

    with _db() as db:
        row = (
            db.query(DepositLedger)
            .filter(DepositLedger.client_request_id == "x18-key-copy")
            .first()
        )
        assert row is not None and row.related_copy_id == 424242, row and row.related_copy_id
    mismatch_copy = client.post(url1, json={**copy_body, "copy_id": 424243}, headers=h)
    assert mismatch_copy.status_code == 409, mismatch_copy.text


# ---------- X-23：还书正常归架不得把已报损/遗失副本洗回在馆 ----------


def test_x23_return_normal_keeps_reported_damage_and_lost(client: TestClient):
    from backend.common.admin_notification_models import AdminNotification
    from backend.domain.catalog.models import BookCopy
    from tests.unit.test_wm5_circulation import _full_child

    h = _h(client)

    def _return_after_report(phone: str, name: str, kind: str) -> str:
        c, book = _full_child(client, h, phone, name, next_isbn())
        copy_id = client.get(f"/api/admin/books/{book['id']}/copies", headers=h).json()[0]["id"]
        borrowed = client.post(
            "/api/admin/circulation/borrow",
            json={"child_id": c["id"], "copy_id": copy_id},
            headers=h,
        )
        assert borrowed.status_code == 200, borrowed.text
        reported = client.post(
            f"/api/admin/copies/{copy_id}/report-damage",
            json={"kind": kind, "reason": "X-23 报损"},
            headers=h,
        )
        assert reported.status_code == 200, reported.text
        with _db() as db:
            before = (
                db.query(AdminNotification)
                .filter(
                    AdminNotification.scene == AdminNotification.SCENE_COPY_DAMAGE_COMPENSATION,
                    AdminNotification.is_deleted == 0,
                )
                .count()
            )
        ret = client.post(
            "/api/admin/circulation/return",
            json={"copy_id": copy_id, "condition": "normal"},
            headers=h,
        )
        assert ret.status_code == 200, ret.text
        expected = "maintenance" if kind == "damage" else "lost"
        assert ret.json()["returned_condition"] == expected, ret.json()
        with _db() as db:
            row = db.query(BookCopy).filter(BookCopy.id == copy_id).first()
            assert row.status == (
                BookCopy.STATUS_MAINTENANCE if kind == "damage" else BookCopy.STATUS_LOST
            ), f"已报损副本被正常归架洗回：{row.status}"
            after = (
                db.query(AdminNotification)
                .filter(
                    AdminNotification.scene == AdminNotification.SCENE_COPY_DAMAGE_COMPENSATION,
                    AdminNotification.is_deleted == 0,
                )
                .count()
            )
        assert after == before, f"同一次报损不应重复写赔偿待办：{before}->{after}"
        return ret.json()["returned_condition"]

    assert _return_after_report("13800002823", "报损还书甲", "damage") == "maintenance"
    assert _return_after_report("13800002824", "报损还书乙", "lost") == "lost"
