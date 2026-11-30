// 「收款完成」后的下一步决策（第一百九十六批，甲方 2026-11-30 定稿）
//
// 为什么单独一个纯函数：这段逻辑是"给运营看的业务规则"，必须能被用例逐条钉住
// （`admin-web/tests/nextStep.test.ts`）。放在组件里就只能靠目视。
//
// 甲方定稿的动线（每条都有后端事实支撑）：
//   观察期/年费 → 只是开通身份，**押金未缴时借书与预约都会被拦** → 主推"收押金"
//   → 押金到账 → 主推"去借阅操作台"（带人）+ 备选"复制入馆码"
//   99 元首场活动费 → `_settle_paid` 明确"不开会员"（获客单）→ 主推"去活动管理"
//   活动费 → 报名转正 → 主推"去活动管理签到"
//   押金 / 补缴 → 主推"去借阅操作台"
//   自定义单 → 纯资金流水，不动会员与押金 → 不引导

export interface DepositSnapshot {
  status: string;
  unpaid_balance: string;
}

export type NextStepKey =
  | "collect_deposit"
  | "collect_supplement"
  | "go_circulation"
  | "go_activities"
  | "go_deposits";

export interface NextStepPlan {
  /** 为什么推荐这个动作（弹窗里直接给运营看） */
  reason: string;
  primary?: { key: NextStepKey; label: string };
}

const MEMBER_FEE_TYPES = new Set(["observation_fee", "formal_fee"]);

/** 押金可借判定：与后端 `borrow_gate.deposit_block_reason` 同口径。 */
function depositAllowsBorrowing(deposit: DepositSnapshot | null): boolean {
  if (!deposit) return false;
  const paid = deposit.status === "paid" || deposit.status === "partially_deducted";
  return paid && Number(deposit.unpaid_balance || 0) <= 0;
}

export function nextStepFor(orderType: string, deposit: DepositSnapshot | null): NextStepPlan {
  if (MEMBER_FEE_TYPES.has(orderType)) {
    if (depositAllowsBorrowing(deposit)) {
      return {
        reason: "押金已缴清：孩子现在就能借书/预约，可直接去借阅操作台。",
        primary: { key: "go_circulation", label: "去借阅操作台" },
      };
    }
    const status = deposit?.status ?? "";
    if (status === "fully_deducted" || Number(deposit?.unpaid_balance || 0) > 0) {
      return {
        reason: "押金不足（有扣除或未结清赔偿）：借书/预约会被拦，先做押金补缴。",
        primary: { key: "collect_supplement", label: "收押金补缴" },
      };
    }
    if (status === "refunding" || status === "refunded") {
      return {
        reason: "押金退款中/已退：需要重新缴纳押金后孩子才能借书。",
        primary: { key: "go_deposits", label: "去押金管理处理" },
      };
    }
    return {
      reason: "押金未缴：会员身份已开通，但借书与预约都要押金，先收押金。",
      primary: { key: "collect_deposit", label: "创建押金订单" },
    };
  }

  if (orderType === "deposit") {
    return {
      reason: "押金已入账：孩子现在可以借书了，直接去借阅操作台。",
      primary: { key: "go_circulation", label: "去借阅操作台" },
    };
  }
  if (orderType === "deposit_supplement") {
    return {
      reason: "押金补缴完成：借阅限制已解除，可直接去借阅操作台。",
      primary: { key: "go_circulation", label: "去借阅操作台" },
    };
  }
  if (orderType === "first_activity_fee") {
    return {
      reason: "首场亲子活动费（99 元）不开会员：下一步是把人带到活动现场（报名/签到）。",
      primary: { key: "go_activities", label: "去活动管理" },
    };
  }
  if (orderType === "activity_fee") {
    return {
      reason: "活动费已确认：报名已转正，下一步到场签到。",
      primary: { key: "go_activities", label: "去活动管理" },
    };
  }
  return { reason: "自定义单是纯资金流水（不动会员与押金），无需后续动作。" };
}

/** 备选动作：自定义单不给（避免误导），其余都给（运营可自己选）。 */
export function alternativesFor(orderType: string): NextStepKey[] {
  if (orderType === "custom") return [];
  return ["go_circulation", "go_activities", "go_deposits"];
}
