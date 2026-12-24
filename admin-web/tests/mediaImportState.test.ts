// tests/mediaImportState.test.ts — 批 310：批量导入弹窗状态/计时口径
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  isActiveMediaImport,
  isTerminalMediaImport,
  mediaImportElapsedSeconds,
  mediaImportHeartbeatAgeSeconds,
  shouldRestoreMediaImport,
} from "../src/pages/book/mediaImportState.ts";

test("打开弹窗只恢复排队中/处理中的任务，终态旧任务不回显", () => {
  assert.equal(isActiveMediaImport("queued"), true);
  assert.equal(isActiveMediaImport("running"), true);
  assert.equal(isTerminalMediaImport("done"), true);
  assert.equal(isTerminalMediaImport("failed"), true);
  assert.equal(isTerminalMediaImport("cancelled"), true);

  assert.equal(shouldRestoreMediaImport({ status: "queued" }), true);
  assert.equal(shouldRestoreMediaImport({ status: "running" }), true);
  assert.equal(shouldRestoreMediaImport({ status: "done" }), false);
  assert.equal(shouldRestoreMediaImport({ status: "failed" }), false);
  assert.equal(shouldRestoreMediaImport({ status: "cancelled" }), false);
  assert.equal(shouldRestoreMediaImport(null), false);
});

test("终态已用时间冻结在 finished_at，不被之后的渲染/打开时间拉长", () => {
  const job = {
    status: "done",
    started_at: "2026-12-24T13:43:52",
    heartbeat_at: "2026-12-24T13:43:55",
    finished_at: "2026-12-24T13:43:55",
  };
  const openedAt = Date.parse("2026-12-24T13:52:00");
  assert.equal(mediaImportElapsedSeconds(job, openedAt), 3);
  assert.equal(mediaImportElapsedSeconds(job, Date.parse("2026-12-24T14:30:00")), 3);
  assert.equal(mediaImportHeartbeatAgeSeconds(job, openedAt), null, "终态不再显示心跳");
});

test("终态缺 finished_at 时回落到 heartbeat/started；运行中随时间增长并显示心跳", () => {
  const doneNoFinish = {
    status: "failed",
    started_at: "2026-12-24T13:43:52",
    heartbeat_at: "2026-12-24T13:43:57",
  };
  assert.equal(mediaImportElapsedSeconds(doneNoFinish, Date.parse("2026-12-24T14:00:00")), 5);

  const running = {
    status: "running",
    started_at: "2026-12-24T13:43:52",
    heartbeat_at: "2026-12-24T13:44:00",
  };
  assert.equal(mediaImportElapsedSeconds(running, Date.parse("2026-12-24T13:44:02")), 10);
  assert.equal(mediaImportHeartbeatAgeSeconds(running, Date.parse("2026-12-24T13:44:02")), 2);
});
