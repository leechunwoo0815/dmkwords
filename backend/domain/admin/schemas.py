# backend/domain/admin/schemas.py — admin 域 API Schema
from datetime import datetime

from pydantic import Field, field_validator

from backend.common.base_schema import BaseSchema


class NotificationReadStatusRequest(BaseSchema):
    read: bool = Field(..., description="true=标记已读 false=标记未读")
    reason: str = Field("", max_length=200, description="运营介入原因（可选留痕）")


class AdminNotificationHandleRequest(BaseSchema):
    """WM13 管理待办手动兜底（S4：reason 必填留痕）。"""

    reason: str = Field(..., min_length=1, max_length=200, description="处理原因（必填，审计留痕）")


class LoginRequest(BaseSchema):
    username: str = Field(..., min_length=1, max_length=191)
    password: str = Field(..., min_length=1, max_length=128)


class AdminUserResponse(BaseSchema):
    id: int
    username: str
    display_name: str
    role: str
    status: int = 1


class LoginResponse(BaseSchema):
    token: str
    user: AdminUserResponse


class StaffCreateRequest(BaseSchema):
    username: str = Field(..., min_length=2, max_length=191, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(..., min_length=8, max_length=128)
    display_name: str = Field(..., min_length=1, max_length=64)
    role: str = Field("staff", pattern=r"^(superadmin|staff)$")


class StaffUpdateRequest(BaseSchema):
    display_name: str | None = Field(None, min_length=1, max_length=64)
    role: str | None = Field(None, pattern=r"^(superadmin|staff)$")


class StaffStatusRequest(BaseSchema):
    status: int = Field(..., ge=0, le=1)


class StaffResetPasswordRequest(BaseSchema):
    new_password: str = Field(..., min_length=8, max_length=128)


class MeResponse(BaseSchema):
    user: AdminUserResponse
    permissions: list[str]


class MediaTicketResponse(BaseSchema):
    """短时媒体票据（2026-12-08 审计 P1-08）：只用于 `/api/admin/**-media` 的 query 鉴权。"""

    ticket: str
    expires_in: int


class SystemConfigResponse(BaseSchema):
    id: int
    config_key: str
    display_name: str
    config_value: str
    default_value: str
    value_type: str
    category: str
    description: str
    # B-02：值域与危险键由后端下发——前端不另写一份常量（同一口径只能有一个来源）
    min_value: float | None = None
    max_value: float | None = None
    dangerous: bool = False


class SystemConfigUpdateRequest(BaseSchema):
    value: str = Field(
        ..., min_length=1, max_length=500, description="新值（字符串，服务端按类型解析）"
    )
    reason: str = Field(..., min_length=1, max_length=500, description="变更原因（必填留痕）")


class AuditLogResponse(BaseSchema):
    id: int
    actor_id: int
    actor_name: str
    action: str
    target_type: str
    target_id: str
    detail: str = ""
    reason: str
    created_at: datetime

    @field_validator("detail", mode="before")
    @classmethod
    def _none_detail_to_empty(cls, v: object) -> object:
        """fix29-R3：detail 列可为 NULL（audit_handlers 对 falsy detail 落 NULL），
        但本 Schema 契约是字符串——None 归一为 ""，否则列表/分页校验炸 500
        （用户实锤「点击审计日志 500」；WM14-A circle.pin/admin_unlike 传 detail={} 首发）。
        前端 renderDetail 已对空串回落「—」，无需改前端。"""
        return "" if v is None else v


class DashboardRecentChange(BaseSchema):
    config_name: str
    change: str
    actor_name: str
    created_at: str


class DashboardOverviewResponse(BaseSchema):
    admin_count: int
    today_logins: int
    config_count: int
    recent_config_changes: list[DashboardRecentChange]
    copy_total: int = 0
    copy_available: int = 0
    copy_borrowed: int = 0
    #: 预约锁定中的副本（B-44：五格 + 总数必须加得起来，原先漏这一格）
    copy_reserved: int = 0
    today_borrowed: int = 0
    today_returned: int = 0
    overdue_active: int = 0
    member_total: int = 0
    member_new_week: int = 0
    activity_enroll_recent: int = 0
    copy_maintenance: int = 0
    copy_lost: int = 0
    renew_rate: float = 0.0
    withdrawal_rate: float = 0.0
    quiz_pass_rate: float = 0.0
    milestone_count: int = 0
    pending_evaluation_count: int = 0
    # B-20（2026-12-05）：金额与"该被看见的到期项"。金额一律**两位小数字符串**
    # （与 `DepositResponse.amount: str` 同口径，Decimal 不走 JSON float）；口径见
    # `DashboardService._overview_uncached` 注释与任务包 B20 §一。
    today_received_amount: str = "0.00"
    pending_receivable_amount: str = "0.00"
    deposit_balance_total: str = "0.00"
    #: X-12（2026-12-06 终审 P1）：其中**在途退款**（`refunding`）的可用金额——已含在总额里。
    #: 退会审核通过到退款执行成功之间这笔钱仍欠家长；原先被总额排除，看板系统性低估负债。
    deposit_refunding_amount: str = "0.00"
    due_today_count: int = 0
    idle_30d_books: int = 0
    expiring_members_30d: int = 0
    #: 今日进入「已退款」终态的退款单笔数（按 update_time 近似；仅解释"收了又退"，非对账口径）
    today_refund_settled_count: int = 0
    #: 今日进入「已退款」终态的金额合计（两位小数字符串；同 count 的近似口径）
    today_refund_settled_amount: str = "0.00"


class BorrowTrendPoint(BaseSchema):
    date: str = Field(..., description="MM-DD")
    borrowed: int
    returned: int


class HotBookItem(BaseSchema):
    book_id: int
    title: str
    borrow_count: int


class MemberStatusItem(BaseSchema):
    status: str
    count: int


class DashboardChartsResponse(BaseSchema):
    """仪表盘图形区数据（2026-09-21）：一次返回多张图所需聚合，前端 60s 轮询。"""

    borrow_trend: list[BorrowTrendPoint] = Field(default_factory=list)
    hot_books: list[HotBookItem] = Field(default_factory=list)
    member_status: list[MemberStatusItem] = Field(default_factory=list)


# ---------- 媒体体检（docs/15 §二十二） ----------


class MediaBreakdownItem(BaseSchema):
    """按一级目录的孤儿明细（cover/ circle/ reports/ book_audio/）。"""

    bucket: str
    files: int
    bytes: int


class MediaCensusResponse(BaseSchema):
    """一次盘点的报告——运营在任务看板看到的"孤儿图 N 张 / X MB"就是这里的两个字段。"""

    id: int
    trigger: str = Field(..., description="scheduled/manual/after_trash/after_restore")
    created_at: str
    files_total: int
    referenced_total: int
    protected_total: int
    orphan_files: int
    orphan_bytes: int
    missing_refs: int
    breakdown: list[MediaBreakdownItem] = Field(default_factory=list)


class MediaTrashItem(BaseSchema):
    id: int
    rel_path: str
    bucket: str
    bytes: int
    batch: str
    created_at: str
    restore_until: str
    actor_name: str


class MediaTrashSummary(BaseSchema):
    files: int
    bytes: int
    unmanaged: int = Field(
        0,
        description="回收站里没有记账的文件数（清场重建等外部清库造成；下次盘点自动接管，不删文件）",
    )
    min_age_minutes: int = Field(..., description="最小年龄闸门（分钟）")
    retain_days: int = Field(..., description="回收站保留天数（到期复检后清除）")
    items: list[MediaTrashItem] = Field(default_factory=list)


class MediaHealthResponse(BaseSchema):
    census: MediaCensusResponse | None = None
    trash: MediaTrashSummary


class MediaTrashRequest(BaseSchema):
    paths: list[str] = Field(
        default_factory=list,
        max_length=500,
        description="要清理的相对路径（与 all_orphans 二选一）",
    )
    all_orphans: bool = Field(
        False, description="true = 清理当前盘点出的全部孤儿（运营按钮主路径）"
    )
    reason: str = Field(..., min_length=1, max_length=200, description="清理原因（必填，审计留痕）")


class MediaTrashSkippedItem(BaseSchema):
    path: str
    reason: str


class MediaTrashResponse(BaseSchema):
    batch: str
    moved: int
    moved_bytes: int
    skipped: list[MediaTrashSkippedItem] = Field(default_factory=list)
    census: MediaCensusResponse


class MediaRestoreResponse(BaseSchema):
    rel_path: str
    census: MediaCensusResponse


class MediaEmptyTrashRequest(BaseSchema):
    reason: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="清空原因（必填；永久删除不可恢复，审计留痕）",
    )


