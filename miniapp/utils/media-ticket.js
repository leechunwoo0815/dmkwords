// miniapp/utils/media-ticket.js — 10 分钟家长媒体短票（2026-12-09 批 262）
//
// 背景：小程序 `<image>` / `InnerAudioContext` 带不了 Authorization 头，只能把
// **30 天家长 JWT** 拼进 URL。批 260 已给管理端做了 10 分钟媒体票据；这里补家长侧。
//
// 用法：
//   - `ensure()`：登录后 / App.onShow 预取（异步，失败静默）；
//   - `authQuery()`：拼 URL 时同步调用——**票据优先，token 回退**（旧后端/取票失败兼容）；
//   - `clear()`：媒体 401 或退出登录时清掉，下次重取。
//
// 缓存：内存 + storage（提前 30 秒过期），跨冷启动复用；票据本身 10 分钟。
const STORAGE_KEY = 'media_ticket'
const EARLY_EXPIRE_MS = 30 * 1000

let ticket = ''
let expiresAt = 0
let inflight = null
// 批 287：清理代数。登出/换账号 clear() 后，之前在途的取票响应即使回来也不得回写
// 内存或 storage（否则新账号/未登录状态会拿旧账号短票去请求媒体）。
let generation = 0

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

function authQuery() {
  const t = get()
  if (t) return `ticket=${encodeURIComponent(t)}`
  const token = wx.getStorageSync('token')
  return token ? `token=${encodeURIComponent(token)}` : ''
}

function clear() {
  generation += 1
  ticket = ''
  expiresAt = 0
  inflight = null
  try {
    wx.removeStorageSync(STORAGE_KEY)
  } catch (e) {
    /* ignore */
  }
}

function ensure(force) {
  const existing = get()
  if (existing && !force) return Promise.resolve(existing)
  if (!wx.getStorageSync('token')) return Promise.resolve('')
  if (inflight) return inflight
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
      return ticket
    })
    .catch(() => '') // 取票失败：继续用 ?token=，不打断页面
    .then((v) => {
      if (inflight === pending) inflight = null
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
