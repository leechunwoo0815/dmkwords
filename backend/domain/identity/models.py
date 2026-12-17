# backend/domain/identity/models.py — 家长 / 孩子（会员状态机 R-301）

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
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
    text,
)

from backend.common.base_model import BaseModel
from backend.domain.identity.member_code import generate_member_code

#: 退会单"活跃"条件唯一键表达式（B1-2，2026-11-27）。
#: **必须与迁移 `e7c4d1a9b3f6` 里的 `ACTIVE_WITHDRAWAL_KEY_SQL` 逐字一致**——两侧同步，
#: 照活动报名 P2-9 的规矩：用例从 `information_schema` 读回真实表达式比对，防漂移。
ACTIVE_WITHDRAWAL_KEY_SQL = (
    "IF(is_deleted = 0 AND status IN ('applying','pending_settle','refunding'), child_id, NULL)"
)


class Parent(BaseModel):
    """家长账号（小程序主体）。"""

    __tablename__ = "parents"

    name = Column(String(64), nullable=False, default="", comment="家长姓名")
    display_name = Column(
        String(64), nullable=True, comment="展示称呼（如「Tommy妈妈」；空则回退 name）"
    )
    phone = Column(String(20), unique=True, nullable=False, index=True, comment="手机号（唯一）")
    wechat_openid = Column(String(64), unique=True, nullable=True, comment="微信 openid")
    remark = Column(String(200), nullable=False, default="")
    # P1-11（2026-10-09 审查）：家长 token 原先 30 天不可撤销（只能删档案=废号）。
    # 现在 token 带 `gen`，撤销（小程序退出登录 / 馆员踢下线）= 本列 +1 → 旧 token 一律 401。
    token_generation = Column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="撤销/改绑后 +1，旧 token 失效",
    )


