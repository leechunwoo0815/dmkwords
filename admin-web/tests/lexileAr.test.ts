// admin-web/tests/lexileAr.test.ts — 蓝思→AR 自动带入（2026-12-07 批 252）
//
// 判据：默认值来自后端下发的 ar_band；920L-1120L 可二选一；非法 override 必须忽略
// （绝不能把不在候选里的 AR 写库）。运行：cd admin-web && pnpm test:ui
import { test } from "node:test";
import assert from "node:assert/strict";

import type { DifficultyOptions } from "../src/api/catalog.ts";
import { arForLexile } from "../src/pages/book/lexileAr.ts";

const options = {
  ar_bands: [
    { value: "0-0.9", min: 0, max: 0.9 },
    { value: "1-2.4", min: 1, max: 2.4 },
    { value: "2.5-3.5", min: 2.5, max: 3.5 },
    { value: "3.6-4.2", min: 3.6, max: 4.2 },
    { value: "4.3-4.9", min: 4.3, max: 4.9 },
    { value: "5.0-5.5", min: 5, max: 5.5 },
    { value: "5.6-6.3", min: 5.6, max: 6.3 },
    { value: "6.4-6.9", min: 6.4, max: 6.9 },
  ],
  lexile_bands: [
    { value: "BR70L-10L", min: -70, max: 10, ar_band: "0-0.9", ar_options: ["0-0.9"] },
    {
      value: "530L-810L",
      min: 530,
      max: 810,
      ar_band: "2.5-3.5",
      ar_options: ["2.5-3.5"],
    },
    {
      value: "920L-1120L",
      min: 920,
      max: 1120,
      ar_band: "6.4-6.9",
      ar_options: ["5.6-6.3", "6.4-6.9"],
    },
  ],
  topics: [],
  grades: [],
} as unknown as DifficultyOptions;

test("选蓝思自动带入默认 AR", () => {
  const ar = arForLexile(options, "530L-810L");
  assert.equal(ar.band, "2.5-3.5");
  assert.equal(ar.min, 2.5);
  assert.equal(ar.max, 3.5);
  assert.deepEqual(ar.choices, ["2.5-3.5"]);
});

test("920L-1120L 默认 6.4-6.9，可切到 5.6-6.3", () => {
  const def = arForLexile(options, "920L-1120L");
  assert.equal(def.band, "6.4-6.9");
  assert.deepEqual(def.choices, ["5.6-6.3", "6.4-6.9"]);
  const alt = arForLexile(options, "920L-1120L", "5.6-6.3");
  assert.equal(alt.band, "5.6-6.3");
  assert.equal(alt.min, 5.6);
  assert.equal(alt.max, 6.3);
});

test("非法 override 必须忽略（不能写入候选之外的 AR）", () => {
  const ar = arForLexile(options, "920L-1120L", "3.6-4.2");
  assert.equal(ar.band, "6.4-6.9");
});

test("没选蓝思 / 档位缺失 → 不猜值（AR 待配置）", () => {
  assert.equal(arForLexile(options, undefined).band, null);
  assert.equal(arForLexile(options, "999L-999L").band, null);
  assert.equal(arForLexile(null, "530L-810L").band, null);
});