class MediaEmptyTrashResponse(BaseSchema):
    """清空回收站的结果：`restored > 0` 说明复检闸门当场救回了"又被引用"的图。"""

    purged: int
    purged_bytes: int
    restored: int
    census: MediaCensusResponse


# ---------- FEAT-091 服务器资源监控 ----------


class MonitorHost(BaseSchema):
    hostname: str
    os: str
    kernel: str
    uptime_seconds: int
    cpu_count: int


class MonitorCpu(BaseSchema):
    percent: float
    per_core: list[float] = Field(default_factory=list)
    load1: float
    load5: float
    load15: float


class MonitorMemory(BaseSchema):
    total_mb: int
    used_mb: int
    available_mb: int
    cached_mb: int
    swap_total_mb: int
    swap_used_mb: int


class MonitorDisk(BaseSchema):
    total_gb: float
    used_gb: float
    free_gb: float
    percent: float
    inode_percent: float
    read_kbps: float
    write_kbps: float


class MonitorNetwork(BaseSchema):
    rx_kbps: float
    tx_kbps: float


class MonitorProcess(BaseSchema):
    pid: int
    name: str
    cpu_percent: float
    rss_mb: float


class MonitorProcesses(BaseSchema):
    top_cpu: list[MonitorProcess] = Field(default_factory=list)
    top_memory: list[MonitorProcess] = Field(default_factory=list)


