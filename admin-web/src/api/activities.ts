// activities API（WM9：发布/取消/报名/签到/退款审核）
import { ListResult, mediaAuthQuery, request, requestList } from "./client";

// B5-8b（2026-11-30）：响应类型**已收敛到契约**（后端补了 response_model）。
// 本地保留的只有两类：① 请求体类型；② 前端**派生**容器（契约里没有等价 schema，见各条注释）。
import type { components } from "./schema";

export type ActivityItem = components["schemas"]["ActivityAdminItemResponse"];

// 派生，不入契约：本类型是**两个端点响应的并集**——报名行（`ActivityEnrollmentAdminItemResponse`）
// 与活动退款待审行（`ActivityRefundPendingItemResponse`）字段不同，而页面共用一张表渲染
// （`activity_title`/`amount`/`reason` 只有退款待审行有；`id` 在两类行里分别指 enrollment id）。
export interface EnrollmentItem {
  id?: number;
  enrollment_id?: number;
  activity_id: number;
  child_id: number;
  child_name?: string;
  status: string;
  ticket_code: string;
  checked_in_at: string | null;
  created_at: string;
  activity_title?: string;
  amount?: string;
  reason?: string;
}

// 派生，不入契约：前端**请求体**容器（B5-8b 只管 200 响应；请求 schema 收敛另批做）。
// 与契约 `ActivityCreateRequest` 的差别只在 `fee`：前端按 number 送，后端按 Decimal 收。
export interface CreateActivityBody {
  title: string;
  activity_type: string;
  start_at: string;
  end_at?: string | null;
  location: string;
  max_quota: number;
  fee: number;
  description?: string;
  member_only?: boolean;
  enroll_deadline?: string;
}

/** 详情 = 列表行 + 建档时间 + 报名计数（已缴费待参加 / 待收款 / 已签到）+ 编辑态图文块。
 *  `quota_used` 含待收款（后端 ACTIVE_STATUSES 口径）。
 *  `detail_blocks` 的块类型是宽松 `string`——进编辑器前过 `toEditableBlocks`（见下）。 */
export type ActivityDetail = components["schemas"]["ActivityAdminDetailResponse"];

// P2-44：管理端活动列表后端硬上限 200——返回上限元信息，页面据此提示"可能还有更多"。
export function apiListActivities(params?: {
  status?: string;
  keyword?: string;
  activity_type?: string;
  series_id?: number;
}): Promise<ListResult<ActivityItem[]>> {
  const ps = new URLSearchParams();
  if (params?.status) ps.set("status", params.status);
  if (params?.keyword) ps.set("keyword", params.keyword);
  if (params?.activity_type) ps.set("activity_type", params.activity_type);
  if (params?.series_id) ps.set("series_id", String(params.series_id));
  const qs = ps.toString();
  return requestList(`/api/admin/activities${qs ? `?${qs}` : ""}`);
}

export function apiCreateActivity(body: CreateActivityBody): Promise<{ id: number }> {
  return request("/api/admin/activities", { method: "POST", body: JSON.stringify(body) });
}

export function apiCancelActivity(id: number): Promise<{
  refund_pending: number; cancelled: number;
}> {
  return request(`/api/admin/activities/${id}/cancel`, { method: "POST" });
}

// 批 313：删除活动（无报名记录才可删；封面/图文配图一并清理）
export function apiDeleteActivity(
  id: number,
): Promise<components["schemas"]["ActivityDeleteResponse"]> {
  return request(`/api/admin/activities/${id}`, { method: "DELETE" });
}

export function apiListEnrollments(activityId: number): Promise<EnrollmentItem[]> {
  return request(`/api/admin/activities/${activityId}/enrollments`);
}

/** PRD §9.2.1 门店连扫：回执要能当场确认"签的是谁、哪场活动"。 */
export type SigninResult = components["schemas"]["ActivitySigninResponse"];

