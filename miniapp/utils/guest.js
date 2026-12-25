// utils/guest.js — 访客只读会话（批 311）
//
// 与正常的家长登录态（token/parent/children）以及审核用 demo_mode 刻意分开：
// - 访客只存 guest_mode + guest_token 两个键，不写 token，不触达任何个人数据；
// - 只允许白名单页面；路由守卫把访客送回阅读空间，不能进首页/书架/阅读圈/我的等；
// - 后端 guest JWT 也按白名单接口校验，音频/个人/写接口一律拒绝。
const MODE_KEY = 'guest_mode'
const TOKEN_KEY = 'guest_token'

const GUEST_ROUTES = [
  'pages/books/books',
  'pages/reading-pkg/book-detail/book-detail',
  'pages/activity-pkg/activity-list/activity-list',
  'pages/activity-pkg/activity-detail/activity-detail',
  'pages/activity-pkg/visitor-signup/visitor-signup',
  'pages/member-pkg/purchase/purchase',
  'pages/agreement/privacy-policy/privacy-policy',
  'pages/agreement/service-agreement/service-agreement',
  'pages/login/login',
]

function isGuest() {
  try {
    return wx.getStorageSync(MODE_KEY) === true && !!wx.getStorageSync(TOKEN_KEY)
  } catch (e) {
    return false
  }
}

function getToken() {
  try {
    return wx.getStorageSync(TOKEN_KEY) || ''
  } catch (e) {
    return ''
  }
}

function start(token) {
  wx.setStorageSync(MODE_KEY, true)
  wx.setStorageSync(TOKEN_KEY, token || '')
}

function clear() {
  try {
    wx.removeStorageSync(MODE_KEY)
    wx.removeStorageSync(TOKEN_KEY)
  } catch (e) {
    /* 存储失败不阻断流程 */
  }
}

function isAllowedRoute(route) {
  return GUEST_ROUTES.indexOf(route) !== -1
}

// 批 317：统一退出访客入口——清访客 token 与本机残留会话后回登录页
function exitToLogin() {
  try {
    const ls = require('./local-session')
    if (ls && typeof ls.clearLocalSession === 'function') ls.clearLocalSession()
  } catch (e) {
    /* 本地会话清理失败仍继续清访客态 */
  }
  clear()
  try {
    const app = getApp()
    if (app && app.globalData) app.globalData.token = ''
  } catch (e) {}
  wx.reLaunch({ url: '/pages/login/login' })
}

module.exports = { isGuest, getToken, start, clear, isAllowedRoute, exitToLogin, GUEST_ROUTES }
