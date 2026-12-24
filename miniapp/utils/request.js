// frontend/utils/request.js — 统一请求封装（MP-020/MP-033 优化版）
//
// `options.withHeaders`（P3 第一百一十六批）：置 true 时 resolve `{data, headers, statusCode}`
// 而不是裸 `data`。**为什么需要**：列表类接口的硬上限走**响应头**下发
// （`X-List-Limit` / `X-List-Truncated`，见 `backend/common/list_meta.py` 的 P2-44 说明），
// 而这一层原先把 `wx.request` 的 `res.headers` 直接丢掉 → 小程序**永远读不到"已截断"**，
// 家长看到 50 条订单会以为"这就是全部订单"（与管理端同一类"看起来是全部"的截断幻觉）。
// 默认 false ⇒ 既有 200+ 处调用零影响。

// X-10（2026-12-07）：`consent_required` 的隐私确认框是否正在显示。
// 阅读心跳等高频写请求会并发撞 403，没有这个门闩会同时/连续弹多个 modal。
let consentPrompting = false
const guest = require('./guest')

/** 批 297（A-P2-03）：大小写不敏感读取 `Retry-After`（秒或 HTTP 日期）→ 秒数/空。 */
function parseRetryAfter(headers) {
  if (!headers || typeof headers !== 'object') return null
  let raw
  for (const key of Object.keys(headers)) {
    if (key.toLowerCase() === 'retry-after') {
      raw = headers[key]
      break
    }
  }
  if (raw === undefined || raw === null || raw === '') return null
  const seconds = Number(raw)
  if (Number.isFinite(seconds) && seconds >= 0) return seconds
  const at = Date.parse(String(raw))
  if (Number.isFinite(at)) return Math.max(0, Math.ceil((at - Date.now()) / 1000))
  return null
}

