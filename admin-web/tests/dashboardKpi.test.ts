// admin-web/tests/dashboardKpi.test.ts — KPI 比例条与语义色判据（P2-4 防回归）
//
// 168 批口径：只有"有真实分母"的磁贴才画比例条（14 个业务磁贴里 8 个有）；
// 其余不编造同比/目标值。运行：cd admin-web && pnpm test:ui
// B-20（2026-12-05）：格子增至 20 个（加 3 个金额格 + 今日到期/30 天内到期会员/30 天零借出），
// 但**比例条仍是 8 个**——新格子没有可比的分母，不画（数目本来就是硬断言，不是放宽）。

import { test } from "node:test";
import assert from "node:assert/strict";

import {
  BUSINESS_CELLS,
  KPI_RATIO,
  KPI_ROUTE,
  cellValue,
  inLibraryCopies,
  kpiTone,
  type Overview,
} from "../src/dashboardKpi.ts";

/** 只填测试需要的字段；其余字段由页面响应保证。 */
const ov = (patch: Record<string, number | string>): Overview => patch as unknown as Overview;

test("21 business cells, exactly 8 with a real ratio", () => {
  assert.equal(BUSINESS_CELLS.length, 21);
  assert.equal(Object.keys(KPI_RATIO).length, 8);
  const keys = new Set(BUSINESS_CELLS.map((c) => c.valueKey));
  for (const key of Object.keys(KPI_RATIO)) assert.ok(keys.has(key), `${key} not a business cell`);
});

test("money cells are strings to the cent, not floats", () => {
  const cells = BUSINESS_CELLS.filter((c) => c.unit === "元").map((c) => c.valueKey);
  assert.deepEqual(cells, ["today_received_amount", "pending_receivable_amount", "deposit_balance_total"]);
  // 后端给 "500.00"；前端不改写、不转 number（500.00 转 number 会变 500）
  assert.equal(cellValue(ov({ today_received_amount: "500.00" }), "today_received_amount"), "500.00");
  // B-39：有退款时，毛额后面必须带上退款笔数（否则"收 500 又退 500"看起来像净收入 500）
  assert.equal(
    cellValue(
      ov({ today_received_amount: "500.00", today_refund_settled_count: 1, today_refund_settled_amount: "200.00" }),
      "today_received_amount",
    ),
    "500.00（今日退款 1 笔 / 200.00 元）",
  );
});

test("deposit liability shows in-transit refunds (X-12)", () => {
  // 总额已含 refunding；运营还要能一眼看到"多少正在退"（否则退款单卡住时看不出卡点）
  assert.equal(
    cellValue(
      ov({ deposit_balance_total: "9600.00", deposit_refunding_amount: "400.00" }),
      "deposit_balance_total",
    ),
    "9600.00（在途退款 400.00）",
  );
  assert.equal(
    cellValue(ov({ deposit_balance_total: "9600.00", deposit_refunding_amount: "0.00" }), "deposit_balance_total"),
    "9600.00",
  );
  // B-40：标签必须是业务口径（欠家长的钱），不是"收入"
  const cell = BUSINESS_CELLS.find((c) => c.valueKey === "deposit_balance_total");
  assert.equal(cell?.label, "押金待退（欠家长）");
});

test("KPI drill-down only points at pages that can really filter", () => {
  const r = KPI_ROUTE;
  assert.equal(r.member_total, "/members");
  assert.equal(r.due_today_count, "/circulation");
  assert.equal(r.deposit_balance_total, "/deposits");
  // 没有订单台账页 / 没有"零借出"筛选 → 这三格不许有跳转（否则是假下钻）
  assert.equal(r.today_received_amount, undefined);
  assert.equal(r.pending_receivable_amount, undefined);
  assert.equal(r.idle_30d_books, undefined);
  // 每个跳转目标必须是格子本身存在、且路由真实存在的页面
  const keys = new Set(BUSINESS_CELLS.map((c) => c.valueKey));
  for (const key of Object.keys(r)) assert.ok(keys.has(key), `${key} not a business cell`);
});

test("copy_total ratio is in-library/total (includes reserved), null when total is 0", () => {
  assert.equal(KPI_RATIO.copy_total?.(ov({ copy_total: 10, copy_available: 4 })), 0.4);
  assert.equal(
    KPI_RATIO.copy_total?.(ov({ copy_total: 10, copy_available: 3, copy_reserved: 2 })),
    0.5,
  );
  assert.equal(KPI_RATIO.copy_total?.(ov({ copy_total: 0, copy_available: 4, copy_reserved: 1 })), null);
});

