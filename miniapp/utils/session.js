// miniapp/utils/session.js — 家长/孩子会话（WM6）
const guest = require('./guest')

// 批 311：访客只在阅读空间/活动/会员服务/协议页活动；越界统一重定向阅读空间。
function _ensureVisitorRoute() {
  const pages = typeof getCurrentPages === 'function' ? getCurrentPages() : []
  const route = pages.length ? pages[pages.length - 1].route : ''
  if (guest.isAllowedRoute(route)) return true
  wx.reLaunch({ url: '/pages/books/books' })
  return false
}

function getParent() { return wx.getStorageSync('parent') || null }
function getChildren() { return wx.getStorageSync('children') || [] }
function getCurrentChild() {
  const children = getChildren()
  const id = wx.getStorageSync('currentChildId')
  // 宽松比较（两侧转字符串）：切换时 id 来自 `data-id` 的 dataset，**类型随基础库不定**
  // （实测可能是 "10" 字符串）。此前 `c.id === id` 严格比较，类型不匹配即静默回落到
  // children[0] —— 表现就是"切了孩子，页面还显示上一个孩子的数据"（2026-09-21 用户报障同族）。
  return children.find((c) => String(c.id) === String(id)) || children[0] || null
}
/**
 * 解析页面 URL 上的 `child_id`（P3 小程序族，2026-10-22 第一百一十三批）。
 *
 * 为什么需要：多页原先直接 `Number(options.child_id)`（上游带 `child_id=null` 时
 * `Number('null') = NaN` → 请求 422），或缺参数时 `null`，随后 `if (!this._childId) return`
 * **早退在 `setData({loading:false})` 之前** → 页面永久「加载中…」/白屏/「生成中」。
 * 本函数：URL 参数为**合法正整数**才采用，否则回落到当前孩子；都没有 → `null`
 * （页面据此渲染"无孩子"态，而不是假装在加载）。
 */
function resolveChildId(options) {
  const raw = options && options.child_id
  if (raw !== undefined && raw !== null && raw !== '' && String(raw) !== 'null') {
    const n = Number(raw)
    if (Number.isFinite(n) && n > 0) return n
  }
  const child = getCurrentChild()
  return child && child.id ? child.id : null
}
function setCurrentChild(id) {
  // 写入口径统一成数字（页面与接口都按 number 用）；纯数字串转数字，其余原样存
  wx.setStorageSync('currentChildId', typeof id === 'string' && /^\d+$/.test(id) ? Number(id) : id)
}
// WM14-B：局部更新家长资料（改称呼后同步本地缓存，避免重登才生效）
function patchParent(patch) {
  const p = getParent() || {}
  wx.setStorageSync('parent', { ...p, ...patch })
}
function isLoggedIn() { return !!wx.getStorageSync('token') }

// 2026-09-16：从服务端刷新孩子列表并回写本地缓存。
// 为什么需要：本地 `children` 只是**登录那一刻的快照**，而阅读圈/点赞墙/排行榜走
// 服务端实时数据——店主在后台改了孩子头像（或会员到期）后，两端就会不一致
// （用户报障「点赞的头像跟我的页面的头像不匹配」）。app 每次前台 + 我的页 onShow 拉一次。
// 失败静默（保留旧缓存，不能因刷新失败把页面打空）；并发去重 + 30 秒节流。
let _lastRefreshAt = 0
let _inflight = null
// 批 292（P0-03 / 上线前最终审查）：会话代际。
// 为什么：A 账号 refreshChildren 在途时登出并换 B 账号，旧响应回来后仍会写 storage——
// 把 A 的孩子和 currentChildId 覆盖到 B 账号上（跨账号数据串孩子）。clearLocalSession
// 必须调 `invalidate()` 递增代际并清掉在途锁/节流，旧响应按 myGen/token 双重校验丢弃。
let _generation = 0
function invalidate() {
  _generation += 1
  _inflight = null
  _lastRefreshAt = 0
}
function refreshChildren(force = false) {
  if (!isLoggedIn()) return Promise.resolve(false)
  if (_inflight) return _inflight // 并发去重：同一次请求共享给多个调用方
  if (!force && Date.now() - _lastRefreshAt < 30000) return Promise.resolve(false)
  _lastRefreshAt = Date.now()
  const myGen = _generation
  const myToken = wx.getStorageSync('token')
  let succeeded = false
  const run = (async () => {
    try {
      const api = require('./api')
      // **必须带超时**：wx.request/getNetworkType 在个别环境下会既不 success 也不 fail
      // （实测：进了 request util 但 promise 永不 settle）。没有超时的话 _inflight 锁
      // 会被永久占住 → 后续所有刷新静默失效、页面 await 卡死（2026-09-16 踩过）。
      const res = await Promise.race([
        api.myChildren(),
        new Promise((resolve) => setTimeout(() => resolve(null), 6000)),
      ])
      // 批 292（P0-03）：期间已登出/换账号（invalidate 递增代际或 token 变了）→
      // 旧账号的响应一律丢弃，不能写 children/currentChildId。
      if (myGen !== _generation || wx.getStorageSync('token') !== myToken) return false
      // 批 287：只有"拿到合法 children 数组"才写缓存。超时返回 null / 形状异常 → 保留旧缓存；
      // 服务端明确返回 [] → 如实清空（原先空数组被当成失败保留旧孩子，孩子被删后页面仍展示
      // 幽灵档案并反复请求「孩子不存在」）。
      if (!res || !Array.isArray(res.children)) return false
      const children = res.children
      wx.setStorageSync('children', children)
      if (!children.length) {
        wx.removeStorageSync('currentChildId')
        succeeded = true
        return true
      }
      // 缓存里已没有的 currentChildId（如孩子被删）→ 归位到第一个，避免走兜底
      const cur = wx.getStorageSync('currentChildId')
      if (!children.some((c) => String(c.id) === String(cur))) {
        wx.setStorageSync('currentChildId', children[0].id)
      }
      succeeded = true
      return true
    } catch (e) {
      return false // 网络异常保留旧缓存（绝不因刷新失败把页面打空）
    } finally {
      // 只让当前代际的请求清自己的锁/节流；旧代际不得覆盖新会话的状态
      if (myGen === _generation) {
        if (_inflight === run) _inflight = null
        // 失败/超时 → 清零时间戳，下次 onShow 立刻重试；成功才吃 30 秒节流
        if (!succeeded) _lastRefreshAt = 0
      }
    }
  })()
  _inflight = run
  return run
}

