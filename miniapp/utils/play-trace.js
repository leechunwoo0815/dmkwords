// miniapp/utils/play-trace.js — 播放诊断轨迹批量上报（批 325）
//
// 播放页每一步 diagLog 都会进入本模块队列，按会话批量 POST 到后端
// `/api/miniapp/reading/play-traces`（客户端毫秒时间戳 + 后端接收时间落库）。
// 发送完全旁路：不经 utils/request.js（无 toast/loading/401 跳转/20s 看门狗）、
// 失败静默、不阻塞、不影响播放；单批最多 40 条、队列上限 500 条。
const { getPlatform } = require('./platform')

const PATH = '/api/miniapp/reading/play-traces'
const FLUSH_MS = 900
const RETRY_MS = 4000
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

function createTrace(opts) {
  const o = opts || {}
  let sessionId = makeSessionId()
  let seq = 0
  let queue = []
  let timer = null
  let retryTimer = null
  let inFlight = 0
  let platform = 'devtools'
  try {
    platform = getPlatform()
  } catch (e) { /* 平台探测失败按 devtools，不影响上报 */ }
  const context = { bookId: o.bookId || null, childId: o.childId || null }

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
    if (timer || retryTimer) return
    timer = setTimeout(() => {
      timer = null
      flush(false)
    }, FLUSH_MS)
    if (timer && typeof timer.unref === 'function') timer.unref()
  }

  function scheduleRetry() {
    if (retryTimer) return
    retryTimer = setTimeout(() => {
      retryTimer = null
      flush(false)
    }, RETRY_MS)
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
    if (!queue.length) return
    if (!force && inFlight > 0) return
    if (force && inFlight >= 2) return
    const info = appInfo()
    const sendRequest = REQUEST_AT_LOAD || (typeof wx !== 'undefined' && wx.request)
    if (!info.token || !info.baseURL || typeof sendRequest !== 'function') {
      scheduleRetry()
      return
    }
    const batch = queue.slice(0, MAX_BATCH)
    const lastSeq = batch[batch.length - 1].seq
    const body = { session_id: sessionId, platform, events: batch }
    if (context.bookId) body.book_id = context.bookId
    if (context.childId) body.child_id = context.childId
    inFlight += 1
    let settled = false
    const finish = (ok, drop) => {
      if (settled) return
      settled = true
      inFlight = Math.max(0, inFlight - 1)
      if (ok || drop) {
        queue = queue.filter((e) => e.seq > lastSeq)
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
    if (!tag) return
    try {
      const ts = data && typeof data.ts === 'number' ? data.ts : Date.now()
      const detail = {}
      if (data && typeof data === 'object') {
        Object.keys(data).forEach((k) => {
          if (k !== 'ts') detail[k] = data[k]
        })
      }
      seq += 1
      queue.push({ seq, ts, tag: String(tag).slice(0, 64), detail })
      if (queue.length > MAX_QUEUE) queue = queue.slice(queue.length - MAX_QUEUE)
      if (queue.length >= MAX_BATCH) flush(false)
      else schedule()
    } catch (e) { /* 诊断上报不得影响播放 */ }
  }

  return {
    log,
    flushNow() {
      clearRetry()
      flush(true)
    },
    setContext(patch) {
      const p = patch || {}
      if (p.bookId !== undefined) context.bookId = p.bookId || null
      if (p.childId !== undefined) context.childId = p.childId || null
    },
    reset() {
      clearTimer()
      clearRetry()
      sessionId = makeSessionId()
      seq = 0
      queue = []
      inFlight = 0
    },
    getSessionId() {
      return sessionId
    },
    _debugState() {
      return { sessionId, seq, queue: queue.length, inFlight, platform }
    },
  }
}

module.exports = { createTrace }