class Child(BaseModel):
    """孩子档案（会员生命周期宿主）。"""

    __tablename__ = "children"

    # 会员状态机（R-301 六态）
    MEMBER_NONE = "none"
    MEMBER_OBSERVATION = "observation"
    MEMBER_PENDING_EVALUATION = "pending_evaluation"
    MEMBER_FORMAL = "formal"
    MEMBER_EXPIRED = "expired"
    MEMBER_WITHDRAWN = "withdrawn"

    # 允许转移（红线 8：改状态机先画矩阵；WM1 版本——评估/到期任务在 WM11 补）
    ALLOWED_TRANSITIONS = {
        MEMBER_NONE: {MEMBER_OBSERVATION, MEMBER_FORMAL},
        MEMBER_OBSERVATION: {
            MEMBER_PENDING_EVALUATION,
            MEMBER_FORMAL,
            MEMBER_EXPIRED,
            MEMBER_WITHDRAWN,
        },
        MEMBER_PENDING_EVALUATION: {MEMBER_FORMAL, MEMBER_WITHDRAWN},
        MEMBER_FORMAL: {
            MEMBER_FORMAL,
            MEMBER_EXPIRED,
            MEMBER_WITHDRAWN,
        },  # self-loop = 续费顺延（V1.1 §3.4）
        MEMBER_EXPIRED: {MEMBER_OBSERVATION, MEMBER_FORMAL, MEMBER_WITHDRAWN},
        MEMBER_WITHDRAWN: {MEMBER_OBSERVATION, MEMBER_FORMAL},  # 重新入会（R-301）
    }

    parent_id = Column(Integer, nullable=False, index=True, comment="家长ID")
    name = Column(String(64), nullable=False, comment="姓名")
    english_name = Column(String(64), nullable=True, comment="英文名（榜单展示用）")
    avatar = Column(String(255), nullable=True, comment="头像")
    gender = Column(SmallInteger, nullable=True, comment="1=男 2=女")
    birthday = Column(Date, nullable=True)
    grade = Column(String(50), nullable=False, default="")
    ar_level = Column(String(10), nullable=True, comment="当前 AR 值（老师维护，只升不降）")
    member_status = Column(
        String(24), nullable=False, default=MEMBER_NONE, index=True, comment="会员状态"
    )
    # P2-13（2026-10-17 第六十九批·大审查）：**进入待评估的时刻**。
    # 为什么必须单独落库：`pending_evaluation_weekly` 原先把 `update_time` 当这个时钟，而任意字段
    # 更新（含家长自助换头像）都会刷新它 → "待评估超过 N 天"的名单每次被家长动一下就把时钟归零，
    # 该孩子从周名单/待办里消失。进入 pending_evaluation 时写入，离开该状态时清空（见 `set_member_status`）。
    pending_evaluation_at = Column(DateTime, nullable=True, comment="进入待评估状态的时刻")
    member_start = Column(Date, nullable=True, comment="会员开始日")
    member_expire = Column(Date, nullable=True, comment="会员到期日")
    withdraw_reason = Column(
        String(32),
        nullable=True,
        comment="退会原因码（user_withdrawal/user_refund/membership_transfer）",
    )
    operation_locked = Column(
        SmallInteger,
        nullable=False,
        default=0,
        server_default="0",
        comment="操作冻结（转让/退会审核中）",
    )
    # 归档（批 274，2026-12-10 甲方拍板）：有订单的孩子永久删不掉，需要一个"收纳"出口。
    # 语义 = **只影响管理端列表展示**（默认隐藏、可筛出、可恢复），不删数据、不改会员状态、
    # 不拦家长端任何操作——因此不是"逻辑删除"，不要拿它当退会/停用使用。
    is_archived = Column(
        SmallInteger(),
        nullable=False,
        default=0,
        server_default="0",
        comment="归档标记: 0=正常 1=已归档（仅管理端列表隐藏，不删数据）",
    )
    archived_at = Column(DateTime(), nullable=True, comment="归档时刻")
    # 批 281（七维质检 P1-2）：删家长会级联软删名下孩子，但原先没有"这是被级联删的"标记，
    # 同号重建家长时无法区分"随家长一起删的"和"管理员单独删的"。有标记才能在复活家长时
    # 只恢复该恢复的那批孩子（`deleted_with_parent=1`），不把单独删档的数据一起带回来。
    deleted_with_parent = Column(
        SmallInteger(),
        nullable=False,
        default=0,
        server_default="0",
        comment="随家长删除标记: 1=被删家长级联软删（同号重建时自动恢复）",
    )

    # 会员码（2026-09-21 任务包 A 批）：借阅台扫码识别的身份码。
    # 用列默认值而不是"只在 service 里生成"——seed/测试/任何直插路径都绕不过去，
    # 避免又一类"某条创建路径漏了赋值"。算法单一来源见 identity/member_code.py。
    member_code = Column(
        String(12),
        nullable=True,
        default=generate_member_code,
        comment="会员码（M+8 位随机+校验位，扫码识别用，不可枚举）",
    )

    __table_args__ = (
        Index("uq_child_member_code", "member_code", "is_deleted", unique=True),
        # 归档视图（批 274）：默认列表过滤 is_archived，常用「归档 + 状态」组合
        Index("ix_children_archived_status", "is_archived", "member_status"),
    )

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.member_status, set())

    def assert_transition(self, new_status: str) -> None:
        """B-3/T33 状态机显式校验：非法跳转 ConflictError（批 285 补齐，边矩阵不再被 hasattr 跳过）。"""
        if not self.can_transition(new_status):
            from backend.common.exceptions import ConflictError

            raise ConflictError(f"会员状态不允许从 {self.member_status} 变更为 {new_status}")

    def set_member_status(self, new_status: str) -> None:
        """写会员状态并维护**待评估时钟**（P2-13，2026-10-17 第六十九批·大审查）。

        唯一写口：把它当"会员状态写入口"用（`IdentityService._transition` /
        `OrderService._transition_member` 都走这里），时钟才不会漏维护——
        进入 `pending_evaluation` 记时刻，离开则清空（下次进入重新计时）。
        状态合法性仍由调用方 `can_transition` 把关（本方法只负责写与时钟）。
        """
        from datetime import datetime as _dt

        self.member_status = new_status
        self.pending_evaluation_at = (
            _dt.now() if new_status == self.MEMBER_PENDING_EVALUATION else None
        )

    @property
    def is_active_member(self) -> bool:
        """有效会员（R-313/术语表口径）——听全馆音频、借书/预约资格的判定口径。

        - 观察期/待评估：权益保留、无时限（R-101/决策 8），member_expire 仅作状态转换触发不作失效判定；
        - 正式会员：member_expire >= 今天（D1：读时即时判定，不依赖定时任务落库 expired）；
        - none/expired/withdrawn：无效。
        """
        if self.member_status in (self.MEMBER_OBSERVATION, self.MEMBER_PENDING_EVALUATION):
            return True
        if self.member_status == self.MEMBER_FORMAL:
            return self.member_expire is not None and self.member_expire >= date.today()
        return False

    @property
    def is_expired_member(self) -> bool:
        """过期会员：正式会员到期未续费（状态可能尚未由 WM11 定时任务落库为 expired，读时兜底判定）。"""
        if self.member_status == self.MEMBER_EXPIRED:
            return True
        return self.member_status == self.MEMBER_FORMAL and (
            self.member_expire is not None and self.member_expire < date.today()
        )


