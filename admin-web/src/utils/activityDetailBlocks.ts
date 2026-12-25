// utils/activityDetailBlocks.ts — 活动图文详情只读渲染的块过滤（批 314）
//
// 管理端只读详情与编辑弹窗共用同一份后端原始块（`detail_blocks`）；这里只做纯展示过滤：
// 空段落/无路径图片不渲染，图片取 basename 交给 `activityDetailImageUrl` 拼鉴权 URL；
// 顺序即保存顺序（后端写入时已按数组顺序存）。

export interface ActivityDetailBlockInput {
  type?: string | null;
  text?: string | null;
  path?: string | null;
  caption?: string | null;
}

export type VisibleActivityDetailBlock =
  | { kind: "paragraph"; text: string }
  | { kind: "image"; name: string; caption: string };

export function visibleActivityDetailBlocks(
  blocks: readonly ActivityDetailBlockInput[] | null | undefined,
): VisibleActivityDetailBlock[] {
  const out: VisibleActivityDetailBlock[] = [];
  for (const block of blocks || []) {
    if (!block) continue;
    if (block.type === "paragraph") {
      const text = (block.text || "").trim();
      if (text) out.push({ kind: "paragraph", text });
    } else if (block.type === "image") {
      const name = (block.path || "").trim().split("/").filter(Boolean).pop() || "";
      if (name) out.push({ kind: "image", name, caption: (block.caption || "").trim() });
    }
  }
  return out;
}
