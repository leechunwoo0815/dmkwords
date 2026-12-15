// tests/latestRequest.test.ts — 并发请求序号护栏（批 285）
import assert from "node:assert/strict";
import { test } from "node:test";

import { createLatestRequest } from "../src/utils/latestRequest.ts";

test("只有最后一次请求的 token 是最新的，旧响应被丢弃", () => {
  const seq = createLatestRequest();
  const first = seq.begin();
  const second = seq.begin();
  assert.equal(seq.isLatest(first), false);
  assert.equal(seq.isLatest(second), true);
  assert.equal(seq.isLatest(first + 2), false);
});

test("begin 递增且不重复", () => {
  const seq = createLatestRequest();
  assert.equal(seq.begin(), 1);
  assert.equal(seq.begin(), 2);
  assert.equal(seq.begin(), 3);
});
