# backend/domain/activity/visitor_service.py — 访客活动报名（批 317）
"""99 元亲子体验活动（`enroll_rule=non_member_once`）的访客手机号登记与现场签到。

口径（甲方 2026-12-25 确认）：
- **只有 99 元亲子活动**开放访客报名；其他活动访客点报名仍引导到店会员服务页。
- 手机号来自微信 `<button open-type="getPhoneNumber">` 授权（`phone_code`），不手输、不信任前端传号。
- 手机号仅用于本次活动现场签到核验，不用于营销/不向第三方提供；活动结束 30 天后清理。
- 访客登记独立表 `activity_visitor_enrollments`（不改会员报名/订单/退款/入场券状态机），
  活跃态计入活动名额占用，后台可取消释放；签到由店员在管理端报名名单点击。
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from backend.common.exceptions import ConflictError, NotFoundError, ValidationError
from backend.common.sql_utils import add_with_unique_fallback
from backend.domain.activity.models import (
    Activity,
    ActivitySeries,
    ActivityVisitorEnrollment,
)
from backend.domain.activity.service import (
    CHECKIN_CLOSE_AFTER,
    CHECKIN_OPEN_BEFORE,
    DEFAULT_ACTIVITY_HOURS,
    activity_end_at,
)
from backend.domain.catalog.audit_events import publish_audit

_log = logging.getLogger(__name__)

#: 访客手机号保留期：活动结束后 30 天清理（隐私政策同口径）
VISITOR_PHONE_RETENTION_DAYS = 30
_PHONE_RE = re.compile(r"^1[3-9]\d{9}$")


def normalize_phone(raw: str | None) -> str:
    digits = re.sub(r"\D", "", str(raw or ""))
    if len(digits) == 13 and digits.startswith("86"):
        digits = digits[2:]
    return digits


def mask_phone(phone: str) -> str:
    if len(phone) >= 7:
        return f"{phone[:3]}****{phone[-4:]}"
    return "****"


def purge_expired_visitors(db: Session, now: datetime | None = None) -> int:
    """清理活动结束超过 30 天的访客手机号记录（仅用于签到核验，不留历史）。"""
    now = now or datetime.now()
    cutoff = now - timedelta(days=VISITOR_PHONE_RETENTION_DAYS)
    fallback_cutoff = cutoff - timedelta(hours=DEFAULT_ACTIVITY_HOURS)
    expired_ids = [
        row[0]
        for row in db.query(Activity.id)
        .filter(
            or_(
                Activity.end_at < cutoff,
                and_(Activity.end_at.is_(None), Activity.start_at < fallback_cutoff),
            )
        )
        .all()
    ]
    if not expired_ids:
        return 0
    # 分批避免超大 IN；单馆活动量小，直接按 id 列表清理
    deleted = 0
    for i in range(0, len(expired_ids), 200):
        chunk = expired_ids[i : i + 200]
        deleted += (
            db.query(ActivityVisitorEnrollment)
            .filter(ActivityVisitorEnrollment.activity_id.in_(chunk))
            .delete(synchronize_session=False)
        )
    if deleted:
        db.commit()
    return int(deleted or 0)


class ActivityVisitorService:
    def __init__(self, db: Session):
        self.db = db

    # ---------- 小程序访客端 ----------
    def public_signup(self, activity_id: int, phone_code: str) -> dict:
        """访客微信手机号授权登记（仅 99 元亲子体验活动、已发布未开始未满）。"""
        code = (phone_code or "").strip()
        if not code:
            raise ValidationError("请先授权微信手机号完成报名")
        purge_expired_visitors(self.db)
        a = (
            self.db.query(Activity)
            .filter(Activity.id == activity_id, Activity.is_deleted == 0)
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not a:
            raise NotFoundError("活动不存在")
        if a.enroll_rule != ActivitySeries.ENROLL_RULE_NON_MEMBER_ONCE:
            raise ValidationError("仅 99 元亲子体验活动支持访客报名，请到店办理会员服务")
        if a.status != Activity.STATUS_PUBLISHED:
            raise ValidationError("活动已取消或结束")
        now = datetime.now()
        if a.start_at <= now:
            raise ValidationError("活动已开始，无法报名")
        if a.enroll_deadline and now > a.enroll_deadline:
            raise ValidationError("报名已截止")

        from backend.integrations.wechat.auth import WeChatAuth

        try:
            raw_phone = asyncio.run(WeChatAuth.get_phone_number(code))
        except Exception:
            # 微信换号网络/解析异常不得冒成无说明 500：前端按 422 展示可重试/到店办理提示
            _log.exception("visitor enroll get_phone_number failed: activity_id=%s", activity_id)
            raise ValidationError("手机号授权获取失败，请重试或到店办理") from None
        phone = normalize_phone(raw_phone)
        if not phone:
            raise ValidationError("手机号授权未完成，请重试或到店办理")
        if not _PHONE_RE.match(phone):
            raise ValidationError("手机号格式不正确，请重试或到店办理")

        existing = (
            self.db.query(ActivityVisitorEnrollment)
            .filter(
                ActivityVisitorEnrollment.activity_id == activity_id,
                ActivityVisitorEnrollment.phone == phone,
                ActivityVisitorEnrollment.status.in_(ActivityVisitorEnrollment.ACTIVE_STATUSES),
                ActivityVisitorEnrollment.is_deleted == 0,
            )
            .first()
        )
        if existing:
            return {
                "id": existing.id,
                "activity_id": existing.activity_id,
                "status": existing.status,
                "phone_masked": mask_phone(existing.phone),
                "already": True,
            }

        from backend.domain.activity.service import ActivityService

        if ActivityService(self.db)._quota_used(activity_id) >= a.max_quota:
            raise ConflictError("名额已满（可到店咨询）")

        row = ActivityVisitorEnrollment(
            activity_id=activity_id,
            phone=phone,
            status=ActivityVisitorEnrollment.STATUS_REGISTERED,
        )
        inserted = add_with_unique_fallback(self.db, row)
        if not inserted:
            # 并发同手机号：回滚保存点后读取已存在行按幂等返回
            existing = (
                self.db.query(ActivityVisitorEnrollment)
                .filter(
                    ActivityVisitorEnrollment.activity_id == activity_id,
                    ActivityVisitorEnrollment.phone == phone,
                    ActivityVisitorEnrollment.status.in_(ActivityVisitorEnrollment.ACTIVE_STATUSES),
                    ActivityVisitorEnrollment.is_deleted == 0,
                )
                .first()
            )
            if not existing:
                raise ConflictError("报名登记冲突，请重试或到店办理") from None
            return {
                "id": existing.id,
                "activity_id": existing.activity_id,
                "status": existing.status,
                "phone_masked": mask_phone(existing.phone),
                "already": True,
            }
        self.db.commit()
        return {
            "id": row.id,
            "activity_id": row.activity_id,
            "status": row.status,
            "phone_masked": mask_phone(row.phone),
            "already": False,
        }

    # ---------- 管理端 ----------
    def list_for_admin(self, activity_id: int) -> list[dict]:
        purge_expired_visitors(self.db)
        a = (
            self.db.query(Activity.id)
            .filter(Activity.id == activity_id, Activity.is_deleted == 0)
            .first()
        )
        if not a:
            raise NotFoundError("活动不存在")
        rows = (
            self.db.query(ActivityVisitorEnrollment)
            .filter(
                ActivityVisitorEnrollment.activity_id == activity_id,
                ActivityVisitorEnrollment.is_deleted == 0,
            )
            .order_by(ActivityVisitorEnrollment.id.desc())
            .all()
        )
        return [
            {
                "id": r.id,
                "activity_id": r.activity_id,
                "phone": r.phone,
                "status": r.status,
                "checked_in_at": str(r.checked_in_at) if r.checked_in_at else None,
                "created_at": str(r.created_at),
            }
            for r in rows
        ]

    def _lock_visitor(self, activity_id: int, visitor_id: int) -> ActivityVisitorEnrollment:
        row = (
            self.db.query(ActivityVisitorEnrollment)
            .filter(
                ActivityVisitorEnrollment.id == visitor_id,
                ActivityVisitorEnrollment.activity_id == activity_id,
                ActivityVisitorEnrollment.is_deleted == 0,
            )
            .with_for_update()
            .populate_existing()
            .first()
        )
        if not row:
            raise NotFoundError("访客报名记录不存在")
        return row

    def signin(self, admin, activity_id: int, visitor_id: int) -> dict:
        """店员在报名名单点击签到（沿用签到窗：开始前 60 分钟～结束后 30 分钟）。"""
        row = self._lock_visitor(activity_id, visitor_id)
        if row.status == ActivityVisitorEnrollment.STATUS_CHECKED_IN:
            raise ConflictError("该访客已签到过")
        if row.status != ActivityVisitorEnrollment.STATUS_REGISTERED:
            raise ValidationError(f"报名状态为 {row.status}，不可签到")
        a = (
            self.db.query(Activity)
            .filter(Activity.id == activity_id, Activity.is_deleted == 0)
            .first()
        )
        if not a:
            raise NotFoundError("活动不存在")
        if a.status != Activity.STATUS_PUBLISHED:
            raise ValidationError("活动已取消或结束")
        now = datetime.now()
        window_start = a.start_at - CHECKIN_OPEN_BEFORE
        window_end = activity_end_at(a) + CHECKIN_CLOSE_AFTER
        if now < window_start:
            raise ValidationError("签到通道未开启（活动开始前 60 分钟开放）")
        if now > window_end:
            raise ValidationError("活动已结束，签到通道已关闭（结束后 30 分钟关闭）")
        row.assert_transition(ActivityVisitorEnrollment.STATUS_CHECKED_IN)
        row.status = ActivityVisitorEnrollment.STATUS_CHECKED_IN
        row.checked_in_at = now
        row.checked_in_by = admin.id
        publish_audit(
            self.db,
            admin=admin,
            action="activity.visitor_signin",
            target_type="activity_visitor_enrollment",
            target_id=str(row.id),
            detail={
                "activity": a.title,
                "phone_masked": mask_phone(row.phone),
            },
            reason="访客现场签到",
        )
        self.db.commit()
        return {
            "id": row.id,
            "activity_id": row.activity_id,
            "phone": row.phone,
            "status": row.status,
            "checked_in_at": str(row.checked_in_at),
            "activity_title": a.title,
        }

    def cancel(self, admin, activity_id: int, visitor_id: int) -> dict:
        """后台取消未签到的访客登记（释放名额）。"""
        row = self._lock_visitor(activity_id, visitor_id)
        if row.status == ActivityVisitorEnrollment.STATUS_CANCELLED:
            return {"id": row.id, "activity_id": row.activity_id, "status": row.status}
        if row.status == ActivityVisitorEnrollment.STATUS_CHECKED_IN:
            raise ConflictError("该访客已签到，不能取消登记")
        row.assert_transition(ActivityVisitorEnrollment.STATUS_CANCELLED)
        row.status = ActivityVisitorEnrollment.STATUS_CANCELLED
        row.cancel_reason = "后台取消访客登记"
        publish_audit(
            self.db,
            admin=admin,
            action="activity.visitor_cancel",
            target_type="activity_visitor_enrollment",
            target_id=str(row.id),
            detail={"activity_id": row.activity_id, "phone_masked": mask_phone(row.phone)},
            reason="取消访客登记",
        )
        self.db.commit()
        return {"id": row.id, "activity_id": row.activity_id, "status": row.status}

    @staticmethod
    def visitor_count(db: Session, activity_id: int) -> int:
        """任意访客记录数（含已取消/已签到；删除活动保护用，与会员报名『有记录即拦』同口径）。"""
        return int(
            db.query(func.count(ActivityVisitorEnrollment.id))
            .filter(ActivityVisitorEnrollment.activity_id == activity_id)
            .scalar()
            or 0
        )