class MonitorMysql(BaseSchema):
    status: str
    connections: int
    running: int
    qps: float
    slow_queries: int


class MonitorScheduler(BaseSchema):
    enabled: bool
    running: bool
    has_lock_conn: bool
    watchdog: bool


class MonitorServices(BaseSchema):
    backend: str
    mysql: str
    nginx: str
    scheduler: MonitorScheduler


class MonitorApp(BaseSchema):
    requests_1m: int
    errors_4xx_1m: int
    errors_5xx_1m: int
    p95_ms_1m: int
    #: 计数窗口已过去的秒数（0–60）；前端用它把原始计数折算成「次/分」
    window_seconds: float
    # 批 285（七维 P2）：今日统计查询失败时返回 null（前端显示「未知」，与 0 区分）
    requests_today: int | None
    errors_today: int | None


class SystemLiveResponse(BaseSchema):
    server_time: str
    host: MonitorHost
    cpu: MonitorCpu
    memory: MonitorMemory
    disk: MonitorDisk
    network: MonitorNetwork
    process_count: int
    processes: MonitorProcesses
    mysql: MonitorMysql
    services: MonitorServices
    app: MonitorApp


class SystemHistoryPoint(BaseSchema):
    at: str
    cpu_percent: float
    load1: float
    load5: float
    load15: float
    mem_used_mb: int
    mem_total_mb: int
    mem_cached_mb: int
    disk_percent: float
    net_rx_kbps: float
    net_tx_kbps: float
    disk_read_kbps: float
    disk_write_kbps: float
    app_requests: int
    app_4xx: int
    app_5xx: int
    app_p95_ms: int


class SystemHistoryResponse(BaseSchema):
    hours: int
    # 2026-12-02（运维台改造）：窗口长度的唯一口径（分钟）。前端按它算覆盖率/文案，
    # 不再自己反推 hours*60（自定义 45 分钟这类窗口反推不出来）。
    window_minutes: int = 0
    step_seconds: int
    points: list[SystemHistoryPoint] = Field(default_factory=list)


# ---------- 管理端响应契约（B5-8b：把 `{}` 响应补成可校验形状）----------


class AdminTodoItemResponse(BaseSchema):
    """管理待办收件箱行（`AdminTodoService.list_inbox` 逐行组装）。"""

    id: int
    scene: str
    title: str
    content: str
    ref_type: str
    ref_id: str
    applicant_name: str
    amount: str | None
    created_at: str | None
    handled_at: str | None
    handled_by_name: str | None
    effective_status: str
    status_text: str
    linkage: bool


