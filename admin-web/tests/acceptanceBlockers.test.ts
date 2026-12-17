// tests/acceptanceBlockers.test.ts — 批 290A/290C 验收阻断缺陷的**行为级/纯函数**回归（批 293 / P2-10）
//
// 批 293：原先这里用 readFileSync 断言 TSX 源码字符串（只能证明"代码里出现过某字符串"，不能证明运行时），
// 现改为直接导入生产纯函数/常量并验证正反例；剩余 React 组件交互由 tsc、契约快照、
// check_admin_failure_states 与对应后端 API 行为测试（tests/unit/test_batch290a*/293*）共同兜底。
import assert from "node:assert/strict";
import { test } from "node:test";

import { PAY_METHOD_OPTIONS, payMethodLabel } from "../src/constants/pay.ts";
import { formatAlertDetail, hasAlertDetail } from "../src/utils/alertDetail.ts";
import { establishAdminSession, restoreAdminSession } from "../src/utils/authSession.ts";
import { bookDateFilterParams } from "../src/utils/bookQuery.ts";
import { depositFilterParams } from "../src/utils/depositQuery.ts";
import { isCurrentSeq, isCurrentSeqAndTarget } from "../src/utils/requestRace.ts";

const day = (s: string) => ({ format: (_fmt: string) => s });

test("S604 请求竞态：只接受最新序号且目标未切换的响应", () => {
  assert.equal(isCurrentSeq(3, 3), true);
  assert.equal(isCurrentSeq(2, 3), false, "旧序号响应必须丢弃");
  assert.equal(isCurrentSeqAndTarget(3, 3, 7, 7), true);
  assert.equal(isCurrentSeqAndTarget(2, 3, 7, 7), false, "旧序号响应必须丢弃");
  assert.equal(isCurrentSeqAndTarget(3, 3, 7, 8), false, "已切到别的孩子/退款单，旧目标响应不得覆盖");
  assert.equal(isCurrentSeqAndTarget(3, 3, null, null), false, "无目标（已关闭/已清场）不得落响应");
  assert.equal(isCurrentSeqAndTarget(3, 3, 7, undefined), false);
});

test("S631 图书管理：已删除 tab 不带隐藏的录入日期筛选；其它 tab 不带删除日期", () => {
  const created = [day("2026-12-01"), day("2026-12-31")] as const;
  const deleted = [day("2026-11-01"), day("2026-11-30")] as const;
  const onDeleted = bookDateFilterParams("deleted", created, deleted);
  assert.deepEqual(onDeleted, {
    created_from: undefined,
    created_to: undefined,
    deleted_from: "2026-11-01",
    deleted_to: "2026-11-30",
  });
  const onAll = bookDateFilterParams("all", created, deleted);
  assert.deepEqual(onAll, {
    created_from: "2026-12-01",
    created_to: "2026-12-31",
    deleted_from: undefined,
    deleted_to: undefined,
  });
  const noRange = bookDateFilterParams("deleted", null, null);
  assert.equal(noRange.created_from, undefined);
  assert.equal(noRange.deleted_from, undefined);
});

test("S692 押金筛选：列表与导出共用 child_id/status/keyword 参数，空筛选不落空串", () => {
  assert.deepEqual(depositFilterParams({ keyword: "张三", childId: 7, status: "paid" }), {
    keyword: "张三",
    child_id: 7,
    status: "paid",
  });
  assert.deepEqual(depositFilterParams({ keyword: "", childId: 7, status: "" }), {
    keyword: undefined,
    child_id: 7,
    status: undefined,
  });
  assert.deepEqual(depositFilterParams({}), {
    keyword: undefined,
    child_id: undefined,
    status: undefined,
  });
});

test("S619 告警详情展开判据：空 detail 不可展开，非空格式化输出含字段", () => {
  assert.equal(hasAlertDetail({}), false);
  assert.equal(hasAlertDetail(null), false);
  assert.equal(hasAlertDetail({ last_error: "43004 用户未授权" }), true);
  const text = formatAlertDetail({ last_error: "43004 用户未授权" });
  assert.match(text, /"last_error"/);
  assert.match(text, /43004/);
  assert.equal(formatAlertDetail(undefined), "{}");
});

test("S602 会话初始化：媒体票未取回前不得 apply（恢复与登录两条路径）", async () => {
  let applied: unknown = null;
  let releaseRefresh: (() => void) | null = null;
  const order: string[] = [];
  const restoreP = restoreAdminSession({
    apiMe: async () => {
      order.push("me");
      return { user: { id: 1 }, permissions: ["books.view"] };
    },
    refreshMediaTicket: () =>
      new Promise<void>((resolve) => {
        order.push("refresh:start");
        releaseRefresh = () => {
          order.push("refresh:done");
          resolve();
        };
      }),
    apply: (me) => {
      order.push("apply");
      applied = me;
    },
  });
  await Promise.resolve();
  assert.deepEqual(order, ["me", "refresh:start"], "apiMe 返回后应先发起换票");
  assert.equal(applied, null, "媒体票未取回前不得切到已登录态");
  releaseRefresh!();
  await restoreP;
  assert.deepEqual(order, ["me", "refresh:start", "refresh:done", "apply"]);
  assert.deepEqual(applied, { user: { id: 1 }, permissions: ["books.view"] });

  // 登录路径：apiLogin → setToken → apiMe → refresh → apply（且把登录结果传回）
  const loginOrder: string[] = [];
  let releaseLoginRefresh: (() => void) | null = null;
  let loginAppliedResult: { token: string; user?: unknown } | null = null;
  const loginP = establishAdminSession(
    {
      apiLogin: async () => {
        loginOrder.push("login");
        return { token: "tok-1", user: { id: 2 } };
      },
      setToken: (t) => loginOrder.push(`setToken:${t}`),
      apiMe: async () => {
        loginOrder.push("me");
        return { user: { id: 2 }, permissions: [] };
      },
      refreshMediaTicket: () =>
        new Promise<void>((resolve) => {
          loginOrder.push("refresh:start");
          releaseLoginRefresh = () => {
            loginOrder.push("refresh:done");
            resolve();
          };
        }),
      apply: (_me, result) => {
        loginOrder.push("apply");
        loginAppliedResult = result;
      },
    },
    { username: "admin", password: "x" },
  );
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
  assert.deepEqual(loginOrder, ["login", "setToken:tok-1", "me", "refresh:start"]);
  assert.equal(loginAppliedResult, null);
  releaseLoginRefresh!();
  await loginP;
  assert.deepEqual(loginOrder, [
    "login",
    "setToken:tok-1",
    "me",
    "refresh:start",
    "refresh:done",
    "apply",
  ]);
  assert.equal(loginAppliedResult!.user && (loginAppliedResult!.user as { id: number }).id, 2);
});

test("S629 收款方式：六种取值齐全且不显示裸英文", () => {
  const values = PAY_METHOD_OPTIONS.map((o) => o.value);
  for (const v of ["scan", "alipay", "transfer", "card", "cash", "wechat"]) {
    assert.ok(values.includes(v), `缺少收款方式：${v}`);
  }
  assert.equal(new Set(values).size, values.length, "收款方式不得重复");
  assert.notEqual(payMethodLabel("wechat"), "wechat");
  assert.equal(payMethodLabel(""), "—");
});
