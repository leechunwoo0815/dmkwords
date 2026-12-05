/**
 * 品牌/文案（模板复用点，2026-11-04；B-11 2026-12-05 改为「接口优先 + 常量兜底」）
 *
 * 目的：这套后台要做成**可复用模板**——换项目/换门店时不该去 20 个页面里搜"DmkWords"，
 * 也不该为了改个馆名重新打包发版。所以：
 * - `BRAND` = **兜底常量**（接口挂了也要有字标，不能显示空白侧栏）；
 * - `useBranding()` = 启动后读 `GET /api/miniapp/brand`（配置中心 6 个「品牌」键，60s 缓存），
 *   成功则覆盖 `name` / `subtitle`；失败静默退回常量（不弹错、不阻塞登录）。
 *
 * 换项目仍需改这里的常量（新项目第一次启动、配置中心还没填时用）。
 */
import { useEffect, useState } from "react";

import { apiGetBrand, type Brand } from "./api/admin";

export const BRAND = {
  /** 侧栏字标 */
  name: "DmkWords",
  /** 侧栏字标里的方块字母（企业风） */
  mark: "D",
  /** 登录页/浏览器标题 */
  title: "DmkWords 管理后台",
  /** 侧栏副标题 */
  subtitle: "少儿英语分级阅读 · 馆内管理",
  /** 登录页说明 */
  loginSubtitle: "馆内经营与借阅管理 · 仅限已授权员工登录",
  /** 浏览器标题后缀（`<页面名> · <suffix>`） */
  documentSuffix: "DmkWords 管理后台",
} as const;

/** 品牌运行时值（常量 + 接口覆盖后的结果）。 */
export interface Branding {
  name: string;
  mark: string;
  title: string;
  subtitle: string;
  documentSuffix: string;
  /** 门店信息（地址/电话/营业时间；空串 = 未填，页面不显示占位符） */
  store: Pick<Brand, "store_name" | "address" | "phone" | "hours" | "configured"> | null;
}

const FALLBACK: Branding = {
  name: BRAND.name,
  mark: BRAND.mark,
  title: BRAND.title,
  subtitle: BRAND.subtitle,
  documentSuffix: BRAND.documentSuffix,
  store: null,
};

function merge(brand: Brand | null): Branding {
  if (!brand) return FALLBACK;
  const name = brand.name?.trim() || BRAND.name;
  return {
    name,
    mark: name.slice(0, 1).toUpperCase() || BRAND.mark,
    title: `${name} 管理后台`,
    subtitle: brand.subtitle?.trim() || BRAND.subtitle,
    documentSuffix: `${name} 管理后台`,
    store: {
      store_name: brand.store_name,
      address: brand.address,
      phone: brand.phone,
      hours: brand.hours,
      configured: brand.configured,
    },
  };
}

/**
 * 读品牌（接口优先、常量兜底）。
 *
 * 失败不提示：这是"装饰性"数据，公开接口抖动时不该让管理端弹错；
 * 但**有值时一定用值**——运营改了馆名，侧栏必须跟着变。
 */
export function useBranding(): Branding {
  const [brand, setBrand] = useState<Branding>(FALLBACK);
  useEffect(() => {
    let alive = true;
    apiGetBrand()
      .then((remote) => {
        if (alive) setBrand(merge(remote));
      })
      .catch(() => {
        /* 静默兜底：保留常量 */
      });
    return () => {
      alive = false;
    };
  }, []);
  return brand;
}
