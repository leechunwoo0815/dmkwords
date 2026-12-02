// identity/members 域 API
import { request } from "./client";
import type { components } from "./schema";

export type Child = components["schemas"]["ChildWithParentResponse"];
export type Order = components["schemas"]["OrderResponse"];
type PaginatedChildren = components["schemas"]["PaginatedResponse_ChildWithParentResponse_"];
type PaginatedOrders = components["schemas"]["PaginatedResponse_OrderResponse_"];

export function apiListChildren(params: {
  page: number; page_size: number; keyword?: string; status?: string;
  /** 第一百九十五批：会员待办视图（与 attention-counts 同一语义） */
  expiring_days?: number; missing_profile?: boolean;
}): Promise<PaginatedChildren> {
  const q = new URLSearchParams({ page: String(params.page), page_size: String(params.page_size) });
  if (params.keyword) q.set("keyword", params.keyword);
  if (params.status) q.set("status", params.status);
  if (params.expiring_days) q.set("expiring_days", String(params.expiring_days));
  if (params.missing_profile) q.set("missing_profile", "true");
  return request(`/api/admin/members/children?${q.toString()}`);
}

/** 会员待办徽标（第一百九十五批）：待评估 / 7 天内到期 / 资料缺失。 */
export type AttentionCounts = components["schemas"]["ChildrenAttentionCountsResponse"];

export function apiChildrenAttentionCounts(): Promise<AttentionCounts> {
  return request("/api/admin/members/children/attention-counts");
}

export type Parent = components["schemas"]["ParentResponse"];
export type ParentRow = components["schemas"]["ParentWithStatsResponse"];
export type PaginatedParents = components["schemas"]["PaginatedResponse_ParentWithStatsResponse_"];
export type OrderCounts = {
  total: number; pending_payment: number; pending_manual_confirm: number;
  paid: number; cancelled: number; refunded: number;
};

export function apiGetChild(childId: number): Promise<Child> {
  return request(`/api/admin/members/children/${childId}`);
}

export function apiCreateParent(body: { name: string; phone: string; remark?: string }): Promise<Parent> {
  return request("/api/admin/members/parents", { method: "POST", body: JSON.stringify(body) });
}

export function apiSearchParents(keyword: string): Promise<Parent[]> {
  return request(`/api/admin/members/parents?keyword=${encodeURIComponent(keyword)}`);
}

export function apiOrderCounts(): Promise<OrderCounts> {
  return request("/api/admin/orders/counts");
}

export function apiCreateChild(parentId: number, body: {
  name: string; english_name?: string; gender?: number; birthday?: string; grade?: string;
  /** WM15-R3：系统内置头像 id（AVATAR_IDS 白名单，后端校验） */
  avatar?: string;
}): Promise<{ id: number }> {
  return request(`/api/admin/members/parents/${parentId}/children`, { method: "POST", body: JSON.stringify(body) });
}

export function apiListOrders(params: {
  page: number; page_size: number; status?: string; keyword?: string; order_by?: string;
}): Promise<PaginatedOrders> {
  const q = new URLSearchParams({ page: String(params.page), page_size: String(params.page_size) });
  if (params.status) q.set("status", params.status);
  if (params.keyword) q.set("keyword", params.keyword);
  if (params.order_by) q.set("order_by", params.order_by);
  return request(`/api/admin/orders?${q.toString()}`);
}

export function apiCreateOrder(body: { child_id: number; order_type: string; remark?: string }): Promise<Order> {
  return request("/api/admin/orders", { method: "POST", body: JSON.stringify(body) });
}

export function apiConfirmPayment(orderId: number, body: { pay_method: string; remark?: string }): Promise<Order> {
  return request(`/api/admin/orders/${orderId}/confirm-payment`, { method: "POST", body: JSON.stringify(body) });
}

export function apiCancelOrder(orderId: number): Promise<Order> {
  return request(`/api/admin/orders/${orderId}/cancel`, { method: "POST" });
}

export function apiRefundOrder(orderId: number, remark: string): Promise<{ id: number; status: string }> {
  return request(`/api/admin/orders/${orderId}/refund`, {
    method: "POST", body: JSON.stringify({ remark }),
  });
}

/** S2（2026-12-01）：订单只读流水时间线（下单 → 收款 → 退款申请 → 审批 → 执行 → 押金联动）。 */
export type OrderTimeline = components["schemas"]["OrderTimelineResponse"];
export type OrderTimelineEvent = components["schemas"]["OrderTimelineEvent"];

export function apiOrderTimeline(orderId: number): Promise<OrderTimeline> {
  return request(`/api/admin/orders/${orderId}/timeline`);
}

// C13：观察期 → 待评估（馆员手动标记，留痕）
export function apiMarkPendingEvaluation(childId: number, reason: string): Promise<Child> {
  return request(`/api/admin/members/children/${childId}/mark-pending-evaluation`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function apiUpdateChild(
  childId: number,
  body: {
    name?: string; english_name?: string; gender?: number;
    /** `null` = 显式清空（后端按 `model_fields_set` 区分"没传"与"传了 null"） */
    birthday?: string | null; grade?: string; ar_level?: string;
    /** WM15-R3：内置头像 id；空串=清空回默认 */
    avatar?: string;
  },
): Promise<Child> {
  return request(`/api/admin/members/children/${childId}`, {
    method: "PUT",
    body: JSON.stringify(body),
  });
}

// WM3-B1 家长/孩子编辑+删除（订单守卫）
export function apiListParentsPage(params: {
  page: number; page_size: number; keyword?: string;
}): Promise<PaginatedParents> {
  const q = new URLSearchParams({ page: String(params.page), page_size: String(params.page_size) });
  if (params.keyword) q.set("keyword", params.keyword);
  return request(`/api/admin/members/parents-page?${q.toString()}`);
}

export function apiUpdateParent(
  parentId: number,
  body: { name?: string; phone?: string; remark?: string },
): Promise<Parent> {
  return request(`/api/admin/members/parents/${parentId}`, {
    method: "PATCH",
    body: JSON.stringify(body),
  });
}

export function apiDeleteParent(parentId: number): Promise<{ id: number; deleted: boolean }> {
  return request(`/api/admin/members/parents/${parentId}`, { method: "DELETE" });
}

export function apiDeleteChild(childId: number): Promise<{ id: number; deleted: boolean }> {
  return request(`/api/admin/members/children/${childId}`, { method: "DELETE" });
}
// WM3-B2 收款凭证（两步式：先传凭证拿 path，确认收款端点已落库）
export function apiUploadVoucher(orderId: number, fd: FormData): Promise<{ id: number; order_no: string; voucher_path: string }> {
  return request(`/api/admin/orders/${orderId}/voucher`, { method: "POST", body: fd });
}

export function apiVoucherUrl(orderId: number): string {
  const token = localStorage.getItem("dmkwords_admin_token");
  const q = new URLSearchParams();
  if (token) q.set("token", token);
  const qs = q.toString();
  return `/api/admin/members/orders/${orderId}/voucher-image${qs ? `?${qs}` : ""}`;
}

// C13：评估通过转正（创建年费订单，收款确认后转正式会员）
export function apiEvaluateApprove(childId: number, reason: string): Promise<Order> {
  return request(`/api/admin/members/children/${childId}/evaluate-approve`, {
    method: "POST", body: JSON.stringify({ reason }),
  });
}
