// billing/deposits API
import { downloadExcel } from "./admin";
import { request } from "./client";
import type { components } from "./schema";

export type Deposit = components["schemas"]["DepositResponse"];
export type DepositLedger = components["schemas"]["DepositLedgerResponse"];
type PaginatedDeposits = components["schemas"]["PaginatedResponse_DepositResponse_"];

export function apiListDeposits(params: { page: number; page_size: number; status?: string; keyword?: string; child_id?: number }): Promise<PaginatedDeposits> {
  const q = new URLSearchParams({ page: String(params.page), page_size: String(params.page_size) });
  if (params.status) q.set("status", params.status);
  if (params.keyword) q.set("keyword", params.keyword);
  if (params.child_id) q.set("child_id", String(params.child_id));
  return request(`/api/admin/deposits?${q.toString()}`);
}

export function apiGetDeposit(childId: number): Promise<Deposit | null> {
  return request(`/api/admin/deposits/children/${childId}`);
}

export function apiGetDepositLedgers(childId: number): Promise<DepositLedger[]> {
  return request(`/api/admin/deposits/children/${childId}/ledgers`);
}

export function apiCreateDepositOrder(childId: number): Promise<{ order_id: number; order_no: string; amount: string; status: string }> {
  return request(`/api/admin/deposits/children/${childId}/orders`, { method: "POST" });
}

export function apiCreateSupplementOrder(childId: number): Promise<{ order_id: number; order_no: string; amount: string; status: string }> {
  return request(`/api/admin/deposits/children/${childId}/supplement-orders`, { method: "POST" });
}

export function apiDeductDeposit(
  childId: number,
  body: { amount: string; reason: string; copy_id?: number; client_request_id: string },
): Promise<Deposit> {
  return request(`/api/admin/deposits/children/${childId}/deduct`, { method: "POST", body: JSON.stringify(body) });
}

/** X-03（2026-12-10）：超管重新发起押金退款（退款被拒/终态后的唯一出口）。
 *  原因必填并进审计；服务端会拦"已有进行中押金退款单"。 */
export function apiReissueDepositRefund(
  childId: number, reason: string,
): Promise<{ id: number; status: string; amount: string; child_id: number }> {
  return request(`/api/admin/children/${childId}/deposit-refund/reissue`, {
    method: "POST", body: JSON.stringify({ reason }),
  });
}

/** X-21（批 289）：押金台账导出（双工作表：管理台账 + 监护人可读版）。 */
export function apiExportDepositLedgers(params: {
  keyword?: string;
  child_id?: number;
  status?: string;
  entry_type?: string;
  date_from?: string;
  date_to?: string;
} = {}): Promise<void> {
  const q = new URLSearchParams();
  if (params.keyword) q.set("keyword", params.keyword);
  if (params.child_id) q.set("child_id", String(params.child_id));
  if (params.status) q.set("status", params.status);
  if (params.entry_type) q.set("entry_type", params.entry_type);
  if (params.date_from) q.set("date_from", params.date_from);
  if (params.date_to) q.set("date_to", params.date_to);
  return downloadExcel("/api/admin/deposits/ledgers/export", "deposit-ledgers.xlsx", q.toString());
}