export function apiSignin(ticketCode: string): Promise<SigninResult> {
  return request("/api/admin/activity-signin", {
    method: "POST", body: JSON.stringify({ ticket_code: ticketCode }),
  });
}

export function apiReviewActivityRefund(
  enrollmentId: number, approve: boolean, remark: string,
): Promise<{ enrollment_id: number; status: string }> {
  return request(`/api/admin/activity-refunds/${enrollmentId}/review`, {
    method: "POST", body: JSON.stringify({ approve, remark }),
  });
}

// T45（FEAT-082）：详情/编辑/封面上传
export function apiGetActivityDetail(id: number): Promise<ActivityDetail> {
  return request(`/api/admin/activities/${id}`);
}

export function apiUpdateActivity(
  id: number,
  body: Partial<{
    title: string; start_at: string; end_at?: string | null; location: string; max_quota: number;
    fee: number; description: string; member_only: boolean;
    // W6-D5（第十轮 P2）：必须允许 `null`——清空「报名截止」要送**显式 null**
    // （后端 `model_dump(exclude_unset=True)` 只对"出现在 payload 里的键"赋值）；
    // 类型上禁 null 会逼调用方送 `undefined` → JSON.stringify 丢键 → 清空静默不生效。
    enroll_deadline?: string | null;
  }>,
): Promise<{ id: number; title: string; status: string }> {
  return request(`/api/admin/activities/${id}`, { method: "PUT", body: JSON.stringify(body) });
}

export function apiUploadActivityCover(id: number, file: File): Promise<{ cover_path: string }> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/admin/activities/${id}/cover`, { method: "POST", body: fd });
}

export function activityCoverUrl(id: number): string {
  // 2026-12-08 审计 P1-08：<img> 不能带头 → 10 分钟媒体票据优先（拿不到回退 token）
  const qs = mediaAuthQuery();
  return `/api/admin/activities/${id}/cover-media${qs ? `?${qs}` : ""}`;
}

// ---------- 图文详情（2026-09-20 客户需求「像公众号一样」）----------

// 派生，不入契约：编辑器写入侧的块类型（契约里的 `DetailBlock` 是宽松 `string`——
// 转过去会削掉 "paragraph" | "image" 的字面量约束，编辑器的穷举分支就失去类型保护）。
export interface DetailBlock {
  type: "paragraph" | "image";
  text?: string | null;
  path?: string | null;
  caption?: string | null;
}

/** 服务端回显的块（`paragraph` 带 text；`image` 带 token 的 image_url + caption）。 */
export type DetailBlockView = components["schemas"]["ActivityDetailBlockResponse"];

/** 服务端块 → 编辑器块（B5-8b）。
 *
 *  为什么需要这一步：契约里块的 `type` 是宽松 `string`（同一模型还要覆盖编辑器写入侧），
 *  而编辑器状态是 `"paragraph" | "image"` 字面量联合（穷举分支靠它）。服务端写入时
 *  `_validate_detail_blocks` 只放行这两种类型，故这里的收窄是**由写入校验保证的不变量**，
 *  不是猜测——保留字面量约束的同时把契约类型接进来。 */
export function toEditableBlocks(blocks: DetailBlockView[]): DetailBlock[] {
  return blocks as DetailBlock[];
}

/** 图文详情全量覆盖写（顺序即展示顺序）。独立端点：活动开始后仍可编辑（纯展示字段）。 */
export function apiSaveDetailBlocks(
  id: number,
  blocks: DetailBlock[],
): Promise<{ id: number; blocks: DetailBlockView[] }> {
  return request(`/api/admin/activities/${id}/detail-blocks`, {
    method: "PUT",
    body: JSON.stringify({ blocks }),
  });
}

/** 上传一张图文配图，返回相对路径（把它塞进 image 块）。 */
export function apiUploadDetailImage(id: number, file: File): Promise<{ path: string; url: string }> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/admin/activities/${id}/detail-images`, { method: "POST", body: fd });
}

