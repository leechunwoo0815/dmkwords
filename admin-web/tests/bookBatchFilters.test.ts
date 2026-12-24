// tests/bookBatchFilters.test.ts — 批 312：全选当前筛选结果批量上下架的筛选口径
import assert from "node:assert/strict";
import { test } from "node:test";

import { buildBookBulkFilters } from "../src/pages/book/batchFilters.ts";

const emptyDates = {
  created_from: undefined,
  created_to: undefined,
  deleted_from: undefined,
  deleted_to: undefined,
};

test("已下架页签 + 关键词 + 资源筛选 + 日期 → 与列表同名筛选项", () => {
  const f = buildBookBulkFilters({
    tab: "off",
    keyword: "批312",
    grade: "小学低年级",
    topic: "自然认知",
    arBand: "2.5-3.5",
    lexileBand: "430L-530L",
    hasCover: true,
    hasAudio: true,
    hasQuiz: true,
    dates: {
      created_from: "2026-12-01",
      created_to: "2026-12-24",
      deleted_from: undefined,
      deleted_to: undefined,
    },
  });
  assert.equal(f.status, 0, "已下架 tab 必须带 status=0 限定范围");
  assert.equal(f.keyword, "批312");
  assert.equal(f.has_cover, true);
  assert.equal(f.has_audio, true);
  assert.equal(f.has_quiz, true);
  assert.equal(f.grade, "小学低年级");
  assert.equal(f.topic, "自然认知");
  assert.equal(f.ar_band, "2.5-3.5");
  assert.equal(f.lexile_band, "430L-530L");
  assert.equal(f.created_from, "2026-12-01");
  assert.equal(f.created_to, "2026-12-24");
  assert.equal(f.ar_pending, false);
  assert.equal(f.no_cover, false);
});

test("上架中 tab → status=1；AR/质量页签各带对应筛选", () => {
  assert.equal(
    buildBookBulkFilters({
      tab: "on",
      keyword: "",
      grade: "",
      topic: "",
      arBand: "",
      lexileBand: "",
      hasCover: false,
      hasAudio: false,
      hasQuiz: false,
      dates: emptyDates,
    }).status,
    1
  );
  const ar = buildBookBulkFilters({
    tab: "ar",
    keyword: "",
    grade: "",
    topic: "",
    arBand: "",
    lexileBand: "",
    hasCover: false,
    hasAudio: false,
    hasQuiz: false,
    dates: emptyDates,
  });
  assert.equal(ar.ar_pending, true);
  assert.equal(ar.status, undefined);
  assert.equal(ar.keyword, undefined);
  const quality = buildBookBulkFilters({
    tab: "lexile_todo",
    keyword: "",
    grade: "",
    topic: "",
    arBand: "",
    lexileBand: "",
    hasCover: false,
    hasAudio: false,
    hasQuiz: false,
    dates: emptyDates,
  });
  assert.equal(quality.lexile_todo, true);
  assert.equal(quality.lexile_pending, false);
  assert.equal(quality.ar_irregular, false);
});

test("空筛选不带多余条件，只把日期对象原样带入", () => {
  const f = buildBookBulkFilters({
    tab: "all",
    keyword: "",
    grade: "",
    topic: "",
    arBand: "",
    lexileBand: "",
    hasCover: false,
    hasAudio: false,
    hasQuiz: false,
    dates: emptyDates,
  });
  assert.equal(f.keyword, undefined);
  assert.equal(f.status, undefined);
  assert.equal(f.grade, undefined);
  assert.equal(f.ar_pending, false);
  assert.equal(f.lexile_invalid, false);
  assert.equal(f.created_from, undefined);
});
