// miniapp/utils/playback.js — 播放结束位置（2026-12-07，纯函数便于自检）
//
// 为什么单独抽出来：`onEnded` 里"记到哪一秒"决定覆盖率/完播/测验解锁，历史上改过两次：
//   · 2026-08：用 total 兜底（末段不丢，但登记时长 > 实际音频时会虚报 100%）；
//   · 2026-11：改成"最后有效位置"（不虚报，但整秒取整常比总时长少 1 秒 → 97.x%）；
//   · 2026-12（甲方报障）：以真实音频结束为准，允许 2 秒误差吸附到结尾；
//     实际音频明显短于登记时长（60s vs 178s）仍如实上报。
// 纯函数放这里，`scripts/miniapp_selftest.js` 直接跑边界，不用起页面/音频桩。
function endPosition(total, actualDuration, lastPos) {
  const t = Math.max(0, Math.floor(Number(total) || 0))
  const a = Number(actualDuration) || 0
  const lastF = Math.max(0, Number(lastPos) || 0)
  const lastCeil = Math.ceil(lastF)
  if (a > 0) {
    // 真实音频走完：与登记时长差 ≤2 秒视为同一条（整秒/元数据误差），直接记满
    if (t > 0 && a >= t - 2) return t
    return t > 0 ? Math.min(t, Math.ceil(a)) : Math.ceil(a)
  }
  // iOS：audio.duration 恒 0 → 回退最后有效位置（向上取整保留 33.9→34 的末段），按 2 秒容差吸附
  // 批 296（A-P2-06）：无实际时长且无有效末位（lastPos<=0）时返回 0，不得回退 total 虚报完播
  if (t > 0 && lastCeil >= t - 2) return t
  return lastCeil
}

module.exports = { endPosition }
