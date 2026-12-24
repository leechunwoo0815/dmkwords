// utils/local-session.js — 本地会话清理的**单一实现**（2026-11-29，B4-4 / 专家复审 R16）
//
// 为什么单开：同一件事原先写在两处——`utils/session.js` 的退出登录（清 5 个键 + 3 个 globalData）
// 与 `utils/request.js` 的 401 分支（**只清 token**）。于是"登录过期"和"主动退出"留下不同的残迹：
// 401 之后 `parent`/`children`/`currentChildId`/`demo_mode` 还在 storage 里，下次进页先渲染出
// 上一个孩子的数据（看起来像"没退干净"，也可能是越权观感的来源）。
//
// 纪律：**任何**清会话的动作都调这里；新增需要清理的键也只改这里（两处各写一份必然漂移）。

/** 需要从 storage 清掉的键（与 `session.js` 的登录态键一致；`media_ticket` 见 2026-12-09 批 262；访客键批 311）。 */
const SESSION_KEYS = [
  'token', 'parent', 'children', 'currentChildId', 'demo_mode', 'media_ticket',
  'guest_mode', 'guest_token',
]

/** 批 293（P3-03）：账号相关缓存——登出/401 后不得留给下一个账号继承。 */
const SCOPED_PREFIXES = [
  'order_keys_',
  'quiz_result_',
  'quiz_wrong_',
  'mw_quiz_progress_',
  'quiz_submit_key_',
]
const PRIVACY_KEYS = ['privacy_agreed', 'privacy_agreed_at', 'privacy_agreed_version']

function _clearScopedStorage() {
  PRIVACY_KEYS.forEach((k) => wx.removeStorageSync(k))
  try {
    if (typeof wx.getStorageInfoSync !== 'function') return
    const info = wx.getStorageInfoSync() || {}
    const keys = info.keys || []
    keys.forEach((k) => {
      if (typeof k === 'string' && SCOPED_PREFIXES.some((p) => k.indexOf(p) === 0)) {
        wx.removeStorageSync(k)
      }
    })
  } catch (e) {
    /* 存储枚举失败不阻断退出/换号 */
  }
}

/** 清本地会话：storage 键 + `app.globalData` 三块。幂等，可在任何时机调用。 */
function clearLocalSession() {
  SESSION_KEYS.forEach((k) => wx.removeStorageSync(k))
  _clearScopedStorage()
  // 批 292（P0-03）：让 session 的在途孩子刷新失效（递增代际 + 清 _inflight/节流）——
  // 否则 A 账号在途响应会在 B 登录后覆盖 children/currentChildId。
  try {
    require('./session').invalidate()
  } catch (e) {
    /* 旧包无该模块：忽略 */
  }
  // 内存里的媒体短票也要清：只删 storage 不清模块变量，重新登录后会用上一个账号的票取图
  try {
    require('./media-ticket').clear()
  } catch (e) {
    /* 旧包无该模块：忽略 */
  }
  const app = getApp()
  if (app && app.globalData) {
    app.globalData.token = ''
    app.globalData.userInfo = null
    app.globalData.currentChild = null
  }
}

module.exports = { clearLocalSession, SESSION_KEYS, SCOPED_PREFIXES, PRIVACY_KEYS }
