// miniapp/utils/play-trace.js — 播放诊断轨迹批量上报（批 325；批 326 生命周期/重试收紧）
//
// 播放页每一步 diagLog 都会进入本模块队列，按会话批量 POST 到后端
// `/api/miniapp/reading/play-traces`（客户端毫秒时间戳 + 后端接收时间落库）。
// 发送完全旁路：不经 utils/request.js（无 toast/loading/401 跳转/20s 看门狗）、
// 失败静默、不阻塞、不影响播放；单批最多 40 条、队列上限 500 条。
// 批 326：失败重试有上限（最多 3 次），页面卸载 stop() 后不再排定时器；
// reset() 用 generation 隔离旧在途回调；token 变化时丢弃旧队列防跨账号错记。
const { getPlatform } = require('./platform')

const PATH = '/api/miniapp/reading/play-traces'
const FLUSH_MS = 900
const RETRY_MS = 4000
const MAX_RETRIES = 3
const MAX_BATCH = 40
const MAX_QUEUE = 500
const REQUEST_TIMEOUT_MS = 5000
// 捕获加载时的 wx.request：避免页面/测试后续改写全局 wx.request 干扰诊断旁路
const WX_REF = typeof wx !== 'undefined' ? wx : null
const REQUEST_AT_LOAD = WX_REF && typeof WX_REF.request === 'function' ? WX_REF.request : null

let sidCounter = 0

function makeSessionId() {
  sidCounter = (sidCounter + 1) % 46656
  const rnd = Math.random().toString(36).slice(2, 10)
  return `m${Date.now().toString(36)}${sidCounter.toString(36)}-${rnd}`
}

function safeToken() {
  try {
    return typeof wx !== 'undefined' && wx.getStorageSync ? wx.getStorageSync('token') || '' : ''
  } catch (e) {
    return ''
  }
}

function appInfo() {
  try {
    const app = typeof getApp === 'function' ? getApp() : null
    const g = app && app.globalData ? app.globalData : {}
    return { token: g.token || safeToken(), baseURL: g.baseURL || '' }
  } catch (e) {
    return { token: safeToken(), baseURL: '' }
  }
}

function sanitizeString(v) {
  return String(v)
    .replace(/([?&](?:token|ticket)=)[^&\s]*/gi, '$1***')
    .slice(0, 2000)
}

function sanitizeValue(v, depth) {
  if (typeof v === 'string') return sanitizeString(v)
  if (v == null || typeof v !== 'object') return v
  if (depth >= 4) return null
  if (Array.isArray(v)) return v.slice(0, 50).map((x) => sanitizeValue(x, depth + 1))
  const out = {}
  Object.keys(v).slice(0, 80).forEach((k) => {
    out[k] = sanitizeValue(v[k], depth + 1)
  })
  return out
}

