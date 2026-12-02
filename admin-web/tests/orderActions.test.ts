// tests/orderActions.test.ts — S2：订单「操作列」门禁矩阵（纯函数直测）
//
// 甲方现场两条：押金行已退款仍有「退款」按钮；已退款订单操作列空白。
// 这里把矩阵的每一条边钉死；任何一条被改回 `status === "paid"` 单条件都会红。
import assert from "node:assert/strict";
import { test } from "node:test";

import { canInitiateRefund, orderActions } from "../src/utils/orderActions.ts";

const row = (over: Partial<Parameters<typeof orderActions>[0]>) => ({
  status: "paid",
  order_type: "observation_fee",
  ...over,
});

test("观察期费已收、未退过 → 可退款 + 可看流水", () => {
  assert.deepEqual(orderActions(row({})), ["refund", "view_timeline"]);
});

test("退款审核中（pending/approved/processing）→ 只剩查看退款进度，禁再发起", () => {
  for (const s of ["pending", "approved", "processing"]) {
    const acts = orderActions(row({ refund_status: s }));
    assert.deepEqual(acts, ["view_refund_progress", "view_timeline"], `refund_status=${s}`);
    assert.equal(canInitiateRefund(row({ refund_status: s })), false, `refund_status=${s} 不该可退`);
  }
});

test("已退款订单 → 只有查看流水（甲方要的入口），没有退款/进度按钮", () => {
  assert.deepEqual(orderActions(row({ status: "refunded", refund_status: "refunded" })), [
    "view_timeline",
  ]);
});

test("押金单行（已退款/未退款）→ 永不出现退款按钮（押金退款走退会/转让/退款中心）", () => {
  for (const t of ["deposit", "deposit_supplement"]) {
    const acts = orderActions(row({ order_type: t, refund_status: "" }));
    assert.ok(!acts.includes("refund"), `${t} 不该有退款按钮：${acts}`);
    assert.ok(acts.includes("view_timeline"), `${t} 应有查看流水：${acts}`);
  }
});

test("已随权益转让处置（transferred）→ 不再受理退款", () => {
  assert.equal(canInitiateRefund(row({ refund_status: "transferred" })), false);
});

test("待人工确认 → 确认收款 + 取消（不给退款）", () => {
  const acts = orderActions(row({ status: "pending_manual_confirm" }));
  assert.deepEqual(acts, ["confirm_pay", "cancel"]);
});

test("有收款凭证 → 多一个「查看凭证」", () => {
  assert.deepEqual(orderActions(row({ voucher_path: "vouchers/a.jpg" })), [
    "view_voucher",
    "refund",
    "view_timeline",
  ]);
});

test("已取消订单仍可看流水（核对历史），但不可退款", () => {
  const acts = orderActions(row({ status: "cancelled" }));
  assert.deepEqual(acts, ["view_timeline"]);
});
