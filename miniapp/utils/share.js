// utils/share.js — 批 304（2026-12-22）：主要公开页的微信转发/朋友圈分享口径
// 背景：全仓此前只有阅读护照页有 onShareAppMessage、无任何 onShareTimeline，导致右上角
// 「…」里「转发/分享」在阅读空间等页面置灰。本目录只放统一标题/回退，页面只传公开信息：
// 禁止携带孩子真实姓名/家长手机号/child_id/订单退款等个人参数（标题文案归各页面显式传入）。
const DEFAULT_TITLE = 'DMK Reading 亲子阅读空间'
const HOME_PATH = '/pages/index/index'

// 开启右上角「转发给朋友」+「分享到朋友圈」菜单；API 缺失/老基础库/调用失败不阻断页面
function showShareMenu() {
  if (typeof wx === 'undefined' || typeof wx.showShareMenu !== 'function') return
  try {
    wx.showShareMenu({
      withShareTicket: false,
      menus: ['shareAppMessage', 'shareTimeline'],
      fail: () => {},
    })
  } catch (e) { /* 忽略：菜单不可用不阻断页面 */ }
}

function appMessage(config) {
  const c = config || {}
  return {
    title: c.title || DEFAULT_TITLE,
    path: c.path || HOME_PATH,
  }
}

function timeline(config) {
  const c = config || {}
  const out = { title: c.title || DEFAULT_TITLE }
  if (c.query) out.query = c.query
  return out
}

module.exports = {
  DEFAULT_TITLE,
  HOME_PATH,
  showShareMenu,
  appMessage,
  timeline,
}
