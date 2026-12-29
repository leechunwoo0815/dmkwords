# backend/domain/admin/router.py — 管理端 API（Router 只做注入与调用，无业务逻辑）
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from backend.common.base_schema import PaginatedResponse
from backend.database import get_db
from backend.domain.admin.dead_letter_service import DeadLetterService
from backend.domain.admin.export_audit import record_export
from backend.domain.admin.models import AdminUser
from backend.domain.admin.monitor_service import SystemMonitorService
from backend.domain.admin.saved_view_schemas import (
    SavedViewCreateRequest,
    SavedViewDeleteResponse,
    SavedViewResponse,
    SavedViewUpdateRequest,
)
from backend.domain.admin.schemas import (
    AdminNotificationHandleRequest,
    AdminTodoHandleResponse,
    AdminTodoInboxResponse,
    AdminUserResponse,
    AlertStatusResponse,
    AuditLogResponse,
    DashboardChartsResponse,
    DashboardOverviewResponse,
    DeadLetterHandleResponse,
    DeadLetterListResponse,
    LoginRequest,
    LoginResponse,
    MediaEmptyTrashRequest,
    MediaEmptyTrashResponse,
    MediaFileListResponse,
    MediaHealthResponse,
    MediaRestoreResponse,
    MediaStorageResponse,
    MediaTicketResponse,
    MediaTmpCleanResponse,
    MediaTrashRequest,
    MediaTrashResponse,
    MeResponse,
    NotificationReadStatusRequest,
    NotifyAdminListResponse,
    NotifyReadStatusResponse,
    StaffCreateRequest,
    StaffResetPasswordRequest,
    StaffResetPasswordResponse,
    StaffStatusRequest,
    StaffUpdateRequest,
    SystemConfigResponse,
    SystemConfigUpdateRequest,
    SystemHistoryResponse,
    SystemLiveResponse,
    TaskRunResultResponse,
    TaskRunsResponse,
    TaskSpecsResponse,
    TodoCountsResponse,
    WechatSubscribeStatsResponse,
)
from backend.domain.admin.service import (
    AuditExportService,
    AuditService,
    AuthService,
    ConfigService,
    DashboardExportService,
    DashboardService,
    NotifyAdminService,
    StaffService,
    TaskAdminService,
    permissions_for_role,
)
from backend.domain.reading.playback_trace_service import PlaybackTraceService
from backend.domain.reading.schemas import PlaybackTraceResponse
from backend.middleware.admin_auth import get_current_admin
from backend.middleware.admin_rbac import (
    require_perm,
    require_perm_or_query_token,
    require_super_admin,
)
from backend.middleware.rate_limit import rate_limit

router = APIRouter(tags=["admin"])


@router.post("/login", response_model=LoginResponse, dependencies=[Depends(rate_limit(5, 60))])
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """后台登录。B-03（2026-12-04）：失败也写审计，`ip` 与限流同一套取值口径
    （默认只信传输层，`TRUSTED_PROXY_COUNT>0` 才读 XFF 右起第 N 段）。"""
    from backend.middleware.rate_limit import _client_ip

    token, user = AuthService(db).login(body.username, body.password, ip=_client_ip(request))
    return LoginResponse(
        token=token,
        user=AdminUserResponse.model_validate(user),
    )


@router.get("/me", response_model=MeResponse)
def me(admin: AdminUser = Depends(get_current_admin)):
    return MeResponse(
        user=AdminUserResponse.model_validate(admin),
        permissions=permissions_for_role(admin.role),
    )


@router.post("/media-ticket", response_model=MediaTicketResponse)
def create_media_ticket(admin: AdminUser = Depends(get_current_admin)):
    """签发 10 分钟媒体票据（替代把 720h 的 admin JWT 拼进 `<img src>`）。

    票据只认 `type=media_ticket`，媒体端点之外一律按"非管理端凭证"拒绝；
    管理员退出登录后 `gen` 变化即刻失效。`?token=` 双通道保留到全部切换完成。
    """
    from backend.middleware.admin_auth import MEDIA_TICKET_TTL_SECONDS, issue_media_ticket

    return MediaTicketResponse(
        ticket=issue_media_ticket(admin), expires_in=MEDIA_TICKET_TTL_SECONDS
    )


