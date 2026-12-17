# backend/domain/identity/online_order.py — 家长端在线建单（P1-04 幂等，批 268）
"""从 `payment_service.create_online_order` 抽出：`payment_service.py` 已到 800 行红线。

口径（P1-04，2026-12-09）：
- 只建单不收钱；金额一律 `OrderService.price_member_order` 单一来源；
- **可选幂等键** `client_request_id`：同键重放返回原订单（含状态变化后），不再建第二笔；
  并发同键由 `uq_orders_client_request` 唯一索引兜底——冲突回滚后回查原单；
- 押金在途守卫只在首次建单时生效；重放命中在守卫之前，不会因自己的首单 409。
"""

from __future__ import annotations

import types

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.common.exceptions import ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity import refund_rules
from backend.domain.identity.models import Child, Order, Parent
from backend.domain.identity.order_guards import (
    MEMBER_ORDER_TYPES,
    assert_no_inflight_member_order,
)

#: 支持"家长端在线下单"的订单类型（活动费/押金补缴由既有链路建单后走 pay，不在此列）
ONLINE_ORDER_TYPES = (
    Order.TYPE_FIRST_ACTIVITY,
    Order.TYPE_OBSERVATION,
    Order.TYPE_FORMAL,
    Order.TYPE_DEPOSIT,
)

#: 订单类型中文名（≤127 字）——**三处同源**：购买页方案名 / 订单备注 / 微信支付描述；口径见 docs/22 §二。
TYPE_LABELS = {
    Order.TYPE_FIRST_ACTIVITY: "线下亲子活动服务费（首场）",
    Order.TYPE_OBSERVATION: "线下会员服务费（观察期）",
    Order.TYPE_FORMAL: "线下会员服务费（年度）",
    Order.TYPE_DEPOSIT: "图书借阅押金",
    Order.TYPE_DEPOSIT_SUPPLEMENT: "图书借阅押金补缴",
    Order.TYPE_ACTIVITY: "线下活动服务费",
}


def parent_actor(parent: Parent):
    return types.SimpleNamespace(id=0, display_name=f"家长(小程序) parent={parent.id}")


def find_replayed_order(
    db: Session,
    parent_id: int,
    child_id: int | None,
    order_type: str,
    client_request_id: str,
) -> Order | None:
    """批 293（P3-06）：幂等作用域 = (家长, 孩子, 订单类型, key)——换孩子/换类型不是同一次下单。"""
    return (
        db.query(Order)
        .filter(
            Order.parent_id == parent_id,
            Order.child_id == child_id,
            Order.order_type == order_type,
            Order.client_request_id == client_request_id,
        )
        .first()
    )


def create_online_order(
    db: Session,
    parent: Parent,
    child: Child,
    order_type: str,
    client_request_id: str | None = None,
) -> Order:
    """家长端在线下单：状态直接进 `pending_payment`（管理端造单仍是待人工确认）。"""
    key = (client_request_id or "").strip() or None
    if key:
        existing = find_replayed_order(db, parent.id, child.id, order_type, key)
        if existing is not None:
            return existing

    if order_type not in ONLINE_ORDER_TYPES:
        raise ValidationError("该订单类型不支持在线支付，请到店办理")
    if child.operation_locked:
        raise ValidationError("孩子正在转让/退会审核流程中，不能创建新订单")
    # 批 281（七维质检 P1-1）：会员类在途单闸——只兜**无幂等键**的调用方（旧客户端/脚本）。
    # 带 `client_request_id` 的请求以键为第一判据（P1-04）：同键重放已在上方返回原单，
    # 不同键 = 调用方明确要另一笔订单，不能被在途闸改变语义（既有用例专门覆盖这一点）。
    if order_type in MEMBER_ORDER_TYPES and key is None:
        assert_no_inflight_member_order(db, child.id, order_type)
    if order_type in (Order.TYPE_DEPOSIT, Order.TYPE_DEPOSIT_SUPPLEMENT):
        # 2026-10-12 审查 P1：**建单侧**必须拦"押金已有账"的重复缴款。原先只在收款结算时拦
        # （`billing.on_deposit_order_paid` 见 paid 才抛），而那时钱已进微信——实测：已缴押金
        # 孩子建单 1200 → 回调走兜底 200 回滚 → **钱收了、订单停待支付、押金未变、审计无订单号**，
        # 只能人工退款。押金是担保账户：宁可少收，不许错收。
        from backend.domain.billing.models import Deposit

        existing_deposit = (
            db.query(Deposit).filter(Deposit.child_id == child.id, Deposit.is_deleted == 0).first()
        )
        if existing_deposit is not None and existing_deposit.status != Deposit.STATUS_UNPAID:
            raise ValidationError(
                f"押金当前状态为 {existing_deposit.status}，无需重复缴纳（补缴请走押金补缴入口）"
            )
        # P1 #13（2026-10-15 大审查，亲验）：**在途押金单**同样要拦。上一道闸只看"已有押金
        # 账户"，而全新孩子（未缴过押金 = 没有 Deposit 行）恰恰是这道闸完全看不见的情形：
        # 双击/旧页面连建两笔都是 200，两笔都能付——第一笔把押金缴成 PAID，第二笔走回调兜底
        # （anomaly：钱收了、押金不动、只剩人工退款）。押金是担保账户：宁可少收，不许错收。
        # 第八轮审查 P2-1：判据收口到 order_guards 单点（并补上原先缺的 Child 行锁，
        # 纯读检查存在 TOCTOU：两个并发建单各自读到"无在途"照样穿透）
        from backend.domain.identity.order_guards import assert_no_inflight_deposit_order

        assert_no_inflight_deposit_order(db, child.id)
    from backend.domain.identity.order_service import OrderService

    amount = OrderService(db).price_member_order(parent, child, order_type)
    order = Order(
        order_no=OrderService.new_order_no(),
        order_type=order_type,
        parent_id=parent.id,
        child_id=child.id,
        amount=amount,
        # B1-3（2026-12-08 审计 P1-06）：在线建单也要冻结期限，否则退款分母随配置漂移
        period_days=refund_rules.snapshot_period_days(db, order_type),
        status=Order.STATUS_PENDING_PAYMENT,
        remark=f"小程序在线下单 · {TYPE_LABELS.get(order_type, order_type)}",
        client_request_id=key,
    )
    db.add(order)
    db.flush()
    publish_audit(
        db,
        admin=parent_actor(parent),
        action="order.create",
        target_type="order",
        target_id=order.order_no,
        detail={
            "type": order_type,
            "amount": str(amount),
            "child": child.name,
            "channel": "miniapp_online",
        },
    )
    try:
        db.commit()
    except IntegrityError:
        # 并发同键：唯一索引兜底——回滚（连同重复审计），回查先提交的那一笔
        db.rollback()
        if key:
            existing = find_replayed_order(db, parent.id, child.id, order_type, key)
            if existing is not None:
                return existing
        raise
    return order
