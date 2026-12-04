// src/utils/configFilter.ts — 配置页筛选（B-18，2026-12-04）
//
// 为什么抽成纯函数：配置项 60+ 条，人工滚动找键是主要使用方式；搜索/分类的组合口径
// 必须能直测（"搜不到" 到底是筛掉了还是没有这项，两者对运营的含义完全不同）。
export type ConfigRow = {
  config_key: string;
  display_name?: string | null;
  description?: string | null;
  config_value?: string | null;
  category: string;
};

/** 分类过滤（"全部" = 不过滤）。 */
export function byCategory<T extends ConfigRow>(rows: T[], category: string): T[] {
  return category === "全部" ? rows : rows.filter((r) => r.category === category);
}

/** 关键字过滤：键名 / 中文名 / 说明 / 当前值 / 分类，任一包含即命中（大小写不敏感，两侧去空格）。 */
export function byKeyword<T extends ConfigRow>(rows: T[], keyword: string): T[] {
  const kw = keyword.trim().toLowerCase();
  if (!kw) return rows;
  return rows.filter((r) =>
    [r.config_key, r.display_name, r.description, r.config_value, r.category]
      .filter((v) => v !== null && v !== undefined && v !== "")
      .some((v) => String(v).toLowerCase().includes(kw)),
  );
}

/** 两步合成：先分类再关键字（顺序无关，但保持与 UI 一致的阅读顺序）。 */
export function filterConfigs<T extends ConfigRow>(
  rows: T[],
  category: string,
  keyword: string,
): T[] {
  return byKeyword(byCategory(rows, category), keyword);
}
