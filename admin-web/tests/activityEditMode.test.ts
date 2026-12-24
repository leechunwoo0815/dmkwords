// tests/activityEditMode.test.ts — 活动编辑模式判据（批 307）
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  activityEditMode,
  activityEditType,
  activityStatusColor,
  activityStatusLabel,
  canExtendActivityEnd,
} from "../src/utils/activityEdit.ts";

const now = Date.parse("2026-12-23T12:00:00");

test("编辑弹窗回填活动真实类型，不套用默认读书会", () => {
  assert.equal(activityEditType({ activity_type: "lecture" }), "lecture");
  assert.equal(activityEditType({ activity_type: "experience_sharing" }), "experience_sharing");
  assert.equal(activityEditType({ activity_type: "book_club" }), "book_club");
});

test("已取消活动任何时间都只读", () => {
  assert.equal(
    activityEditMode({ status: "cancelled", start_at: "2026-12-24T10:00:00" }, now),
    "none",
  );
});

test("已发布且未开始 → 可编辑全部基础信息", () => {
  assert.equal(
    activityEditMode({ status: "published", start_at: "2026-12-23T12:01:00" }, now),
    "full",
  );
});

test("已发布但已开始 → 仅内容维护（标题/介绍/封面/图文）", () => {
  assert.equal(
    activityEditMode({ status: "published", start_at: "2026-12-23T11:59:00" }, now),
    "content",
  );
  assert.equal(
    activityEditMode({ status: "published", start_at: "2026-12-23T12:00:00" }, now),
    "content",
    "开始时间等于当前时刻视为已开始",
  );
});

test("已结束活动 → 仍可维护回顾内容", () => {
  assert.equal(
    activityEditMode({ status: "finished", start_at: "2026-12-22T10:00:00" }, now),
    "content",
  );
});

test("非法时间字符串按稳妥的仅内容模式处理", () => {
  assert.equal(
    activityEditMode({ status: "published", start_at: "not-a-date" }, now),
    "content",
  );
});

test("仅进行中的已发布活动允许延长结束时间", () => {
  assert.equal(
    canExtendActivityEnd({ status: "published", start_at: "2026-12-23T11:00:00" }, now),
    true,
  );
  assert.equal(
    canExtendActivityEnd({ status: "published", start_at: "2026-12-23T12:01:00" }, now),
    false,
    "未开始活动走完整编辑，不套用延长校验",
  );
  assert.equal(
    canExtendActivityEnd({ status: "finished", start_at: "2026-12-22T10:00:00" }, now),
    false,
    "已结束活动只维护回顾内容，不再改结束时间",
  );
  assert.equal(
    canExtendActivityEnd({ status: "cancelled", start_at: "2026-12-22T10:00:00" }, now),
    false,
  );
});

test("状态展示：已发布按开始时间区分报名中与进行中", () => {
  assert.equal(
    activityStatusLabel({ status: "published", start_at: "2026-12-23T12:01:00" }, now),
    "报名中",
  );
  assert.equal(
    activityStatusLabel({ status: "published", start_at: "2026-12-23T12:00:00" }, now),
    "进行中",
    "开始时间等于当前时刻视为已开始",
  );
  assert.equal(
    activityStatusLabel({ status: "published", start_at: "2026-12-23T11:59:00" }, now),
    "进行中",
  );
  assert.equal(
    activityStatusLabel({ status: "finished", start_at: "2026-12-23T11:00:00" }, now),
    "已结束",
  );
  assert.equal(
    activityStatusLabel({ status: "cancelled", start_at: "2026-12-23T11:00:00" }, now),
    "已取消",
  );
  assert.equal(
    activityStatusLabel({ status: "published", start_at: "not-a-date" }, now),
    "进行中",
  );
  assert.equal(activityStatusColor("报名中"), "green");
  assert.equal(activityStatusColor("进行中"), "orange");
  assert.equal(activityStatusColor("已结束"), "default");
  assert.equal(activityStatusColor("已取消"), "red");
  assert.equal(
    new Set([
      activityStatusColor("报名中"),
      activityStatusColor("进行中"),
      activityStatusColor("已结束"),
      activityStatusColor("已取消"),
    ]).size,
    4,
    "四种活动状态颜色必须互不相同",
  );
});
