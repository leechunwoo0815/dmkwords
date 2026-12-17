# backend/domain/admin/repository.py — admin 域数据访问
from datetime import datetime

from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.orm import Session

from backend.common.base_repo import BaseRepository
from backend.domain.admin.models import AdminUser, AuditLog, SystemConfig


class AdminUserRepository(BaseRepository[AdminUser]):
    def __init__(self, db: Session):
        super().__init__(db, AdminUser)

    def get_by_username(self, username: str) -> AdminUser | None:
        return self.get_by_field("username", username)


class SystemConfigRepository(BaseRepository[SystemConfig]):
    def __init__(self, db: Session):
        super().__init__(db, SystemConfig)

    def get_by_key(self, key: str) -> SystemConfig | None:
        return self.get_by_field("config_key", key)


class AuditLogRepository(BaseRepository[AuditLog]):
    def __init__(self, db: Session):
        super().__init__(db, AuditLog)

    def list_with_filters(
        self,
        page: int,
        page_size: int,
        actor_id: int | None = None,
        action: str | None = None,
        target_type: str | None = None,
        keyword: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        *,
        target_id: str | None = None,
        child_id: int | None = None,
    ) -> tuple[list[AuditLog], int]:
        """审计列表筛选（B-04，2026-12-04）：在原有 actor/action 之外补对象类型、关键词、时间范围。

        为什么必须补：审计页此前只能按「谁」和「动作」筛，回答不了"这张订单昨天下午到底被谁动过"
        （要么导全量 Excel 自己翻，要么逐页点）——而导出本身当时还没有留痕（B-15）。
        """
        from backend.common.sql_utils import escape_like

        q = self.db.query(AuditLog).filter(AuditLog.is_deleted == 0)
        if actor_id is not None:
            q = q.filter(AuditLog.actor_id == actor_id)
        if action:
            q = q.filter(AuditLog.action == action)
        if target_type:
            q = q.filter(AuditLog.target_type == target_type)
        # 批 274：孩子档案抽屉的"操作时间线"——按对象标识精确筛（原先只能关键词模糊）
        if target_id:
            q = q.filter(AuditLog.target_id == str(target_id))
        # 批 290A（P0-03）：按孩子聚合其关联对象（订单/借阅/预约/押金/退款/活动报名）审计
        if child_id is not None:
            from backend.domain.activity.models import ActivityEnrollment
            from backend.domain.billing.models import Deposit
            from backend.domain.circulation.models import BorrowRecord
            from backend.domain.identity.models import Order, RefundRequest
            from backend.domain.reading.models import Reservation

            cid = int(child_id)

            # audit_logs.target_id 是 utf8mb4_unicode_ci；CAST(int AS CHAR) 取连接排序规则
            # （utf8mb4_0900_ai_ci）直接比较会报 1267 collation mix，必须显式 collate 对齐。
            def _text_id(col):
                return cast(col, String).collate("utf8mb4_unicode_ci")

            order_nos = select(Order.order_no).where(Order.child_id == cid)
            order_ids = select(_text_id(Order.id)).where(Order.child_id == cid)
            borrow_ids = select(_text_id(BorrowRecord.id)).where(BorrowRecord.child_id == cid)
            res_ids = select(_text_id(Reservation.id)).where(Reservation.child_id == cid)
            dep_ids = select(_text_id(Deposit.id)).where(Deposit.child_id == cid)
            refund_ids = select(_text_id(RefundRequest.id)).where(RefundRequest.child_id == cid)
            enroll_ids = select(_text_id(ActivityEnrollment.id)).where(
                ActivityEnrollment.child_id == cid
            )
            q = q.filter(
                or_(
                    and_(AuditLog.target_type == "child", AuditLog.target_id == str(cid)),
                    and_(
                        AuditLog.target_type == "order",
                        or_(
                            AuditLog.target_id.in_(order_nos),
                            AuditLog.target_id.in_(order_ids),
                        ),
                    ),
                    and_(
                        AuditLog.target_type.in_(("borrow", "borrow_record")),
                        AuditLog.target_id.in_(borrow_ids),
                    ),
                    and_(AuditLog.target_type == "reservation", AuditLog.target_id.in_(res_ids)),
                    and_(
                        AuditLog.target_type == "deposit",
                        or_(AuditLog.target_id.in_(dep_ids), AuditLog.target_id == str(cid)),
                    ),
                    and_(
                        AuditLog.target_type == "refund_request",
                        AuditLog.target_id.in_(refund_ids),
                    ),
                    and_(AuditLog.target_type == "enrollment", AuditLog.target_id.in_(enroll_ids)),
                )
            )
        if keyword:
            # 操作人 / 对象标识 / 原因三处模糊；detail 是 JSON 文本，也一起搜（不含敏感值：审计里只存业务标识）
            like = f"%{escape_like(keyword)}%"
            q = q.filter(
                or_(
                    AuditLog.actor_name.like(like, escape="\\"),
                    AuditLog.target_id.like(like, escape="\\"),
                    AuditLog.reason.like(like, escape="\\"),
                )
            )
        if start is not None:
            q = q.filter(AuditLog.created_at >= start)
        if end is not None:
            q = q.filter(AuditLog.created_at <= end)
        total = q.count()
        items = (
            q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    def count_by_action(self, action: str) -> int:
        return (
            self.db.query(func.count(AuditLog.id))
            .filter(AuditLog.is_deleted == 0, AuditLog.action == action)
            .scalar()
            or 0
        )
