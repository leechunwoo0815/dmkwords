// miniapp/utils/media-ticket.js — 10 分钟家长媒体短票（2026-12-09 批 262）
//
// 背景：小程序 `<image>` / `InnerAudioContext` 带不了 Authorization 头，只能把
// **30 天家长 JWT** 拼进 URL。批 260 已给管理端做了 10 分钟媒体票据；这里补家长侧。
//
// 用法：
//   - `ensure(force, {bypassBackoff})`：登录后 / App.onShow 预取（异步，失败静默）；
//     显式用户重试可传 `bypassBackoff:true` 立即清退避/冷却；
//   - `authQuery(options)`：拼 URL 时同步调用——默认**票据优先，token 回退**（图片/旧调用兼容）；
//     音频 URL 传 `{allowToken:false}` 只返回短票（无票回空，由 reader 先 ensure，不回退长 token）；
//   - `clear()`：媒体 401 或退出登录时清掉，下次重取。
//
// 缓存：内存 + storage（提前 30 秒过期），跨冷启动复用；票据本身 10 分钟。
const STORAGE_KEY = 'media_ticket'
const EARLY_EXPIRE_MS = 30 * 1000

let ticket = ''
let expiresAt = 0
let inflight = null
// 批 290B（P1-11 / S602）：前台续票定时器——原先只在 App.onShow/登录取票，
// 前台停留超过 10 分钟后票据过期回退 30 天长 token。
let renewTimer = null
// 批 292（P2-06）：取票失败退避重试（单飞 + 指数退避 + 上限），避免 authQuery / onShow
// 反复触发时形成请求风暴；clear() 清掉定时器与退避状态。
let retryTimer = null
let retryCount = 0
let nextAttemptAt = 0
const MAX_TICKET_RETRIES = 3
// 批 287：清理代数。登出/换账号 clear() 后，之前在途的取票响应即使回来也不得回写
// 内存或 storage（否则新账号/未登录状态会拿旧账号短票去请求媒体）。
let generation = 0

function _clearRenewTimer() {
  if (renewTimer) {
    clearTimeout(renewTimer)
    renewTimer = null
  }
}

function _clearRetryTimer() {
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
}

function _scheduleRenew(expiresIn) {
  _clearRenewTimer()
  const seconds = Number(expiresIn) || 600
  const delayMs = Math.max(60, seconds - 60) * 1000
  renewTimer = setTimeout(() => {
    renewTimer = null
    ensure(true)
  }, delayMs)
  // Node 自检环境：不让续票定时器挂住进程退出
  if (renewTimer && typeof renewTimer.unref === 'function') renewTimer.unref()
}

function _scheduleRetry() {
  if (!wx.getStorageSync('token')) return
  if (retryTimer) return
  if (retryCount >= MAX_TICKET_RETRIES) {
    // 批 298（专家复查必修 ②）：重试耗尽进入 60 秒冷却，但**必须排恢复定时器**——
    // 原先只设 nextAttemptAt 不排定时器：冷却期内 ensure(true) 被挡、到期也无人再取票，
    // 播放页「重试」按钮直走 loadDetailAndInit→ensure() 同样被挡，形成无效重试死锁。
    const cooldownMs = 60000
    nextAttemptAt = Date.now() + cooldownMs
    retryTimer = setTimeout(() => {
      retryTimer = null
      nextAttemptAt = 0
      retryCount = 0
      if (wx.getStorageSync('token')) ensure(true)
    }, cooldownMs)
    if (retryTimer && typeof retryTimer.unref === 'function') retryTimer.unref()
    return
  }
  const delayMs = Math.min(30000, 2000 * Math.pow(2, retryCount))
  retryCount += 1
  nextAttemptAt = Date.now() + delayMs
  retryTimer = setTimeout(() => {
    retryTimer = null
    nextAttemptAt = 0
    if (wx.getStorageSync('token')) ensure(true)
  }, delayMs)
  if (retryTimer && typeof retryTimer.unref === 'function') retryTimer.unref()
}