function ensureLogin() {
  if (guest.isGuest()) return _ensureVisitorRoute()
  if (!isLoggedIn()) {
    wx.reLaunch({ url: '/pages/login/login' })
    return false
  }
  return true
}
/** 本地清理（退出登录的第二步；见下面为什么不能在请求之前做）。
 *  2026-11-29 B4-4：实现搬到 `utils/local-session.js`（401 分支与退出登录共用一份，
 *  原先 401 只清 token → 过期会话残留上一个孩子的数据）。 */
function _clearLocalSession() {
  require('./local-session').clearLocalSession()
}

function logout() {
  // P1-11（2026-10-09）：退出登录要**真的撤销**——通知服务端把 token 代数 +1，
  // 旧 token（含媒体 URL 里带的）立即失效；失败也不阻断本地清理（离线也能退出）。
  //
  // P1-8（2026-10-17，第四轮大审查）：**顺序**同样是判据。原先"先本地清 token、再调 api.logout()"，
  // 而 `request.js` 是在 `wx.getNetworkType` 的**异步回调**里才读 `app.globalData.token` 拼 Authorization
  // → 请求真正发出时 token 已被清空 → 服务端 401 → `revoke_parent_tokens` 永不执行，
  // 旧 token（含媒体 URL 里带的）继续可用 30 天——注释里承诺的"真撤销"实际上从未发生。
  // 现在：**先发撤销请求**，等它落定（成功/失败/超时）再清本地；请求失败照常清（离线也能退出）。
  // 页面随后 reLaunch 不受影响：wx.request 不随页面销毁而中断。
  // 2026-12-15 批 287：
  //   ① 撤销请求必须先带旧 token 发出（P1-8）——request.js 已在调用瞬间同步捕获 token，
  //      因此可以先发请求、随即清本地，不再等响应回来才清；
  //   ② 原先"等响应再清"的窗口里应用被杀/重启会从 storage 恢复旧登录态（看起来像退不掉）；
  //   ③ 本地只清一次且同步完成，回调不再碰 storage/globalData，天然不会误清"刚重新登录的新会话"
  //      （P2-53；新登录写入的新 token 不会被旧回调覆盖）。
  // 2026-11-12（只读演示）：演示家长是全店共用账号，服务端退出会踢掉其他人，演示态只清本地。
  if (wx.getStorageSync('demo_mode')) {
    try { _clearLocalSession() } catch (e) { /* 清理失败不阻断退出 */ }
    return
  }
  try {
    const api = require('./api')
    if (api.logout) {
      // request.js 在 request() 同步捕获当前 token；此后立即清本地不影响已捕获凭证。
      const pending = api.logout()
      if (pending && typeof pending.then === 'function') pending.catch(() => {})
    }
  } catch (e) { /* 忽略：本地清理照常 */ }
  try { _clearLocalSession() } catch (e) { /* 清理失败不阻断退出 */ }
}
module.exports = { getParent, getChildren, getCurrentChild, resolveChildId, setCurrentChild, patchParent, isLoggedIn, ensureLogin, refreshChildren, invalidate, logout, isGuest: guest.isGuest }
