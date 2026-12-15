// admin-web/src/pages/monitor/range.ts — 运维监控「时间窗」唯一口径（2026-12-02）
//
// 甲方原话：「不仅要有 10 分钟的，应该可以选择的，比如我想看一个小时内的，或者 12 小时内的，
// 或者 24 小时内的，应该都可以自由的选择，方便我以后的运维工作，可以及时发现服务器的性能问题。」
//
// 设计：**窗口长度用分钟表达**（而不是小时 + 裁剪分钟）。原实现 30 分钟视图靠「拉 1 小时再裁一半」，
// 自定义窗口（45 分钟 / 2 小时）根本表达不出来；现在统一走服务端 `?minutes=`（5–1440），
// 页面与图表只认一个数：`windowMinutes`。
//
// 纯函数（`node --experimental-strip-types --test` 直测）：
//   · rangeMinutes(key, custom)：预设 → 分钟；自定义 → 用户选的分钟
//   · formatWindow(minutes)：人类可读（45 分钟 / 2 小时 / 1 天 2 小时）
//   · pointsToCsv(points, windowMinutes)：导出当前区间的全部原始列（运维留证/复盘用）

export type RangeKey =
  | "10m"
  | "30m"
  | "1h"
  | "3h"
  | "6h"
  | "12h"
  | "24h"
  | "custom";

export type RangeSpec = {
  key: RangeKey;
  label: string;
  /** 窗口长度（分钟）；`custom` 用用户选择值 */
  minutes: number;
  /** 10 分钟走浏览器实时点（每 10 秒追加），其余走服务端历史采样 */
  live?: boolean;
};

export const RANGES: RangeSpec[] = [
  { key: "10m", label: "10 分钟", minutes: 10, live: true },
  { key: "30m", label: "30 分钟", minutes: 30 },
  { key: "1h", label: "1 小时", minutes: 60 },
  { key: "3h", label: "3 小时", minutes: 180 },
  { key: "6h", label: "6 小时", minutes: 360 },
  { key: "12h", label: "12 小时", minutes: 720 },
  { key: "24h", label: "24 小时", minutes: 1440 },
  { key: "custom", label: "自定义", minutes: 0 },
];

/** 自定义窗口边界与服务端一致（`?minutes=` 5–1440）。 */
export const CUSTOM_MIN_MINUTES = 15;
export const CUSTOM_MAX_MINUTES = 1440;
export const CUSTOM_STEP_MINUTES = 15;
export const CUSTOM_DEFAULT_MINUTES = 180;

export function rangeMinutes(key: RangeKey, customMinutes: number): number {
  if (key === "custom") {
    return Math.min(CUSTOM_MAX_MINUTES, Math.max(CUSTOM_MIN_MINUTES, Math.round(customMinutes)));
  }
  const spec = RANGES.find((r) => r.key === key) ?? RANGES[0]!;
  return spec.minutes;
}

/** 人类可读窗口长度：45 分钟 / 2 小时 / 1 天 2 小时。 */
export function formatWindow(minutes: number): string {
  const m = Math.max(0, Math.round(minutes));
  if (m < 60) return `${m} 分钟`;
  const hours = Math.floor(m / 60);
  const rest = m % 60;
  if (hours < 24) return rest === 0 ? `${hours} 小时` : `${hours} 小时 ${rest} 分`;
  const days = Math.floor(hours / 24);
  const h = hours % 24;
  return h === 0 ? `${days} 天` : `${days} 天 ${h} 小时`;
}

/** 采样粒度的人话（与服务端 60/120/300 秒一致）。 */
export function stepLabel(stepSeconds: number, live: boolean): string {
  if (live) return "10 秒";
  if (stepSeconds >= 300) return "5 分钟";
  if (stepSeconds >= 120) return "2 分钟";
  return "1 分钟";
}

export type CsvPoint = {
  ts: number;
  label: string;
  cpu: number;
  memApp: number;
  memCache: number;
  memFree: number;
  load1: number;
  load5: number;
  load15: number;
  rx: number;
  tx: number;
  diskRead: number;
  diskWrite: number;
  requests: number;
  errors: number;
  p95: number;
};

const CSV_HEADER = [
  "时间",
  "CPU%",
  "内存-应用%",
  "内存-缓存%",
  "内存-空闲%",
  "负载1m",
  "负载5m",
  "负载15m",
  "网络入kB/s",
  "网络出kB/s",
  "磁盘读kB/s",
  "磁盘写kB/s",
  "请求次/分",
  "错误次/分",
  "P95ms",
].join(",");

/** 区间数据 → CSV（每点一行；时间用本地时间，运维和服务器日志对得上）。 */
export function pointsToCsv(points: CsvPoint[]): string {
  const rows = points.map((p) => {
    const at = new Date(p.ts);
    const stamp = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-${String(
      at.getDate(),
    ).padStart(2, "0")} ${String(at.getHours()).padStart(2, "0")}:${String(at.getMinutes()).padStart(
      2,
      "0",
    )}:${String(at.getSeconds()).padStart(2, "0")}`;
    return [
      stamp,
      p.cpu.toFixed(1),
      p.memApp.toFixed(1),
      p.memCache.toFixed(1),
      p.memFree.toFixed(1),
      p.load1.toFixed(2),
      p.load5.toFixed(2),
      p.load15.toFixed(2),
      p.rx.toFixed(1),
      p.tx.toFixed(1),
      p.diskRead.toFixed(1),
      p.diskWrite.toFixed(1),
      p.requests.toFixed(1),
      p.errors.toFixed(1),
      p.p95.toFixed(0),
    ].join(",");
  });
  return [CSV_HEADER, ...rows].join("\n");
}