class Order(BaseModel):
    """订单（billing 语义，宿主放 identity 域避免域循环；WM5 后如膨胀再拆 billing 域目录）。"""

    __tablename__ = "orders"
    __table_args__ = (
        Index("uq_order_no", "order_no", "is_deleted", unique=True),
        # WM12-A：微信支付单号（回调幂等键）——同一流水号不得关联两笔订单，
        # 靠 DB 唯一索引兜底（模式手册〇.1：服务层查重只是友好报错，DB 才是最后防线）
        Index("uq_order_transaction", "transaction_id", "is_deleted", unique=True),
        # 管理端订单列表：WHERE is_deleted=0 ORDER BY create_time DESC LIMIT n
        # （上线前审查 P1-6：无索引时 filesort；造量 6 万行 EXPLAIN 见 docs/09 第三十六轮——
        #  单列 create_time 优于 (is_deleted, create_time)：估算行数 20 vs 29880）
        Index("ix_orders_create_time", "create_time"),
        # P1-04（2026-12-09）：家长端下单幂等键——弱网重试/双击同键只建一笔单。
        # 唯一索引允许 NULL（历史行不受影响）；服务层查重只是友好路径，DB 是最后防线。
        # 批 293（P3-06）：作用域补上 child_id/order_type——同一家长换孩子或换订单类型
        # 复用同一 key 不得误重放旧订单。
        Index(
            "uq_orders_client_request_scope",
            "parent_id",
            "child_id",
            "order_type",
            "client_request_id",
            unique=True,
        ),
        # 批 282（七维 P2）：订单列表/导出按收款方式、退款在途、收款日期筛选原先全表扫。
        Index("ix_orders_pay_method", "pay_method", "is_deleted"),
        Index("ix_orders_refund_status", "refund_status", "is_deleted"),
        Index("ix_orders_paid_at", "is_deleted", "paid_at"),
    )

    TYPE_FIRST_ACTIVITY = "first_activity_fee"
    TYPE_OBSERVATION = "observation_fee"
    TYPE_FORMAL = "formal_fee"
    TYPE_ACTIVITY = "activity_fee"
    TYPE_DEPOSIT = "deposit"  # 押金（WM4）
    TYPE_DEPOSIT_SUPPLEMENT = "deposit_supplement"  # 押金补缴（WM4，R-312）
    TYPE_CUSTOM = "custom"  # 自定义单（FEAT-080：纯资金流水，不参与会员计算）

    STATUS_PENDING_PAYMENT = "pending_payment"  # 线上待支付（WM12）
    STATUS_PENDING_MANUAL = "pending_manual_confirm"  # 待人工确认收款
    STATUS_PAID = "paid"
    STATUS_CANCELLED = "cancelled"
    STATUS_REFUNDED = "refunded"  # 已退款（WM9/WM10：退款执行成功后置）

    # 退款链路状态（R-308；独立于订单主状态，供 99 元资格等"未全额退款"判定）
    REFUND_STATUS_NONE = ""
    REFUND_STATUS_PENDING = "pending"
    REFUND_STATUS_APPROVED = "approved"
    REFUND_STATUS_PROCESSING = "processing"
    REFUND_STATUS_REFUNDED = "refunded"
    REFUND_STATUS_FAILED = "failed"
    # 2026-10-12 拍板（P7）：权益转让完成后，转出方那笔年费**已随转让处置**——不再受理单独退款
    REFUND_STATUS_TRANSFERRED = "transferred"

    ALLOWED_TRANSITIONS = {
        STATUS_PENDING_PAYMENT: {STATUS_PAID, STATUS_CANCELLED},
        STATUS_PENDING_MANUAL: {STATUS_PAID, STATUS_CANCELLED},
        STATUS_PAID: {STATUS_REFUNDED},
        STATUS_CANCELLED: set(),
    }

    order_no = Column(String(32), nullable=False, comment="订单号")
    # P1-04：客户端幂等键（同键重放返回同一单；不传 = 旧行为）
    client_request_id = Column(
        String(64), nullable=True, comment="客户端幂等键（下单重试同键返回同一单）"
    )
    order_type = Column(String(24), nullable=False, index=True, comment="订单类型")
    parent_id = Column(Integer, nullable=False, index=True)
    child_id = Column(Integer, nullable=True, index=True, comment="孩子ID（活动费可能家长级）")
    amount = Column(Numeric(10, 2), nullable=False, comment="实收金额（Decimal 铁律）")
    status = Column(String(24), nullable=False, default=STATUS_PENDING_MANUAL, index=True)
    refund_status = Column(
        String(24),
        nullable=False,
        default="",
        server_default=text("''"),
        comment="退款链路状态（R-308）",
    )
    pay_method = Column(
        String(24), nullable=True, comment="收款方式（wechat/scan/alipay/transfer/card/cash）"
    )
    transaction_id = Column(
        String(64), nullable=True, comment="微信支付单号（WM12-A 回调幂等键，唯一索引兜底）"
    )
    voucher_path = Column(
        String(255), nullable=True, comment="收款凭证图路径（WM3-B2，voucher/ 目录）"
    )
    paid_at = Column(DateTime, nullable=True, comment="收款确认时间")
    # B1-3（2026-11-26 双审查）：会员期限**下单时冻结**。退款分母原先读"此刻配置"
    # （`refund_rules.period_days` 直接查 ConfigService）——把 `observation_period_days`
    # 从 30 改成 60，历史上所有观察期订单的退款比例会跟着变，账就再也对不上"当时谈好的口径"。
    # 只对会员类订单（观察期/年费）写值；其它类型为 NULL（退款不看它）。
    period_days = Column(
        Integer,
        nullable=True,
        comment="会员期限天数快照（下单时冻结；退款分母读它而不是当前配置）",
    )
    paid_by = Column(Integer, nullable=True, comment="确认收款的管理员ID")
    remark = Column(String(200), nullable=False, default="", comment="备注/凭证说明")

    def can_transition(self, new_status: str) -> bool:
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def assert_transition(self, new_status: str) -> None:
        """B-3/T33 状态机显式校验：非法跳转 ConflictError（批 285 补齐）。"""
        if not self.can_transition(new_status):
            from backend.common.exceptions import ConflictError

            raise ConflictError(f"订单状态不允许从 {self.status} 变更为 {new_status}")


