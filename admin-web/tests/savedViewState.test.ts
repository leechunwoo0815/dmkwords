// tests/savedViewState.test.ts — 默认视图跨挂载只应用一次（批 285）
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  claimDefaultViewApplication,
  resetSavedViewStateForTests,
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
