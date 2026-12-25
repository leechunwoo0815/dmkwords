# backend/domain/activity/models.py — 线下活动 / 报名（9 态缩减为实际 6 态）/ 入场券
from datetime import datetime

from sqlalchemy import (
    Column,
    Computed,
    Date,
    DateTime,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
)

from backend.common.base_model import BaseModel


class ActivitySeries(BaseModel):
    """常驻活动规则（批 308）：每周固定时间 + 系统自动生成未来 8 周场次。

    一个规则一行（模板）；生成的场次仍是普通 `Activity`（`series_id` 指向本表），
    报名/订单/签到/退款/回顾全部沿用现有线下活动能力。
    """

    __tablename__ = "activity_series"

    STATUS_ACTIVE = "active"
    STATUS_PAUSED = "paused"

    #: 状态转移矩阵：active ↔ paused（暂停/恢复；历史场次保留不随规则状态变化）
    ALLOWED_TRANSITIONS = {
        STATUS_ACTIVE: {STATUS_PAUSED},
        STATUS_PAUSED: {STATUS_ACTIVE},
    }

    ENROLL_RULE_STANDARD = "standard"
    #: 仅非会员 + 每孩子终身一次（99 元亲子体验课）
    ENROLL_RULE_NON_MEMBER_ONCE = "non_member_once"

    title = Column(String(120), nullable=False, comment="活动名称")
    activity_type = Column(String(30), nullable=False, default="parent_child", comment="活动类型")
    #: ISO 星期：1=周一 … 7=周日
    weekday = Column(SmallInteger, nullable=False, comment="每周几（1=周一…7=周日）")
    start_time = Column(Time, nullable=False, comment="每场开始时间（本地时区）")
    duration_minutes = Column(Integer, nullable=False, default=90, comment="单场时长（分钟）")
    first_date = Column(Date, nullable=False, comment="首次开课日期")
    end_date = Column(Date, nullable=True, comment="结束日期（NULL=长期有效）")
    location = Column(String(200), nullable=False, default="", comment="地点")
    max_quota = Column(Integer, nullable=False, default=12, comment="每场最大报名人数")
    fee = Column(Numeric(10, 2), nullable=False, default=99, comment="每场费用（元）")
    enroll_rule = Column(
        String(24),
        nullable=False,
        default=ENROLL_RULE_NON_MEMBER_ONCE,
        comment="报名资格规则：standard / non_member_once",
    )
    member_only = Column(
        SmallInteger,
        nullable=False,
        default=0,
        comment="1=仅会员（仅 standard 规则使用；non_member_once 强制 0）",
    )
    enroll_deadline_hours_before = Column(
        Integer, nullable=False, default=0, comment="开课前多少小时截止报名（0=开课前均可报）"
    )
    description = Column(Text, nullable=True, comment="活动介绍（复制到每场）")
    cover_path = Column(String(255), nullable=True, comment="封面（生成场次时复制路径）")
    status = Column(
        String(16), nullable=False, default=STATUS_ACTIVE, index=True, comment="active / paused"
    )

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        """转移断言（红线：改状态机先画矩阵）。非法边抛 ConflictError；同值写放行。"""
        from backend.common.exceptions import ConflictError

        if new_status == self.status:
            return
        if not self.can_transition(new_status):
            raise ConflictError(
                f"{type(self).__name__} 当前状态 {self.status} 不允许转到 {new_status}"
            )


