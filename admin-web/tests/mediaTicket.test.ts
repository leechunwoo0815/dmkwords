// tests/mediaTicket.test.ts — 媒体短时票据（2026-12-08 审计 P1-08）
//
// 判据：媒体 URL 的鉴权 query **票据优先**；没有票据时回退长期 token（兼容期）。
import assert from "node:assert/strict";
import { test } from "node:test";

import { clearMediaTicket, mediaAuthQuery, setMediaTicket } from "../src/api/client.ts";

function fakeStorage(token: string | null): void {
  (globalThis as unknown as { localStorage: Storage }).localStorage = {
    getItem: (k: string) => (k === "dmkwords_admin_token" ? token : null),
    setItem: () => {},
    removeItem: () => {},
    clear: () => {},
    key: () => null,
    length: 0,
  } as unknown as Storage;
}

test("媒体鉴权 query：无票据时回退长期 token（兼容期）", () => {
  fakeStorage("tok-123");
  clearMediaTicket();
  assert.equal(mediaAuthQuery({ v: "9" }), "v=9&token=tok-123");
});

test("媒体鉴权 query：有票据时优先用 ticket，且不再带 token", () => {
  fakeStorage("tok-123");
  setMediaTicket("short-ticket", 600);
  const qs = mediaAuthQuery();
  assert.equal(qs, "ticket=short-ticket");
  assert.ok(!qs.includes("token="));
});
