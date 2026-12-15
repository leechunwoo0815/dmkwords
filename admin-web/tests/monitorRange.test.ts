// tests/monitorRange.test.ts — 运维监控时间窗与导出（2026-12-02，纯函数直测）
//
// 甲方要求：不仅要 10 分钟，还要能自由选 1 小时 / 12 小时 / 24 小时（并支持自定义窗口），
// 方便日常运维发现性能问题。这里把"窗口长度"的边界与文案钉死，避免页面与接口各写一份。
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  CUSTOM_MAX_MINUTES,
  CUSTOM_MIN_MINUTES,
  formatWindow,
  pointsToCsv,
  RANGES,
  rangeMinutes,
  stepLabel,
} from "../src/pages/monitor/range.ts";

test("预设窗口覆盖 10 分钟到 24 小时，且有自定义入口", () => {
  const labels = RANGES.map((r) => r.key);
  for (const k of ["10m", "30m", "1h", "3h", "6h", "12h", "24h", "custom"]) {
    assert.ok(labels.includes(k as never), `缺少预设 ${k}：${labels}`);
  }
  assert.equal(rangeMinutes("1h", 180), 60);
  assert.equal(rangeMinutes("12h", 180), 720);
  assert.equal(rangeMinutes("24h", 180), 1440);
});

test("自定义窗口被夹在服务端允许范围（15–1440 分钟）", () => {
  assert.equal(rangeMinutes("custom", 5), CUSTOM_MIN_MINUTES, "低于下限要抬到 15 分钟");
  assert.equal(rangeMinutes("custom", 99999), CUSTOM_MAX_MINUTES, "超过 24 小时要夹到 1440");
  assert.equal(rangeMinutes("custom", 45), 45, "45 分钟这类非整点窗口必须原样透传");
  assert.equal(rangeMinutes("custom", 45.6), 46, "分钟取整");
});

test("窗口文案：分钟 / 小时 / 天", () => {
  assert.equal(formatWindow(10), "10 分钟");
  assert.equal(formatWindow(45), "45 分钟");
  assert.equal(formatWindow(60), "1 小时");
  assert.equal(formatWindow(180), "3 小时");
  assert.equal(formatWindow(150), "2 小时 30 分");
  assert.equal(formatWindow(1440), "1 天");
  assert.equal(formatWindow(1500), "1 天 1 小时");
});

test("采样粒度文案与服务端 60/120/300 秒一致", () => {
  assert.equal(stepLabel(0, true), "10 秒", "10 分钟视图是浏览器实时点");
  assert.equal(stepLabel(60, false), "1 分钟");
  assert.equal(stepLabel(120, false), "2 分钟");
  assert.equal(stepLabel(300, false), "5 分钟");
});

const samplePoint = {
  ts: new Date("2026-12-02T10:20:30").getTime(),
  label: "10:20",
  cpu: 12.34,
  memApp: 48.2,
  memCache: 47.1,
  memFree: 4.7,
  load1: 0.5,
  load5: 0.42,
  load15: 0.4,
  rx: 12.3,
  tx: 4.5,
  diskRead: 0,
  diskWrite: 8.1,
  requests: 6.5,
  errors: 0,
  p95: 91,
};

test("CSV 导出：表头齐全 + 每点一行 + 数值按口径格式化", () => {
  const csv = pointsToCsv([samplePoint, { ...samplePoint, ts: samplePoint.ts + 60_000, cpu: 99.9 }]);
  const lines = csv.split("\n");
  assert.equal(lines.length, 3, `表头 + 2 行，实 ${lines.length}`);
  assert.match(lines[0]!, /时间,CPU%,内存-应用%,内存-缓存%,内存-空闲%,负载1m/);
  assert.equal(lines[1]!.split(",")[1], "12.3", "CPU 一位小数");
  assert.equal(lines[1]!.split(",")[13], "0.0", "错误一位小数");
  assert.equal(lines[1]!.split(",")[14], "91", "P95 取整");
  assert.match(lines[1]!, /^2026-12-02 10:20:30,/);
  assert.equal(lines[2]!.split(",")[1], "99.9");
});

test("CSV 导出：空窗口只有表头（页面按钮此时应禁用）", () => {
  assert.equal(pointsToCsv([]).split("\n").length, 1);
});
