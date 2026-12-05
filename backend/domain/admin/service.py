# backend/domain/admin/service.py — 认证 / 配置中心 / 审计
"""admin 域服务层。

事务纪律：Service 层统一 commit/rollback；审计日志与业务变更同事务写入。
配置缓存：进程内 TTL 缓存（60s），更新同键即失效——单机部署（ADR-005）足够。
"""

from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy.orm import Session

from backend.common.config_service import (  # noqa: F401 — 兼容旧引用
    ConfigService,
    invalidate_config_cache,
)
from backend.common.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnauthorizedError,
    ValidationError,
)
from backend.common.security import (
    create_admin_token,
    dummy_password_hash,
    hash_password,
    verify_password,
)
from backend.common.sql_utils import escape_like
from backend.common.ttl_cache import TtlCache
from backend.config import get_settings
from backend.domain.admin.export_audit import parse_iso_datetime
from backend.domain.admin.models import AdminUser, AuditLog, SystemConfig
from backend.domain.admin.repository import (
    AdminUserRepository,
    AuditLogRepository,
    SystemConfigRepository,
)
from backend.domain.catalog.audit_events import publish_audit

#: 导出上限（P2-44：上限在导出文件里如实写明，不再静默截断）
NOTIFICATION_EXPORT_LIMIT = 10000
AUDIT_EXPORT_LIMIT = 10000

# ---------- 权限目录（声明式 RBAC 的单一事实源） ----------
# superadmin = 全量；staff = 日常运营（借还/图书/活动/会员办理/放行留痕），不含资金审核与系统管理
STAFF_PERMISSIONS = [
    "config.view",
    "book.manage",
    "borrow.operate",
    "member.manage",
    # F-L9 结论修正（gate p0batch4 架构关+BDD 撞守卫）：activity.manage 保留——
    # staff 权限目录断言（BDD 场景）依赖它；端点实挂 member.manage（接线评估
    # 挂后续批，简报声明）
    "activity.manage",
    "quiz.manage",
    "audio.manage",
    "dashboard.view",
]
SUPER_ADMIN_PERMISSIONS = ["*"]

# 仅超管可持有的权限码（**显式目录 = 单一事实源**）。
# E-20260912-09：此前 `config.update` / `audit.view` 被 require_perm 引用却不出现在任何目录里——
# 属于"没人持有的权限码"：staff 恒 403（行为上等于仅超管），但语义不可机械判定，
# 前端按码显隐也无从对齐；且宪法承诺的「RBAC 三方一致对账」当时并不存在。
# 现把这类码显式登记在此：staff 目录不含它们 → 行为不变；声明完整 → 可被门禁对账。
SUPER_ADMIN_ONLY_PERMISSIONS = [
    "config.update",  # 系统配置变更（价格规则/阈值调整）
    "audit.view",  # 审计日志查看
    # B-09（2026-12-04，外部审查 P1）：把**运维面**从 dashboard.view 里拆出来。文件管理页
    # 展示备份目录/发布快照/日志目录/磁盘与全量凭证文件名清点——staff 原先持 dashboard.view
    # 就能看，等于仪表盘的码顺带发了运维信息面。本码只进超管目录 → staff 恒 403、菜单按码隐藏。
    "ops.view",  # 运维面查看（文件管理：服务器文件盘点 / 媒体列表 / 媒体预览下载）
]


def all_permission_codes() -> list[str]:
    """全部已声明权限码（staff 目录 + 仅超管目录）——供 RBAC 对账门禁使用。"""
    return [*STAFF_PERMISSIONS, *SUPER_ADMIN_ONLY_PERMISSIONS]


def permissions_for_role(role: str) -> list[str]:
    if role == AdminUser.ROLE_SUPER_ADMIN:
        return SUPER_ADMIN_PERMISSIONS
    return STAFF_PERMISSIONS


def role_has_permission(role: str, perm_code: str) -> bool:
    perms = permissions_for_role(role)
    return "*" in perms or perm_code in perms


