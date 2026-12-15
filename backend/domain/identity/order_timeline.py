# backend/domain/identity/order_timeline.py — 订单/押金单只读时间线（S2，2026-12-01）
"""甲方现场：**已退款的订单/押金记录操作列是空的**，客户想核对"什么时候下单、谁收的钱、
谁审的退款、钱什么时候出去、押金那笔退款是哪笔会员费退款引起的"却没有入口。

本模块只读聚合（**零写库**）：
- `audit_logs`：对象 = 订单号 / 退款单 id —— 操作人、原因、金额/渠道都在 detail；
- `refund_requests`：七态 + created_at / reviewed_at（家长申请没有 audit 行时兜底）；
- `deposit_ledgers`：押金缴纳/扣除/补缴/退款（押金单行的时间线主体）；
- `refund_requests.source_refund_id`：联动互链（谁触发谁，S2 新增列）。

性能：按 order_no / refund id 集合 / deposit_id **批量**取（每请求 SQL 与行数无关）。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session

from backend.common.exceptions import NotFoundError
from backend.common.system_models import AuditLog
from backend.domain.billing.models import Deposit, DepositLedger
from backend.domain.identity.models import Child, Order, Parent, RefundRequest

#: 审计动作 → 人话标题（未登记的动作直接显示 action，不猜）
ACTION_TITLES = {
    "order.create": "创建订单",
    "order.confirm_payment": "确认收款",
    "order.voucher": "上传收款凭证",
    "order.cancel": "取消订单",
    "order.refund_apply": "发起退款申请",
    "refund.review": "退款审核",
    "refund.execute": "执行退款",
    "refund.query_gateway": "退款查单确认",
    "refund.abandon": "废弃退款单",
}

#: 已由结构化来源（订单字段 / 退款单字段）表达的审计动作——**不再单列**，只借它补操作人。
#: 否则同一次审核会出现两条一模一样的事件（自证时实测到重复 refund.review/execute）。
STRUCTURED_ACTIONS = frozenset(
    {
        "order.create",
        "order.confirm_payment",
        "order.refund_apply",
        "refund.review",
        "refund.execute",
    }
)

LEDGER_TITLES = {
    DepositLedger.ENTRY_PAY: "缴纳押金",
    DepositLedger.ENTRY_DEDUCT: "赔偿扣除",
    DepositLedger.ENTRY_SUPPLEMENT: "押金补缴",
    DepositLedger.ENTRY_REFUND: "押金退款",
}

DEPOSIT_ORDER_TYPES = (Order.TYPE_DEPOSIT, Order.TYPE_DEPOSIT_SUPPLEMENT)


def _fmt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def _event(
    at: datetime | None,
    kind: str,
    title: str,
    *,
    actor: str = "",
    amount: str = "",
    status: str = "",
    reason: str = "",
    ref_type: str = "",
    ref_id: str | int = "",
    linked_ref_type: str = "",
    linked_ref_id: str | int = "",
) -> dict:
    return {
        "at": _fmt(at),
        "at_raw": at,
        "kind": kind,
        "title": title,
        "actor": actor,
        "amount": amount,
        "status": status,
        "reason": reason,
        "ref_type": ref_type,
        "ref_id": str(ref_id),
        "linked_ref_type": linked_ref_type,
        "linked_ref_id": str(linked_ref_id),
    }


def _audit_events(db: Session, order: Order, refund_ids: list[int]) -> tuple[list[dict], dict]:
    """订单/退款单相关审计行 → 事件 + `(action, target_id)` 索引（供补 actor）。"""
    conds = []
    if order.order_no:
        conds.append((AuditLog.target_type == "order") & (AuditLog.target_id == order.order_no))
    if refund_ids:
        conds.append(
            (AuditLog.target_type == "refund_request")
            & (AuditLog.target_id.in_([str(i) for i in refund_ids]))
        )
    if not conds:
        return [], {}
    rows = (
        db.query(AuditLog)
        .filter(AuditLog.is_deleted == 0, or_(*conds))
        .order_by(AuditLog.id.asc())
        .all()
    )
    events, index = [], {}
    for a in rows:
        index[(a.action, a.target_id)] = a
        if a.action in STRUCTURED_ACTIONS:
            continue  # 结构化事件已覆盖（见 STRUCTURED_ACTIONS 注释），只留索引补操作人
        events.append(
            _event(
                a.created_at,
                a.action,
                ACTION_TITLES.get(a.action, a.action),
                actor=a.actor_name or "",
                amount=_detail_amount(a.detail),
                reason=a.reason or "",
                ref_type=a.target_type,
                ref_id=a.target_id,
            )
        )
    return events, index


def _detail_flag(detail: str | None, key: str) -> bool | None:
    """审计 detail（JSON 文本）里的布尔标志；解析不了/不是布尔 → None（不猜）。"""
    if not detail:
        return None
    import json

    try:
        data = json.loads(detail)
    except (TypeError, ValueError):
        return None
    val = data.get(key)
    return val if isinstance(val, bool) else None


def _detail_amount(detail: str | None) -> str:
    if not detail:
        return ""
    import json

    try:
        data = json.loads(detail)
    except (TypeError, ValueError):
        return ""
    val = data.get("amount")
    return str(val) if val is not None else ""


def _refund_events(r: RefundRequest, audit: dict, order_no: str) -> list[dict]:
    """单笔退款单的三段：申请 → 审核 → 执行（缺哪段就少哪条，不编造）。"""
    link = {}
    if r.source_refund_id:
        link = {"linked_ref_type": "refund_request", "linked_ref_id": r.source_refund_id}
    apply_audit = None if r.source_refund_id else audit.get(("order.refund_apply", order_no))
    if r.source_refund_id:
        apply_actor = "系统（联动生单）"
    else:
        apply_actor = apply_audit.actor_name if apply_audit else "家长"
    events = [
        _event(
            r.created_at,
            "refund.apply",
            "发起退款申请（联动生单）" if r.source_refund_id else "发起退款申请",
            actor=apply_actor,
            amount=str(r.amount),
            status="",
            reason=r.reason or "",
            ref_type="refund_request",
            ref_id=r.id,
            **link,
        )
    ]
    reviewed = audit.get(("refund.review", str(r.id)))
    if r.reviewed_at or reviewed:
        events.append(
            _event(
                reviewed.created_at if reviewed else r.reviewed_at,
                "refund.review",
                "退款审核",
                actor=reviewed.actor_name if reviewed else "",
                amount=str(r.amount),
                status=(
                    "approved"
                    if _detail_flag(reviewed.detail if reviewed else None, "approve")
                    else ""
                ),
                reason=(reviewed.reason if reviewed else (r.review_remark or "")),
                ref_type="refund_request",
                ref_id=r.id,
            )
        )
    executed = audit.get(("refund.execute", str(r.id)))
    if executed:
        events.append(
            _event(
                executed.created_at,
                "refund.execute",
                "执行退款",
                actor=executed.actor_name,
                amount=str(r.amount),
                status=("refunded" if _detail_flag(executed.detail, "success") else "failed"),
                reason=executed.reason or "",
                ref_type="refund_request",
                ref_id=r.id,
                **link,
            )
        )
    return events


def build(db: Session, order_id: int) -> dict:
    """订单只读时间线（含联动的押金退款与押金流水）。"""
    order = db.query(Order).filter(Order.id == order_id, Order.is_deleted == 0).first()
    if not order:
        raise NotFoundError("订单不存在")

    child = db.query(Child).filter(Child.id == order.child_id).first() if order.child_id else None
    parent = (
        db.query(Parent).filter(Parent.id == order.parent_id).first() if order.parent_id else None
    )

    # 本单退款 + 由它们联动生出的押金退款（互链）；押金单行额外带上该孩子全部押金退款
    own = (
        db.query(RefundRequest)
        .filter(RefundRequest.order_id == order.id, RefundRequest.is_deleted == 0)
        .all()
    )
    own_ids = [r.id for r in own]
    linked = (
        db.query(RefundRequest)
        .filter(
            RefundRequest.source_refund_id.in_(own_ids),
            RefundRequest.is_deleted == 0,
        )
        .all()
        if own_ids
        else []
    )
    deposit_refunds = (
        db.query(RefundRequest)
        .filter(
            RefundRequest.child_id == order.child_id,
            RefundRequest.kind == RefundRequest.KIND_DEPOSIT,
            RefundRequest.is_deleted == 0,
        )
        .all()
        if (order.order_type in DEPOSIT_ORDER_TYPES and order.child_id)
        else []
    )
    seen: set[int] = set()
    refunds: list[RefundRequest] = []
    for r in [*own, *linked, *deposit_refunds]:
        if r.id not in seen:
            seen.add(r.id)
            refunds.append(r)

    audit_events, audit_index = _audit_events(db, order, [r.id for r in refunds])

    events: list[dict] = []
    create_audit = audit_index.get(("order.create", order.order_no))
    events.append(
        _event(
            order.create_time,
            "order.create",
            "创建订单",
            actor=create_audit.actor_name if create_audit else "",
            amount=str(order.amount),
            # 事件状态只写"当时成立"的值：订单创建时就是"已下单"，
            # 不能挂 order.status（终态 refunded 会让历史事件看起来当时就退款了）
            status="",
            ref_type="order",
            ref_id=order.order_no,
        )
    )
    if order.paid_at:
        pay_audit = audit_index.get(("order.confirm_payment", order.order_no))
        events.append(
            _event(
                order.paid_at,
                "order.paid",
                "确认收款",
                actor=pay_audit.actor_name if pay_audit else "",
                amount=str(order.amount),
                status="paid",
                reason=f"收款方式：{order.pay_method or '—'}",
                ref_type="order",
                ref_id=order.order_no,
            )
        )
    events.extend(audit_events)
    for r in refunds:
        events.extend(_refund_events(r, audit_index, order.order_no))

    # 押金单行：押金流水（缴纳/扣除/补缴/退款）是这条订单的主体
    if order.order_type in DEPOSIT_ORDER_TYPES and child:
        dep = (
            db.query(Deposit).filter(Deposit.child_id == child.id, Deposit.is_deleted == 0).first()
        )
        if dep:
            rows = (
                db.query(DepositLedger)
                .filter(DepositLedger.deposit_id == dep.id, DepositLedger.is_deleted == 0)
                .order_by(DepositLedger.id.asc())
                .all()
            )
            for led in rows:
                events.append(
                    _event(
                        led.created_at,
                        f"deposit.{led.entry_type}",
                        LEDGER_TITLES.get(led.entry_type, f"押金{led.entry_type}"),
                        amount=str(led.amount),
                        reason=f"{led.reason or '—'}（余额 {led.balance_after}）",
                        ref_type="deposit",
                        ref_id=dep.id,
                    )
                )

    events.sort(key=lambda e: (e["at_raw"] or datetime.min, e["kind"]))
    for e in events:
        e.pop("at_raw", None)

    return {
        "order": {
            "id": order.id,
            "order_no": order.order_no,
            "order_type": order.order_type,
            "amount": str(order.amount),
            "status": order.status,
            "refund_status": order.refund_status or "",
            "pay_method": order.pay_method,
            "paid_at": _fmt(order.paid_at),
            "created_at": _fmt(order.create_time),
            "child_name": child.name if child else "",
            "parent_name": parent.name if parent else "",
        },
        "events": events,
    }
