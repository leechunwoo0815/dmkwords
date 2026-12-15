// admin-web/src/pages/book/lexileAr.ts — 蓝思 → AR 自动带入（2026-12-07）
//
// 甲方口径：新建/编辑书目**只让运营选蓝思**，AR 由蓝思自动带入；查询/筛选不受影响。
// 对照关系由后端下发（`difficulty-options` 每档带 `ar_band` + `ar_options`），前端不抄表。
//
// 兜底：接口没回来 / 档位缺失 → 返回空（AR 待配置），绝不猜一个值写库。
import type { DifficultyOptions, LexileBand } from "../../api/catalog";

export interface ArFromLexile {
  /** 最终写入的 AR 档原文（null = 不写/清空，由调用方决定） */
  band: string | null;
  min: number | null;
  max: number | null;
  /** 该蓝思档可选的 AR（通常 1 个；920L-1120L 为 2 个） */
  choices: string[];
}

export function findLexileBand(
  options: DifficultyOptions | null | undefined,
  value?: string | null
): LexileBand | undefined {
  if (!options || !value) return undefined;
  return options.lexile_bands.find((b) => b.value === value);
}

export function arForLexile(
  options: DifficultyOptions | null | undefined,
  lexile?: string | null,
  override?: string | null
): ArFromLexile {
  const hit = findLexileBand(options, lexile);
  if (!hit) return { band: null, min: null, max: null, choices: [] };
  const choices = hit.ar_options?.length ? hit.ar_options : [hit.ar_band];
  const band = override && choices.includes(override) ? override : hit.ar_band;
  const arBand = (options?.ar_bands ?? []).find((b) => b.value === band);
  return {
    band,
    min: arBand ? arBand.min : null,
    max: arBand ? arBand.max : null,
    choices,
  };
}
