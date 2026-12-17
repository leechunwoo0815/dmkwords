# backend/domain/identity/wm10_service.py — 退款 / 退会 / 权益转让 / 评估报告
"""红线对齐（V1.1 §3.5 / §11.3 / R-302~R-305）：
- 退款：服务端算可退金额（比例/全额矩阵）；超管逐单审核；拒绝可再申请
- 退会：4 项前提（已还清/无逾期/无未结赔偿）；审核期冻结；通过自动发起押金退款
- 转让：12 项前置条件（R-303 的 14 语义项合并实现）+ 审核二次校验；通过时同事务 6 步（转出退会/押金退款自动发起/
  受让转正式并继承到期日/记录/解锁/留痕）；词数等级积分各是各的（不转）
- 冻结（operation_locked）：禁借/约/续/新订单/新测验/退款/退会/新转让
事务纪律：Service 统一 commit；留痕走审计事件。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.common.admin_notification_models import AdminNotification
from backend.common.admin_notifications import AdminNotifyService
from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity import lock_order, refund_online, refund_rules
from backend.domain.identity.guards import ensure_not_locked as _ensure_not_locked
from backend.domain.identity.member_status import write_member_status
from backend.domain.identity.models import (
    Child,
    Order,
    Parent,
    RefundRequest,
    WithdrawalRequest,
)
from backend.domain.identity.wm10_withdrawal_service import (
    advance_withdrawal,
    settle_withdrawal_on_terminal,
)
from backend.domain.identity.wm_notify import (
    notify_refund_executed,
    notify_refund_reviewed,
)


class RefundService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 可退金额（服务端唯一权威） ----------
    def preview(self, child: Child, order_id: int) -> dict:
        order = self._paid_order(child, order_id)
        amount = refund_rules.refundable_amount(self.db, order)
        paid = order.amount
        # X6 可退卡片三形态：proportional（比例退带折算过程）/ full（全额）/ zero（不可退）
        if amount <= 0:
            mode = "zero"
        elif amount < paid:
            mode = "proportional"
        else:
            mode = "full"
        calc: dict = {"mode": mode}
        if mode == "proportional":
            # 折算过程与实退算法**同源**（同一对函数：refund_rules.period_days / days_used）
            used = refund_rules.days_used(order)
            # P2-2（2026-12-09 专家审计）：预览的"期数"必须与实退分母同源——都用订单快照；
            # 读当前配置会让页面显示"60 天期"而金额仍按 30 天算（自相矛盾）。
            total = refund_rules.membership_period_days(order, self.db)
            calc.update(
                {
                    "days_used": used,
                    "days_total": total,
                    "days_remaining": max(0, total - used),
                }
            )
        return {
            "order_id": order.id,
            "order_no": order.order_no,
            "order_type": order.order_type,
            "paid_amount": str(paid),
            "refundable_amount": str(amount),
            "rule": refund_rules.rule_text(self.db, order),
            "calc": calc,
        }

    def _paid_order(self, child: Child, order_id: int) -> Order:
        order = (
            self.db.query(Order)
            .filter(
                Order.id == order_id,
                Order.child_id == child.id,
                Order.is_deleted == 0,
            )
            .with_for_update()
            .populate_existing()  # P1-F7：锁定读——apply 查重在锁内进行（并发双申请防僵尸单）
            .first()
        )
        if not order:
            raise NotFoundError("订单不存在")
        if order.status != Order.STATUS_PAID:
            raise ValidationError(f"订单状态 {order.status}，不可申请退款")
        # 红线（V1.1 §3.5）：押金退款不能单独申请，跟退会/转让流程一起办
        if order.order_type in (Order.TYPE_DEPOSIT, Order.TYPE_DEPOSIT_SUPPLEMENT):
            raise ValidationError("押金退款不能单独申请（随退会/权益转让流程自动发起）")
        return order

    # ---------- 家长申请 ----------
    def apply(
        self,
        child: Child,
        order_id: int,
        reason: str,
        skip_lock_check: bool = False,
        skip_commit: bool = False,
    ) -> RefundRequest:
        """创建统一退款申请（R-308 七态入口）。

        skip_lock_check：馆员批量路径（T16 活动取消）传 True——活动取消是馆员操作，
        孩子转让/退会锁定不应阻断退款台账创建（家长主动申请仍硬拦截）。
        skip_commit：T31 批量事务原子性——调用方（cancel_activity 循环）统一收口
        commit，单失败整体回滚无半程（家长主动单笔路径默认 False 即时提交）。"""
        if not reason or not reason.strip():
            raise ValidationError("必须填写退款原因")
        # 全局锁序（lock_order.py）第一级：**先锁 Child 再锁 Order**。
        # B1-2（2026-11-27 双审查 P1-2）：原先只锁订单行，R-309 联动建退会单的"已有进行中退会"
        # 判重是普通读，与家长侧 `WithdrawalService.apply`（锁 Child → 判重 → 建单）互相看不见
        # 对方的未提交行 → 同一孩子可同时存在两张活跃退会单（押金随后退两遍）。
        # 两边都以 Child 为串行化点后，第二方必然看见第一方已提交的那张。
        child = lock_order.lock_child(self.db, child.id) or child
        order = self._paid_order(child, order_id)
        # H-4/T30（PRD §9.3 单一事实源）：活动订单必须过活动退款矩阵——
        # 「我的订单」通用入口此前可绕过（已签到活动也能建退款单）。
        # skip_lock_check=True（馆员批量取消路径）豁免：活动已 cancelled 时
        # start_at 检查必然失败，批量退款逻辑上必须绕过；家长主动申请不豁免。
        # 2026-10-15 大审查 P1 #3：判据本体抽到 refund_rules.activity_refund_block，
        # 与退会结算链（wm10_withdrawal_service._settle_items）**共用同一份**（原先只有本入口查）。
        if (
            order.order_type in (Order.TYPE_ACTIVITY, Order.TYPE_FIRST_ACTIVITY)
            and not skip_lock_check
        ):
            block = refund_rules.activity_refund_block(self.db, order)
            if block:
                raise ValidationError(block)
        # R1（X6 返工）：0 元禁提交——0 元申请会联动创建退会单+锁孩子，
        # 审核员误批即 withdrawn（真业务陷阱，非纯 UX）
        # 2026-10-12 拍板（P7）：已随权益转让处置的订单不再受理退款
        # （同一笔年费既转给受让方又在退 = 重复得利；退费诉求在转让定价环节解决）
        if order.refund_status == Order.REFUND_STATUS_TRANSFERRED:
            raise ValidationError("该订单已随权益转让处置，不再受理退款申请")
        if refund_rules.refundable_amount(self.db, order) <= 0:
            raise ValidationError("该订单当前无可退金额")
        # dup 检查先于锁定检查（同订单重复申请给更具体的错误）
        dup = (
            self.db.query(func.count(RefundRequest.id))
            .filter(
                RefundRequest.order_id == order_id,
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
        if dup:
            raise ConflictError("该订单已有进行中的退款申请（同一时刻仅一个）")
        if not skip_lock_check:
            _ensure_not_locked(child)

        withdrawal = None
        if order.order_type in (Order.TYPE_OBSERVATION, Order.TYPE_FORMAL):
            # R-309：会员费退款申请本质 = 退会申请（同时创建 + 锁定）
            pending_withdrawal = (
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
            if pending_withdrawal:
                raise ConflictError("该孩子已有进行中的退会流程，会员服务费退款请走退会申请")
            withdrawal = WithdrawalRequest(
                child_id=child.id,
                source=WithdrawalRequest.SOURCE_REFUND,
                reason=f"会员服务费退款联动退会：{reason.strip()}",
            )
            self.db.add(withdrawal)
            try:
                self.db.flush()
            except IntegrityError:
                # B1-2 第三层防线：活跃退会唯一索引兜底（正常路径已由 Child 行锁串行化）
                self.db.rollback()
                raise ConflictError(
                    "该孩子已有进行中的退会流程，会员服务费退款请走退会申请"
                ) from None
            child.operation_locked = 1

        req = RefundRequest(
            kind=RefundRequest.KIND_ORDER,
            order_id=order_id,
            withdrawal_id=withdrawal.id if withdrawal else None,
            child_id=child.id,
            amount=refund_rules.refundable_amount(self.db, order),
            reason=reason.strip(),
        )
        self.db.add(req)
        self.db.flush()  # WM13：取自增 id 供通知 ref_id
        order.refund_status = Order.REFUND_STATUS_PENDING
        # WM13 触发点1：退款申请 → 管理待办通知（同事务，幂等，content 含原因原文）
        parent = self.db.query(Parent).filter(Parent.id == child.parent_id).first()
        AdminNotifyService(self.db).send(
            scene=AdminNotification.SCENE_REFUND_APPLY,
            title="【退款申请】",
            content=(
                f"【退款申请】{parent.name if parent else ''}为{child.name}申请退款 "
                f"￥{req.amount}（订单 {order.order_no}）。原因：{req.reason}"
            ),
            ref_type=AdminNotification.REF_REFUND_REQUEST,
            ref_id=str(req.id),
            applicant_name=f"{parent.name if parent else ''}·{child.name}",
            amount=req.amount,
        )
        if not skip_commit:
            self.db.commit()
        return req

    def cancel(self, child: Child, request_id: int) -> RefundRequest:
        """家长撤销待审核退款申请（BDD：状态 cancelled、订单恢复）。

        **2026-11-29 专家复审 R4**：`child` 是调用方用普通读拿到的（`child_of_parent`），
        原先这里只锁退款单就去复位押金、撤销联动退会（= 解除孩子的转让/退会冻结）。
        冻结的写入方（退会 apply / 转让 create）都在 **Child 行锁内**，撤销不持该锁就能与其交错
        → 冻结被撤销方"凭空解开"，孩子可继续借书/下单。改成两段式 `Child → RefundRequest`
        （与 review/execute 同序）。
        """
        head = lock_order.lock_refund_head(self.db, request_id)
        if head is not None:
            lock_order.lock_child(self.db, head.child_id)
        req = (
            self.db.query(RefundRequest)
            .filter(
                RefundRequest.id == request_id,
                RefundRequest.child_id == child.id,
                RefundRequest.is_deleted == 0,
            )
            # 第八轮审查 P2-2：**撤销必须与 review/execute 抢同一把行锁**。原先这里是普通读：
            # 家长的 SELECT 可以在审核提交前读到 `pending`，其 UPDATE 排在审核/执行的行锁之后
            # 执行 → 把已 `approved/processing/refunded` 的单**覆盖回 cancelled**（线上退款
            # Phase 1 已提交网关时更糟：本地显示"已撤销"而钱正在退出，押金还会被复位）。
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not req:
            raise NotFoundError("退款申请不存在")
        if req.status != RefundRequest.STATUS_PENDING:
            raise ValidationError(f"申请状态 {req.status}，不可撤销")
        req.assert_transition(RefundRequest.STATUS_CANCELLED)
        req.status = RefundRequest.STATUS_CANCELLED
        self._restore_deposit_if_refund_terminal(req)  # 家长撤销押金退款 = 钱没出去 → 押金复位
        if req.order_id:
            order = self.db.query(Order).filter(Order.id == req.order_id).first()
            if order and order.refund_status in (Order.REFUND_STATUS_PENDING,):
                order.refund_status = Order.REFUND_STATUS_NONE
        # 联动退会申请一并撤销 + 解锁（R-309 联动创建的）
        if req.withdrawal_id:
            w = (
                self.db.query(WithdrawalRequest)
                .filter(WithdrawalRequest.id == req.withdrawal_id)
                .with_for_update()
                .populate_existing()  # B-13：锁定读防并发覆盖
                .first()
            )
            if w and w.status == WithdrawalRequest.STATUS_APPLYING:
                w.assert_transition(WithdrawalRequest.STATUS_CANCELLED)
                w.status = WithdrawalRequest.STATUS_CANCELLED
                child.operation_locked = 0
            elif w and w.status in (
                WithdrawalRequest.STATUS_REFUNDING,
                WithdrawalRequest.STATUS_PENDING_SETTLE,
            ):
                # T5/B-13：结算退款单终态推进（全部撤销）——全撤退会失败、部分成功 completed
                settle_withdrawal_on_terminal(self.db, req, w, child)
        # WM13 L2 回写：家长撤销 → 该单管理待办审计标注来源（幂等）
        AdminNotifyService(self.db).mark_handled(
            ref_type=AdminNotification.REF_REFUND_REQUEST,
            ref_id=str(req.id),
            note="家长已撤销",
        )
        self.db.commit()
        return req

    # ---------- 管理端 ----------

    def review(self, admin, request_id: int, approve: bool, remark: str) -> dict:
        """超管审核（R-308）：approve → approved（待执行）；拒绝 → rejected。
        执行（线下打款登记/线上原路）走 execute。

        **锁序（2026-11-27 B1-1/B1-2 统一）**：原先是 `RefundRequest → Order`（锁退款单后再锁
        订单行）——与 execute 的 `Child → Order → RefundRequest` **正好成环**：执行方持订单锁等
        退款单锁、审核方持退款单锁等订单锁，InnoDB 必选一个当受害者（1213）。现在同样走
        `Child → Order → RefundRequest`：先无锁定位读拿键，再按序加锁，最后锁定读刷新。
        """
        head = lock_order.lock_refund_head(self.db, request_id)
        if head is None:
            raise ValidationError("退款申请不存在或已处理")
        lock_order.lock_child(self.db, head.child_id)
        if head.kind == RefundRequest.KIND_ORDER and head.order_id:
            lock_order.lock_order(self.db, head.order_id)
        req = lock_order.lock_refund_request(self.db, request_id)
        if not req or req.status != RefundRequest.STATUS_PENDING:
            raise ValidationError("退款申请不存在或已处理")
        if approve:
            req.assert_transition(RefundRequest.STATUS_APPROVED)
            req.status = RefundRequest.STATUS_APPROVED
            if req.kind == RefundRequest.KIND_ORDER and req.order_id:
                order = (
                    self.db.query(Order)
                    .filter(Order.id == req.order_id)
                    .with_for_update()
                    .populate_existing()  # B-5/T24：防御纵深（RefundRequest 主锁已串行化主场景）
                    .first()
                )
                if order:
                    order.refund_status = Order.REFUND_STATUS_APPROVED
            # R-309 联动退会：审核通过 → 进入执行阶段（refunding），
            # 失败时 execute 分支才能回 pending_settle 并允许重试
            if req.withdrawal_id:
                w = (
                    self.db.query(WithdrawalRequest)
                    .filter(WithdrawalRequest.id == req.withdrawal_id)
                    .first()
                )
                if w and w.status == WithdrawalRequest.STATUS_APPLYING:
                    w.assert_transition(WithdrawalRequest.STATUS_REFUNDING)
                    w.status = WithdrawalRequest.STATUS_REFUNDING
        else:
            if not remark or not remark.strip():
                raise ValidationError("拒绝退款必须填写原因（家长可见）")
            req.assert_transition(RefundRequest.STATUS_REJECTED)
            req.status = RefundRequest.STATUS_REJECTED
            self._restore_deposit_if_refund_terminal(req)  # 押金退款被拒 = 钱没出去 → 押金复位
            if req.kind == RefundRequest.KIND_ORDER and req.order_id:
                order = (
                    self.db.query(Order)
                    .filter(Order.id == req.order_id)
                    .with_for_update()
                    .populate_existing()  # B-5/T24：防御纵深同上
                    .first()
                )
                if order and order.refund_status == Order.REFUND_STATUS_PENDING:
                    order.refund_status = Order.REFUND_STATUS_NONE
                # 第八轮审查 P1-8：活动报名退款被拒 → 报名回退 `enrolled`（成功路径的对偶，
                # 原先只有 deprecated 端点做，退款中心走统一端点 → 报名永久卡退款中）
                if order and order.order_type == Order.TYPE_ACTIVITY:
                    from backend.domain.activity.enrollment_ops import (
                        restore_enrollment_after_refund_rejected,
                    )

                    restore_enrollment_after_refund_rejected(self.db, order)
            # 联动退会申请一并拒绝 + 解锁（R-309 联动创建的；拒绝后家长可再申请）
            if req.withdrawal_id:
                w = (
                    self.db.query(WithdrawalRequest)
                    .filter(WithdrawalRequest.id == req.withdrawal_id)
                    .with_for_update()
                    .populate_existing()  # B-13：锁定读防并发覆盖
                    .first()
                )
                child = self.db.query(Child).filter(Child.id == req.child_id).first()
                if w and w.status == WithdrawalRequest.STATUS_APPLYING:
                    w.assert_transition(WithdrawalRequest.STATUS_REJECTED)
                    w.status = WithdrawalRequest.STATUS_REJECTED
                    if child:
                        child.operation_locked = 0
                elif w and w.status in (
                    WithdrawalRequest.STATUS_REFUNDING,
                    WithdrawalRequest.STATUS_PENDING_SETTLE,
                ):
                    # T5/B-13：结算退款单终态推进（全部拒绝）——全拒退会失败、部分成功 completed
                    settle_withdrawal_on_terminal(self.db, req, w, child)
        req.review_remark = remark or None
        req.reviewed_by = admin.id
        req.reviewed_at = datetime.now()
        publish_audit(
            self.db,
            admin=admin,
            action="refund.review",
            target_type="refund_request",
            target_id=str(request_id),
            detail={"approve": approve, "amount": str(req.amount), "kind": req.kind},
            reason=remark or ("退款审核通过，待执行" if approve else "退款拒绝"),
        )
        # WM11：退款审核结果通知家长
        child = self.db.query(Child).filter(Child.id == req.child_id).first()
        if child:
            notify_refund_reviewed(self.db, child, req, approve, remark)
        # WM13 L2 回写：审核终态 → 该单管理待办审计回写（幂等）
        AdminNotifyService(self.db).mark_handled(
            ref_type=AdminNotification.REF_REFUND_REQUEST, ref_id=str(req.id), admin=admin
        )
        self.db.commit()
        return {"id": req.id, "status": req.status}

    def abandon(self, admin, request_id: int, reason: str) -> dict:
        """废弃「执行失败」的押金退款单（X-04，2026-12-06 终审 P1）。

        实现在 `identity/refund_abandon.py`（本文件已贴 800 行红线）；口径见那里的模块 docstring。
        """
        from backend.domain.identity.refund_abandon import abandon_refund

        return abandon_refund(self.db, admin, request_id, reason)

    def execute(
        self,
        admin,
        request_id: int,
        success: bool,
        remark: str,
        manual_override: bool = False,
    ) -> dict:
        """执行退款（R-308：approved/failed → processing → refunded/failed）；线上单自动原路退回。

        **锁序（B1-1，2026-11-27 双审查 P1-1）**：`Child → Order → RefundRequest →（Deposit）`。
        两段式：先无锁定位读拿加锁键（不据此做任何业务判断），再按锁序逐级加锁，最后锁定读刷新。
        **订单行锁就是"同一订单退款"的串行化点**——原实现只锁退款单行，同一订单的两笔退款
        （典型：两笔都 failed 的单**同时**重试）可以各自穿透累计闸 → 一单出款两次。
        订单行锁与结算/确认收款/退款申请（都是 `Order → RefundRequest`）同向，不成环；
        从 Phase 1 提交（`submit_gateway_refund`）起订单锁释放，但此时本单已提交为 `processing`，
        后到者的锁定读累计闸必把它算进去。
        """
        head = lock_order.lock_refund_head(self.db, request_id)
        if head is None:
            raise ValidationError("退款申请不存在")
        lock_order.lock_child(self.db, head.child_id)
        if head.kind == RefundRequest.KIND_ORDER and head.order_id:
            lock_order.lock_order(self.db, head.order_id)
        req = lock_order.lock_refund_request(self.db, request_id)
        if not req:
            raise ValidationError("退款申请不存在")
        if req.gateway_unknown_at is not None:
            # WM12-C（审查 P0-1）：上一笔网关结果未知（超时窗口内微信可能已受理）——
            # 换新 out_refund_no 重提就是二次出款。先查单确认：
            # POST /api/admin/refund-requests/{id}/query-gateway（走 query_gateway）
            # 放在状态判断之前：未知态下先说清"该干什么"，而不是笼统的"状态不可执行"
            raise ValidationError("上一笔网关结果未知（可能已受理），请先「查单」确认后再重试")
        if req.status not in (
            RefundRequest.STATUS_APPROVED,
            RefundRequest.STATUS_FAILED,
        ):
            raise ValidationError("退款申请不存在或状态不可执行（需先审核通过）")
        # 2026-10-30 大审查 P1-2：活动费**执行前**必须重跑退款矩阵。
        # 申请时查过一次（apply_refund），但允许"活动开始前申请、参加后再审核执行"——
        # 六项复核又明确不含活动单，于是已签到的报名也会全额出款（成本已发生）。
        # 与家长申请入口共用同一判据（refund_rules.activity_refund_block），不另写规则。
        if req.kind == RefundRequest.KIND_ORDER and req.order_id:
            _act_order = self.db.query(Order).filter(Order.id == req.order_id).first()
            if _act_order and _act_order.order_type in (
                Order.TYPE_ACTIVITY,
                Order.TYPE_FIRST_ACTIVITY,
            ):
                refund_rules.assert_activity_refundable(self.db, _act_order)
        # T41（H-1·R-310 机器化）：退款执行六项复核——会员资格类（observation/
        # formal）与押金单（担保语义：未还书退押金=担保落空，Q4 批复）触发；
        # 活动费/自定义单不触发（退款不动会员态）。不过 → 422 列出未清项
        # 且不翻状态（保持 approved，处理完可再执行——M2 裁定：校验失败不流转）。
        # 豁免（X-15 批 288）：显式 manual_override 参数 + 超管；备注文本不再触发豁免。
        # 超管判定用字面量（"业务域不反向依赖 admin"架构纪律——AdminUser 常量在 admin 域）
        needs_check = False
        if req.kind == RefundRequest.KIND_ORDER and req.order_id:
            _o = self.db.query(Order).filter(Order.id == req.order_id).first()
            needs_check = bool(_o and _o.order_type in (Order.TYPE_OBSERVATION, Order.TYPE_FORMAL))
        elif req.kind == RefundRequest.KIND_DEPOSIT and req.deposit_id:
            needs_check = True
        if manual_override:
            if admin.role != "superadmin":
                raise ValidationError("人工放行仅限超级管理员")
            if not needs_check:
                raise ValidationError("该退款不涉及执行前六项复核，无需人工放行")
        manual_override = bool(manual_override and needs_check)
        # 批 290A（P0-13）：落库本次放行标记——线上原路退款走异步回调/查单落终态时
        # `refund_online.finalize_gateway_result` 会读它写回 `refund.execute` 审计。
        req.manual_override = manual_override
        # P0-D（2026-10-09）+ 2026-10-12 P1：退款**执行前**复核（押金看余额 / 订单看累计）
        from backend.domain.identity import deposit_refund_guards as _guards

        if req.kind == RefundRequest.KIND_DEPOSIT and req.deposit_id:
            _guards.assert_deposit_refund_executable(self.db, req)
        elif req.kind == RefundRequest.KIND_ORDER and req.order_id:
            # 2026-10-12 审查 P1：订单退款累计复核（失败单可重试 + 新单可再申请 → 实测同单出款两次）
            _guards.assert_order_refund_executable(self.db, req)
        if needs_check and not manual_override:
            from backend.domain.identity.wm10_withdrawal_service import outstanding_obligations

            _c = self.db.query(Child).filter(Child.id == req.child_id).first()
            problems = outstanding_obligations(self.db, _c) if _c else []
            if problems:
                raise ValidationError("退款执行前需处理：" + "；".join(problems))
        req.assert_transition(RefundRequest.STATUS_PROCESSING)
        req.status = RefundRequest.STATUS_PROCESSING
        self.db.flush()

        # WM12-B：渠道跟着**原单**走——线上支付的原路退回，线下收款的照旧人工打款登记
        handled, channel_note = refund_online.route_online(
            self.db,
            admin,
            req,
            remark=remark,
            manual_override=manual_override,
            finalize=self._finalize_refund,
        )
        if handled:
            return {"id": req.id, "status": req.status, "channel": "wechat"}
        self._finalize_refund(
            admin,
            req,
            success=success,
            remark=remark,
            manual_override=manual_override,
            channel="offline" if not channel_note else "offline_manual",
            channel_note=channel_note,
        )
        return {"id": req.id, "status": req.status, "channel": "offline"}

    def query_gateway(self, admin, request_id: int) -> dict:
        """退款查单（WM12-C 审查 P0-1）：未知态/执行中的线上退款单调微信确认结果后收口。

        未知态（网关超时）唯一的合法出路——查得"未受理"才允许重试（换新商户退款单号），
        查得"已退款"直接落终态，查得"处理中"就等回调；查单失败则未知态保持（不猜）。
        """
        return refund_online.resolve_unknown(
            self.db, admin, request_id, finalize=self._finalize_refund
        )

    def _finalize_refund(
        self,
        admin,
        req: RefundRequest,
        *,
        success: bool,
        remark: str,
        manual_override: bool,
        channel: str,
        channel_note: str = "",
    ) -> None:
        """退款落终态**单一链路**：人工打款与微信原路回调共用；调用方不 commit，本方法内 commit。"""
        if success:
            req.assert_transition(RefundRequest.STATUS_REFUNDED)
            req.status = RefundRequest.STATUS_REFUNDED
            if req.kind == RefundRequest.KIND_ORDER and req.order_id:
                order = self.db.query(Order).filter(Order.id == req.order_id).first()
                if order and order.status == Order.STATUS_PAID:
                    order.status = Order.STATUS_REFUNDED
                    order.refund_status = Order.REFUND_STATUS_REFUNDED
                    # 活动订单 → 联动报名退款（同事务）
                    if order.order_type == Order.TYPE_ACTIVITY:
                        self._refund_activity_enrollment(order, admin)
                    # 会员费退款成功 → 联动退会（R-310：withdrawn + 自动发起押金退款）
                    if order.order_type in (Order.TYPE_OBSERVATION, Order.TYPE_FORMAL):
                        self._complete_refund_withdrawal(admin, req, order)
            elif req.kind == RefundRequest.KIND_DEPOSIT and req.deposit_id:
                from backend.domain.billing.models import Deposit
                from backend.domain.identity.deposit_refund_guards import (
                    lock_deposit,
                    reset_deposit_if_active_member,
                )

                # B8（2026-10-28）：押金分支原先普通读 → 两笔 PROCESSING 退款回调可各自
                # 读到同一余额（lost update）。与复核侧同用一把行锁（锁定读 + populate_existing）。
                dep = lock_deposit(self.db, req.deposit_id)
                if dep:
                    if dep.available_amount < req.amount:
                        # P0-D 纵深：不掩盖——台账照实记负 + 异常审计（细则见 deposit_refund_guards）
                        from backend.domain.identity.deposit_refund_guards import (
                            publish_deposit_overdraft,
                        )

                        publish_deposit_overdraft(self.db, admin=admin, req=req, dep=dep)
                    dep.assert_transition(Deposit.STATUS_REFUNDED)
                    dep.status = Deposit.STATUS_REFUNDED
                    # B-4/T24：先扣减再记账——balance_after 取实扣后余额（当前全额退同为 0）
                    dep.available_amount = dep.available_amount - req.amount
                    from backend.domain.billing.models import DepositLedger

                    self.db.add(
                        DepositLedger(
                            deposit_id=dep.id,
                            entry_type=DepositLedger.ENTRY_REFUND,
                            amount=req.amount,
                            balance_after=dep.available_amount,
                            reason=remark or "押金退款执行",
                            operator_id=admin.id,
                        )
                    )
                    # 2026-10-30 大审查 P1-4：退款在途时重新入会 → 账户不能永久卡 refunded
                    reset_deposit_if_active_member(self.db, req.child_id, req.withdrawal_id)
        else:
            if not remark or not remark.strip():
                raise ValidationError("执行失败必须填写原因（留痕）")
            req.assert_transition(RefundRequest.STATUS_FAILED)
            req.status = RefundRequest.STATUS_FAILED
            if req.kind == RefundRequest.KIND_ORDER and req.order_id:
                order = self.db.query(Order).filter(Order.id == req.order_id).first()
                if order:
                    order.refund_status = Order.REFUND_STATUS_FAILED
            # 关联退会流程回待结算（R-311：失败可回 pending_settle 人工重新处理）
            if req.withdrawal_id:
                w = (
                    self.db.query(WithdrawalRequest)
                    .filter(WithdrawalRequest.id == req.withdrawal_id)
                    .first()
                )
                if w and w.status == WithdrawalRequest.STATUS_REFUNDING:
                    w.assert_transition(WithdrawalRequest.STATUS_PENDING_SETTLE)
                    w.status = WithdrawalRequest.STATUS_PENDING_SETTLE
        req.review_remark = remark or req.review_remark
        req.reviewed_by = admin.id
        req.reviewed_at = datetime.now()
        publish_audit(
            self.db,
            admin=admin,
            action="refund.execute",
            target_type="refund_request",
            target_id=str(req.id),
            detail={
                "success": success,
                "amount": str(req.amount),
                "kind": req.kind,
                "manual_override": manual_override,
                "channel": channel,
                "gateway_note": channel_note,
                "out_refund_no": req.out_refund_no or "",
                "gateway_refund_id": req.gateway_refund_id or "",
            },
            reason=remark or ("退款执行成功" if success else "退款执行失败"),
        )
        # WM11：退款到账 / 退款失败通知家长
        child = self.db.query(Child).filter(Child.id == req.child_id).first()
        if child:
            notify_refund_executed(self.db, child, req, success, remark)
        # WM13 触发点5（Q5 裁定）：退款执行失败 → 管理待办通知（运营重试入口）。
        # 2026-10-18（P1-3）：通知体移到 `wm_notify`（本文件 800 行上限；顺带把 P1-3 的业务键
        # `attempt:{gateway_attempts}` + `ignore_handled` 收在同一处）。
        if not success:
            from backend.domain.identity.wm_notify import notify_refund_execute_failed

            notify_refund_execute_failed(self.db, req, child, remark)
        # WM13 L2 回写（Q5 配套）：执行成功 = refund_execute_failed 预警闭环（幂等）
        if success:
            AdminNotifyService(self.db).mark_handled(
                ref_type=AdminNotification.REF_REFUND_REQUEST, ref_id=str(req.id), admin=admin
            )
        # P1-F9（方案 A）：聚合推进并入主事务（原双 commit 事务分裂——主流程提交后、
        # 聚合推进前崩溃 → 退会永久卡 refunding + operation_locked 不解除）。
        # 同事务内 flush 后 ORM 对象已更新，_advance_withdrawal 可见本事务终态；
        # 推进失败 → 整体回滚（退款单不落 refunded），不再半提交。
        if success:
            self.db.flush()  # P1-F9：autoflush=False——先刷本事务修改（refunded），聚合推进的查询才可见
            advance_withdrawal(self.db, req.id)
        self.db.commit()

    def _complete_refund_withdrawal(self, admin, req: RefundRequest, order: Order) -> None:
        """会员费退款成功（R-310）：child → withdrawn + 自动发起押金退款。
        退会原因：refund_linked 联动 = user_refund；主动退会结算单 = user_withdrawal。"""
        child = self.db.query(Child).filter(Child.id == req.child_id).first()
        if not child or child.member_status == Child.MEMBER_WITHDRAWN:
            return
        if child.operation_locked and not req.withdrawal_id:
            # R11-b/F2（2026-10-26）：审核流程中（冻结标志已提交）的**单笔**会员费退款不得把
            # 孩子直接写成 withdrawn——审核结果未定，且解锁唯一出口是 `_advance_withdrawal`；
            # 退款本身照常入账，退会状态交给退会结算/审核链收口（原退会单仍 applying）。
            return
        reason_code = "user_refund"
        if req.withdrawal_id:
            w = (
                self.db.query(WithdrawalRequest)
                .filter(WithdrawalRequest.id == req.withdrawal_id)
                .first()
            )
            if w and w.source == WithdrawalRequest.SOURCE_NORMAL:
                reason_code = "user_withdrawal"
        # B4/P2-6（第九轮审查）：走**会员状态唯一写口**——直赋会漏掉待评估时钟维护
        # （与押金连带动作；本处写 WITHDRAWN，押金复位只对"重新入会"生效故为无操作）。
        write_member_status(self.db, child, Child.MEMBER_WITHDRAWN)
        child.withdraw_reason = reason_code
        # B-2/T22：此处不再解锁——主动退会可能有两笔结算退款单（会员费+押金），
        # 会员费 execute 成功即解锁会让押金单仍在途时孩子已解锁（状态语义不一致）。
        # 解锁唯一出口 = _advance_withdrawal（全部退款单终态才 completed+解锁；
        # T5 后 reject/cancel 也有出口，语义闭环）。refund_linked 单申请路径行为不变。
        # 自动发起押金退款申请（可用余额；已有进行中押金单则不重复发起）
        # R11-b：块体抽到退会域（`ensure_deposit_refund_on_withdrawal`），本文件守住 800 行红线。
        from backend.domain.identity.wm10_withdrawal_service import (
            ensure_deposit_refund_on_withdrawal,
        )

        ensure_deposit_refund_on_withdrawal(self.db, child, source_refund_id=req.id)

    def _restore_deposit_if_refund_terminal(self, req: RefundRequest) -> None:
        """押金退款单走到「钱没出去」的终态（rejected/cancelled）→ 押金账户从 `refunding` 复位。

        第四轮大审查（2026-10-17，PRD §3.6 同日增补第二条回退边）：`refunding` 此前没有回退边，
        馆员拒绝或家长撤销押金退款单后，押金永久卡在退款中——孩子是会员却借不了书、约不了、
        扣不了赔偿、补缴/建单全拒，唯一出路是再提一次退会。

        判据挂在**退款单**的终态上（而不是"退会单终态"）：退会结算会同时建「会员费退款单」与
        「押金退款单」，只拒押金那一张时退会单还没到终态，但押金的钱确实没出去、必须当场复位。
        """
        if req.kind != RefundRequest.KIND_DEPOSIT:
            return
        from backend.domain.billing.service import DepositService

        DepositService(self.db).restore_after_refund_rejected(req.child_id)

    def _refund_activity_enrollment(self, order: Order, admin=None) -> None:
        from backend.domain.activity.models import ActivityEnrollment

        e = (
            self.db.query(ActivityEnrollment)
            .filter(
                ActivityEnrollment.order_id == order.id,
                ActivityEnrollment.is_deleted == 0,
            )
            .first()
        )
        if e and e.status in (
            ActivityEnrollment.STATUS_ENROLLED,
            ActivityEnrollment.STATUS_REFUND_PENDING,
        ):
            e.assert_transition(ActivityEnrollment.STATUS_REFUNDED)
            e.status = ActivityEnrollment.STATUS_REFUNDED
            # WM13 L2 回写（T16 随动微调）：execute 联动翻终态后，该活动已无
            # refund_pending 报名 → 聚合待办回写（T16 前由 review_refund approve
            # 即翻终态触发；approve≠终态后改由 execute 侧收口）
            from sqlalchemy import func as _func

            from backend.common.admin_notification_models import AdminNotification
            from backend.common.admin_notifications import AdminNotifyService

            # 教训 41（E-20260901-01 同族）：session autoflush 关闭时，上面 e 的
            # 翻转未落库，同事务 COUNT 会读到自身旧态（多算 1）——先 flush
            self.db.flush()
            remaining = (
                self.db.query(_func.count(ActivityEnrollment.id))
                .filter(
                    ActivityEnrollment.activity_id == e.activity_id,
                    ActivityEnrollment.status == ActivityEnrollment.STATUS_REFUND_PENDING,
                    ActivityEnrollment.is_deleted == 0,
                )
                .scalar()
                or 0
            )
            if remaining == 0:
                AdminNotifyService(self.db).mark_handled(
                    ref_type=AdminNotification.REF_ACTIVITY,
                    ref_id=str(e.activity_id),
                    admin=admin,
                )


# WithdrawalService 拆出至 wm10_withdrawal_service.py（god file 800 行限制）；
# 此处 re-export 保持既有引用路径（router/miniapp_router/测试）不变
from backend.domain.identity.wm10_withdrawal_service import (  # noqa: E402, F401  # isort: skip
    WithdrawalService,
)
