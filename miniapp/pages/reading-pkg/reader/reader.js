// reader.js — 音频播放器（WM6 防刷心跳链路）
// 每 10 秒心跳；时长真源=audio_duration；续播点=resume_position（回退 max(last,coverage)）。
const api = require('../../../utils/api')
const media = require('../../../utils/media')
const mediaTicket = require('../../../utils/media-ticket')
const { loadConfigs, getConfigs } = require('../../../utils/configs')
const session = require('../../../utils/session')
const guest = require('../../../utils/guest')
const { endPosition } = require('../../../utils/playback')

const HEARTBEAT_SEC = 10
// 音频错误自动换票重建：每次故障最多 1 次；健康播放 ≥10s 重置额度。
const MAX_AUDIO_AUTO_RETRIES = 1
const HEALTHY_PLAY_RESET_MS = 10000
// 倍速档位与管理端试听统一为 0.5~2。
const SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
// Android-only：首击 play 可能被静默丢弃，有界重试直到 onPlay/暂停/停止/出错/退出。
const ANDROID_PLAY_RETRY_DELAYS = [250, 700, 1400]
const MAX_RESUME_RECOVER_ATTEMPTS = 2

// iOS 只在装载 source 前读 playbackRate；切档必须重建播放器（先速率后 src 再回位续播）。
function detectIOS() {
  try {
    const info = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
    return String((info && info.platform) || '').toLowerCase() === 'ios'
  } catch (e) {
    return false
  }
}
const IS_IOS = detectIOS()

// Android-only 诊断日志（iOS 完全不执行）；不打印 src query/ticket；环形 200 条/复制上限 150000（超限保头尾）。
const DIAG_RING_MAX = 200
const DIAG_TEXT_MAX = 150000
let diagLogger = null
const diagRing = []
function diagLog(tag, payload) {
  if (IS_IOS) return
  try {
    const data = Object.assign({ ts: Date.now() }, payload || {})
    const line = `${new Date(data.ts).toISOString()} ${tag} ${JSON.stringify(data)}`
    diagRing.push(line)
    if (diagRing.length > DIAG_RING_MAX) diagRing.shift()
    console.info('[reader-diag]', tag, data)
    if (!diagLogger && typeof wx !== 'undefined' && typeof wx.getRealtimeLogManager === 'function') {
      try { diagLogger = wx.getRealtimeLogManager() } catch (e) { diagLogger = null }
    }
    if (diagLogger && typeof diagLogger.info === 'function') {
      diagLogger.info('[reader-diag]', tag, JSON.stringify(data))
    }
  } catch (e) { /* 诊断日志不得影响播放 */ }
}
function r2(v) {
  const n = Number(v)
  return v != null && isFinite(n) ? Math.round(n * 100) / 100 : null
}
function bufNum(a) {
  try {
    const b = a && a.buffered
    return typeof b === 'number' && isFinite(b) ? Math.round(b * 100) / 100 : null
  } catch (e) { return null }
}
function snap(a) {
  if (!a) return {}
  return {
    cur: r2(a.currentTime), dur: r2(a.duration), buffered: bufNum(a),
    paused: typeof a.paused === 'boolean' ? a.paused : null,
    rate: r2(a.playbackRate),
  }
}
function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)) }

function showDiagEntry() {
  if (IS_IOS) return false
  try {
    const info = wx.getAccountInfoSync && wx.getAccountInfoSync()
    const env = info && info.miniProgram && info.miniProgram.envVersion
    return env === 'trial' || env === 'develop'
  } catch (e) { return false }
}

