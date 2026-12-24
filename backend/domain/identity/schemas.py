# backend/domain/identity/schemas.py
from datetime import date, datetime
from decimal import Decimal

from pydantic import Field, field_validator

from backend.common.base_schema import BaseSchema


class ParentCreateRequest(BaseSchema):
    name: str = Field(..., min_length=1, max_length=64)
    phone: str = Field(..., pattern=r"^\d{11}$", description="手机号（11位）")
    remark: str = Field("", max_length=200)


class ParentResponse(BaseSchema):
    id: int
    name: str
    phone: str
    remark: str


class ChildCreateRequest(BaseSchema):
    name: str = Field(..., min_length=1, max_length=64)
    english_name: str | None = Field(None, max_length=64)
    gender: int | None = Field(None, ge=1, le=2)
    birthday: date | None = None
    grade: str = Field("", max_length=50)
    #: 批 310：建档时即可录入 AR 值（原先只有编辑接口有，建档后要再进编辑补一次）
    ar_level: str | None = Field(None, max_length=10, description="AR 值（老师评估，只升不降）")
    #: WM15-R3 系统内置头像 id（AVATAR_IDS 白名单；存 id 不存 URL——本地包零加载零 token）
    avatar: str | None = Field(None, max_length=64)


class ChildUpdateRequest(BaseSchema):
    # WM3-B1 扩展：姓名/性别/生日全开（编辑弹窗统一端点；AR 只升不降保留）
    name: str | None = Field(None, min_length=1, max_length=64)
    english_name: str | None = Field(None, max_length=64)
    gender: int | None = Field(None, ge=1, le=2)
    birthday: date | None = None
    grade: str | None = Field(None, max_length=50)
    ar_level: str | None = Field(None, max_length=10, description="AR 值（老师评估，只升不降）")
    avatar: str | None = Field(
        None, max_length=64, description="WM15：系统内置头像 id（白名单校验）"
    )


class ChildResponse(BaseSchema):
    id: int
    parent_id: int
    name: str
    english_name: str | None
    gender: int | None
    birthday: date | None
    grade: str
    member_status: str
    member_start: date | None
    member_expire: date | None
    ar_level: str | None
    avatar: str | None = Field(None, description="WM15 系统内置头像 id（空=默认头像）")
    member_code: str | None = Field(
        None, description="会员码（M+8 位随机+校验位，借阅台扫码识别用；2026-09-21 A 批）"
    )
    has_orders: bool = Field(False, description="存在未删订单（WM3-B1 守卫）")
    # 归档（批 274）：仅管理端列表收纳；不删数据、不影响家长端
    is_archived: bool = Field(False, description="已归档（默认列表隐藏，可筛选查看/恢复）")
    archived_at: datetime | None = Field(None, description="归档时刻")


class ChildrenAttentionCountsResponse(BaseSchema):
    """会员待办徽标（第一百九十五批）：列表顶部三个可点数字。

    与 `member_reads.attention_counts` 一一对应；`expiring_7d` 固定 7 天窗口
    （甲方口径「7 天内到期」，窗口值暂不做配置项）。
    """

    pending_evaluation: int = 0
    expiring_7d: int = 0
    missing_profile: int = 0
    # 批 276：归档 chip 的计数（与列表 `archived=only` 同口径）
    archived: int = 0
    # 批 281：已删除 chip 的计数（与列表 `deleted=only` 同口径；恢复入口用）
    deleted: int = 0


class ChildWithParentResponse(ChildResponse):
    parent_name: str = ""
    parent_phone: str = ""


class ParentUpdateRequest(BaseSchema):
    name: str | None = Field(None, min_length=1, max_length=64)
    phone: str | None = Field(None, pattern=r"^\d{11}$", description="手机号（登录标识）")
    remark: str | None = Field(None, max_length=200)


