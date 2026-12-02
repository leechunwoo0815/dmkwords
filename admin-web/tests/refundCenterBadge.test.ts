// tests/refundCenterBadge.test.ts — S1：退款中心导航徽标口径（纯函数直测）
//
// 甲方现场：代发起退款后页面待审 1、导航徽标 0。徽标改为与页面列表同源的
// `/api/admin/refund-center/counts`（业务表 GROUP BY）后，逐个口径钉死：
//   R6 = 退款待审 + 转让待审；退会不计；未知（null）不得当 0。
import assert from "node:assert/strict";
import { test } from "node:test";

import { refundCenterBadgeValue } from "../src/utils/refundCenterBadge.ts";

const counts = (refund: number, transfer: number, withdrawal = 0) => ({
  refund: { pending: refund },
  transfer: { pending: transfer },
  withdrawal: { pending: withdrawal },
});

test("退款待审 + 转让待审 相加（R6 口径）", () => {
  assert.equal(refundCenterBadgeValue(counts(1, 2)), 3);
});

test("退会待审不计入退款中心徽标（20260907 甲方口径）", () => {
  assert.equal(refundCenterBadgeValue(counts(0, 0, 5)), 0, "退会数不得混进退款中心徽标");
});

test("无待审 → 0（Badge 自动隐藏）", () => {
  assert.equal(refundCenterBadgeValue(counts(0, 0)), 0);
});

test("未加载/拉取失败（null）→ null，调用方禁渲染成 0（U10）", () => {
  assert.equal(refundCenterBadgeValue(null), null);
});

test("缺键按 0 处理（后端新增台账不影响旧徽标）", () => {
  assert.equal(refundCenterBadgeValue({ refund: {}, transfer: {} } as never), 0);
});