function request(method, path, data, options = {}) {
  const app = getApp()
  const { auth = true, showLoading = false, showError = true, params, skipNetworkCheck = false } =
    options

  // 2026-09-16：getApp() 在 App.onLaunch/onShow 执行期间尚未就绪（微信经典坑），
  // 此时 app 为 undefined，原代码会在下一行抛「Cannot read properties of undefined
  // (reading 'globalData')」——错误信息完全指不到真因。这里显式拒绝，便于定位。
  if (!app) return Promise.reject(new Error('应用未就绪（勿在 App.onLaunch/onShow 里发请求）'))

  // 2026-12-15 批 287：在调用瞬间同步捕获 token。原先 Authorization 在
  // `wx.getNetworkType` 的异步回调里才从 app.globalData 读——登出清理/换会话发生在
  // 这段窗口时会读到空 token（撤销请求变 401）或新会话 token（用错凭证）。
  // 批 311：正常登录 token 优先；没有时访客态用 guest_token（独立存储，不混入家长 token）。
  const authToken = auth
    ? (app.globalData.token || (guest.isGuest() ? guest.getToken() : ''))
    : ''

  // 处理 query params
  let url = `${app.globalData.baseURL}${path}`
  if (params && typeof params === 'object') {
    const qs = Object.entries(params)
      .filter(([, v]) => v !== undefined && v !== null)
      .map(([k, v]) => `${k}=${encodeURIComponent(v)}`)
      .join('&')
    if (qs) url += (url.includes('?') ? '&' : '?') + qs
  }

  if (showLoading) {
    wx.showLoading({ title: '加载中...', mask: true })
  }

  // MP-020: 网络状态检测
  return new Promise((resolve, reject) => {
    // 2026-11-29（B4-4 / 专家复审 R16）：**总超时看门狗**。`wx.request` 自带 timeout 只管网络层，
    // 而这一层的 promise 还包着 `wx.getNetworkType` 的异步回调——回调不返回（异常机型/权限被拒的
    // 静默失败）时 promise 永不 settle，页面就永远停在 loading。20s 兜底 reject，保证 UI 有出路。
    //
    // 2026-12-07（X-10）：看门狗改成可重臂——403 `consent_required` 要等用户读完弹窗再同意，
    // 若沿用"一枪头 20s"，家长思考 20 秒后点同意，重放结果会被已 settle 的 promise 丢掉。
    let settled = false
    let watchdog = null
    const clearWatchdog = () => {
      if (watchdog) clearTimeout(watchdog)
      watchdog = null
    }
    const armWatchdog = () => {
      clearWatchdog()
      watchdog = setTimeout(() => {
        if (settled) return
        settled = true
        if (showLoading) wx.hideLoading()
        const timeoutErr = new Error('请求超时，请检查网络后重试')
        timeoutErr.statusCode = 0
        timeoutErr.isNetwork = true
        reject(timeoutErr)
      }, 20000)
    }
    armWatchdog()
    const done = (fn) => (v) => {
      if (settled) return
      settled = true
      clearWatchdog()
      fn(v)
    }
    const resolveOnce = done(resolve)
    const rejectOnce = done(reject)
    const lifecycle = { armWatchdog, clearWatchdog }

    // 批 290B（P1-18 / S676）：登出撤销等"必须立刻发出"的请求跳过异步网络检测，
    // 否则退出后立即杀进程可能回调不执行、撤销请求根本没发出去。
    if (skipNetworkCheck) {
      doRequest(
        app, method, url, data, options, showLoading, resolveOnce, rejectOnce, lifecycle, authToken
      )
      return
    }

    wx.getNetworkType({
      success(net) {
        if (settled) return // 看门狗已超时：迟到的网络检测回调不得再发请求（防重复写）
        if (net.networkType === 'none') {
          if (showLoading) wx.hideLoading()
          if (showError) wx.showToast({ title: '当前无网络连接', icon: 'none', duration: 3000 })
          const noNet = new Error('无网络')
          noNet.statusCode = 0
          noNet.isNetwork = true
          rejectOnce(noNet)
          return
        }

        doRequest(
          app, method, url, data, options, showLoading, resolveOnce, rejectOnce, lifecycle, authToken
        )
      },
      fail() {
        if (settled) return
        // 网络检测失败，直接发请求
        doRequest(
          app, method, url, data, options, showLoading, resolveOnce, rejectOnce, lifecycle, authToken
        )
      }
    })
  })
}