test("copy_available_borrowed ratio is in-library/(in-library+borrowed), null when both 0", () => {
  assert.equal(KPI_RATIO.copy_available_borrowed?.(ov({ copy_available: 3, copy_borrowed: 5 })), 0.375);
  assert.equal(
    KPI_RATIO.copy_available_borrowed?.(ov({ copy_available: 3, copy_reserved: 2, copy_borrowed: 5 })),
    0.5,
  );
  assert.equal(
    KPI_RATIO.copy_available_borrowed?.(ov({ copy_available: 0, copy_reserved: 0, copy_borrowed: 0 })),
    null,
  );
});

test("预约锁定仍算在馆，只有实际借出才减少在馆 / 增加借出（批 314）", () => {
  const reserved = ov({ copy_available: 3, copy_reserved: 2, copy_borrowed: 4 });
  assert.equal(inLibraryCopies(reserved), 5);
  assert.equal(cellValue(reserved, "copy_available_borrowed"), "5 / 4");
  assert.equal(KPI_RATIO.copy_available_borrowed?.(reserved), 5 / 9);
  assert.equal(KPI_RATIO.copy_total?.(ov({ copy_total: 10, copy_available: 3, copy_reserved: 2 })), 0.5);
  assert.equal(BUSINESS_CELLS.find((c) => c.valueKey === "copy_available_borrowed")?.label, "在馆（含预约）/ 借出");
  assert.equal(BUSINESS_CELLS.find((c) => c.valueKey === "copy_reserved")?.label, "其中：预约锁定");
});

test("overdue ratio is capped at 1", () => {
  assert.equal(KPI_RATIO.overdue_active?.(ov({ copy_borrowed: 10, overdue_active: 5 })), 0.5);
  assert.equal(KPI_RATIO.overdue_active?.(ov({ copy_borrowed: 10, overdue_active: 20 })), 1);
});

test("pending/new ratios use member_total, null when member_total is 0", () => {
  assert.equal(KPI_RATIO.pending_evaluation_count?.(ov({ member_total: 8, pending_evaluation_count: 2 })), 0.25);
  assert.equal(KPI_RATIO.pending_evaluation_count?.(ov({ member_total: 0, pending_evaluation_count: 2 })), null);
  assert.equal(KPI_RATIO.member_new_week?.(ov({ member_total: 8, member_new_week: 4 })), 0.5);
});

test("rate ratios are normalized to 0–1", () => {
  assert.equal(KPI_RATIO.renew_rate?.(ov({ renew_rate: 92.9 })), 0.929);
  assert.equal(KPI_RATIO.withdrawal_rate?.(ov({ withdrawal_rate: 11.1 })), 0.111);
  assert.equal(KPI_RATIO.quiz_pass_rate?.(ov({ quiz_pass_rate: 100 })), 1);
});

test("kpiTone marks overdue red / pending yellow only when >0", () => {
  assert.equal(kpiTone("overdue_active", ov({ overdue_active: 1 })), "danger");
  assert.equal(kpiTone("overdue_active", ov({ overdue_active: 0 })), "default");
  assert.equal(kpiTone("pending_evaluation_count", ov({ pending_evaluation_count: 1 })), "warning");
  assert.equal(kpiTone("copy_total", ov({ copy_total: 10 })), "default");
});

test("cellValue keeps composite book/copy fields and null for missing data", () => {
  assert.equal(cellValue(null, "copy_total"), null);
  assert.equal(
    cellValue(ov({ copy_available: 3, copy_borrowed: 5 }), "copy_available_borrowed"),
    "3 / 5",
  );
  assert.equal(
    cellValue(ov({ copy_available: 3, copy_reserved: 2, copy_borrowed: 5 }), "copy_available_borrowed"),
    "5 / 5",
  );
  assert.equal(
    cellValue(ov({ copy_maintenance: 1, copy_lost: 2 }), "copy_maint_lost"),
    "1 / 2",
  );
  // B-20 新整数格：直接透传后端计数
  assert.equal(cellValue(ov({ due_today_count: 3 }), "due_today_count"), 3);
  assert.equal(cellValue(ov({ idle_30d_books: 7 }), "idle_30d_books"), 7);
  assert.equal(cellValue(ov({ expiring_members_30d: 2 }), "expiring_members_30d"), 2);
});
