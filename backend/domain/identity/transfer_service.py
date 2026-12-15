# backend/domain/identity/transfer_service.py — 权益转让（WM10，从 wm10_service 拆出）
"""R-305 权益转让：12 项前置条件（R-303 的 14 个语义项合并实现）、家长申请/撤销、超管审核 12 步事务（转出方退会 +
押金退款自动发起 + 受让方继承到期日 + WithdrawalRequest 记录 + 年费不退款留痕）。

事务纪律：Service 统一 commit；留痕走审计事件。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from backend.common.config_service import ConfigService
from backend.common.exceptions import NotFoundError, ValidationError
from backend.common.notification_models import Notification
from backend.common.notifications import SCENE_OTHER_TRANSFER_RESULT, NotificationService
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.circulation.models import BorrowRecord
from backend.domain.identity.member_status import write_member_status
from backend.domain.identity.models import (
    Child,
    Order,
    Parent,
    RefundRequest,
    TransferRequest,
    WithdrawalRequest,
)
from backend.domain.identity.wm_notify import parent_openid


class TransferService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 12 项前置条件（返回 [名称, 是否满足] 列表；口径见下方 docstring） ----------
    def check_conditions(
        self,
        parent,
        source: Child,
        target: Child,
        exclude_transfer_id: int | None = None,
    ) -> list[dict]:
        """转让前置条件（R-303）。

        T42 对照实况：R-303 概括的 14 个语义项合并实现为 12 检查（无借阅/逾期
        合"图书已全部归还"；遗失/损坏/赔偿合"无未结清赔偿款"；进行中退会/退款/
        转让合"没有进行中的申请"）+ 2 项加固（同家长前提/无进行中预约）——
        原注释自称 16 项系虚标，已修正；对照表见任务包目录 27-M2 对照表。
        exclude_transfer_id 用于审核二次校验（排除本单自身造成的状态）。"""
        skip_lock_checks = exclude_transfer_id is not None
        checks: list[tuple[str, bool]] = []

        def _has_pending(child_id: int) -> bool:
            # P0-D（2026-10-09 外部专家复核 + 本地亲验）：原先只数 PENDING——**已批准未执行**
            # 的押金退款单（APPROVED）与在途执行（PROCESSING）不算"进行中"，
            # 于是"押金退款已批、孩子已解锁"时转让照发 → 同一押金第二笔全额退款单
            # → 两笔都执行 → available=-1200（实测）。三种在途态一律算进行中。
            pending_refund = (
                self.db.query(func.count(RefundRequest.id))
                .filter(
                    RefundRequest.child_id == child_id,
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
            pending_withdraw = (
                self.db.query(func.count(WithdrawalRequest.id))
                .filter(
                    WithdrawalRequest.child_id == child_id,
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
            return bool(pending_refund or pending_withdraw)

        active_borrows = lambda cid: (  # noqa: E731
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.child_id == cid,
                BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
                BorrowRecord.is_deleted == 0,
            )
            .scalar()
        )
        active_reservations = lambda cid: (  # noqa: E731
            self.db.query(func.count(Reservation.id))
            .filter(
                Reservation.child_id == cid,
                Reservation.status == Reservation.STATUS_ACTIVE,
                # 第十一轮：**过期未释放**的不算"进行中"（与 FE-3 读路径同口径）——
                # 原先只看 status，调度器停摆时一条到期预约会让转让申请/审核双双报
                # "转出方没有进行中的预约"，馆员无法自助解封。
                Reservation.expires_at > datetime.now(),
                Reservation.is_deleted == 0,
            )
            .scalar()
        )

        checks.append(
            ("同一家长账号下的两个孩子", source.parent_id == target.parent_id == parent.id)
        )
        checks.append(
            (
                "转出方是正式会员",
                source.member_status == Child.MEMBER_FORMAL and source.is_active_member,
            )
        )
        checks.append(
            (
                "转出方会员剩余时间大于 0",
                bool(source.member_expire and source.member_expire > date.today()),
            )
        )
        if not skip_lock_checks:
            checks.append(("转出方未处于冻结流程", not source.operation_locked))
        checks.append(("转出方没有进行中的申请（退款/退会/转让）", not _has_pending(source.id)))
        checks.append(("转出方图书已全部归还", active_borrows(source.id) == 0))
        checks.append(("转出方没有进行中的预约", active_reservations(source.id) == 0))
        from backend.domain.billing.models import Deposit

        dep = (
            self.db.query(Deposit)
            .filter(Deposit.child_id == source.id, Deposit.is_deleted == 0)
            .first()
        )
        checks.append(
            ("转出方无未结清赔偿款", not (dep and dep.unpaid_balance and dep.unpaid_balance > 0))
        )
        if not skip_lock_checks:
            checks.append(("受让方未处于冻结流程", not target.operation_locked))
        checks.append(
            (
                "受让方从未入会或已退会",
                target.member_status in (Child.MEMBER_NONE, Child.MEMBER_WITHDRAWN),
            )
        )
        checks.append(("受让方没有进行中的申请", not _has_pending(target.id)))
        dup_q = self.db.query(func.count(TransferRequest.id)).filter(
            TransferRequest.status == TransferRequest.STATUS_PENDING,
            TransferRequest.is_deleted == 0,
            (TransferRequest.source_child_id.in_([source.id, target.id]))
            | (TransferRequest.target_child_id.in_([source.id, target.id])),
        )
        if exclude_transfer_id is not None:
            dup_q = dup_q.filter(TransferRequest.id != exclude_transfer_id)
        dup = dup_q.scalar()
        checks.append(("没有进行中的其他转让", not dup))
        return [{"name": n, "ok": ok} for n, ok in checks]

    def apply(self, parent, source_child_id: int, target_child_id: int) -> dict:
        if source_child_id == target_child_id:
            raise ValidationError("转出方和受让方不能是同一个孩子")
        # P2-12（2026-10-17 第六十九批·大审查）：并发双击时两个请求可能**都过了条件检查、
        # 都插单**（表上也没有唯一约束）。这里按 id 升序锁住双方 Child 行（锁序纪律：
        # 全局锁序里 Child 最先；两行同向加锁避免 AB-BA），锁定后重读快照——后到者会看到
        # `operation_locked=1` 而在条件检查处失败（串行化，不产生第二条 pending）。
        locked = (
            self.db.query(Child)
            .filter(Child.id.in_(sorted({source_child_id, target_child_id})))
            .order_by(Child.id)
            .with_for_update()
            .populate_existing()
            .all()
        )
        by_id = {c.id: c for c in locked}
        source = by_id.get(source_child_id)
        target = by_id.get(target_child_id)
        # P2-7（第九轮审查，铁律 128 同族）：**越权与不存在同回应**——原先"不存在"走 404
        # 「孩子不存在」、"是别人的孩子"走 422「只能在自己账号的孩子之间转让」，两者**可区分**
        # ⇒ 遍历 child_id 即能枚举出哪些 id 真实存在。同族已修点位：`_pending_of`（本文件
        # 2026-10-16）、`transfer_conditions`（miniapp_router）、`_owned_order`（payment_service）。
        if (
            source is None
            or target is None
            or source.is_deleted
            or target.is_deleted
            or source.parent_id != parent.id
            or target.parent_id != parent.id
        ):
            raise NotFoundError("孩子不存在")
        checks = self.check_conditions(parent, source, target)
        failed = [c["name"] for c in checks if not c["ok"]]
        if failed:
            raise ValidationError("转让条件不满足：" + "；".join(failed))
        hours = int(ConfigService(self.db).get_value("transfer_review_timeout_hours"))
        req = TransferRequest(
            source_child_id=source.id,
            target_child_id=target.id,
            expires_at=datetime.now() + timedelta(hours=hours),
        )
        self.db.add(req)
        self.db.flush()  # WM13：取自增 id 供通知 ref_id
        source.operation_locked = 1
        target.operation_locked = 1
        # WM13 触发点3：转让申请 → 管理待办通知（同事务，幂等）
        from backend.common.admin_notification_models import AdminNotification
        from backend.common.admin_notifications import AdminNotifyService

        AdminNotifyService(self.db).send(
            scene=AdminNotification.SCENE_TRANSFER_APPLY,
            title="【权益转让】",
            content=(
                f"【权益转让】{parent.name}申请将 {source.name} 的会员权益转让给 {target.name}"
            ),
            ref_type=AdminNotification.REF_TRANSFER,
            ref_id=str(req.id),
            applicant_name=f"{parent.name}·{source.name}",
        )
        self.db.commit()
        return {
            "id": req.id,
            "status": req.status,
            "expires_at": str(req.expires_at),
            "conditions": checks,
        }

    def _child(self, child_id: int) -> Child:
        child = self.db.query(Child).filter(Child.id == child_id, Child.is_deleted == 0).first()
        if not child:
            raise NotFoundError("孩子不存在")
        return child

    def my_list(self, parent) -> list[dict]:
        self.expire_overdue()
        child_ids = [
            c.id
            for c in self.db.query(Child.id)
            .filter(Child.parent_id == parent.id, Child.is_deleted == 0)
            .all()
        ]
        if not child_ids:
            return []
        rows = (
            self.db.query(TransferRequest)
            .filter(
                (TransferRequest.source_child_id.in_(child_ids))
                | (TransferRequest.target_child_id.in_(child_ids)),
                TransferRequest.is_deleted == 0,
            )
            .order_by(TransferRequest.id.desc())
            .all()
        )
        return self._views(rows)

    def _views(self, rows: list[TransferRequest]) -> list[dict]:
        """批量视图（批 284 / 七维 P2）：台账/我的转让原先每行两次 SELECT child。"""
        ids = {r.source_child_id for r in rows} | {r.target_child_id for r in rows}
        children = (
            {c.id: c for c in self.db.query(Child).filter(Child.id.in_(ids)).all()} if ids else {}
        )
        return [self._view(r, children) for r in rows]

    def _view(self, r: TransferRequest, children: dict[int, Child] | None = None) -> dict:
        if children is None:
            src = self.db.query(Child).filter(Child.id == r.source_child_id).first()
            tgt = self.db.query(Child).filter(Child.id == r.target_child_id).first()
        else:
            src = children.get(r.source_child_id)
            tgt = children.get(r.target_child_id)
        return {
            "id": r.id,
            "source_child_id": r.source_child_id,
            "source_name": src.name if src else f"#{r.source_child_id}",
            "target_child_id": r.target_child_id,
            "target_name": tgt.name if tgt else f"#{r.target_child_id}",
            "status": r.status,
            "expires_at": str(r.expires_at),
            "review_remark": r.review_remark,
            "created_at": str(r.created_at),
        }

    def cancel(self, parent, transfer_id: int) -> dict:
        req = self._pending_of(parent, transfer_id)
        req.assert_transition(TransferRequest.STATUS_CANCELLED)
        req.status = TransferRequest.STATUS_CANCELLED
        self._unlock_both(req)
        # WM13 L2 回写：家长撤销 → 该单管理待办审计标注来源（幂等）
        from backend.common.admin_notification_models import AdminNotification
        from backend.common.admin_notifications import AdminNotifyService

        AdminNotifyService(self.db).mark_handled(
            ref_type=AdminNotification.REF_TRANSFER,
            ref_id=str(req.id),
            note="家长已撤销",
        )
        self.db.commit()
        return {"id": req.id, "status": req.status}

    def transfer_expiring_warn(self, hours_ahead: int = 24) -> int:
        """WM13 守护层：转让临近超时（剩 ≤ hours_ahead 小时且未过期）预警运营。

        幂等：dedup 每单一次（B11 唯一索引）；预警显示态由 StatusResolver 实时判定，
        转让 expired/reviewed 后自动失效——预警永远不会变成孤儿（S1）。
        """
        from backend.common.admin_notification_models import AdminNotification
        from backend.common.admin_notifications import AdminNotifyService

        now = datetime.now()
        deadline = now + timedelta(hours=hours_ahead)
        rows = (
            self.db.query(TransferRequest)
            .filter(
                TransferRequest.status == TransferRequest.STATUS_PENDING,
                TransferRequest.expires_at <= deadline,
                TransferRequest.expires_at > now,
                TransferRequest.is_deleted == 0,
            )
            .all()
        )
        svc = AdminNotifyService(self.db)
        sent = 0
        for r in rows:
            src = self.db.query(Child).filter(Child.id == r.source_child_id).first()
            tgt = self.db.query(Child).filter(Child.id == r.target_child_id).first()
            parent = (
                self.db.query(Parent).filter(Parent.id == src.parent_id).first() if src else None
            )
            hours_left = max(1, int((r.expires_at - now).total_seconds() // 3600))
            ok = svc.send(
                scene=AdminNotification.SCENE_TRANSFER_EXPIRING,
                title="【转让超时预警】",
                content=(
                    f"【转让超时预警】{parent.name if parent else ''}申请的转让"
                    f"（{src.name if src else ''} → {tgt.name if tgt else ''}）"
                    f"将在约 {hours_left} 小时后超时自动失效，请尽快审核"
                ),
                ref_type=AdminNotification.REF_TRANSFER,
                ref_id=str(r.id),
                applicant_name=f"{parent.name if parent else ''}·{src.name if src else ''}",
            )
            if ok:
                sent += 1
        if rows:
            self.db.commit()
        return sent

    def expire_overdue(self) -> int:
        """超时未审 → expired + 双方解锁（列表访问时惰性触发；WM11 定时任务接管）。

        P1-9（2026-10-09 审查）：原实现"读后无条件置位"——审核（`review`，带行锁）刚把单推到
        approved（12 步链已提交：源孩子退会、目标转正、押金退款发起），超时扫描若读到旧快照就会
        把它改回 `expired`，**记录与现实相反**。现在逐单**条件 UPDATE**：只有仍处于 pending
        且仍超时的行才被推进（影响行数=0 即已被审核抢先，跳过不动）。
        """
        now = datetime.now()
        # 文案里的"几小时"必须与**实际判定用的时限同源**（本仓老规矩：文案不许写死）。
        # 2026-10-13 验收亲验：把配置临时改成 0 后，通知仍写"超过 72 小时"——文案与配置脱节。
        timeout_hours = int(ConfigService(self.db).get_value("transfer_review_timeout_hours", "72"))
        rows = (
            self.db.query(TransferRequest)
            .filter(
                TransferRequest.status == TransferRequest.STATUS_PENDING,
                TransferRequest.expires_at < now,
                TransferRequest.is_deleted == 0,
            )
            .all()
        )
        expired = 0
        for r in rows:
            changed = (
                self.db.query(TransferRequest)
                .filter(
                    TransferRequest.id == r.id,
                    TransferRequest.status == TransferRequest.STATUS_PENDING,
                    TransferRequest.expires_at < now,
                    TransferRequest.is_deleted == 0,
                )
                .update(
                    {TransferRequest.status: TransferRequest.STATUS_EXPIRED},
                    synchronize_session=False,
                )
            )
            if not changed:
                continue  # 已被审核/取消抢先：不覆盖（这正是 P1-9 的坏交错）
            expired += 1
            self.db.expire(r)
            self._unlock_both(r)
            # 2026-10-13（第五十一轮·BDD 转让解封亲验）：PRD §3.5 第 4 条要求"3 天内不处理
            # 自动取消（双方冻结解除、**家长收到通知**）"——原实现只回写了管理端待办，
            # **家长侧零通知**（家长等到自己发现申请没了）。这里补齐家长站内信：
            # 与审核结果共用 other.transfer_result 场景，dedup_key 区分以免撞审核结果通知。
            source = self.db.query(Child).filter(Child.id == r.source_child_id).first()
            target = self.db.query(Child).filter(Child.id == r.target_child_id).first()
            if source is not None:
                NotificationService(self.db).send(
                    parent_id=source.parent_id,
                    scene=SCENE_OTHER_TRANSFER_RESULT,
                    title="权益转让已超时自动取消",
                    content=(
                        f"权益转让申请（{source.name} → {target.name if target else '受让方'}）"
                        f"超过 {timeout_hours} 小时未审核，已自动取消，双方锁定已解除。"
                    ),
                    category=Notification.CATEGORY_OTHER,
                    ref_type="transfer",
                    ref_id=str(r.id),
                    dedup_key="expired",
                    openid=parent_openid(self.db, source.parent_id),
                )
            # WM13 L2 回写：超时自动失效 → 该单管理待办审计标注来源（幂等）
            from backend.common.admin_notification_models import AdminNotification
            from backend.common.admin_notifications import AdminNotifyService

            AdminNotifyService(self.db).mark_handled(
                ref_type=AdminNotification.REF_TRANSFER,
                ref_id=str(r.id),
                note="已超时自动失效",
            )
        if expired:
            self.db.commit()
        return expired

    def _unlock_both(self, req: TransferRequest) -> None:
        """解除双方冻结——**仅当该孩子没有其它在途流程**（P2-12 + 2026-12-08 审计 P1-05）。

        原实现无条件解锁：并发/历史数据下若有两条 pending 转让牵涉同一孩子，撤销或超时
        其中一条会把另一条**仍在审核**的申请的冻结提前解除（该申请失去"审核期冻结"保护，
        孩子可被借书/退会/再转让）。解锁时逐人复查"还有没有别的在途申请"。

        2026-12-08 增补：转让审核通过时刚建了押金退款 + 退会单（`refunding`），
        原判据只看 pending 转让，导致**押金还在路上就把转出方解冻**——钱没回来、
        保护先没了。转出方的解锁唯一出口改为退会聚合终态（`advance_withdrawal` /
        `settle_withdrawal_on_terminal`），本方法遇到在途退款/退会一律跳过。
        """
        for cid in (req.source_child_id, req.target_child_id):
            other = (
                self.db.query(TransferRequest.id)
                .filter(
                    TransferRequest.id != req.id,
                    TransferRequest.is_deleted == 0,
                    TransferRequest.status == TransferRequest.STATUS_PENDING,
                    or_(
                        TransferRequest.source_child_id == cid,
                        TransferRequest.target_child_id == cid,
                    ),
                )
                .first()
            )
            if other or self._has_inflight_money_flow(cid):
                continue
            child = self.db.query(Child).filter(Child.id == cid).first()
            if child:
                child.operation_locked = 0

    def _has_inflight_money_flow(self, child_id: int) -> bool:
        """该孩子是否还有**在途的钱**（退款单未终态 / 退会单在退款中）。

        只要有一条，冻结就必须保留到钱真正落地——解锁由退款/退会聚合负责，不由转让审核代劳。
        """
        active_refund = (
            self.db.query(RefundRequest.id)
            .filter(
                RefundRequest.child_id == child_id,
                RefundRequest.is_deleted == 0,
                # 只认**退会/转让联动**的押金退款（有 withdrawal_id）；无关的订单退款
                # 不该把孩子一直冻着（冻结语义是"退会/转让审核中"）。
                RefundRequest.withdrawal_id.isnot(None),
                RefundRequest.status.in_(
                    [
                        RefundRequest.STATUS_PENDING,
                        RefundRequest.STATUS_APPROVED,
                        RefundRequest.STATUS_PROCESSING,
                    ]
                ),
            )
            .first()
        )
        if active_refund:
            return True
        return (
            self.db.query(WithdrawalRequest.id)
            .filter(
                WithdrawalRequest.child_id == child_id,
                WithdrawalRequest.is_deleted == 0,
                # 在途 = 申请中/待结算/退款中（模型里的 ACTIVE_STATUSES，单一来源）
                WithdrawalRequest.status.in_(WithdrawalRequest.ACTIVE_STATUSES),
            )
            .first()
            is not None
        )

    def _pending_of(self, parent, transfer_id: int) -> TransferRequest:
        req = (
            self.db.query(TransferRequest)
            .filter(TransferRequest.id == transfer_id, TransferRequest.is_deleted == 0)
            # 第八轮审查 P2-2：与 `review`（锁定读）同锁串行化——`cancel` 原先走普通读，
            # 可把**已审核通过**（孩子已退会/受让方已转正、押金退款已发起）的转让单改成 cancelled
            # 并解锁双方，记录与实际权益相反。
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not req:
            raise NotFoundError("转让申请不存在")
        child_ids = [
            c.id
            for c in self.db.query(Child.id)
            .filter(Child.parent_id == parent.id, Child.is_deleted == 0)
            .all()
        ]
        if req.source_child_id not in child_ids or req.target_child_id not in child_ids:
            # P2 #25（2026-10-16，第三轮大审查）：**越权与不存在同回应**（铁律 128）——
            # 原先是 422「无权操作」，与"不存在"的 404 可区分，id 连续即可枚举出别人有哪些申请。
            raise NotFoundError("转让申请不存在")
        if req.status != TransferRequest.STATUS_PENDING:
            raise ValidationError(f"转让状态 {req.status}，不可操作")
        return req

    # ---------- 管理端 ----------
    #: 管理端转让台账硬上限（P2-44：上限与是否已达上限经响应头告知）
    ADMIN_LIST_LIMIT = 200

    def admin_list(
        self, status: str | None = None, page: int = 1, page_size: int = ADMIN_LIST_LIMIT
    ) -> tuple[list[dict], int]:
        """管理端转让台账（**服务端分页**，P1-7）：返回 `(rows, total)`。"""
        self.expire_overdue()
        q = self.db.query(TransferRequest).filter(TransferRequest.is_deleted == 0)
        if status:
            q = q.filter(TransferRequest.status == status)
        total = q.count()
        size = max(1, min(int(page_size), self.ADMIN_LIST_LIMIT))
        offset = max(0, (max(1, int(page)) - 1) * size)
        rows = q.order_by(TransferRequest.id.desc()).offset(offset).limit(size).all()
        return self._views(rows), total

    def review(self, admin, transfer_id: int, approve: bool, remark: str) -> dict:
        req = (
            self.db.query(TransferRequest)
            .filter(TransferRequest.id == transfer_id, TransferRequest.is_deleted == 0)
            .with_for_update()
            .populate_existing()  # B-1（外部审计 20260903）：并发双审批防双 12 步事务——锁定读刷新 identity map
            .first()
        )
        if not req or req.status != TransferRequest.STATUS_PENDING:
            raise ValidationError("转让申请不存在或已处理")
        if req.expires_at < datetime.now():
            req.assert_transition(TransferRequest.STATUS_EXPIRED)
            req.status = TransferRequest.STATUS_EXPIRED
            self._unlock_both(req)
            self.db.commit()
            raise ValidationError("转让已超时自动取消")
        source = (
            self.db.query(Child)
            .filter(Child.id == req.source_child_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        target = (
            self.db.query(Child)
            .filter(Child.id == req.target_child_id)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not source or not target:
            raise NotFoundError("孩子不存在")
        if approve:
            # 二次校验（6 项核心：formal/剩余/无借阅/受让资格/无未结/同家长）
            from backend.domain.identity.models import Parent

            parent_obj = self.db.query(Parent).filter(Parent.id == source.parent_id).first()
            checks = self.check_conditions(parent_obj, source, target, exclude_transfer_id=req.id)
            failed = [c["name"] for c in checks if not c["ok"]]
            if failed:
                raise ValidationError("审核时条件不满足：" + "；".join(failed))
            # ---- 同事务 12 步（R-305）----
            req.assert_transition(TransferRequest.STATUS_APPROVED)
            req.status = TransferRequest.STATUS_APPROVED
            # 1) 转出方退会（年费不退；历史阅读成果保留）
            # B4/P2-6（第九轮审查）：走会员状态唯一写口（不再直赋——直赋会漏待评估时钟维护）
            write_member_status(self.db, source, Child.MEMBER_WITHDRAWN)
            source.withdraw_reason = "membership_transfer"
            # 2026-10-12 拍板（P7）：转出方的年费订单标记「已随转让处置」——否则家长端还能对
            # 这笔单发起退款并执行（同一笔年费既转给受让方又在退）。年费类型见 Order.TYPE_FORMAL。
            (
                self.db.query(Order)
                .filter(
                    Order.child_id == source.id,
                    Order.order_type == Order.TYPE_FORMAL,
                    Order.status == Order.STATUS_PAID,
                    Order.is_deleted == 0,
                )
                .update(
                    {Order.refund_status: Order.REFUND_STATUS_TRANSFERRED},
                    synchronize_session=False,
                )
            )
            # 2) 自动发起转出方押金退款申请
            from backend.domain.billing.models import Deposit

            dep = (
                self.db.query(Deposit)
                .filter(Deposit.child_id == source.id, Deposit.is_deleted == 0)
                .first()
            )
            deposit_refund_id = None
            if dep and dep.available_amount > 0:
                # P0-D 纵深（2026-10-09）：同一押金只允许一笔在途退款单。上方 `_has_pending`
                # 已按"孩子"拦过一道，这里按**押金账户**再拦一道——旁路创建/历史脏数据也挡得住。
                in_flight = (
                    self.db.query(func.count(RefundRequest.id))
                    .filter(
                        RefundRequest.deposit_id == dep.id,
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
                if in_flight:
                    raise ValidationError("该押金已有在途退款单，不能重复发起（先执行或撤销那笔）")
                rr = RefundRequest(
                    kind=RefundRequest.KIND_DEPOSIT,
                    deposit_id=dep.id,
                    child_id=source.id,
                    amount=dep.available_amount,
                    reason="权益转让通过，自动发起押金退款",
                )
                self.db.add(rr)
                self.db.flush()
                deposit_refund_id = rr.id
                dep.assert_transition(Deposit.STATUS_REFUNDING)
                dep.status = Deposit.STATUS_REFUNDING
                # S1（2026-12-01）：转让联动押金退款也是**待执行**退款 → 进管理待办
                from backend.domain.identity.wm_notify import notify_admin_refund_pending

                notify_admin_refund_pending(
                    self.db,
                    rr,
                    applicant=f"权益转让·{source.name}",
                    content=(
                        f"【退款申请】{source.name}权益转让通过，联动发起押金退款 "
                        f"￥{rr.amount}。待执行"
                    ),
                )
            # 3) 转出方退会记录（WM10-04：生成 WithdrawalRequest，状态随押金退款流程）
            w_req = WithdrawalRequest(
                child_id=source.id,
                source=WithdrawalRequest.SOURCE_TRANSFER,
                reason=f"权益转让 #{req.id} 审核通过，自动退会",
                status=(
                    WithdrawalRequest.STATUS_REFUNDING
                    if deposit_refund_id
                    else WithdrawalRequest.STATUS_COMPLETED
                ),
                review_remark=remark or "转让通过，自动退会",
                reviewed_by=admin.id,
                reviewed_at=datetime.now(),
            )
            self.db.add(w_req)
            self.db.flush()
            if deposit_refund_id:
                dep_rr = (
                    self.db.query(RefundRequest)
                    .filter(RefundRequest.id == deposit_refund_id)
                    .first()
                )
                dep_rr.withdrawal_id = w_req.id
            # 4) 年费不退款独立留痕（R-305 第 3 步）
            publish_audit(
                self.db,
                admin=admin,
                action="transfer.annual_fee_no_refund",
                target_type="child",
                target_id=str(source.id),
                detail={
                    "transfer_id": req.id,
                    "annual_fee_policy": "no_refund",
                    "note": "年度会员服务费不退款，会员剩余时长已整体转给受让方",
                },
                reason="权益转让：年度会员服务费不退款留痕（R-305）",
            )
            # 5) 受让方转正式会员，到期日继承
            # P1-1（2026-10-18 第七十五批）：改走**会员状态唯一写口**——受让方若是"已退会
            # （押金已退还）"的孩子，接权益后必须复位押金账户，否则永远缴不了押金。
            # （B4/P2-6：同一 import 已上移到模块顶层，转出方退会复用同一个写口）
            write_member_status(self.db, target, Child.MEMBER_FORMAL)
            target.member_start = date.today()
            target.member_expire = source.member_expire
            # 6) 解锁双方（P2-12：若还有其它在途申请则不解除——由 _unlock_both 统一判定）
            self._unlock_both(req)
            # 7) 留痕
            publish_audit(
                self.db,
                admin=admin,
                action="transfer.approve",
                target_type="transfer",
                target_id=str(req.id),
                detail={
                    "source": source.name,
                    "target": target.name,
                    "expire_inherited": str(source.member_expire),
                    "deposit_refund_id": deposit_refund_id,
                    "withdrawal_request_id": w_req.id,
                },
                reason=remark or "转让通过",
            )
        else:
            if not remark or not remark.strip():
                raise ValidationError("拒绝转让必须填写原因（家长可见）")
            req.assert_transition(TransferRequest.STATUS_REJECTED)
            req.status = TransferRequest.STATUS_REJECTED
            self._unlock_both(req)
        req.review_remark = remark or None
        req.reviewed_by = admin.id
        req.reviewed_at = datetime.now()
        # WM11：权益转让审核结果通知家长（转出/受让同一家长）
        NotificationService(self.db).send(
            parent_id=source.parent_id,
            scene=SCENE_OTHER_TRANSFER_RESULT,
            title="权益转让审核结果",
            content=(
                f"权益转让审核通过：{source.name} 的剩余会期已转给 {target.name}。"
                if approve
                else f"权益转让申请未通过：{remark}"
            ),
            category=Notification.CATEGORY_OTHER,
            ref_type="transfer",
            ref_id=str(req.id),
            openid=parent_openid(self.db, source.parent_id),
        )
        # WM13 L2 回写：审核终态 → 该单管理待办审计回写（幂等；含超时预警通知）
        from backend.common.admin_notification_models import AdminNotification
        from backend.common.admin_notifications import AdminNotifyService

        AdminNotifyService(self.db).mark_handled(
            ref_type=AdminNotification.REF_TRANSFER, ref_id=str(req.id), admin=admin
        )
        self.db.commit()
        return {"id": req.id, "status": req.status}


# Reservation 延迟导入（避免域循环）
from backend.domain.reading.models import Reservation  # noqa: E402
