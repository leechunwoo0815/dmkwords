// 「收款完成」下一步决策表的用例（第一百九十六批）
// 纯函数直测（node --experimental-strip-types --test），不需要浏览器。
import assert from "node:assert/strict";
import { test } from "node:test";

import { alternativesFor, nextStepFor } from "../src/pages/member/nextStep.ts";

const paidDeposit = { status: "paid", unpaid_balance: "0.00" };

test("观察期费 + 无押金 → 建押金单", () => {
  const plan = nextStepFor("observation_fee", null);
  assert.equal(plan.primary?.key, "collect_deposit");
  assert.match(plan.reason, /押金未缴/);
});

test("观察期费 + 押金未缴(unpaid) → 建押金单", () => {
  const plan = nextStepFor("observation_fee", { status: "unpaid", unpaid_balance: "0.00" });
  assert.equal(plan.primary?.key, "collect_deposit");
});

test("年费 + 押金已缴清 → 直接去借阅台", () => {
  const plan = nextStepFor("formal_fee", paidDeposit);
  assert.equal(plan.primary?.key, "go_circulation");
});

test("押金部分扣除且仍有余额 → 仍可借（partially_deducted + 无欠款）", () => {
  const plan = nextStepFor("formal_fee", { status: "partially_deducted", unpaid_balance: "0.00" });
  assert.equal(plan.primary?.key, "go_circulation");
});

test("押金有未结清赔偿 → 先补缴（欠款优先，与后端 deposit_block_reason 一致）", () => {
  const plan = nextStepFor("observation_fee", { status: "partially_deducted", unpaid_balance: "300.00" });
  assert.equal(plan.primary?.key, "collect_supplement");
});

test("押金已扣光 → 补缴", () => {
  const plan = nextStepFor("formal_fee", { status: "fully_deducted", unpaid_balance: "0.00" });
  assert.equal(plan.primary?.key, "collect_supplement");
});

test("押金退款中/已退 → 去押金管理（不能直接建单，后端会拒）", () => {
  assert.equal(nextStepFor("formal_fee", { status: "refunding", unpaid_balance: "0.00" }).primary?.key, "go_deposits");
  assert.equal(nextStepFor("formal_fee", { status: "refunded", unpaid_balance: "0.00" }).primary?.key, "go_deposits");
});

test("押金单收款完成 → 借阅台", () => {
  const plan = nextStepFor("deposit", null);
  assert.equal(plan.primary?.key, "go_circulation");
  assert.match(plan.reason, /可以借书/);
});

test("押金补缴完成 → 借阅台", () => {
  assert.equal(nextStepFor("deposit_supplement", null).primary?.key, "go_circulation");
});

test("首场亲子活动费 → 活动管理（不开会员）", () => {
  const plan = nextStepFor("first_activity_fee", null);
  assert.equal(plan.primary?.key, "go_activities");
  assert.match(plan.reason, /不开会员/);
});

test("普通活动费 → 活动管理签到", () => {
  assert.equal(nextStepFor("activity_fee", null).primary?.key, "go_activities");
});

test("自定义单 → 不引导，也没有备选", () => {
  const plan = nextStepFor("custom", paidDeposit);
  assert.equal(plan.primary, undefined);
  assert.deepEqual(alternativesFor("custom"), []);
});

test("非自定义单都保留三类备选入口", () => {
  assert.deepEqual(alternativesFor("observation_fee"), ["go_circulation", "go_activities", "go_deposits"]);
});
