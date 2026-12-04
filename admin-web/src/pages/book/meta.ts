// 图书详情的副本状态表（第两百一十四批：从 BookDetail.tsx 抽出）
import type { Book } from "../../api/catalog";
export const COPY_STATUS_LABEL: Record<string, string> = {
  available: "在馆",
  reserved: "预约锁定",
  borrowed: "已借出",
  maintenance: "维护中",
  lost: "遗失",
};

export const COPY_STATUS_COLOR: Record<string, string> = {
  available: "green",
  reserved: "blue",
  borrowed: "orange",
  maintenance: "default",
  lost: "red",
};

// R3：副本状态下拉按当前状态动态渲染（后端转移矩阵的运维安全子集；
// available→reserved/borrowed 不开放手工转移——预约/借阅必须走各自业务流程）
export const COPY_STATUS_TRANSITIONS: Record<string, { value: string; label: string }[]> = {
  available: [
    { value: "maintenance", label: "转维护" },
    { value: "lost", label: "标记遗失" },
  ],
  reserved: [
    { value: "available", label: "释放锁定" },
    { value: "maintenance", label: "转维护" },
  ],
  borrowed: [],
  maintenance: [
    { value: "available", label: "恢复在馆" },
    { value: "lost", label: "标记遗失" },
  ],
  lost: [
    { value: "available", label: "找回恢复" },
    { value: "maintenance", label: "转维护" },
  ],
};

/** AR 展示口径（N3）：有范围 → `min-max`；只有存量单值 `ar_level` → 原值；都没有 → null（"待配置"）。 */
export function arRangeText(book: Book): string | null {
  if (
    book.ar_min !== null &&
    book.ar_min !== undefined &&
    book.ar_max !== null &&
    book.ar_max !== undefined
  ) {
    return `${book.ar_min}-${book.ar_max}`;
  }
  return book.ar_level || null;
}