@router.get("/configs", response_model=list[SystemConfigResponse])
def list_configs(
    admin: AdminUser = Depends(require_perm("config.view")),
    db: Session = Depends(get_db),
):
    return [SystemConfigResponse.model_validate(c) for c in ConfigService(db).list_configs()]


@router.put("/configs/{key}", response_model=SystemConfigResponse)
def update_config(
    key: str,
    body: SystemConfigUpdateRequest,
    admin: AdminUser = Depends(require_perm("config.update")),
    db: Session = Depends(get_db),
):
    config = ConfigService(db).update_config(admin, key, body.value, body.reason)
    return SystemConfigResponse.model_validate(config)


@router.post("/configs/{key}/reset", response_model=SystemConfigResponse)
def reset_config(
    key: str,
    admin: AdminUser = Depends(require_perm("config.update")),
    db: Session = Depends(get_db),
):
    """恢复默认值（B-02）：独立审计动作 `config.reset`，与"运营改值"可区分。"""
    config = ConfigService(db).reset_config(admin, key)
    return SystemConfigResponse.model_validate(config)


# ---------- FEAT-091 服务器资源监控（只读；B-09 运维面统一 ops.view，仅超管） ----------


@router.get("/system/live", response_model=SystemLiveResponse)
def system_live(
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """实时快照（服务端缓存 3 秒）；页面 10 秒轮询。"""
    return SystemLiveResponse.model_validate(SystemMonitorService(db).live())


@router.get("/system/history", response_model=SystemHistoryResponse)
def system_history(
    hours: int = Query(24, ge=1, le=24, description="回看小时数，最大 24（传 minutes 时忽略）"),
    minutes: int | None = Query(
        None, ge=5, le=1440, description="回看分钟窗口（5–1440，自定义区间用；优先于 hours）"
    ),
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """回看历史（粒度按时长自适应 60/120/300 秒）；服务端缓存 60 秒。

    2026-12-02：新增 `minutes` 支持任意窗口（45 分钟/2 小时/18 小时），前端「自定义区间」用它；
    不传则退回 `hours`（1–24），既有行为不变。响应带 `window_minutes` 作为窗口唯一口径。
    """
    return SystemHistoryResponse.model_validate(
        SystemMonitorService(db).history(hours, minutes=minutes)
    )


@router.get("/audit-logs", response_model=PaginatedResponse[AuditLogResponse])
def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    actor_id: int | None = Query(None),
    action: str | None = Query(None),
    target_type: str | None = Query(None, description="对象类型（order/child/refund_request…）"),
    target_id: str | None = Query(None, max_length=64, description="对象标识（如孩子/订单 id）"),
    child_id: int | None = Query(None, ge=1, description="按孩子聚合其关联对象审计（时间线）"),
    keyword: str | None = Query(None, max_length=100, description="操作人/对象标识/原因 模糊"),
    start: str | None = Query(None, description="起始时间 ISO（含）"),
    end: str | None = Query(None, description="结束时间 ISO（含）"),
    admin: AdminUser = Depends(require_perm("audit.view")),
    db: Session = Depends(get_db),
):
    """审计列表（B-04 2026-12-04：补对象类型 / 关键词 / 时间范围——此前只能按人和动作筛）。

    时间串的解析在 `AuditService`（Router 零异常处理纪律）。
    """
    items, total = AuditService(db).list_logs(
        page,
        page_size,
        actor_id,
        action,
        target_type=target_type or None,
        keyword=keyword or None,
        start=start or None,
        end=end or None,
        target_id=target_id or None,
        child_id=child_id,
    )
    return PaginatedResponse[AuditLogResponse].create(
        items=[AuditLogResponse.model_validate(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/playback-traces", response_model=list[PlaybackTraceResponse])
def list_playback_traces(
    session_id: str | None = Query(None, max_length=64),
    book_id: int | None = Query(None, ge=1),
    child_id: int | None = Query(None, ge=1),
    parent_id: int | None = Query(None, ge=1),
    tag: str | None = Query(None, max_length=64),
    limit: int | None = Query(None, ge=1, le=5000),
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """播放诊断轨迹查询（批 325/326；仅排障只读，超管 `ops.view`）。

    `session_id` 有值时按客户端时间/seq 正序返回完整时序（默认最多 5000 条，避免 300 条
    静默截断正常长会话）；无 `session_id` 时按最新写入倒序默认取 300 条。
    """
    rows = PlaybackTraceService(db).query(
        session_id=session_id or None,
        book_id=book_id,
        child_id=child_id,
        parent_id=parent_id,
        tag=tag or None,
        limit=limit,
    )
    return [PlaybackTraceResponse.model_validate(r) for r in rows]


@router.get("/dashboard/charts", response_model=DashboardChartsResponse)
def dashboard_charts(
    # 第九轮 C 批 sweep 复核（2026-10-23）：本端点**不属"无界参数"族**，已**撤销**加边界的改法——
    # 服务层 `DashboardChartsService.charts` 首行就 clamp（days 3..60 / top 1..10），并有守护用例
    # `test_dashboard_charts_days_clamped`（判据是"越界自动收敛、不因传怪值报错"）。
    # 加 `Query(ge/le)` 会把越界值变成 422，与既有设计（且上限值不同）冲突——门禁实证后回退。
    days: int = 14,
    top: int = 5,
    fresh: bool = Query(False, description="true=跳过 60s 缓存，强制重算（并清 overview 缓存）"),
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """仪表盘图形区聚合（2026-09-21）：近 N 天借还趋势 / 近 30 天热门书 TOP / 会员构成。

    与 `/dashboard` 分开：图形区可独立刷新（投屏时 60s 轮询），不必连带拉待办与配置变更。
    """
    from backend.domain.admin.charts_service import DashboardChartsService

    return DashboardChartsService(db).charts(days=days, top=top, fresh=fresh)


@router.get("/dashboard", response_model=DashboardOverviewResponse)
def dashboard_overview(
    fresh: bool = Query(False, description="true=跳过 30s 缓存，强制重算"),
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    return DashboardOverviewResponse.model_validate(DashboardService(db).overview(fresh=fresh))


# ---------- WM11 通知中心 / 定时任务看板 / 导出 ----------


@router.get("/admin-notifications", response_model=AdminTodoInboxResponse)
def list_admin_notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    status_filter: str | None = Query(None),
    scene: str | None = Query(None),
    keyword: str | None = Query(None),
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """WM13 管理待办收件箱（显示态实时算；S2：非超管返回空数据不 403）。"""
    from backend.domain.admin.todo_service import AdminTodoService

    return AdminTodoService(db).list_inbox(
        page,
        page_size,
        status_filter=status_filter,
        scene=scene,
        keyword=keyword,
        viewer_is_super=(admin.role == AdminUser.ROLE_SUPER_ADMIN),
    )


@router.post(
    "/admin-notifications/{notification_id}/handle", response_model=AdminTodoHandleResponse
)
def handle_admin_notification(
    notification_id: int,
    body: AdminNotificationHandleRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """WM13 手动兜底标记已处理（S4：reason 必填 + publish_audit 留痕；Q8 幂等）。"""
    from backend.domain.admin.todo_service import AdminTodoService

    return AdminTodoService(db).handle(notification_id, admin, body.reason)


@router.get("/todo-counts", response_model=TodoCountsResponse)
def todo_counts(
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """WM13 感知层聚合（Q9 权限粒度：审计五类仅超管；order_pending_manual 跟 member.manage）。"""
    from backend.domain.admin.todo_service import AdminTodoService

    return AdminTodoService(db).todo_counts(admin)


@router.get("/notifications", response_model=NotifyAdminListResponse)
def list_notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    category: str | None = Query(None),
    scene: str | None = Query(None),
    parent_name: str | None = Query(None),
    unread: bool | None = Query(None),
    read: bool | None = Query(None),
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    items, total, unread_count, all_count = NotifyAdminService(db).list_notifications(
        page, page_size, category, scene, parent_name, unread, read
    )
    return {
        "items": items,
        "total": total,
        "unread": unread_count,
        "all_count": all_count,
        "page": page,
        "page_size": page_size,
    }


@router.post(
    "/notifications/{notification_id}/read-status", response_model=NotifyReadStatusResponse
)
def toggle_notification_read(
    notification_id: int,
    body: NotificationReadStatusRequest,
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """管理端代家长标记已读/未读（运营介入，审计留痕）。"""
    return NotifyAdminService(db).toggle_read(admin, notification_id, body.read, body.reason)


@router.get("/notifications/wechat-stats", response_model=WechatSubscribeStatsResponse)
def wechat_subscribe_stats(
    days: int = Query(7, ge=1, le=90, description="统计窗口（天）"),
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """微信订阅通道成绩单（B-21）：sent/skipped/failed/queued + 43101 占比 + 模板配置进度。

    通道开关由 Settings 决定（服务层不读全局配置，便于用例注入）；
    **未配置模板时这里会如实显示 0/N**，不会假装通道可用。
    """
    from backend.config import get_settings

    stats = NotifyAdminService(db).wechat_stats(days=days)
    stats["enabled"] = bool(get_settings().WECHAT_SUBSCRIBE_ENABLED)
    return WechatSubscribeStatsResponse.model_validate(stats)


@router.get("/notifications/export")
def export_notifications(
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    from fastapi.responses import StreamingResponse

    content = NotifyAdminService(db).export_excel(admin=admin)
    record_export(db, admin, "notification.export_admin", "notifications", content)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="notifications.xlsx"'},
    )


@router.get("/tasks", response_model=TaskSpecsResponse)
def task_specs(
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    # P2-21（2026-10-17 第六十九批）：带 admin 进去 → 每条带 `manual_allowed`（看板据此禁按钮）
    return {"items": TaskAdminService(db).specs(admin)}


@router.get("/dead-letters", response_model=DeadLetterListResponse)
def dead_letters(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    unresolved_only: bool = False,
    # X-28（2026-12-06 终审）：死信是运维面（含重放/销项），不是普通看板读——
    # B-09 只拆了文件管理那一半，这里补上。
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """死信看板（P2-1，2026-10-18）：事件处理器重试后仍失败的兜底队列。

    此前**没有任何读取面**（`dead_letters` 只写不读）——跨域副作用（积分/词数/通知/审计）失败
    等于静默数据缺失。这里给运营/超管一个"看得见 + 能销项"的入口（与任务看板同权限）。
    """
    return DeadLetterService(db).list(
        page=page, page_size=page_size, unresolved_only=unresolved_only
    )


@router.post("/dead-letters/{dead_letter_id}/handle", response_model=DeadLetterHandleResponse)
def handle_dead_letter(
    dead_letter_id: int,
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """死信人工销项（幂等；留审计 `dead_letter.handle`）。"""
    return DeadLetterService(db).handle(dead_letter_id, admin)


@router.get("/tasks/runs", response_model=TaskRunsResponse)
def task_runs(
    limit: int = Query(20, ge=1, le=100),
    # X-28 裁定：运行日志是只读诊断面，不涉及资金/写操作 → 维持 dashboard.view
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    return {"items": TaskAdminService(db).recent_runs(limit)}


@router.post(
    "/tasks/{task_name}/run",
    response_model=TaskRunResultResponse,
    response_model_exclude_unset=True,
)
def task_run(
    task_name: str,
    # X-28 裁定（2026-12-06）：任务触发**不整体上收**——`TaskAdminService.run` 已有
    # "资金/系统组仅超管"的守卫，专员可跑每日运维任务（B-09 的产品口径）；
    # 真正越权的是"死信销项"与"运行日志"，那两个已改挂 ops.view。
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    from backend.common.exceptions import NotFoundError

    if task_name not in {s["name"] for s in TaskAdminService(db).specs()}:
        raise NotFoundError(f"任务不存在: {task_name}")
    return TaskAdminService(db).run(task_name, manual=True, admin=admin)


@router.get("/audit-logs/export")
def export_audit_logs(
    action: str | None = None,
    target_type: str | None = None,
    keyword: str | None = None,
    start: str | None = None,
    end: str | None = None,
    admin: AdminUser = Depends(require_perm("audit.view")),
    db: Session = Depends(get_db),
):
    """审计导出（Q8，2026-12-05）：接受与列表**同名同义**的筛选，文件末附导出人/时间页脚。"""
    from fastapi.responses import StreamingResponse

    from backend.domain.admin.export_audit import parse_iso_datetime

    content = AuditExportService(db).export_excel(
        admin=admin,
        action=action,
        target_type=target_type,
        keyword=keyword,
        start=parse_iso_datetime(start),
        end=parse_iso_datetime(end),
    )
    record_export(db, admin, "audit.export", "audit_log", content)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="audit-logs.xlsx"'},
    )


@router.get("/dashboard/export")
def export_dashboard(
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    from fastapi.responses import StreamingResponse

    content = DashboardExportService(db).export_excel(admin=admin)
    record_export(db, admin, "dashboard.export", "dashboard", content)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="dashboard.xlsx"'},
    )


# ---------- 员工管理（WM1 §11.1：超管账号/角色/密码） ----------


@router.get("/staff", response_model=list[AdminUserResponse])
def staff_list(
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    return StaffService(db).list()


@router.post("/staff", response_model=AdminUserResponse)
def staff_create(
    body: StaffCreateRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    return StaffService(db).create(
        admin, body.username, body.password, body.display_name, body.role
    )


@router.put("/staff/{user_id}", response_model=AdminUserResponse)
def staff_update(
    user_id: int,
    body: StaffUpdateRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    return StaffService(db).update(admin, user_id, body.display_name, body.role)


@router.put("/staff/{user_id}/status", response_model=AdminUserResponse)
def staff_status(
    user_id: int,
    body: StaffStatusRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    return StaffService(db).set_status(admin, user_id, body.status)


@router.post("/staff/{user_id}/reset-password", response_model=StaffResetPasswordResponse)
def staff_reset_password(
    user_id: int,
    body: StaffResetPasswordRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    StaffService(db).reset_password(admin, user_id, body.new_password)
    return {"ok": True}


# ---------- 媒体体检（docs/15 §二十二；G6 第一步 + 第二步） ----------
# 批 285（七维 P2）：查看权限从 dashboard.view 收到 ops.view（B-09 运维面：报告含回收站路径/
# 操作人）；移入回收站 / 还原 = 仅超管（require_super_admin）。业务规则与五道防线全在 Service。


@router.get("/media/health", response_model=MediaHealthResponse)
def media_health(
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """最新一份盘点报告 + 回收站统计（只读，不改任何文件）。"""
    from backend.domain.admin.media_service import MediaHealthService

    return MediaHealthResponse.model_validate(MediaHealthService(db).overview())


@router.post("/media/trash", response_model=MediaTrashResponse)
def media_trash(
    body: MediaTrashRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """把孤儿图移入回收站（**仅超管**；只移动不物理删除，可还原）。"""
    from backend.domain.admin.media_service import MediaHealthService

    return MediaTrashResponse.model_validate(
        MediaHealthService(db).trash(body.paths, admin, body.reason, all_orphans=body.all_orphans)
    )


@router.post("/media/trash/{entry_id}/restore", response_model=MediaRestoreResponse)
def media_restore(
    entry_id: int,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """从回收站还原（**仅超管**；原位置被占用时拒绝，不覆盖）。"""
    from backend.domain.admin.media_service import MediaHealthService

    return MediaRestoreResponse.model_validate(MediaHealthService(db).restore(entry_id, admin))


# ---------- 文件管理（2026-12-03）：只读盘点 + 预览 + 临时文件清理 ----------
# 查看 = ops.view（**仅超管**，B-09 2026-12-04：运维面不再随 dashboard.view 发放）；
# 清理临时文件 = 仅超管。**没有任何删除在用文件的入口**（有意）。


@router.get("/alerts/status", response_model=AlertStatusResponse)
def alerts_status(
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """运维告警总览（**只读**）：磁盘水位 / 全量备份新鲜度 / binlog / 恢复演练 / 告警脚本。

    外部审查 F-04/B-07：三条告警只推企业微信，管理端看不到状态。阈值与 `scripts/disk_alert.sh`、
    `backup_status.sh` 同口径（26h / 2h / 85%）；webhook 在 cron 行内注入，应用读不到 → 该项恒为
    「未知」并在 hint 里写明，不假装知道。
    """
    from backend.domain.admin.alert_service import AlertStatusService

    return AlertStatusResponse.model_validate(AlertStatusService(db).status())


@router.get("/media/storage", response_model=MediaStorageResponse)
def media_storage(
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """服务器文件总览：业务媒体分类 / 回收站 / 临时文件 / 前端产物 / 备份 / 词典 / 磁盘。"""
    from backend.domain.admin.file_manager_service import FileManagerService

    return MediaStorageResponse.model_validate(FileManagerService(db).storage_overview())


@router.get("/media/files", response_model=MediaFileListResponse)
def media_files(
    category: str = Query("", max_length=32, description="分类 key；空=全部业务媒体"),
    keyword: str = Query("", max_length=100),
    status: str = Query("", pattern="^(|in_use|orphan)$", description="in_use / orphan"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    admin: AdminUser = Depends(require_perm("ops.view")),
    db: Session = Depends(get_db),
):
    """业务媒体文件列表（uploads 内；带"谁在用"标注与孤儿筛选）。"""
    from backend.domain.admin.file_manager_service import FileManagerService

    return MediaFileListResponse.model_validate(
        FileManagerService(db).list_files(
            category=category,
            keyword=keyword,
            status=status,
            page=page,
            page_size=page_size,
        )
    )


@router.get("/media/file")
def media_file(
    path: str,
    download: bool = False,
    admin: AdminUser = Depends(require_perm_or_query_token("ops.view")),
    db: Session = Depends(get_db),
):
    """预览/下载业务媒体（只允许 uploads 内的相对路径；token 或 Bearer 均可）。

    B-01（2026-12-04，外部审查唯一 P0）：
    - **补权限码**：此前只要 admin JWT 有效就下发（任何 staff 都能取），现挂 `ops.view`；
    - **补受保护目录判据**：`voucher/`（收款凭证）、`observation/`（评估报告图）、`.trash/`
      （回收站）对**非超管一律 404**——这些目录各有带归属校验的专用端点；回收站内容只有
      运维（超管）在还原前需要看清；
    - **补解析后路径判定**：原先用 `norm_rel(path)` 判、却下发 `abspath`——`cover/../voucher/x.jpg`
      解析后仍在 uploads 内（`is_within` 放行），于是可借业务目录名绕进保护目录。口径与
      `/api/admin/uploads/{path}`（2026-10-12 修过的同一类绕过）一致，仍只有
      `backend/common/media_paths.py` 一份。
    """
    import mimetypes
    import os

    from fastapi.responses import FileResponse

    from backend.common.exceptions import NotFoundError
    from backend.common.media_paths import is_protected, is_trash_path, is_within, norm_rel
    from backend.config import get_settings

    root = os.path.abspath(get_settings().UPLOADS_DIR)
    full = os.path.abspath(os.path.join(root, norm_rel(path)))
    resolved_rel = os.path.relpath(full, root).replace(os.sep, "/") if is_within(root, full) else ""
    blocked = (
        not resolved_rel
        or not is_within(root, full)
        or norm_rel(resolved_rel) != resolved_rel  # 归一化后不一致 = 含 `..`/反斜杠/前导斜杠
    )
    if not blocked and (is_trash_path(resolved_rel) or is_protected(resolved_rel)):
        blocked = admin.role != AdminUser.ROLE_SUPER_ADMIN
    if blocked or not os.path.isfile(full):
        raise NotFoundError("文件不存在")
    media_type = mimetypes.guess_type(full)[0] or "application/octet-stream"
    if download:
        return FileResponse(full, media_type=media_type, filename=os.path.basename(full))
    return FileResponse(full, media_type=media_type)


@router.post("/media/tmp/clean", response_model=MediaTmpCleanResponse)
def media_tmp_clean(
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """清理 `uploads/.tmp-upload` 里超龄的转码临时文件（只删该目录、只删文件）。"""
    from backend.domain.admin.file_manager_service import FileManagerService

    return MediaTmpCleanResponse.model_validate(FileManagerService(db).clean_tmp(admin))


@router.post("/media/trash/empty", response_model=MediaEmptyTrashResponse)
def media_empty_trash(
    body: MediaEmptyTrashRequest,
    admin: AdminUser = Depends(require_super_admin()),
    db: Session = Depends(get_db),
):
    """清空回收站（**仅超管**）：跳过 30 天等待期永久删除，但**复检闸门照跑**——
    仍被数据库引用的条目会被当场救回原位（见响应里的 `restored`），不会删掉。"""
    from backend.domain.admin.media_service import MediaHealthService

    return MediaEmptyTrashResponse.model_validate(
        MediaHealthService(db).empty_trash(admin, body.reason)
    )


# ---------- 我的筛选视图（批 279） ----------


@router.get("/saved-views", response_model=list[SavedViewResponse])
def list_saved_views(
    page_key: str = Query(..., description="books / orders / children"),
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """当前账号在某页面的筛选视图（彼此不可见）。"""
    from backend.domain.admin.saved_view_service import list_views, view_payload

    return [view_payload(row) for row in list_views(db, admin.id, page_key)]


@router.post("/saved-views", response_model=SavedViewResponse)
def create_saved_view(
    body: SavedViewCreateRequest,
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """保存当前筛选为视图（同页面内名称唯一；可设为进入页面自动应用）。"""
    from backend.domain.admin.saved_view_service import create_view, view_payload

    row = create_view(db, admin, body.page_key, body.name, body.params, body.is_default)
    return view_payload(row)


@router.put("/saved-views/{view_id}", response_model=SavedViewResponse)
def update_saved_view(
    view_id: int,
    body: SavedViewUpdateRequest,
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """改名 / 覆盖参数 / 设为默认（默认在页面内唯一）。"""
    from backend.domain.admin.saved_view_service import update_view, view_payload

    row = update_view(
        db,
        admin,
        view_id,
        name=body.name,
        params=body.params,
        is_default=body.is_default,
    )
    return view_payload(row)


@router.delete("/saved-views/{view_id}", response_model=SavedViewDeleteResponse)
def delete_saved_view(
    view_id: int,
    admin: AdminUser = Depends(require_perm("dashboard.view")),
    db: Session = Depends(get_db),
):
    """删除自己的视图（软删）。"""
    from backend.domain.admin.saved_view_service import delete_view

    delete_view(db, admin, view_id)
    return SavedViewDeleteResponse(id=view_id)
