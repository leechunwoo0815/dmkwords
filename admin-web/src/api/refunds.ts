// refunds API（WM10：退款/退会/转让审核 + 评估报告）
import { ListResult, request, requestList } from "./client";

// B5-8b（2026-11-30）：类型**已收敛到契约**（后端补了 response_model）。
import type { components } from "./schema";

/** WM12-B：`refund_channel` = 执行时走微信原路退回（wechat）还是线下打款登记（offline）；
 *  `out_refund_no` = 商户退款单号（线上原路退款的幂等键）；WM12-C：`gateway_unknown_at`
 *  非空 = 网关结果未知，禁止重提，先「查单」确认。
 *  `order_no`/`order_type`/`pay_method` 只在有关联订单时出现在响应里（押金退款无订单）。 */
export type RefundRequestItem = components["schemas"]["RefundRequestAdminItemResponse"];
/** R4：`source` = 联动判定（refund_linked/transfer_linked ≠ normal）。 */
export type WithdrawalItem = components["schemas"]["WithdrawalAdminItemResponse"];
export type TransferItem = components["schemas"]["TransferAdminItemResponse"];

// P2-44：三个台账都是"最近 N 条"硬上限（200）——计数键名即台账名（refund/withdrawal/transfer）。
export type RefundCenterCounts = components["schemas"]["RefundCenterCountsResponse"];

/** P1-7：退款中心三个台账的按状态计数（服务端分页后徽标必须来自后端，不能只数本页）。 */
export function apiRefundCenterCounts(): Promise<RefundCenterCounts> {
  return request("/api/admin/refund-center/counts");
}

function pageQs(page?: number, pageSize?: number): string {
  const ps = new URLSearchParams();
  if (page) ps.set("page", String(page));
  if (pageSize) ps.set("page_size", String(pageSize));
  return ps.toString();
}

export function apiListRefunds(
  status?: string, page?: number, pageSize?: number,
): Promise<ListResult<RefundRequestItem[]>> {
  const ps = new URLSearchParams();
  if (status) ps.set("status", status);
  const q = pageQs(page, pageSize);
  const qs = [ps.toString(), q].filter(Boolean).join("&");
  return requestList(`/api/admin/refund-requests${qs ? `?${qs}` : ""}`);
}

export function apiReviewRefund(
  id: number, approve: boolean, remark: string,
): Promise<{ id: number; status: string }> {
  return request(`/api/admin/refund-requests/${id}/review`, {
    method: "POST", body: JSON.stringify({ approve, remark }),
  });
}

export function apiExecuteRefund(
  id: number, success: boolean, remark: string, manualOverride = false,
): Promise<{ id: number; status: string }> {
  return request(`/api/admin/refund-requests/${id}/execute`, {
    method: "POST",
    body: JSON.stringify({ success, remark, manual_override: manualOverride }),
  });
}

/** WM12-C（审查 P0-1）：退款查单——未知态（网关超时）确认微信侧结果后才允许重试。 */
export function apiQueryRefundGateway(
  id: number
): Promise<components["schemas"]["RefundQueryGatewayResponse"]> {
  return request(`/api/admin/refund-requests/${id}/query-gateway`, { method: "POST" });
}

export function apiListWithdrawals(
  status?: string, page?: number, pageSize?: number,
): Promise<ListResult<WithdrawalItem[]>> {
  const ps = new URLSearchParams();
  if (status) ps.set("status", status);
  const q = pageQs(page, pageSize);
  const qs = [ps.toString(), q].filter(Boolean).join("&");
  return requestList(`/api/admin/withdrawals${qs ? `?${qs}` : ""}`);
}

export function apiReviewWithdrawal(
  id: number, approve: boolean, remark: string,
): Promise<{ id: number; status: string }> {
  return request(`/api/admin/withdrawals/${id}/review`, {
    method: "POST", body: JSON.stringify({ approve, remark }),
  });
}

export type SettlePreviewItem = components["schemas"]["SettlePreviewItemResponse"];
export type SettlePreview = components["schemas"]["SettlePreviewResponse"];

export function apiSettlePreview(id: number): Promise<SettlePreview> {
  return request(`/api/admin/withdrawals/${id}/settle-preview`);
}

export function apiListTransfers(
  status?: string, page?: number, pageSize?: number,
): Promise<ListResult<TransferItem[]>> {
  const ps = new URLSearchParams();
  if (status) ps.set("status", status);
  const q = pageQs(page, pageSize);
  const qs = [ps.toString(), q].filter(Boolean).join("&");
  return requestList(`/api/admin/transfers${qs ? `?${qs}` : ""}`);
}

export function apiReviewTransfer(
  id: number, approve: boolean, remark: string,
): Promise<{ id: number; status: string }> {
  return request(`/api/admin/transfers/${id}/review`, {
    method: "POST", body: JSON.stringify({ approve, remark }),
  });
}

/** X-04（2026-12-10）：废弃「执行失败」的押金退款单（钱没出去 → 押金按余额复位）。
 *  仅押金类 + `failed` 可废弃；原因必填并进审计。 */
export function apiAbandonRefund(
  id: number, reason: string,
): Promise<{ id: number; status: string }> {
  return request(`/api/admin/refund-requests/${id}/abandon`, {
    method: "POST", body: JSON.stringify({ reason }),
  });
}
