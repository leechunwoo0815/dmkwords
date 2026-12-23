# backend/domain/activity/service.py — 活动发布/报名/签到/退款矩阵
"""红线对齐（V1.1 §9）：
- 待支付先占名额（防超卖：活动行锁 + 活跃报名计数）
- 已签到不退；未开始未签到全额退；开始前 2h 关线上；已开始线下协商
- 门店取消 → 已付未签到批量转退款待审，逐单超管审核
事务纪律：Service 统一 commit；留痕走审计事件。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.common.file_utils import activity_cover_url
from backend.common.notification_models import Notification
from backend.common.notifications import (
    SCENE_ACTIVITY_ENROLL,
    SCENE_ACTIVITY_REMIND,
    NotificationService,
)
from backend.common.sql_utils import add_with_unique_fallback, escape_like
from backend.domain.activity import detail_blocks
from backend.domain.activity import series_eligibility as once_guard
from backend.domain.activity.cancel_flow import ActivityCancelMixin
from backend.domain.catalog.audit_events import publish_audit
from backend.domain.identity.demo_mask import is_demo_session
from backend.domain.identity.models import Child, Order, Parent

from .models import Activity, ActivityEnrollment
from .repository import ActivityEnrollmentRepository, ActivityRepository


def _ticket_code(activity_id: int, child_id: int) -> str:
    return f"TK{activity_id:05d}{child_id:05d}{uuid.uuid4().hex[:4].upper()}"


#: 「已结束」判定小时数（2026-09-20 C 批抽成常量）：活动开始超过该时长即视为往期。
#: 用于家长端「近期活动」与列表 `is_past` 展示；**activity_auto_finish 不再用它**——
#: 收口以签到窗结束（`end+30min`）为准，否则活动结束后还要多挂近一天（2026-11-03 报障）。
PAST_AFTER_HOURS = 24

#: 产品口径（docs/23 §二，2026-10-27 拍板）：签到窗 = 开始前 60 分钟 ~ 结束后 30 分钟。
#: 历史活动 `end_at` 为空时按"开始 + 3 小时"兜底（与创建接口未传 end_at 的默认同源）。
CHECKIN_OPEN_BEFORE = timedelta(minutes=60)
CHECKIN_CLOSE_AFTER = timedelta(minutes=30)
DEFAULT_ACTIVITY_HOURS = 3


def activity_end_at(a: Activity) -> datetime:
    """活动结束时间（历史行兜底 start+3h；签到窗与展示同源）。"""
    return a.end_at or (a.start_at + timedelta(hours=DEFAULT_ACTIVITY_HOURS))


class ActivityService(ActivityCancelMixin):
    #: 管理端活动列表硬上限（P2-44：上限与"是否已达上限"经响应头如实告知，见 `common/list_meta.py`）
    ADMIN_LIST_LIMIT = 200
    #: 家长端"近期活动"列表硬上限（同上）
    UPCOMING_LIMIT = 50

    def __init__(self, db: Session):
        self.db = db

    # ---------- 查询 ----------
    def list_admin(
        self,
        status: str | None = None,
        keyword: str | None = None,
        activity_type: str | None = None,
        series_id: str | None = None,
    ) -> list[dict]:
        """T3（20260907）：列表三件套——keyword 标题模糊 + activity_type + status
        （B7 预约搜索先例同款；组合查询互为 AND）。批 308：可按常驻规则筛选场次。"""
        q = self.db.query(Activity).filter(Activity.is_deleted == 0)
        if status:
            q = q.filter(Activity.status == status)
        if keyword:
            q = q.filter(Activity.title.like(f"%{escape_like(keyword)}%", escape="\\"))
        if activity_type:
            q = q.filter(Activity.activity_type == activity_type)
        if series_id:
            q = q.filter(Activity.series_id == int(series_id))
        rows = q.order_by(Activity.start_at.desc()).limit(self.ADMIN_LIST_LIMIT).all()
        quotas = self._quota_used_map([a.id for a in rows])
        return [
            self._activity_view(a, with_quota=True, quota_used=quotas.get(a.id, 0)) for a in rows
        ]

    def list_upcoming(self, child: Child | None = None) -> list[dict]:
        rows = (
            self.db.query(Activity)
            .filter(
                Activity.is_deleted == 0,
                Activity.status == Activity.STATUS_PUBLISHED,
                # R11-c/G6：与往期共用 PAST_AFTER_HOURS——原先近期 2h、往期 24h，
                # 活动开始后 2–24h 两个 tab 都不显示（家长看不到进行中的活动）。
                Activity.start_at >= datetime.now() - timedelta(hours=PAST_AFTER_HOURS),
            )
            .order_by(Activity.start_at)
            .limit(self.UPCOMING_LIMIT)
            .all()
        )
        # R-313 活动列表行：退会不可见"会员专属"（C20）
        if child is not None and child.member_status == Child.MEMBER_WITHDRAWN:
            rows = [a for a in rows if not a.member_only]
        out = []
        # 批 303（MINI-02 / S600）：演示会话不返回真实家庭的活跃报名（含 ticket_code/child_id）；
        # 活动本身仍是浏览类数据，保留列表正常展示。
        demo = is_demo_session(self.db)
        my_map = {} if demo or not child else self._my_enrollment_map(child.id)
        once_status = (
            None if (demo or child is None) else once_guard.non_member_once_status(self.db, child)
        )
        quotas = self._quota_used_map([a.id for a in rows])
        for a in rows:
            v = self._activity_view(a, with_quota=True, quota_used=quotas.get(a.id, 0))
            v["my_enrollment"] = None if demo else my_map.get(a.id)
            if once_status is not None and a.enroll_rule == once_guard.NON_MEMBER_ONCE:
                v["enroll_block_reason"] = once_guard.block_reason(once_status, a.id)
            out.append(v)
        return out

    def detail(self, activity_id: int, child: Child | None = None) -> dict:
        a = self._get(activity_id)
        v = self._activity_view(a, with_quota=True)
        # 批 287：活动是否已开始（仅详情响应下发；is_past 口径是"开始已过 24 小时"——
        # 当天已开始的活动仍会被前端渲染成可报名，点下去必被 enroll 的 start_at <= now 守卫拒绝）。
        # 只加在详情路由的返回值上，不动 `_activity_view`（管理端列表 response_model 禁止额外字段）。
        v["started"] = a.start_at <= datetime.now()
        if child:
            # 批 303（MINI-02 / S600）：演示会话不查询/回填真实报名（含 ticket_code）——置空与"未报名"同形
            v["my_enrollment"] = (
                None if is_demo_session(self.db) else self._my_enrollment_map(child.id).get(a.id)
            )
            if a.enroll_rule == once_guard.NON_MEMBER_ONCE:
                v["enroll_block_reason"] = once_guard.block_reason(
                    once_guard.non_member_once_status(self.db, child), a.id
                )
        return v

    def _my_enrollment_map(self, child_id: int) -> dict:
        # S4（#5）：仅活跃态（ACTIVE_STATUSES）入 map——refunded/cancelled 终态
        # 记录不占报名入口位（前端 wx:if={{!my_enrollment}} 才显示"立即报名"）；
        # 历史全量在"我的活动"列表仍可见（my_enrollments 不动）；
        # enroll 判定本就正确（refunded 不在 ACTIVE_STATUSES=允许重报）
        rows = ActivityEnrollmentRepository(self.db).list_active_by_child(child_id)
        return {r.activity_id: self._enrollment_view(r) for r in rows}

    def _get(self, activity_id: int) -> Activity:
        a = ActivityRepository(self.db).get_active(activity_id)
        if not a:
            raise NotFoundError("活动不存在")
        return a

    def _quota_used(self, activity_id: int) -> int:
        return (
            self.db.query(func.count(ActivityEnrollment.id))
            .filter(
                ActivityEnrollment.activity_id == activity_id,
                ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                ActivityEnrollment.is_deleted == 0,
            )
            .scalar()
        )

    def _quota_used_map(self, activity_ids: list[int]) -> dict[int, int]:
        """一次 GROUP BY 取**全部**活动的占名额数（P2-39：列表原先每行一次 COUNT = N+1）。

        管理端 200 行原先 201 条 SQL、小程序 50 行 51 条；大屏轮询/翻页每次都付一遍。
        判据与 `_quota_used` 同源（活跃态 + 未软删），两处必须一致——`_quota_used` 仍留给
        单行路径（`detail`），批量路径一律走这里。
        """
        if not activity_ids:
            return {}
        rows = (
            self.db.query(ActivityEnrollment.activity_id, func.count(ActivityEnrollment.id))
            .filter(
                ActivityEnrollment.activity_id.in_(activity_ids),
                ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                ActivityEnrollment.is_deleted == 0,
            )
            .group_by(ActivityEnrollment.activity_id)
            .all()
        )
        return dict(rows)

    def _activity_view(
        self, a: Activity, with_quota: bool = False, quota_used: int | None = None
    ) -> dict:
        v = {
            "id": a.id,
            "title": a.title,
            "activity_type": a.activity_type,
            "start_at": str(a.start_at),
            "end_at": str(a.end_at) if a.end_at else None,
            "location": a.location,
            "fee": str(a.fee),
            "fee_display": "免费" if not a.fee else f"{a.fee} 元",
            "member_only": bool(a.member_only),
            "enroll_deadline": str(a.enroll_deadline) if a.enroll_deadline else None,
            "status": a.status,
            "description": a.description,
            # T45：封面 URL（管理端 cover-media token 双通道；miniapp 公开端点）
            "cover_url": activity_cover_url(a.id, a.cover_path),
            # 图文详情块（2026-09-20 客户需求）：图片块出带 token 的 URL，段落块原样
            "detail_blocks": detail_blocks.blocks_view(a),
            # 往期标记（2026-09-20 C 批）：前端据此切"回顾形态"（不展示报名入口）
            "is_past": a.start_at < datetime.now() - timedelta(hours=PAST_AFTER_HOURS),
            # 常驻活动标记（批 308）：普通活动全为 None
            "series_id": a.series_id,
            "series_weekly_text": a.series_weekly_text,
            "enroll_rule": a.enroll_rule,
        }
        if with_quota:
            # P2-39：批量路径传 `quota_used`（一次 GROUP BY），单行路径（detail）不传 → 走单查
            used = self._quota_used(a.id) if quota_used is None else quota_used
            v["quota_used"] = used
            v["quota_left"] = max(0, a.max_quota - used)
            v["max_quota"] = a.max_quota
            v["full"] = used >= a.max_quota
        return v

    def _enrollment_view(self, r: ActivityEnrollment) -> dict:
        return {
            "id": r.id,
            "activity_id": r.activity_id,
            "child_id": r.child_id,
            "status": r.status,
            "ticket_code": r.ticket_code,
            "checked_in_at": str(r.checked_in_at) if r.checked_in_at else None,
            "created_at": str(r.created_at),
        }

    # ---------- 管理端 ----------
    def create(self, admin, req) -> Activity:
        if req.activity_type not in Activity.TYPE_OPTIONS:
            raise ValidationError("活动类型不正确")
        if req.start_at <= datetime.now():
            raise ValidationError("开始时间必须在未来")
        if req.max_quota <= 0:
            raise ValidationError("名额必须大于 0")
        if req.fee < 0:
            raise ValidationError("费用不能为负（免费填 0）")
        if req.enroll_deadline and req.enroll_deadline > req.start_at:
            raise ValidationError("报名截止不能晚于活动开始")
        end_at = req.end_at or (req.start_at + timedelta(hours=DEFAULT_ACTIVITY_HOURS))
        if end_at <= req.start_at:
            raise ValidationError("结束时间必须晚于开始时间")
        a = Activity(
            title=req.title.strip(),
            activity_type=req.activity_type,
            start_at=req.start_at,
            end_at=end_at,
            location=(req.location or "").strip(),
            max_quota=req.max_quota,
            fee=req.fee,
            description=req.description,
            member_only=1 if req.member_only else 0,
            enroll_deadline=req.enroll_deadline,
            status=Activity.STATUS_PUBLISHED,
        )
        self.db.add(a)
        self.db.flush()
        publish_audit(
            self.db,
            admin=admin,
            action="activity.create",
            target_type="activity",
            target_id=str(a.id),
            detail={"title": a.title, "quota": a.max_quota, "fee": str(a.fee)},
            reason="活动发布",
        )
        self.db.commit()
        return a

    def list_enrollments(self, activity_id: int) -> list[dict]:
        self._get(activity_id)
        rows = (
            self.db.query(ActivityEnrollment, Child)
            .join(Child, ActivityEnrollment.child_id == Child.id)
            .filter(
                ActivityEnrollment.activity_id == activity_id, ActivityEnrollment.is_deleted == 0
            )
            .order_by(ActivityEnrollment.id.desc())
            .all()
        )
        out = []
        for e, child in rows:
            v = self._enrollment_view(e)
            v["child_name"] = child.name
            out.append(v)
        return out

    def signin(self, admin, ticket_code: str) -> dict:
        """扫码/手输入场券签到（记录时间 + 操作人）。E-2/T17：锁定读防并发双扫。"""
        code = (ticket_code or "").strip().upper()
        e = (
            self.db.query(ActivityEnrollment)
            .filter(ActivityEnrollment.ticket_code == code, ActivityEnrollment.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not e:
            raise NotFoundError("入场券不存在（请核对券码）")
        if e.status == ActivityEnrollment.STATUS_CHECKED_IN:
            raise ConflictError("该券已签到过")
        if e.status != ActivityEnrollment.STATUS_ENROLLED:
            raise ValidationError(f"报名状态为 {e.status}，不可签到（未完成收款或已退款）")
        a = self._get(e.activity_id)
        if a.status != Activity.STATUS_PUBLISHED:
            raise ValidationError("活动已取消或结束")
        # 产品口径（docs/23 §二）：签到窗 = 开始前 60 分钟 ~ 结束后 30 分钟。
        # 放在报名状态/活动状态检查之后——已签到/未收款/已取消仍先报各自原因。
        now = datetime.now()
        window_start = a.start_at - CHECKIN_OPEN_BEFORE
        window_end = activity_end_at(a) + CHECKIN_CLOSE_AFTER
        if now < window_start:
            raise ValidationError("签到通道未开启（活动开始前 60 分钟开放）")
        if now > window_end:
            raise ValidationError("活动已结束，签到通道已关闭（结束后 30 分钟关闭）")
        child = self.db.query(Child).filter(Child.id == e.child_id).first()
        e.assert_transition(ActivityEnrollment.STATUS_CHECKED_IN)
        e.status = ActivityEnrollment.STATUS_CHECKED_IN
        e.checked_in_at = now
        e.checked_in_by = admin.id
        publish_audit(
            self.db,
            admin=admin,
            action="activity.signin",
            target_type="enrollment",
            target_id=str(e.id),
            detail={"ticket": code, "child_id": e.child_id, "activity": a.title},
            reason="活动签到",
        )
        self.db.commit()
        return {
            "enrollment_id": e.id,
            "child_id": e.child_id,
            # 门店连扫：回执要能当场确认"签的是谁、哪场活动"（PRD §9.2.1）
            "child_name": child.name if child else None,
            "activity_title": a.title,
            "ticket_code": code,
            "checked_in_at": str(e.checked_in_at),
        }

    # ---------- 退款审核（超管） ----------
    def list_refund_pending(self) -> list[dict]:
        rows = (
            self.db.query(ActivityEnrollment, Activity, Child)
            .join(Activity, ActivityEnrollment.activity_id == Activity.id)
            .join(Child, ActivityEnrollment.child_id == Child.id)
            .filter(
                ActivityEnrollment.status == ActivityEnrollment.STATUS_REFUND_PENDING,
                ActivityEnrollment.is_deleted == 0,
            )
            .order_by(ActivityEnrollment.id.desc())
            .all()
        )
        out = []
        for e, a, child in rows:
            order = (
                self.db.query(Order).filter(Order.id == e.order_id).first() if e.order_id else None
            )
            out.append(
                {
                    "enrollment_id": e.id,
                    "activity_id": a.id,
                    "activity_title": a.title,
                    "child_id": child.id,
                    "child_name": child.name,
                    "order_id": e.order_id,
                    "amount": str(order.amount) if order else "0",
                    "reason": e.cancel_reason or "",
                    "created_at": str(e.created_at),
                }
            )
        return out

    def review_refund(self, admin, enrollment_id: int, approve: bool, remark: str) -> dict:
        """超管逐单审核（B-9/T16 方案 A）：委托 RefundService.review 走统一七态台账。
        行为变更：approve ≠ 钱已退——rr→approved、e 保持 refund_pending，
        退款 execute 成功后联动翻 refunded（与订单退款语义对齐）；
        reject：rr→rejected + e 恢复 enrolled。"""
        from backend.domain.identity.models import RefundRequest
        from backend.domain.identity.wm10_service import RefundService

        e = (
            self.db.query(ActivityEnrollment)
            .filter(ActivityEnrollment.id == enrollment_id, ActivityEnrollment.is_deleted == 0)
            .with_for_update()
            .populate_existing()  # E-3：锁定读，并发双审串行化
            .first()
        )
        if not e or e.status != ActivityEnrollment.STATUS_REFUND_PENDING:
            raise ValidationError("退款申请不存在或状态不可审")
        rr = (
            self.db.query(RefundRequest)
            .filter(
                RefundRequest.order_id == e.order_id,
                RefundRequest.status == RefundRequest.STATUS_PENDING,
                RefundRequest.is_deleted == 0,
            )
            .first()
        )
        if not rr:
            raise ValidationError("未找到关联的统一退款申请（台账断链，请检查数据）")
        RefundService(self.db).review(admin, rr.id, approve, remark)
        if not approve:
            e.assert_transition(ActivityEnrollment.STATUS_ENROLLED)
            e.status = ActivityEnrollment.STATUS_ENROLLED
            e.cancel_reason = None
        publish_audit(
            self.db,
            admin=admin,
            action="activity.refund_review",
            target_type="enrollment",
            target_id=str(e.id),
            detail={"approve": approve, "remark": remark, "refund_request_id": rr.id},
            reason=remark or ("退款通过，待执行" if approve else "退款拒绝"),
        )
        self.db.commit()
        # WM13 L2 回写（批次五 #7）：该活动退款全部终态 → 汇总通知审计回写（A3 判定）。
        # T16 后 approve 不减 refund_pending（等 execute 联动）；reject 恢复 enrolled 即减
        from backend.common.admin_notification_models import AdminNotification
        from backend.common.admin_notifications import AdminNotifyService

        remaining = (
            self.db.query(func.count(ActivityEnrollment.id))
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
                ref_type=AdminNotification.REF_ACTIVITY, ref_id=str(e.activity_id), admin=admin
            )
            self.db.commit()
        return {"enrollment_id": e.id, "status": e.status}

    # ---------- 报名（小程序） ----------
    def notify_enroll_manual(self, child: Child, a: Activity, e: ActivityEnrollment, fee) -> None:
        """报名/造单的「活动报名待确认」通知（**跨域公开入口**：第九轮 B3——identity 侧原先
        直调私有方法，域边界形同虚设）。"""
        """T6/R7：发【活动报名待确认】管理待办（双链复用：家长报名+管理端造单）。

        独立 ref_type=activity_enrollment（ref_id=enrollment_id）——防与
        activity_batch_refund 的 ref_id=activity_id 语义在 resolver 混流；
        dedup_key=enrollment_id 幂等；免费报名不发（无需运营动作）。
        """
        from backend.common.admin_notifications import AdminNotifyService

        parent_name = (
            self.db.query(Parent.name).filter(Parent.id == child.parent_id).scalar()
            or f"#{child.parent_id}"
        )
        AdminNotifyService(self.db).send(
            scene="admin.activity_enroll_manual",
            title="【活动报名待确认】",
            content=f"{parent_name} 为 {child.name} 报名《{a.title}》，费用 ￥{fee}，"
            "待到店收款确认。",
            ref_type="activity_enrollment",
            ref_id=e.id,
            applicant_name=parent_name,
            amount=fee,
            dedup_key=str(e.id),
        )

    def enroll(self, child: Child, activity_id: int) -> dict:
        # 锁活动行：并发扣减防超卖
        a = (
            self.db.query(Activity)
            .filter(Activity.id == activity_id, Activity.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not a:
            raise NotFoundError("活动不存在")
        if a.status != Activity.STATUS_PUBLISHED:
            raise ValidationError("活动已取消或结束")
        now = datetime.now()
        if a.start_at <= now:
            raise ValidationError("活动已开始，无法报名")
        if a.enroll_deadline and now > a.enroll_deadline:
            raise ValidationError("报名已截止")
        if a.member_only and not child.is_active_member:
            raise ValidationError("该活动仅限会员报名")
        # E-8/T17：转让/退会冻结期不可报名（对齐借书/预约/测验先例）
        if child.operation_locked:
            raise ValidationError("孩子正在转让/退会审核流程中，报名已冻结")
        # 批 308：99 元亲子体验课资格（仅非会员 + 每孩子限一次 + 跨场次活跃报名互斥）
        once_guard.assert_non_member_once_allowed(self.db, child, a)
        # 同活动同孩子唯一（活跃态）
        dup = (
            self.db.query(func.count(ActivityEnrollment.id))
            .filter(
                ActivityEnrollment.activity_id == activity_id,
                ActivityEnrollment.child_id == child.id,
                ActivityEnrollment.status.in_(ActivityEnrollment.ACTIVE_STATUSES),
                ActivityEnrollment.is_deleted == 0,
            )
            .scalar()
        )
        if dup:
            raise ConflictError("该孩子已报名此活动（不能重复报名）")
        used = self._quota_used(activity_id)
        if used >= a.max_quota:
            raise ConflictError("名额已满（可到店咨询）")

        fee = a.fee
        order = None
        if fee is not None and fee > 0:
            # 收费活动：先建订单（待人工收款确认）占名额
            from backend.domain.identity.service import OrderService

            # 第九轮 B3（跨域边界）：走 identity 的**公开入口**——原先直调其私有方法
            # `_create_activity_order`（域边界形同虚设，改个签名就能悄悄弄坏调用方）。
            order = OrderService(self.db).create_activity_order(child, a, fee)
            status = ActivityEnrollment.STATUS_PENDING_PAYMENT
        else:
            status = ActivityEnrollment.STATUS_ENROLLED
        e = ActivityEnrollment(
            activity_id=activity_id,
            child_id=child.id,
            order_id=order.id if order else None,
            ticket_code=_ticket_code(activity_id, child.id),
            status=status,
        )
        # P2-9（2026-10-20）：库级条件唯一约束（`uq_enroll_active_child` 生成列）兜底——
        # 上面 dup 检查已在活动行锁内，这里是纵深防御：并发漏进来时给同一句 409，
        # 而不是把 IntegrityError 冒成 500。
        if not add_with_unique_fallback(self.db, e):
            raise ConflictError("该孩子已报名此活动（不能重复报名）")
        self.db.flush()
        # T6/R7（插修 13/14）：付费报名（待人工收款确认）→ 管理待办【活动报名待确认】
        # （R7 抽方法双链复用：家长端报名+管理端造单同发；免费不发，无需运营动作）
        if order is not None:
            self.notify_enroll_manual(child, a, e, fee)
        # WM11：报名成功通知家长
        # 第八轮审查 P2-10：openid 原先漏传 → 微信通道恒 skipped；跨域取用延迟 import
        from backend.domain.identity.wm_notify import parent_openid

        NotificationService(self.db).send(
            parent_id=child.parent_id,
            scene=SCENE_ACTIVITY_ENROLL,
            title="报名成功",
            content=f"《{a.title}》报名成功，开始时间 {a.start_at:%Y-%m-%d %H:%M}。",
            category=Notification.CATEGORY_ACTIVITY,
            child_id=child.id,
            ref_type="activity",
            ref_id=str(activity_id),
            dedup_key=str(e.id),
            openid=parent_openid(self.db, child.parent_id),
        )
        self.db.commit()
        return {"enrollment": self._enrollment_view(e), "order_id": order.id if order else None}

    def on_activity_order_paid(self, order: Order) -> ActivityEnrollment:
        """收款确认 → 报名转正（identity confirm_payment 联动，同一事务）。"""
        e = (
            self.db.query(ActivityEnrollment)
            .filter(ActivityEnrollment.order_id == order.id, ActivityEnrollment.is_deleted == 0)
            .first()
        )
        if not e:
            raise NotFoundError("该订单没有关联的活动报名")
        if e.status == ActivityEnrollment.STATUS_PENDING_PAYMENT:
            e.assert_transition(ActivityEnrollment.STATUS_ENROLLED)
            e.status = ActivityEnrollment.STATUS_ENROLLED
        return e

    def cancel_enrollment_by_order(self, order: Order) -> None:
        """订单超时取消 → 活动报名取消释放名额（WM11 僵尸单清理联动）。"""
        e = (
            self.db.query(ActivityEnrollment)
            .filter(ActivityEnrollment.order_id == order.id, ActivityEnrollment.is_deleted == 0)
            .first()
        )
        if e and e.status == ActivityEnrollment.STATUS_PENDING_PAYMENT:
            e.assert_transition(ActivityEnrollment.STATUS_CANCELLED)
            e.status = ActivityEnrollment.STATUS_CANCELLED
            e.cancel_reason = "订单超时未支付，自动取消"

    def activity_remind(self) -> int:
        """活动开始前 3/2/1/当天 提醒已报名家长（PRD §9.4；每节点一次）。

        P2-41（2026-10-20 第八轮）：**同族扫描命中**——与借阅到期提醒/会员到期提醒同款
        N+1（每个报名各查 `Child`/`Parent` + 一次通知存在性 SELECT）且整批一个事务。
        现在按节点一次 `IN` 取全部报名、孩子、家长 + 一次已发键预取，每 `BATCH_COMMIT_CHUNK`
        条提交一次。
        """
        from backend.common.batch import commit_every, fetch_by_ids
        from backend.common.config_service import ConfigService

        remind_days = [
            int(x)
            for x in ConfigService(self.db).get_value("activity_remind_days", "3,2,1,0").split(",")
            if x.strip() != ""
        ]
        if not remind_days:
            return 0
        now = datetime.now()
        sent = 0
        done = 0
        for days in sorted(set(remind_days)):
            target_day = (now + timedelta(days=days)).date()
            start = datetime.combine(target_day, datetime.min.time())
            acts = (
                self.db.query(Activity)
                .filter(
                    Activity.is_deleted == 0,
                    Activity.status == Activity.STATUS_PUBLISHED,
                    Activity.start_at >= start,
                    Activity.start_at < start + timedelta(days=1),
                )
                .all()
            )
            if not acts:
                continue
            act_ids = [a.id for a in acts]
            # 一次取全部报名（原先"每场活动一次"），再按活动分组
            all_enrolls = (
                self.db.query(ActivityEnrollment)
                .filter(
                    ActivityEnrollment.activity_id.in_(act_ids),
                    ActivityEnrollment.status == ActivityEnrollment.STATUS_ENROLLED,
                    ActivityEnrollment.is_deleted == 0,
                )
                .all()
            )
            kids = {
                c.id: c for c in fetch_by_ids(self.db, Child, [e.child_id for e in all_enrolls])
            }
            parents = {
                p.id: p for p in fetch_by_ids(self.db, Parent, [c.parent_id for c in kids.values()])
            }
            already = NotificationService.existing_keys(
                self.db,
                scene=SCENE_ACTIVITY_REMIND,
                ref_type="activity",
                ref_ids=act_ids,
            )
            by_act: dict[int, list] = {}
            for e in all_enrolls:
                by_act.setdefault(e.activity_id, []).append(e)
            for a in acts:
                for e in by_act.get(a.id, []):
                    done += 1
                    c = kids.get(e.child_id)
                    if not c:
                        continue
                    # 批 285：幂等键必须带**活动开始时刻**。原先只有节点天数，活动改期后
                    # 仍落在同一节点窗口时会被旧通知静默吞掉（家长收不到新时间）。
                    dedup_key = f"{days}:{a.start_at:%Y%m%d%H%M}"
                    if (str(a.id), dedup_key, c.parent_id) in already:
                        continue  # 该活动该节点（同一开始时刻）已提醒过这个家长
                    parent = parents.get(c.parent_id)
                    label = "今天" if days == 0 else f"{days} 天后"
                    if NotificationService(self.db).send(
                        parent_id=c.parent_id,
                        scene=SCENE_ACTIVITY_REMIND,
                        title="活动提醒",
                        content=(
                            f"《{a.title}》将于{label}（{a.start_at:%Y-%m-%d %H:%M}）开始，"
                            f"地点：{a.location}，请提前到场。"
                        ),
                        category=Notification.CATEGORY_ACTIVITY,
                        child_id=c.id,
                        ref_type="activity",
                        ref_id=str(a.id),
                        dedup_key=dedup_key,
                        openid=parent.wechat_openid if parent else None,
                    ):
                        sent += 1
                    commit_every(self.db, done)
        if sent:
            self.db.commit()
        return sent

    def activity_auto_finish(self) -> int:
        """活动结束（签到窗关闭）后自动收口：finished + 通知报名家长。

        2026-11-03 修复：旧实现要求「无任何活跃报名」才结束——只要有人报名
        （enrolled/checked_in），活动就永远停在 published。新口径（时间、资金在途守卫、
        通知去重）见 `finish_flow.auto_finish_activities`；本方法只做委托
        （service 已触发 800 行 god-file 上限，按 `refund_rules.py` 先例拆分）。
        """
        from backend.domain.activity.finish_flow import auto_finish_activities

        return auto_finish_activities(self.db)

    def my_enrollments(self, child: Child) -> list[dict]:
        rows = (
            self.db.query(ActivityEnrollment, Activity)
            .join(Activity, ActivityEnrollment.activity_id == Activity.id)
            .filter(ActivityEnrollment.child_id == child.id, ActivityEnrollment.is_deleted == 0)
            .order_by(ActivityEnrollment.id.desc())
            .all()
        )
        out = []
        for e, a in rows:
            v = self._enrollment_view(e)
            v["activity_title"] = a.title
            v["activity_start_at"] = str(a.start_at)
            v["activity_status"] = a.status
            # 批 293（P2-11）：与 `_activity_view.is_past` 同口径——前端「我的报名」据此
            # 对已过活动隐藏「出示签到码」（活动详情页已按 is_past 隐藏，列表原先无字段可用）。
            v["activity_is_past"] = a.start_at < datetime.now() - timedelta(hours=PAST_AFTER_HOURS)
            out.append(v)
        return out

    def cancel(self, child: Child, enrollment_id: int) -> dict:
        """免费活动报名取消（开始前）。付费活动必须走退款矩阵（B-6/T14 守卫）。"""
        e = self._my_enrollment(child, enrollment_id)
        if e.status != ActivityEnrollment.STATUS_ENROLLED:
            raise ValidationError(f"状态 {e.status} 不可取消")
        a = self._get(e.activity_id)
        if (a.fee or 0) > 0 or e.order_id:
            raise ValidationError("付费活动请走退款流程（报名费原路退回）")
        if a.start_at <= datetime.now():
            raise ValidationError("活动已开始，不能取消（请联系馆员）")
        e.assert_transition(ActivityEnrollment.STATUS_CANCELLED)
        e.status = ActivityEnrollment.STATUS_CANCELLED
        e.cancel_reason = "家长取消"
        self.db.commit()
        return {"enrollment_id": e.id, "status": e.status}

    def apply_refund(self, child: Child, enrollment_id: int) -> dict:
        """退款矩阵（V1.1 §9.3）：已签到不退；未开始未签到全额；前 2h 关线上；已开始线下。
        B-9/T16：委托统一七态退款台账（RefundService.apply），金额 R-309 同源。"""
        e = self._my_enrollment(child, enrollment_id)
        if e.status == ActivityEnrollment.STATUS_CHECKED_IN:
            raise ValidationError("已签到，不能退款（人都来了，成本已发生）")
        if e.status != ActivityEnrollment.STATUS_ENROLLED:
            raise ValidationError(f"状态 {e.status} 不可申请退款")
        a = self._get(e.activity_id)
        if (a.fee or 0) <= 0 or not e.order_id:
            # 与 T14 对称：cancel 仅免费、refund 仅付费
            raise ValidationError("免费活动无需退款，请取消报名")
        now = datetime.now()
        if a.start_at <= now:
            raise ValidationError("活动已开始，请线下与馆员协商处理")
        # 域H M-6+M-1（T29 处置）：activity_refund_cutoff_hours 死配置接线（原硬编码 2h）。
        # P2-4（2026-10-17 第六十九批·大审查）：判据本体收进 refund_rules（退款口径唯一来源）
        # ——通用订单退款入口（家长「我的订单」）也要过同一道闸，两处各写一份必然漂移。
        from backend.domain.identity import refund_rules

        cutoff_block = refund_rules.activity_cutoff_block(self.db, a.start_at)
        if cutoff_block:
            raise ValidationError(cutoff_block)
        e.assert_transition(ActivityEnrollment.STATUS_REFUND_PENDING)
        e.status = ActivityEnrollment.STATUS_REFUND_PENDING
        e.cancel_reason = "家长申请退款（活动未开始）"
        # 统一台账：RefundRequest(pending) + order.refund_status=pending + 管理待办通知
        from backend.domain.identity.wm10_service import RefundService

        RefundService(self.db).apply(child, e.order_id, f"活动《{a.title}》报名退款")
        self.db.commit()
        return {"enrollment_id": e.id, "status": e.status, "amount_hint": "全额待审核"}

    def _my_enrollment(self, child: Child, enrollment_id: int) -> ActivityEnrollment:
        """家长侧单条报名读（**锁定读**）。

        P2-9（2026-10-20）：原先不加锁——`cancel` 与 `apply_refund` 都"先读状态再改"，
        并发下后写覆盖前写（典型：家长申请退款的同时馆员扫券签到 → 已签到者仍能拿到全额退款；
        或重复提交退款申请）。调用方只有 `cancel` / `apply_refund` 两处，都是写路径。
        锁序：本表行锁 → `orders` 行锁（`RefundService._paid_order`），与整场取消链一致。
        """
        e = (
            self.db.query(ActivityEnrollment)
            .filter(
                ActivityEnrollment.id == enrollment_id,
                ActivityEnrollment.child_id == child.id,
                ActivityEnrollment.is_deleted == 0,
            )
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not e:
            raise NotFoundError("报名不存在")
        return e