class RefundRequest(BaseModel):
    """退款申请（订单类 + 押金类统一；超管逐单审核）。R-308 七态。"""

    __tablename__ = "refund_requests"

    KIND_ORDER = "order"
    KIND_DEPOSIT = "deposit"

    STATUS_PENDING = "pending"  # 家长/系统申请，待审核
    STATUS_APPROVED = "approved"  # 审核通过，待执行
    STATUS_PROCESSING = "processing"  # 退款执行中（线下打款/线上原路）
    STATUS_REFUNDED = "refunded"  # 退款成功（终态）
    STATUS_FAILED = "failed"  # 执行失败（可重试）
    STATUS_REJECTED = "rejected"  # 审核拒绝
    STATUS_CANCELLED = "cancelled"  # 家长撤销

    # B-3/T33：R-308 七态显式转换矩阵（防御性声明，接入主链转换点）
    ALLOWED_TRANSITIONS = {
        STATUS_PENDING: {STATUS_APPROVED, STATUS_REJECTED, STATUS_CANCELLED},
        STATUS_APPROVED: {STATUS_PROCESSING},
        STATUS_PROCESSING: {STATUS_REFUNDED, STATUS_FAILED},
        # X-04（2026-12-06 终审）：失败也可**放弃**（钱没出去 → cancelled + 押金复位）；
        # 否则押金永久 refunding、孩子永久冻结，只剩写 SQL 一条路。
        STATUS_FAILED: {STATUS_PROCESSING, STATUS_CANCELLED},
        STATUS_REFUNDED: set(),  # 终态
        STATUS_REJECTED: set(),  # 终态（重新申请 = 新单）
        STATUS_CANCELLED: set(),  # 终态
    }

    def assert_transition(self, new_status: str) -> None:
        """B-3/T33 状态机显式校验：非法跳转 ConflictError（防御性，主链转换点接入）。"""
        if new_status not in self.ALLOWED_TRANSITIONS.get(self.status, set()):
            from backend.common.exceptions import ConflictError

            raise ConflictError(f"状态不允许从 {self.status} 变更为 {new_status}")

    kind = Column(String(10), nullable=False, comment="order/deposit")
    # P3 性能族（2026-10-22 第一百一十五批）：加索引——该列是 **7 处资金热路径**的查询条件
    # （押金累计闸 `deposit_refund_guards` / 订单退款在途闸 `order_service` / 对账 JOIN
    # `payment_reconcile_service`×4 / `wm10_withdrawal_service`），原先**全表扫**。
    order_id = Column(Integer, nullable=True, index=True, comment="关联订单（order 类）")
    deposit_id = Column(Integer, nullable=True, comment="关联押金（deposit 类）")
    withdrawal_id = Column(Integer, nullable=True, comment="关联退会申请（退会/退款联动结算生成）")
    # S2（2026-12-01 甲方现场）：联动来源——押金退款单由**哪一笔退款**触发（例：会员费/观察期费
    # 退款成功 → 自动发起押金退款 R-310）。订单时间线据此把两笔单互链（谁触发谁）。
    # 历史数据为 NULL（不回溯猜测：旧单没有可信的因果关系记录）。
    source_refund_id = Column(Integer, nullable=True, index=True, comment="联动来源退款单 id")
    child_id = Column(Integer, nullable=False, index=True)
    amount = Column(Numeric(10, 2), nullable=False, comment="申请退款金额")
    reason = Column(String(200), nullable=False, default="", comment="家长申请原因")
    status = Column(String(20), nullable=False, default=STATUS_PENDING, index=True)
    review_remark = Column(String(200), nullable=True, comment="审核备注（拒绝时给家长看）")
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    # WM12-B：线上原路退款三列。out_refund_no 是**微信侧的幂等键**（同一笔重复提交同号不会重复出款），
    # 格式 `RF{退款单id}-{第几次}-{第几笔}`——回调只带这个号，靠它反解回退款单（见 payment_service）。
    out_refund_no = Column(String(64), nullable=True, comment="商户退款单号（微信幂等键）")
    gateway_refund_id = Column(String(64), nullable=True, comment="微信退款单号（refund_id）")
    gateway_attempts = Column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment="网关提交次数（重试换新单号）",
    )
    # WM12-C（审查 P0-1）：网关调用异常/超时 = **未知态**（对方可能已受理）——非空即禁止重提，
    # 必须先走退款查单确认微信侧结果（refund.query_gateway）。曾把异常落 failed：管理员重新
    # 执行会换新 out_refund_no，若上一笔其实已被微信受理，就是二次出款且对账看不见。
    gateway_unknown_at = Column(DateTime, nullable=True, comment="网关结果未知的标记时间")
    # P0-01（2026-12-09 专家审计）：**本 attempt 的网关提交在途、响应未收口**。Phase 1 与
    # `out_refund_no` 同事务写入、Phase 3 清除。作用：① 在途期间查单必须拒绝（否则首次提交
    # 尚未返回就会被 `NOT_FOUND` 判 failed，管理员换号重提 → 两个单号各出款一次）；
    # ② 旧响应迟到时 Phase 3 用单号/状态双校验识别，不再结算新 attempt。
    gateway_submitting_at = Column(DateTime, nullable=True, comment="本 attempt 提交在途标记时间")
    # 批 290A（P0-13 / S686）：本次执行是否人工放行——线上原路退款异步回调/查单落终态时
    # 仍要把它写进 `refund.execute` 审计，不能固定回 False。
    manual_override = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default="0",
        comment="本次执行是否人工放行（跨异步终态保留审计标记）",
    )


