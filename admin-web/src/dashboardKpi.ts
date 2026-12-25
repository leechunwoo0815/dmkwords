// admin-web/src/dashboardKpi.ts — KPI 磁贴与真实比例条规则（171 批从 Dashboard.tsx 抽出）
//
// 168 批口径：只有"有真实分母"的磁贴才画比例条（17 块里 8 块），其余不编造。
// 抽成纯函数便于单测（tests/dashboardKpi.test.ts）防止比例语义回归。

import type { components } from "./api/schema";

export type Overview = components["schemas"]["DashboardOverviewResponse"];

/** 经营看板格子（valueKey 对应 DashboardOverviewResponse 字段） */
export const BUSINESS_CELLS: { label: string; unit: string; valueKey: string }[] = [
  { label: "总藏书量", unit: "本", valueKey: "copy_total" },
  // 批 314：在馆含预约锁定（预约≠借走；只有实际借出 copy_borrowed 才减少在馆）
  { label: "在馆（含预约）/ 借出", unit: "本", valueKey: "copy_available_borrowed" },
  // B-44（复审批）：预约锁定单列；批 314 起是「在馆（含预约）」的子集（所以标「其中」不重复相加）
  { label: "其中：预约锁定", unit: "本", valueKey: "copy_reserved" },
  { label: "维护 / 遗失", unit: "本", valueKey: "copy_maint_lost" },
  { label: "今日借出", unit: "本", valueKey: "today_borrowed" },
  { label: "今日归还", unit: "本", valueKey: "today_returned" },
  { label: "当前逾期", unit: "本", valueKey: "overdue_active" },
  // B-20（2026-12-05）：金额与到期项。金额后端给的是两位小数字符串（不是 float）
  { label: "今日到期", unit: "本", valueKey: "due_today_count" },
  { label: "今日实收", unit: "元", valueKey: "today_received_amount" },
  { label: "待收款", unit: "元", valueKey: "pending_receivable_amount" },
  // X-12 / B-40（2026-12-06 终审）：字段语义是**欠家长的钱**（可用押金余额，含在途退款），
  // 不是"店里收到的押金"——标签按业务口径写，避免新员工误读为收入。
  { label: "押金待退（欠家长）", unit: "元", valueKey: "deposit_balance_total" },
  { label: "会员总数", unit: "人", valueKey: "member_total" },
  { label: "待评估", unit: "人", valueKey: "pending_evaluation_count" },
  { label: "本周新增会员", unit: "人", valueKey: "member_new_week" },
  { label: "30 天内到期会员", unit: "人", valueKey: "expiring_members_30d" },
  { label: "续借率", unit: "%", valueKey: "renew_rate" },
  { label: "退会率", unit: "%", valueKey: "withdrawal_rate" },
  { label: "测验通过率", unit: "%", valueKey: "quiz_pass_rate" },
  { label: "里程碑达成", unit: "人", valueKey: "milestone_count" },
  { label: "近期活动报名", unit: "人次", valueKey: "activity_enroll_recent" },
  { label: "30 天零借出", unit: "种", valueKey: "idle_30d_books" },
];

/**
 * KPI 下钻映射（B-20）：**只列目标页真的能筛出这批数据的格子**。
 * 「今日实收」「待收款」「30 天零借出」故意不在表里——管理端没有订单台账页、
 * 也没有"零借出"筛选；给了跳转也筛不出来，等于假装能下钻。
 */
export const KPI_ROUTE: Record<string, string> = {
  copy_total: "/books",
  copy_available_borrowed: "/books",
  copy_maint_lost: "/books",
  today_borrowed: "/circulation",
  today_returned: "/circulation",
  overdue_active: "/circulation",
  due_today_count: "/circulation",
  deposit_balance_total: "/deposits",
  member_total: "/members",
  pending_evaluation_count: "/members",
  member_new_week: "/members",
  expiring_members_30d: "/members",
};