class Activity(BaseModel):
    """活动发布（FEAT-057：类型/时间/地点/名额/费用/限制/截止）。"""

    __tablename__ = "activities"
    __table_args__ = (
        # 同一常驻规则同一开始时刻只允许一场（普通活动 series_id=NULL，MySQL 唯一索引不比较 NULL）
        Index("uq_activity_series_start", "series_id", "start_at", unique=True),
    )

    STATUS_PUBLISHED = "published"
    STATUS_CANCELLED = "cancelled"
    STATUS_FINISHED = "finished"

    #: 状态转移矩阵（第十轮 W1-4，2026-10-25）：published 是初始态；取消/结束都是终态。
    #: 同值写（幂等写回）由 `assert_transition` 放行，不进矩阵。
    ALLOWED_TRANSITIONS = {
        STATUS_PUBLISHED: {STATUS_CANCELLED, STATUS_FINISHED},
        STATUS_CANCELLED: set(),
        STATUS_FINISHED: set(),
    }

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        """转移断言（红线：改状态机先画矩阵）。非法边抛 ConflictError；同值写放行。"""
        from backend.common.exceptions import ConflictError

        if new_status == self.status:
            return
        if not self.can_transition(new_status):
            raise ConflictError(
                f"{type(self).__name__} 当前状态 {self.status} 不允许转到 {new_status}"
            )

    TYPE_OPTIONS = (
        "lecture",
        "book_club",
        "experience_sharing",
        "award_ceremony",
        "theme_reading",
        "parent_child",
    )

    title = Column(String(120), nullable=False, comment="活动名称")
    activity_type = Column(String(30), nullable=False, default="book_club", comment="类型")
    start_at = Column(DateTime, nullable=False, comment="开始时间")
    end_at = Column(
        DateTime,
        nullable=True,
        comment="结束时间（签到窗=开始前60分钟~结束后30分钟；历史行为空时按开始+3h）",
    )
    location = Column(String(200), nullable=False, default="", comment="地点")
    max_quota = Column(Integer, nullable=False, default=0, comment="最大报名人数")
    fee = Column(Numeric(10, 2), nullable=False, default=0, comment="报名费用（0=免费）")
    description = Column(Text, nullable=True, comment="活动介绍")
    cover_path = Column(String(255), nullable=True, comment="封面图")
    member_only = Column(
        SmallInteger,
        nullable=False,
        default=1,
        comment="1=仅会员（默认开启；首场/开放日显式关）",
    )
    enroll_deadline = Column(DateTime, nullable=True, comment="报名截止")
    status = Column(String(20), nullable=False, default=STATUS_PUBLISHED, index=True)
    # 图文详情块（2026-09-20 客户需求「像公众号一样」）：JSON 数组，块类型仅 paragraph / image。
    # 存 JSON 文本而非建子表：块是**整体读写的展示快照**，没有独立查询/排序需求（同 card_data 先例）。
    detail_blocks = Column(Text, nullable=True, comment="图文详情块（JSON 数组）")
    series_id = Column(
        Integer,
        nullable=True,
        index=True,
        comment="常驻活动规则 ID（NULL=普通活动）",
    )
    #: 生成场次时从规则复制的资格口径（普通活动为 NULL=沿用 member_only）。
    enroll_rule = Column(
        String(24), nullable=True, comment="报名资格规则快照：standard / non_member_once"
    )
    #: 生成场次时冻结的展示文案（如「每周六 10:00」），随规则同步、已有报名场次不追溯。
    series_weekly_text = Column(String(40), nullable=True, comment="常驻排期展示文案")


#: 活跃报名唯一键的**生成表达式**（条件唯一约束用）。
#:
#: 第八轮审查 P2-9（2026-10-20）：`uq_enroll_active_child` 名字像唯一索引，实际
#: `unique=False`（`activity/models.py:52` 与迁移 `c9d3a6b8e2f1` 都写死了非唯一）——
#: PRD §9.2「同一活动同一孩子只能有一个有效报名」全靠应用层"活动行锁 + 先查后插"，
#: 漏锁的写口（管理端造单）并发即可造出两条活跃报名。
#:
#: MySQL 没有部分索引，故把"活跃态"编码进一个**生成列**：活跃 → `活动id-孩子id`，
#: 其余（取消/退款/软删）→ NULL（唯一索引不比较 NULL）→ 同一孩子可**重新报名**。
#: 状态清单必须与 `ACTIVE_STATUSES` 逐字一致：`tests/unit/test_audit8_a8_enroll_unique_20261020.py`
#: 直接从 `information_schema` 读回真实表达式与 `ACTIVE_STATUSES` 比对，改一处忘另一处即红。
ACTIVE_UNIQ_KEY_SQL = (
    "IF(is_deleted = 0 AND status IN "
    "('pending_payment','enrolled','checked_in','refund_pending'),"
    " CONCAT(activity_id, '-', child_id), NULL)"
)


#: 访客报名活跃唯一键的生成表达式：同一活动同一手机号只允许一条活跃登记（registered/checked_in）。
ACTIVE_VISITOR_UNIQ_KEY_SQL = (
    "IF(is_deleted = 0 AND status IN ('registered','checked_in'),"
    " CONCAT(activity_id, '-', phone), NULL)"
)


