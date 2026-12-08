# backend/domain/identity/order_refund_apply.py — 超管代发起订单退款申请（S1/S2，2026-12-01）
"""从 `order_service.py` 抽出（该文件 831 行触 800 红线）：**代发起退款**是"受理 → 建单 →
通知 → 留痕"的一条完整链，与订单创建/收款确认的职责本来就不同。

口径不变（B-15，2026-09-03）：不再直接翻 REFUNDED，统一走 R-308 审核链——建 pending 申请，
后续 review→execute 与家长申请同链。

2026-12-01 甲方现场带来的两处改动：
- **S2**：已退款订单再发起 → 409 且文案明确「已退款」（此前落到泛化 422/409，用户看不出钱退过）；
- **S1**：代发起**同时发管理待办通知**（与家长端 `wm10_service.apply` 同口径），
  否则通知表没有这条、徽标按通知表计数就是 0。
"""

from __future__ import annotations

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity import refund_rules
from backend.domain.identity.models import Child, Order, RefundRequest
from backend.domain.identity.order_guards import OrderGuardMixin
from backend.domain.identity.wm_notify import notify_admin_refund_pending


class OrderRefundApplier(OrderGuardMixin):
    """代发起退款申请的写入侧（锁序与家长端同源：先订单行锁，再在途闸）。"""

    def __init__(self, db: Session):
        self.db = db

    def apply(self, admin, order_id: int, remark: str) -> RefundRequest:
        # 2026-12-08 审计 P1-01：原实现先锁 Order、随后**普通读** Child（冻结闸读的是
        # `operation_locked`），与退会审核（Child → WithdrawalRequest）没有共同串行化点 →
        # 退会尚未提交时这里看不到冻结，代退款可以穿透"冻结期不得单笔退款"。
        # 改两段式：无锁定位 child_id → 按全局锁序 `Child → Order` 加锁 → 锁内复查冻结。
        head = (
            self.db.query(Order.child_id)
            .filter(Order.id == order_id, Order.is_deleted == 0)
            .first()
        )
        if not head:
            raise NotFoundError("订单不存在")
        from backend.domain.identity import lock_order

        if head.child_id:
            # 锁定读 + populate_existing：等锁拿到后必然看到退会审核已提交的 operation_locked
            lock_order.lock_child(self.db, head.child_id)
        order = lock_order.lock_order(self.db, order_id)
        if not order:  # 定位与加锁之间被物理删除（极窄窗口）
            raise NotFoundError("订单不存在")
        # S2（2026-12-01 甲方现场）：已退款订单再点退款要**明确说"已退款"**（409），
        # 而不是泛化的状态冲突——原先落到 `status != paid` 的 422 或"已有进行中申请"的 409，
        # 用户看不出"钱已经退过了"。前端按钮矩阵同源判断（`utils/orderActions.ts`）。
        if (
            order.status == Order.STATUS_REFUNDED
            or order.refund_status == Order.REFUND_STATUS_REFUNDED
        ):
            raise ConflictError(
                "该订单已退款（款项已退出），不能重复退款；请点「查看流水」核对明细"
            )
        if order.status != Order.STATUS_PAID:
            raise ValidationError(f"订单状态 {order.status} 不可退款")
        # P0-B（2026-10-09）：押金是担保账户，不得经订单退款通道出款——钱出了而 Deposit
        # 纹丝不动（余额还能再退一次）、对账跨通道看不见。与家长端 `wm10_service._paid_order` 同口径。
        if order.order_type in (Order.TYPE_DEPOSIT, Order.TYPE_DEPOSIT_SUPPLEMENT):
            raise ValidationError("押金退款不能单独发起（随退会/权益转让流程自动发起）")
        # P1 #4（2026-10-15 大审查）：transferred + 活动矩阵两道闸（判据与家长侧共用，见 order_guards）
        self.assert_refund_allowed(order)
        # 在途退款单闸（与家长端 apply 同口径）：同订单只允许一笔进行中的申请（L5 事后能报，
        # 但钱已经出了）。
        active = (
            self.db.query(func.count(RefundRequest.id))
            .filter(
                RefundRequest.order_id == order.id,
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
        if active:
            raise ConflictError("该订单已有进行中的退款申请（同一时刻仅一个）")
        # 金额强制复用 _refundable_amount（X6 三形态同源计算，不得另写）
        refundable = refund_rules.refundable_amount(self.db, order)
        if refundable <= 0:
            raise ValidationError("该订单当前无可退金额")
        req = RefundRequest(
            kind=RefundRequest.KIND_ORDER,
            order_id=order.id,
            child_id=order.child_id,
            amount=refundable,
            reason=remark or "超管代发起",
            status=RefundRequest.STATUS_PENDING,
        )
        self.db.add(req)
        self.db.flush()
        order.refund_status = Order.REFUND_STATUS_PENDING
        # S1（2026-12-01 甲方现场）：管理端代发起**也要发管理待办通知**（与家长端
        # `wm10_service.apply` 的触发点 1 同口径）。原先只 publish_audit → 通知表里
        # 没有这条，而侧边栏「退款中心」徽标按通知表计数 ⇒ 页面待审 1、徽标 0。
        # 幂等由 (scene, ref_type, ref_id, dedup_key) 唯一索引兜底，同事务写入。
        child = (
            self.db.query(Child).filter(Child.id == order.child_id).first()
            if order.child_id
            else None
        )
        applicant = f"管理员·{child.name}" if child else "管理员"
        notify_admin_refund_pending(
            self.db,
            req,
            applicant=applicant,
            content=(
                f"【退款申请】{applicant}代发起退款 ￥{req.amount}"
                f"（订单 {order.order_no}）。原因：{req.reason}"
            ),
        )
        publish_audit(
            self.db,
            admin=admin,
            action="order.refund_apply",
            target_type="order",
            target_id=order.order_no,
            detail={"amount": str(refundable), "child_id": order.child_id},
            reason=remark or "超管代发起",
        )
        self.db.commit()
        return req
