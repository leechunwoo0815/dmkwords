// tests/chartHover.test.ts — 监控图表悬停索引映射（批 306）
//
// 根因回归：图表用整张 SVG 的 bounding rect 折算 clientX，viewBox 居中有留白时
// 越靠左右边缘偏移越大，最左/最右数据点选不到。现在以绘图区 <rect> 的 rect 为准。
import assert from "node:assert/strict";
import { test } from "node:test";

import { plotHoverIndex } from "../src/utils/chartHover.ts";

test("绘图区最左/最右/中点分别映射到首/尾/中间数据点", () => {
  const rect = { left: 109, width: 433 };
  assert.equal(plotHoverIndex(109, rect, 31), 0);
  assert.equal(plotHoverIndex(542, rect, 31), 30);
  assert.equal(plotHoverIndex(325.5, rect, 31), 15);
});

test("鼠标在绘图区外也不会越界", () => {
  const rect = { left: 100, width: 400 };
  assert.equal(plotHoverIndex(80, rect, 11), 0);
  assert.equal(plotHoverIndex(900, rect, 11), 10);
});

test("旧算法的偏移场景：同一点用整张 SVG 宽折算会偏到中间", () => {
  // 容器 650 宽、viewBox 560 按高度缩放居中 → 绘图区实际约 109..542
  const plot = { left: 109, width: 433 };
  const whole = { left: 0, width: 650 };
  assert.equal(plotHoverIndex(109, plot, 31), 0, "绘图区左端应选到第 1 条");
  const oldPx = ((109 - whole.left) / whole.width) * 560;
  const oldIdx = Math.max(0, Math.min(30, Math.round((oldPx - 64) / ((560 - 64 - 18) / 30))));
  assert.ok(oldIdx > 0, `旧算法在左端应偏到非首条（实得 ${oldIdx}）`);
});

test("单点/零宽/异常输入安全回落", () => {
  assert.equal(plotHoverIndex(0, { left: 0, width: 0 }, 10), 0);
  assert.equal(plotHoverIndex(123, { left: 100, width: 400 }, 1), 0);
  assert.equal(plotHoverIndex(Number.NaN, { left: 100, width: 400 }, 10), 0);
});