function doRequest(
  app, method, url, data, options, showLoading, resolve, reject, lifecycle, authToken
) {
  const { showError = true } = options
  const headers = { 'Content-Type': 'application/json' }

  if (authToken) {
    headers['Authorization'] = `Bearer ${authToken}`
  }

  wx.request({
    url,
    method,
    data,
    header: headers,
    timeout: method === 'POST' || method === 'PUT' ? 15000 : 10000,
    success(res) {
      if (showLoading) wx.hideLoading()

      if (res.statusCode === 401) {
        var pages = getCurrentPages()
        var currentRoute = pages.length > 0 ? pages[pages.length - 1].route : ''
        if (currentRoute && currentRoute.indexOf('login') !== -1) {
          // 批 298 P2-4：401 必须保留状态码，audio-gate/其他调用方靠它拒绝进入
          const e401 = new Error('登录已过期')
          e401.statusCode = 401
          reject(e401)
          return
        }
        // 批 311：访客 token 过期/无效 → 只清访客态，回登录页（不触发家长撤销/清理）。
        if (guest.isGuest()) {
          guest.clear()
          wx.reLaunch({ url: '/pages/login/login' })
          const guest401 = new Error('访客体验已过期，请重新进入')
          guest401.statusCode = 401
          reject(guest401)
          return
        }
        // 清除所有用户相关状态（2026-11-29 B4-4：改共用 `utils/local-session.js` 的单一实现——
        // 原先这里只清 token，parent/children/currentChildId/demo_mode 会留到下次登录）
        require('./local-session').clearLocalSession()
        wx.reLaunch({ url: '/pages/login/login' })
        const e401 = new Error('登录已过期')
        e401.statusCode = 401
        reject(e401)
        return
      }

      if (res.statusCode === 403) {
        // 带 error_code 的 403（如 audio.off_shelf）交给调用方处理 UX，不弹通用提示
        const errCode = (res.data && res.data.error_code) || null
        const msg403 = (res.data && res.data.detail) || ''

        // 2026-12-07（X-10 客户端闭环）：生产态"未同意隐私政策"的写操作在鉴权依赖里就被 403。
        // 此刻**业务尚未执行**（无副作用），所以用户当场同意后重放一次是安全的。原先这里只
        // 走到下面的 reject（`error_code` 存在时不弹 toast）→ 页面只显示"请先同意…"却没有同意入口，
        // 家长在小程序里无法继续。这里补上唯一出口：确认框 → 上报同意 → 重放一次。
        if (errCode === 'consent_required' && !options.__consentRetried && !consentPrompting) {
          if (lifecycle && lifecycle.clearWatchdog) lifecycle.clearWatchdog()
          // 同屏只弹一个：阅读心跳等高频写请求会并发 403，弹窗叠加会把家长困在弹窗里。
          consentPrompting = true
          const rejectConsent = () => {
            consentPrompting = false
            const e = new Error(msg403 || '需同意《隐私政策》后才能操作')
            e.errorCode = errCode
            e.statusCode = 403
            reject(e)
          }
          wx.showModal({
            title: '隐私政策',
            content: '继续使用前，请阅读并同意《隐私政策》与《服务协议》。',
            confirmText: '同意并继续',
            cancelText: '取消',
            success(m) {
              if (!m || !m.confirm) {
                rejectConsent()
                return
              }
              recordConsentThenRetry(
                app,
                () => {
                  consentPrompting = false
                  if (lifecycle && lifecycle.armWatchdog) lifecycle.armWatchdog()
                  const next = Object.assign({}, options, { __consentRetried: true })
                  doRequest(
                    app, method, url, data, next, showLoading, resolve, reject, lifecycle, authToken
                  )
                },
                rejectConsent
              )
            },
            fail: rejectConsent,
          })
          return
        }
        // P1 #12（2026-10-15 大审查）：无 error_code 的 403 **必须显示服务端 detail**——
        // 原先一律弹「无权限执行此操作」，于是"该书已下架，暂不能播放（已听进度保留）"
        // 与"会员已过期，只能收听手中在借的图书音频"这类**真实原因**家长永远看不到
        // （真正的原因藏在 detail 里，前端把它丢了）。
        if (!errCode) {
          wx.showToast({ title: msg403 || '无权限执行此操作', icon: 'none' })
        }
        const err403 = new Error(msg403 || '无权限')
        err403.errorCode = errCode
        err403.demoScope = errCode === 'demo_scope'
        err403.statusCode = 403
        reject(err403)
        return
      }

      if (res.statusCode >= 200 && res.statusCode < 300) {
        // withHeaders：把响应头一并交给调用方（列表截断信号 `X-List-Truncated` 的唯一读取口）
        resolve(
          options.withHeaders
            ? { data: res.data, headers: res.headers || {}, statusCode: res.statusCode }
            : res.data
        )
      } else {
        // MP-033 + F-M2/T26：FastAPI 422 校验错的 detail 是数组 [{loc,msg,type}]，
        // 取首条 msg 显示（对齐 admin-web client.ts 同款修复），否则 toast 变 [object Object]
        let detail = res.data?.detail ?? res.data?.message ?? null
        if (Array.isArray(detail)) {
          detail = detail[0]?.msg || detail[0]?.message || null
        }
        const msg = detail || `请求失败 (${res.statusCode})`
        if (showError) {
          wx.showToast({ title: msg, icon: 'none', duration: 2000 })
        }
        // P2-45（2026-10-20 第八轮）：**错误对象必须带状态码**。原先非 2xx 一律
        // `new Error(msg)`（不带 statusCode）→ 页面分不清"业务空/未入会（422）"与
        // "请求真失败（5xx）"，只能一律按空/0 渲染（"失败态伪装成空"的根因）。
        const httpErr = new Error(msg)
        httpErr.statusCode = res.statusCode
        httpErr.headers = res.headers || {}
        // 批 297（A-P2-03）：429 把 Retry-After 交给调用方（阅读心跳据此自动补报）
        if (res.statusCode === 429) {
          const retryAfter = parseRetryAfter(res.headers)
          if (retryAfter !== null) httpErr.retryAfter = retryAfter
        }
        reject(httpErr)
      }
    },
    fail(err) {
      if (showLoading) wx.hideLoading()
      // 2026-11-12（审核驳回排查）：**把真实的 errMsg 打进 console**。
      // 原先这里只弹「网络异常」，域名不在白名单 / 连接超时 / TLS 失败 / 打到内网 IP
      // 全长得一模一样——审核驳回时无法从客户端日志区分（服务端一条请求都收不到）。
      // 真机调试器与 vConsole 里现在能直接看到 request:fail 的原因。
      const errMsg = (err && err.errMsg) || ''
      console.error('[request] 网络层失败', method, url, errMsg || err)
      // MP-020: 网络异常区分
      if (showError) {
        wx.showToast({ title: '网络异常，请检查网络连接', icon: 'none', duration: 3000 })
      }
      // P2-45：网络层失败标记 statusCode=0（页面据此走"失败态 + 重试"，不按空/0 渲染）
      if (err && typeof err === 'object') {
        err.statusCode = 0
        err.isNetwork = true
      }
      reject(err)
    }
  })
}

