// tests/activityDetailBlocks.test.ts — 管理端活动详情图文块过滤（批 314）
import assert from "node:assert/strict";
import { test } from "node:test";

import { visibleActivityDetailBlocks } from "../src/utils/activityDetailBlocks.ts";

test("段落与配图按保存顺序输出，图片取 basename 并保留图注", () => {
  const out = visibleActivityDetailBlocks([
    { type: "paragraph", text: "  第一段亮点\n第二行  " },
    { type: "image", path: "activity_detail/12_abc123.jpg", caption: " 现场图 " },
    { type: "paragraph", text: "第二段" },
    { type: "image", path: "activity_detail/12_def456.jpg", caption: "" },
  ]);
  assert.deepEqual(out, [
    { kind: "paragraph", text: "第一段亮点\n第二行" },
    { kind: "image", name: "12_abc123.jpg", caption: "现场图" },
    { kind: "paragraph", text: "第二段" },
    { kind: "image", name: "12_def456.jpg", caption: "" },
  ]);
});

test("过滤空段落、无路径图片与脏数据；空输入返回空数组", () => {
  assert.deepEqual(
    visibleActivityDetailBlocks([
      { type: "paragraph", text: "   " },
      { type: "paragraph", text: null },
      { type: "image", path: "", caption: "无图" },
      { type: "image", path: "activity_detail/12_only-name.jpg" },
      { type: "video", text: "非法类型" },
    ]),
    [{ kind: "image", name: "12_only-name.jpg", caption: "" }],
  );
  assert.deepEqual(visibleActivityDetailBlocks(null), []);
  assert.deepEqual(visibleActivityDetailBlocks(undefined), []);
});
