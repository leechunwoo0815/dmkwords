// utils/chartHover.ts — 图表悬停坐标 → 最近数据点索引（批 306）
//
// 为什么单独抽纯函数：SVG 带 viewBox + 默认 preserveAspectRatio="xMidYMid meet"，
// 容器比 viewBox 宽时内容会按高度缩放并水平居中；若用整张 SVG 的宽度折算 clientX，
// 左右两端会系统性偏移（越靠边偏差越大，选不到首尾数据点）。
// 正确做法是以**实际绘图区**（捕获层 <rect>）的 bounding rect 为基准取 0..1 比例。
export function plotHoverIndex(
  clientX: number,
  rect: { left: number; width: number },
  count: number,
): number {
  if (count <= 1) return 0;
  if (!Number.isFinite(clientX) || !Number.isFinite(rect.left) || !Number.isFinite(rect.width)) {
    return 0;
  }
  if (rect.width <= 0) return 0;
  const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
  return Math.round(ratio * (count - 1));
}