class ParentWithStatsResponse(BaseSchema):
    """家长管理 tab 行（WM3-B1）：含孩子数与订单守卫标志。"""

    id: int
    name: str
    phone: str
    remark: str
    children_count: int = 0
    has_orders: bool = Field(False, description="名下任一孩子存在订单（禁改禁删守卫）")
    # F2：家长 tab 创建时间列（前端 dataIndex 就绪等后端；alias 对齐 OrderResponse 同款）
    created_at: datetime = Field(alias="create_time")


class OrderCreateRequest(BaseSchema):
    # R3/FEAT-080（插修6）：扩展六类——押金（金额读配置不可自输）/活动（activity_id
    # 必填带出 fee）/自定义（remark 必填作类型说明 + amount 自输）
    order_type: str = Field(
        ..., pattern="^(first_activity_fee|observation_fee|formal_fee|deposit|activity_fee|custom)$"
    )
    child_id: int
    remark: str = Field("", max_length=200)
    activity_id: int | None = None
    amount: Decimal | None = Field(None, ge=Decimal("0.01"), le=Decimal("99999"))


class OrderConfirmRequest(BaseSchema):
    pay_method: str = Field(
        ..., pattern="^(scan|alipay|transfer|card|cash|wechat)$", description="收款方式"
    )
    remark: str = Field("", max_length=200, description="凭证说明（留痕）")


class VoucherUploadResponse(BaseSchema):
    id: int
    order_no: str
    voucher_path: str


class OrderResponse(BaseSchema):
    id: int
    order_no: str
    order_type: str
    parent_id: int
    child_id: int | None
    amount: str
    status: str
    pay_method: str | None
    paid_at: datetime | None
    remark: str
    voucher_path: str | None = None
    created_at: datetime = Field(alias="create_time")
    child_name: str | None = None
    parent_name: str | None = None
    # R10b（插修 14 目视补刀）：活动报名高亮锚点——订单行带关联报名 id，
    # 通知"去处理"跳订单 tab 后按此匹配高亮行（非活动单 None）
    enrollment_id: int | None = None
    # 产品口径（docs/23 §四，2026-10-27）：押金退款不改订单状态；列表按押金台账展示
    # 累计退款额与押金状态（仅押金/押金补缴单有值，其余为 0.00/空）。
    deposit_refunded_amount: str = "0.00"
    deposit_status: str = ""
    # S2（2026-12-01 甲方现场）：订单级退款状态（none/pending/approved/processing/refunded/
    # transferred）。前端「操作」列据此收敛按钮（退款 / 查看退款进度 / 查看流水），
    # 不再只凭 `status == paid` 判断——退款审核期间订单状态一直是 paid。
    refund_status: str = ""

    @field_validator("amount", mode="before")
    @classmethod
    def _amount_to_str(cls, v):
        return str(v)


class ChildCardResponse(ChildWithParentResponse):
    """借阅操作台的孩子卡片（WM5 也用）。"""

    active_borrows: int = Field(0, description="当前在借数")
    overdue_count: int = Field(0, description="逾期未还数")
    deposit_status: str | None = Field(None, description="押金状态（WM4 填充）")


class OrderTimelineEvent(BaseSchema):
    """订单时间线单条事件（只读；S2 2026-12-01）。

    `linked_ref_type/ref_id` = 联动互链（例：押金退款单指向触发它的会员费退款单），
    空串 = 无联动。`ref_id` 一律字符串（订单号或自增 id）。
    """

    at: str = Field("", description="发生时间（YYYY-MM-DD HH:MM:SS）")
    kind: str = Field("", description="事件类型（order.create / refund.review / deposit.pay …）")
    title: str = Field("", description="人话标题")
    actor: str = Field("", description="操作人（系统派生/家长侧为空）")
    amount: str = Field("", description="金额（无则空）")
    status: str = Field("", description="事件发生时单据状态")
    reason: str = Field("", description="原因/渠道/余额说明")
    ref_type: str = Field("", description="对象类型（order/refund_request/deposit）")
    ref_id: str = Field("", description="对象标识")
    linked_ref_type: str = Field("", description="联动对象类型")
    linked_ref_id: str = Field("", description="联动对象标识")


