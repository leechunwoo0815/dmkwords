# tests/unit/test_audit_20261208.py — 2026-12-08 深度审计整改（批 257）的判据
"""外部深度审计 P0/P1 的**可执行判据**（回归即红）。

覆盖：
- R-01（P0-01）演示 token 不得读取阅读圈帖子缩略图/大图（图上画着 english_name）。
- R-02（P1-07）GET 查词在演示会话 / 未同意时**只读不写**（演示只读与同意前置不能被 GET 绕过）。
- R-03（P1-01）超管代退款：孩子处于退会/转让冻结期时必须在锁内被拒。
- R-05（P1-05）转让解锁：押金退款/退会在途时不得提前解冻。
- R-06（P1-06）小程序在线建单必须冻结 `period_days`（否则退款分母随配置漂移）。
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from backend.common.exceptions import ConflictError
from backend.config import get_settings
from backend.database import get_session
from backend.domain.identity.models import (
    Child,
    Order,
    Parent,
    RefundRequest,
    TransferRequest,
    WithdrawalRequest,
)


def _h(client, username="admin"):
    r = client.post(
        "/api/admin/login", json={"username": username, "password": "dmkwords-dev-only"}
    )
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _mk_child(client, h, phone, name, english_name=None):
    p = client.post(
        "/api/admin/members/parents", json={"name": "家长", "phone": phone}, headers=h
    ).json()
    c = client.post(
        f"/api/admin/members/parents/{p['id']}/children",
        json={"name": name, "english_name": english_name},
        headers=h,
    ).json()
    o = client.post(
        "/api/admin/orders",
        json={"child_id": c["id"], "order_type": "observation_fee"},
        headers=h,
    ).json()
    client.post(
        f"/api/admin/orders/{o['id']}/confirm-payment", json={"pay_method": "scan"}, headers=h
    )
    do = client.post(f"/api/admin/deposits/children/{c['id']}/orders", headers=h).json()
    client.post(
        f"/api/admin/orders/{do['order_id']}/confirm-payment",
        json={"pay_method": "scan"},
        headers=h,
    )
    return p, c


# ---------- R-01：演示会话不得读帖子图 ----------


def test_demo_cannot_read_circle_post_images(client: TestClient, monkeypatch):
    from backend.domain.reading_circle.models import CirclePost

    h = _h(client)
    demo_parent, _ = _mk_child(client, h, "13980001001", "演示家长")
    target_parent, target_child = _mk_child(
        client, h, "13980001002", "被看孩子", english_name="SecretEnglishName"
    )

    root = os.path.abspath(get_settings().UPLOADS_DIR)
    rel_dir = "circle"
    os.makedirs(os.path.join(root, rel_dir), exist_ok=True)
    image_rel = f"{rel_dir}/audit_image_20261208.jpg"
    thumb_rel = f"{rel_dir}/thumb_v5_audit_20261208.jpg"
    for rel in (image_rel, thumb_rel):
        with open(os.path.join(root, rel), "wb") as f:
            f.write(b"\xff\xd8\xff\xd9")  # 最小 JPEG 片段：端点只校验文件存在

    with get_session() as db:
        post = CirclePost(
            parent_id=target_parent["id"],
            child_id=target_child["id"],
            card_type=CirclePost.CARD_MILESTONE,
            ref_id=1,
            card_data="{}",
            image_path=image_rel,
            thumb_path=thumb_rel,
        )
        db.add(post)
        db.commit()
        post_id = post.id

    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_LOGIN_PHONE", "13980001001")
    monkeypatch.setattr(settings, "DEMO_LOGIN_ENABLED", True)
    demo = client.post("/api/miniapp/login/demo").json()

    for path in (
        f"/api/miniapp/circle/posts/{post_id}/thumb",
        f"/api/miniapp/circle/posts/{post_id}/image",
    ):
        r = client.get(f"{path}?token={demo['token']}")
        assert r.status_code == 404, f"演示会话必须 404：{path} -> {r.status_code}"

    # 非演示会话（目标孩子的家长）仍能取图——脱敏只属于演示会话
    real = client.post("/api/miniapp/login", json={"phone": "13980001002", "code": "1234"}).json()
    r = client.get(f"/api/miniapp/circle/posts/{post_id}/image?token={real['token']}")
    assert r.status_code == 200, r.text


# ---------- R-02：GET 查词在演示/未同意时只读 ----------


def _vocab_count(child_id: int) -> int:
    from backend.domain.reading.models import Vocabulary

    with get_session() as db:
        return (
            db.query(Vocabulary)
            .filter(Vocabulary.child_id == child_id, Vocabulary.word == "adventure")
            .count()
        )


def test_vocabulary_lookup_demo_is_read_only(client: TestClient, monkeypatch):
    h = _h(client)
    _, child = _mk_child(client, h, "13980001003", "演示查词孩")

    settings = get_settings()
    monkeypatch.setattr(settings, "DEMO_LOGIN_PHONE", "13980001003")
    monkeypatch.setattr(settings, "DEMO_LOGIN_ENABLED", True)
    demo = client.post("/api/miniapp/login/demo").json()
    m = {"Authorization": f"Bearer {demo['token']}"}

    before = _vocab_count(child["id"])
    r = client.get(
        f"/api/miniapp/vocabulary/lookup?word=adventure&child_id={child['id']}", headers=m
    )
    assert r.status_code == 200, r.text
    assert r.json()["word"] == "adventure", "词义仍要能查（演示是只读，不是禁用）"
    assert r.json()["recorded"] is False
    assert _vocab_count(child["id"]) == before, "演示会话不许写生词本"


def test_vocabulary_lookup_without_consent_is_read_only(client: TestClient, monkeypatch):
    h = _h(client)
    _, child = _mk_child(client, h, "13980001004", "未同意孩")
    m = {
        "Authorization": "Bearer "
        + client.post("/api/miniapp/login", json={"phone": "13980001004", "code": "1234"}).json()[
            "token"
        ]
    }

    settings = get_settings()
    monkeypatch.setattr(settings, "CONSENT_ENFORCE", True)
    monkeypatch.setattr(settings, "CONSENT_DISABLE", False)

    before = _vocab_count(child["id"])
    r = client.get(
        f"/api/miniapp/vocabulary/lookup?word=adventure&child_id={child['id']}", headers=m
    )
    assert r.status_code == 200, r.text
    assert r.json()["recorded"] is False
    assert _vocab_count(child["id"]) == before, "未同意时 GET 查词不得写库"


# ---------- R-06：在线建单冻结期限快照 ----------


def test_online_order_snapshots_period_days(client: TestClient, monkeypatch):
    from backend.domain.identity import refund_rules
    from backend.domain.identity.payment_service import PaymentService

    h = _h(client)
    parent, child = _mk_child(client, h, "13980001005", "在线单孩")
    settings = get_settings()
    monkeypatch.setattr(settings, "PAYMENT_ENABLED", True)

    with get_session() as db:
        p = db.query(Parent).filter(Parent.id == parent["id"]).first()
        c = db.query(Child).filter(Child.id == child["id"]).first()
        # 孩子已是观察期会员 → 可购年度会员（观察期仅未入会/过期/退会可购）
        order = PaymentService(db).create_online_order(p, c, Order.TYPE_FORMAL)
        expected = refund_rules.snapshot_period_days(db, Order.TYPE_FORMAL)
        assert order.period_days is not None, "在线单必须冻结期限（退款分母）"
        assert int(order.period_days) == int(expected)


# ---------- R-03：冻结期不得代发起退款 ----------


def test_admin_refund_apply_blocked_while_child_locked(client: TestClient):
    from backend.domain.identity.order_refund_apply import OrderRefundApplier
    from backend.domain.identity.order_service import OrderService

    h = _h(client)
    _, child = _mk_child(client, h, "13980001006", "冻结孩")

    with get_session() as db:
        c = db.query(Child).filter(Child.id == child["id"]).first()
        order = Order(
            order_no=OrderService.new_order_no(),
            order_type=Order.TYPE_OBSERVATION,
            parent_id=c.parent_id,
            child_id=c.id,
            amount=Decimal("500.00"),
            status=Order.STATUS_PAID,
            refund_status=Order.REFUND_STATUS_NONE,
        )
        db.add(order)
        c.operation_locked = 1
        db.commit()
        order_id = order.id
        admin = type("A", (), {"id": 1, "display_name": "审计"})()
        with pytest.raises(ConflictError, match="退会/转让"):
            OrderRefundApplier(db).apply(admin, order_id, "冻结期测试")


# ---------- R-05：在途退款未终态不得解锁 ----------


def test_transfer_unlock_waits_for_inflight_money(client: TestClient):
    from backend.domain.identity.transfer_service import TransferService

    h = _h(client)
    _, source = _mk_child(client, h, "13980001007", "转出方")
    _, target = _mk_child(client, h, "13980001008", "受让方")

    with get_session() as db:
        src = db.query(Child).filter(Child.id == source["id"]).first()
        src.operation_locked = 1
        req = TransferRequest(
            source_child_id=src.id,
            target_child_id=target["id"],
            status=TransferRequest.STATUS_PENDING,
            expires_at=datetime.now() + timedelta(hours=72),
        )
        db.add(req)
        db.flush()
        w = WithdrawalRequest(
            child_id=src.id,
            source=WithdrawalRequest.SOURCE_TRANSFER,
            reason="转让自动退会",
            status=WithdrawalRequest.STATUS_REFUNDING,
        )
        db.add(w)
        db.flush()
        rr = RefundRequest(
            kind=RefundRequest.KIND_DEPOSIT,
            child_id=src.id,
            amount=Decimal("200.00"),
            reason="押金退款",
            status=RefundRequest.STATUS_PROCESSING,
            withdrawal_id=w.id,
        )
        db.add(rr)
        db.commit()

        svc = TransferService(db)
        svc._unlock_both(req)
        db.commit()
        db.refresh(src)
        assert src.operation_locked == 1, "退款在途时转出方不得解冻"

        # 钱落地（退款已终态 + 退会完成）→ 允许解锁
        rr.status = RefundRequest.STATUS_REFUNDED
        w.status = WithdrawalRequest.STATUS_COMPLETED
        db.commit()
        svc._unlock_both(req)
        db.commit()
        db.refresh(src)
        assert src.operation_locked == 0, "退款终态后由退会聚合解锁"