class WithdrawalRequest(BaseModel):
    """退会申请（审核期间孩子操作冻结）。R-311 六态。"""

    __tablename__ = "withdrawal_requests"
    # B1-2（2026-11-27 双审查 P1-2）：同一孩子**只能有一张活跃退会单**（applying/pending_settle/
    # refunding）。两条建单路径（家长申请 / 会员费退款 R-309 联动）原先判重都是普通读，并发即可
    # 建出两张 → 押金退款单各建一笔、押金退两遍。应用层已用全局锁序（`lock_order.py`）串行化，
    # 这里是数据库层最后一道：唯一约束落在生成列 `active_uniq_key`（只约束活跃三态），
    # 做法与活动报名 P2-9（迁移 `a1b8c4d9e2f3`）一致。
    __table_args__ = (Index("uq_withdrawal_active_child", "active_uniq_key", unique=True),)

    STATUS_APPLYING = "applying"  # 家长已提交，待审核
    STATUS_PENDING_SETTLE = "pending_settle"  # 审核通过，待结算（计算可退金额并生成退款单）
    STATUS_REFUNDING = "refunding"  # 退款单执行中
    STATUS_COMPLETED = "completed"  # 全部退款完成，退会生效
    STATUS_REJECTED = "rejected"
    STATUS_CANCELLED = "cancelled"

    #: 活跃三态（条件唯一键的作用域）。**必须与 `ACTIVE_WITHDRAWAL_KEY_SQL` 里的字面量一致**：
    #: 用例从 `information_schema` 读回真实表达式比对，改一处忘另一处会红。
    ACTIVE_STATUSES = (STATUS_APPLYING, STATUS_PENDING_SETTLE, STATUS_REFUNDING)

    # B-3/T33：R-311 六态显式转换矩阵（防御性声明，接入主链转换点）
    ALLOWED_TRANSITIONS = {
        STATUS_APPLYING: {
            STATUS_PENDING_SETTLE,
            STATUS_REFUNDING,
            STATUS_REJECTED,
            STATUS_CANCELLED,
        },
        STATUS_PENDING_SETTLE: {STATUS_REFUNDING, STATUS_COMPLETED, STATUS_REJECTED},
        STATUS_REFUNDING: {STATUS_COMPLETED, STATUS_REJECTED, STATUS_PENDING_SETTLE},
        STATUS_COMPLETED: set(),  # 终态（重新入会 = 新流程）
        STATUS_REJECTED: set(),  # 终态（重新申请 = 新单）
        STATUS_CANCELLED: set(),  # 终态
    }

    def assert_transition(self, new_status: str) -> None:
        """B-3/T33 状态机显式校验：非法跳转 ConflictError（防御性，主链转换点接入）。"""
        if new_status not in self.ALLOWED_TRANSITIONS.get(self.status, set()):
            from backend.common.exceptions import ConflictError

            raise ConflictError(f"状态不允许从 {self.status} 变更为 {new_status}")

    # 来源：主动退会 / 会员费退款联动（R-309）/ 权益转让联动（R-305）
    SOURCE_NORMAL = "normal"
    SOURCE_REFUND = "refund_linked"
    SOURCE_TRANSFER = "transfer_linked"

    child_id = Column(Integer, nullable=False, index=True)
    source = Column(
        String(24),
        nullable=False,
        default=SOURCE_NORMAL,
        server_default="normal",
        comment="来源（normal/refund_linked/transfer_linked）",
    )
    reason = Column(String(200), nullable=False, default="")
    status = Column(String(20), nullable=False, default=STATUS_APPLYING, index=True)
    review_remark = Column(String(200), nullable=True)
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)
    #: 条件唯一键（DB 生成，应用只读；表达式见模块级 `ACTIVE_WITHDRAWAL_KEY_SQL`）：
    #: 活跃三态 → child_id，其余 → NULL（唯一索引不比较 NULL，可反复申请）。
    active_uniq_key = Column(
        Integer,
        Computed(ACTIVE_WITHDRAWAL_KEY_SQL, persisted=True),
        nullable=True,
        comment="活跃退会唯一键（生成列：活跃态=child_id，其余 NULL）",
    )


