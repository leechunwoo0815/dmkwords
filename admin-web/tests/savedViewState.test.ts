// tests/savedViewState.test.ts — 默认视图跨挂载只应用一次（批 285）
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  claimDefaultViewApplication,
  resetSavedViewStateForTests,
  resolveDefaultViewApplication,
} from "../src/utils/savedViewState.ts";

test("同一账号同一页面只认领一次（切 tab 重挂不重复应用）", () => {
  resetSavedViewStateForTests();
  assert.equal(claimDefaultViewApplication(1, "children"), true);
  assert.equal(claimDefaultViewApplication(1, "children"), false);
  assert.equal(claimDefaultViewApplication(1, "orders"), true);
});

test("不同账号各自独立（换账号仍应用默认视图）", () => {
  resetSavedViewStateForTests();
  assert.equal(claimDefaultViewApplication(1, "books"), true);
  assert.equal(claimDefaultViewApplication(2, "books"), true);
  assert.equal(claimDefaultViewApplication(1, "books"), false);
});

test("S644 无默认视图不消耗标记；有默认视图只应用一次（正反例）", () => {
  resetSavedViewStateForTests();
  const nonDefault = [{ id: 1, is_default: false, params: {} }];
  assert.equal(resolveDefaultViewApplication(nonDefault, 1, "children"), null);
  // 上面的无默认视图不得消耗 claim：随后第一次遇到默认视图仍应应用
  const withDefault = [
    { id: 1, is_default: false, params: { a: 1 } },
    { id: 2, is_default: true, params: { a: 2 } },
  ];
  const applied = resolveDefaultViewApplication(withDefault, 1, "children");
  assert.equal(applied?.id, 2);
  // 同账号同页第二次不再应用；换账号仍应用
  assert.equal(resolveDefaultViewApplication(withDefault, 1, "children"), null);
  assert.equal(resolveDefaultViewApplication(withDefault, 2, "children")?.id, 2);
});