function loadFromStorage() {
  if (ticket) return
  try {
    const saved = wx.getStorageSync(STORAGE_KEY)
    if (saved && saved.ticket && saved.expires_at) {
      ticket = saved.ticket
      expiresAt = Number(saved.expires_at) || 0
    }
  } catch (e) {
    /* 读缓存失败按无票处理（回退 token） */
  }
}

function get() {
  loadFromStorage()
  return ticket && Date.now() < expiresAt - EARLY_EXPIRE_MS ? ticket : ''
}

/**
 * 拼媒体鉴权 query。
 * `options.allowToken === false`（批 297/A-P2-01）：只返回 10 分钟短票，无票返回空
 * （调用方先 `ensure()` 取票），不再把 30 天家长 JWT 拼进音频 URL；默认仍兼容
 * 图片等旧调用（无票回退 token）。
 */
function authQuery(options = {}) {
  const allowToken = options.allowToken !== false
  const t = get()
  if (t) return `ticket=${encodeURIComponent(t)}`
  const token = wx.getStorageSync('token')
  // 批 311：访客态没有家长 token/短票，图片 URL 用访客只读 token（仅公开封面/活动图接受）。
  if (!token) {
    try {
      const guest = require('./guest')
      if (guest.isGuest()) {
        const gt = guest.getToken()
        return gt ? `token=${encodeURIComponent(gt)}` : ''
      }
    } catch (e) { /* 旧包无 guest 模块：忽略 */ }
  }
  // 无有效票时后台续一张（本次仍按既有口径回退 token，下次拼 URL 用新票）。
  // 批 292：退避期内不再触发新请求（避免每次拼 URL 都 ensure(true) 造成风暴）。
  if (token && !retryTimer && Date.now() >= nextAttemptAt) ensure(true)
  if (!allowToken) return ''
  return token ? `token=${encodeURIComponent(token)}` : ''
}

function clear() {
  generation += 1
  _clearRenewTimer()
  _clearRetryTimer()
  retryCount = 0
  nextAttemptAt = 0
  ticket = ''
  expiresAt = 0
  inflight = null
  try {
    wx.removeStorageSync(STORAGE_KEY)
  } catch (e) {
    /* ignore */
  }
}

function ensure(force, options = {}) {
  const existing = get()
  if (existing && !force) return Promise.resolve(existing)
  if (!wx.getStorageSync('token')) return Promise.resolve('')
  if (inflight) return inflight
  // 批 298：显式用户重试（bypassBackoff）立即清退避/冷却并重新取票——
  // 否则冷却期内「重试」按钮发出的 ensure() 会被下一行直接拦成空，按钮形同虚设。
  if (options && options.bypassBackoff) {
    _clearRetryTimer()
    retryCount = 0
    nextAttemptAt = 0
  }
  // 批 292：失败退避期内不接受任何自动触发（含 force）；到期后由 retryTimer 调 ensure(true)
  if (Date.now() < nextAttemptAt) return Promise.resolve('')
  // 延迟 require：避免模块被 require 时就去取 getApp（onLaunch 阶段 app 可能未就绪）
  const req = require('./request')
  const myGen = generation
  let pending = null
  pending = req
    .post('/api/miniapp/media-ticket', {})
    .then((r) => {
      if (myGen !== generation) return '' // 期间 clear() 过：旧会话的票作废
      if (!r || !r.ticket) return ''
      ticket = r.ticket
      expiresAt = Date.now() + Number(r.expires_in || 600) * 1000
      try {
        wx.setStorageSync(STORAGE_KEY, { ticket, expires_at: expiresAt })
      } catch (e) {
        /* 存不下只影响冷启动复用，不影响本次 */
      }
      retryCount = 0
      nextAttemptAt = 0
      _clearRetryTimer()
      // 到期前 60 秒自动续票（clear() 会取消定时器）
      _scheduleRenew(r.expires_in)
      return ticket
    })
    .catch(() => '') // 取票失败：返回空（调用方音频侧不建实例；图片侧默认 authQuery 仍回退 token）
    .then((v) => {
      if (inflight === pending) inflight = null
      if (myGen === generation && !v) _scheduleRetry()
      return v
    })
  inflight = pending
  return pending
}

module.exports = {
  get,
  authQuery,
  ensure,
  clear,
}