/** 管理端预览配图（<img> 不带 Authorization → query token；走**管理端**端点，
 *  因为 miniapp 那个要家长 token——管理端只有管理员 token）。 */
export function activityDetailImageUrl(id: number, name: string): string {
  const qs = mediaAuthQuery({ name });
  return `/api/admin/activities/${id}/detail-image?${qs}`;
}

/** 从相对路径取文件名（端点只接受 basename）。 */
export function detailImageName(path: string): string {
  return path.split("/").pop() || path;
}

// ---------- 常驻活动（批 308：每周固定 + 自动生成未来 8 周场次）----------

export type ActivitySeriesItem = components["schemas"]["ActivitySeriesItemResponse"];
export type ActivitySeriesMutation = components["schemas"]["ActivitySeriesMutationResponse"];

/** 常驻规则新建/编辑请求体（前端按 number 送 fee；时间字段送 HH:mm / YYYY-MM-DD）。 */
export interface ActivitySeriesBody {
  title: string;
  activity_type: string;
  weekday: number;
  start_time: string;
  duration_minutes: number;
  first_date: string;
  end_date?: string | null;
  location: string;
  max_quota: number;
  fee: number;
  enroll_rule: string;
  member_only?: boolean;
  enroll_deadline_hours_before: number;
  description?: string;
}

export function apiListActivitySeries(): Promise<ListResult<ActivitySeriesItem[]>> {
  return requestList("/api/admin/activity-series");
}

export function apiCreateActivitySeries(body: ActivitySeriesBody): Promise<ActivitySeriesMutation> {
  return request("/api/admin/activity-series", { method: "POST", body: JSON.stringify(body) });
}

export function apiUpdateActivitySeries(
  id: number,
  body: Partial<ActivitySeriesBody>,
): Promise<ActivitySeriesMutation> {
  return request(`/api/admin/activity-series/${id}`, {
    method: "PUT", body: JSON.stringify(body),
  });
}

export function apiPauseActivitySeries(id: number): Promise<ActivitySeriesMutation> {
  return request(`/api/admin/activity-series/${id}/pause`, { method: "POST" });
}

export function apiResumeActivitySeries(id: number): Promise<ActivitySeriesMutation> {
  return request(`/api/admin/activity-series/${id}/resume`, { method: "POST" });
}

export function apiUploadActivitySeriesCover(
  id: number, file: File,
): Promise<{ id: number; cover_path: string | null }> {
  const fd = new FormData();
  fd.append("file", file);
  return request(`/api/admin/activity-series/${id}/cover`, { method: "POST", body: fd });
}

export function activitySeriesCoverUrl(id: number): string {
  const qs = mediaAuthQuery();
  return `/api/admin/activity-series/${id}/cover-media${qs ? `?${qs}` : ""}`;
}

/** 批 317：访客报名行（仅 99 元亲子活动手机号登记）。 */
export type VisitorEnrollmentItem =
  components["schemas"]["ActivityVisitorEnrollmentAdminItemResponse"];

export function apiListVisitorEnrollments(activityId: number): Promise<VisitorEnrollmentItem[]> {
  return request(`/api/admin/activities/${activityId}/visitor-enrollments`);
}

export function apiVisitorSignin(
  activityId: number,
  visitorId: number,
): Promise<components["schemas"]["ActivityVisitorSigninResponse"]> {
  return request(
    `/api/admin/activities/${activityId}/visitor-enrollments/${visitorId}/signin`,
    { method: "POST" },
  );
}

export function apiCancelVisitorEnrollment(
  activityId: number,
  visitorId: number,
): Promise<components["schemas"]["ActivityVisitorCancelResponse"]> {
  return request(
    `/api/admin/activities/${activityId}/visitor-enrollments/${visitorId}/cancel`,
    { method: "POST" },
  );
}
