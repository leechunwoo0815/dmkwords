// growth API（WM7：成长档案/测验重置/积分调整/等级重算）
import { request } from "./client";

// B5-8b（2026-11-30）：类型**已收敛到契约**（后端补了 response_model）。
import type { components } from "./schema";

export type GrowthSummary = components["schemas"]["GrowthSummaryResponse"];
export type WordsLedgerItem = components["schemas"]["WordsLedgerItemResponse"];
export type PointLedgerItem = components["schemas"]["PointLedgerItemResponse"];
/** P2-16：`total_questions` = 那次作答的卷面题量快照（「最高分」的分母，原先前端硬编码 5）。 */
export type QuizOverviewItem = components["schemas"]["QuizOverviewItemResponse"];
export type ChildGrowth = components["schemas"]["ChildGrowthResponse"];

export function apiGetChildGrowth(childId: number): Promise<ChildGrowth> {
  return request(`/api/admin/children/${childId}/growth`);
}

export function apiResetQuizAttempts(body: {
  child_id: number; book_id: number; reason: string;
}): Promise<components["schemas"]["ResetAttemptsResponse"]> {
  return request("/api/admin/quiz/attempts/reset", { method: "POST", body: JSON.stringify(body) });
}

export function apiAdjustPoints(childId: number, body: {
  points: number; reason: string;
}): Promise<components["schemas"]["AdjustPointsResponse"]> {
  return request(`/api/admin/children/${childId}/points/adjust`, {
    method: "POST", body: JSON.stringify(body),
  });
}

export function apiRecalcLevels(): Promise<components["schemas"]["RecalcLevelsResponse"]> {
  return request("/api/admin/growth/levels/recalc", { method: "POST" });
}

export function apiCheckMilestones(
  childId: number
): Promise<components["schemas"]["MilestoneCheckResponse"]> {
  return request(`/api/admin/children/${childId}/milestones/check`, { method: "POST" });
}

/** 报告图数据（比前端旧手写版多一个 `english_name`——后端一直返回，旧类型漏声明了）。 */
export type ReportData = components["schemas"]["ReportDataResponse"];
export type ReportGenerateResult = components["schemas"]["ReportGenerateResponse"];

export function apiGenerateReport(childId: number, kind: string): Promise<ReportGenerateResult> {
  return request(`/api/admin/children/${childId}/reports/${kind}/generate`, { method: "POST" });
}