class AdminTodoInboxResponse(BaseSchema):
    """待办收件箱分页包裹（**不是**通用 PaginatedResponse：另有 total_all/pending_count/
    read_only/scan_limit/open_limit 五个专用键，语义由显示态实时计算决定）。"""

    items: list[AdminTodoItemResponse]
    total: int
    total_all: int
    truncated: bool
    pending_count: int
    read_only: bool
    page: int
    page_size: int
    scan_limit: int
    open_limit: int


class AdminTodoHandleResponse(BaseSchema):
    """手动兜底销项回执（Q8 幂等：`already` 区分首次/重复）。"""

    id: int
    handled: bool
    already: bool


class TodoCountsResponse(BaseSchema):
    """WM13 感知层聚合（键名即契约，前端徽标/Tab 直接消费；不可改名）。

    计数随角色裁剪（审计五类仅超管非零），故全部按键存在、值为 0 而不是缺键。
    """

    refund_pending: int
    withdrawal_pending: int
    transfer_pending: int
    transfer_expiring: int
    activity_batch_refund: int
    activity_orders_voided: int
    copy_damage_pending: int
    payment_anomaly: int
    order_pending_manual: int
    admin_total: int
    parent_unread: int
    activity_enroll_pending: int
    member_follow_up: int
    reservation_exception: int
    refund_review_timeout: int
    withdrawal_review_timeout: int
    circle_unliked: int
    pending_evaluation_followup: int
    deposit_settle_followup: int


class NotifyAdminItemResponse(BaseSchema):
    """通知记录行（管理端代家长视角；`created_at` 已格式化为 `YYYY-MM-DD HH:MM`）。"""

    id: int
    parent_name: str
    parent_id: int
    child_id: int | None
    scene: str
    category: str
    title: str
    content: str
    ref_type: str
    ref_id: str
    wechat_status: str
    wechat_error: str
    read: bool
    created_at: str


class WechatSubscribeStatsResponse(BaseSchema):
    """微信订阅通道成绩单（B-21）：通道开没开、模板配了几个、近 N 天各状态计数。

    `unauthorized` 是 43101（用户未订阅/已拒收）——**不是发送故障**，单列出来是为了判断
    "该修通道还是该修要授权的时机"；`template_missing` 是运营还没填模板 ID。
    """

    enabled: bool
    days: int
    total: int
    sent: int
    skipped: int
    failed: int
    queued: int
    unauthorized: int
    unauthorized_ratio: float
    template_missing: int
    templates_configured: int
    templates_total: int
    last_sent_at: str | None = None


class NotifyAdminListResponse(BaseSchema):
    """通知记录列表包裹（`unread`/`all_count` 是 Tab 计数，与 items 分页无关）。"""

    items: list[NotifyAdminItemResponse]
    total: int
    unread: int
    all_count: int
    page: int
    page_size: int


class NotifyReadStatusResponse(BaseSchema):
    """代家长标记已读/未读回执 + 全局口径计数（F1b/C37：Tab 计数以服务端为准）。"""

    id: int
    read: bool
    unread_count: int
    total: int


class TaskLastRunResponse(BaseSchema):
    """任务最近一次运行（从未运行 → `last_run = None`）。"""

    status: str
    processed: int
    error: str | None
    started_at: str


class TaskSpecItemResponse(BaseSchema):
    """定时任务看板一行：调度规格 + 最近运行 + 连续失败 + 手动触发是否允许。"""

    name: str
    display_name: str
    group: str
    interval_seconds: int
    cron_expr: str | None
    schedule_text: str
    last_run: TaskLastRunResponse | None
    consecutive_failures: int
    manual_allowed: bool


class TaskSpecsResponse(BaseSchema):
    items: list[TaskSpecItemResponse]


class TaskRunItemResponse(BaseSchema):
    """运行记录行（`recent_runs`，时间已格式化为 `YYYY-MM-DD HH:MM:SS`）。"""

    task_name: str
    status: str
    processed: int
    error: str | None
    started_at: str
    finished_at: str


class TaskRunsResponse(BaseSchema):
    items: list[TaskRunItemResponse]