class TransferRequest(BaseModel):
    """权益转让（12 项前置条件——R-303 的 14 语义项合并实现；双方冻结；72h 超时自动 expired）。"""

    __tablename__ = "transfer_requests"

    STATUS_PENDING = "pending"
    STATUS_APPROVED = "approved"
    STATUS_REJECTED = "rejected"
    STATUS_CANCELLED = "cancelled"
    STATUS_EXPIRED = "expired"

    #: 状态转移矩阵（第十轮 W1-4，2026-10-25）：只列**真实存在的边**（写点清单见 docs/09 第一百一十五批）。
    #: 同值写（幂等写回）由 `assert_transition` 放行，不进矩阵。
    ALLOWED_TRANSITIONS = {
        STATUS_PENDING: {
            STATUS_APPROVED,
            STATUS_REJECTED,
            STATUS_CANCELLED,
            STATUS_EXPIRED,
        },
        STATUS_APPROVED: set(),
        STATUS_REJECTED: set(),
        STATUS_CANCELLED: set(),
        STATUS_EXPIRED: set(),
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

    source_child_id = Column(Integer, nullable=False, index=True)
    target_child_id = Column(Integer, nullable=False, index=True)
    status = Column(String(20), nullable=False, default=STATUS_PENDING, index=True)
    expires_at = Column(DateTime, nullable=False, comment="审核截止（超时 expired）")
    review_remark = Column(String(200), nullable=True)
    reviewed_by = Column(Integer, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class ObservationReport(BaseModel):
    """观察期评估报告（馆员上传图片 ≤9 张；家长孩子可见）。"""

    __tablename__ = "observation_reports"

    child_id = Column(Integer, nullable=False, index=True)
    images = Column(Text, nullable=False, default="[]", comment="图片路径 JSON 数组")
    remark = Column(String(500), nullable=True, comment="馆员备注")
    uploaded_by = Column(Integer, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.now)


class SmsCode(BaseModel):
    """短信验证码（登录/绑定的**服务端权威存储**，2026-10-08 接线）。

    为什么要落库而不是放网关内存：网关（mock/阿里云/腾讯）只负责"把码发出去"，
    而**校验**必须由我们自己掌握——① 多 worker/多副本下内存态各存一份，校验会随机失败；
    ② 限流（同号重发间隔 `sms_send_interval_seconds`、每日上限——P2-73 后小程序倒计时
    读同一份下发值，不再各自写死）与审计需要可查询的历史；③ 换网关不影响校验口径。
    """

    __tablename__ = "sms_codes"

    PURPOSE_LOGIN = "login"  # 家长登录（短信兜底通道）
    PURPOSE_BIND = "bind"  # 微信 openid 首次绑定手机号

    phone = Column(String(20), nullable=False, index=True, comment="手机号")
    purpose = Column(
        String(16),
        nullable=False,
        default=PURPOSE_LOGIN,
        server_default=PURPOSE_LOGIN,
        comment="login/bind",
    )
    code_hash = Column(String(64), nullable=False, comment="sha256(phone:code:SECRET_KEY)")
    expires_at = Column(DateTime, nullable=False, comment="过期时间")
    used_at = Column(DateTime, nullable=True, comment="使用时间（一次性）")
    attempts = Column(
        Integer, nullable=False, default=0, server_default="0", comment="校验失败次数（防爆破）"
    )
    request_ip = Column(
        String(45), nullable=True, index=True, comment="请求来源 IP（2026-10-12：单 IP 日上限防刷）"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="发送时间")


class ConsentRecord(BaseModel):
    """隐私政策同意留痕（FEAT-006 / 任务书 B4-3，2026-11-29）。

    **为什么必须落库**：0.1.14 起小程序登录页强制勾选隐私政策，但"勾了"只存在**客户端**
    （`wx.setStorageSync('privacy_agreed')`）——换手机、清缓存、重装后痕迹全无；平台侧/监管问
    "这位用户同意的是哪一版、什么时候、从哪个入口同意的、有没有撤回"时，我们拿不出证据。
    PIPL 的"告知—同意"要求的是**可追溯**，客户端存储不构成证据。

    口径（与 `docs/09` 第一百九十三批、`docs/34` 提审包一致）：
      · `policy_version`：政策版本号，由后端 `PRIVACY_POLICY_VERSION` 下发（小程序不再各写一份）；
      · `action`：`grant`（同意）/ `withdraw`（撤回）；
      · `source`：`login`（登录时勾选）/ `upgrade`（版本升级后沿用）/ `settings`（主动撤回）。
    只记**状态变化**（同版本同动作重复提交不再新增行），避免每次登录刷一行垃圾数据；
    历史变化按时间留痕，可回溯"哪一版、哪一刻、从哪来"。
    """

    __tablename__ = "consent_records"

    ACTION_GRANT = "grant"
    ACTION_WITHDRAW = "withdraw"

    SOURCE_LOGIN = "login"
    SOURCE_UPGRADE = "upgrade"
    SOURCE_SETTINGS = "settings"

    parent_id = Column(Integer, nullable=False, index=True, comment="家长 id")
    policy_version = Column(String(32), nullable=False, comment="隐私政策版本号（后端下发）")
    action = Column(String(16), nullable=False, default=ACTION_GRANT, comment="grant/withdraw")
    source = Column(
        String(24), nullable=False, default=SOURCE_LOGIN, comment="login/upgrade/settings"
    )
    created_at = Column(DateTime, nullable=False, default=datetime.now, comment="发生时间")

    __table_args__ = (Index("ix_consent_parent_time", "parent_id", "created_at"),)