function createTrace(opts) {
  const o = opts || {}
  let sessionId = makeSessionId()
  let seq = 0
  let queue = []
  let timer = null
  let retryTimer = null
  let inFlight = 0
  let retryCount = 0
  let generation = 0
  let stopped = false
  let boundToken = ''
  let platform = 'devtools'
  try {
    platform = getPlatform()
  } catch (e) { /* 平台探测失败按 devtools，不影响上报 */ }
  const flushMs = Number(o.flushMs) > 0 ? Number(o.flushMs) : FLUSH_MS
  const retryMs = Number(o.retryMs) > 0 ? Number(o.retryMs) : RETRY_MS
  const customRequest = typeof o.request === 'function' ? o.request : null
  const context = { bookId: o.bookId || null, childId: o.childId || null }
  try {
    const initialInfo = appInfo()
    if (initialInfo.token) boundToken = initialInfo.token
  } catch (e) { /* 读取初始 token 失败则首次 flush 时再绑定 */ }

  function clearTimer() {
    if (timer) {
      clearTimeout(timer)
      timer = null
    }
  }

  function clearRetry() {
    if (retryTimer) {
      clearTimeout(retryTimer)
      retryTimer = null
    }
  }

  function schedule() {
    if (stopped || timer || retryTimer) return
    timer = setTimeout(() => {
      timer = null
      flush(false)
    }, flushMs)
    if (timer && typeof timer.unref === 'function') timer.unref()
  }

  function scheduleRetry() {
    if (stopped || retryTimer) return
    if (retryCount >= MAX_RETRIES) {
      // 有界失败：静默丢弃本轮队列，避免卸载/离线后无限定时器与内存占用
      queue = []
      retryCount = 0
      clearTimer()
      return
    }
    retryCount += 1
    retryTimer = setTimeout(() => {
      retryTimer = null
      flush(false)
    }, retryMs)
    if (retryTimer && typeof retryTimer.unref === 'function') retryTimer.unref()
  }

  function requeue(batch) {
    const have = new Set(queue.map((e) => e.seq))
    const missing = batch.filter((e) => !have.has(e.seq))
    if (!missing.length) return
    queue = missing.concat(queue)
    if (queue.length > MAX_QUEUE) queue = queue.slice(queue.length - MAX_QUEUE)
  }

  function flush(force) {
    clearTimer()
    if (stopped || !queue.length) return
    if (inFlight > 0) return
    const info = appInfo()
    if (boundToken && info.token !== boundToken) {
      // 账号已切换/退出：旧会话残余队列不得用新 token 发送
      clearRetry()
      queue = []
      stopped = true
      return
    }
    if (!boundToken && info.token) boundToken = info.token
    const sendRequest = customRequest || REQUEST_AT_LOAD || (typeof wx !== 'undefined' && wx.request)
    if (!info.token || !info.baseURL || typeof sendRequest !== 'function') {
      scheduleRetry()
      return
    }
    const batch = queue.slice(0, MAX_BATCH)
    const lastSeq = batch[batch.length - 1].seq
    const body = { session_id: sessionId, platform, events: batch }
    if (context.bookId) body.book_id = context.bookId
    if (context.childId) body.child_id = context.childId
    const reqGen = generation
    inFlight += 1
    let settled = false
    const finish = (ok, drop) => {
      if (settled) return
      settled = true
      if (reqGen !== generation) return
      inFlight = Math.max(0, inFlight - 1)
      if (stopped) return
      if (ok || drop) {
        queue = queue.filter((e) => e.seq > lastSeq)
        retryCount = 0
      } else {
        requeue(batch)
      }
      if (queue.length) {
        if (ok || drop) schedule()
        else scheduleRetry()
      }
    }
    try {
      sendRequest.call(WX_REF || (typeof wx !== 'undefined' ? wx : null), {
        url: `${info.baseURL}${PATH}`,
        method: 'POST',
        header: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${info.token}`,
        },
        data: body,
        timeout: REQUEST_TIMEOUT_MS,
        success: (res) => {
          const code = res && Number(res.statusCode)
          if (code >= 200 && code < 300) finish(true, false)
          else if (code >= 400 && code < 500) finish(false, true)
          else finish(false, false)
        },
        fail: () => finish(false, false),
      })
    } catch (e) {
      finish(false, false)
    }
  }

  function log(tag, data) {
    if (!tag || stopped) return
    try {
      const ts = data && typeof data.ts === 'number' ? data.ts : Date.now()
      const detail = {}
      if (data && typeof data === 'object') {
        Object.keys(data).forEach((k) => {
          if (k !== 'ts') detail[k] = sanitizeValue(data[k], 0)
        })
      }
      seq += 1
      queue.push({ seq, ts, tag: String(tag).slice(0, 64), detail })
      if (queue.length > MAX_QUEUE) queue = queue.slice(queue.length - MAX_QUEUE)
      if (queue.length >= MAX_BATCH) flush(false)
      else schedule()
    } catch (e) { /* 诊断上报不得影响播放 */ }
  }

  function stop() {
    if (stopped) return
    stopped = true
    clearTimer()
    clearRetry()
    queue = []
  }

  return {
    log,
    flushNow() {
      clearRetry()
      flush(true)
    },
    stop,
    destroy: stop,
    setContext(patch) {
      const p = patch || {}
      if (p.bookId !== undefined) context.bookId = p.bookId || null
      if (p.childId !== undefined) context.childId = p.childId || null
    },
    reset() {
      if (stopped) stopped = false
      generation += 1
      clearTimer()
      clearRetry()
      sessionId = makeSessionId()
      seq = 0
      queue = []
      inFlight = 0
      retryCount = 0
      boundToken = ''
    },
    getSessionId() {
      return sessionId
    },
    _debugState() {
      return { sessionId, seq, queue: queue.length, inFlight, retryCount, stopped, platform }
    },
  }
}

module.exports = { createTrace }