class OrderTimelineOrder(BaseSchema):
    """时间线头部的订单快照。"""

    id: int
    order_no: str
    order_type: str
    amount: str
    status: str
    refund_status: str = ""
    pay_method: str | None = None
    paid_at: str = ""
    created_at: str = ""
    child_name: str = ""
    parent_name: str = ""


class OrderTimelineResponse(BaseSchema):
    """订单只读时间线（`GET /api/admin/orders/{id}/timeline`）。"""

    order: OrderTimelineOrder
    events: list[OrderTimelineEvent]


# ---------- 支付对账与回调演练（WM12-B，2026-10-08） ----------


class PaymentReconcileDiff(BaseSchema):
    """一条差异（对账只报不改：清单是给人看的证据）。"""

    kind: str = Field(..., description="差异类型（bill_only/local_only/amount_mismatch/...）")
    ref: str = Field("", description="定位锚点（订单号/退款单号）")
    message: str = Field("", description="人话说明")


class PaymentReconcileReport(BaseSchema):
    """一轮对账的结果（local=本地一致性审计 / wechat=微信账单比对）。"""

    id: int
    bill_date: str
    source: str = Field(..., description="local/wechat")
    status: str = Field(..., description="ok/diff/skipped/failed")
    checked_count: int = 0
    diff_count: int = 0
    detail: list[PaymentReconcileDiff] = Field(default_factory=list)
    diff_total: int = Field(0, description="差异真实总数（detail 只落样本，见 truncated）")
    diff_by_kind: dict[str, int] = Field(
        default_factory=dict, description="按差异类型计数（全量统计，不受样本截断影响）"
    )
    truncated: bool = Field(False, description="detail 是否为截断样本（大差异日按字节预算截断）")
    note: str = Field("", description="跳过/失败原因（status=skipped|failed 时看这里）")
    trigger: str = Field("manual", description="scheduled/manual")
    finished_at: str = ""


class PaymentReconcileRunResponse(BaseSchema):
    bill_date: str
    reports: list[PaymentReconcileReport] = Field(default_factory=list)
    diff_total: int = 0


class PaymentReconcileListResponse(BaseSchema):
    items: list[PaymentReconcileReport] = Field(default_factory=list)


class PaymentSimulateRefundResponse(BaseSchema):
    """退款回调演练结果（仅 mock 通道）。"""

    http_status: int
    response: dict
    out_refund_no: str
    refund_request_id: int


# ---------- 管理端响应契约（B5-8b：把 `{}` 响应补成可校验形状）----------


class DeletedResponse(BaseSchema):
    """软删回执（家长/孩子：`{"id": n, "deleted": true}`）。"""

    id: int
    deleted: bool


class OrderCountsResponse(BaseSchema):
    """订单各状态计数（W3/UI 待确认待办视角；**键名语义化不可改**，WM13 待办聚合复用）。"""

    total: int
    pending_payment: int
    pending_manual_confirm: int
    paid: int
    cancelled: int
    refunded: int
    # 批 274 快捷视图计数（与列表同一筛选实现；前端 chips 直接显示）
    today_new: int = 0
    refund_in_flight: int = 0
    # 批 290C（P1-14 / S629）：业务日（服务端 date.today()），前端「今日新单」列表与计数共用
    today: str = ""


class OrderRefundApplyResponse(BaseSchema):
    """超管代家长发起退款申请的回执（B-15：走 R-308 审核链，返回 pending 退款单视图）。"""

    id: int
    kind: str
    order_id: int | None
    amount: str
    status: str


class ObservationReportItemResponse(BaseSchema):
    """评估报告行（管理端/家长端共用视图；`images` 已从 JSON 列解析成列表）。"""

    id: int
    child_id: int
    remark: str | None
    images: list[str]
    created_at: str


class ObservationReportUploadResponse(BaseSchema):
    """评估报告上传回执（报告 id + 本次落盘的相对路径列表）。"""

    id: int
    images: list[str]