class TaskRunResultResponse(BaseSchema):
    """手动触发任务回执——**三种分支键集不同**（`tasks/registry.run_task` 与
    `tasks/task_guard.run_with_task_lock`）：

    - success：`{task, display_name, status, processed}`
    - failed：`{task, display_name, status, error}`
    - skipped（仅自动触发）：`{task, display_name, status, reason}`

    故三个分支字段全部可空 + `response_model_exclude_unset=True`：没出现的键不出现在
    JSON 里，线上载荷与改造前逐字节一致（不能改成"补 null"，那是另一个契约）。
    """

    task: str
    display_name: str
    status: str
    processed: int | None = None
    error: str | None = None
    reason: str | None = None


class DeadLetterItemResponse(BaseSchema):
    """死信行（error/payload 在服务层已按 500 字符截断）。"""

    id: int
    event_type: str
    handler_name: str
    error: str
    payload: str
    retry_count: int
    create_time: str | None
    handled_at: str | None
    handled_by: int | None


class DeadLetterListResponse(BaseSchema):
    """死信看板分页包裹（`pending` = `handled_at IS NULL` 计数，徽标口径）。"""

    items: list[DeadLetterItemResponse]
    total: int
    pending: int
    page: int
    page_size: int


class DeadLetterHandleResponse(BaseSchema):
    """死信人工销项回执（幂等：`already_handled` 区分首次/重复）。"""

    id: int
    handled: bool
    already_handled: bool


class StaffResetPasswordResponse(BaseSchema):
    """重置员工密码回执（新密码只经响应体一次性下发，不落日志）。"""

    ok: bool


# ---------- 文件管理（2026-12-03，运维只读盘点 + 临时清理） ----------


class MediaCategoryStat(BaseSchema):
    key: str
    label: str
    files: int
    bytes: int


class MediaSizeStat(BaseSchema):
    files: int
    bytes: int


class MediaUploadsSummary(BaseSchema):
    files: int
    bytes: int
    categories: list[MediaCategoryStat]
    trash: MediaSizeStat
    tmp: MediaSizeStat


class MediaNamedItem(BaseSchema):
    name: str
    bytes: int
    mtime: str = ""


class MediaDistSummary(BaseSchema):
    files: int
    bytes: int
    backups: list[MediaNamedItem]


class MediaBackupsSummary(BaseSchema):
    root: str
    dirs: list[MediaNamedItem]
    full_dumps: list[MediaNamedItem]
    releases: list[MediaNamedItem]


class MediaDictionarySummary(BaseSchema):
    path: str
    bytes: int
    mtime: str = ""


class MediaLogsSummary(BaseSchema):
    path: str
    readable: bool
    files: int
    bytes: int


class MediaDiskSummary(BaseSchema):
    total: int
    used: int
    free: int


class MediaStorageResponse(BaseSchema):
    uploads: MediaUploadsSummary
    dist: MediaDistSummary
    backups: MediaBackupsSummary
    dictionary: MediaDictionarySummary
    logs: MediaLogsSummary
    disk: MediaDiskSummary


class MediaFileItemResponse(BaseSchema):
    rel_path: str
    name: str
    category: str
    category_label: str
    bytes: int
    mtime: str
    ext: str
    kind: str
    referenced: bool
    owner: str = ""
    owner_kind: str = ""
    previewable: bool
    trash_entry_id: int | None = None


class MediaFileListResponse(BaseSchema):
    items: list[MediaFileItemResponse]
    total: int
    page: int
    page_size: int


class MediaTmpCleanResponse(BaseSchema):
    removed: int
    bytes: int
    min_age_minutes: int


# ---------- 运维告警中心（F-04/B-07，2026-12-05）----------


class AlertItem(BaseSchema):
    """一条告警项（只读聚合结果）。`level` 只有 ok/warn/critical/unknown 四值。"""

    key: str = Field(
        description="机器键（disk/backup_full/backup_binlog/restore_check/alert_channel）"
    )
    label: str = Field(description="中文名")
    level: str = Field(description="ok / warn / critical / unknown")
    summary: str = Field(description="一句话现状（含关键数字）")
    detail: dict = Field(default_factory=dict, description="结构化明细（阈值/文件名/年龄等）")
    hint: str = Field("", description="处置建议（含与运维脚本的口径对照）")


class AlertStatusResponse(BaseSchema):
    """运维告警总览：磁盘 / 全量备份 / binlog / 恢复演练 / 告警脚本。"""

    checked_at: str
    overall: str = Field(description="所有项里最差的等级（ok < warn < critical；unknown 不算差）")
    items: list[AlertItem]
    disk_free_bytes: int
