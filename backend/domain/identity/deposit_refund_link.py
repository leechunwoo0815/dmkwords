# backend/domain/identity/deposit_refund_link.py — 会员费退款 → 联动押金退款（R-310）
"""从 `wm10_withdrawal_service.py` 抽出（S1 加通知块后该文件 811 行触 800 红线）。

职责单一：会员费/观察期费退款成功 → 自动发起押金退款（R-310），并
① 写 `source_refund_id`（时间线互链：押金这笔是被哪笔订单退款引起的）；
② 落一条管理待办（待执行退款，退款中心与通知中心同源）。
幂等：已有进行中（pending/approved/processing）押金退款单则不重复发起。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.domain.identity.models import Child, RefundRequest
from backend.domain.identity.wm_notify import notify_admin_refund_pending


def ensure_deposit_refund_on_withdrawal(
    db: Session, child: Child, source_refund_id: int | None = None
) -> None:
    """会员费退款联动退会时自动发起押金退款（R-310）。

    从 `wm10_service.RefundService._complete_refund_withdrawal` 抽出（R11-b，2026-10-26）：
    ① 该文件已卡 800 行 god-file 红线；② 这是"退会联动押金"的退会域职责，放在退会服务里更内聚。
    幂等：已有进行中（pending/approved/processing）押金退款单则不重复发起。

    **S2（2026-12-01）**：`source_refund_id` = 触发它的订单退款单 id（写进
    `refund_requests.source_refund_id`）。订单时间线据此把两笔单互链——甲方现场核对时
    能看出"押金这笔退款是哪笔会员费退款引起的"，而不是只看到一个状态变化。
    """
    from backend.domain.billing.models import Deposit

    existing = (
        db.query(func.count(RefundRequest.id))
        .filter(
            RefundRequest.child_id == child.id,
            RefundRequest.kind == RefundRequest.KIND_DEPOSIT,
            RefundRequest.status.in_(
                [
                    RefundRequest.STATUS_PENDING,
                    RefundRequest.STATUS_APPROVED,
                    RefundRequest.STATUS_PROCESSING,
                ]
            ),
            RefundRequest.is_deleted == 0,
        )
        .scalar()
    )
    dep = db.query(Deposit).filter(Deposit.child_id == child.id, Deposit.is_deleted == 0).first()
    if dep and dep.available_amount > 0 and not existing:
        rr = RefundRequest(
            kind=RefundRequest.KIND_DEPOSIT,
            deposit_id=dep.id,
            child_id=child.id,
            amount=dep.available_amount,
            reason="会员服务费退款成功，自动发起押金退款（R-310）",
            source_refund_id=source_refund_id,
        )
        db.add(rr)
        db.flush()
        dep.assert_transition(Deposit.STATUS_REFUNDING)
        dep.status = Deposit.STATUS_REFUNDING
        # S1（2026-12-01）：联动生单也要进管理待办——它是**待执行**退款，退款中心有它、
        # 通知表没有它，就是"徽标/待办卡说 0、页面说 1"的同族不同源。
        notify_admin_refund_pending(
            db,
            rr,
            applicant=f"系统·{child.name}",
            content=(
                f"【退款申请】{child.name}会员服务费退款成功，联动发起押金退款 ￥{rr.amount}"
                f"（押金账户 {dep.id}）。待执行"
            ),
        )


def reissue_deposit_refund(db: Session, admin, child_id: int, reason: str):
    """超管「重新发起押金退款」（X-03，2026-12-06 终审 P1）。

    为什么需要：押金退款单被拒绝后，押金复位为 `paid`、退款单 `rejected`（终态）、
    孩子已 `withdrawn`；家长回头说"那还是退吧"时，系统里**没有任何入口**能再建这张单
    （退会单已终态，重新申请退会要求会员态）——只能写 SQL。

    口径（与自动联动同一套，不另写规则）：
    · 押金必须有可退余额；已有进行中押金退款单 → 拒绝（幂等，避免重复出款）；
    · 押金账户 `assert_transition(REFUNDING)` 走状态机；
    · 必填原因；写 `deposit_refund.reissue` 审计（超管、金额、新单号）；
    · 进管理待办（退款中心与徽标同源）。
    """
    from backend.common.exceptions import NotFoundError, ValidationError
    from backend.domain.billing.models import Deposit
    from backend.domain.catalog.audit_events import publish_audit

    reason = (reason or "").strip()
    if not reason:
        raise ValidationError("必须填写重新发起原因（留痕）")
    child = db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
    if not child:
        raise NotFoundError("孩子不存在")
    dep = (
        db.query(Deposit)
        .filter(Deposit.child_id == child.id, Deposit.is_deleted == 0)
        .with_for_update()
        .populate_existing()
        .first()
    )
    if dep is None or (dep.available_amount or 0) <= 0:
        raise ValidationError("押金账户没有可退余额（无可发起）")
    inflight = (
        db.query(func.count(RefundRequest.id))
        .filter(
            RefundRequest.child_id == child.id,
            RefundRequest.kind == RefundRequest.KIND_DEPOSIT,
            RefundRequest.status.in_(
                [
                    RefundRequest.STATUS_PENDING,
                    RefundRequest.STATUS_APPROVED,
                    RefundRequest.STATUS_PROCESSING,
                ]
            ),
            RefundRequest.is_deleted == 0,
        )
        .scalar()
    )
    if inflight:
        raise ValidationError("该孩子已有进行中的押金退款单，请先处理那张（避免重复出款）")
    rr = RefundRequest(
        kind=RefundRequest.KIND_DEPOSIT,
        deposit_id=dep.id,
        child_id=child.id,
        amount=dep.available_amount,
        reason=f"超管重新发起押金退款：{reason}",
    )
    db.add(rr)
    db.flush()
    dep.assert_transition(Deposit.STATUS_REFUNDING)
    dep.status = Deposit.STATUS_REFUNDING
    notify_admin_refund_pending(
        db,
        rr,
        applicant=f"系统·{child.name}",
        content=(
            f"【退款申请】超管重新发起 {child.name} 的押金退款 ￥{rr.amount}"
            f"（押金账户 {dep.id}；原因：{reason}）。待执行"
        ),
    )
    publish_audit(
        db,
        admin=admin,
        action="deposit_refund.reissue",
        target_type="child",
        target_id=str(child.id),
        detail={"refund_request_id": rr.id, "amount": str(rr.amount), "deposit_id": dep.id},
        reason=reason,
    )
    db.commit()
    return rr
