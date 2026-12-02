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