class AuthService:
    def __init__(self, db: Session):
        self.db = db
        self.user_repo = AdminUserRepository(db)
        self.audit_repo = AuditLogRepository(db)

    def login(self, username: str, password: str, ip: str = "") -> tuple[str, AdminUser]:
        """登录校验。

        B-03（2026-12-04，外部审查 P1）：**失败也写审计**（未知用户名 / 密码错 / 账号禁用三类，
        `detail.reason` 区分）。响应文案保持模糊（不泄露用户名是否存在），原因只落到审计里。
        """
        user = self.user_repo.get_by_username(username)
        # P2-11（2026-10-09 审查）：用户不存在时也要跑一次 PBKDF2——否则响应时间暴露
        # "用户名是否存在"（未知用户名短路返回 vs 已知用户算 200k 轮）。用惰性假哈希做等价计算。
        if user is None:
            verify_password(password, dummy_password_hash())
            self._audit_login_failed(None, username, "unknown_user", ip)
            raise UnauthorizedError("用户名或密码错误")
        if not verify_password(password, user.password_hash):
            self._audit_login_failed(user, username, "bad_password", ip)
            raise UnauthorizedError("用户名或密码错误")
        if user.status != AdminUser.STATUS_ACTIVE:
            self._audit_login_failed(user, username, "disabled", ip)
            raise ForbiddenError("账号已禁用，请联系超级管理员")

        token = create_admin_token(
            user.id, user.role, user.token_generation, expire_hours=self._token_expire_hours()
        )
        user.last_login_at = datetime.now()
        self.user_repo.update(user)
        self.audit_repo.create(
            AuditLog(
                actor_id=user.id,
                actor_name=user.display_name or user.username,
                action=AuditLog.ACTION_LOGIN,
                target_type="admin_user",
                target_id=str(user.id),
                detail=json.dumps(
                    {"username": user.username, "role": user.role}, ensure_ascii=False
                ),
                reason="登录",
            )
        )
        self.db.commit()
        return token, user

    def _audit_login_failed(
        self, user: AdminUser | None, username: str, reason: str, ip: str
    ) -> None:
        """登录失败留痕（B-03）：只增不改，`actor_id=0` 表示"用户名不存在"。"""
        self.audit_repo.create(
            AuditLog(
                actor_id=user.id if user else 0,
                actor_name=((user.display_name or user.username) if user else username)[:64],
                action=AuditLog.ACTION_LOGIN_FAILED,
                target_type="admin_user",
                target_id=str(user.id) if user else "",
                detail=json.dumps(
                    {"username": username, "reason": reason, "ip": ip}, ensure_ascii=False
                ),
                reason="登录失败",
            )
        )
        self.db.commit()

    #: 后台登录有效期上限（小时）：误填（如 100000）不改变安全边界，回落环境默认
    TOKEN_EXPIRE_MAX_HOURS = 24 * 365

    def _token_expire_hours(self) -> int:
        """后台登录有效期（小时）：**配置中心优先**，回落环境默认（P2-28，第六十九批）。

        为什么由配置中心覆盖 env：配置页对 `admin_token_expire_hours` 写着"修改立即生效"，
        而它此前**全仓零读取方**——改了什么都不发生（死键）。同一判据两处实现必然漂移
        （红线 154），故取法固定为"DB 配置 > 环境默认"，与 `renew_limit` 等键同款。
        非数字/<=0/超上限（一年）一律回落默认——绝不因一条配置把登录锁死或无限期放行。
        """
        default = get_settings().ADMIN_TOKEN_EXPIRE_HOURS
        try:
            hours = ConfigService(self.db).get_int("admin_token_expire_hours", default)
        except (ValueError, TypeError):
            return default
        return hours if 0 < hours <= self.TOKEN_EXPIRE_MAX_HOURS else default


class AuditService:
    def __init__(self, db: Session):
        self.db = db
        self.audit_repo = AuditLogRepository(db)

    def list_logs(
        self,
        page: int = 1,
        page_size: int = 20,
        actor_id: int | None = None,
        action: str | None = None,
        target_type: str | None = None,
        keyword: str | None = None,
        start: str | None = None,
        end: str | None = None,
    ) -> tuple[list[AuditLog], int]:
        return self.audit_repo.list_with_filters(
            page,
            page_size,
            actor_id,
            action,
            target_type,
            keyword,
            parse_iso_datetime(start),
            parse_iso_datetime(end),
        )