function fmt(sec) {
  const n = Number(sec)
  if (!n || !isFinite(n) || n < 0) return '0:00'
  const total = Math.floor(n)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${s < 10 ? '0' : ''}${s}`
}

function percent(cur, dur) {
  const c = Number(cur) || 0
  const d = Number(dur) || 0
  if (d <= 0) return 0
  return Math.min(100, Math.round((c * 1000) / d) / 10)
}

function sliderSec(sec, duration) {
  const d = Number(duration) || 0
  if (d <= 0) return 0 // 总时长未知：滑块保持 0（禁用态），绝不因 value>max 被原生钳成最右
  const s = Math.max(0, Math.floor(Number(sec) || 0))
  return Math.min(s, Math.floor(d))
}

Page({
  data: {
    cfg: getConfigs(),  // 业务口径（后端下发；见 utils/configs.js）
    book: null,
    dictWord: '',
    dictResult: null,
    dictError: '',
    showDict: false,
    dictLoading: false,
    childId: null,
    bookId: null,
    childName: '',
    playing: false,
    playState: 'idle',   // idle | loading | playing | paused | ended | error
    currentTime: 0,
    duration: 0,
    durationKnown: false,
    displayTime: '0:00',
    displayDuration: '--:--',
    progressPercent: 0,
    speed: 1.0,
    speeds: SPEEDS,
    bgCover: '',   // 2026-11-29：封面背景（为空则不渲染）
    bgFailed: false, // 远程封面加载失败 → 回退纯色背景（W5 兜底）
    coveragePercent: 0,
    finished: false,
    progressLoadFailed: false, // 2026-12-08 审计 P2-13：进度拉取失败（区别于"新书无进度"）
    demoScopeBlocked: false, // 批 290B（P1-10 / S600）：演示态个人进度 403 demo_scope，不给死重试
    // 回拖进度条（2026-12-08 甲方需求，0.1.25）：max = 已听最远点，只许在已听范围内拖
    seekMax: 0,
    seekValue: 0,
    seekEnabled: false,
    dragging: false,
    dragHint: '',
    dragHintPercent: 0,
    showCompletion: false,
    completion: null,
    lastPosition: 0,
    anomalyMsg: '',
    audioLoading: false,
    canRetry: false,
    showDiag: false,
    showDiagPanel: false,
    diagText: '',
    diagCount: 0,
  },

  async onLoad(options) {
    // 批 311：访客不能进入播放页，直接引导至会员服务页（即使深链进入也拦住）
    if (guest.isGuest()) {
      const bookId = options.book_id || ''
      const title = options.book_title ? `&book_title=${encodeURIComponent(options.book_title)}` : ''
      wx.redirectTo({
        url: `/pages/member-pkg/purchase/purchase?from=guest_audio${bookId ? `&book_id=${bookId}` : ''}${title}`,
      })
      return
    }
    this._unloaded = false
    // F-L19 / 批 292（P0-02）：入口先同步解析 book 占位并 setData，页面框架立即可渲染；
    // loadConfigs() 不再阻塞首屏（慢网/超时期间不白屏），详情/进度与 configs 并行。
    let book = {}
    try { book = JSON.parse(decodeURIComponent(options.book || '{}')) } catch (e) { /* ignore */ }
    // C52 同款兜底：reLaunch/分享进入只有 URL 参数，补齐 id/title
    if (!book.id && options.book_id) book.id = Number(options.book_id)
    // P1-6（第八轮大审查）：兼容"借阅行形态"的对象（字段是 book_id 而非 id）——
    // 两个入口（书架/首页）已改传 id，这里兜底防再次传入对象时静默无 id。
    if (!book.id && book.book_id) book.id = Number(book.book_id)
    if (!book.title && options.book_title) book.title = decodeURIComponent(options.book_title)
    // 入口若带了时长（book-detail 会带），先立即可见；真源仍以详情接口为准
    if (!book.audio_duration && options.audio_duration) {
      book.audio_duration = Number(options.audio_duration) || 0
    }
    book = media.formatBook(book)
    if (!IS_IOS) diagRing.length = 0
    this.setData({
      book,
      bookId: book.id || null,
      childId: session.resolveChildId(options),
      childName: options.child_name ? decodeURIComponent(options.child_name) : '',
      showDiag: showDiagEntry(),
    })
    this._applyDuration(book.audio_duration)
    this._sessionStart = null
    this._pendingEndReport = null
    this._pendingEndStart = null // 批 303（MINI-01）：完播失败待补报的原始起点（不随重听/回拖改写）
    this._pendingEndFlush = null // 批 303（MINI-01）：同笔待补报在途 Promise（单飞）
    this._pendingEndFlushKey = null
    this._lastBeatAt = 0
    this._finishPrompted = false // B1：同一次会话只弹一次完播引导（onLoad 重置）
    this._audio = null
    this._audioAutoRetries = 0
    this._audioHealthyFrom = 0 // 批 297：健康起播起点（≥10s 的连续播放可重置自动续票额度）
    this._audioTicketUsed = '' // 批 298b：当前音频 URL 使用的短票身份（仅换票后才可重置重建额度）
    this._ticketRetrying = false
    this._ticketEnsurePending = false
    this._pendingTicketRebuildRate = null // 批 298 P2-6：取票期间连续切倍速的最新目标
    this._reportRetryTimer = null // 批 297（A-P2-03）：429 自动补报定时器（单定时器）
    this._reportRetryQueue = [] // 批 298 P1-1：多笔失败笔队列（不覆盖已听区间）
    this._reportRetryBeat = null // 兼容/诊断：队首失败笔 { sessionStart, position, epoch }
    this._reportRetryDueAt = 0
    this._reportRetryFlushAttempts = 0 // 批 299 P1-3：普通失败重放的有界指数退避计数
    this._resumeApplied = false
    this._resumeAttempts = 0
    this._resumeTarget = null
    this._resumePoint = 0
    this._userSeeked = false; this._resumePendingConfirm = false
    this._resumeRecoverAttempts = 0; this._resumeRecoverExhaustedLogged = false
    this._lastResumeRecoverAt = 0; this._firstTimeUpdateLogged = false
    this._diagSeekAt = 0; this._diagSeekTarget = null; this._diagDur = undefined
    this._diagTickAt = 0; this._diagBufAt = null; this._diagTicks = 0
    this._diagProgAt = 0; this._diagProgTicks = 0
    this._diagRangeProbed = false; this._diagAudioUrl = ''; this._expRunning = false
    this._progressSettled = false; this._progressDeferredPlay = false
    this._progressStaleRetryDone = false
    this._actualDuration = 0
    this._reporting = false
    this._reportInFlight = 0 // 批 298 P1-3：在途请求计数（布尔锁在并发 sync 下不可靠）
    this._seekEpoch = 0
    this._rawCurrent = 0
    this._baselineSent = false // 批 296：本页是否已发起播起始基线上报
    this._baselineRequested = false // 批 298 P1-2：是否已请求过基线（失败后由上报重试）
    this._baselineInFlight = null // 批 298 P1-2：基线 Promise（先到服务端再起播/上报）
    this._pendingPlay = false  // 重建后是否自动续播（用户暂停会清此意图）
    this._autoResume = false   // 重建自动续播未等到首次 onPlay：忽略系统 pause/stop 噪声
    this._autoResumeUntil = 0
    this._wantPlay = false     // 用户播放意图（批 294：重建间隙不被系统回调覆盖）
    // 批 318（Android 首次进页需点 3 次）：canplay 之前 play 可能被系统静默丢弃且不回调 onPlay，
    // 导致 _wantPlay 悬空、下一次点击被当成暂停。记录 canplay 状态与待补播重试。
    this._audioCanPlay = false
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._playRetryTimer = null
    this._playRetryAttempts = 0
    this._tapSeq = 0
    this._rebuildPending = false // iOS 重建尚未落位（期间不提前起播）
    this._rebuildSeekTarget = null // 重建回位 seek：不重置会话起点（失败仍可补报）
    this._rebuildSettleTimer = null
    this._rebuildKickTimer = null
    this._rebuildRetryTimers = []
    this._userSeekTarget = null // 用户定位 pending 目标：拦截迟到的内部 seek 回调
    this._userSeekTimer = null
    this._progressSeq = 0
    this._reportSeq = 0
    this._reportAppliedSeq = 0
    this._detailLoading = false
    this._pendingTapPlay = false
    this._userStartedPlay = false
    this._retryResumePos = null
    this._retryResumePlay = false
    this._ignorePauseUntil = 0
    this._anomalyTimer = null
    this._desiredSpeed = 1.0   // iOS 倍速真实生效点：见 _applySpeed
    this._speedDirty = false
    this._speedRetryAt = 0
    this._speedTimers = []
    this._needsRateLanding = false // Android 当前速率是否还待一次 seek 落地
    // Android 速率在一次微 seek 后才生效；_rateLandingTarget 标记该内部 seek。
    this._rateLandingTarget = null
    this._rateLandingTimer = null
    this._dragging = false        // 拖动进度条中：屏蔽晚到回调改写滑块
    this._dragPausedPlay = false  // 拖动前是否在播（松手后恢复）
    this._setAudioOption()
    diagLog('page-load', this._diagState(null, {
      bookId: this.data.bookId, hasChildId: !!this.data.childId,
    }))
    this._diagEnv()
    // 三个入口都只带 book_id ⇒ 详情必拉（音频地址/时长/书名都从详情补全）
    this.loadDetailAndInit()
    this.loadProgress()
    const { configs } = await loadConfigs()
    if (this._unloaded) return // 批 287：await 期间已退出页面，不再写状态
    this.setData({ cfg: configs })
  },

  onUnload() {
    this._unloaded = true // 批 287：异步详情/进度续体回来后不得再建音频或写已卸载页
    const pendingEnd = this._pendingEndReport
    if (pendingEnd != null) {
      // 批 303（B303-R1）：复用待补报单飞——onTogglePlay/onPlay 已在途时不再另发同笔请求；
      // 无在途时由 _flushPendingEndReport 用保存的原始起点补报。
      this._flushPendingEndReport()
    } else {
      this._reportNow(true)
    }
    this._clearSpeedTimers()
    this._clearRateLandingTimer()
    this._clearPlayRetryTimer()
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._clearUserSeekTimer()
    this._clearReportRetry()
    if (this._anomalyTimer) { clearTimeout(this._anomalyTimer); this._anomalyTimer = null }
    this._progressDeferredPlay = false
    this._autoResume = false
    this._wantPlay = false
    this._audioCanPlay = false
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._playRetryAttempts = 0
    if (this._audio) {
      const audio = this._audio
      this._audio = null
      this._disposeAudio(audio)
    }
  },

  onHide() {
    if (this._dragging) this._cancelDrag()
    const pendingEnd = this._pendingEndReport
    if (pendingEnd != null) this._flushPendingEndReport()
    else this._reportNow(true)
  },

  // 锁屏/切后台回来后系统可能把 playbackRate 打回 1.0，且不一定再触发 onPlay——
  // 回前台统一补一次（甲方真机：锁屏再打开倍速"突然生效"，之后再点又失效）。
  onShow() {
    if (this._dragging) this._cancelDrag()
    if (!this._audio) return
    this._reapplySpeedSoon()
    // 锁屏/切后台回来系统可能把速率打回 1.0；Android 还要再借一次 seek 让它落地
    this._scheduleRateLanding(300)
  },

  // iOS：全局音频选项比 InnerAudioContext 的 per-context 属性可靠；
  // 静音键打开时仍要出声（甲方实测"进度在走但没声音"即此族）。
  _setAudioOption() {
    if (!wx.setInnerAudioOption) return
    try {
      wx.setInnerAudioOption({ obeyMuteSwitch: false, mixWithOther: true, speakerOn: true })
    } catch (e) { /* 老基础库无此 API：忽略 */ }
  },

  // ---------- 倍速（iOS 重建 / Android 微 seek 落地） ----------
  _setDesiredSpeed(rate) {
    const v = Number(rate)
    this._desiredSpeed = v && isFinite(v) && v > 0 ? v : 1.0
    // 目标就是原速时不必每秒补写（系统默认值即 1.0）；其余档位保持兜底补写
    this._speedDirty = this._desiredSpeed !== 1.0
    this._speedRetryAt = 0
    this._needsRateLanding = true
    this._applySpeed()
    // 播放中立即微 seek 落地；暂停/已播完不移动播放头，由起播后 250ms 的落地负责
    if (this.data.playing) this._landRateBySeek()
  },

  _applySpeed() {
    const audio = this._audio
    if (!audio) return
    const rate = this._desiredSpeed || 1.0
    try {
      audio.playbackRate = rate
      // 读回值不能当判据（见本节开头）：部分 Android 机型读回恒等于刚写入的值。
      // 这里只留调试日志；是否真的生效由真机听感 + docs/04 S592–S595 验收。
      if (Number(audio.playbackRate) !== rate) {
        console.debug('[player] playbackRate readback mismatch', rate, audio.playbackRate)
      }
    } catch (e) {
      // 老基础库没有 playbackRate：保持目标值，起播/seek 后仍会再写（不做"不支持"提示，
      // 读回/异常都可能撒谎，误报比静默更糟——甲方 2026-12-08 验收口径）
      console.debug('[player] playbackRate write failed', e && e.message)
    }
  },

  /**
   * Android 速率落地：对当前位置做一次 10ms 的 seek，借 onSeeked 让系统应用新速率。
   * `_rateLandingTarget` 让 onSeeked 认出这次 seek 只为落地速率：**不推进上报游标、
   * 不当成用户定位/续播确认**，因此覆盖率与续播点零影响。
   */
  _landRateBySeek() {
    if (IS_IOS || this._dragging) return // iOS 走重建；拖动中不与手指抢位置
    const audio = this._audio
    if (!audio) return
    // 暂停/已播完不做微 seek：起播后的落地由 onPlay 250ms 统一负责
    if (this.data.playState === 'ended' || !this.data.playing) return
    const dur = Number(this.data.duration) || Number(audio.duration) || 0
    const now = Number(audio.currentTime)
    const base = isFinite(now) && now > 0 ? now : Number(this._rawCurrent) || 0
    let target = base + 0.01
    if (dur > 0 && target >= dur - 0.05) target = Math.max(0, base - 0.01)
    this._rateLandingTarget = target
    this._markSeek(target)
    try {
      audio.seek(target)
    } catch (e) {
      this._rateLandingTarget = null
    }
  },

  /**
   * 起播/回前台后再落一次（暂停态换档：起播时系统会按默认速率解码）。
   * `onlyIfPending=true` 时仅用于切档瞬间落地尚未确认的 400ms 兜底。
   */
  _scheduleRateLanding(delay, onlyIfPending = false) {
    if (IS_IOS) return
    this._clearRateLandingTimer()
    if (!this._needsRateLanding && this._desiredSpeed === 1.0) return
    this._rateLandingTimer = setTimeout(() => {
      this._rateLandingTimer = null
      if (IS_IOS) return
      if (!this._needsRateLanding && this._desiredSpeed === 1.0) return
      if (onlyIfPending && !this._needsRateLanding) return
      this._applySpeed()
      this._landRateBySeek()
    }, delay == null ? 250 : delay)
  },

  /** 起播瞬间系统时序未稳，连拍三次覆盖"设置被吞"的窗口。 */
  _reapplySpeedSoon() {
    this._clearSpeedTimers()
    this._applySpeed()
    ;[120, 350, 800].forEach((ms) => {
      this._speedTimers.push(setTimeout(() => this._applySpeed(), ms))
    })
  },

  _clearSpeedTimers() {
    (this._speedTimers || []).forEach((t) => clearTimeout(t))
    this._speedTimers = []
  },

  _clearRateLandingTimer() {
    if (this._rateLandingTimer) {
      clearTimeout(this._rateLandingTimer)
      this._rateLandingTimer = null
    }
  },

  _clearPlayRetryTimer() {
    if (this._playRetryTimer) {
      clearTimeout(this._playRetryTimer)
      this._playRetryTimer = null
    }
  },

  _markSeek(target) {
    if (IS_IOS) return null
    const now = Date.now()
    const prev = this._diagSeekAt || 0
    this._diagSeekAt = now; this._diagSeekTarget = target
    return prev ? now - prev : null
  },

  _diagEnv() {
    if (IS_IOS) return
    try {
      const info = (wx.getDeviceInfo && wx.getDeviceInfo()) || {}
      const base = (wx.getAppBaseInfo && wx.getAppBaseInfo()) || {}
      let sys = {}
      try { sys = wx.getSystemInfoSync ? wx.getSystemInfoSync() : {} } catch (e) {}
      const pick = (k) => info[k] || base[k] || sys[k] || ''
      diagLog('device', {
        brand: pick('brand'), model: pick('model'), system: pick('system'),
        platform: pick('platform'), version: pick('version'), SDKVersion: pick('SDKVersion'),
      })
      if (typeof wx.getNetworkType === 'function') {
        wx.getNetworkType({
          success: (res) => diagLog('net-type', { networkType: res && res.networkType }),
          fail: () => {},
        })
      }
    } catch (e) {}
  },

  _diagDurCheck(audio) {
    if (IS_IOS || !audio) return
    const d = Number(audio.duration)
    const val = isFinite(d) ? Math.round(d * 100) / 100 : null
    const prev = this._diagDur
    this._diagDur = val
    if (prev === undefined || prev === val) return
    diagLog('dur-change', Object.assign({ from: prev, to: val }, snap(audio)))
  },

  _diagTick(audio, cur) {
    if (IS_IOS) return
    this._diagDurCheck(audio)
    if ((this._diagTicks || 0) >= 30) return
    const now = Date.now()
    const buf = bufNum(audio)
    const due = !this._diagTickAt || now - this._diagTickAt >= 1000 ||
      (buf != null && this._diagBufAt != null && Math.abs(buf - this._diagBufAt) >= 3)
    if (!due) return
    this._diagTickAt = now; this._diagBufAt = buf
    this._diagTicks = (this._diagTicks || 0) + 1
    diagLog('tick', Object.assign(snap(audio), {
      cur: r2(cur), point: this._resumePoint || 0, applied: !!this._resumeApplied,
    }))
  },

  // 刻意例外（非 utils/request.js）：Range 探测需自定义 Range 头 + arraybuffer，且 401 不能触发全局登出。
  // 解读注意：微信若剥掉 Range 头会得到 200 + 全量 len，不能据此判定服务端不支持 Range；<431KB 文件 430000 段 416 属预期。
  _diagRangeProbe(url) {
    if (IS_IOS || !url || typeof wx.request !== 'function' || this._diagRangeProbed) return
    this._diagRangeProbed = true
    const pickHdr = (h) => {
      const out = {}
      if (!h) return out
      Object.keys(h).forEach((k) => {
        const lk = String(k).toLowerCase()
        if (lk === 'content-range' || lk === 'accept-ranges' || lk === 'content-length' ||
            lk === 'content-type' || lk === 'content-encoding' || lk === 'cache-control') {
          out[lk] = h[k]
        }
      })
      return out
    }
    const fire = (range, delay) => setTimeout(() => {
      if (this._unloaded) return
      try {
        wx.request({
          url, method: 'GET', header: { Range: range }, responseType: 'arraybuffer',
          success: (res) => {
            const d = res && res.data
            const len = d && (d.byteLength != null ? d.byteLength : d.length)
            diagLog('range-probe', {
              range, status: res && res.statusCode, len: len == null ? null : len,
              hdr: pickHdr(res && res.header),
            })
            this._refreshDiagPanel()
          },
          fail: (err) => {
            diagLog('range-probe-fail', { range, errMsg: err && err.errMsg })
            this._refreshDiagPanel()
          },
        })
      } catch (e) {
        diagLog('range-probe-fail', { range, errMsg: String((e && e.message) || e) })
        this._refreshDiagPanel()
      }
    }, delay)
    fire('bytes=0-1023', 300)
    fire('bytes=430000-431023', 900)
  },

  /** 批 318c/318e：Android 诊断快照；iOS 直接返回 null 不读属性。 */
  _diagState(audio, extra) {
    if (IS_IOS) return null
    const a = audio || this._audio
    const num = (v) => (v != null && isFinite(Number(v)) ? Number(v) : null)
    const state = Object.assign({
      tap: this._tapSeq || 0, hasAudio: !!a, canplay: !!this._audioCanPlay,
      want: !!this._wantPlay, playing: !!this.data.playing, state: this.data.playState,
      loading: !!this.data.audioLoading, pendingTap: !!this._pendingTapPlay,
      pendingPlay: !!this._pendingPlay, rebuildPending: !!this._rebuildPending,
      baselineSent: !!this._baselineSent, baselineInFlight: !!this._baselineInFlight,
      resumeApplied: !!this._resumeApplied, resumeTarget: num(this._resumeTarget),
      resumeAttempts: this._resumeAttempts || 0, progressSettled: !!this._progressSettled,
      progressDeferredPlay: !!this._progressDeferredPlay, resumePoint: num(this._resumePoint),
      userSeeked: !!this._userSeeked, resumePendingConfirm: !!this._resumePendingConfirm,
      resumeRecoverAttempts: this._resumeRecoverAttempts || 0,
      sessionStart: num(this._sessionStart), seekEpoch: this._seekEpoch || 0,
      paused: a && typeof a.paused === 'boolean' ? a.paused : null,
      playBeforeCanplay: !!this._playBeforeCanplay, retryAttempts: this._playRetryAttempts || 0,
      cur: a ? num(a.currentTime) : null, dur: a ? num(a.duration) : null,
      buffered: bufNum(a),
      rate: a && typeof a.playbackRate === 'number' && isFinite(a.playbackRate)
        ? Math.round(a.playbackRate * 100) / 100 : null,
    }, extra || {})
    if (a && typeof a.startTime === 'number' && isFinite(a.startTime) && a.startTime > 0) {
      state.st = Math.round(a.startTime * 100) / 100
    }
    return state
  },

  /**
   * 批 318c（Android-only）：首击 play 可能被系统静默丢弃（不回调 onPlay/onError）。
   * 有界定时重试直到 onPlay 到达；iOS 直接返回，完全保持原路径。
   */
  _schedulePlayRetry(audio, delay) {
    if (IS_IOS) return
    this._clearPlayRetryTimer()
    const attempts = this._playRetryAttempts || 0
    let wait = delay
    let nextAttempt = attempts
    if (wait == null) {
      if (attempts >= ANDROID_PLAY_RETRY_DELAYS.length) {
        diagLog('play-retry-exhausted', this._diagState(audio, { attempts }))
        return
      }
      wait = ANDROID_PLAY_RETRY_DELAYS[attempts]
      nextAttempt = attempts + 1
    }
    this._playRetryAttempts = nextAttempt
    diagLog('play-retry-arm', this._diagState(audio, { wait, attempts: nextAttempt }))
    this._playRetryTimer = setTimeout(() => {
      this._playRetryTimer = null
      if (this._unloaded || this._audio !== audio) return
      if (!this._wantPlay || this.data.playing) return
      if (this.data.playState === 'ended' || this.data.playState === 'error') return
      // 批 318d：若系统已处于播放/缓冲态（paused=false），不得再次 play 覆盖续播落点
      if (audio && audio.paused === false) {
        diagLog('play-retry-skip-paused-false', this._diagState(audio))
        return
      }
      diagLog('play-retry-fire', this._diagState(audio, { attempts: this._playRetryAttempts || 0 }))
      this._startAudioPlay(audio)
    }, wait)
  },

  _markProgressSettled() {
    if (this._progressSettled) return
    this._progressSettled = true
    diagLog('progress-settled', this._diagState(null))
    if (!IS_IOS) this._flushDeferredPlayForProgress()
  },

  _shouldWaitProgressBeforePlay() {
    return !IS_IOS && !this._progressSettled && !this._isDemoReadOnly()
  },

  _deferPlayForProgress() {
    if (IS_IOS) return
    this._progressDeferredPlay = true
    if (!this._progressSettled && !this.data.playing) {
      try { this.setData({ audioLoading: true }) } catch (e) {}
    }
    diagLog('play-wait-progress', this._diagState(null))
  },

  _flushDeferredPlayForProgress() {
    if (IS_IOS || !this._progressSettled || !this._progressDeferredPlay) return
    this._progressDeferredPlay = false
    if (this._unloaded) return
    const audio = this._audio
    const stopLoading = () => { try { this.setData({ audioLoading: false }) } catch (e) {} }
    if (!audio || !this._wantPlay || this.data.playing || this.data.playState === 'ended' ||
        this.data.playState === 'error') {
      if (!this.data.playing) stopLoading()
      return
    }
    if (this._pendingPlay || this._rebuildPending) return
    if (!this._resumeApplied && !this._resumePendingConfirm) this._applyResume()
    this._userStartedPlay = true
    this._wantPlay = true
    const baselineStart = this._sessionStart != null ? this._sessionStart
      : (this._rebuildSeekTarget != null ? Math.floor(this._rebuildSeekTarget)
        : (this._resumeTarget != null ? Math.floor(this._resumeTarget) : Math.floor(audio.currentTime || 0)))
    diagLog('play-wait-progress-flush', this._diagState(audio, { baselineStart }))
    this._playWhenBaselineReady(audio, baselineStart)
  },

  /** 批 318e（Android-only）：续播落点确认制恢复；返回 true=忽略本次旧位置采样。 */
  _maybeRecoverResumePosition(audio, source, curInput) {
    if (IS_IOS || this._unloaded || this._audio !== audio) return false
    if (this._userSeeked || this.data.finished) return false
    if (this._rebuildSeekTarget != null || this._userSeekTarget != null ||
        this._needsRateLanding || this._rateLandingTimer || this._dragging) return false
    const target = Number(this._resumePoint) || 0
    if (target <= 0) return false
    const cur = curInput != null ? Number(curInput) : (Number(audio.currentTime) || 0)
    if (cur >= target - 2) {
      if (this._resumePendingConfirm) {
        this._resumePendingConfirm = false; this._resumeApplied = true; this._resumeTarget = null
        diagLog('resume-recover-confirmed', this._diagState(audio, { cur, target, source }))
      }
      return false
    }
    const tries = this._resumeRecoverAttempts || 0
    if (tries >= MAX_RESUME_RECOVER_ATTEMPTS) {
      if (this._resumePendingConfirm || !this._resumeRecoverExhaustedLogged) {
        this._resumePendingConfirm = false; this._resumeRecoverExhaustedLogged = true
        this._resumeApplied = true; this._resumeTarget = null; this._resumePoint = 0
        const actual = Math.floor(cur) || 0
        if (this._sessionStart != null && this._sessionStart > actual) {
          this._sessionStart = actual; this._seekEpoch += 1; this._lastBeatAt = Date.now()
        }
        diagLog('resume-recover-exhausted', this._diagState(audio, { cur, target, source, actual }))
      }
      return false
    }
    if (this._resumePendingConfirm && Date.now() - (this._lastResumeRecoverAt || 0) < 700) return true
    this._resumeRecoverAttempts = tries + 1
    this._lastResumeRecoverAt = Date.now(); this._resumePendingConfirm = true
    this._resumeApplied = false; this._resumeTarget = target
    const sincePrevSeekMs = this._markSeek(target)
    diagLog('play-resume-recover', this._diagState(audio, {
      cur, target, source, attempt: this._resumeRecoverAttempts, sincePrevSeekMs,
    }))
    try { audio.seek(target) } catch (e) {}
    this._rawCurrent = target
    try {
      this.setData({
        currentTime: target, displayTime: fmt(target),
        progressPercent: percent(target, this.data.duration),
        seekValue: sliderSec(target, this.data.duration),
      })
    } catch (e) {}
    return true
  },

  /** 批 318/318c：Android 统一 play 入口（canplay 前补播/有界重试）；iOS 原路径。 */
  _startAudioPlay(audio) {
    if (this._unloaded || this._audio !== audio) return
    if (IS_IOS) {
      // iOS 保持原调用路径（不包 try/catch、不调度重试），确保苹果端行为完全不变
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      audio.play()
      return
    }
    if (!this._audioCanPlay) {
      this._playBeforeCanplay = true
      this._preCanplayGuardUntil = Date.now() + 1500
    } else {
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
    }
    diagLog('play-call', this._diagState(audio, { retryAttempts: this._playRetryAttempts || 0 }))
    try {
      audio.play()
    } catch (e) {
      diagLog('play-throw', this._diagState(audio, { msg: (e && e.message) || String(e) }))
    }
    this._schedulePlayRetry(audio)
  },

  _clearRebuildSettleTimer() {
    if (this._rebuildSettleTimer) {
      clearTimeout(this._rebuildSettleTimer)
      this._rebuildSettleTimer = null
    }
  },

  _clearRebuildKickTimer() {
    if (this._rebuildKickTimer) {
      clearTimeout(this._rebuildKickTimer)
      this._rebuildKickTimer = null
    }
  },

  _clearRebuildRetryTimers() {
    (this._rebuildRetryTimers || []).forEach((t) => clearTimeout(t))
    this._rebuildRetryTimers = []
  },

  _clearUserSeekTimer() {
    if (this._userSeekTimer) {
      clearTimeout(this._userSeekTimer)
      this._userSeekTimer = null
    }
  },

  _clearUserSeekTarget() {
    this._clearUserSeekTimer()
    this._userSeekTarget = null
  },

  _markUserSeek(target) {
    this._clearUserSeekTarget()
    this._userSeekTarget = target
    this._userSeekTimer = setTimeout(() => {
      this._userSeekTimer = null
      this._userSeekTarget = null
    }, 1500)
  },

  _rebuildTol(target) {
    return Math.min(1, Math.max(0.25, Number(target) * 0.2))
  },

  _disposeAudio(audio) {
    if (!audio) return
    this._detachAudio(audio)
    try { if (typeof audio.stop === 'function') audio.stop() } catch (e) { /* 忽略 */ }
    try {
      audio.destroy()
    } catch (e) {
      try { if (typeof audio.pause === 'function') audio.pause() } catch (e2) { /* 忽略 */ }
    }
  },

  _clearRebuildState() {
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._pendingPlay = false
    this._rebuildPending = false
    this._rebuildSeekTarget = null
  },

  _cancelDrag() {
    if (!this._dragging) return
    this._dragging = false
    this._dragPausedPlay = false
    this._wantPlay = false
    const audio = this._audio
    const cur = audio && isFinite(Number(audio.currentTime))
      ? Number(audio.currentTime)
      : (Number(this._rawCurrent) || 0)
    this._rawCurrent = cur
    const patch = {
      dragging: false,
      dragHint: '',
      dragHintPercent: 0,
      currentTime: cur,
      displayTime: fmt(cur),
      progressPercent: percent(cur, this.data.duration),
      seekValue: sliderSec(cur, this.data.duration),
    }
    if (this.data.playState !== 'ended') patch.playState = 'paused'
    this.setData(patch)
  },

  /** 销毁旧 context 前全部摘空回调：旧回调销毁后仍可能补发，不得扰动新实例。 */
  _detachAudio(audio) {
    if (!audio) return
    ;['onCanplay', 'onWaiting', 'onPlay', 'onPause', 'onStop', 'onEnded', 'onError', 'onTimeUpdate', 'onSeeked'].forEach((fn) => {
      try {
        if (typeof audio[fn] === 'function') audio[fn](() => {})
      } catch (e) { /* 老基础库缺该回调 API：忽略 */ }
    })
  },

  async loadDetailAndInit(options = {}) {
    if (this._detailLoading) return // 单飞：重复点播放/重试不再并发拉详情并二次建实例
    this._detailLoading = true
    try {
      // 批 297（A-P2-01）：音频 URL 不再回退 30 天长 token——与详情并行预取 10 分钟短票，
      // 取不到票给可重试错误态（不建无声/401 的音频实例）。
      // 批 298：用户显式重试（onRetry/点播放）绕过取票退避/冷却，避免冷却期按钮无效
      const userRetry = !!(options && options.retry)
      diagLog('detail-start', this._diagState(null, { retry: userRetry }))
      const ticketPromise = (
        userRetry
          ? mediaTicket.ensure(true, { bypassBackoff: true })
          : mediaTicket.ensure()
      ).catch(() => '')
      let fresh = null
      if (this.data.bookId) {
        try {
          fresh = await api.getBookDetail(this.data.bookId)
        } catch (e) {
          if (this._unloaded) return
          // 详情失败：若入口自带可播信息仍可起播；否则给可见失败态 + 重试
          if (!this.data.book || !this.data.book.audio_url) {
            this.setData({
              playState: 'error',
              canRetry: true,
              audioLoading: false,
              anomalyMsg: (e && e.message) || '书籍信息加载失败，请重试',
            })
            return
          }
        }
      }
      if (this._unloaded) return
      if (fresh) {
        const merged = media.formatBook({ ...this.data.book, ...fresh })
        // 封面背景：formatBook 已把相对路径补成完整 URL（utils/media.js）；无封面时留空不渲染
        this.setData({ book: merged, bgCover: merged.cover_url || '' })
        this._applyDuration(merged.audio_duration)
      }
      const ticketReady = await ticketPromise
      if (this._unloaded) return
      diagLog('detail-ready', this._diagState(null, { fresh: !!fresh, ticket: !!ticketReady }))
      if (!ticketReady && !mediaTicket.get()) {
        this.setData({
          playState: 'error',
          canRetry: true,
          audioLoading: false,
          playing: false,
          anomalyMsg: '播放凭证获取失败，请点重试',
        })
        return
      }
      this._initAudio()
    } finally {
      this._detailLoading = false
    }
  },

  /** 总时长落地（唯一写入口）：后端秒数优先，audio.duration 只在后端缺值时兜底。 */
  _applyDuration(sec) {
    const d = Number(sec)
    if (!d || !isFinite(d) || d <= 0) return
    if (this.data.durationKnown && Math.abs(d - this.data.duration) < 0.5) return
    const patch = {
      duration: d,
      durationKnown: true,
      displayDuration: fmt(d),
      progressPercent: percent(this.data.currentTime, d),
    }
    this.setData(patch)
    this._syncSeekRange(this.data.currentTime)
  },

  /**
   * 拖动上限 = **已听最远点**（历史续播点 vs 本次播放位置取大），只增不减、且不超过总时长。
   * 这是"不允许往后拖"的唯一实现点：滑块 max 就是边界，未听区在组件层不可达。
   */
  _syncSeekRange(cur) {
    const c = Math.max(0, Number(cur) || 0)
    const history = Number(this.data.lastPosition) || 0
    const prev = Number(this.data.seekMax) || 0
    let max = Math.floor(Math.max(prev, history, c))
    const dur = Number(this.data.duration) || 0
    if (dur > 0 && max > Math.floor(dur)) max = Math.floor(dur)
    if (max < 0) max = 0
    const patch = {
      seekMax: max,
      seekEnabled: !!this.data.durationKnown && max >= 1,
    }
    if (!this._dragging) patch.seekValue = sliderSec(c, dur)
    this.setData(patch)
  },

  /** 用户可拖动的真正上限：已听最远点 ∩ 总时长（时长未知时不可拖 = 0）。 */
  _seekLimit() {
    if (!this.data.durationKnown) return 0
    const dur = Number(this.data.duration) || 0
    const heard = Math.max(0, Number(this.data.seekMax) || 0)
    if (dur <= 0) return 0
    return Math.min(Math.floor(heard), Math.floor(dur))
  },

  async loadProgress() {
    const { bookId, childId } = this.data
    if (!childId || !bookId) {
      this._markProgressSettled()
      return
    }
    const seq = ++this._progressSeq
    const reportVersion = this._reportAppliedSeq
    let staleByVersion = false
    diagLog('progress-start', this._diagState(null, { seq }))
    try {
      const p = await api.getProgress(bookId, childId, { showError: false })
      if (this._unloaded || seq !== this._progressSeq) return
      // 批 298 P2-7：慢查询期间若有上报成功（版本前进），旧快照不得覆盖较新的 UI 进度
      if (reportVersion !== this._reportAppliedSeq) {
        staleByVersion = true
        diagLog('progress-stale', this._diagState(null, { seq }))
        return
      }
      // 续播点 = resume_position（旧后端回退 max(last_position, coverage_seconds)）。
      const resume = Number(
        p.resume_position != null
          ? p.resume_position
          : Math.max(p.last_position || 0, p.coverage_seconds || 0)
      ) || 0
      this.setData({
        // 2026-12-02：展示层双保险——服务端已把覆盖率钳到 100，前端再钳一次
        coveragePercent: Math.min(100, Number(p.coverage_percent) || 0),
        // finished 粘滞：一旦读完不被旧/迟到的进度响应回写成 false
        finished: !!p.finished || !!this.data.finished,
        lastPosition: resume,
        progressLoadFailed: false,
        demoScopeBlocked: false,
      })
      diagLog('progress-ok', this._diagState(null, {
        seq, lastPosition: resume, finished: !!p.finished,
      }))
      // 拖动上限先吃进历史续播点（听过的书一进来就能拖回 0~最远点）
      this._syncSeekRange(this.data.currentTime)
      this._applyResume()
    } catch (e) {
      if (this._unloaded || seq !== this._progressSeq) return
      if (reportVersion !== this._reportAppliedSeq) {
        staleByVersion = true
        diagLog('progress-stale', this._diagState(null, { seq, failed: true }))
        return
      }
      diagLog('progress-fail', this._diagState(null, {
        seq, code: e && e.statusCode, errorCode: e && e.errorCode,
      }))
      // 批 290B（P1-10 / S600）：演示态个人数据 403 demo_scope——显示统一演示提示，
      // 不落成"进度未同步·点此重试"（403 永远重试失败）。
      if (e && e.errorCode === 'demo_scope') {
        this.setData({ progressLoadFailed: false, demoScopeBlocked: true })
        return
      }
      // 2026-12-08 审计 P2-13：后端对"没有进度"返回 200 + 全 0（见 ReadingService.get_progress），
      // 所以这里只可能是网络/5xx——原实现一律当"新书无进度"，家长会以为阅读记录丢了。
      // 如实成态（不清零、不覆盖已有进度），并给可点重试入口。
      this.setData({ progressLoadFailed: true, demoScopeBlocked: false })
      const code = e && e.statusCode
      wx.showToast({
        title: code === 0 ? '网络不佳，阅读进度未同步' : '阅读进度加载失败，可点上方重试',
        icon: 'none',
      })
    } finally {
      if (seq === this._progressSeq) {
        if (!IS_IOS && staleByVersion && !this._progressStaleRetryDone) {
          this._progressStaleRetryDone = true
          diagLog('progress-stale-refetch', this._diagState(null, { seq }))
          setTimeout(() => {
            if (!this._unloaded && seq === this._progressSeq) this.loadProgress()
          }, 0)
        } else {
          if (staleByVersion) diagLog('progress-stale-giveup', this._diagState(null, { seq }))
          this._markProgressSettled()
        }
      }
    }
  },

  _clearPendingEndReport() {
    this._pendingEndReport = null
    this._pendingEndStart = null
  },

  _flushPendingEndReport(pinnedBeat = null) {
    if (this._pendingEndReport == null) return Promise.resolve(null)
    const pendingEnd = this._pendingEndReport
    const pendingStart = this._pendingEndStart != null ? this._pendingEndStart : this._sessionStart
    // 批 303（MINI-01）：同一笔待补报只允许一个在途请求；重听/onPlay/onHide 同时触发时不重复发送。
    const key = `${pendingStart}:${pendingEnd}`
    if (this._pendingEndFlush && this._pendingEndFlushKey === key) {
      return this._pendingEndFlush
    }
    let p
    p = Promise.resolve(this._reportNow(true, pendingEnd, false, pinnedBeat, pendingStart)).then((res) => {
      if (res && this._pendingEndReport === pendingEnd) {
        this._clearPendingEndReport()
        if (!this._unloaded) this.setData({ progressLoadFailed: false })
      } else if (!res && this._pendingEndReport === pendingEnd && !this._unloaded) {
        // 批 298：补报失败（非 429 或定时器已不存在）必须保留可见出口，不能静默悬挂
        this.setData({ progressLoadFailed: true })
      }
      if (this._pendingEndFlush === p) {
        this._pendingEndFlush = null
        this._pendingEndFlushKey = null
      }
      return res
    }, (err) => {
      if (this._pendingEndFlush === p) {
        this._pendingEndFlush = null
        this._pendingEndFlushKey = null
      }
      throw err
    })
    this._pendingEndFlush = p
    this._pendingEndFlushKey = key
    return p
  },

  _diagText() {
    const raw = diagRing.length ? diagRing.join('\n') : '（暂无播放日志，请先复现一次再点复制）'
    if (raw.length <= DIAG_TEXT_MAX) return raw
    const half = DIAG_TEXT_MAX >> 1
    return `${raw.slice(0, half)}\n…（中段省略）…\n${raw.slice(raw.length - half)}`
  },

  _refreshDiagPanel() {
    if (IS_IOS || !this.data.showDiagPanel) return
    try {
      this.setData({ diagText: this._diagText(), diagCount: diagRing.length })
    } catch (e) {}
  },

  onCopyDiagLogs() {
    if (IS_IOS) return
    if (!this._diagRangeProbed && this._diagAudioUrl) this._diagRangeProbe(this._diagAudioUrl)
    const text = this._diagText()
    this.setData({ showDiagPanel: true, diagText: text, diagCount: diagRing.length })
    try {
      if (!wx.setClipboardData) return
      wx.setClipboardData({
        data: text,
        success: () => {
          try { wx.showToast({ title: `已复制 ${diagRing.length} 条日志`, icon: 'none' }) } catch (e) {}
        },
        fail: () => {
          try { wx.showToast({ title: '复制失败，请截图日志页发给开发', icon: 'none' }) } catch (e) {}
        },
      })
    } catch (e) {}
  },

  onCloseDiagPanel() {
    this.setData({ showDiagPanel: false })
  },

  async onRunResumeExperiment() {
    if (IS_IOS) return
    if (this._expRunning) {
      try { wx.showToast({ title: '续播实验进行中，请稍候', icon: 'none' }) } catch (e) {}
      return
    }
    if (this.data.playing || this._wantPlay) {
      try { wx.showToast({ title: '请先暂停播放再运行续播实验', icon: 'none' }) } catch (e) {}
      return
    }
    const target = Number(this._resumePoint) || Number(this.data.lastPosition) || 0
    const url = this._diagAudioUrl
    if (target <= 0 || !url) {
      try {
        wx.showToast({
          title: target <= 0 ? '本书暂无续播点' : '音频未就绪，请稍后再试', icon: 'none',
        })
      } catch (e) {}
      return
    }
    this._expRunning = true
    diagLog('exp-start', { target, speed: this._desiredSpeed || this.data.speed || 1 })
    try { wx.showToast({ title: '续播实验开始，约 30–60 秒', icon: 'none' }) } catch (e) {}
    try {
      await this._runResumeExperiments(url, target)
    } catch (e) {
      diagLog('exp-error', { msg: String((e && e.message) || e) })
    }
    this._expRunning = false
    diagLog('exp-all-done', {})
    try {
      if (!this._unloaded) wx.showToast({ title: '续播实验完成，请点复制播放日志', icon: 'none' })
    } catch (e) {}
  },

  _expCreate(exp, url, pre) {
    const a = wx.createInnerAudioContext()
    const st = {
      canplay: false, playing: false, tu: false, seekAt: 0, seekTarget: null, stopped: false,
    }
    const log = (tag, extra) => {
      if (st.stopped) return
      diagLog('exp-' + tag, Object.assign({ exp }, snap(a), extra || {}))
    }
    try {
      a.playbackRate = this._desiredSpeed || this.data.speed || 1.0
      a.volume = 0
      a.obeyMuteSwitch = false
    } catch (e) {}
    a.onCanplay(() => { st.canplay = true; log('canplay') })
    a.onPlay(() => { st.playing = true; log('play') })
    a.onPause(() => log('pause'))
    a.onWaiting(() => log('waiting'))
    a.onError((err) => log('audio-error', { errCode: err && err.errCode, errMsg: err && err.errMsg }))
    a.onTimeUpdate(() => { st.tu = true })
    a.onSeeked(() => log('seeked', {
      sinceSeekMs: st.seekAt ? Date.now() - st.seekAt : null,
      seekTarget: st.seekTarget,
    }))
    if (typeof a.onProgress === 'function') {
      let last = 0
      a.onProgress(() => {
        const now = Date.now()
        if (now - last >= 1000) { last = now; log('progress') }
      })
    }
    if (pre) pre(a)
    a.src = url
    return { a, st, log }
  },

  _expStop(ctx) {
    if (!ctx) return
    ctx.st.stopped = true
    try { ctx.a.stop() } catch (e) {}
    try { ctx.a.destroy() } catch (e) {}
  },

  async _expWait(ctx, cond, maxMs, tag, extra) {
    const t0 = Date.now()
    let last = 0
    while (Date.now() - t0 < maxMs) {
      if (this._unloaded || ctx.st.stopped) return false
      if (cond()) return true
      if (Date.now() - last >= 1000) {
        last = Date.now()
        ctx.log(tag, Object.assign({ elapsedMs: Date.now() - t0 }, extra || {}))
      }
      await sleep(250)
    }
    return false
  },

  async _expObserve(ctx, ms) {
    const t0 = Date.now()
    while (Date.now() - t0 < ms) {
      if (this._unloaded || ctx.st.stopped) return
      ctx.log('obs', { elapsedMs: Date.now() - t0 })
      await sleep(500)
    }
    if (!this._unloaded && !ctx.st.stopped) ctx.log('end', { elapsedMs: Date.now() - t0 })
  },

  _expSeek(ctx, target) {
    ctx.st.seekAt = Date.now()
    ctx.st.seekTarget = target
    ctx.log('seek', { target })
    try { ctx.a.seek(target) } catch (e) {
      ctx.log('seek-throw', { msg: String((e && e.message) || e) })
    }
  },

  async _runResumeExperiments(url, target) {
    const run = async (exp) => {
      let ctx = null
      try {
        if (exp === 'A') {
          ctx = this._expCreate('A', url)
          const ok = await this._expWait(ctx, () =>
            ctx.st.canplay && Number(ctx.a.duration) > 0 &&
            Number(ctx.a.buffered) >= target + 2, 10000, 'wait-buffer', { need: target + 2 })
          ctx.log('seek-prep', { ready: ok })
          this._expSeek(ctx, target)
          await this._expObserve(ctx, 2000)
        } else if (exp === 'B') {
          ctx = this._expCreate('B', url)
          ctx.log('play-call')
          ctx.a.play()
          const ok = await this._expWait(ctx, () =>
            ctx.st.tu && ctx.st.playing && ctx.a.paused === false &&
            Number(ctx.a.duration) > 0 && Number(ctx.a.buffered) >= target + 2,
          10000, 'wait-buffer', { need: target + 2 })
          ctx.log('seek-prep', { ready: ok })
          this._expSeek(ctx, target)
          await this._expObserve(ctx, 2000)
        } else if (exp === 'C') {
          ctx = this._expCreate('C', url, (a) => {
            try { a.startTime = target } catch (e) {}
            diagLog('exp-starttime', {
              exp: 'C', target, beforeSrc: true, st: r2(a.startTime),
            })
          })
          await this._expWait(ctx, () => ctx.st.canplay, 8000, 'wait-canplay')
          ctx.log('play-call')
          ctx.a.play()
          await this._expObserve(ctx, 2000)
          ctx.log('pause-call')
          ctx.a.pause()
          await sleep(300)
          ctx.log('replay-call')
          ctx.a.play()
          await this._expObserve(ctx, 1500)
        } else if (exp === 'D') {
          ctx = this._expCreate('D', url)
          ctx.log('play-call')
          ctx.a.play()
          await sleep(300)
          this._expSeek(ctx, target)
          await this._expObserve(ctx, 2000)
        } else if (exp === 'E') {
          ctx = this._expCreate('E', url)
          ctx.log('play-call')
          ctx.a.play()
          const ok = await this._expWait(ctx, () =>
            Number(ctx.a.buffered) >= Number(ctx.a.currentTime) + 5,
          10000, 'wait-buffer', { ahead: 5 })
          const tgt = r2(Number(ctx.a.currentTime) + 5) || 5
          ctx.log('seek-prep', { ready: ok, target: tgt })
          this._expSeek(ctx, tgt)
          await this._expObserve(ctx, 2000)
        }
      } catch (e) {
        diagLog('exp-error', { exp, msg: String((e && e.message) || e) })
      } finally {
        this._expStop(ctx)
        await sleep(200)
      }
    }
    const list = ['A', 'B', 'C', 'D', 'E']
    for (let i = 0; i < list.length; i++) {
      if (this._unloaded) break
      await run(list[i])
    }
  },

  onRetryProgress() {
    if (this._isDemoReadOnly()) return
    // P1-03：完播上报失败 → 先用缓存的结束位置补报，成功后再刷新进度；失败保留 pending
    if (this._pendingEndReport != null) {
      this._flushPendingEndReport().then((res) => {
        if (!res || this._unloaded) return
        this.loadProgress()
      })
      return
    }
    if (!this.data.progressLoadFailed) return
    this.loadProgress()
  },

  _applyResume() {
    // 未读完书从 last_position 续播（多处触发兜底；已读完不续播，避免尾部伪音）。
    if (this._dragging) return // 用户正在拖（或刚拖完还没落位）：别把播放头抢回历史续播点
    if (this.data.playState === 'ended' || this.data.playState === 'error') return // 结束/错误态不自动续播
    if (!IS_IOS && this._resumePendingConfirm) return
    // 用户已主动起播（且不是此前尝试续播的乐观显示）：晚到进度不得中途把播放头拽回续播点
    if ((this._userStartedPlay || (Number(this.data.currentTime) || 0) > 0.5) &&
      this._resumeTarget == null) return
    const { lastPosition, finished, duration, durationKnown } = this.data
    if (lastPosition <= 0 || finished || !this._audio || this._resumeApplied) return
    // 续播点贴尾（≤3 秒）视同读完：seek 过去会立刻 ended，体验像"点了没反应"
    const actualCap = Number(this._actualDuration) > 0 ? Number(this._actualDuration) : 0
    const capDur = actualCap > 0
      ? (durationKnown ? Math.min(Number(duration) || actualCap, actualCap) : actualCap)
      : (durationKnown ? Number(duration) || 0 : 0)
    if (capDur > 0 && lastPosition >= capDur - 3) return
    // 不置 _resumeApplied：由 onSeeked 确认落点才算完成；最多 4 次尝试。
    if ((this._resumeAttempts || 0) >= 4) return
    this._resumeAttempts = (this._resumeAttempts || 0) + 1
    this._resumeTarget = lastPosition
    this._clearRateLandingTimer()
    this._rateLandingTarget = null
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    const seekTo = capDur > 0 ? Math.min(lastPosition, capDur) : lastPosition
    if (!IS_IOS) this._resumePoint = seekTo
    const sincePrevSeekMs = this._markSeek(seekTo)
    diagLog('resume-seek', this._diagState(this._audio, {
      seekTo, attempts: this._resumeAttempts, sincePrevSeekMs,
    }))
    this._audio.seek(seekTo)
    this._rawCurrent = seekTo
    this.setData({
      currentTime: seekTo,
      displayTime: fmt(seekTo),
      progressPercent: percent(seekTo, duration),
      seekValue: sliderSec(seekTo, duration),
    })
  },

  /**
   * 2026-12-02（iOS 真机）：重建播放器后的"落位 + 续播"。
   * 批 295（2026-12-18 真机热修）：iOS 重建后 onSeeked 可能先报 currentTime=0（seek 早于可 seek
   * 时机被丢弃），绝不能拿它改写界面/会话起点；所有重建事件必须等回位确认或重试落地。
   */
  _applyRebuildPosition(audio) {
    if (this._audio !== audio) return
    const target = this._rebuildSeekTarget
    if (target == null) return
    const cur = Number(audio.currentTime) || 0
    const tol = this._rebuildTol(target)
    if (cur >= target - tol) {
      // 已在目标附近或已向前播放：算落位，不要把播放头再拽回目标点
      this._rebuildSeekTarget = null
      this._clearRebuildRetryTimers()
      this._rawCurrent = cur
      if (!this._dragging) {
        this.setData({
          currentTime: cur,
          displayTime: fmt(cur),
          progressPercent: percent(cur, this.data.duration),
          seekValue: sliderSec(cur, this.data.duration),
        })
      }
      return
    }
    this._markSeek(target)
    try { audio.seek(target) } catch (e) { /* 基础库暂不可 seek：由重试兜底 */ }
    this._rawCurrent = target
    if (!this._dragging) {
      this.setData({
        currentTime: target,
        displayTime: fmt(target),
        progressPercent: percent(target, this.data.duration),
        seekValue: sliderSec(target, this.data.duration),
      })
    }
  },

  _scheduleRebuildPositionRetry(audio) {
    this._clearRebuildRetryTimers()
    ;[120, 400, 900, 1600].forEach((ms, idx) => {
      this._rebuildRetryTimers.push(setTimeout(() => {
        if (this._audio !== audio || this._rebuildSeekTarget == null) return
        if (idx === 3) {
          // 最终兜底：极端基础库 seek 始终不生效时，放回真实位置避免界面卡在旧点
          const cur = Number(audio.currentTime) || 0
          const target = this._rebuildSeekTarget
          if (cur < target - this._rebuildTol(target)) {
            this._rebuildSeekTarget = null
            this._rawCurrent = cur
            if (!this._dragging) {
              this.setData({
                currentTime: cur,
                displayTime: fmt(cur),
                progressPercent: percent(cur, this.data.duration),
                seekValue: sliderSec(cur, this.data.duration),
              })
            }
            return
          }
        }
        this._applyRebuildPosition(audio)
      }, ms))
    })
  },

  _applyPendingStart(audio) {
    if (this._audio !== audio) return
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    const shouldPlay = !!this._pendingPlay
    this._pendingPlay = false
    this._rebuildPending = false
    if (shouldPlay) this._wantPlay = true
    if (this._rebuildSeekTarget != null) this._applyRebuildPosition(audio)
    if (shouldPlay) {
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._playWhenBaselineReady(audio, this._sessionStart != null
        ? this._sessionStart
        : (this._rebuildSeekTarget != null
          ? Math.floor(this._rebuildSeekTarget)
          : Math.floor(audio.currentTime || 0)))
      if (this._rebuildSeekTarget != null) this._scheduleRebuildPositionRetry(audio)
    } else {
      this._autoResume = false
      this._autoResumeUntil = 0
    }
  },

  _finishRebuildSettle(audio) {
    if (this._audio !== audio) return
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._rebuildPending = false
    // 只认用户意图 _pendingPlay（onTogglePlay 暂停/拖动会清它），不被系统 pause 事件误伤
    const shouldPlay = !!this._pendingPlay
    this._pendingPlay = false
    if (shouldPlay) this._wantPlay = true
    if (this._rebuildSeekTarget != null) this._applyRebuildPosition(audio)
    if (shouldPlay) {
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._playWhenBaselineReady(audio, this._sessionStart != null
        ? this._sessionStart
        : (this._rebuildSeekTarget != null
          ? Math.floor(this._rebuildSeekTarget)
          : Math.floor(audio.currentTime || 0)))
      if (this._rebuildSeekTarget != null) this._scheduleRebuildPositionRetry(audio)
    } else {
      this._autoResume = false
      this._autoResumeUntil = 0
    }
  },

  /** canplay 一直不来时的起播/落位兜底（iOS 新 context 偶发不回调 canplay）。 */
  _scheduleRebuildKick(audio, delay) {
    this._clearRebuildKickTimer()
    this._rebuildKickTimer = setTimeout(() => {
      this._rebuildKickTimer = null
      if (this._audio !== audio) return
      if (this._rebuildPending || this._pendingPlay) {
        this._finishRebuildSettle(audio)
        return
      }
      // 暂停态重建：无自动播放意图，也要落位 + 清 loading + 清重建标记
      this._clearRebuildSettleTimer()
      this._rebuildPending = false
      this._autoResume = false
      this._autoResumeUntil = 0
      if (this._rebuildSeekTarget != null) this._applyRebuildPosition(audio)
      if (this.data.playState === 'loading') {
        this.setData({ audioLoading: false, playState: 'paused' })
      } else if (this.data.audioLoading) {
        this.setData({ audioLoading: false })
      }
    }, delay == null ? 180 : delay)
  },

  /**
   * iOS 切倍速的唯一可靠路径：销毁旧 context，用新速率（先于 src）重建，再 seek 回原位。
   * 播放中切换会有约 0.3~0.5s 的重连间隙，换来的是速率**真的生效**（旧实现写 playbackRate
   * 被 iOS 静默忽略，读回值却"看起来正确"，连自检都骗过）。
   */
  _rebuildAudio(rate) {
    // 批 297（A-P2-01）：重建前必须有可用短票（播放中票据过期后点倍速也能续票重建）
    if (!mediaTicket.get()) {
      // 批 298 P2-6：取票期间连续切倍速——保存最新目标，取票成功后按最新值重建
      this._pendingTicketRebuildRate = rate
      if (!this._ticketEnsurePending) {
        this._ticketEnsurePending = true
        mediaTicket
          .ensure(true)
          .then((t) => {
            this._ticketEnsurePending = false
            const latestRate = this._pendingTicketRebuildRate != null
              ? this._pendingTicketRebuildRate
              : rate
            this._pendingTicketRebuildRate = null
            if (this._unloaded) return
            if (t && latestRate != null) {
              this._rebuildAudio(latestRate)
              return
            }
            // 批 299 P2-4：取票返回空票——不能静默留着"新倍速 UI + 旧倍速播放器"
            this._rollbackSpeedAfterTicketFail()
          })
          .catch(() => {
            this._ticketEnsurePending = false
            this._pendingTicketRebuildRate = null
            if (!this._unloaded) this._rollbackSpeedAfterTicketFail()
          })
      }
      return
    }
    this._pendingTicketRebuildRate = null
    const audio = this._audio
    const wasEnded = this.data.playState === 'ended'
    const livePos = Number(audio && audio.currentTime)
    const rawPos = isFinite(livePos) && livePos > 0 ? livePos : Number(this._rawCurrent) || 0
    const pos = isFinite(rawPos) && rawPos > 0 ? Math.floor(rawPos) : 0
    const prevResumeApplied = !!this._resumeApplied
    const shouldPlay = !!this._wantPlay // 只认显式用户播放意图，避免暂停后 onPause 未到时被旧 data.playing 干扰
    this._reportNow(true) // 切换前把已听区间落账；失败保留旧起点，由下一次心跳补报
    this._desiredSpeed = rate
    this._speedDirty = rate !== 1.0
    this._needsRateLanding = false
    if (audio) this._disposeAudio(audio)
    this._audio = null
    // 位置未知（进度尚未返回）且此前未完成续播：不锁死续播，留给 loadProgress/onCanplay
    this._resumeApplied = wasEnded ? true : (prevResumeApplied || pos > 0)
    this._wantPlay = shouldPlay
    this._rebuildPending = true
    this._rebuildSeekTarget = null
    this._pendingPlay = shouldPlay
    this._autoResume = shouldPlay
    this._autoResumeUntil = shouldPlay ? Date.now() + 1500 : 0
    this._rateLandingTarget = null
    this._clearUserSeekTarget()
    this._clearRateLandingTimer()
    this._clearSpeedTimers()
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._initAudio()
    if (!this._audio) {
      this._rebuildPending = false
      this._pendingPlay = false
      this._autoResume = false
      this._autoResumeUntil = 0
      return
    }
    if (!wasEnded) {
      // 回位目标在 _initAudio 之后再设（其内部会清重建状态字段）
      this._rebuildSeekTarget = pos > 0 ? pos : null
    }
    // 不依赖 canplay 一定会来：无论播放/暂停都排兜底（暂停态用于落位+清 loading）
    this._scheduleRebuildKick(this._audio, shouldPlay ? 180 : 60)
    // 已播完（ended）切倍速：新 context 不停在尾部、不覆盖 ended 语义；等用户点 ↻ 从头重听
    if (wasEnded && this._audio && this.data.playState === 'loading') {
      this.setData({ audioLoading: false, playState: 'ended' })
    }
  },

  /** 批 299 P2-4：取票失败回滚倍速 UI 到实际生效值，避免 UI 显示新档而播放器仍是旧档。 */
  _rollbackSpeedAfterTicketFail() {
    const audioRate = this._audio && Number(this._audio.playbackRate)
    const desired = Number(this._desiredSpeed)
    const actualRate = desired > 0 && isFinite(desired)
      ? desired
      : (audioRate > 0 && isFinite(audioRate) ? audioRate : 1.0)
    this.setData({ speed: actualRate })
    try {
      wx.showToast({ title: '倍速切换失败，请重试', icon: 'none' })
    } catch (e) { /* 提示失败不影响回滚 */ }
  },

  _initAudio() {
    const { book, childId } = this.data
    if (this._unloaded) return // 已退出页面：不再创建音频实例
    diagLog('audio-init', this._diagState(null, {
      hasAudioUrl: !!(book && book.audio_url), hasChildId: !!childId,
    }))
    // 音频 URL 用 10 分钟短票；重建前先销毁旧 context。
    if (this._audio) {
      const old = this._audio
      this._audio = null
      this._disposeAudio(old)
    }
    this._actualDuration = 0
    this._resumeAttempts = 0
    this._rateLandingTarget = null
    this._resumePendingConfirm = false; this._resumeRecoverAttempts = 0
    this._resumeRecoverExhaustedLogged = false; this._lastResumeRecoverAt = 0
    this._firstTimeUpdateLogged = false
    this._diagSeekAt = 0; this._diagSeekTarget = null; this._diagDur = undefined
    this._diagTickAt = 0; this._diagBufAt = null; this._diagTicks = 0
    this._diagProgAt = 0; this._diagProgTicks = 0
    this._audioCanPlay = false
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._clearPlayRetryTimer()
    this._playRetryAttempts = 0
    this._clearRateLandingTimer()
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._rebuildSeekTarget = null
    if (!book || !book.audio_url) {
      this.setData({
        playState: 'error',
        canRetry: true,
        audioLoading: false,
        anomalyMsg: '这本书暂时没有可播放的音频，请联系馆员',
      })
      return
    }
    if (!childId) {
      // 批 287：原实现拼出 child_id=null 请求音频 → 后端 403 只显示通用错误码
      this.setData({
        playState: 'error',
        canRetry: false,
        audioLoading: false,
        anomalyMsg: '请先选择孩子后再播放',
      })
      return
    }
    this.setData({
      audioLoading: true,
      playState: 'loading',
      anomalyMsg: '',
      canRetry: false,
      playing: this._rebuildPending ? this.data.playing : false,
    })
    const base = book.audio_url.split('?')[0]
    // 音频流必带 child_id（否则 403）；短票 10 分钟；v=2 强制换 URL 防旧文件缓存。
    const ticketQuery = mediaTicket.authQuery({ allowToken: false })
    if (!ticketQuery) {
      this.setData({
        playState: 'error',
        canRetry: true,
        audioLoading: false,
        playing: false,
        anomalyMsg: '播放凭证已失效，请点重试',
      })
      return
    }
    // 批 298b：记录本音频 URL 绑定的短票（onError 健康重置只在换票/票失效后放行）
    this._audioTicketUsed = mediaTicket.get()
    const url = `${base}?child_id=${childId}${ticketQuery ? `&${ticketQuery}` : ''}&v=2`
    if (!IS_IOS) this._diagAudioUrl = url
    const audio = wx.createInnerAudioContext()
    // playbackRate 必须在 src 之前（iOS 装载 source 时读取，之后再写被忽略）。
    audio.playbackRate = this._desiredSpeed || this.data.speed || 1.0
    audio.volume = 1.0
    audio.obeyMuteSwitch = false
    // Android 回调注册/绑定后再设 src；iOS 保持原顺序。
    if (IS_IOS) audio.src = url

    // seek/缓冲恢复会把 playbackRate 打回 1.0；onSeeked/onWaiting 合并为单一回调。
    audio.onCanplay(() => {
      if (this._audio !== audio) return
      this._audioCanPlay = true
      this._diagDurCheck(audio)
      diagLog('canplay', this._diagState(audio, { ad: Number(audio.duration) || 0 }))
      const ad = Number(audio.duration)
      if (ad > 0 && isFinite(ad)) this._actualDuration = ad
      if (!this.data.durationKnown && ad > 0 && isFinite(ad)) this._applyDuration(ad)
      this.setData({ audioLoading: false })
      if (this.data.playState === 'loading') this.setData({ playState: 'idle' })
      this._applySpeed()
      this._applyPendingStart(audio)
      this._applyResume()
      // Android 有未落定播放意图时，canplay 后 120ms 补播。
      if (!IS_IOS && this._wantPlay && !this.data.playing &&
          this.data.playState !== 'ended' && this.data.playState !== 'error') {
        this._playBeforeCanplay = false
        this._preCanplayGuardUntil = 0
        this._schedulePlayRetry(audio, 120)
      }
    })
    audio.onWaiting(() => {
      if (this._audio !== audio) return
      diagLog('waiting', this._diagState(audio))
      // 批 293（P3-01）：合并原两处 onWaiting——缓冲恢复重设倍速 + 用户想听时显示加载中
      this._reapplySpeedSoon()
      // 只有"用户想听"时才算加载中；暂停时的缓冲不打断 UI
      if (this.data.playState === 'playing' || this.data.playState === 'loading') {
        this.setData({ audioLoading: true })
      }
    })
    if (!IS_IOS && typeof audio.onProgress === 'function') {
      audio.onProgress(() => {
        if (this._audio !== audio || (this._diagProgTicks || 0) >= 20) return
        const now = Date.now()
        if (this._diagProgAt && now - this._diagProgAt < 1000) return
        this._diagProgAt = now; this._diagProgTicks = (this._diagProgTicks || 0) + 1
        diagLog('progress', snap(audio))
      })
    }
    audio.onPlay(() => {
      if (this._audio !== audio) return
      this._diagDurCheck(audio)
      diagLog('play', this._diagState(audio))
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = true
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._audioHealthyFrom = Date.now() // 批 297：健康播放计时（≥10s 可重置自动续票额度）
      // 仅在从头重播/尚无起点时重设 sessionStart；普通续播保留旧起点。
      const resumeRecovered = !IS_IOS && this._maybeRecoverResumePosition(audio, 'play')
      this._flushPendingEndReport()
      if (this._sessionStart === null || this.data.playState === 'ended') {
        if (IS_IOS) {
          this._sessionStart = this._rebuildSeekTarget != null
            ? Math.floor(this._rebuildSeekTarget) : Math.floor(audio.currentTime || 0)
        } else {
          this._sessionStart = this._rebuildSeekTarget != null
            ? Math.floor(this._rebuildSeekTarget)
            : Math.floor(resumeRecovered ? this._resumePoint : (audio.currentTime || 0))
        }
      }
      // 起播建立服务端首拍基线（[start,start] 不增覆盖）。
      this._sendBaseline()
      this.setData({
        playing: true, playState: 'playing', audioLoading: false, canRetry: false, anomalyMsg: '',
      })
      // 起播后再强制回位一次：iOS 新 context 先 play 后 seek 更可靠，并由重试定时器兜底
      if (this._rebuildSeekTarget != null) {
        this._applyRebuildPosition(audio)
        this._scheduleRebuildPositionRetry(audio)
      }
      // iOS：倍速必须等真正起播后再设（创建/暂停时写入常被忽略），且要连拍几次
      this._reapplySpeedSoon()
      // Android：暂停态换档后系统会按默认速率起播 → 起播 250ms 后再借一次 seek 落地
      this._scheduleRateLanding(250)
      // 起播后再补一次续播：iOS 的 canplay 常在 play 之后才到，之前那次 seek 会被丢弃
      if (!this._resumeApplied && (IS_IOS || !this._resumePendingConfirm)) this._applyResume()
    })
    audio.onPause(() => {
      if (this._audio !== audio) return
      diagLog('pause-event', this._diagState(audio))
      if (this.data.playState === 'ended') return // 播完终态不被系统补发 pause 覆盖
      if (this.data.playState === 'error') return // 批 318b：错误态（含基线失败兜底暂停）不被覆盖
      if (Date.now() < (this._ignorePauseUntil || 0)) return // 松手复播瞬间的旧 pause 事件
      if (this._autoResume && Date.now() < (this._autoResumeUntil || 0)) return // 重建自动续播待 onPlay：忽略噪声
      // 批 318：canplay 前起播尝试后的系统 pause 噪声不撤销用户播放意图（等待 onCanplay 补播；仅 Android）
      if (!IS_IOS && this._playBeforeCanplay && Date.now() < (this._preCanplayGuardUntil || 0)) return
      // 批 318c：Android 尚未真正起播（play 被吞/等待 onPlay）时的系统 pause 噪声不得撤销意图，继续等重试
      if (!IS_IOS && this._wantPlay && !this.data.playing) return
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._audioHealthyFrom = 0
      this._reportNow(true)
      this.setData({ playing: false, playState: 'paused' })
    })
    audio.onStop(() => {
      if (this._audio !== audio) return
      diagLog('stop-event', this._diagState(audio))
      if (this.data.playState === 'ended') return
      if (this.data.playState === 'error') return // 批 318b：错误态不被系统 stop 覆盖
      if (Date.now() < (this._ignorePauseUntil || 0)) return
      if (this._autoResume && Date.now() < (this._autoResumeUntil || 0)) return
      if (!IS_IOS && this._playBeforeCanplay && Date.now() < (this._preCanplayGuardUntil || 0)) return
      // 批 318c：Android 尚未真正起播时的系统 stop 噪声不得撤销意图
      if (!IS_IOS && this._wantPlay && !this.data.playing) return
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._audioHealthyFrom = 0
      this._reportNow(true)
      this.setData({ playing: false, playState: 'paused' })
    })
    audio.onEnded(() => {
      if (this._audio !== audio) return
      diagLog('ended', this._diagState(audio))
      this._audioHealthyFrom = 0
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._clearRebuildState()
      this._clearUserSeekTarget()
      this._clearRateLandingTimer()
      this._rateLandingTarget = null
      // 结束用实际播放末位（endPosition：真实结束优先/2 秒容差吸附/短音频不虚报），
      // 避免 currentTime 归零丢末段，也避免以登记时长硬兜底把 60s 音频虚报 100%。
      const registered = Number(this.data.duration) || 0
      const actual = Number(audio.duration) || 0
      const total = registered || actual
      // 口径见 utils/playback.js：真实结束优先、2 秒容差吸附、短音频不虚报
      const endPos = endPosition(total, actual, this._rawCurrent)
      const endSec = Math.floor(endPos)
      this._rawCurrent = endPos
      this.setData({
        playing: false,
        playState: 'ended',
        audioLoading: false,
        currentTime: endPos,
        displayTime: fmt(endPos),
        // 进度条按**实际播到哪**画：音频比登记时长短时不再假装 100%
        progressPercent: total > 0 ? Math.min(100, Math.round((endPos / total) * 100)) : 100,
        seekValue: sliderSec(endSec, total),
        seekMax: sliderSec(Math.max(this.data.seekMax || 0, endSec), total),
      })
      if (this._sessionStart !== null && endPos > this._sessionStart && !this._isDemoReadOnly()) {
        // E-20260830-11：上报成功后再刷新 UI，避免 loadProgress 竞态拿到旧值
        // P1-03（2026-12-09 专家审计）：完播走统一上报口（带结束位置）；失败不推进游标、
        // 保留 _pendingEndReport 供顶部「进度未同步 · 点此重试」补报，不再空 catch 吞掉。
        const endReportStart = this._sessionStart // 批 303（MINI-01）：失败时保留本次上报的原始起点
        this._reportNow(true, endPos).then(async (res) => {
          if (!res) {
            this._pendingEndReport = endPos
            this._pendingEndStart = endReportStart
            if (this._unloaded) return
            this.setData({ progressLoadFailed: true })
            // 批 297（A-P2-03）：429 已排自动补报，不再弹"失败请重试"误导家长
            if (!this._reportRetryTimer) {
              wx.showToast({ title: '进度上报失败，点顶部重试', icon: 'none' })
            }
            return
          }
          if (this._unloaded) return
          await this.loadProgress()
          if (this._unloaded) return
            if (!this.data.finished || this._finishPrompted) return
            // 仅 quiz status=available 弹完读引导（passed/failed 不弹）
              try {
                const q = await api.getQuiz(this.data.bookId, this.data.childId)
                if (this._unloaded || q.status !== 'available') return
                this._finishPrompted = true // 会话内防重复轰炸（跨会话 onLoad 重置，可再弹）
                if (this._unloaded) return
                wx.showModal({
                  title: '已读完！',
                  content: `太棒了，读完啦！要不要挑战一下阅读小挑战？还剩 ${q.attempts_left} 次机会`,
                  confirmText: '去挑战',
                  cancelText: '先不',
                  success: (r) => {
                    if (r.confirm && !this._unloaded) {
                    // R1（插修6）：补 child_id/child_name——原 URL 漏参导致
                    // quiz 页 Number(options.child_id)=NaN → 接口 422
                    wx.navigateTo({
                      url:
                        `/pages/reading-pkg/quiz/quiz?book_id=${this.data.bookId}` +
                        `&book_title=${encodeURIComponent(this.data.book.title || '')}` +
                        `&child_id=${this.data.childId}` +
                        `&child_name=${encodeURIComponent(this.data.childName || '')}`,
                    })
                  }
                },
              })
            } catch (e) { /* getQuiz 失败不阻塞阅读体验 */ }
          }).catch(() => {})
      }
    })
    audio.onError((err) => {
      if (this._audio !== audio) return
      diagLog('error', this._diagState(audio, {
        errCode: err && err.errCode != null ? String(err.errCode) : '',
        errMsg: err && err.errMsg ? String(err.errMsg) : '',
      }))
      // 批 295：错误重试承接出错前位置与播放意图（旧代码重建后从 0 重播 + 旧起点吞上报）
      const retryPos = Math.floor(Number(
        (this._rebuildSeekTarget != null ? this._rebuildSeekTarget : this._rawCurrent) ||
        audio.currentTime || 0
      )) || 0
      this._retryResumePos = retryPos
      this._retryResumePlay = !!(this._wantPlay || this.data.playing)
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._clearRebuildState()
      this._clearUserSeekTarget()
      this._clearRateLandingTimer()
      this._rateLandingTarget = null
      // R3（插修 16）：403（无收听权限）与真加载失败区分提示——预检端点
      // 是主防线（book-detail onPlay），此处兜底直链进入场景。
      // 2026-10-29：把微信错误码显示出来，方便定位"能请求 200 但播放器不响"。
      const rawCode = err && err.errCode !== undefined && err.errCode !== null ? String(err.errCode) : ''
      const code = rawCode && rawCode !== '0' ? rawCode : ''
      // 健康播放 ≥10s 且确实换过票才重置自动重建额度。
      const healthyFor = this._audioHealthyFrom ? Date.now() - this._audioHealthyFrom : 0
      this._audioHealthyFrom = 0
      const currentTicket = mediaTicket.get()
      if (
        healthyFor >= HEALTHY_PLAY_RESET_MS &&
        (!currentTicket || currentTicket !== this._audioTicketUsed)
      ) {
        this._audioAutoRetries = 0
      }
      const canAutoRetry = (this._audioAutoRetries || 0) < MAX_AUDIO_AUTO_RETRIES
      this.setData({
        playing: false,
        playState: 'error',
        audioLoading: false,
        canRetry: true,
        anomalyMsg: canAutoRetry
          ? `无法播放${code !== '' ? `（错误码 ${code}）` : ''}，请点重试或返回`
          : `播放失败${code !== '' ? `（错误码 ${code}）` : ''}，请稍后重试或返回`,
      })
      console.error('[audio error]', err)
      // 音频错误强制换新票重建，每页最多自动 1 次。
      if (this._audio === audio && !this._ticketRetrying && canAutoRetry) {
        this._ticketRetrying = true
        this._audioAutoRetries = (this._audioAutoRetries || 0) + 1
        mediaTicket
          .ensure(true)
          .then((t) => {
            if (this._unloaded || !t || this._audio !== audio) return null
            return new Promise((resolve) => setTimeout(resolve, 200)).then(() => {
              if (!this._unloaded && this._audio === audio) this._initAudio()
            })
          })
          .catch(() => {})
          .finally(() => {
            this._ticketRetrying = false
          })
      }
    })
    audio.onTimeUpdate(() => {
      if (this._audio !== audio) return
      const cur = audio.currentTime || 0
      // 重建回位尚未落定：iOS 新 context 可能先在 0 处吐 tick，不许把界面/滑块拉到最左
      if (this._rebuildSeekTarget != null &&
        cur < this._rebuildSeekTarget - this._rebuildTol(this._rebuildSeekTarget)) return
      if (!IS_IOS) {
        if (!this._firstTimeUpdateLogged) {
          this._firstTimeUpdateLogged = true
          diagLog('timeupdate-first', this._diagState(audio, { cur }))
          this._diagDurCheck(audio)
          this._diagTickAt = Date.now(); this._diagBufAt = bufNum(audio)
        } else {
          this._diagTick(audio, cur)
        }
      }
      if (!IS_IOS && this._maybeRecoverResumePosition(audio, 'timeupdate', cur)) return
      this._rawCurrent = cur
      // 拖动中：音频已暂停，位置由手指决定——晚到的 tick 不许把滑块/时间顶回去
      if (this._dragging) return
      // 兜底：系统打断/切后台回来可能静默把倍速打回 1.0 且不再触发 onPlay。
      // 1 秒最多补写一次（写不写得到由系统决定，真正的落地靠 seek/起播路径）。
      if (this._speedDirty && Date.now() >= (this._speedRetryAt || 0)) {
        this._speedRetryAt = Date.now() + 1000
        this._applySpeed()
      }
      // 时长校准兜底：后端没给时长时，用播放器自报时长补（部分基础库 onCanplay 不触发）
      const liveDur = Number(audio.duration)
      if (liveDur > 0 && isFinite(liveDur)) this._actualDuration = liveDur
      if (!this.data.durationKnown && liveDur > 0 && isFinite(liveDur)) this._applyDuration(liveDur)
      const sec = Math.floor(cur)
      // 已听最远点 = 拖动上限，只增不减；登记总时长已知时同时封顶到总时长
      const durCap = this.data.durationKnown && Number(this.data.duration) > 0
        ? Math.floor(Number(this.data.duration))
        : 0
      const heardSec = durCap > 0 ? Math.min(sec, durCap) : sec
      const patch = {
        currentTime: cur,
        displayTime: fmt(cur),
        progressPercent: percent(cur, this.data.duration),
        seekValue: sliderSec(sec, this.data.duration),
      }
      if (heardSec > (this.data.seekMax || 0)) {
        patch.seekMax = heardSec
        patch.seekEnabled = !!this.data.durationKnown && heardSec >= 1
      }
      // F-L12/T34：高频路径（~250ms）多次 setData 合并为一次
      this.setData(patch)
      // F-H5/T26：onTimeUpdate 实际触发频率 ~250ms 而非 1s，原计数法上报量 ~4×；
      // 改墙钟差值判断（HEARTBEAT_SEC 秒真实间隔一次）
      if (!this._lastBeatAt) this._lastBeatAt = Date.now()
      if (Date.now() - this._lastBeatAt >= HEARTBEAT_SEC * 1000) {
        this._lastBeatAt = Date.now()
        this._reportNow()
      }
    })
    audio.onSeeked(() => {
      if (this._audio !== audio) return
      this._diagDurCheck(audio)
      diagLog('seeked', this._diagState(audio, {
        cur: Number(audio.currentTime) || 0,
        sinceSeekMs: this._diagSeekAt ? Date.now() - this._diagSeekAt : null,
        seekTarget: this._diagSeekTarget == null ? null : this._diagSeekTarget,
      }))
      // onSeeked：用户定位/倍速落地/重建回位/续播确认/普通落点统一在此处理。
      const cur = audio.currentTime || 0
      if (this._userSeekTarget != null) {
        if (cur < this._userSeekTarget - 1) {
          this._applySpeed()
          return
        }
        this._clearUserSeekTarget()
        this._rawCurrent = cur
        this._needsRateLanding = false
        this._reapplySpeedSoon()
        if (!this._dragging) {
          this.setData({
            currentTime: cur,
            displayTime: fmt(cur),
            progressPercent: percent(cur, this.data.duration),
            seekValue: sliderSec(cur, this.data.duration),
          })
        }
        return
      }
      // 倍速落地的微 seek 不算用户定位/续播确认；命中后不清 target。
      const landing = this._rateLandingTarget
      if (landing != null && Math.abs(cur - landing) <= 0.5) {
        this._rawCurrent = cur
        this._needsRateLanding = false
        this._applySpeed()
        if (!this._dragging) {
          this.setData({
            currentTime: cur,
            displayTime: fmt(cur),
            progressPercent: percent(cur, this.data.duration),
            seekValue: sliderSec(cur, this.data.duration),
          })
        }
        return
      }
      // iOS 重建回位：只恢复 UI/续播，不重置 _sessionStart/_seekEpoch。
      const rebuildTarget = this._rebuildSeekTarget
      if (rebuildTarget != null) {
        // 只有落在目标容差内或已向前播放才算落位；0 等过早的假 onSeeked 一律忽略（保持界面/游标）
        if (cur >= rebuildTarget - this._rebuildTol(rebuildTarget)) {
          this._rawCurrent = cur
          this._rebuildSeekTarget = null
          this._clearRebuildRetryTimers()
          this._finishRebuildSettle(audio)
          this._applySpeed()
          if (!this._dragging) {
            this.setData({
              currentTime: cur,
              displayTime: fmt(cur),
              progressPercent: percent(cur, this.data.duration),
              seekValue: sliderSec(cur, this.data.duration),
            })
          }
        }
        return
      }
      // 拖动中：晚到的 seek 回调不许改写滑块位置（松手后由 onSeekChange 统一落位）
      if (this._dragging) return
      // Android-only：起播前假 seeked(cur=0) 不得把 UI/会话起点改回 0。
      if (!IS_IOS && !this._userSeeked && !this.data.finished &&
          this._resumePoint > 0 && !this._resumeApplied &&
          cur < this._resumePoint - 2 && this._rebuildSeekTarget == null &&
          this._rateLandingTarget == null) {
        diagLog('seeked-ignored-resume-pending', this._diagState(audio, {
          cur, target: this._resumePoint,
        }))
        this._applySpeed()
        return
      }
      this._rawCurrent = cur
      // 任何普通 seek 落定后系统已应用当前播放速率，视为落地完成
      this._needsRateLanding = false
      // 2026-11-29：seek 后重设倍速并连拍（原第一处 onSeeked 的行为）
      this._reapplySpeedSoon()
      // 只有真的落在 last_position 附近才算续播完成（不能凭调用过 seek 认账）。
      const nearTarget = this._resumeTarget != null && Math.abs(cur - this._resumeTarget) <= 2
      if (!this._resumeApplied && nearTarget) {
        this._resumeApplied = true; this._resumeTarget = null; this._resumePendingConfirm = false
        diagLog('resume-seek-confirmed', this._diagState(audio, { cur, target: this._resumePoint }))
      } else if (this._resumePendingConfirm && !IS_IOS && Math.abs(cur - this._resumePoint) <= 2) {
        this._resumeApplied = true; this._resumeTarget = null; this._resumePendingConfirm = false
        diagLog('resume-seek-confirmed', this._diagState(audio, {
          cur, target: this._resumePoint, recovered: true,
        }))
      }
      this._seekEpoch += 1
      // 普通 seek 落定不改已设上报起点，仅在尚无起点时按 cur 补设。
      if (this._sessionStart === null || this._sessionStart === undefined) {
        this._sessionStart = Math.floor(cur)
      }
      this._lastBeatAt = Date.now()
      // 部分基础库 seek 后把 playbackRate 重置为 1.0（续播/重听都会 seek）
      this._applySpeed()
      this.setData({
        currentTime: cur,
        displayTime: fmt(cur),
        progressPercent: percent(cur, this.data.duration),
        seekValue: sliderSec(cur, this.data.duration),
      })
    })
    this._audio = audio
    // 批 318c：Android 回调全部注册且 this._audio 绑定后再装载 src（playbackRate 已先于 src 写入）。
    if (!IS_IOS) audio.src = url
    diagLog('audio-ready', this._diagState(audio, { srcPath: base }))
    // 批 295：错误重试/换票重建承接出错前的位置与播放意图（否则新 context 从 0 重播 + 旧起点吞上报）
    if (this._retryResumePos != null) {
      const retryPos = Number(this._retryResumePos) || 0
      const retryPlay = !!this._retryResumePlay
      this._retryResumePos = null
      this._retryResumePlay = false
      if (retryPos > 0) {
        this._resumeApplied = true
        this._rebuildSeekTarget = retryPos
      }
      this._pendingPlay = retryPlay
      this._wantPlay = retryPlay
      this._autoResume = retryPlay
      this._autoResumeUntil = retryPlay ? Date.now() + 1500 : 0
      this._rebuildPending = true
      this._scheduleRebuildKick(audio, retryPlay ? 180 : 60)
      return
    }
    if (this._pendingTapPlay) {
      // 详情加载期间用户已点播放：详情回来自动续播（不要求再点一次）
      this._pendingTapPlay = false
      if (!this._resumeApplied) this._applyResume()
      this._wantPlay = true
      this._pendingPlay = true
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._rebuildPending = true
      diagLog('pending-tap-init', this._diagState(audio))
      this._scheduleRebuildKick(audio, 120)
      return
    }
    // 实例建好即补一次续播（iOS canplay 可能晚到，等它会从头出声）。
    this._applyResume()
  },

  /** 内部定位（仅重听）：勾掉自动续播，别让补 seek 把人拖回去。 */
  _userSeek() {
    this._resumeApplied = true
    this._resumeTarget = null
    this._userSeeked = true
    this._resumePoint = 0
    this._resumePendingConfirm = false
    this._resumeRecoverAttempts = 0
    this._resumeRecoverExhaustedLogged = false
    this._lastResumeRecoverAt = 0
    this._rebuildSeekTarget = null
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._clearRebuildSettleTimer()
    this._rateLandingTarget = null
    this._clearRateLandingTimer()
    this._seekEpoch += 1
  },

  onTogglePlay() {
    const audio = this._audio
    this._tapSeq = (this._tapSeq || 0) + 1
    diagLog('tap', this._diagState(audio))
    // 详情失败/音频缺失时：点播放键 = 加载/重试整条链路，并记住播放意图
    if (!audio) {
      this._wantPlay = true
      this._pendingTapPlay = true
      diagLog('tap-no-audio', this._diagState(null))
      if (!this._detailLoading) this.loadDetailAndInit({ retry: true })
      return
    }
    // 批 318c（Android-only）：尚未真正起播（onPlay 未到，data.playing=false）时再点播放键，
    // 不能当成暂停清掉播放意图，应视为重试起播；只有真正播放中（data.playing=true）才暂停。
    const androidPending = !IS_IOS && this._wantPlay && !this.data.playing
    // 批 294：以显式播放意图为准（重建间隙 data.playing 可能滞后于用户操作）
    if (this._wantPlay && !androidPending) {
      diagLog('tap-pause', this._diagState(audio))
      this._wantPlay = false
      this._pendingPlay = false // 重建尚未落位时点暂停：取消自动续播
      this._autoResume = false
      this._autoResumeUntil = 0
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      audio.pause()
      // 新 context 未真正起播时可能没有 onPause：显式落 UI，避免停在 ⏸/loading
      const patch = { playing: false, audioLoading: false }
      if (this.data.playState !== 'ended') patch.playState = 'paused'
      this.setData(patch)
      return
    }
    if (androidPending) diagLog('tap-pending-retry', this._diagState(audio))
    this._playRetryAttempts = 0
    // 批 318d（Android-only）：首次进页进度接口尚未返回时先不 play，等续播点落定后再起播，
    // 避免首击变快后抢在进度返回前从头播放（iOS 不等待，保持原行为）。
    if (this._shouldWaitProgressBeforePlay()) {
      this._wantPlay = true
      this._deferPlayForProgress()
      return
    }
    // 播完再点=从头重听；seek(0) 前必须先用旧起点补报 `_pendingEndReport`。
    if (this.data.playState === 'ended') {
      this._flushPendingEndReport()
      this._userSeek()
      this._markUserSeek(0)
      this._markSeek(0)
      audio.seek(0)
      this._sessionStart = 0
      this._lastBeatAt = Date.now()
      this.setData({
        currentTime: 0, displayTime: '0:00', progressPercent: 0, seekValue: 0, playState: 'paused',
      })
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = true
      this._userStartedPlay = true
      if (this._rebuildPending) {
        this._pendingPlay = true // 等重建落位后统一续播
        this._scheduleRebuildKick(audio, 120)
        return
      }
      if (this._rebuildSeekTarget != null) this._applyRebuildPosition(audio)
      // 批 297（A-P2-02）：起播基线提前到 audio.play() 之前；批 298 P1-2：等待基线成功再起播
      this._playWhenBaselineReady(audio, 0)
      return
    }
    if (!this._resumeApplied && !this._rebuildPending) {
      // 起播前最后一道续播闸：用户手速快于 canplay/进度回调时，先 seek 再 play
      this._applyResume()
    }
    this._userStartedPlay = true
    this._wantPlay = true
    if (this._rebuildPending) {
      this._pendingPlay = true // 重建落位后自动续播；不依赖 canplay 一定回调
      this._scheduleRebuildKick(audio, 120)
      return
    }
    if (this._rebuildSeekTarget != null) {
      // 暂停态重建未落位/已 settle：播放前先回到目标位置（不从头出声）
      this._applyRebuildPosition(audio)
      this._scheduleRebuildPositionRetry(audio)
    }
    const baselineStart = this._sessionStart != null
      ? this._sessionStart
      : (this._rebuildSeekTarget != null
        ? Math.floor(this._rebuildSeekTarget)
        : (this._resumeTarget != null ? Math.floor(this._resumeTarget) : Math.floor(audio.currentTime || 0)))
    this._playWhenBaselineReady(audio, baselineStart)
  },

  onRetry() {
    // 批 292（P0-01）：用户主动重试重置自动重试预算（仍受每轮最多 1 次自动重建约束）
    const audio = this._audio
    if (audio) {
      // 批 298 P2-5：onError 已捕获出错前位置/播放意图后会把 UI 清成暂停；
      // 有捕获值时原样保留，不能被“清零后的 _wantPlay/playing”覆盖成 false。
      if (this._retryResumePos == null) {
        const pos = Math.floor(Number(this._rawCurrent || audio.currentTime || 0)) || 0
        this._retryResumePos = pos
        this._retryResumePlay = !!this._wantPlay || !!this.data.playing
      }
      audio.pause()
    }
    this._audioAutoRetries = 0
    this._ticketRetrying = false
    // 批 299 P1-2：音频重试只重建播放器，不得清掉尚未补报的 429 失败笔队列
    this._clearRebuildState()
    this.setData({ anomalyMsg: '', canRetry: false, playState: 'idle', audioLoading: true, playing: false })
    this.loadDetailAndInit({ retry: true })
  },

  /** 封面背景加载失败：撤掉背景层，回到纯色（外观降级，不影响播放） */
  onBgError() {
    this.setData({ bgFailed: true })
  },

  onSpeedTap(e) {
    const rate = Number(e.currentTarget.dataset.rate)
    if (!rate) return
    // 已选中同一档：显示 1.5x 但系统实际被打回 1.0x 时，再点一下必须能救回来
    // （否则家长只会觉得"按钮时好时坏"）
    if (rate === this.data.speed) {
      if (!this._audio) return
      if (IS_IOS) {
        // iOS 写 playbackRate 被静默忽略：同档重按也必须重建播放器才能救回原速
        this._rebuildAudio(rate)
        return
      }
      this._needsRateLanding = true
      this._applySpeed()
      this._landRateBySeek()
      if (this.data.playing) this._scheduleRateLanding(400, true)
      return
    }
    // iOS：播放中/暂停中写 playbackRate 都会被忽略（读回值却正确）→ 必须重建播放器。
    // 重建前由 _rebuildAudio 统一发一次 sync 上报（避免外层重复调用被 _reporting 吞掉）。
    if (IS_IOS) {
      this.setData({ speed: rate })
      if (this._audio) {
        this._rebuildAudio(rate)
        return
      }
      this._setDesiredSpeed(rate) // 音频未建好：先记目标，创建时先于 src 写入
      return
    }
    this._reportNow(true) // 切倍速时立即上报（R-151 上报时机 5；不被在途心跳吞）
    this.setData({ speed: rate })
    this._setDesiredSpeed(rate) // 内部已写速率；播放中立即微 seek 落地
    if (!this._audio) return
    if (this.data.playing) {
      this._reapplySpeedSoon()
      // 立即落地已由 _setDesiredSpeed 发出；400ms 仅作尚未确认时的兜底
      this._scheduleRateLanding(400, true)
    }
  },

  // ---------- 回拖进度条（仅可回拖，上限=已听最远点；拖动中暂停，松手定位并按需续播） ----------
  onSeekCancel() {
    if (this._dragging) this._cancelDrag()
  },

  onSeekChanging(e) {
    const audio = this._audio
    const raw = Number(e.detail && e.detail.value)
    if (!audio || !isFinite(raw)) return
    // 批 295：滑块 max = 总时长；可拖上限仍是已听最远点 ∩ 总时长（未听区不可达）
    const limit = this._seekLimit()
    const v = Math.max(0, Math.min(raw, limit))
    if (!this._dragging) {
      this._dragging = true
      this._dragPausedPlay = !!(this._wantPlay || this.data.playing)
      // 拖动期间不做倍速落地/重建回位 seek（会移动播放头，和手指抢位置）
      this._clearRateLandingTimer()
      this._clearRebuildSettleTimer()
      this._clearRebuildKickTimer()
      this._clearRebuildRetryTimers()
      this._clearUserSeekTarget()
      this._rateLandingTarget = null
      this._rebuildSeekTarget = null
      this._pendingPlay = false
      this._autoResume = false
      this._autoResumeUntil = 0
      this._rebuildPending = false
      // 先把"上一次心跳 → 拖动瞬间"的真实收听落账；拖动过程本身不上报
      // （倒退上报会被服务端忽略，见 ReadingService.report_progress 的 end<=start 早退）
      this._reportNow(true)
      this._wantPlay = false
      if (this._dragPausedPlay) audio.pause()
      this.setData({ dragging: true })
    }
    const dur = Number(this.data.duration) > 0 ? Number(this.data.duration) : Math.max(limit, 1)
    this.setData({
      dragHint: fmt(v),
      dragHintPercent: Math.min(100, Math.round((v * 1000) / dur) / 10),
      displayTime: fmt(v),
      seekValue: sliderSec(v, this.data.duration),
    })
  },

  onSeekChange(e) {
    const audio = this._audio
    const wasDragging = this._dragging
    const wasPlaying = !!(this._wantPlay || this.data.playing)
    const limit = this._seekLimit()
    let target = Number(e.detail && e.detail.value)
    if (!isFinite(target)) target = 0
    target = Math.max(0, Math.min(target, limit))
    target = Math.floor(target)
    const shouldPlay = wasDragging ? !!this._dragPausedPlay : wasPlaying
    this._dragging = false
    this._dragPausedPlay = false
    this._pendingPlay = false
    this._autoResume = false
    this._autoResumeUntil = 0
    this._rebuildPending = false
    if (!audio) {
      this.setData({ dragging: false, dragHint: '' })
      return
    }
    if (!wasDragging) {
      // 点击轨道只触发 bindchange：补做“先落账再定位”，且不误清播放意图
      this._clearRateLandingTimer()
      this._rateLandingTarget = null
      this._reportNow(true)
    }
    // 用户主动定位：关掉"续播点补 seek"，别让 onCanplay/onPlay 把人拖回历史续播点
    this._flushPendingEndReport()
    this._userSeek()
    this._markUserSeek(target)
    this._rawCurrent = target
    // 定位后上报起点不越过已听锚点（向后拖设目标，向前保留原起点）。
    this._sessionStart = this._sessionStart == null
      ? target
      : Math.min(Number(this._sessionStart) || 0, target)
    this._lastBeatAt = Date.now()
    this._markSeek(target)
    audio.seek(target)
    this._wantPlay = shouldPlay
    if (shouldPlay) {
      this._ignorePauseUntil = Date.now() + 200
      if (!IS_IOS) this._scheduleRateLanding(250)
      this._playWhenBaselineReady(audio, this._sessionStart)
    }
    this.setData({
      dragging: false,
      dragHint: '',
      dragHintPercent: 0,
      seekValue: sliderSec(target, this.data.duration),
      currentTime: target,
      displayTime: fmt(target),
      progressPercent: percent(target, this.data.duration),
      // 播完后拖回中间位置：下一次点播放键应从拖到的位置继续（不是从头）
      playState: this.data.playState === 'ended' ? 'paused' : this.data.playState,
    })
  },

  /** 批 299 P1-1：演示只读态豁免——既不要求服务端进度基线，也不写/补报个人进度。
   *  `demo_mode` 是登录成功时写入的本地标记（严格 true，避免普通 storage 值误判）；
   *  同时兼容 `demo_scope` 403 运行态兜底。 */
  _isDemoReadOnly() {
    if (this.data.demoScopeBlocked) return true
    try {
      return wx.getStorageSync('demo_mode') === true
    } catch (e) {
      return false
    }
  },

  /** 起播基线 [start,start]：Promise<boolean>，单飞，成功/失败可重试；演示只读返回 true。 */
  _sendBaseline(startOverride) {
    if (this._unloaded) return Promise.resolve(false)
    if (this._isDemoReadOnly()) return Promise.resolve(true)
    if (this._baselineInFlight) return this._baselineInFlight
    if (this._baselineSent) return Promise.resolve(true)
    const { childId, bookId } = this.data
    let start = startOverride != null ? startOverride : this._sessionStart
    if (start === null || start === undefined) return Promise.resolve(false)
    start = Math.floor(Number(start))
    if (!childId || !bookId || !Number.isFinite(start)) return Promise.resolve(false)
    const startSec = Math.max(0, start)
    this._baselineRequested = true
    this._baselineSent = true
    diagLog('baseline-send', this._diagState(null, { startSec }))
    let p
    try {
      p = Promise.resolve(api.reportProgress(
        childId, bookId, startSec, startSec, { showError: false }
      )).then(() => true).catch(() => {
        this._baselineSent = false // 失败允许下次起播/上报重试
        diagLog('baseline-fail', this._diagState(null, { startSec }))
        return false
      }).then((ok) => {
        if (this._baselineInFlight === p) this._baselineInFlight = null
        return ok
      })
    } catch (e) {
      this._baselineSent = false
      diagLog('baseline-throw', this._diagState(null, {
        startSec, msg: (e && e.message) || String(e),
      }))
      return Promise.resolve(false)
    }
    this._baselineInFlight = p
    return p
  },

  /** 起播闸：iOS 基线成功后 play；Android 并发发基线并同栈起播，失败暂停报错。 */
  _playWhenBaselineReady(audio, startOverride) {
    if (this._unloaded || this._audio !== audio) return
    if (!this._wantPlay) return
    diagLog('gate', this._diagState(audio, { startOverride }))
    if (this._shouldWaitProgressBeforePlay()) {
      this._deferPlayForProgress()
      return
    }
    // 批 299 P1-1：演示只读态无需进度基线，直接起播（不落入基线失败错误态）
    if (this._isDemoReadOnly()) {
      this._startAudioPlay(audio)
      return
    }
    if (this._baselineSent && !this._baselineInFlight) {
      this._startAudioPlay(audio)
      return
    }
    const baselinePromise = this._sendBaseline(startOverride)
    if (!IS_IOS) this._startAudioPlay(audio)
    Promise.resolve(baselinePromise).then((ok) => {
      if (this._unloaded || this._audio !== audio) return
      diagLog('baseline-result', this._diagState(audio, { ok: !!ok }))
      if (!ok) {
        this._wantPlay = false
        this._pendingPlay = false
        this._autoResume = false
        this._autoResumeUntil = 0
        this._playBeforeCanplay = false
        this._preCanplayGuardUntil = 0
        this._clearPlayRetryTimer()
        this._playRetryAttempts = 0
        if (this._retryResumePos == null) {
          this._retryResumePos = Math.floor(Number(this._rawCurrent || audio.currentTime || 0)) || 0
          this._retryResumePlay = true
        }
        this.setData({
          playing: false,
          playState: 'error',
          canRetry: true,
          audioLoading: false,
          anomalyMsg: '进度初始化失败，请重试或返回',
        })
        if (!IS_IOS) {
          try { audio.pause() } catch (e) { /* 基线失败兜底暂停 */ }
        }
        return
      }
      if (IS_IOS) {
        if (!this._wantPlay) return
        this._startAudioPlay(audio)
      }
    })
  },

  _clearReportRetry() {
    if (this._reportRetryTimer) {
      clearTimeout(this._reportRetryTimer)
      this._reportRetryTimer = null
    }
    this._reportRetryQueue = []
    this._reportRetryBeat = null
    this._reportRetryDueAt = 0
    this._reportRetryFlushAttempts = 0
  },

  /** 批 298 P1-1：队列首笔写入兼容字段（既有单笔断言/诊断读取 `_reportRetryBeat`）。 */
  _syncReportRetryBeat() {
    this._reportRetryBeat = this._reportRetryQueue[0] || null
  },

  /** 批 298 P1-1：成功笔覆盖到的失败笔从队列移除；队列清空时撤掉定时器。 */
  _pruneReportRetryQueue(sessionStart, position) {
    if (!this._reportRetryQueue || !this._reportRetryQueue.length) return
    const rest = this._reportRetryQueue.filter(
      (b) => !(sessionStart <= b.sessionStart && position >= b.position)
    )
    if (rest.length === this._reportRetryQueue.length) return
    this._reportRetryQueue = rest
    if (!rest.length) {
      if (this._reportRetryTimer) {
        clearTimeout(this._reportRetryTimer)
        this._reportRetryTimer = null
      }
      this._reportRetryDueAt = 0
      this._reportRetryFlushAttempts = 0
    }
    this._syncReportRetryBeat()
  },

  /** 批 297（A-P2-03）：429 自动补报延迟（优先服务端 Retry-After，钳 1–30 秒）。 */
  _reportRetryDelay(err) {
    const sec = Number(err && err.retryAfter)
    const wait = Number.isFinite(sec) && sec >= 0 ? sec : 5
    return Math.min(30000, Math.max(1000, Math.round(wait * 1000)))
  },

  /** 批 298 P1-1：多笔失败笔入队（不覆盖先前失败区间），单定时器按最晚 due 重放。 */
  _scheduleReportRetry(err, beat) {
    if (this._unloaded || this._isDemoReadOnly()) return
    if (!beat) return
    const b = {
      sessionStart: Number(beat.sessionStart) || 0,
      position: Number(beat.position) || 0,
      epoch: beat.epoch != null ? beat.epoch : this._seekEpoch,
    }
    if (!this._reportRetryQueue) this._reportRetryQueue = []
    if (!this._reportRetryQueue.some(
      (x) => x.sessionStart === b.sessionStart &&
        x.position === b.position && x.epoch === b.epoch
    )) {
      this._reportRetryQueue.push(b)
    }
    this._syncReportRetryBeat()
    const delay = this._reportRetryDelay(err)
    const due = Date.now() + delay
    if (!this._reportRetryTimer || due > (this._reportRetryDueAt || 0)) {
      if (this._reportRetryTimer) clearTimeout(this._reportRetryTimer)
      this._reportRetryDueAt = due
      this._reportRetryTimer = setTimeout(() => {
        this._reportRetryTimer = null
        this._reportRetryDueAt = 0
        this._flushReportRetryQueue()
      }, Math.max(0, due - Date.now()))
    }
  },

  /** 批 299 P1-3：失败笔与尚未重放的剩余笔按原身份去重放回队尾（不丢当前失败笔）。 */
  _restoreReportRetryBatch(failedBeat, rest) {
    if (!this._reportRetryQueue) this._reportRetryQueue = []
    const push = (b) => {
      if (!b) return
      // 无有效区间的脏笔不反复重放
      if (!(Number(b.position) > Number(b.sessionStart))) return
      if (!this._reportRetryQueue.some(
        (x) => x.sessionStart === b.sessionStart &&
          x.position === b.position && x.epoch === b.epoch
      )) {
        this._reportRetryQueue.push(b)
      }
    }
    push(failedBeat)
    for (const b of rest || []) push(b)
    this._syncReportRetryBeat()
  },

  /** 批 298 P1-1：顺序重放失败笔队列；批 299 P1-3：任意失败都保留当前笔与剩余笔并继续有界退避。 */
  async _flushReportRetryQueue() {
    if (this._unloaded || this._isDemoReadOnly()) return
    if (this._reportRetryTimer) {
      clearTimeout(this._reportRetryTimer)
      this._reportRetryTimer = null
    }
    this._reportRetryDueAt = 0
    const batch = (this._reportRetryQueue || []).slice()
    this._reportRetryQueue = []
    this._reportRetryBeat = null
    for (let i = 0; i < batch.length; i++) {
      if (this._unloaded || this._isDemoReadOnly()) return
      const beat = batch[i]
      const res = this._pendingEndReport != null && beat.position >= this._pendingEndReport
        ? await this._flushPendingEndReport(beat)
        : await this._reportNow(true, null, true, beat)
      if (!res) {
        if (this._unloaded || this._isDemoReadOnly()) return
        this._restoreReportRetryBatch(beat, batch.slice(i + 1))
        if (!this._reportRetryQueue || !this._reportRetryQueue.length) return
        // 429/基线失败在 _reportNow 内已排好定时器；普通超时/5xx/无音频按下一次退避排期
        if (!this._reportRetryTimer) {
          const attempts = (this._reportRetryFlushAttempts || 0) + 1
          this._reportRetryFlushAttempts = attempts
          const delaySec = Math.min(30, Math.pow(2, Math.min(attempts, 5)))
          this._scheduleReportRetry({ retryAfter: delaySec }, this._reportRetryQueue[0])
        }
        return
      }
    }
    this._reportRetryFlushAttempts = 0
  },

  async _reportNow(
    sync = false, endPosOverride = null, advanceStart = true, pinnedBeat = null, startOverride = null
  ) {
    const pinned =
      pinnedBeat && pinnedBeat.sessionStart != null && pinnedBeat.position != null
        ? pinnedBeat
        : null
    const audio = this._audio
    if (!audio) return null
    const { childId } = this.data
    if (this._isDemoReadOnly()) return null // 演示态个人进度只读：心跳不上报也不反复报错
    const baseStart = pinned
      ? Math.max(0, Math.floor(Number(pinned.sessionStart) || 0))
      : (startOverride != null
        ? Math.max(0, Math.floor(Number(startOverride) || 0))
        : this._sessionStart)
    if (!childId || baseStart === null || baseStart === undefined) return null
    // 完播可传入结束位置；普通心跳/暂停读播放器当前位置。
    let position = pinned
      ? Math.max(0, Math.floor(Number(pinned.position) || 0))
      : (endPosOverride != null
        ? Math.floor(endPosOverride)
        : Math.floor(audio.currentTime || 0))
    // 登记总时长已知时上报位置封顶到总时长（实际文件比登记长时不重复触发后端 422）
    const dur = Number(this.data.duration) || 0
    if (this.data.durationKnown && dur > 0) position = Math.min(position, Math.floor(dur))
    const sessionStart = baseStart
    if (position <= sessionStart) return null
    // 批 298 P1-2：基线尚未确认时不得抢跑正式上报（否则新进度行首笔会被 422 拒绝）
    if (this._baselineInFlight || (this._baselineRequested && !this._baselineSent)) {
      const baselineStart = this._sessionStart != null ? this._sessionStart : sessionStart
      const ok = await this._sendBaseline(baselineStart)
      if (this._unloaded) return null
      if (!ok) {
        const beatEpoch = pinned && pinned.epoch != null ? pinned.epoch : this._seekEpoch
        this._scheduleReportRetry({ retryAfter: 2 }, { sessionStart, position, epoch: beatEpoch })
        return null
      }
    }
    // 同刻普通心跳只允许一拍在途；sync 并发用计数。
    const inFlight = this._reportInFlight || 0
    if ((inFlight > 0 || this._reporting) && !sync) return null
    this._reportInFlight = inFlight + 1
    this._reporting = true
    let settled = false
    const settle = () => {
      if (settled) return
      settled = true
      this._reportInFlight = Math.max(0, (this._reportInFlight || 0) - 1)
      this._reporting = this._reportInFlight > 0
    }
    const seq = ++this._reportSeq
    // R11-d/M2：会话起点只有**上报成功**后才推进（原先 await 前就推进——
    // 网络失败/5xx 时这一段永久不计，离线收听整段作废）。失败时保留旧起点，
    // 下一次心跳会把"失败区间 + 新播放区间"一起上报。
    this._lastBeatAt = Date.now()
    // 在途期间用户 seek 过：服务端已收下旧区间，但起点必须留在 seek 后的位置，
    // 否则旧位置会覆盖 onSeeked 刚设好的起点 → 跳过的区间被算成已覆盖（防刷口径）。
    const epoch = this._seekEpoch
    const done = (res) => {
      settle()
      if (pinned) {
        // 批 298b：重放失败笔时仅在"未 seek 且起点未被其他成功笔推进"时才推进当前起点；
        // 回拖后（sessionStart 变小）或并发成功已推进时不得把当前起点跳到旧位置。
        const pinnedEpoch = pinned.epoch != null ? pinned.epoch : epoch
        if (
          advanceStart &&
          pinnedEpoch === this._seekEpoch &&
          Number(this._sessionStart) === Number(sessionStart)
        ) {
          const curStart = Number(this._sessionStart)
          if (position > curStart) this._sessionStart = position
        }
      } else if (epoch === this._seekEpoch && advanceStart) {
        // 起点只前进不回退（并发 sync/心跳响应乱序时旧响应不得把起点拉回去）
        const curStart = Number(this._sessionStart)
        if (!isFinite(curStart) || position > curStart) this._sessionStart = position
      }
      if (!res || this._unloaded) return
      // 批 298：成功笔覆盖到的失败笔才从重试队列移除（其余保留继续重放）
      this._pruneReportRetryQueue(sessionStart, position)
      if (seq < this._reportAppliedSeq) return // 迟到的旧响应不得覆盖新状态
      this._reportAppliedSeq = seq
      // 批 298：并发成功若已覆盖完播末段，清掉 pending 与失败提示，避免悬挂
      if (
        this._pendingEndReport != null &&
        sessionStart <= this._pendingEndReport &&
        position >= this._pendingEndReport
      ) {
        this._pendingEndReport = null
        this._pendingEndStart = null
        this.setData({ progressLoadFailed: false })
      }
      this.setData({
        coveragePercent: Math.min(100, Number(res.coverage_percent) || 0),
        finished: !!this.data.finished || !!res.finished,
      })
      if (res.just_finished) {
        this.setData({
          showCompletion: true,
          completion: {
            streak: (res.checkin && res.checkin.streak) || 1,
            checkedIn: !!(res.checkin && res.checkin.checked_in) || !!(res.checkin && res.checkin.already_checked),
            minutes: res.reading_minutes || Math.floor((this.data.duration || 0) / 60),
          },
        })
        try { wx.vibrateShort({ type: 'medium' }) } catch (e) { /* 震动失败不影响上报结果 */ }
      }
    }
    const fail = (err) => {
      settle()
      if (this._unloaded) return
      // 批 296（A-P2-05）：若进度接口未先识别 demo_scope、仅心跳 403 返回，仍要停掉后续静默请求
      if (err && (err.demoScope || err.errorCode === 'demo_scope')) {
        this.setData({ demoScopeBlocked: true, progressLoadFailed: false })
        return
      }
      // 批 297（A-P2-03）：写限流 429 不是业务失败——保留旧起点、按 Retry-After 自动补报
      if (err && err.statusCode === 429) {
        // 批 298：重试定时器绑定这一笔失败上报（start/position/epoch），避免被并发成功误清；
        // 批 298b：重放仍保持原失败笔身份（含回拖/并发推进后）
        const beatEpoch = pinned && pinned.epoch != null ? pinned.epoch : epoch
        this._scheduleReportRetry(err, { sessionStart, position, epoch: beatEpoch })
        return
      }
      const msg = (err && err.message) || ''
      if (msg.indexOf('异常') !== -1) {
        this.setData({ anomalyMsg: msg })
        if (this._anomalyTimer) clearTimeout(this._anomalyTimer)
        this._anomalyTimer = setTimeout(() => {
          this._anomalyTimer = null
          if (!this._unloaded) this.setData({ anomalyMsg: '' })
        }, 4000)
      }
    }
    try {
      const res = await api.reportProgress(
        childId, this.data.bookId, position, sessionStart, { showError: false })
      done(res)
      return res
    } catch (e) {
      fail(e)
      return null
    }
  },

  onCloseCompletion() {
    this.setData({ showCompletion: false })
  },

  // ---------- 查词（WM8：上半屏播放不受影响） ----------
  onDictInput(e) {
    this.setData({ dictWord: e.detail.value })
  },

  async onDictSearch() {
    const w = (this.data.dictWord || '').trim()
    if (!w) {
      wx.showToast({ title: '先输入要查的单词', icon: 'none' })
      return
    }
    // 批 287：连续查词请求序号——旧词响应后到不得覆盖新词释义
    const seq = (this._dictSeq = (this._dictSeq || 0) + 1)
    const childId = this.data.childId
    const bookId = this.data.bookId
    this.setData({ dictLoading: true, showDict: true, dictResult: null, dictError: '' })
    try {
      const r = await api.lookupWord(w, childId, bookId)
      if (seq !== this._dictSeq || this._unloaded) return
      this.setData({
        dictResult: r,
        dictError: '',
        dictLoading: false,
        showDict: true,
      })
    } catch (e) {
      if (seq !== this._dictSeq || this._unloaded) return
      this.setData({
        dictResult: null,
        dictError: (e && e.message) || '查询失败',
        dictLoading: false,
        showDict: true,
      })
    }
  },

  onToggleDict() {
    this.setData({ showDict: !this.data.showDict })
  },
})
