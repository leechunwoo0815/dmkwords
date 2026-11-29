// utils/local-session.js — 本地会话清理的**单一实现**（2026-11-29，B4-4 / 专家复审 R16）
//
// 为什么单开：同一件事原先写在两处——`utils/session.js` 的退出登录（清 5 个键 + 3 个 globalData）
// 与 `utils/request.js` 的 401 分支（**只清 token**）。于是"登录过期"和"主动退出"留下不同的残迹：
// 401 之后 `parent`/`children`/`currentChildId`/`demo_mode` 还在 storage 里，下次进页先渲染出
// 上一个孩子的数据（看起来像"没退干净"，也可能是越权观感的来源）。
//
// 纪律：**任何**清会话的动作都调这里；新增需要清理的键也只改这里（两处各写一份必然漂移）。

/** 需要从 storage 清掉的键（与 `session.js` 的登录态键一致；`demo_mode` 见 2026-11-12 只读演示）。 */
const SESSION_KEYS = ['token', 'parent', 'children', 'currentChildId', 'demo_mode']

/** 清本地会话：storage 键 + `app.globalData` 三块。幂等，可在任何时机调用。 */
function clearLocalSession() {
  SESSION_KEYS.forEach((k) => wx.removeStorageSync(k))
  const app = getApp()
  if (app && app.globalData) {
    app.globalData.token = ''
    app.globalData.userInfo = null
    app.globalData.currentChild = null
  }
}

module.exports = { clearLocalSession, SESSION_KEYS }
