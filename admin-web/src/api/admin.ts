// 管理端 API（类型由 openapi-typescript 从后端 OpenAPI 生成，禁止手写 — 宪法五-3）
import { ApiError, getToken, handleAuthStatus, mediaAuthQuery, request } from "./client";
import type { components } from "./schema";

export type AdminUser = components["schemas"]["AdminUserResponse"];
export type SystemConfig = components["schemas"]["SystemConfigResponse"];
export type AuditLog = components["schemas"]["AuditLogResponse"];
type LoginRequest = components["schemas"]["backend__domain__admin__schemas__LoginRequest"];
type SystemConfigUpdateRequest = components["schemas"]["SystemConfigUpdateRequest"];
type PaginatedAuditLogs = components["schemas"]["PaginatedResponse_AuditLogResponse_"];

export function apiLogin(body: LoginRequest): Promise<{ token: string; user: AdminUser }> {
  return request("/api/admin/login", { method: "POST", body: JSON.stringify(body) });
}

export function apiMe(): Promise<{ user: AdminUser; permissions: string[] }> {
  return request("/api/admin/me");
}

export function apiListConfigs(): Promise<SystemConfig[]> {
  return request("/api/admin/configs");
}

export function apiUpdateConfig(
  key: string,
  body: SystemConfigUpdateRequest
): Promise<SystemConfig> {
  return request(`/api/admin/configs/${key}`, { method: "PUT", body: JSON.stringify(body) });
}

// B-02：恢复默认值是独立动作（后端写 config.reset 审计，与"改值"可区分）
export function apiResetConfig(key: string): Promise<SystemConfig> {
  return request(`/api/admin/configs/${key}/reset`, { method: "POST" });
}

// ---------- B-11 门店与品牌（公开读接口：登录页在登录前就要显示馆名） ----------

export type WechatStats = components["schemas"]["WechatSubscribeStatsResponse"];

/** B-21：微信订阅通道成绩单（sent/skipped/failed/queued + 43101 占比 + 模板配置进度）。 */
export function apiGetWechatStats(days = 7): Promise<WechatStats> {
  return request(`/api/admin/notifications/wechat-stats?days=${days}`);
}

export type Brand = components["schemas"]["BrandResponse"];

/** 读品牌与门店信息（`GET /api/miniapp/brand`，无需登录，配置中心 60s 缓存）。 */
export function apiGetBrand(): Promise<Brand> {
  return request("/api/miniapp/brand");
}

// ---------- FEAT-091 服务器资源监控 ----------

export type SystemLive = components["schemas"]["SystemLiveResponse"];
export type SystemHistory = components["schemas"]["SystemHistoryResponse"];

export function apiSystemLive(): Promise<SystemLive> {
  return request("/api/admin/system/live");
}

/** 历史采样：`minutes` 优先（自定义区间 5–1440 分钟），否则按 `hours`（1–24）。 */
export function apiSystemHistory(hours = 24, minutes?: number): Promise<SystemHistory> {
  if (minutes !== undefined) {
    return request(`/api/admin/system/history?minutes=${Math.round(minutes)}`);
  }
  return request(`/api/admin/system/history?hours=${hours}`);
}

type StaffCreateRequest = components["schemas"]["StaffCreateRequest"];
type StaffStatusRequest = components["schemas"]["StaffStatusRequest"];
type StaffResetPasswordRequest = components["schemas"]["StaffResetPasswordRequest"];

export function apiListStaff(): Promise<AdminUser[]> {
  return request("/api/admin/staff");
}

export function apiCreateStaff(body: StaffCreateRequest): Promise<AdminUser> {
  return request("/api/admin/staff", { method: "POST", body: JSON.stringify(body) });
}

export function apiUpdateStaff(
  id: number,
  body: { display_name?: string; role?: string },
): Promise<AdminUser> {
  return request(`/api/admin/staff/${id}`, { method: "PUT", body: JSON.stringify(body) });
}

export function apiSetStaffStatus(id: number, status: number): Promise<AdminUser> {
  return request(`/api/admin/staff/${id}/status`, {
    method: "PUT",
    body: JSON.stringify({ status } satisfies StaffStatusRequest),
  });
}

export function apiResetStaffPassword(id: number, new_password: string): Promise<{ ok: boolean }> {
  return request(`/api/admin/staff/${id}/reset-password`, {
    method: "POST",
    body: JSON.stringify({ new_password } satisfies StaffResetPasswordRequest),
  });
}