#: 仪表盘总览的进程内 TTL 缓存（P3 性能族，2026-10-22 第一百一十五批）。
#: 三条判据都满足（见 `common/ttl_cache.py`）：① 全馆统计聚合（21 条 COUNT + 配置名查询
#: ≈27 条 SQL/次）；② 高频（管理端首页 + 店外大屏 60s 轮询）；③ 展示型统计、允许秒级陈旧
#: ——**资金/库存/待办计数不在其中**（那些口径另走实时查询）。
DASHBOARD_TTL_SECONDS = 30
_overview_cache = TtlCache(DASHBOARD_TTL_SECONDS, name="admin.dashboard_overview")


def invalidate_dashboard_cache() -> None:
    """清仪表盘缓存（用例/写操作后可显式失效；与 `invalidate_banner_cache` 同款）。"""
    _overview_cache.clear()


class DashboardService:
    """仪表盘运行数据（WM1：全部真实可查；业务指标随模块交付扩展）。"""

    def __init__(self, db: Session):
        self.db = db
        self.user_repo = AdminUserRepository(db)
        self.config_repo = SystemConfigRepository(db)
        self.audit_repo = AuditLogRepository(db)

    def overview(self, *, fresh: bool = False) -> dict:
        """仪表盘总览（走 30 秒 TTL 缓存；`?fresh=1` 强制刷新）。"""
        if fresh:
            _overview_cache.clear()
        return _overview_cache.get_or_compute("overview", self._overview_uncached)

    def _overview_uncached(self) -> dict:
        from datetime import datetime, timedelta

        from sqlalchemy import func

        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        admin_count = (
            self.db.query(func.count(AdminUser.id))
            .filter(AdminUser.is_deleted == 0, AdminUser.status == AdminUser.STATUS_ACTIVE)
            .scalar()
            or 0
        )
        today_logins = (
            self.db.query(func.count(AuditLog.id))
            .filter(
                AuditLog.action == AuditLog.ACTION_LOGIN,
                AuditLog.created_at >= today_start,
            )
            .scalar()
            or 0
        )
        config_count = (
            self.db.query(func.count(SystemConfig.id)).filter(SystemConfig.is_deleted == 0).scalar()
            or 0
        )

        # ---- 经营格子（C21：只读统计，口径与 circulation/identity/activity 域一致） ----
        from backend.domain.activity.models import ActivityEnrollment
        from backend.domain.catalog.models import BookCopy
        from backend.domain.circulation.models import BorrowRecord
        from backend.domain.identity.models import Child

        copy_total = (
            self.db.query(func.count(BookCopy.id)).filter(BookCopy.is_deleted == 0).scalar() or 0
        )
        copy_available = (
            self.db.query(func.count(BookCopy.id))
            .filter(BookCopy.is_deleted == 0, BookCopy.status == BookCopy.STATUS_AVAILABLE)
            .scalar()
            or 0
        )
        copy_borrowed = (
            self.db.query(func.count(BookCopy.id))
            .filter(BookCopy.is_deleted == 0, BookCopy.status == BookCopy.STATUS_BORROWED)
            .scalar()
            or 0
        )
        today_borrowed = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(BorrowRecord.is_deleted == 0, BorrowRecord.borrowed_at >= today_start)
            .scalar()
            or 0
        )
        today_returned = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.is_deleted == 0,
                BorrowRecord.returned_at.isnot(None),
                BorrowRecord.returned_at >= today_start,
            )
            .scalar()
            or 0
        )
        # 逾期口径与 circulation.overdue_list 保持一致（active/overdue + due_at < now）
        overdue_active = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.is_deleted == 0,
                BorrowRecord.status.in_([BorrowRecord.STATUS_ACTIVE, BorrowRecord.STATUS_OVERDUE]),
                BorrowRecord.due_at < datetime.now(),
            )
            .scalar()
            or 0
        )
        member_total = (
            self.db.query(func.count(Child.id))
            .filter(
                Child.is_deleted == 0,
                Child.member_status.in_(
                    [
                        Child.MEMBER_OBSERVATION,
                        Child.MEMBER_PENDING_EVALUATION,
                        Child.MEMBER_FORMAL,
                        Child.MEMBER_EXPIRED,
                    ]
                ),
            )
            .scalar()
            or 0
        )
        week_start = today_start - timedelta(days=datetime.now().weekday())
        # P2-17（2026-10-17 第六十九批·大审查）：口径原先按 `Child.create_time >= 本周一` 数，
        # **把未入会的建档也算成"新增会员"**——同屏的 `member_total` 明确排除了 `none`，
        # 两个数互相否认（"本周新增 5 人"而"会员总数"只有 3）。改按**入会时间**数：
        # `member_start` 在每次新开会员关系（观察期费/转正式/重新入会）时写入，
        # 建档不给会员关系 → NULL，天然排除；再叠加 `member_total` 同一套在会状态过滤，
        # 避免把"本周入会又当周退会/过期"的孩子算成新增会员。
        member_new_week = (
            self.db.query(func.count(Child.id))
            .filter(
                Child.is_deleted == 0,
                Child.member_start.isnot(None),
                Child.member_start >= week_start.date(),
                Child.member_status.in_(
                    [
                        Child.MEMBER_OBSERVATION,
                        Child.MEMBER_PENDING_EVALUATION,
                        Child.MEMBER_FORMAL,
                    ]
                ),
            )
            .scalar()
            or 0
        )
        activity_enroll_recent = (
            self.db.query(func.count(ActivityEnrollment.id))
            .filter(
                ActivityEnrollment.is_deleted == 0,
                ActivityEnrollment.created_at >= datetime.now() - timedelta(days=7),
            )
            .scalar()
            or 0
        )

        # ---- WM11 看板补全（D5/FEAT-069：维护/遗失/续费率/退会率/测验通过率/里程碑） ----
        from backend.domain.growth.models import MilestoneAward, QuizAttempt

        copy_maintenance = (
            self.db.query(func.count(BookCopy.id))
            .filter(BookCopy.is_deleted == 0, BookCopy.status == BookCopy.STATUS_MAINTENANCE)
            .scalar()
            or 0
        )
        copy_lost = (
            self.db.query(func.count(BookCopy.id))
            .filter(BookCopy.is_deleted == 0, BookCopy.status == BookCopy.STATUS_LOST)
            .scalar()
            or 0
        )
        returned_total = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.is_deleted == 0, BorrowRecord.status == BorrowRecord.STATUS_RETURNED
            )
            .scalar()
            or 0
        )
        renewed_total = (
            self.db.query(func.count(BorrowRecord.id))
            .filter(
                BorrowRecord.is_deleted == 0,
                BorrowRecord.renew_used > 0,
                BorrowRecord.status == BorrowRecord.STATUS_RETURNED,
            )
            .scalar()
            or 0
        )
        renew_rate = round(renewed_total * 100 / returned_total, 1) if returned_total else 0.0
        withdrawn_total = (
            self.db.query(func.count(Child.id))
            .filter(Child.is_deleted == 0, Child.member_status == Child.MEMBER_WITHDRAWN)
            .scalar()
            or 0
        )
        withdrawal_rate = (
            round(withdrawn_total * 100 / (member_total + withdrawn_total), 1)
            if (member_total + withdrawn_total)
            else 0.0
        )
        quiz_total = (
            self.db.query(func.count(QuizAttempt.id)).filter(QuizAttempt.is_deleted == 0).scalar()
            or 0
        )
        quiz_passed = (
            self.db.query(func.count(QuizAttempt.id))
            .filter(QuizAttempt.is_deleted == 0, QuizAttempt.passed == 1)
            .scalar()
            or 0
        )
        quiz_pass_rate = round(quiz_passed * 100 / quiz_total, 1) if quiz_total else 0.0
        milestone_count = (
            self.db.query(func.count(MilestoneAward.id))
            .filter(MilestoneAward.is_deleted == 0)
            .scalar()
            or 0
        )
        pending_evaluation_count = (
            self.db.query(func.count(Child.id))
            .filter(
                Child.is_deleted == 0,
                Child.member_status == Child.MEMBER_PENDING_EVALUATION,
            )
            .scalar()
            or 0
        )

        # ---- B-20（2026-12-05）：金额与到期项（口径与用例见 dashboard_money.py 模块注释） ----
        # 独立模块：本文件已贴 800 行红线；口径集中一处，前端/报表不各算一套。
        from backend.domain.admin.dashboard_money import money_and_due_metrics

        money_metrics = money_and_due_metrics(self.db, today_start)

        recent_changes = (
            self.db.query(AuditLog)
            .filter(
                AuditLog.action == AuditLog.ACTION_CONFIG_UPDATE,
                AuditLog.is_deleted == 0,
            )
            .order_by(AuditLog.created_at.desc())
            .limit(5)
            .all()
        )

        def _fmt(entry: AuditLog) -> dict:
            config = self.config_repo.get_by_key(entry.target_id)
            name = config.display_name or config.description if config else entry.target_id
            try:
                detail = json.loads(entry.detail or "{}")
                change = f"{detail.get('old', '?')} → {detail.get('new', '?')}"
            except (ValueError, TypeError):
                change = entry.detail or ""
            return {
                "config_name": name or entry.target_id,
                "change": change,
                "actor_name": entry.actor_name,
                "created_at": entry.created_at.strftime("%m-%d %H:%M") if entry.created_at else "",
            }

        return {
            "admin_count": admin_count,
            "today_logins": today_logins,
            "config_count": config_count,
            "recent_config_changes": [_fmt(e) for e in recent_changes],
            "copy_total": copy_total,
            "copy_available": copy_available,
            "copy_borrowed": copy_borrowed,
            "today_borrowed": today_borrowed,
            "today_returned": today_returned,
            "overdue_active": overdue_active,
            "member_total": member_total,
            "member_new_week": member_new_week,
            "activity_enroll_recent": activity_enroll_recent,
            "copy_maintenance": copy_maintenance,
            "copy_lost": copy_lost,
            "renew_rate": renew_rate,
            "withdrawal_rate": withdrawal_rate,
            "quiz_pass_rate": quiz_pass_rate,
            "milestone_count": milestone_count,
            "pending_evaluation_count": pending_evaluation_count,
            **money_metrics,
        }


