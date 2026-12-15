# backend/domain/identity/wm10_withdrawal_service.py — 退会申请状态机（R-311 六态）
"""从 wm10_service.py 拆出（god file 800 行限制）：退会 apply/cancel/list/review。

依赖关系保持：router/miniapp_router 引用路径不变（wm10_service re-export）。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.common.admin_notification_models import AdminNotification
from backend.common.admin_notifications import AdminNotifyService
from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity import lock_order, refund_rules

# 第九轮 P1-2（2026-10-22）：从 `wm10_service` 改为从 `guards` 取——原先两个模块**互相顶层
# import**（本行 ← wm10_service 底部的 `WithdrawalService` re-export）构成模块级循环导入，
# 实测 `ImportError`，能跑只因 pytest 收集顺序恰好先导 wm10_service。
from backend.domain.identity.guards import ensure_not_locked as _ensure_not_locked
from backend.domain.identity.member_status import write_member_status
from backend.domain.identity.models import (
    Child,
    Order,
    Parent,
    RefundRequest,
    TransferRequest,
    WithdrawalRequest,
)
from backend.domain.identity.wm_notify import (
    notify_admin_refund_pending,
    notify_withdrawal_reviewed,
)


def outstanding_obligations(db, child: Child) -> list[str]:
    """R-310 六项公共段（T41 抽共享——退会复核与退款执行复核同源）。

    遗失/损坏赔偿并入"未结清赔偿"口径（unpaid_balance，与退会同款）。
    返回未清项列表（空=可放行）。
    """
    problems: list[str] = []
    active = (
        db.query(func.count(BorrowRecord.id))
        .filter(
            BorrowRecord.child_id == child.id,
            BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
            BorrowRecord.is_deleted == 0,
        )
        .scalar()
    )
    if active:
        problems.append(f"还有 {active} 本图书未归还")
    now = datetime.now()
    overdue = (
        db.query(func.count(BorrowRecord.id))
        .filter(
            BorrowRecord.child_id == child.id,
            BorrowRecord.status == BorrowRecord.STATUS_ACTIVE,
            BorrowRecord.due_at < now,
            BorrowRecord.is_deleted == 0,
        )
        .scalar()
    )
    if overdue:
        problems.append(f"有 {overdue} 本图书逾期未还")
    from backend.domain.billing.models import Deposit

    dep = db.query(Deposit).filter(Deposit.child_id == child.id, Deposit.is_deleted == 0).first()
    if dep and dep.unpaid_balance and dep.unpaid_balance > 0:
        problems.append(f"有未结清赔偿款 {dep.unpaid_balance} 元")
    # 进行中转让（WM10-07）
    pending_transfer = (
        db.query(func.count(TransferRequest.id))
        .filter(
            TransferRequest.status == TransferRequest.STATUS_PENDING,
            (TransferRequest.source_child_id == child.id)
            | (TransferRequest.target_child_id == child.id),
            TransferRequest.is_deleted == 0,
        )
        .scalar()
    )
    if pending_transfer:
        problems.append("有进行中的权益转让申请")
    return problems


WITHDRAWAL_STATUS_TEXT = {
    "applying": "审核中",
    "pending_settle": "审核通过 · 待结算",
    "refunding": "退款中",
    "completed": "已退会",
    "rejected": "已拒绝",
    "cancelled": "已撤销",
}
_REFUND_STATUS_TEXT = {
    "pending": "待审核",
    "approved": "待打款",
    "processing": "退款中",
    "refunded": "已退款",
    "failed": "退款失败",
    "rejected": "已拒绝",
    "cancelled": "已撤销",
}


class WithdrawalService:
    def __init__(self, db: Session):
        self.db = db

    def _preconditions(self, child: Child) -> list[str]:
        """退会 7 项前提（R-311/V1.1 §3.5）：返回不满足项（空=可退）。
        遗失/损坏赔偿归入"未结清赔偿"口径（押金 unpaid_balance）。

        T41（H-1）：六项公共段抽 `_outstanding_obligations`（R-310 退款执行
        复核同源消费）——退会侧在此之上追加退会专属项（进行中会员费退款）。
        """
        problems = outstanding_obligations(self.db, child)
        # 进行中会员费退款（WM10-07；退会专属——R-310 六项不含）
        pending_member_refund = (
            self.db.query(func.count(RefundRequest.id))
            .join(Order, RefundRequest.order_id == Order.id)
            .filter(
                RefundRequest.child_id == child.id,
                RefundRequest.status.in_(
                    [
                        RefundRequest.STATUS_PENDING,
                        RefundRequest.STATUS_APPROVED,
                        RefundRequest.STATUS_PROCESSING,
                    ]
                ),
                Order.order_type.in_([Order.TYPE_OBSERVATION, Order.TYPE_FORMAL]),
                RefundRequest.is_deleted == 0,
            )
            .scalar()
        )
        if pending_member_refund:
            problems.append("有进行中的会员服务费退款申请")
        return problems

    def apply(self, child: Child, reason: str) -> dict:
        # P1-F7：锁 Child 主体行（并发双 apply 串行化；operation_locked 写同在锁内）
        child = (
            self.db.query(Child)
            .filter(Child.id == child.id)
            .with_for_update()
            .populate_existing()
            .first()
            or child
        )
        if child.member_status == Child.MEMBER_WITHDRAWN:
            raise ValidationError("孩子已是退会状态")
        if not child.is_active_member:
            raise ValidationError("当前会员状态无需退会")
        _ensure_not_locked(child)
        if not reason or not reason.strip():
            raise ValidationError("必须填写退会原因")
        problems = self._preconditions(child)
        if problems:
            raise ValidationError("退会前提不满足：" + "；".join(problems))
        dup = (
            self.db.query(func.count(WithdrawalRequest.id))
            .filter(
                WithdrawalRequest.child_id == child.id,
                WithdrawalRequest.status.in_(
                    [
                        WithdrawalRequest.STATUS_APPLYING,
                        WithdrawalRequest.STATUS_PENDING_SETTLE,
                        WithdrawalRequest.STATUS_REFUNDING,
                    ]
                ),
                WithdrawalRequest.is_deleted == 0,
            )
            .scalar()
        )
        if dup:
            raise ConflictError("已有进行中的退会申请")
        req = WithdrawalRequest(
            child_id=child.id, source=WithdrawalRequest.SOURCE_NORMAL, reason=reason.strip()
        )
        self.db.add(req)
        try:
            self.db.flush()  # WM13：取自增 id 供通知 ref_id
        except IntegrityError:
            # B1-2 第三层防线：活跃退会唯一索引（uq_withdrawal_active_child）兜底。
            # 正常路径已由 Child 行锁串行化，走到这里说明有入口绕过了锁序——
            # 宁可 409 让家长重试，也不许同一孩子挂两张活跃退会单（押金会退两遍）。
            self.db.rollback()
            raise ConflictError("该孩子已有进行中的退会申请") from None
        child.operation_locked = 1  # 冻结：借/约/续/新订单/新测验/退款/转让
        # WM13 触发点2：家长主动退会 → 管理待办通知（同事务，幂等；联动退会不发）
        parent = self.db.query(Parent).filter(Parent.id == child.parent_id).first()
        AdminNotifyService(self.db).send(
            scene=AdminNotification.SCENE_WITHDRAWAL_APPLY,
            title="【退会申请】",
            content=(
                f"【退会申请】{parent.name if parent else ''}为{child.name}申请退会。"
                f"原因：{req.reason}"
            ),
            ref_type=AdminNotification.REF_WITHDRAWAL_REQUEST,
            ref_id=str(req.id),
            applicant_name=f"{parent.name if parent else ''}·{child.name}",
        )
        self.db.commit()
        return {"id": req.id, "status": req.status, "child_id": child.id}

    def cancel(self, child: Child, request_id: int) -> WithdrawalRequest:
        """家长撤销进行中的退会申请（applying → cancelled + 解锁）。

        锁序（2026-11-27 B1-2）：`Child → WithdrawalRequest`，与 apply/review 一致——
        原实现只锁退会单，解锁写 `child.operation_locked = 0` 在 child 行上无锁，
        可能与并发 review 的加锁/解锁互相覆盖。
        """
        child = lock_order.lock_child(self.db, child.id) or child
        req = (
            self.db.query(WithdrawalRequest)
            .filter(
                WithdrawalRequest.id == request_id,
                WithdrawalRequest.child_id == child.id,
                WithdrawalRequest.is_deleted == 0,
            )
            # 第八轮审查 P2-2：与 `review`/`_advance_withdrawal` 同锁串行化——原先普通读，
            # 撤销的 UPDATE 可覆盖已 `refunding/pending_settle` 的退会单并解锁，而退款仍在执行。
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not req:
            raise NotFoundError("退会申请不存在")
        if req.status != WithdrawalRequest.STATUS_APPLYING:
            raise ValidationError(f"申请状态 {req.status}，不可撤销")
        req.assert_transition(WithdrawalRequest.STATUS_CANCELLED)
        req.status = WithdrawalRequest.STATUS_CANCELLED
        child.operation_locked = 0
        # WM13 L2 回写：家长撤销 → 该单管理待办审计标注来源（幂等）
        AdminNotifyService(self.db).mark_handled(
            ref_type=AdminNotification.REF_WITHDRAWAL_REQUEST,
            ref_id=str(req.id),
            note="家长已撤销",
        )
        self.db.commit()
        return req

    def my_list(self, child: Child) -> list[dict]:
        rows = (
            self.db.query(WithdrawalRequest)
            .filter(WithdrawalRequest.child_id == child.id, WithdrawalRequest.is_deleted == 0)
            .order_by(WithdrawalRequest.id.desc())
            .all()
        )
        return [
            {
                "id": r.id,
                "child_id": r.child_id,
                "reason": r.reason,
                "status": r.status,
                "status_text": WITHDRAWAL_STATUS_TEXT.get(r.status, r.status),
                "review_remark": r.review_remark,
                # 仅待审核态可撤销（其余态由审核/结算链推进）
                "can_cancel": r.status == WithdrawalRequest.STATUS_APPLYING,
                "created_at": str(r.created_at),
            }
            for r in rows
        ]

    def my_settlement(self, child: Child, request_id: int) -> dict:
        """家长端查看「本次退会能退哪些费用」（2026-09-15 用户需求）。

        用户口径：退会页**只提退会申请**，不预先罗列费用；**审核通过后**由后端把
        自动排查出的可退费用明细展示给家长，让他清楚看到能退哪些钱。
        实现：审核通过即在 `review()` 里按 `_settle_items` 生成退款单并写入
        `withdrawal_id`；这里就把这些真实退款单回给家长（不是估算，是最终结算单）。
        """
        from decimal import Decimal

        req = (
            self.db.query(WithdrawalRequest)
            .filter(
                WithdrawalRequest.id == request_id,
                WithdrawalRequest.child_id == child.id,
                WithdrawalRequest.is_deleted == 0,
            )
            .first()
        )
        if not req:
            raise NotFoundError("退会申请不存在")
        rows = (
            self.db.query(RefundRequest)
            .filter(RefundRequest.withdrawal_id == req.id, RefundRequest.is_deleted == 0)
            .order_by(RefundRequest.id)
            .all()
        )
        # 订单号一次查全（退款单只存 order_id；家长要看「退的是哪笔」）
        order_ids = {r.order_id for r in rows if r.order_id}
        order_no = (
            {o.id: o.order_no for o in self.db.query(Order).filter(Order.id.in_(order_ids)).all()}
            if order_ids
            else {}
        )
        items = []
        for r in rows:
            rule = (r.reason or "").replace("退会结算：", "").strip()
            items.append(
                {
                    "kind": r.kind,
                    "order_no": order_no.get(r.order_id),
                    "amount": str(Decimal(r.amount).quantize(Decimal("0.01"))),
                    "rule": rule,
                    "status": r.status,
                    "status_text": _REFUND_STATUS_TEXT.get(r.status, r.status),
                }
            )
        total = sum((Decimal(i["amount"]) for i in items), Decimal("0"))
        deposit_balance = sum(
            (Decimal(i["amount"]) for i in items if i["kind"] == RefundRequest.KIND_DEPOSIT),
            Decimal("0"),
        )
        return {
            "request_id": req.id,
            "status": req.status,
            "status_text": WITHDRAWAL_STATUS_TEXT.get(req.status, req.status),
            "items": items,
            "total": str(total.quantize(Decimal("0.01"))),
            "deposit_balance": str(deposit_balance.quantize(Decimal("0.01"))),
            # 审核前不罗列费用（用户明确要求），前端据此提示
            "settled": bool(items),
        }

    #: 管理端退会台账硬上限（P2-44：上限与是否已达上限经响应头告知）
    ADMIN_LIST_LIMIT = 200

    def admin_list(
        self, status: str | None = None, page: int = 1, page_size: int = ADMIN_LIST_LIMIT
    ) -> tuple[list[dict], int]:
        """管理端退会台账（**服务端分页**，P1-7）：返回 `(rows, total)`。"""
        q = self.db.query(WithdrawalRequest).filter(WithdrawalRequest.is_deleted == 0)
        if status:
            q = q.filter(WithdrawalRequest.status == status)
        total = q.count()
        size = max(1, min(int(page_size), self.ADMIN_LIST_LIMIT))
        offset = max(0, (max(1, int(page)) - 1) * size)
        rows = q.order_by(WithdrawalRequest.id.desc()).offset(offset).limit(size).all()
        # 批 284（七维 P2）：台账原先逐行 SELECT child（200 行 = 200 条 SQL）→ 一次 IN 批量取。
        child_ids = [r.child_id for r in rows]
        children = (
            {c.id: c for c in self.db.query(Child).filter(Child.id.in_(child_ids)).all()}
            if child_ids
            else {}
        )
        out = []
        for r in rows:
            child = children.get(r.child_id)
            out.append(
                {
                    "id": r.id,
                    "child_id": r.child_id,
                    "child_name": child.name if child else f"#{r.child_id}",
                    "member_status": child.member_status if child else "",
                    "reason": r.reason,
                    "status": r.status,
                    "source": r.source,
                    "review_remark": r.review_remark,
                    "created_at": str(r.created_at),
                }
            )
        return out, total

    def _settle_items(self, child: Child) -> list[dict]:
        """结算明细（X2 共享）：preview 与 review 调同一份代码，防两套公式漂移。
        返回 [{kind, order_id, deposit_id, order_no, amount, rule}]。

        2026-09-15（用户裁定边界）：**退会＝自动触发所有规则内可退款项**。
        原先只结算「会员费订单 + 押金」，活动费等其它已支付订单要家长再单独走退款流程，
        与「只要申请退会就该把能退的都退掉」的预期不符 → 改为扫**全部已支付订单**；
        各单能退多少仍由订单类型规则决定（未开始的活动全额、已用/过期按规则为 0）。
        同时排除已有「在办/已退」退款单的订单与押金，避免与独立退款流程叠加重复退。

        2026-10-15（大审查 P1 #3）：活动类订单另过 `activity_refund_block`——"已签到/已开始/
        报名已取消或已退"一律不入清单（原先只管类型、不看参加状态，已签到也照退）。
        """
        from backend.domain.billing.models import Deposit, DepositLedger

        items: list[dict] = []
        # 已存在「在办或已退」退款单的订单/押金 → 退会结算不再重复计入
        settled = (
            self.db.query(RefundRequest)
            .filter(
                RefundRequest.child_id == child.id,
                RefundRequest.status.in_(
                    [
                        RefundRequest.STATUS_PENDING,
                        RefundRequest.STATUS_APPROVED,
                        RefundRequest.STATUS_PROCESSING,
                        RefundRequest.STATUS_REFUNDED,
                    ]
                ),
                RefundRequest.is_deleted == 0,
            )
            .all()
        )
        settled_order_ids = {r.order_id for r in settled if r.order_id}
        dep = (
            self.db.query(Deposit)
            .filter(Deposit.child_id == child.id, Deposit.is_deleted == 0)
            .first()
        )
        # R11-b/F1（2026-10-26）：押金退款单只认**本周期**——`reset_refunded_on_rejoin` 重新入会
        # 会复位账户但保留历史流水；若把跨周期的历史 REFUNDED 单也算"已建单"，二次退会的押金项
        # 会被永久屏蔽（钱静默滞留，而押金没有单独的退款入口）。
        # 周期起点 = 最近一笔 `pay` 流水（重新缴纳时新落一条）。
        cycle_start = (
            self.db.query(func.max(DepositLedger.created_at))
            .filter(
                DepositLedger.deposit_id == dep.id,
                DepositLedger.entry_type == DepositLedger.ENTRY_PAY,
                DepositLedger.is_deleted == 0,
            )
            .scalar()
            if dep
            else None
        )
        has_deposit_refund = any(
            r.kind == RefundRequest.KIND_DEPOSIT
            and (
                cycle_start is None or (r.create_time is not None and r.create_time >= cycle_start)
            )
            for r in settled
        )
        # 1) 费用类已支付订单（会员费按剩余天数比例；活动费未签到未开始全额退）。
        #    ⚠️ 必须按类型白名单，不能 `Order.status == PAID` 一把扫：
        #    押金在系统里**同时**是一条 Order(type=deposit) 和一个 Deposit 实体，
        #    _refundable_amount 对未知类型走 catch-all「全额退」→ 会把押金退两遍
        #    （第 2) 步的押金项 + 这里的押金单）。custom（纯资金流水，如赔偿金）
        #    同理不属于「可退费用」，一并排除。
        refundable_types = (
            Order.TYPE_FIRST_ACTIVITY,
            Order.TYPE_OBSERVATION,
            Order.TYPE_FORMAL,
            Order.TYPE_ACTIVITY,
        )
        orders = (
            self.db.query(Order)
            .filter(
                Order.child_id == child.id,
                Order.order_type.in_(refundable_types),
                Order.status == Order.STATUS_PAID,
                Order.is_deleted == 0,
                # 2026-10-30 大审查 P1-1：已随权益转让处置的订单不得再退——
                # 家长入口（wm10_service.apply_refund）与管理端受理（order_guards.assert_refund_allowed）
                # 都有这道闸，唯独自动结算没有 → 转让 + 退会 = 同一笔年费双得利。
                Order.refund_status != Order.REFUND_STATUS_TRANSFERRED,
            )
            .order_by(Order.id)
            .all()
        )
        for order in orders:
            if order.id in settled_order_ids:
                continue
            # P1 #3（2026-10-15 大审查，亲验）：活动单必须与家长申请入口**同一判据**——
            # 原先这里只按类型白名单扫，`refundable_amount` 对活动类全额退，于是"已签到参加过"
            # 的活动费也被自动结算成退款单（成本已发生还退钱，家长零成本触发）。
            # 判据本体在 refund_rules.activity_refund_block（口径唯一来源），不可退即不入清单。
            if order.order_type in (Order.TYPE_ACTIVITY, Order.TYPE_FIRST_ACTIVITY) and (
                refund_rules.activity_refund_block(self.db, order)
            ):
                continue
            amount = refund_rules.refundable_amount(self.db, order)
            if amount <= 0:
                continue
            items.append(
                {
                    "kind": RefundRequest.KIND_ORDER,
                    "order_id": order.id,
                    "order_no": order.order_no,
                    "amount": amount,
                    "rule": refund_rules.rule_text(self.db, order),
                }
            )
        # 2) 押金（可用余额；已扣除部分不退）
        if dep and dep.available_amount > 0 and not has_deposit_refund:
            items.append(
                {
                    "kind": RefundRequest.KIND_DEPOSIT,
                    "deposit_id": dep.id,
                    "amount": dep.available_amount,
                    "rule": "押金退可退金额（已扣除部分不退）",
                }
            )
        return items

    def settle_preview(self, request_id: int) -> dict:
        """X2 预估结算（审核前明批）：仅 normal 来源且 applying 态可查。"""
        from decimal import Decimal

        req = (
            self.db.query(WithdrawalRequest)
            .filter(WithdrawalRequest.id == request_id, WithdrawalRequest.is_deleted == 0)
            .first()
        )
        if not req or req.status != WithdrawalRequest.STATUS_APPLYING:
            raise NotFoundError("退会申请不存在或不在待审核态")
        if req.source != WithdrawalRequest.SOURCE_NORMAL:
            raise ValidationError("联动退会单由退款/转让审核推进，无需预估")
        child = self.db.query(Child).filter(Child.id == req.child_id).first()
        if not child:
            raise NotFoundError("孩子不存在")
        items = self._settle_items(child)
        total = sum((it["amount"] for it in items), Decimal("0"))
        deposit_balance = next(
            (it["amount"] for it in items if it["kind"] == RefundRequest.KIND_DEPOSIT),
            Decimal("0"),
        )
        return {
            "items": [
                {
                    "kind": it["kind"],
                    "order_no": it.get("order_no"),
                    "amount": str(it["amount"].quantize(Decimal("0.01"))),
                    "rule": it["rule"],
                }
                for it in items
            ],
            "deposit_balance": str(deposit_balance.quantize(Decimal("0.01"))),
            "total": str(total.quantize(Decimal("0.01"))),
        }

    def review(self, admin, request_id: int, approve: bool, remark: str) -> dict:
        """R-311 六态流转：approve → pending_settle（结算生成退款单）→ refunding；
        全部退款单 refunded 后由 RefundService.execute 聚合推进 completed。

        **锁序（2026-11-27 B1-2）**：原先是 `WithdrawalRequest → Child`（逆序），与家长侧
        `apply`（`Child → 建退会单`）方向相反 —— 两边并发时成环（1213）；改成
        `Child → WithdrawalRequest → Deposit`（`lock_order.py` 的全局锁序）。
        押金行也改锁定读：结算要写 `refunding`，普通读+盲写会覆盖并发扣减后的余额。
        """
        head = (
            self.db.query(WithdrawalRequest.child_id)
            .filter(WithdrawalRequest.id == request_id, WithdrawalRequest.is_deleted == 0)
            .first()
        )
        if head is None:
            raise ValidationError("退会申请不存在或已处理")
        lock_order.lock_child(self.db, head[0])
        req = (
            self.db.query(WithdrawalRequest)
            .filter(WithdrawalRequest.id == request_id, WithdrawalRequest.is_deleted == 0)
            .with_for_update()
            .populate_existing()  # B-14（外部审计 20260903）：并发双审批防双结算——锁定读刷新 identity map
            .first()
        )
        if not req or req.status != WithdrawalRequest.STATUS_APPLYING:
            raise ValidationError("退会申请不存在或已处理")
        child = self.db.query(Child).filter(Child.id == req.child_id).first()
        if not child:
            raise NotFoundError("孩子不存在")
        if approve:
            # 二次校验前提（审核期间可能借了书）
            problems = self._preconditions(child)
            if problems:
                raise ValidationError("审核时前提不满足：" + "；".join(problems))
            req.assert_transition(WithdrawalRequest.STATUS_PENDING_SETTLE)
            req.status = WithdrawalRequest.STATUS_PENDING_SETTLE
            # ---- 结算：计算三类可退金额并生成退款单（R-311：观察期费/年费/押金）----
            refund_ids = []
            # 结算：与 settle_preview 共用 _settle_items（X2 同源，防公式漂移）
            from backend.domain.billing.models import Deposit

            settle = self._settle_items(child)
            deposit_refund_id = None
            # B-13（第二批 T11）：dep 仅在 settle 含押金项时赋值，无押金孩 approve
            # 审计 detail 引用即 UnboundLocalError → 500；预置 None 保证分支完备
            dep = None
            for it in settle:
                if it["kind"] == RefundRequest.KIND_DEPOSIT:
                    # X-16（批 288）：_settle_items 是锁外预估；建押金退款单前按锁序
                    # Child → Withdrawal → Deposit 锁定读，并用最新可用余额覆盖金额。
                    dep = (
                        self.db.query(Deposit)
                        .filter(Deposit.id == it["deposit_id"])
                        .with_for_update()
                        .populate_existing()
                        .first()
                    )
                    if dep is None or dep.available_amount <= 0:
                        continue
                    it["amount"] = dep.available_amount.quantize(Decimal("0.01"))
                rr = RefundRequest(
                    kind=it["kind"],
                    order_id=it.get("order_id"),
                    deposit_id=it.get("deposit_id"),
                    withdrawal_id=req.id,
                    child_id=child.id,
                    amount=it["amount"],
                    reason=f"退会结算：{it['rule']}",
                )
                self.db.add(rr)
                self.db.flush()
                # S1（2026-12-01）：结算生单也是**待执行**退款 → 进管理待办（同事务，幂等）
                notify_admin_refund_pending(
                    self.db,
                    rr,
                    applicant=f"退会结算·{child.name}",
                    content=(
                        f"【退款申请】{child.name}退会结算：{it['rule']} ￥{rr.amount}，待执行"
                    ),
                )
                if it["kind"] == RefundRequest.KIND_ORDER:
                    order = self.db.query(Order).filter(Order.id == it["order_id"]).first()
                    order.refund_status = Order.REFUND_STATUS_PENDING
                else:
                    deposit_refund_id = rr.id
                    dep.assert_transition(Deposit.STATUS_REFUNDING)
                    dep.status = Deposit.STATUS_REFUNDING
                refund_ids.append(rr.id)
            # 3) 有退款单 → refunding；无可退 → 直接 completed + withdrawn
            if refund_ids:
                req.assert_transition(WithdrawalRequest.STATUS_REFUNDING)
                req.status = WithdrawalRequest.STATUS_REFUNDING
            else:
                req.assert_transition(WithdrawalRequest.STATUS_COMPLETED)
                req.status = WithdrawalRequest.STATUS_COMPLETED
                # B4/P2-6（第九轮审查）：走会员状态唯一写口（不再直赋——直赋会漏待评估时钟维护）
                write_member_status(self.db, child, Child.MEMBER_WITHDRAWN)
                child.withdraw_reason = "user_withdrawal"
                child.operation_locked = 0
            publish_audit(
                self.db,
                admin=admin,
                action="withdrawal.approve",
                target_type="child",
                target_id=str(child.id),
                detail={
                    "deposit_refund_id": deposit_refund_id,
                    "deposit_amount": str(dep.available_amount) if dep else "0",
                    "settle_refunds": refund_ids,
                    "withdrawal_status": req.status,
                },
                reason=remark or "退会通过，进入结算",
            )
        else:
            if not remark or not remark.strip():
                raise ValidationError("拒绝退会必须填写原因（家长可见）")
            req.assert_transition(WithdrawalRequest.STATUS_REJECTED)
            req.status = WithdrawalRequest.STATUS_REJECTED
            child.operation_locked = 0
        req.review_remark = remark or None
        req.reviewed_by = admin.id
        req.reviewed_at = datetime.now()
        # WM11：退会审核结果通知家长
        notify_withdrawal_reviewed(self.db, child, request_id, approve, remark)
        # WM13 L2 回写：审核终态 → 该单管理待办审计回写（幂等）
        AdminNotifyService(self.db).mark_handled(
            ref_type=AdminNotification.REF_WITHDRAWAL_REQUEST, ref_id=str(req.id), admin=admin
        )
        self.db.commit()
        return {"id": req.id, "status": req.status}


# 权益转让已拆至 transfer_service.py；保留 re-export 兼容既有 import


# ---------- 聚合推进（B1-2 从 `RefundService` 迁出：退会域职责 + wm10_service god-file 红线） ----------
#
# 两个函数原先都是 `RefundService` 的私有方法（`_advance_withdrawal` /
# `_settle_withdrawal_on_terminal`），只有"退款落终态后推进退会状态"这一件事，与退会状态机
# 同源；`wm10_service.py` 2026-11-27 加锁序后触到 800 行红线，按域归位搬到这里，行为不变。


def advance_withdrawal(db: Session, refund_request_id: int) -> None:
    """退款执行成功后聚合推进关联退会流程：
    全部关联退款单 refunded → withdrawal completed（退会正式生效已由各路径落）。
    applying 态命中 = refund_linked 联动退会（会员费单成功即完成）。

    **B1-2（2026-11-27）**：退会行改**锁定读**。原先是普通读 + 盲写：
    会员费单与押金单两笔退款几乎同时落终态时，两边都可能读到 `open_cnt>0`（对方还没提交）
    → 退会永远卡在 `refunding`、`operation_locked` 不解除；也可能两边都判 0 → 双写 completed。
    锁序见 `lock_order.py`：`RefundRequest → Withdrawal`（同向既有路径，不反着来）。
    """
    # 2026-12-08 审计 P1-02 同族：按全局锁序补 Child 级（调用方通常已持锁，这里是
    # "重新进入也保证顺序"的防御；无锁定位只用来决定锁哪几行）。
    head = (
        db.query(RefundRequest.child_id, RefundRequest.withdrawal_id)
        .filter(RefundRequest.id == refund_request_id, RefundRequest.is_deleted == 0)
        .first()
    )
    if not head or not head.withdrawal_id:
        return
    if head.child_id:
        lock_order.lock_child(db, head.child_id)
    w = lock_order.lock_withdrawal(db, head.withdrawal_id)
    if not w or w.status not in (
        WithdrawalRequest.STATUS_REFUNDING,
        WithdrawalRequest.STATUS_APPLYING,
        WithdrawalRequest.STATUS_PENDING_SETTLE,
    ):
        return
    open_cnt = (
        db.query(func.count(RefundRequest.id))
        .filter(
            RefundRequest.withdrawal_id == w.id,
            RefundRequest.status.in_(
                [
                    RefundRequest.STATUS_PENDING,
                    RefundRequest.STATUS_APPROVED,
                    RefundRequest.STATUS_PROCESSING,
                    RefundRequest.STATUS_FAILED,
                ]
            ),
            RefundRequest.is_deleted == 0,
        )
        .scalar()
    )
    if open_cnt == 0:
        w.assert_transition(WithdrawalRequest.STATUS_COMPLETED)
        w.status = WithdrawalRequest.STATUS_COMPLETED
        child = db.query(Child).filter(Child.id == w.child_id).first()
        if child:
            if child.member_status != Child.MEMBER_WITHDRAWN:
                # B4/P2-6：唯一写口（同上；幂等守卫保留，避免重复触发连带动作查询）
                write_member_status(db, child, Child.MEMBER_WITHDRAWN)
                child.withdraw_reason = "user_withdrawal"
            child.operation_locked = 0


def settle_withdrawal_on_terminal(
    db: Session, req: RefundRequest, w: WithdrawalRequest, child: Child | None
) -> None:
    """结算退款单全部 reject/cancel 时推进退会状态（T5/B-13 20260903）。

    业务语义（用户确认）：全拒/全撤 = 退会整体失败（钱没退，会员资格不剥夺）
    → REJECTED + 解锁；部分成功（refunded_cnt > 0）→ advance_withdrawal
    语义 completed（幂等）。"""
    db.flush()  # 调用方已将本单改终态（rejected/cancelled）落库，open_cnt 才不含自身
    open_cnt = (
        db.query(func.count(RefundRequest.id))
        .filter(
            RefundRequest.withdrawal_id == w.id,
            RefundRequest.status.in_(
                [
                    RefundRequest.STATUS_PENDING,
                    RefundRequest.STATUS_APPROVED,
                    RefundRequest.STATUS_PROCESSING,
                    RefundRequest.STATUS_FAILED,
                ]
            ),
            RefundRequest.is_deleted == 0,
        )
        .scalar()
    )
    if open_cnt:
        return
    refunded_cnt = (
        db.query(func.count(RefundRequest.id))
        .filter(
            RefundRequest.withdrawal_id == w.id,
            RefundRequest.status == RefundRequest.STATUS_REFUNDED,
            RefundRequest.is_deleted == 0,
        )
        .scalar()
    )
    if refunded_cnt > 0:
        advance_withdrawal(db, req.id)  # completed（幂等）
    else:
        w.assert_transition(WithdrawalRequest.STATUS_REJECTED)
        w.status = WithdrawalRequest.STATUS_REJECTED
        if child:
            child.operation_locked = 0


# S1（2026-12-01）：联动押金退款搬到 `deposit_refund_link.py`（本文件触 800 红线），
# 保留原 import 路径兼容（wm10_service 仍从这里 import）。
from backend.domain.identity.deposit_refund_link import (  # noqa: E402
    ensure_deposit_refund_on_withdrawal as ensure_deposit_refund_on_withdrawal,
)