export function apiListAuditLogs(params: {
  page: number;
  page_size: number;
  action?: string;
  target_type?: string;
  /** 批 274：按对象标识精确筛（孩子档案抽屉的"操作时间线"） */
  target_id?: string;
  /** 批 290A（P0-03）：按孩子聚合其关联对象审计（抽屉操作时间线） */
  child_id?: number;
  keyword?: string;
  /** ISO 8601（含边界）；后端按 created_at 过滤 */
  start?: string;
  end?: string;
}): Promise<PaginatedAuditLogs> {
  const query = new URLSearchParams({
    page: String(params.page),
    page_size: String(params.page_size),
  });
  if (params.action) query.set("action", params.action);
  if (params.target_type) query.set("target_type", params.target_type);
  if (params.target_id) query.set("target_id", params.target_id);
  if (params.child_id) query.set("child_id", String(params.child_id));
  if (params.keyword) query.set("keyword", params.keyword);
  if (params.start) query.set("start", params.start);
  if (params.end) query.set("end", params.end);
  return request(`/api/admin/audit-logs?${query.toString()}`);
}

export function apiDashboardOverview(): Promise<components["schemas"]["DashboardOverviewResponse"]> {
  return request("/api/admin/dashboard");
}

// ---------- WM11 通知中心 / 定时任务看板 / 导出 ----------

// B5-8b（2026-11-30）：以下类型**已收敛到契约**（后端补了 response_model，OpenAPI 有真形状）。
export type AdminNotification = components["schemas"]["NotifyAdminItemResponse"];
type NotifyAdminList = components["schemas"]["NotifyAdminListResponse"];
type NotifyReadStatus = components["schemas"]["NotifyReadStatusResponse"];

export function apiListNotifications(params: {
  page: number;
  page_size: number;
  category?: string;
  scene?: string;
  parent_name?: string;
  unread?: boolean;
  read?: boolean;
}): Promise<NotifyAdminList> {
  const query = new URLSearchParams({ page: String(params.page), page_size: String(params.page_size) });
  if (params.category) query.set("category", params.category);
  if (params.scene) query.set("scene", params.scene);
  if (params.parent_name) query.set("parent_name", params.parent_name);
  if (params.unread) query.set("unread", "true");
  if (params.read) query.set("read", "true");
  return request(`/api/admin/notifications?${query.toString()}`);
}

export function apiToggleNotificationRead(
  id: number,
  read: boolean,
  reason = ""
): Promise<NotifyReadStatus> {
  return request(`/api/admin/notifications/${id}/read-status`, {
    method: "POST",
    body: JSON.stringify({ read, reason }),
  });
}

// ---------- WM13 管理待办收件箱 ----------

// T20d：联动单灰态（退款/转让驱动，随退款自动推进，无操作按钮）＝响应里的 `linkage`。
type AdminInbox = components["schemas"]["AdminTodoInboxResponse"];
export type AdminInboxItem = components["schemas"]["AdminTodoItemResponse"];

export function apiListAdminInbox(params: {
  page: number;
  page_size: number;
  status_filter?: string;
  scene?: string;
  keyword?: string;
}): Promise<AdminInbox> {
  const query = new URLSearchParams({ page: String(params.page), page_size: String(params.page_size) });
  if (params.status_filter) query.set("status_filter", params.status_filter);
  if (params.scene) query.set("scene", params.scene);
  if (params.keyword) query.set("keyword", params.keyword);
  return request(`/api/admin/admin-notifications?${query.toString()}`);
}