class NotifyAdminService:
    """WM11 通知记录中心（管理端）。"""

    def __init__(self, db: Session):
        self.db = db

    def wechat_stats(self, days: int = 7) -> dict:
        """微信订阅通道近 N 天成绩单（B-21）——实现在 `wechat_stats.py`（本文件已贴 800 行红线）。"""
        from backend.domain.admin.wechat_stats import wechat_stats

        return wechat_stats(self.db, days)

    def list_notifications(
        self,
        page: int,
        page_size: int,
        category: str | None = None,
        scene: str | None = None,
        parent_name: str | None = None,
        unread: bool | None = None,
        read: bool | None = None,
    ) -> tuple[list[dict], int, int, int]:
        """通知记录列表。返回 (items, total, unread_count, all_count)。

        - unread_count：当前筛选（category/scene/parent_name）下的未读数，Tab 计数口径（不动）；
        - all_count：当前筛选下、不含已读过滤的总数（Tab「全部（N）」计数口径，C41）；
        - unread=True 时 total 下沉为 SQL 未读数（分页页数正确，审查必修 bug）；
        - read=True 时 total 下沉为 SQL 已读数（Tab「已读」，C42）；unread/read 同传时 unread 优先；
        - unread/read 过滤是 SQL 条件而非页内 Python 过滤。
        """
        from backend.common.notification_models import Notification
        from backend.domain.identity.models import Parent

        q = self.db.query(Notification, Parent).join(
            Parent, Notification.parent_id == Parent.id, isouter=True
        )
        q = q.filter(Notification.is_deleted == 0)
        if category:
            q = q.filter(Notification.category == category)
        if scene:
            q = q.filter(Notification.scene == scene)
        if parent_name:
            q = q.filter(Parent.name.like(f"%{escape_like(parent_name)}%", escape="\\"))
        all_count = q.count()
        unread_count = q.filter(Notification.read_at.is_(None)).count()
        if unread:
            q = q.filter(Notification.read_at.is_(None))
        elif read:
            q = q.filter(Notification.read_at.is_not(None))
        total = q.count()
        rows = (
            q.order_by(Notification.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
        )
        items = [
            {
                "id": n.id,
                "parent_name": p.name if p else f"#{n.parent_id}",
                "parent_id": n.parent_id,
                "child_id": n.child_id,
                "scene": n.scene,
                "category": n.category,
                "title": n.title,
                "content": n.content,
                "ref_type": n.ref_type,
                "ref_id": n.ref_id,
                "wechat_status": n.wechat_status,
                "wechat_error": n.wechat_error,
                "read": n.is_read,
                "created_at": n.create_time.strftime("%Y-%m-%d %H:%M") if n.create_time else "",
            }
            for n, p in rows
        ]
        return items, total, unread_count, all_count

    def toggle_read(self, admin, notification_id: int, read: bool, reason: str = "") -> dict:
        """管理端代家长标记已读/未读（运营介入，审计留痕——Q2 裁决）。"""
        from datetime import datetime

        from backend.common.notification_models import Notification

        n = (
            self.db.query(Notification)
            .filter(Notification.id == notification_id, Notification.is_deleted == 0)
            .first()
        )
        if not n:
            raise NotFoundError("通知不存在")
        n.read_at = datetime.now() if read else None
        self.db.flush()
        from backend.domain.catalog.audit_events import publish_audit

        publish_audit(
            self.db,
            admin=admin,
            action="notification.toggle_read",
            target_type="notification",
            target_id=str(notification_id),
            detail={"read": read, "parent_id": n.parent_id, "scene": n.scene},
            reason=reason or ("管理端标记已读" if read else "管理端标记未读"),
        )
        self.db.commit()
        # 全局口径计数随响应返回（F1b/C37）：前端 Tab 计数以服务端为准，不再本地推算
        from backend.common.notification_models import Notification as NModel

        unread_count = (
            self.db.query(NModel).filter(NModel.is_deleted == 0, NModel.read_at.is_(None)).count()
        )
        total = self.db.query(NModel).filter(NModel.is_deleted == 0).count()
        return {
            "id": notification_id,
            "read": bool(read),
            "unread_count": unread_count,
            "total": total,
        }

    def export_excel(self, *, admin=None) -> bytes:
        """通知记录导出 Excel（与审计导出同用 openpyxl）。

        P2-44（2026-10-20 第八轮）：导出上限**在文件里如实写明**。原先超过 10000 条时静默截断，
        导出的 Excel 看起来是"全部记录"（拿去做台账/对账就会漏）。
        Q8（2026-12-05）：末尾附页脚（导出人/时间/筛选/行数）——文件离开系统后仍能说清来源。
        """
        from io import BytesIO

        from openpyxl import Workbook
        from openpyxl.styles import Font

        rows, total, _, _ = self.list_notifications(1, NOTIFICATION_EXPORT_LIMIT)
        wb = Workbook()
        ws = wb.active
        ws.title = "通知记录"
        headers = ["ID", "家长", "分类", "场景", "标题", "内容", "微信状态", "已读", "时间"]
        if total > len(rows):
            ws.append(
                [
                    f"注意：符合条件的记录共 {total} 条，本表仅导出最新 {len(rows)} 条"
                    f"（上限 {NOTIFICATION_EXPORT_LIMIT}）——请缩小筛选范围后分批导出。"
                ]
            )
        ws.append(headers)
        for c in ws[1]:
            c.font = Font(bold=True)
        from backend.common.sheet_safety import safe_row

        for r in rows:
            # P2-18：家长昵称/通知标题正文都可能带 `=` 开头的内容 → 写行统一净化
            ws.append(
                safe_row(
                    [
                        r["id"],
                        r["parent_name"],
                        r["category"],
                        r["scene"],
                        r["title"],
                        r["content"],
                        r["wechat_status"],
                        "是" if r["read"] else "否",
                        r["created_at"],
                    ]
                )
            )
        from backend.domain.admin.export_footer import append_export_footer

        append_export_footer(
            ws,
            actor_name=(admin.display_name or admin.username) if admin else "—",
            filters="全部记录",
            row_count=len(rows),
            total=total,
            limit=NOTIFICATION_EXPORT_LIMIT,
        )
        buf = BytesIO()
        wb.save(buf)
        return buf.getvalue()


# TaskAdminService 已迁至 task_specs.py（第六十九批：service.py 触 800 行上限）——
# 保持 re-export，router 等既有 import 路径不变。
# 导出三件套已拆到 export_service.py（P3 性能族，2026-10-22 第一百一十五批：本文件贴 800 行红线）。
# 与 task_specs 同款：**保持 re-export**，router 等既有 import 路径不变。
from backend.domain.admin.export_service import (  # noqa: E402,F401 — 兼容旧引用
    AuditExportService,
    DashboardExportService,
)
from backend.domain.admin.task_specs import TaskAdminService  # noqa: E402,F401 — 兼容旧引用


class StaffService:
    """员工账号管理（WM1 超管职责：创建/禁用/改角色/重置密码）。"""

    def __init__(self, db: Session):
        self.db = db
        self.user_repo = AdminUserRepository(db)

    def list(self) -> list[AdminUser]:
        return (
            self.db.query(AdminUser)
            .filter(AdminUser.is_deleted == 0)
            .order_by(AdminUser.id.asc())
            .all()
        )

    def create(
        self, admin: AdminUser, username: str, password: str, display_name: str, role: str
    ) -> AdminUser:
        if self.user_repo.get_by_username(username):
            raise ConflictError("用户名已存在")
        if role not in (AdminUser.ROLE_SUPER_ADMIN, AdminUser.ROLE_STAFF):
            raise ValidationError("角色必须是 superadmin 或 staff")
        user = AdminUser(
            username=username,
            password_hash=hash_password(password),
            display_name=display_name,
            role=role,
            status=AdminUser.STATUS_ACTIVE,
        )
        self.db.add(user)
        self.db.flush()
        publish_audit(
            self.db,
            admin=admin,
            action="staff.create",
            target_type="admin_user",
            target_id=str(user.id),
            detail={"username": username, "role": role},
            reason=f"创建员工账号 {username}",
        )
        self.db.commit()
        return user

    def _get(self, admin: AdminUser, user_id: int) -> AdminUser:
        user = (
            self.db.query(AdminUser)
            .filter(AdminUser.id == user_id, AdminUser.is_deleted == 0)
            .first()
        )
        if not user:
            raise NotFoundError("员工不存在")
        return user

    def update(
        self, admin: AdminUser, user_id: int, display_name: str | None, role: str | None
    ) -> AdminUser:
        user = self._get(admin, user_id)
        if user.id == admin.id and role and role != user.role:
            raise ValidationError("不能修改自己的角色（防自杀锁）")
        if role is not None:
            if role not in (AdminUser.ROLE_SUPER_ADMIN, AdminUser.ROLE_STAFF):
                raise ValidationError("角色必须是 superadmin 或 staff")
            user.role = role
        if display_name is not None:
            user.display_name = display_name
        publish_audit(
            self.db,
            admin=admin,
            action="staff.update",
            target_type="admin_user",
            target_id=str(user.id),
            detail={"display_name": display_name, "role": role},
            reason=f"更新员工账号（id={user.id}）",
        )
        self.db.commit()
        return user

    def set_status(self, admin: AdminUser, user_id: int, status: int) -> AdminUser:
        user = self._get(admin, user_id)
        if user.id == admin.id:
            raise ValidationError("不能禁用自己（防自杀锁）")
        new_status = AdminUser.STATUS_ACTIVE if status else AdminUser.STATUS_DISABLED
        changed = user.status != new_status
        user.status = new_status
        # P2-22：状态变更 = 撤销点，必须 bump（原先只改 status → 重新启用时旧 token 原样复活，
        # "临时禁用"当不成撤销手段；详见 admin_auth 的 gen 校验与 error_list §一百二十八）
        if changed:
            user.token_generation = (user.token_generation or 0) + 1
        publish_audit(
            self.db,
            admin=admin,
            action="staff.status",
            target_type="admin_user",
            target_id=str(user.id),
            detail={"status": status, "token_generation_bumped": changed},
            reason=f"{'启用' if status else '禁用'}员工账号（{user.username}）"
            + ("，旧登录态作废" if changed else ""),
        )
        self.db.commit()
        return user

    def reset_password(self, admin: AdminUser, user_id: int, new_password: str) -> None:
        user = self._get(admin, user_id)
        user.password_hash = hash_password(new_password)
        # 顺带-2（WM1 遗留）：改密 bump token_generation → 旧 token 立即失效
        # （docstring 承诺"改密后+1，旧token失效"从未生效；旧 token 由
        # middleware/admin_auth gen 校验拦截。先改库再签发新 token 的调用方不受影响）
        user.token_generation = (user.token_generation or 0) + 1
        publish_audit(
            self.db,
            admin=admin,
            action="staff.reset_password",
            target_type="admin_user",
            target_id=str(user.id),
            detail={"username": user.username},
            reason=f"重置员工密码（{user.username}）",
        )
        self.db.commit()