class ActivityEnrollment(BaseModel):
    """活动报名（FEAT-058：每孩子单独报名占名额；待支付先占名额；入场券）。

    状态机：pending_payment → enrolled → checked_in；
            enrolled → refund_pending → refunded / enrolled（拒绝恢复）；
            pending_payment/enrolled → cancelled；活动取消 → 批量 refund_pending。
    """

    __tablename__ = "activity_enrollments"
    # P2-9：唯一约束落在生成列 `active_uniq_key` 上（只约束活跃四态），索引名沿用旧名。
    __table_args__ = (Index("uq_enroll_active_child", "active_uniq_key", unique=True),)

    STATUS_PENDING_PAYMENT = "pending_payment"
    STATUS_ENROLLED = "enrolled"
    STATUS_CHECKED_IN = "checked_in"
    STATUS_CANCELLED = "cancelled"
    STATUS_REFUND_PENDING = "refund_pending"
    STATUS_REFUNDED = "refunded"

    #: 状态转移矩阵（第十轮 W1-4，2026-10-25）：只列**真实存在的边**（写点清单见 docs/09 第一百一十五批）。
    #: 同值写（幂等写回）由 `assert_transition` 放行，不进矩阵。
    ALLOWED_TRANSITIONS = {
        STATUS_PENDING_PAYMENT: {STATUS_ENROLLED, STATUS_CANCELLED},
        STATUS_ENROLLED: {
            STATUS_CHECKED_IN,
            STATUS_CANCELLED,
            STATUS_REFUND_PENDING,
            STATUS_REFUNDED,  # 退款执行完直接落终态（wm10._refund_activity_enrollment，实测边）
        },
        STATUS_CHECKED_IN: {STATUS_CANCELLED, STATUS_REFUND_PENDING, STATUS_REFUNDED},
        # 退款被拒 → 退回 enrolled（人还在名单里）；退款执行完 → refunded
        STATUS_REFUND_PENDING: {STATUS_ENROLLED, STATUS_REFUNDED},
        STATUS_CANCELLED: set(),
        STATUS_REFUNDED: set(),
    }

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        """转移断言（红线：改状态机先画矩阵）。非法边抛 ConflictError；同值写放行。"""
        from backend.common.exceptions import ConflictError

        if new_status == self.status:
            return
        if not self.can_transition(new_status):
            raise ConflictError(
                f"{type(self).__name__} 当前状态 {self.status} 不允许转到 {new_status}"
            )

    ACTIVE_STATUSES = (
        STATUS_PENDING_PAYMENT,
        STATUS_ENROLLED,
        STATUS_CHECKED_IN,
        STATUS_REFUND_PENDING,
    )

    activity_id = Column(Integer, nullable=False, index=True)
    child_id = Column(Integer, nullable=False, index=True)
    order_id = Column(Integer, nullable=True, comment="收费活动关联订单")
    ticket_code = Column(String(32), nullable=False, unique=True, comment="入场券码（签到用）")
    status = Column(String(24), nullable=False, default=STATUS_ENROLLED, index=True)
    checked_in_at = Column(DateTime, nullable=True, comment="签到时间")
    checked_in_by = Column(Integer, nullable=True, comment="签到操作管理员")
    cancel_reason = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    # 条件唯一键（DB 生成，应用只读；表达式见模块级 ACTIVE_UNIQ_KEY_SQL）
    active_uniq_key = Column(
        String(40),
        Computed(ACTIVE_UNIQ_KEY_SQL, persisted=True),
        nullable=True,
        comment="活跃报名唯一键（生成列：活跃态=活动-孩子，其余 NULL）",
    )


class ActivityVisitorEnrollment(BaseModel):
    """访客活动报名（批 317；仅 99 元亲子活动 `enroll_rule=non_member_once`）。

    独立于 `ActivityEnrollment`（后者绑定孩子/订单/入场券/退款状态机）：
    访客经微信手机号快捷授权登记，不建家长/孩子账号、不建订单、不生成入场券；
    店员在管理端报名名单按手机号查询并点击签到。手机号仅用于本次活动现场签到核验。
    状态机：registered → checked_in / cancelled；checked_in/cancelled 为终态。
    """

    __tablename__ = "activity_visitor_enrollments"
    __table_args__ = (Index("uq_activity_visitor_active_phone", "active_uniq_key", unique=True),)

    STATUS_REGISTERED = "registered"
    STATUS_CHECKED_IN = "checked_in"
    STATUS_CANCELLED = "cancelled"
    ACTIVE_STATUSES = (STATUS_REGISTERED, STATUS_CHECKED_IN)

    ALLOWED_TRANSITIONS = {
        STATUS_REGISTERED: {STATUS_CHECKED_IN, STATUS_CANCELLED},
        STATUS_CHECKED_IN: set(),
        STATUS_CANCELLED: set(),
    }

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        from backend.common.exceptions import ConflictError

        if new_status == self.status:
            return
        if not self.can_transition(new_status):
            raise ConflictError(
                f"{type(self).__name__} 当前状态 {self.status} 不允许转到 {new_status}"
            )

    activity_id = Column(Integer, nullable=False, index=True, comment="活动 ID")
    phone = Column(String(20), nullable=False, comment="微信授权手机号（仅用于活动签到核验）")
    status = Column(
        String(24),
        nullable=False,
        default=STATUS_REGISTERED,
        index=True,
        comment="registered / checked_in / cancelled",
    )
    checked_in_at = Column(DateTime, nullable=True, comment="签到时间")
    checked_in_by = Column(Integer, nullable=True, comment="签到操作管理员")
    cancel_reason = Column(String(200), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="报名时间")
    active_uniq_key = Column(
        String(48),
        Computed(ACTIVE_VISITOR_UNIQ_KEY_SQL, persisted=True),
        nullable=True,
        comment="活跃访客唯一键（生成列：活跃态=活动-手机号，其余 NULL）",
    )