export function apiHandleAdminInbox(
  id: number,
  reason: string
): Promise<components["schemas"]["AdminTodoHandleResponse"]> {
  return request(`/api/admin/admin-notifications/${id}/handle`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

// 键名与后端 `todo_counts` 一一对应（B5-8b 起由契约生成，注释见后端 `TodoCountsResponse`）。
export type TodoCounts = components["schemas"]["TodoCountsResponse"];

export function apiTodoCounts(): Promise<TodoCounts> {
  return request("/api/admin/todo-counts");
}

/** P2-21：`manual_allowed` = 本账号能否手动触发该任务（资金/系统组仅超管，判据同服务层强制点）；
 *  P10：`consecutive_failures` = 连续失败次数（看板标红用，一次成功会把 last_run 洗白）。 */
export type TaskSpecItem = components["schemas"]["TaskSpecItemResponse"];

export type TaskRunItem = components["schemas"]["TaskRunItemResponse"];
type TaskSpecs = components["schemas"]["TaskSpecsResponse"];
type TaskRuns = components["schemas"]["TaskRunsResponse"];
/** 手动触发回执：success/failed/skipped 三分支键集不同（契约里为可空 + 只输出已设置的键）。 */
type TaskRunResult = components["schemas"]["TaskRunResultResponse"];

export function apiTaskSpecs(): Promise<TaskSpecs> {
  return request("/api/admin/tasks");
}

export function apiTaskRuns(limit = 20): Promise<TaskRuns> {
  return request(`/api/admin/tasks/runs?limit=${limit}`);
}

export function apiRunTask(taskName: string): Promise<TaskRunResult> {
  return request(`/api/admin/tasks/${taskName}/run`, { method: "POST" });
}

// ---------- 死信看板（P2-1，2026-10-18 第七十八批） ----------
// 事件处理器重试后仍失败 = 跨域副作用（积分/词数/通知/审计）静默缺失；此前**没有任何读取面**。

export type DeadLetterItem = components["schemas"]["DeadLetterItemResponse"];
export type DeadLetterList = components["schemas"]["DeadLetterListResponse"];

export function apiDeadLetters(
  unresolvedOnly = false,
  page = 1,
  pageSize = 20
): Promise<DeadLetterList> {
  // P3 管理端族（2026-10-22）：原先把 page_size=20 写死在 URL 里 → 面板**无法翻页**
  // （后端 `/api/admin/dead-letters` 早已支持 page/page_size 并返回 total）。
  return request(
    `/api/admin/dead-letters?unresolved_only=${unresolvedOnly}&page=${page}&page_size=${pageSize}`
  );
}

export function apiHandleDeadLetter(
  id: number
): Promise<components["schemas"]["DeadLetterHandleResponse"]> {
  return request(`/api/admin/dead-letters/${id}/handle`, { method: "POST" });
}

// ---------- 媒体体检（docs/15 §二十二） ----------

export type MediaHealth = components["schemas"]["MediaHealthResponse"];
type MediaTrashRequest = components["schemas"]["MediaTrashRequest"];
export type MediaTrashResult = components["schemas"]["MediaTrashResponse"];
export type MediaCensus = components["schemas"]["MediaCensusResponse"];

/** 最新盘点报告 + 回收站统计（专员可看，只读）。 */
export function apiMediaHealth(): Promise<MediaHealth> {
  return request("/api/admin/media/health");
}

/** 把孤儿图移入回收站（**仅超管**；allOrphans=true 表示清当前全部孤儿）。 */
export function apiMediaTrash(
  reason: string,
  allOrphans = true,
  paths: string[] = []
): Promise<MediaTrashResult> {
  const body: MediaTrashRequest = { reason, all_orphans: allOrphans, paths };
  return request("/api/admin/media/trash", { method: "POST", body: JSON.stringify(body) });
}

/** 从回收站还原（**仅超管**）。 */
// ---------- 文件管理（2026-12-03）：只读盘点 + 预览 + 临时清理 ----------

export type MediaStorage = components["schemas"]["MediaStorageResponse"];
export type MediaFileItem = components["schemas"]["MediaFileItemResponse"];
export type MediaFileList = components["schemas"]["MediaFileListResponse"];

/** 服务器文件总览（业务媒体/回收站/临时/前端产物/备份/词典/磁盘）。 */
/** 运维告警总览（F-04/B-07，只读）：磁盘 / 全量备份 / binlog / 恢复演练 / 告警脚本。 */
export function apiAlertStatus(): Promise<components["schemas"]["AlertStatusResponse"]> {
  return request("/api/admin/alerts/status");
}

export function apiMediaStorage(): Promise<MediaStorage> {
  return request("/api/admin/media/storage");
}

/** 业务媒体文件列表（带"谁在用"与孤儿筛选）。 */
export function apiMediaFiles(params: {
  category?: string;
  keyword?: string;
  status?: string;
  page?: number;
  page_size?: number;
}): Promise<MediaFileList> {
  const q = new URLSearchParams();
  if (params.category) q.set("category", params.category);
  if (params.keyword) q.set("keyword", params.keyword);
  if (params.status) q.set("status", params.status);
  q.set("page", String(params.page ?? 1));
  q.set("page_size", String(params.page_size ?? 50));
  return request(`/api/admin/media/files?${q.toString()}`);
}

/** 清理超龄转码临时文件（**仅超管**）。 */
export function apiMediaTmpClean(): Promise<components["schemas"]["MediaTmpCleanResponse"]> {
  return request("/api/admin/media/tmp/clean", { method: "POST" });
}

/** 预览/下载 URL（媒体端点用 ?ticket= 鉴权：<img>/<audio> 带不了 Authorization 头）。 */
export function apiMediaAdminFileUrl(path: string, download = false): string {
  // 2026-12-09（审计 P1-08 第二阶段）：票据优先，无票据才回退长期 token（兼容期）
  const q = new URLSearchParams(mediaAuthQuery({ path }));
  if (download) q.set("download", "1");
  return `/api/admin/media/file?${q.toString()}`;
}

export function apiMediaRestore(entryId: number): Promise<components["schemas"]["MediaRestoreResponse"]> {
  return request(`/api/admin/media/trash/${entryId}/restore`, { method: "POST" });
}

/** 清空回收站（**仅超管**；永久删除，但删除前仍复检引用，被引用的条目会自动还原）。 */
export function apiMediaEmptyTrash(
  reason: string
): Promise<components["schemas"]["MediaEmptyTrashResponse"]> {
  return request("/api/admin/media/trash/empty", {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export type DashboardCharts = components["schemas"]["DashboardChartsResponse"];

/** 仪表盘图形区数据（2026-09-21）：近 N 天借还趋势 / 热门书 TOP / 会员构成。 */
export function apiDashboardCharts(days = 14, top = 5): Promise<DashboardCharts> {
  return request(`/api/admin/dashboard/charts?days=${days}&top=${top}`);
}

export async function downloadExcel(
  path: string,
  filename: string,
  query = ""
): Promise<void> {
  const token = getToken();
  const target = query ? `${path}?${query}` : path;
  const res = await fetch(target, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  handleAuthStatus(res.status);
  if (!res.ok) throw new ApiError(res.status, ((await res.json().catch(() => ({}))) as { detail?: string }).detail ?? "导出失败");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

// Q8（2026-12-05）：审计导出接受与列表同名同义的筛选；不传参数 = 全量（旧行为）
export function apiExportAuditLogs(params?: {
  action?: string;
  target_type?: string;
  keyword?: string;
  start?: string;
  end?: string;
}): Promise<void> {
  const query = new URLSearchParams();
  if (params?.action) query.set("action", params.action);
  if (params?.target_type) query.set("target_type", params.target_type);
  if (params?.keyword) query.set("keyword", params.keyword);
  if (params?.start) query.set("start", params.start);
  if (params?.end) query.set("end", params.end);
  // 路径保持字面量（路由审计按函数体内首个接口串比对端点，注释里不要写接口前缀）
  return downloadExcel("/api/admin/audit-logs/export", "audit-logs.xlsx", query.toString());
}

export function apiExportDashboard(): Promise<void> {
  return downloadExcel("/api/admin/dashboard/export", "dashboard.xlsx");
}

export function apiExportNotifications(): Promise<void> {
  return downloadExcel("/api/admin/notifications/export", "notifications.xlsx");
}

// ---------- 支付对账（WM12-B，docs/09 WM12-B） ----------

export type PaymentReconcileDiff = components["schemas"]["PaymentReconcileDiff"];
export type PaymentReconcileReport = components["schemas"]["PaymentReconcileReport"];
export type PaymentReconcileRun = components["schemas"]["PaymentReconcileRunResponse"];

/** 最近几轮对账报告（专员可读：账对不对是公开看板）。 */
export function apiPaymentReconciliations(limit = 10): Promise<{ items: PaymentReconcileReport[] }> {
  return request(`/api/admin/payments/reconciliations?limit=${limit}`);
}

/** 手动跑一轮对账（**仅超管**）：本地一致性审计 + 微信账单比对（真通道时）。 */
export function apiRunReconcile(billDate = "", withWechat = true): Promise<PaymentReconcileRun> {
  return request("/api/admin/payments/reconcile", {
    method: "POST",
    body: JSON.stringify({ bill_date: billDate, with_wechat: withWechat }),
  });
}


// ---------- 我的筛选视图（批 279） ----------

export type SavedView = components["schemas"]["SavedViewResponse"];

export function apiListSavedViews(pageKey: string): Promise<SavedView[]> {
  return request(`/api/admin/saved-views?page_key=${encodeURIComponent(pageKey)}`);
}

export function apiCreateSavedView(body: {
  page_key: string;
  name: string;
  params: Record<string, unknown>;
  is_default?: boolean;
}): Promise<SavedView> {
  return request("/api/admin/saved-views", { method: "POST", body: JSON.stringify(body) });
}

export function apiUpdateSavedView(
  id: number,
  body: { name?: string; params?: Record<string, unknown>; is_default?: boolean },
): Promise<SavedView> {
  return request(`/api/admin/saved-views/${id}`, { method: "PUT", body: JSON.stringify(body) });
}

export function apiDeleteSavedView(id: number): Promise<{ id: number; deleted: boolean }> {
  return request(`/api/admin/saved-views/${id}`, { method: "DELETE" });
}