/** 在馆（含预约锁定）= 可借在馆 + 预约锁定（批 314：预约不等于借出，在馆数不能因此减少）。 */
export function inLibraryCopies(o: { copy_available?: number | null; copy_reserved?: number | null }): number {
  return (o.copy_available ?? 0) + (o.copy_reserved ?? 0);
}

export function cellValue(o: Overview | null, key: string): number | string | null {
  if (!o) return null;
  // B-39（复审批）：今日实收是**毛额**（退款不抵扣），退款笔数单列——否则"收 500 又退 500"
  // 净额 0 也显示 500，看不出退款规模。
  if (key === "today_received_amount") {
    const rec = o as unknown as Record<string, string | number | undefined>;
    const gross = (rec.today_received_amount as string | undefined) ?? "0.00";
    const refunded = (rec.today_refund_settled_count as number | undefined) ?? 0;
    const refundedAmount = (rec.today_refund_settled_amount as string | undefined) ?? "0.00";
    // B-46（复审批）：只给笔数判断不出净额（1 笔可能 100 也可能 5000）→ 笔数 + 金额一起给
    return refunded > 0 ? `${gross}（今日退款 ${refunded} 笔 / ${refundedAmount} 元）` : gross;
  }
  if (key === "copy_available_borrowed") return `${inLibraryCopies(o)} / ${o.copy_borrowed ?? 0}`;
  if (key === "copy_maint_lost") return `${o.copy_maintenance} / ${o.copy_lost}`;
  // X-12：总额已含在途退款（`refunding`）；运营仍要能一眼看到"多少正在退"，
  // 否则退款单被卡住时只看到总额不变、找不到卡点。
  if (key === "deposit_balance_total") {
    const rec = o as unknown as Record<string, string | undefined>;
    const total = rec.deposit_balance_total ?? "0.00";
    const refunding = rec.deposit_refunding_amount ?? "0.00";
    return Number(refunding) > 0 ? `${total}（在途退款 ${refunding}）` : total;
  }
  const raw = (o as unknown as Record<string, number | null | undefined>)[key] ?? null;
  return raw;
}

/** KPI 磁贴底部比例条：只用真实比例，取不到就不画（不编造同比/目标值）。 */
export const KPI_RATIO: Record<string, (o: Overview) => number | null> = {
  copy_total: (o) => ((o.copy_total ?? 0) > 0 ? inLibraryCopies(o) / (o.copy_total ?? 1) : null),
  copy_available_borrowed: (o) => {
    const inLibrary = inLibraryCopies(o);
    const base = inLibrary + (o.copy_borrowed ?? 0);
    return base > 0 ? inLibrary / base : null;
  },
  overdue_active: (o) =>
    (o.copy_borrowed ?? 0) > 0 ? Math.min(1, (o.overdue_active ?? 0) / (o.copy_borrowed ?? 1)) : null,
  pending_evaluation_count: (o) =>
    (o.member_total ?? 0) > 0 ? Math.min(1, (o.pending_evaluation_count ?? 0) / (o.member_total ?? 1)) : null,
  member_new_week: (o) =>
    (o.member_total ?? 0) > 0 ? Math.min(1, (o.member_new_week ?? 0) / (o.member_total ?? 1)) : null,
  renew_rate: (o) => (o.renew_rate ?? 0) / 100,
  withdrawal_rate: (o) => (o.withdrawal_rate ?? 0) / 100,
  quiz_pass_rate: (o) => (o.quiz_pass_rate ?? 0) / 100,
};

/** 需要被看见的值：逾期 >0 标红、待评估 >0 标黄（其余中性）。 */
export function kpiTone(key: string, o: Overview): "default" | "warning" | "danger" | "success" {
  if (key === "overdue_active" && (o.overdue_active ?? 0) > 0) return "danger";
  if (key === "pending_evaluation_count" && (o.pending_evaluation_count ?? 0) > 0) return "warning";
  return "default";
}
