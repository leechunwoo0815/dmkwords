// tests/auditDetail.test.ts — 审计日志「内容」列人话格式化（批 306）
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { formatAuditDetail } from "../src/utils/auditDetail.ts";

test("任务日志保留期清理 → 人话摘要", () => {
  assert.equal(
    formatAuditDetail("task_log.purge", '{"deleted": 1531, "keep_days": 30, "keep_failed_days": 90}'),
    "清理 1,531 条过期日志（成功/跳过保留 30 天、失败保留 90 天）",
  );
});

test("确认收款：金额/方式/会员态翻译，空流水号不显示", () => {
  assert.equal(
    formatAuditDetail(
      "order.confirm_payment",
      '{"amount":"1200.00","method":"alipay","member_status":"formal","transaction_id":""}',
    ),
    "金额：￥1,200 · 方式：支付宝 · 会员状态：正式会员",
  );
});

test("创建订单 / 押金单：订单类型、金额、孩子、订单号", () => {
  assert.equal(
    formatAuditDetail(
      "order.create",
      '{"type":"formal_fee","amount":"5400.00","child":"观察期孩"}',
    ),
    "类型：正式年费 · 金额：￥5,400 · 孩子：观察期孩",
  );
  assert.equal(
    formatAuditDetail(
      "deposit.create_order",
      '{"amount":"1200","order_no":"DMK20261222","child_id":3}',
    ),
    "金额：￥1,200 · 订单号：DMK20261222 · 孩子：#3",
  );
});

test("编辑测验：题干/题型/答案可读", () => {
  assert.equal(
    formatAuditDetail(
      "quiz.update",
      '{"question_id":123,"question_type":"boolean","question_text":"《Captain Underpants》是一本英文绘本或章节书。","answer":"对"}',
    ),
    "题目：#123 · 题型：判断题 · 题干：《Captain Underpants》是一本英文绘本或章节书。 · 答案：对",
  );
});

test("上下架 / 导出：状态翻译与文件大小", () => {
  assert.equal(formatAuditDetail("book.toggle_status", '{"new_status":0}'), "新状态：下架");
  assert.equal(formatAuditDetail("book.export", '{"bytes":7744}'), "文件大小：7.6 KB");
  assert.equal(formatAuditDetail("child.export_incomplete", '{"bytes":5646}'), "文件大小：5.5 KB");
});

test("运营位配置 old/new 只列变化字段且值可读", () => {
  const raw =
    '{"old":{"book_ids":[],"enabled":true,"note":"E2E","mode":"auto","ar_window":0.5,"display_limit":6,"exclude_read":true},' +
    '"new":{"book_ids":[],"enabled":false,"note":"","mode":"hybrid","ar_window":0.5,"display_limit":6,"exclude_read":true}}';
  const out = formatAuditDetail("operation_slot.update", raw);
  assert.match(out, /启用：开启 → 关闭/);
  assert.match(out, /备注：E2E → （空）/);
  assert.match(out, /推荐模式：仅按 AR 自动推荐 → 手动置顶 \+ AR 自动补足/);
  assert.ok(!out.includes("AR 匹配窗口"), "未变化字段不应出现");
  assert.ok(!out.includes("book_ids"), "不显示裸键名");
});

test("编辑书目 old/new 字段差异 + 空值回退", () => {
  const raw =
    '{"old":{"title":"旧书名","word_count":100,"ar_level":null,"isbn":"9780000000071"},' +
    '"new":{"title":"新书名","word_count":100,"ar_level":null,"isbn":"9780000000071"}}';
  assert.equal(
    formatAuditDetail("book.update", raw),
    "书名：旧书名 → 新书名",
  );
  assert.equal(formatAuditDetail("book.update", '{"old":{"title":"同"},"new":{"title":"同"}}'), "无字段变化");
});

test("会员到期：不重复输出 old/new 与 from/to", () => {
  const raw =
    '{"old":"formal","new":"expired","from":"formal","to":"expired","expire":"2026-12-22"}';
  const out = formatAuditDetail("child.member_expire", raw);
  assert.equal(out, "原状态：正式会员 · 新状态：已过期 · 到期日：2026-12-22");
  assert.ok(!out.includes("状态：正式会员 → 已过期"), "避免重复回合");
});

test("登录/失败/配置变更沿用既定口径", () => {
  assert.equal(formatAuditDetail("login", "{}"), "登录成功");
  assert.equal(
    formatAuditDetail("login_failed", '{"username":"admin002","reason":"unknown_user","ip":"1.2.3.4"}'),
    "用户名：admin002 · 原因：用户名不存在 · 来源 IP：1.2.3.4",
  );
  assert.equal(
    formatAuditDetail("config.update", '{"old":"false","new":"true"}'),
    "关闭 → 开启",
  );
});

test("退款审核/执行、批处理、数组字段与场景翻译", () => {
  assert.equal(
    formatAuditDetail("refund.review", '{"approve":true,"amount":"1200.00","kind":"deposit"}'),
    "审核结果：通过 · 金额：￥1,200 · 类型：押金退款",
  );
  assert.match(
    formatAuditDetail(
      "refund.execute",
      '{"success":true,"amount":"1200.00","kind":"deposit","manual_override":false,"channel":"offline_manual","gateway_note":"押金无线上支付记录，按线下打款登记","out_refund_no":"","gateway_refund_id":""}',
    ),
    /^执行结果：成功 · 金额：￥1,200 · 类型：押金退款 · 渠道：线下人工登记 · 人工放行：否 · 网关说明：/,
  );
  assert.equal(
    formatAuditDetail("book.import", '{"created":3,"copies_added":0,"failed":2}'),
    "新增书目：3 · 新增副本：0 · 失败数量：2",
  );
  assert.equal(
    formatAuditDetail("parent.update", '{"fields":["name","remark"],"phone":"13900002222"}'),
    "修改字段：姓名、备注 · 手机号：13900002222",
  );
  assert.equal(
    formatAuditDetail("notification.toggle_read", '{"read":true,"parent_id":2,"scene":"borrow.overdue"}'),
    "已读：是 · 家长：#2 · 场景：图书已逾期",
  );
});

test("未知字段/空值/坏 JSON 有兜底，不丢信息", () => {
  assert.equal(formatAuditDetail("custom.action", '{"foo_bar":42}'), "foo_bar：42");
  assert.equal(formatAuditDetail("custom.action", '{"a":"","b":null,"c":false}'), "c：否");
  assert.equal(formatAuditDetail("custom.action", "not-json"), "not-json");
  assert.equal(formatAuditDetail("custom.action", ""), "—");
  assert.equal(formatAuditDetail("custom.action", "{}"), "—");
  assert.equal(formatAuditDetail("custom.action", "null"), "null");
});

test("页面不再直接渲染原始 detail JSON", () => {
  const source = readFileSync(new URL("../src/pages/AuditLog.tsx", import.meta.url), "utf8");
  assert.match(source, /formatAuditDetail\(r\.action, r\.detail\)/);
  assert.ok(!source.includes("renderDetail(r)"), "旧的原始 JSON 渲染函数应已移除");
});

test("常驻活动审计：排期与场次同步统计可读", () => {
  assert.equal(
    formatAuditDetail(
      "activity_series.update",
      '{"fields":["fee","title"],"weekly":"每周六 10:00","generated":8,"updated":7,"cancelled":2,"protected":1}',
    ),
    "修改字段：费用、活动名称 · 排期：每周六 10:00 · 新建场次：8 · 同步场次：7 · 取消场次：2 · 保留场次：1",
  );
});