class RefundRequestAdminItemResponse(BaseSchema):
    """管理端退款台账行（`refund_queries.admin_list`）。

    `order_no`/`order_type`/`pay_method` **只在有关联订单时才出现**（押金退款无订单），
    故声明为可空 + `response_model_exclude_unset=True`：没有的键不出现在 JSON 里，
    而 `review_remark` 这类"键在、值为 null"的照旧保留 null（两种"空"语义不同）。
    """

    id: int
    kind: str
    order_id: int | None
    child_id: int
    amount: str
    reason: str
    status: str
    review_remark: str | None
    created_at: str
    child_name: str
    order_no: str | None = None
    order_type: str | None = None
    pay_method: str | None = None
    refund_channel: str
    out_refund_no: str
    gateway_unknown_at: str


class RefundReviewResultResponse(BaseSchema):
    """退款审核/退会审核/转让审核回执（统一台账只回 id/status）。"""

    id: int
    status: str


class RefundExecuteResponse(BaseSchema):
    """退款执行回执（`channel`：wechat=原路退回 / offline=线下打款登记）。"""

    id: int
    status: str
    channel: str


class RefundQueryGatewayResponse(BaseSchema):
    """退款查单回执（WM12-C：未知态收口的四种结论，`resolved` 表示是否落了终态）。"""

    id: int
    status: str
    gateway_state: str
    resolved: bool
    note: str


class RefundAbandonRequest(BaseSchema):
    """废弃执行失败的押金退款单（X-04）：原因必填并进审计。"""

    reason: str = Field(..., min_length=2, max_length=200, description="废弃原因（必填，留痕）")


class RefundAbandonResponse(BaseSchema):
    """废弃回执（`status=cancelled` = 钱没出去；押金已按余额复位）。"""

    id: int
    status: str


class DepositRefundReissueRequest(BaseSchema):
    """超管重新发起押金退款（X-03）：原因必填并进审计。"""

    reason: str = Field(..., min_length=2, max_length=200, description="重新发起原因（必填）")


class DepositRefundReissueResponse(BaseSchema):
    """重新发起回执（新退款单号 + 金额；押金已置 `refunding`）。"""

    id: int
    status: str
    amount: str
    child_id: int


class RefundCenterCountsResponse(BaseSchema):
    """退款中心三个台账的按状态计数（键=台账名，值=`{status: n}`）。"""

    refund: dict[str, int]
    withdrawal: dict[str, int]
    transfer: dict[str, int]


class WithdrawalAdminItemResponse(BaseSchema):
    """退会台账行（`WithdrawalService.admin_list`）。"""

    id: int
    child_id: int
    child_name: str
    member_status: str
    reason: str
    status: str
    source: str
    review_remark: str | None
    created_at: str


class SettlePreviewItemResponse(BaseSchema):
    """退会预估结算明细行（`kind` 区分订单/押金；`order_no` 押金项为空）。"""

    kind: str
    order_no: str | None
    amount: str
    rule: str


class SettlePreviewResponse(BaseSchema):
    """退会审核前预估结算（X2：与真正结算同一份计算代码）。"""

    items: list[SettlePreviewItemResponse]
    deposit_balance: str
    total: str


class TransferAdminItemResponse(BaseSchema):
    """权益转让台账行（`TransferService._view`）。"""

    id: int
    source_child_id: int
    source_name: str
    target_child_id: int
    target_name: str
    status: str
    expires_at: str
    review_remark: str | None
    created_at: str


class PaymentNotifyAckResponse(BaseSchema):
    """微信支付回调应答体（`handle_notify` 的 `(http_status, resp)` 中的 resp）。"""

    code: str
    message: str


class PaymentSimulateResponse(BaseSchema):
    """支付回调演练回执（仅 mock 通道；`http_status`/`response` 是回调处理链的真实输出）。"""

    http_status: int
    response: PaymentNotifyAckResponse
    order_no: str