/** 同意上报（X-10，2026-12-07）：只被 403 `consent_required` 的恢复路径调用。
 *
 * 为什么直接 `wx.request` 而不走 `api.js`：`api.js` → `request.js` 是单向依赖，
 * 这里再 require 回去会成环（Node/小程序都可能拿到半初始化模块）。路径与载荷很小，
 * 直接发请求更稳；成功后把服务端版本号写回本地，后续 `_syncConsentVersion` 不再重复上报。
 * 上报失败也调用 `onFail`（原错误照实抛给调用方），绝不假装已同意。
 */
function recordConsentThenRetry(app, onDone, onFail) {
  const token = app && app.globalData && app.globalData.token
  if (!token) {
    onFail()
    return
  }
  wx.request({
    url: `${app.globalData.baseURL}/api/miniapp/consent`,
    method: 'POST',
    data: { action: 'grant', source: 'login' },
    header: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    timeout: 10000,
    success(res) {
      if (res.statusCode >= 200 && res.statusCode < 300) {
        const v = res.data && res.data.policy_version
        if (v) {
          wx.setStorageSync('privacy_agreed', true)
          wx.setStorageSync('privacy_agreed_at', Date.now())
          wx.setStorageSync('privacy_agreed_version', v)
        }
        onDone()
      } else {
        onFail()
      }
    },
    fail: onFail,
  })
}

/** 读列表截断信号（P2-44）：`{limit, truncated}`。
 *
 * 头名做**大小写不敏感**查找：HTTP 头本身大小写不敏感，而微信基础库/开发者工具
 * 与真机回传的键风格并不一致（`X-List-Truncated` / `x-list-truncated`）。判 `truncated`
 * 只在值恰好是 `true` 时为真——取不到头（老版本/代理吞头）时按"未知"处理，
 * 退回"不提示"，绝不把未知说成"没有更多"。
 */
function listMeta(headers) {
  const h = headers || {}
  const pick = (name) => {
    const key = Object.keys(h).find((k) => k.toLowerCase() === name.toLowerCase())
    return key ? h[key] : ''
  }
  return {
    limit: Number(pick('X-List-Limit')) || 0,
    truncated: String(pick('X-List-Truncated')).toLowerCase() === 'true',
  }
}

module.exports = {
  listMeta,
  get(path, data, options) { return request('GET', path, data, options) },
  post(path, data, options) { return request('POST', path, data, options) },
  put(path, data, options) { return request('PUT', path, data, options) },
  del(path, data, options) { return request('DELETE', path, data, options) },
}
