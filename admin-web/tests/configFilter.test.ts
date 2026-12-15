// tests/configFilter.test.ts — B-18：配置页搜索/分类筛选（2026-12-04）
//
// 运营现场：配置项 60+，改押金/借期先得滚动找键。判据要能回答"搜不到时，
// 是搜索筛掉了这一项，还是库里根本没有这个配置"——两者对运营的含义完全不同。
import assert from "node:assert/strict";
import { test } from "node:test";

import { byCategory, byKeyword, filterConfigs } from "../src/utils/configFilter.ts";

const rows = [
  {
    config_key: "deposit_amount",
    display_name: "押金金额",
    description: "入会时收取的押金（元）",
    config_value: "200",
    category: "资金",
  },
  {
    config_key: "borrow_days",
    display_name: "借期",
    description: "单次借阅天数",
    config_value: "14",
    category: "借阅",
  },
  {
    config_key: "quiz_questions_per_book",
    display_name: "每本测验题数",
    description: "上架完整性要求",
    config_value: "5",
    category: "测验",
  },
];

test("分类筛选：全部不过滤，具体分类只留本类", () => {
  assert.equal(byCategory(rows, "全部").length, 3);
  assert.deepEqual(
    byCategory(rows, "资金").map((r) => r.config_key),
    ["deposit_amount"],
  );
});

test("关键字命中键名 / 中文名 / 说明 / 当前值", () => {
  assert.deepEqual(
    byKeyword(rows, "deposit").map((r) => r.config_key),
    ["deposit_amount"],
  );
  assert.deepEqual(
    byKeyword(rows, "押金").map((r) => r.config_key),
    ["deposit_amount"],
  );
  assert.deepEqual(
    byKeyword(rows, "天数").map((r) => r.config_key),
    ["borrow_days"],
  );
  assert.deepEqual(
    byKeyword(rows, "5").map((r) => r.config_key),
    ["quiz_questions_per_book"],
  );
});

test("大小写与两侧空格不影响命中；空关键字返回全部", () => {
  assert.deepEqual(
    byKeyword(rows, "  DEPOSIT ").map((r) => r.config_key),
    ["deposit_amount"],
  );
  assert.equal(byKeyword(rows, "   ").length, 3);
});

test("分类 + 关键字取交集（跨类关键字不误留）", () => {
  assert.deepEqual(
    filterConfigs(rows, "资金", "押金").map((r) => r.config_key),
    ["deposit_amount"],
  );
  assert.deepEqual(filterConfigs(rows, "借阅", "押金"), []);
});

test("null/空字段不参与命中，也不会抛错", () => {
  const withNulls = [
    { config_key: "x_key", display_name: null, description: null, config_value: null, category: "杂项" },
  ];
  assert.equal(byKeyword(withNulls, "x_key").length, 1);
  assert.equal(byKeyword(withNulls, "null").length, 0, "字符串 'null' 不该命中空值");
});
