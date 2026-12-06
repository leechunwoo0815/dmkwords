# backend/domain/identity/refund_abandon.py — 废弃执行失败的押金退款单（X-04，2026-12-06）
"""从 `wm10_service.py` 抽出：该文件已贴 800 行红线（god file 禁止）。

为什么需要这个出口：结算退款单执行失败后，`failed` 只允许重试（→processing），
`cancel/review` 只收 `pending` —— 于是"算了不退押金"这条路不存在：押金永久 `refunding`、
孩子永久冻结，只能写 SQL。

口径：只允许**押金类 + failed**（订单类退款失败还有别的复核路径）；必须填原因；
置 `cancelled`（钱没出去）→ 押金按余额复位 → 退会聚合按现有终态逻辑推进（全部终态才
completed+解锁）→ 审计 `refund.abandon`。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.common.admin_notification_models import AdminNotification
from backend.common.admin_notifications import AdminNotifyService
from backend.common.exceptions import NotFoundError, ValidationError
from backend.domain.billing.service import DepositService
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity.models import Child, RefundRequest, WithdrawalRequest
from backend.domain.identity.wm10_withdrawal_service import settle_withdrawal_on_terminal


def abandon_refund(db: Session, admin, request_id: int, reason: str) -> dict:
    """把 `failed` 的押金退款单置 `cancelled`，并复位押金/推进退会聚合。"""
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("必须填写废弃原因（留痕）")
    req = (
        db.query(RefundRequest)
        .filter(RefundRequest.id == request_id, RefundRequest.is_deleted == 0)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if not req:
        raise NotFoundError("退款申请不存在")
    if req.kind != RefundRequest.KIND_DEPOSIT:
        raise ValidationError("只有押金退款单支持废弃（订单类退款请走审核/重试）")
    if req.status != RefundRequest.STATUS_FAILED:
        raise ValidationError(f"只有执行失败的退款单可废弃（当前 {req.status}）")
    req.assert_transition(RefundRequest.STATUS_CANCELLED)
    req.status = RefundRequest.STATUS_CANCELLED
    note = f"放弃退款：{reason}"
    req.review_remark = f"{req.review_remark}\n{note}".strip() if req.review_remark else note
    # 钱没出去 → 押金从 refunding 复位（复用拒绝/撤销的同一实现，不另写判据）
    DepositService(db).restore_after_refund_rejected(req.child_id)
    if req.withdrawal_id:
        w = (
            db.query(WithdrawalRequest)
            .filter(WithdrawalRequest.id == req.withdrawal_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        child = db.query(Child).filter(Child.id == req.child_id).first()
        if w and w.status in (
            WithdrawalRequest.STATUS_REFUNDING,
            WithdrawalRequest.STATUS_PENDING_SETTLE,
        ):
            settle_withdrawal_on_terminal(db, req, w, child)
    publish_audit(
        db,
        admin=admin,
        action="refund.abandon",
        target_type="refund_request",
        target_id=str(request_id),
        detail={"amount": str(req.amount), "kind": req.kind, "child_id": req.child_id},
        reason=note,
    )
    AdminNotifyService(db).mark_handled(
        ref_type=AdminNotification.REF_REFUND_REQUEST, ref_id=str(req.id), admin=admin
    )
    db.commit()
    return {"id": req.id, "status": req.status}
