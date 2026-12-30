const api = require('../../../utils/api')
const media = require('../../../utils/media')
const mediaTicket = require('../../../utils/media-ticket')
const { loadConfigs, getConfigs } = require('../../../utils/configs')
const session = require('../../../utils/session')
const guest = require('../../../utils/guest')
const { endPosition } = require('../../../utils/playback')
const playTrace = require('../../../utils/play-trace')
const HEARTBEAT_SEC = 10
const MAX_AUDIO_AUTO_RETRIES = 1
const HEALTHY_PLAY_RESET_MS = 10000
const SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0]
const BUILD_TAG = '0.1.52'
const ANDROID_PLAY_RETRY_DELAYS = [250, 700, 1400]
const ANDROID_PLAY_STALL_MS = 3000
const MAX_RESUME_RECOVER_ATTEMPTS = 2
const IOS_RESUME_VERIFY_MS = 2500
const IOS_CANPLAY_WAIT_MS = 8000
const IOS_RESUME_TOL = 2
const IOS_RESUME_SEEK_DELAYS = [150, 450, 900, 1500, 2400]
const IOS_RESUME_TIMEOUT_MS = 5000
const SEEK_LANDING_TOL = 2
const SEEK_LANDING_SEEK_DELAYS = [150, 450, 900, 1500, 2400]
const SEEK_LANDING_TIMEOUT_MS = 5000
const GATE_TIMEOUT_MS = 5000
const GATE_HINT_LOADING = '正在准备音频与收听进度…'
const GATE_HINT_SLOW = '准备较慢，可点播放试试'
function detectIOS() {
  try {
    const info = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
    return String((info && info.platform) || '').toLowerCase() === 'ios'
  } catch (e) {
    return false
  }
}
const IS_IOS = detectIOS()
const DIAG_RING_MAX = 200
const DIAG_TEXT_MAX = 150000
let diagLogger = null
const diagRing = []
function diagLog(tag, payload, trace) {
  try {
    const data = Object.assign({ ts: Date.now() }, payload || {})
    const line = `${new Date(data.ts).toISOString()} ${tag} ${JSON.stringify(data)}`
    diagRing.push(line)
    if (diagRing.length > DIAG_RING_MAX) diagRing.shift()
    console.info('[reader-diag]', tag, data)
    if (trace) trace.log(tag, data)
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
  try {
    return {
      cur: r2(a.currentTime), dur: r2(a.duration), buffered: bufNum(a),
      paused: typeof a.paused === 'boolean' ? a.paused : null,
      rate: r2(a.playbackRate),
    }
  } catch (e) { return {} }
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
  if (d <= 0) return 0
  const s = Math.max(0, Math.floor(Number(sec) || 0))
  return Math.min(s, Math.floor(d))
}
Page({
  data: {
    cfg: getConfigs(),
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
    playState: 'idle',
    currentTime: 0,
    duration: 0,
    durationKnown: false,
    displayTime: '0:00',
    displayDuration: '--:--',
    progressPercent: 0,
    speed: 1.0,
    speeds: SPEEDS,
    bgCover: '',
    bgFailed: false,
    coveragePercent: 0,
    finished: false,
    progressLoadFailed: false,
    demoScopeBlocked: false,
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
    gateState: IS_IOS ? 'ready' : 'loading',
    gateHint: IS_IOS ? '' : GATE_HINT_LOADING,
    playEnabled: IS_IOS,
  },
  _diagLog(tag, payload) {
    diagLog(tag, payload, this._trace || null)
  },
  async onLoad(options) {
    if (guest.isGuest()) {
      const bookId = options.book_id || ''
      const title = options.book_title ? `&book_title=${encodeURIComponent(options.book_title)}` : ''
      wx.redirectTo({
        url: `/pages/member-pkg/purchase/purchase?from=guest_audio${bookId ? `&book_id=${bookId}` : ''}${title}`,
      })
      return
    }
    this._unloaded = false
    let book = {}
    try { book = JSON.parse(decodeURIComponent(options.book || '{}')) } catch (e) { /* ignore */ }
    if (!book.id && options.book_id) book.id = Number(options.book_id)
    if (!book.id && book.book_id) book.id = Number(book.book_id)
    if (!book.title && options.book_title) book.title = decodeURIComponent(options.book_title)
    if (!book.audio_duration && options.audio_duration) {
      book.audio_duration = Number(options.audio_duration) || 0
    }
    book = media.formatBook(book)
    diagRing.length = 0
    this.setData({
      book,
      bookId: book.id || null,
      childId: session.resolveChildId(options),
      childName: options.child_name ? decodeURIComponent(options.child_name) : '',
      showDiag: showDiagEntry(),
      audioLoading: IS_IOS,
      playState: IS_IOS ? 'loading' : 'idle',
    })
    this._trace = playTrace.createTrace({ bookId: this.data.bookId, childId: this.data.childId })
    this._applyDuration(book.audio_duration)
    this._sessionStart = null
    this._pendingEndReport = null
    this._pendingEndStart = null
    this._pendingEndFlush = null
    this._pendingEndFlushKey = null
    this._lastBeatAt = 0
    this._finishPrompted = false
    this._audio = null
    this._audioAutoRetries = 0
    this._audioHealthyFrom = 0
    this._audioTicketUsed = ''
    this._ticketRetrying = false
    this._ticketEnsurePending = false
    this._pendingTicketRebuildRate = null
    this._reportRetryTimer = null
    this._reportRetryQueue = []
    this._reportRetryBeat = null
    this._reportRetryDueAt = 0
    this._reportRetryFlushAttempts = 0
    this._resumeApplied = false
    this._resumeAttempts = 0
    this._resumeTarget = null
    this._resumePoint = 0
    this._userSeeked = false; this._resumePendingConfirm = false
    this._resumeRecoverAttempts = 0; this._resumeRecoverExhaustedLogged = false; this._resumeGaveUpTarget = null
    this._lastResumeRecoverAt = 0; this._firstTimeUpdateLogged = false
    this._resumeViaStartTime = false; this._startTimeGraceUntil = 0; this._audioPendingUrl = ''; this._lastResumeSeekAt = 0
    this._iosStartAt = 0; this._iosStartVerified = false; this._iosWaitingProgressForInit = false; this._iosRetryAutoPlay = false
    this._iosWaitCanplay = false
    this._iosWaitCanplayTimer = null
    this._iosResumeWaiting = false
    this._iosResumeMuted = false
    this._iosResumeSeekTimers = []
    this._iosResumeDeadlineTimer = null
    this._iosResumeTries = 0
    this._diagSeekAt = 0; this._diagSeekTarget = null; this._diagDur = undefined
    this._diagTickAt = 0; this._diagBufAt = null; this._diagTicks = 0
    this._diagProgAt = 0; this._diagProgTicks = 0
    this._diagRangeProbed = false; this._diagAudioUrl = ''; this._expRunning = false
    this._progressSettled = false; this._progressDeferredPlay = false
    this._progressStaleRetryDone = false
    this._actualDuration = 0
    this._reporting = false
    this._reportInFlight = 0
    this._seekEpoch = 0
    this._rawCurrent = 0
    this._baselineSent = false
    this._baselineRequested = false
    this._baselineInFlight = null
    this._pendingPlay = false
    this._autoResume = false
    this._autoResumeUntil = 0
    this._wantPlay = false
    this._audioCanPlay = false
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._playRetryTimer = null
    this._playRetryAttempts = 0
    this._tapSeq = 0
    this._pendingStartAt = 0
    this._playStallTimer = null
    this._playStallPos = 0
    this._playStallRecovered = false
    this._playStallRebuilt = false
    this._rebuildPending = false
    this._rebuildSeekTarget = null
    this._rebuildSettleTimer = null
    this._rebuildKickTimer = null
    this._rebuildRetryTimers = []
    this._userSeekTarget = null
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
    this._desiredSpeed = 1.0
    this._speedDirty = false
    this._speedRetryAt = 0
    this._speedTimers = []
    this._needsRateLanding = false
    this._rateLandingTarget = null
    this._rateLandingTimer = null
    this._dragging = false
    this._dragPausedPlay = false
    this._dragMuted = false
    this._dragKeptPlaying = false
    this._seekLanding = null
    this._seekLandingMuted = false
    this._seekLandingRetryTarget = null
    this._playInvokeSeq = 0
    this._gateReadyAt = 0
    this._gateDeadline = 0
    this._gateTimer = null
    this._gateReleased = IS_IOS
    this._gateReason = ''
    this._gateDegradedPlayable = false
    this._gateLateHint = false
    this._gatePlayedBeforeProgress = false
    this._gateSignals = { detail: IS_IOS, ticket: IS_IOS, progress: IS_IOS, audio: IS_IOS }
    this._setAudioOption()
    this._gateInit()
    this._diagLog('page-load', this._diagState(null, {
      bookId: this.data.bookId, hasChildId: !!this.data.childId,
    }))
    this._diagEnv()
    this.loadDetailAndInit()
    this.loadProgress()
    const { configs } = await loadConfigs()
    if (this._unloaded) return
    this.setData({ cfg: configs })
  },
  onUnload() {
    this._unloaded = true
    this._diagLog('page-unload', this._diagState(this._audio))
    if (this._gateTimer) { clearTimeout(this._gateTimer); this._gateTimer = null }
    this._gateReleased = true
    const pendingEnd = this._pendingEndReport
    if (pendingEnd != null) {
      this._flushPendingEndReport()
    } else {
      this._reportNow(true)
    }
    this._clearSpeedTimers()
    this._clearRateLandingTimer()
    this._clearPlayRetryTimer()
    this._clearIosWaitCanplayTimer()
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._clearUserSeekTimer()
    this._clearReportRetry()
    this._clearPlayStallWatch()
    this._cancelIosResumeWait(this._audio)
    this._cancelSeekLanding(this._audio, 'unload')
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
    if (this._trace) {
      this._trace.flushNow()
      this._trace.stop()
      this._trace = null
    }
  },
  onHide() {
    this._diagLog('page-hide', this._diagState(this._audio))
    const dragKeptPlaying = this._dragging ? this._cancelDrag() : false
    if (dragKeptPlaying || this._seekLanding) {
      const audio = this._audio
      this._cancelSeekLanding(audio, 'hide')
      this._wantPlay = false
      this._pendingPlay = false
      this._autoResume = false
      this._autoResumeUntil = 0
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._clearPlayStallWatch()
      try { if (audio) audio.pause() } catch (e) {}
      this.setData({ playing: false, playState: 'paused', audioLoading: false, canRetry: false, anomalyMsg: '' })
    }
    const pendingEnd = this._pendingEndReport
    if (pendingEnd != null) this._flushPendingEndReport()
    else this._reportNow(true)
    if (this._trace) this._trace.flushNow()
  },
  onShow() {
    this._diagLog('page-show', this._diagState(this._audio))
    if (this._dragging) this._cancelDrag()
    if (!this._audio) return
    this._reapplySpeedSoon()
    this._scheduleRateLanding(300)
  },
  _setAudioOption() {
    if (!wx.setInnerAudioOption) return
    try {
      wx.setInnerAudioOption({ obeyMuteSwitch: false, mixWithOther: true, speakerOn: true })
    } catch (e) { /* 老基础库无此 API：忽略 */ }
  },
  _setDesiredSpeed(rate) {
    const v = Number(rate)
    this._desiredSpeed = v && isFinite(v) && v > 0 ? v : 1.0
    this._speedDirty = this._desiredSpeed !== 1.0
    this._speedRetryAt = 0
    this._needsRateLanding = true
    this._applySpeed()
    if (this.data.playing) this._landRateBySeek()
  },
  _applySpeed() {
    if (IS_IOS) return
    const audio = this._audio
    if (!audio) return
    const rate = this._desiredSpeed || 1.0
    try {
      audio.playbackRate = rate
      if (Number(audio.playbackRate) !== rate) {
        console.debug('[player] playbackRate readback mismatch', rate, audio.playbackRate)
      }
    } catch (e) {
      console.debug('[player] playbackRate write failed', e && e.message)
    }
  },
  /**
   * Android 速率落地：对当前位置做一次 10ms 的 seek，借 onSeeked 让系统应用新速率。
   * `_rateLandingTarget` 让 onSeeked 认出这次 seek 只为落地速率：**不推进上报游标、
   * 不当成用户定位/续播确认**，因此覆盖率与续播点零影响。
   */
  _landRateBySeek() {
    if (IS_IOS || this._dragging) return
    const audio = this._audio
    if (!audio) return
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
  _clearIosWaitCanplayTimer() {
    if (this._iosWaitCanplayTimer) {
      clearTimeout(this._iosWaitCanplayTimer)
      this._iosWaitCanplayTimer = null
    }
  },
  _armIosWaitCanplayTimeout(audio) {
    if (!IS_IOS || this._unloaded || this._audio !== audio) return
    this._clearIosWaitCanplayTimer()
    const waitMs = Number(this._iosCanplayTimeoutMs) > 0
      ? Number(this._iosCanplayTimeoutMs)
      : IOS_CANPLAY_WAIT_MS
    this._iosWaitCanplayTimer = setTimeout(() => {
      this._iosWaitCanplayTimer = null
      if (!IS_IOS || this._unloaded || this._audio !== audio) return
      if (!this._iosWaitCanplay || !this._wantPlay || this.data.playing) return
      if (this.data.playState === 'ended' || this.data.playState === 'error') return
      if (this._audioCanPlay) return
      this._iosWaitCanplay = false
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._autoResume = false
      this._autoResumeUntil = 0
      this._diagLog('play-wait-canplay-timeout', this._diagState(audio))
      this.setData({
        playing: false,
        playState: 'error',
        audioLoading: false,
        canRetry: true,
        anomalyMsg: '音频加载超时，请点重试后重新播放',
      })
    }, waitMs)
    if (this._iosWaitCanplayTimer && typeof this._iosWaitCanplayTimer.unref === 'function') {
      this._iosWaitCanplayTimer.unref()
    }
  },
  _clearIosResumeTimers() {
    ;(this._iosResumeSeekTimers || []).forEach((t) => clearTimeout(t))
    this._iosResumeSeekTimers = []
    if (this._iosResumeDeadlineTimer) {
      clearTimeout(this._iosResumeDeadlineTimer)
      this._iosResumeDeadlineTimer = null
    }
  },
  _restoreIosResumeVolume(audio) {
    if (!this._iosResumeMuted) return
    const a = audio || this._audio
    if (a) { try { a.volume = 1 } catch (e) {} }
    this._iosResumeMuted = false
  },
  _cancelIosResumeWait(audio) {
    this._clearIosResumeTimers()
    this._iosResumeWaiting = false
    this._restoreIosResumeVolume(audio)
  },
  _beginIosResumeWait(audio, target) {
    if (!IS_IOS || this._audio !== audio || !(target > 0)) return
    this._clearIosResumeTimers()
    this._iosResumeWaiting = true
    this._iosStartAt = target
    this._iosStartVerified = false
    this._iosResumeTries = 0
    if (!this._iosResumeMuted) {
      try { audio.volume = 0 } catch (e) {}
      this._iosResumeMuted = true
    }
    this._diagLog('ios-resume-wait', this._diagState(audio, {
      target, cur: Number(audio.currentTime) || 0,
    }))
    this.setData({
      audioLoading: true, playState: 'loading', playing: false,
      anomalyMsg: '', canRetry: false,
    })
    const delays = Array.isArray(this._iosResumeSeekDelays)
      ? this._iosResumeSeekDelays
      : IOS_RESUME_SEEK_DELAYS
    delays.forEach((ms) => {
      const t = setTimeout(() => {
        if (this._unloaded || this._audio !== audio || !this._iosResumeWaiting) return
        const cur = Number(audio.currentTime) || 0
        if (cur >= target - IOS_RESUME_TOL) {
          this._completeIosResume(audio, cur, target)
          return
        }
        this._iosResumeTries = (this._iosResumeTries || 0) + 1
        this._diagLog('ios-resume-seek', this._diagState(audio, {
          target, cur, attempt: this._iosResumeTries, delayMs: ms,
        }))
        try { audio.seek(target) } catch (e) {}
      }, Number(ms) || 0)
      if (t && typeof t.unref === 'function') t.unref()
      this._iosResumeSeekTimers.push(t)
    })
    const timeoutMs = Number(this._iosResumeTimeoutMs) > 0
      ? Number(this._iosResumeTimeoutMs)
      : IOS_RESUME_TIMEOUT_MS
    this._iosResumeDeadlineTimer = setTimeout(() => {
      this._iosResumeDeadlineTimer = null
      if (this._unloaded || this._audio !== audio || !this._iosResumeWaiting) return
      const cur = Number(audio.currentTime) || 0
      if (cur >= target - IOS_RESUME_TOL) {
        this._completeIosResume(audio, cur, target)
        return
      }
      this._failIosResume(audio, target, cur)
    }, timeoutMs)
    if (this._iosResumeDeadlineTimer && typeof this._iosResumeDeadlineTimer.unref === 'function') {
      this._iosResumeDeadlineTimer.unref()
    }
  },
  _completeIosResume(audio, cur, target) {
    if (!IS_IOS || this._audio !== audio) return
    this._clearIosResumeTimers()
    this._iosWaitCanplay = false
    this._clearIosWaitCanplayTimer()
    this._iosResumeWaiting = false
    this._iosStartVerified = true
    this._iosStartAt = 0
    this._resumeApplied = true
    this._resumePoint = target
    this._resumeTarget = null
    this._rawCurrent = cur
    this._restoreIosResumeVolume(audio)
    this._diagLog('starttime-landed', this._diagState(audio, { cur, target }))
    // 批 329 B：落位后清 iOS startTime 实例属性，避免残留影响后续回拖（待真机判定因果）
    try { audio.startTime = 0 } catch (e) {}
    if (this._sessionStart === null || this._sessionStart === undefined ||
        this.data.playState === 'ended') {
      this._sessionStart = Math.floor(target)
    }
    this._flushPendingEndReport()
    this._sendBaseline()
    this._audioHealthyFrom = Date.now()
    this._wantPlay = true
    this._autoResume = false
    this._autoResumeUntil = 0
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._clearPlayRetryTimer()
    this._playRetryAttempts = 0
    this.setData({
      playing: true,
      playState: 'playing',
      audioLoading: false,
      canRetry: false,
      anomalyMsg: '',
      currentTime: cur,
      displayTime: fmt(cur),
      progressPercent: percent(cur, this.data.duration),
      seekValue: sliderSec(Math.floor(cur), this.data.duration),
    })
    if (this._rebuildSeekTarget != null) {
      this._applyRebuildPosition(audio)
      this._scheduleRebuildPositionRetry(audio)
    }
    this._reapplySpeedSoon()
    this._scheduleRateLanding(250)
  },
  _failIosResume(audio, target, cur) {
    if (!IS_IOS || this._audio !== audio) return
    this._clearIosResumeTimers()
    this._iosWaitCanplay = false
    this._clearIosWaitCanplayTimer()
    this._iosResumeWaiting = false
    this._iosStartVerified = true
    this._iosStartAt = 0
    this._restoreIosResumeVolume(audio)
    this._wantPlay = false
    this._autoResume = false
    this._autoResumeUntil = 0
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._sessionStart = null
    this._rawCurrent = cur
    this._retryResumePos = target
    this._retryResumePlay = true
    this._iosRetryAutoPlay = true
    try { audio.pause() } catch (e) {}
    this._diagLog('starttime-mismatch', this._diagState(audio, { cur, target }))
    try { audio.startTime = 0 } catch (e) {}
    this.setData({
      playing: false,
      playState: 'error',
      audioLoading: false,
      canRetry: true,
      anomalyMsg: '续播位置未生效，请点重试后重新播放',
    })
  },
  _markSeek(target) {
    const now = Date.now()
    const prev = this._diagSeekAt || 0
    this._diagSeekAt = now; this._diagSeekTarget = target
    return prev ? now - prev : null
  },
  _diagEnv() {
    try {
      const info = (wx.getDeviceInfo && wx.getDeviceInfo()) || {}
      const base = (wx.getAppBaseInfo && wx.getAppBaseInfo()) || {}
      let sys = {}
      try { sys = wx.getSystemInfoSync ? wx.getSystemInfoSync() : {} } catch (e) {}
      let envVersion = ''
      let mpVersion = ''
      try {
        const acc = wx.getAccountInfoSync && wx.getAccountInfoSync()
        envVersion = (acc && acc.miniProgram && acc.miniProgram.envVersion) || ''
        mpVersion = (acc && acc.miniProgram && acc.miniProgram.version) || ''
      } catch (e) {}
      const pick = (k) => info[k] || base[k] || sys[k] || ''
      this._diagLog('device', {
        brand: pick('brand'), model: pick('model'), system: pick('system'),
        platform: pick('platform'), version: pick('version'), SDKVersion: pick('SDKVersion'),
        envVersion, mpVersion, buildTag: BUILD_TAG,
      })
      if (typeof wx.getNetworkType === 'function') {
        wx.getNetworkType({
          success: (res) => this._diagLog('net-type', { networkType: res && res.networkType }),
          fail: () => {},
        })
      }
    } catch (e) {}
  },
  _diagDurCheck(audio) {
    if (!audio) return
    let d = 0
    try { d = Number(audio.duration) } catch (e) { return }
    const val = isFinite(d) ? Math.round(d * 100) / 100 : null
    const prev = this._diagDur
    this._diagDur = val
    if (prev === undefined || prev === val) return
    this._diagLog('dur-change', Object.assign({ from: prev, to: val }, snap(audio)))
  },
  _diagTick(audio, cur) {
    this._diagDurCheck(audio)
    if ((this._diagTicks || 0) >= 30) return
    const now = Date.now()
    const buf = bufNum(audio)
    const due = !this._diagTickAt || now - this._diagTickAt >= 1000 ||
      (buf != null && this._diagBufAt != null && Math.abs(buf - this._diagBufAt) >= 3)
    if (!due) return
    this._diagTickAt = now; this._diagBufAt = buf
    this._diagTicks = (this._diagTicks || 0) + 1
    this._diagLog('tick', Object.assign(snap(audio), {
      cur: r2(cur), point: this._resumePoint || 0, applied: !!this._resumeApplied,
    }))
  },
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
            this._diagLog('range-probe', {
              range, status: res && res.statusCode, len: len == null ? null : len,
              hdr: pickHdr(res && res.header),
            })
            this._refreshDiagPanel()
          },
          fail: (err) => {
            this._diagLog('range-probe-fail', { range, errMsg: err && err.errMsg })
            this._refreshDiagPanel()
          },
        })
      } catch (e) {
        this._diagLog('range-probe-fail', { range, errMsg: String((e && e.message) || e) })
        this._refreshDiagPanel()
      }
    }, delay)
    fire('bytes=0-1023', 300)
    fire('bytes=430000-431023', 900)
  },
  /** 批 318c/318e/325：全端诊断快照（逐项安全读取，iOS 也产出状态，供后端落库）。 */
  _diagState(audio, extra) {
    const a = audio || this._audio
    const num = (v) => (v != null && isFinite(Number(v)) ? Number(v) : null)
    const safe = (fn, fallback) => {
      try { return fn() } catch (e) { return fallback }
    }
    const paused = a ? safe(() => (typeof a.paused === 'boolean' ? a.paused : null), null) : null
    const cur = a ? safe(() => num(a.currentTime), null) : null
    const dur = a ? safe(() => num(a.duration), null) : null
    const rate = a ? safe(() => {
      const r = Number(a.playbackRate)
      return isFinite(r) ? Math.round(r * 100) / 100 : null
    }, null) : null
    const startTime = a ? safe(() => {
      const s = Number(a.startTime)
      return isFinite(s) && s > 0 ? Math.round(s * 100) / 100 : 0
    }, 0) : null
    const state = Object.assign({
      tap: this._tapSeq || 0, hasAudio: !!a, canplay: !!this._audioCanPlay,
      want: !!this._wantPlay, playing: !!this.data.playing, state: this.data.playState,
      loading: !!this.data.audioLoading, pendingTap: !!this._pendingTapPlay,
      pendingPlay: !!this._pendingPlay, rebuildPending: !!this._rebuildPending,
      gateState: this.data.gateState, gateReason: this._gateReason || '',
      playEnabled: !!this.data.playEnabled, gatePlayable: !!this._gateDegradedPlayable,
      gateSignals: this._gateSignals || null,
      baselineSent: !!this._baselineSent, baselineInFlight: !!this._baselineInFlight,
      resumeApplied: !!this._resumeApplied, resumeTarget: num(this._resumeTarget),
      resumeAttempts: this._resumeAttempts || 0, progressSettled: !!this._progressSettled,
      progressDeferredPlay: !!this._progressDeferredPlay, resumePoint: num(this._resumePoint),
      userSeeked: !!this._userSeeked, resumePendingConfirm: !!this._resumePendingConfirm,
      resumeRecoverAttempts: this._resumeRecoverAttempts || 0,
      sessionStart: num(this._sessionStart), seekEpoch: this._seekEpoch || 0,
      iosStartAt: num(this._iosStartAt), iosStartVerified: !!this._iosStartVerified,
      iosResumeWaiting: !!this._iosResumeWaiting, iosResumeMuted: !!this._iosResumeMuted,
      iosResumeTries: this._iosResumeTries || 0,
      seekLandingWaiting: !!this._seekLanding,
      seekLandingTarget: this._seekLanding ? num(this._seekLanding.target) : null,
      seekLandingTries: this._seekLanding ? (this._seekLanding.tries || 0) : 0,
      seekLandingMuted: !!this._seekLandingMuted,
      iosWaitCanplay: !!this._iosWaitCanplay, pendingStartAt: num(this._pendingStartAt),
      paused, playBeforeCanplay: !!this._playBeforeCanplay,
      retryAttempts: this._playRetryAttempts || 0,
      cur, dur, buffered: bufNum(a), rate,
    }, extra || {})
    if (a) state.st = startTime == null ? 0 : startTime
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
        this._diagLog('play-retry-exhausted', this._diagState(audio, { attempts }))
        return
      }
      wait = ANDROID_PLAY_RETRY_DELAYS[attempts]
      nextAttempt = attempts + 1
    }
    this._playRetryAttempts = nextAttempt
    this._diagLog('play-retry-arm', this._diagState(audio, { wait, attempts: nextAttempt }))
    this._playRetryTimer = setTimeout(() => {
      this._playRetryTimer = null
      if (this._unloaded || this._audio !== audio) return
      if (!this._wantPlay || this.data.playing) return
      if (this.data.playState === 'ended' || this.data.playState === 'error') return
      if (audio && audio.paused === false) {
        this._diagLog('play-retry-skip-paused-false', this._diagState(audio))
        return
      }
      this._diagLog('play-retry-fire', this._diagState(audio, { attempts: this._playRetryAttempts || 0 }))
      this._startAudioPlay(audio)
    }, wait)
  },
  _clearPlayStallWatch() {
    if (this._playStallTimer) {
      clearTimeout(this._playStallTimer)
      this._playStallTimer = null
    }
  },
  /** Android-only：onPlay 已回调但 currentTime 长时间不动（假播放），定时兜底恢复。 */
  _armPlayStallWatch(audio) {
    if (IS_IOS || !audio || this._audio !== audio || this._unloaded) return
    this._clearPlayStallWatch()
    this._playStallPos = Number(audio.currentTime) || 0
    this._playStallTimer = setTimeout(() => {
      this._playStallTimer = null
      this._onPlayStallWatch(audio, this._playStallPos)
    }, ANDROID_PLAY_STALL_MS)
  },
  _onPlayStallWatch(audio, startPos) {
    if (IS_IOS || this._unloaded || this._audio !== audio) return
    if (!this._wantPlay || !this.data.playing) return
    if (this.data.playState === 'ended' || this.data.playState === 'error' || this._dragging) return
    const cur = Number(audio.currentTime) || 0
    if (cur > (Number(startPos) || 0) + 0.2) return
    this._diagLog('play-stall', this._diagState(audio, { startPos: startPos || 0, cur }))
    if (!this._playStallRecovered) {
      this._playStallRecovered = true
      this._ignorePauseUntil = Date.now() + 800
      try { audio.pause() } catch (e) {}
      this.setData({ playing: false, audioLoading: true })
      this._playStallTimer = setTimeout(() => {
        this._playStallTimer = null
        if (this._unloaded || this._audio !== audio || !this._wantPlay) return
        if (this.data.playState === 'ended' || this.data.playState === 'error') return
        this._diagLog('play-stall-recover', this._diagState(audio))
        this._playRetryAttempts = 0
        this._startAudioPlay(audio)
      }, 120)
      return
    }
    if (!this._playStallRebuilt) {
      this._playStallRebuilt = true
      const pos = Math.floor(Number(audio.currentTime || this._rawCurrent) || 0)
      this._retryResumePos = pos
      this._retryResumePlay = true
      this._wantPlay = true
      this._diagLog('play-stall-rebuild', this._diagState(audio, { pos }))
      this._initAudio()
      return
    }
    this._wantPlay = false
    this._clearPlayStallWatch()
    this.setData({
      playing: false, playState: 'error', audioLoading: false,
      canRetry: true, anomalyMsg: '播放异常，请点重试',
    })
  },
  _markProgressSettled() {
    if (this._progressSettled) return
    this._progressSettled = true
    this._diagLog('progress-settled', this._diagState(null))
    if (IS_IOS) {
      if (this._iosWaitingProgressForInit) {
        this._iosWaitingProgressForInit = false
        if (!this._unloaded && this.data.book && this.data.book.audio_url) this._initAudio()
      }
      return
    }
    const pendingUrl = this._audioPendingUrl
    if (pendingUrl && this._audio && !this._unloaded) {
      this._audioPendingUrl = ''
      this._startAudioLoad(this._audio, pendingUrl)
    }
    this._gateSignal('progress', true)
    this._flushDeferredPlayForProgress()
  },
  _gateInit() {
    if (IS_IOS) return
    this._gateDeadline = Date.now() + GATE_TIMEOUT_MS
    this.setData({ gateState: 'loading', gateHint: GATE_HINT_LOADING, playEnabled: false })
    this._diagLog('gate-loading', this._diagState(null, { timeout: GATE_TIMEOUT_MS }))
    if (this._isDemoReadOnly()) this._gateSignal('progress', true)
    if (!this._gateReleased && !this._gateTimer) {
      this._gateTimer = setTimeout(() => {
        this._gateTimer = null
        this._onGateTimeout()
      }, GATE_TIMEOUT_MS)
    }
  },
  _gateSignal(name, ok) {
    if (IS_IOS || !this._gateSignals) return
    if (!ok) { this._gateSignals[name] = false; return }
    if (this._gateSignals[name]) return
    this._gateSignals[name] = true
    this._diagLog('gate-signal', this._diagState(null, { signal: name, signals: this._gateSignals }))
    const s = this._gateSignals
    if (!(s.detail && s.ticket && s.progress && s.audio)) return
    if (!this._gateReleased) { this._gateRelease(this._isDemoReadOnly() ? 'demo' : 'ok'); return }
    if (this.data.gateState === 'ready') return
    this._gateReadyAt = Date.now()
    this._gateReason = this._isDemoReadOnly() ? 'demo' : 'ok'
    try { this.setData({ gateState: 'ready', gateHint: '', playEnabled: true }) } catch (e) {}
    this._diagLog('gate-ready', this._diagState(null, { reason: this._gateReason, upgrade: true }))
  },
  _gateRelease(reason) {
    if (IS_IOS || this._gateReleased) return
    this._gateReleased = true
    if (this._gateTimer) { clearTimeout(this._gateTimer); this._gateTimer = null }
    this._gateReason = reason
    this._gateDegradedPlayable = reason === 'timeout'
    const since = this._gateDeadline ? Date.now() - (this._gateDeadline - GATE_TIMEOUT_MS) : 0
    if (reason === 'ok' || reason === 'demo') {
      this._gateReadyAt = Date.now()
      try { this.setData({ gateState: 'ready', gateHint: '', playEnabled: true }) } catch (e) {}
      this._diagLog('gate-ready', this._diagState(null, { reason, sinceLoadMs: since }))
      return
    }
    try {
      this.setData({
        gateState: 'degraded',
        gateHint: reason === 'timeout' ? GATE_HINT_SLOW : '',
        playEnabled: true,
      })
    } catch (e) {}
    this._diagLog('gate-degraded', this._diagState(null, { reason, sinceLoadMs: since }))
  },
  _gateError() {
    if (!IS_IOS) this._gateRelease('error')
  },
  _onGateTimeout() {
    if (this._unloaded || this._gateReleased) return
    this._diagLog('gate-timeout', this._diagState(null))
    this._gateRelease('timeout')
    if (this._progressDeferredPlay) this._flushDeferredPlayForProgress()
  },
  _gateLoadPendingUrl(audio) {
    if (!this._gateDegradedPlayable || !this._audioPendingUrl || !audio) return false
    const url = this._audioPendingUrl
    this._audioPendingUrl = ''
    this._userStartedPlay = true
    this._gatePlayedBeforeProgress = true
    this._startAudioLoad(audio, url)
    return true
  },
  _shouldWaitProgressBeforePlay() {
    return !IS_IOS && !this._progressSettled && !this._isDemoReadOnly() && !this._gateDegradedPlayable
  },
  _deferPlayForProgress() {
    if (IS_IOS) return
    this._progressDeferredPlay = true
    if (!this._progressSettled && !this.data.playing) {
      try { this.setData({ audioLoading: true }) } catch (e) {}
    }
    this._diagLog('play-wait-progress', this._diagState(null))
  },
  _flushDeferredPlayForProgress() {
    if (IS_IOS || (!this._progressSettled && !this._gateDegradedPlayable) || !this._progressDeferredPlay) return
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
    this._diagLog('play-wait-progress-flush', this._diagState(audio, { baselineStart }))
    this._playWhenBaselineReady(audio, baselineStart)
  },
  /** 批 318e（Android-only）：续播落点确认制恢复；返回 true=忽略本次旧位置采样。 */
  _maybeRecoverResumePosition(audio, source, curInput) {
    if (IS_IOS || this._unloaded || this._audio !== audio) return false
    if (this._userSeeked || this.data.finished || this._resumeApplied) return false
    if (this._rebuildSeekTarget != null || this._userSeekTarget != null ||
        this._needsRateLanding || this._rateLandingTimer || this._dragging) return false
    const target = Number(this._resumePoint) || 0
    if (target <= 0) return false
    const cur = curInput != null ? Number(curInput) : (Number(audio.currentTime) || 0)
    if (cur >= target - 2) {
      if (this._resumePendingConfirm || this._resumeViaStartTime) {
        if (this._resumeViaStartTime) { try { audio.startTime = 0 } catch (e) {} }
        this._resumePendingConfirm = false; this._resumeApplied = true; this._resumeTarget = null
        this._resumeViaStartTime = false; this._startTimeGraceUntil = 0
        this._diagLog('resume-recover-confirmed', this._diagState(audio, { cur, target, source }))
      }
      return false
    }
    if (this._resumeViaStartTime) {
      if (!this._startTimeGraceUntil || Date.now() < this._startTimeGraceUntil) return true
      try { audio.startTime = 0 } catch (e) {}
      this._resumeViaStartTime = false
      this._resumePendingConfirm = false
      this._resumeRecoverAttempts = MAX_RESUME_RECOVER_ATTEMPTS - 1
      this._lastResumeRecoverAt = 0
      this._diagLog('starttime-fallback-seek', this._diagState(audio, { cur, target, source }))
    }
    if (this._resumePendingConfirm && Date.now() - (this._lastResumeRecoverAt || 0) < 1500) return true
    const tries = this._resumeRecoverAttempts || 0
    if (tries >= MAX_RESUME_RECOVER_ATTEMPTS) {
      if (this._resumePendingConfirm || !this._resumeRecoverExhaustedLogged) {
        this._resumePendingConfirm = false; this._resumeRecoverExhaustedLogged = true
        this._resumeGaveUpTarget = target
        try { audio.startTime = 0 } catch (e) {}
        this._resumeApplied = true; this._resumeTarget = null; this._resumePoint = 0
        this._resumeViaStartTime = false; this._startTimeGraceUntil = 0
        const actual = Math.floor(cur) || 0
        if (this._sessionStart != null && this._sessionStart > actual) {
          this._sessionStart = actual; this._seekEpoch += 1; this._lastBeatAt = Date.now()
        }
        this._diagLog('resume-recover-exhausted', this._diagState(audio, { cur, target, source, actual }))
      }
      return false
    }
    this._resumeRecoverAttempts = tries + 1
    this._lastResumeRecoverAt = Date.now(); this._resumePendingConfirm = true
    this._resumeApplied = false; this._resumeTarget = target
    const sincePrevSeekMs = this._markSeek(target)
    this._diagLog('play-resume-recover', this._diagState(audio, {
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
    if (!IS_IOS && this._audioPendingUrl && !this._gateLoadPendingUrl(audio)) {
      this._deferPlayForProgress()
      return
    }
    if (IS_IOS) {
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      if (!this._audioCanPlay) {
        this._iosWaitCanplay = true
        this._diagLog('play-wait-canplay', this._diagState(audio))
        this._armIosWaitCanplayTimeout(audio)
        return
      }
      this._iosWaitCanplay = false
      this._clearIosWaitCanplayTimer()
      if (this._iosStartAt > 0 && !this._iosStartVerified) {
        this.setData({
          audioLoading: true, playState: 'loading', playing: false,
          anomalyMsg: '', canRetry: false,
        })
      }
      this._diagLog('play-call', this._diagState(audio))
      try {
        audio.play()
        this._playInvokeSeq = (this._playInvokeSeq || 0) + 1
      } catch (e) {
        this._diagLog('play-throw', this._diagState(audio, { msg: (e && e.message) || String(e) }))
        throw e
      }
      if (this._iosStartAt > 0 && !this._iosStartVerified && !this._iosResumeWaiting) {
        this._beginIosResumeWait(audio, this._iosStartAt)
      }
      return
    }
    if (!this._audioCanPlay) {
      this._playBeforeCanplay = true
      this._preCanplayGuardUntil = Date.now() + 1500
    } else {
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
    }
    this._diagLog('play-call', this._diagState(audio, { retryAttempts: this._playRetryAttempts || 0 }))
    try {
      audio.play()
      this._playInvokeSeq = (this._playInvokeSeq || 0) + 1
    } catch (e) {
      this._diagLog('play-throw', this._diagState(audio, { msg: (e && e.message) || String(e) }))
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
    if (!this._dragging) return false
    const keptPlaying = !!this._dragKeptPlaying
    this._diagLog('seek-cancel', this._diagState(this._audio))
    this._dragging = false
    this._dragPausedPlay = false
    this._dragKeptPlaying = false
    const audio = this._audio
    if (this._dragMuted) {
      if (audio) { try { audio.volume = 1 } catch (e) {} }
      this._dragMuted = false
    }
    this._wantPlay = keptPlaying ? true : false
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
    if (this.data.playState !== 'ended') {
      patch.playState = keptPlaying ? 'playing' : 'paused'
      if (keptPlaying) patch.playing = true
    }
    this.setData(patch)
    return keptPlaying
  },
  _clearSeekLandingTimers(landing) {
    if (!landing) return
    ;(landing.timers || []).forEach((t) => clearTimeout(t))
    landing.timers = []
    if (landing.deadlineTimer) {
      clearTimeout(landing.deadlineTimer)
      landing.deadlineTimer = null
    }
  },
  _restoreSeekLandingVolume(audio) {
    if (!this._seekLandingMuted) return
    const a = audio || this._audio
    if (a) { try { a.volume = 1 } catch (e) {} }
    this._seekLandingMuted = false
  },
  _cancelSeekLanding(audio, reason) {
    const landing = this._seekLanding
    if (!landing) return false
    this._clearSeekLandingTimers(landing)
    this._seekLanding = null
    this._iosWaitCanplay = false
    this._clearIosWaitCanplayTimer()
    this._restoreSeekLandingVolume(audio || this._audio)
    this._diagLog('seek-abort', this._diagState(audio || this._audio, {
      target: landing.target, reason: reason || '',
    }))
    return true
  },
  _seekLandingReached(cur, landing) {
    const target = Number(landing && landing.target)
    const c = Number(cur)
    if (!isFinite(target) || !isFinite(c)) return false
    return Math.abs(c - target) <= SEEK_LANDING_TOL
  },
  _completeSeekLanding(audio, cur, source) {
    if (this._audio !== audio || !this._seekLanding) return false
    const landing = this._seekLanding
    const target = Number(landing.target) || 0
    this._clearSeekLandingTimers(landing)
    this._seekLanding = null
    this._restoreSeekLandingVolume(audio)
    this._seekLandingRetryTarget = null
    this._retryResumePos = null
    this._retryResumePlay = false
    this._iosRetryAutoPlay = false
    this._iosStartAt = 0
    this._iosStartVerified = false
    this._wantPlay = true
    this._autoResume = false
    this._autoResumeUntil = 0
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._clearPlayRetryTimer()
    this._playRetryAttempts = 0
    this._clearPlayStallWatch()
    this._ignorePauseUntil = Date.now() + 200
    this._audioHealthyFrom = Date.now()
    const curVal = isFinite(Number(cur)) ? Number(cur) : target
    this._rawCurrent = curVal
    if (this._sessionStart === null || this._sessionStart === undefined) {
      this._sessionStart = Math.floor(target)
    }
    this._lastBeatAt = Date.now()
    const durationMs = Math.max(0, Date.now() - (Number(landing.startedAt) || Date.now()))
    this._diagLog('seek-landed', this._diagState(audio, {
      target, cur: curVal, source: source || '', durationMs,
    }))
    this.setData({
      playing: true, playState: 'playing', audioLoading: false,
      canRetry: false, anomalyMsg: '',
      currentTime: curVal, displayTime: fmt(curVal),
      progressPercent: percent(curVal, this.data.duration),
      seekValue: sliderSec(Math.floor(curVal), this.data.duration),
      dragging: false, dragHint: '', dragHintPercent: 0,
    })
    if ((this._playInvokeSeq || 0) <= (Number(landing.playSeqAtStart) || 0)) {
      this._playWhenBaselineReady(audio, this._sessionStart)
    }
    this._reapplySpeedSoon()
    this._scheduleRateLanding(250)
    return true
  },
  _completeSeekLandingEnded(audio, target, source) {
    const landing = this._seekLanding
    if (landing) this._clearSeekLandingTimers(landing)
    this._seekLanding = null
    this._iosWaitCanplay = false
    this._clearIosWaitCanplayTimer()
    this._restoreSeekLandingVolume(audio)
    this._seekLandingRetryTarget = null
    this._retryResumePos = null
    this._retryResumePlay = false
    this._iosRetryAutoPlay = false
    this._wantPlay = false
    this._autoResume = false
    this._autoResumeUntil = 0
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._clearPlayRetryTimer()
    this._playRetryAttempts = 0
    this._clearPlayStallWatch()
    const dur = Number(this.data.duration) || 0
    const endPos = dur > 0 ? dur : target
    this._rawCurrent = endPos
    this._lastBeatAt = Date.now()
    if (this._sessionStart === null || this._sessionStart === undefined) {
      this._sessionStart = Math.floor(target)
    }
    try { if (audio) audio.pause() } catch (e) {}
    this._diagLog('seek-ended', this._diagState(audio, {
      target, cur: endPos, source: source || '',
    }))
    this.setData({
      playing: false, playState: 'ended', audioLoading: false,
      canRetry: false, anomalyMsg: '',
      dragging: false, dragHint: '', dragHintPercent: 0,
      currentTime: endPos, displayTime: fmt(endPos),
      progressPercent: dur > 0 ? Math.min(100, percent(endPos, dur)) : 100,
      seekValue: sliderSec(Math.floor(endPos), dur),
    })
  },
  _failSeekLanding(audio, cur, landing) {
    if (this._audio !== audio || !landing || this._seekLanding !== landing) return false
    this._clearSeekLandingTimers(landing)
    this._seekLanding = null
    this._iosWaitCanplay = false
    this._clearIosWaitCanplayTimer()
    this._restoreSeekLandingVolume(audio)
    const target = Number(landing.target) || 0
    this._retryResumePos = Math.floor(target)
    this._retryResumePlay = true
    this._iosRetryAutoPlay = true
    this._seekLandingRetryTarget = Math.floor(target)
    this._wantPlay = false
    this._autoResume = false
    this._autoResumeUntil = 0
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._clearPlayRetryTimer()
    this._playRetryAttempts = 0
    this._clearPlayStallWatch()
    this._rawCurrent = isFinite(Number(cur)) ? Number(cur) : target
    try { if (audio) audio.pause() } catch (e) {}
    this._diagLog('seek-timeout', this._diagState(audio, { target, cur }))
    this.setData({
      playing: false, playState: 'error', audioLoading: false, canRetry: true,
      anomalyMsg: '音频定位失败，请点重试后重新播放',
      dragging: false, dragHint: '', dragHintPercent: 0,
      currentTime: target, displayTime: fmt(target),
      progressPercent: percent(target, this.data.duration),
      seekValue: sliderSec(target, this.data.duration),
    })
    return true
  },
  _armSeekLandingTimers(audio, landing) {
    if (!landing || this._seekLanding !== landing) return
    const delays = Array.isArray(this._seekLandingSeekDelays)
      ? this._seekLandingSeekDelays
      : SEEK_LANDING_SEEK_DELAYS
    const minGap = Array.isArray(this._seekLandingSeekDelays) ? 0 : 800
    delays.forEach((ms) => {
      const timer = setTimeout(() => {
        if (this._unloaded || this._audio !== audio || this._seekLanding !== landing) return
        const cur = Number(audio.currentTime) || 0
        if (this._seekLandingReached(cur, landing)) {
          this._completeSeekLanding(audio, cur, 'retry-timer')
          return
        }
        // 不在上一次 seek 尚未返回/刚落点时连续重发（iOS 连续 seek 会互相取消/吞掉）
        if (minGap > 0 && landing.lastSeekAt &&
            Date.now() - landing.lastSeekAt < minGap) return
        landing.tries = (landing.tries || 0) + 1
        landing.lastSeekAt = Date.now()
        this._diagLog('seek-landing-retry', this._diagState(audio, {
          target: landing.target, cur, attempt: landing.tries, delayMs: ms,
        }))
        try { audio.seek(landing.target) } catch (e) {}
      }, Number(ms) || 0)
      if (timer && typeof timer.unref === 'function') timer.unref()
      landing.timers.push(timer)
    })
  },
  _beginSeekLanding(audio, target, wasPlayingHint) {
    if (!audio || this._audio !== audio || this._unloaded) return false
    const t = Math.max(0, Math.floor(Number(target) || 0))
    const wasPlaying = wasPlayingHint != null
      ? !!wasPlayingHint
      : !!(this._wantPlay || this.data.playing)
    this._cancelSeekLanding(audio, 'restart')
    this._cancelIosResumeWait(audio)
    this._iosWaitCanplay = false
    this._clearIosWaitCanplayTimer()
    this._iosStartAt = 0
    this._iosStartVerified = false
    this._seekLandingRetryTarget = null
    this._retryResumePos = null
    this._retryResumePlay = false
    this._iosRetryAutoPlay = false
    const pendingUrl = this._audioPendingUrl
    this._userSeek()
    if (!IS_IOS && pendingUrl) this._audioPendingUrl = pendingUrl
    this._markUserSeek(t)
    this._rawCurrent = t
    this._lastBeatAt = Date.now()
    this._markSeek(t)
    const dur = Number(this.data.duration) || 0
    const endedTarget = !!(dur > 0 && this.data.durationKnown && t >= Math.floor(dur))
    // iOS 历史真机证据：暂停态 seek 常回假 seeked 且不落位。原本在播（拖动期已静音续播）时直接 seek；
    // 原本暂停时先静音起播，等 onPlay 后再补 seek，绝不先发 paused seek。
    const deferSeek = IS_IOS && !wasPlaying
    const landing = {
      target: t,
      ended: endedTarget,
      startedAt: Date.now(),
      playSeqAtStart: this._playInvokeSeq || 0,
      tries: 0,
      timers: [],
      deadlineTimer: null,
      deferSeek,
      seekStarted: false,
      lastSeekAt: 0,
    }
    this._seekLanding = landing
    this._seekLandingMuted = true
    try { audio.volume = 0 } catch (e) {}
    this.setData({
      dragging: false, dragHint: '', dragHintPercent: 0,
      audioLoading: true, playState: 'loading', playing: false,
      canRetry: false, anomalyMsg: '',
      currentTime: t, displayTime: fmt(t),
      progressPercent: percent(t, this.data.duration),
      seekValue: sliderSec(t, this.data.duration),
    })
    if (endedTarget) {
      this._completeSeekLandingEnded(audio, t, 'drag-end')
      return true
    }
    this._diagLog('seek-loading', this._diagState(audio, {
      target: t, shouldPlay: true, muted: true, deferSeek,
    }))
    if (!deferSeek) {
      landing.lastSeekAt = Date.now()
      try { audio.seek(t) } catch (e) {}
      if (this._seekLanding !== landing) return true
      this._armSeekLandingTimers(audio, landing)
    } else {
      const kick = setTimeout(() => {
        if (this._unloaded || this._audio !== audio || this._seekLanding !== landing) return
        if (!landing.seekStarted) {
          landing.seekStarted = true
          this._armSeekLandingTimers(audio, landing)
        }
      }, 300)
      if (kick && typeof kick.unref === 'function') kick.unref()
      landing.timers.push(kick)
    }
    const timeoutMs = Number(this._seekLandingTimeoutMs) > 0
      ? Number(this._seekLandingTimeoutMs)
      : SEEK_LANDING_TIMEOUT_MS
    landing.deadlineTimer = setTimeout(() => {
      landing.deadlineTimer = null
      if (this._unloaded || this._audio !== audio || this._seekLanding !== landing) return
      const cur = Number(audio.currentTime) || 0
      if (this._seekLandingReached(cur, landing)) {
        this._completeSeekLanding(audio, cur, 'deadline')
        return
      }
      this._failSeekLanding(audio, cur, landing)
    }, timeoutMs)
    if (landing.deadlineTimer && typeof landing.deadlineTimer.unref === 'function') {
      landing.deadlineTimer.unref()
    }
    // 静音 + 基线起播：让触屏拖动后的 seek 在播放态下生效；落位确认前 volume=0 不出声
    this._wantPlay = true
    this._playWhenBaselineReady(audio, this._sessionStart != null ? this._sessionStart : t)
    return true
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
    if (this._detailLoading) return
    this._detailLoading = true
    try {
      const userRetry = !!(options && options.retry)
      this._diagLog('detail-start', this._diagState(null, { retry: userRetry }))
      this._gateSignal('ticket', false)
      const ticketPromise = (
        userRetry
          ? mediaTicket.ensure(true, { bypassBackoff: true })
          : mediaTicket.ensure()
      ).catch((e) => {
        this._diagLog('ticket-fail', {
          msg: (e && e.message) || String(e || ''),
          code: e && e.statusCode,
        })
        return ''
      })
      let fresh = null
      if (this.data.bookId) {
        try {
          fresh = await api.getBookDetail(this.data.bookId)
        } catch (e) {
          if (this._unloaded) return
          if (!this.data.book || !this.data.book.audio_url) {
            this._diagLog('detail-fail', { msg: (e && e.message) || String(e || '') })
            this._gateError()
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
        this.setData({ book: merged, bgCover: merged.cover_url || '' })
        this._applyDuration(merged.audio_duration)
      }
      if (this.data.book && this.data.book.audio_url) this._gateSignal('detail', true)
      const ticketReady = await ticketPromise
      if (this._unloaded) return
      this._diagLog('detail-ready', this._diagState(null, { fresh: !!fresh, ticket: !!ticketReady }))
      if (!ticketReady && !mediaTicket.get()) {
        this._diagLog('audio-init-fail', { reason: 'no_ticket' })
        this._gateError()
        this.setData({
          playState: 'error',
          canRetry: true,
          audioLoading: false,
          playing: false,
          anomalyMsg: '播放凭证获取失败，请点重试',
        })
        return
      }
      this._gateSignal('ticket', true)
      if (IS_IOS && !this._progressSettled) {
        this._iosWaitingProgressForInit = true
        if (!this.data.playing) {
          try { this.setData({ audioLoading: true, playState: 'loading' }) } catch (e) {}
        }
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
    if (this.data.finished && dur > 0) max = Math.floor(dur)
    if (dur > 0 && max > Math.floor(dur)) max = Math.floor(dur)
    if (max < 0) max = 0
    const patch = {
      seekMax: max,
      seekEnabled: !!this.data.durationKnown && max >= 1,
    }
    if (!this._dragging) patch.seekValue = sliderSec(c, dur)
    this.setData(patch)
  },
  /** 用户可拖动的真正上限：普通书=已听最远点 ∩ 总时长；已完播书=整本时长（批 328）。 */
  _seekLimit() {
    if (!this.data.durationKnown) return 0
    const dur = Number(this.data.duration) || 0
    if (dur <= 0) return 0
    if (this.data.finished) return Math.floor(dur)
    const heard = Math.max(0, Number(this.data.seekMax) || 0)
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
    this._diagLog('progress-start', this._diagState(null, { seq }))
    try {
      const p = await api.getProgress(bookId, childId, { showError: false })
      if (this._unloaded || seq !== this._progressSeq) return
      if (reportVersion !== this._reportAppliedSeq) {
        staleByVersion = true
        this._diagLog('progress-stale', this._diagState(null, { seq }))
        return
      }
      const resume = Number(
        p.resume_position != null
          ? p.resume_position
          : Math.max(p.last_position || 0, p.coverage_seconds || 0)
      ) || 0
      this.setData({
        coveragePercent: Math.min(100, Number(p.coverage_percent) || 0),
        finished: !!p.finished || !!this.data.finished,
        lastPosition: resume,
        progressLoadFailed: false,
        demoScopeBlocked: false,
      })
      this._diagLog('progress-ok', this._diagState(null, {
        seq, lastPosition: resume, finished: !!p.finished,
      }))
      this._syncSeekRange(this.data.currentTime)
      this._applyResume()
      if (!IS_IOS && this._gatePlayedBeforeProgress && !this._gateLateHint) {
        this._gateLateHint = true
        this._gatePlayedBeforeProgress = false
        try { wx.showToast({ title: '收听进度已同步，本次从开头播放', icon: 'none' }) } catch (e) {}
      }
    } catch (e) {
      if (this._unloaded || seq !== this._progressSeq) return
      if (reportVersion !== this._reportAppliedSeq) {
        staleByVersion = true
        this._diagLog('progress-stale', this._diagState(null, { seq, failed: true }))
        return
      }
      this._diagLog('progress-fail', this._diagState(null, {
        seq, code: e && e.statusCode, errorCode: e && e.errorCode,
      }))
      if (e && e.errorCode === 'demo_scope') {
        this.setData({ progressLoadFailed: false, demoScopeBlocked: true })
        return
      }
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
          this._diagLog('progress-stale-refetch', this._diagState(null, { seq }))
          setTimeout(() => {
            if (!this._unloaded && seq === this._progressSeq) this.loadProgress()
          }, 0)
        } else {
          if (staleByVersion) this._diagLog('progress-stale-giveup', this._diagState(null, { seq }))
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
    this._diagLog('exp-start', { target, speed: this._desiredSpeed || this.data.speed || 1 })
    try { wx.showToast({ title: '续播实验开始，约 30–60 秒', icon: 'none' }) } catch (e) {}
    try {
      await this._runResumeExperiments(url, target)
    } catch (e) {
      this._diagLog('exp-error', { msg: String((e && e.message) || e) })
    }
    this._expRunning = false
    this._diagLog('exp-all-done', {})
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
      this._diagLog('exp-' + tag, Object.assign({ exp }, snap(a), extra || {}))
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
            this._diagLog('exp-starttime', {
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
        this._diagLog('exp-error', { exp, msg: String((e && e.message) || e) })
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
    this._diagLog('retry-progress', this._diagState(this._audio, {
      pendingEnd: this._pendingEndReport != null, failed: !!this.data.progressLoadFailed,
    }))
    if (this._isDemoReadOnly()) return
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
    if (!IS_IOS && (this._resumeViaStartTime || this._audioPendingUrl)) return
    if (this._dragging) return
    if (this.data.playState === 'ended' || this.data.playState === 'error') return
    if (!IS_IOS && this._resumePendingConfirm) return
    if (IS_IOS && this._iosStartAt > 0) {
      const seekTo = this._iosStartAt
      this._resumeApplied = true
      this._resumeTarget = null
      this._resumePoint = seekTo
      this._rawCurrent = seekTo
      this._diagLog('resume-ui-sync', this._diagState(this._audio, { target: seekTo }))
      try {
        this.setData({
          currentTime: seekTo,
          displayTime: fmt(seekTo),
          progressPercent: percent(seekTo, this.data.duration),
          seekValue: sliderSec(seekTo, this.data.duration),
        })
      } catch (e) {}
      return
    }
    const uiCur = Number(this.data.currentTime) || 0
    if (IS_IOS && this._userStartedPlay && this._resumeTarget == null) {
      const lp = Number(this.data.lastPosition) || 0
      const liveCur = Number(this._audio && this._audio.currentTime) || 0
      if (!(lp > 2 && Math.max(liveCur, uiCur) < lp - 2)) return
    } else if ((this._userStartedPlay || uiCur > 0.5) && this._resumeTarget == null) {
      return
    }
    const { lastPosition, finished, duration, durationKnown } = this.data
    if (lastPosition <= 0 || finished || !this._audio || this._resumeApplied) return
    const actualCap = Number(this._actualDuration) > 0 ? Number(this._actualDuration) : 0
    const capDur = actualCap > 0
      ? (durationKnown ? Math.min(Number(duration) || actualCap, actualCap) : actualCap)
      : (durationKnown ? Number(duration) || 0 : 0)
    if (capDur > 0 && lastPosition >= capDur - 3) return
    if ((this._resumeAttempts || 0) >= 4) return
    this._resumeAttempts = (this._resumeAttempts || 0) + 1
    this._resumeTarget = lastPosition
    this._clearRateLandingTimer()
    this._rateLandingTarget = null
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    const seekTo = capDur > 0 ? Math.min(lastPosition, capDur) : lastPosition
    this._resumePoint = seekTo
    const deferSeek = IS_IOS && !this.data.playing && !this._rebuildPending && this._rebuildSeekTarget == null
    const sincePrevSeekMs = this._markSeek(seekTo)
    this._diagLog('resume-seek', this._diagState(this._audio, {
      seekTo, attempts: this._resumeAttempts, sincePrevSeekMs,
    }))
    if (!deferSeek) {
      this._lastResumeSeekAt = Date.now()
      this._audio.seek(seekTo)
    }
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
    if (this._rebuildSeekTarget != null && !IS_IOS) this._applyRebuildPosition(audio)
    if (shouldPlay) {
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._playWhenBaselineReady(audio, this._sessionStart != null
        ? this._sessionStart
        : (this._rebuildSeekTarget != null
          ? Math.floor(this._rebuildSeekTarget)
          : (this._iosStartAt > 0 ? Math.floor(this._iosStartAt)
            : (!IS_IOS && this._resumeTarget != null
              ? Math.floor(this._resumeTarget) : Math.floor(audio.currentTime || 0)))))
      if (this._rebuildSeekTarget != null && !IS_IOS) this._scheduleRebuildPositionRetry(audio)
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
    const shouldPlay = !!this._pendingPlay
    this._pendingPlay = false
    if (shouldPlay) this._wantPlay = true
    if (this._rebuildSeekTarget != null && !IS_IOS) this._applyRebuildPosition(audio)
    if (shouldPlay) {
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._playWhenBaselineReady(audio, this._sessionStart != null
        ? this._sessionStart
        : (this._rebuildSeekTarget != null
          ? Math.floor(this._rebuildSeekTarget)
          : (this._iosStartAt > 0 ? Math.floor(this._iosStartAt)
            : (!IS_IOS && this._resumeTarget != null
              ? Math.floor(this._resumeTarget) : Math.floor(audio.currentTime || 0)))))
      if (this._rebuildSeekTarget != null && !IS_IOS) this._scheduleRebuildPositionRetry(audio)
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
    if (!mediaTicket.get()) {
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
    const landing = this._seekLanding
    const livePos = Number(audio && audio.currentTime)
    const rawPos = landing
      ? (Number(landing.target) || 0)
      : (isFinite(livePos) && livePos > 0 ? livePos : Number(this._rawCurrent) || 0)
    const pos = isFinite(rawPos) && rawPos > 0 ? Math.floor(rawPos) : 0
    const prevResumeApplied = !!this._resumeApplied
    const shouldPlay = !!(this._wantPlay || landing)
    this._diagLog('rebuild-start', this._diagState(audio, {
      rate, pos, wasEnded, shouldPlay, prevResumeApplied,
    }))
    this._reportNow(true)
    this._desiredSpeed = rate
    this._speedDirty = rate !== 1.0
    this._needsRateLanding = false
    this._cancelSeekLanding(audio, 'rebuild')
    this._cancelIosResumeWait(audio)
    if (audio) this._disposeAudio(audio)
    this._audio = null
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
    this._pendingStartAt = (IS_IOS && !wasEnded && pos > 0) ? pos : 0
    this._initAudio()
    if (!this._audio) {
      this._rebuildPending = false
      this._pendingPlay = false
      this._autoResume = false
      this._autoResumeUntil = 0
      return
    }
    if (!wasEnded) {
      this._rebuildSeekTarget = pos > 0 ? pos : null
    }
    this._scheduleRebuildKick(this._audio, shouldPlay ? 180 : 60)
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
    this._diagLog('speed-rollback', { desired, audioRate, actualRate })
    this.setData({ speed: actualRate })
    try {
      wx.showToast({ title: '倍速切换失败，请重试', icon: 'none' })
    } catch (e) { /* 提示失败不影响回滚 */ }
  },
  _startAudioLoad(audio, url) {
    if (IS_IOS || !audio || this._audio !== audio || this._unloaded) return
    this._resumeGaveUpTarget = null
    let startAt = 0
    if (this._retryResumePos == null && this._rebuildSeekTarget == null) {
      const lp = Number(this.data.lastPosition) || 0
      const kd = this.data.durationKnown ? Number(this.data.duration) || 0 : 0
      if (lp > 0 && !this.data.finished && !(kd > 0 && lp >= kd - 3)) {
        startAt = kd > 0 ? Math.min(lp, kd) : lp
      }
    }
    if (startAt > 0) {
      try { audio.startTime = startAt } catch (e) {}
      this._resumePoint = startAt
      this._resumeTarget = startAt
      this._resumeViaStartTime = true; this._startTimeGraceUntil = Date.now() + 2500
      this._resumeApplied = false
      this._resumeAttempts = 1
      this._rawCurrent = startAt
      try {
        this.setData({
          currentTime: startAt, displayTime: fmt(startAt),
          progressPercent: percent(startAt, this.data.duration),
          seekValue: sliderSec(startAt, this.data.duration),
        })
      } catch (e) {}
      this._diagLog('resume-starttime', this._diagState(audio, { target: startAt }))
    }
    audio.src = url
    this._gateSignal('audio', true)
    this._diagLog('audio-ready', this._diagState(audio, { srcPath: String(url).split('?')[0] }))
  },
  _initAudio() {
    const { book, childId } = this.data
    if (this._unloaded) return
    this._cancelSeekLanding(this._audio, 'audio-init')
    this._seekLandingRetryTarget = null
    this._seekLandingMuted = false
    this._clearPlayStallWatch()
    this._clearIosResumeTimers()
    this._iosResumeWaiting = false
    this._iosResumeMuted = false
    this._iosResumeTries = 0
    let iosAutoStart = 0
    if (IS_IOS && !this._rebuildPending &&
        this._rebuildSeekTarget == null &&
        this._sessionStart == null && !this.data.finished) {
      const hinted = Number(this._pendingStartAt) > 0
        ? Number(this._pendingStartAt)
        : (Number(this._retryResumePos) > 0 ? Number(this._retryResumePos) : 0)
      const lp = hinted > 0 ? hinted : (Number(this.data.lastPosition) || 0)
      const kd = this.data.durationKnown ? Number(this.data.duration) || 0 : 0
      if (lp > 0 && !(kd > 0 && lp >= kd - 3)) iosAutoStart = kd > 0 ? Math.min(lp, kd) : lp
    }
    const pendingStartAt = IS_IOS ? (iosAutoStart || Number(this._pendingStartAt) || 0) : 0
    this._iosStartAt = iosAutoStart
    this._iosStartVerified = false
    this._pendingStartAt = 0
    this._diagLog('audio-init', this._diagState(null, {
      hasAudioUrl: !!(book && book.audio_url), hasChildId: !!childId,
    }))
    if (this._audio) {
      const old = this._audio
      this._audio = null
      this._disposeAudio(old)
    }
    this._actualDuration = 0
    this._resumeAttempts = 0
    this._rateLandingTarget = null
    this._resumePendingConfirm = false; this._resumeRecoverAttempts = 0
    this._resumeRecoverExhaustedLogged = false; this._lastResumeRecoverAt = 0; this._resumeGaveUpTarget = null
    this._firstTimeUpdateLogged = false
    this._resumeViaStartTime = false; this._startTimeGraceUntil = 0; this._audioPendingUrl = ''; this._lastResumeSeekAt = 0
    this._diagSeekAt = 0; this._diagSeekTarget = null; this._diagDur = undefined
    this._diagTickAt = 0; this._diagBufAt = null; this._diagTicks = 0
    this._diagProgAt = 0; this._diagProgTicks = 0
    this._audioCanPlay = false
    this._playBeforeCanplay = false
    this._preCanplayGuardUntil = 0
    this._clearPlayRetryTimer()
    this._playRetryAttempts = 0
    this._clearIosWaitCanplayTimer()
    this._clearRateLandingTimer()
    this._clearRebuildSettleTimer()
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._rebuildSeekTarget = null
    this._iosWaitCanplay = false
    if (!book || !book.audio_url) {
      this._diagLog('audio-init-fail', { reason: 'no_audio' })
      this._gateError()
      this.setData({
        playState: 'error',
        canRetry: true,
        audioLoading: false,
        anomalyMsg: '这本书暂时没有可播放的音频，请联系馆员',
      })
      return
    }
    if (!childId) {
      this._diagLog('audio-init-fail', { reason: 'no_child' })
      this._gateError()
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
    const ticketQuery = mediaTicket.authQuery({ allowToken: false })
    if (!ticketQuery) {
      this._diagLog('audio-init-fail', { reason: 'no_ticket' })
      this._gateError()
      this.setData({
        playState: 'error',
        canRetry: true,
        audioLoading: false,
        playing: false,
        anomalyMsg: '播放凭证已失效，请点重试',
      })
      return
    }
    this._audioTicketUsed = mediaTicket.get()
    const url = `${base}?child_id=${childId}${ticketQuery ? `&${ticketQuery}` : ''}&v=2`
    if (!IS_IOS) this._diagAudioUrl = url
    const audio = wx.createInnerAudioContext()
    audio.playbackRate = this._desiredSpeed || this.data.speed || 1.0
    audio.volume = 1.0
    audio.obeyMuteSwitch = false
    const iosInitialResume = IS_IOS && iosAutoStart > 0
    if (iosInitialResume) {
      // 批 327：落位确认前静音，避免 startTime 未生效时从 0 秒出声
      try { audio.volume = 0 } catch (e) {}
      this._iosResumeMuted = true
    }
    if (IS_IOS) {
      if (pendingStartAt > 0) {
        try { audio.startTime = pendingStartAt } catch (e) {}
        this._diagLog('resume-starttime', this._diagState(audio, {
          target: pendingStartAt, beforeSrc: true,
        }))
      }
      audio.src = url
      if (pendingStartAt > 0 && iosInitialResume) {
        // 兼容 iOS 在 src 赋值时重置 startTime 的差异；最终仍以 currentTime 落位确认
        try { audio.startTime = pendingStartAt } catch (e) {}
        this._diagLog('resume-starttime', this._diagState(audio, {
          target: pendingStartAt, afterSrc: true,
        }))
      }
    }
    audio.onCanplay(() => {
      if (this._audio !== audio) return
      this._clearIosWaitCanplayTimer()
      this._audioCanPlay = true
      this._diagDurCheck(audio)
      this._diagLog('canplay', this._diagState(audio, { ad: Number(audio.duration) || 0 }))
      const ad = Number(audio.duration)
      if (ad > 0 && isFinite(ad)) this._actualDuration = ad
      if (!this.data.durationKnown && ad > 0 && isFinite(ad)) this._applyDuration(ad)
      if (!this._seekLanding) {
        this.setData({ audioLoading: false })
        if (this.data.playState === 'loading') this.setData({ playState: 'idle' })
      }
      this._applySpeed()
      if (!this._seekLanding) {
        this._applyPendingStart(audio)
        this._applyResume()
      }
      if (IS_IOS && this._iosWaitCanplay && this._wantPlay &&
          this.data.playState !== 'ended' && this.data.playState !== 'error') {
        this._iosWaitCanplay = false
        this._startAudioPlay(audio)
      }
      if (!IS_IOS && this._wantPlay && !this.data.playing &&
          this.data.playState !== 'ended' && this.data.playState !== 'error') {
        this._playBeforeCanplay = false
        this._preCanplayGuardUntil = 0
        this._schedulePlayRetry(audio, 120)
      }
    })
    audio.onWaiting(() => {
      if (this._audio !== audio) return
      this._diagLog('waiting', this._diagState(audio))
      this._reapplySpeedSoon()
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
        this._diagLog('progress', snap(audio))
      })
    }
    audio.onPlay(() => {
      if (this._audio !== audio) return
      this._clearIosWaitCanplayTimer()
      this._diagDurCheck(audio)
      this._diagLog('play', this._diagState(audio))
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = true
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._audioHealthyFrom = Date.now()
      if (this._seekLanding) {
        const landing = this._seekLanding
        if (landing.deferSeek && !landing.seekStarted) {
          landing.seekStarted = true
          this._armSeekLandingTimers(audio, landing)
        }
        const cur = Number(audio.currentTime) || 0
        if (this._seekLandingReached(cur, landing)) {
          this._completeSeekLanding(audio, cur, 'play')
        }
        return
      }
      if (IS_IOS && this._iosStartAt > 0 && !this._iosStartVerified) {
        const target = this._iosStartAt
        const cur = Number(audio.currentTime) || 0
        if (cur >= target - IOS_RESUME_TOL) {
          this._completeIosResume(audio, cur, target)
        } else if (!this._iosResumeWaiting) {
          this._beginIosResumeWait(audio, target)
        }
        return
      }
      let resumeRecovered = false
      if (!IS_IOS) {
        if (this._resumeViaStartTime && !this._resumeApplied && this._resumePoint > 0) {
          resumeRecovered = true
          this._resumePendingConfirm = true
          this._startTimeGraceUntil = Date.now() + 2500
          this._diagLog('play-wait-starttime', this._diagState(audio, {
            cur: Number(audio.currentTime) || 0, target: this._resumePoint,
          }))
        } else {
          resumeRecovered = this._maybeRecoverResumePosition(audio, 'play')
        }
      }
      this._flushPendingEndReport()
      if (this._sessionStart === null || this.data.playState === 'ended') {
        if (IS_IOS) {
          this._sessionStart = this._rebuildSeekTarget != null
            ? Math.floor(this._rebuildSeekTarget)
            : (this._iosStartAt > 0 ? Math.floor(this._iosStartAt)
              : (!this._resumeApplied && this._resumeTarget != null
                ? Math.floor(this._resumeTarget) : Math.floor(audio.currentTime || 0)))
        } else {
          this._sessionStart = this._rebuildSeekTarget != null
            ? Math.floor(this._rebuildSeekTarget)
            : Math.floor(resumeRecovered ? this._resumePoint : (audio.currentTime || 0))
        }
      }
      this._sendBaseline()
      this.setData({
        playing: true, playState: 'playing', audioLoading: false, canRetry: false, anomalyMsg: '',
      })
      this._armPlayStallWatch(audio)
      if (this._rebuildSeekTarget != null) {
        this._applyRebuildPosition(audio)
        this._scheduleRebuildPositionRetry(audio)
      }
      this._reapplySpeedSoon()
      this._scheduleRateLanding(250)
      if (IS_IOS && !this._resumeApplied && (this._resumeAttempts || 0) >= 4) this._resumeAttempts = 3
      if (!this._resumeApplied && (IS_IOS || !this._resumePendingConfirm)) this._applyResume()
    })
    audio.onPause(() => {
      if (this._audio !== audio) return
      this._cancelIosResumeWait(audio)
      this._clearIosWaitCanplayTimer()
      this._diagLog('pause-event', this._diagState(audio))
      if (this._seekLanding) {
        if (Date.now() < (this._ignorePauseUntil || 0)) return
        this._cancelSeekLanding(audio, 'pause')
        this._autoResume = false
        this._autoResumeUntil = 0
        this._wantPlay = false
        this._pendingPlay = false
        this._playBeforeCanplay = false
        this._preCanplayGuardUntil = 0
        this._clearPlayRetryTimer()
        this._playRetryAttempts = 0
        this._audioHealthyFrom = 0
        this._clearPlayStallWatch()
        this._reportNow(true)
        this.setData({ playing: false, playState: 'paused', audioLoading: false, canRetry: false, anomalyMsg: '' })
        return
      }
      if (this.data.playState === 'ended') return
      if (this.data.playState === 'error') return
      if (Date.now() < (this._ignorePauseUntil || 0)) return
      if (this._autoResume && Date.now() < (this._autoResumeUntil || 0)) return
      if (!IS_IOS && this._playBeforeCanplay && Date.now() < (this._preCanplayGuardUntil || 0)) return
      if (this._wantPlay && !this.data.playing) return
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._audioHealthyFrom = 0
      this._clearPlayStallWatch()
      this._reportNow(true)
      this.setData({ playing: false, playState: 'paused' })
    })
    audio.onStop(() => {
      if (this._audio !== audio) return
      this._cancelIosResumeWait(audio)
      this._clearIosWaitCanplayTimer()
      this._diagLog('stop-event', this._diagState(audio))
      if (this._seekLanding) {
        if (Date.now() < (this._ignorePauseUntil || 0)) return
        this._cancelSeekLanding(audio, 'stop')
        this._autoResume = false
        this._autoResumeUntil = 0
        this._wantPlay = false
        this._pendingPlay = false
        this._playBeforeCanplay = false
        this._preCanplayGuardUntil = 0
        this._clearPlayRetryTimer()
        this._playRetryAttempts = 0
        this._audioHealthyFrom = 0
        this._clearPlayStallWatch()
        this._reportNow(true)
        this.setData({ playing: false, playState: 'paused', audioLoading: false, canRetry: false, anomalyMsg: '' })
        return
      }
      if (this.data.playState === 'ended') return
      if (this.data.playState === 'error') return
      if (Date.now() < (this._ignorePauseUntil || 0)) return
      if (this._autoResume && Date.now() < (this._autoResumeUntil || 0)) return
      if (!IS_IOS && this._playBeforeCanplay && Date.now() < (this._preCanplayGuardUntil || 0)) return
      if (this._wantPlay && !this.data.playing) return
      this._autoResume = false
      this._autoResumeUntil = 0
      this._wantPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._audioHealthyFrom = 0
      this._clearPlayStallWatch()
      this._reportNow(true)
      this.setData({ playing: false, playState: 'paused' })
    })
    audio.onEnded(() => {
      if (this._audio !== audio) return
      if (this._seekLanding) {
        const cur = Number(audio.currentTime) || 0
        if (this._seekLandingReached(cur, this._seekLanding)) {
          this._completeSeekLandingEnded(audio, this._seekLanding.target, 'ended')
        }
        return
      }
      this._cancelIosResumeWait(audio)
      this._clearIosWaitCanplayTimer()
      this._clearPlayStallWatch()
      this._diagLog('ended', this._diagState(audio))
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
      const registered = Number(this.data.duration) || 0
      const actual = Number(audio.duration) || 0
      const total = registered || actual
      const endPos = endPosition(total, actual, this._rawCurrent)
      const endSec = Math.floor(endPos)
      this._rawCurrent = endPos
      this.setData({
        playing: false,
        playState: 'ended',
        audioLoading: false,
        currentTime: endPos,
        displayTime: fmt(endPos),
        progressPercent: total > 0 ? Math.min(100, Math.round((endPos / total) * 100)) : 100,
        seekValue: sliderSec(endSec, total),
        seekMax: sliderSec(Math.max(this.data.seekMax || 0, endSec), total),
      })
      if (this._sessionStart !== null && endPos > this._sessionStart && !this._isDemoReadOnly()) {
        const endReportStart = this._sessionStart
        this._reportNow(true, endPos).then(async (res) => {
          if (!res) {
            this._pendingEndReport = endPos
            this._pendingEndStart = endReportStart
            if (this._unloaded) return
            this.setData({ progressLoadFailed: true })
            if (!this._reportRetryTimer) {
              wx.showToast({ title: '进度上报失败，点顶部重试', icon: 'none' })
            }
            return
          }
          if (this._unloaded) return
          await this.loadProgress()
          if (this._unloaded) return
            if (!this.data.finished || this._finishPrompted) return
              try {
                const q = await api.getQuiz(this.data.bookId, this.data.childId)
                if (this._unloaded || q.status !== 'available') return
                this._finishPrompted = true
                if (this._unloaded) return
                wx.showModal({
                  title: '已读完！',
                  content: `太棒了，读完啦！要不要挑战一下阅读小挑战？还剩 ${q.attempts_left} 次机会`,
                  confirmText: '去挑战',
                  cancelText: '先不',
                  success: (r) => {
                    if (r.confirm && !this._unloaded) {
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
      const hadSeekLanding = !!this._seekLanding
      const seekLandingTarget = hadSeekLanding
        ? Math.floor(Number(this._seekLanding.target) || 0)
        : -1
      const iosResumeTarget = IS_IOS ? (Number(this._iosStartAt) || 0) : 0
      this._cancelIosResumeWait(audio)
      this._cancelSeekLanding(audio, 'error')
      this._seekLandingRetryTarget = null
      this._clearIosWaitCanplayTimer()
      this._clearPlayStallWatch()
      this._diagLog('error', this._diagState(audio, {
        errCode: err && err.errCode != null ? String(err.errCode) : '',
        errMsg: err && err.errMsg ? String(err.errMsg) : '',
      }))
      let retryPos = Math.floor(Number(
        (this._rebuildSeekTarget != null ? this._rebuildSeekTarget : this._rawCurrent) ||
        audio.currentTime || 0
      )) || 0
      if (hadSeekLanding) retryPos = Math.max(0, seekLandingTarget)
      else if (iosResumeTarget > 0) retryPos = Math.floor(iosResumeTarget)
      this._retryResumePos = retryPos
      this._retryResumePlay = !!(
        this._wantPlay || this.data.playing || iosResumeTarget > 0 || hadSeekLanding
      )
      this._iosStartAt = 0
      this._iosStartVerified = false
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
      const rawCode = err && err.errCode !== undefined && err.errCode !== null ? String(err.errCode) : ''
      const code = rawCode && rawCode !== '0' ? rawCode : ''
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
      this._gateError()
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
      if (this.data.playState === 'error') return
      if (this._seekLanding) {
        if (this._seekLandingReached(cur, this._seekLanding)) {
          this._completeSeekLanding(audio, cur, 'timeupdate')
        }
        return
      }
      if (IS_IOS && this._iosStartAt > 0 && !this._iosStartVerified) {
        const target = this._iosStartAt
        if (this._iosResumeWaiting) {
          if (cur >= target - IOS_RESUME_TOL) {
            this._completeIosResume(audio, cur, target)
          } else {
            return
          }
        } else if (!(this._wantPlay || this.data.playing)) {
          if (cur < target - IOS_RESUME_TOL) return
          this._iosStartVerified = true
          this._iosStartAt = 0
          this._restoreIosResumeVolume(audio)
          this._diagLog('starttime-landed', this._diagState(audio, { cur, target }))
        } else if (cur >= target - IOS_RESUME_TOL) {
          this._completeIosResume(audio, cur, target)
        } else {
          return
        }
      }
      if (this._playStallTimer && cur > (this._playStallPos || 0) + 0.05) this._clearPlayStallWatch()
      if (this._rebuildSeekTarget != null &&
        cur < this._rebuildSeekTarget - this._rebuildTol(this._rebuildSeekTarget)) return
      if (IS_IOS && this._resumeTarget != null && !this._resumeApplied && !this._userSeeked &&
          this._rebuildSeekTarget == null && cur < this._resumeTarget - 2) {
        if (!this._lastResumeSeekAt) {
          if (!(this._wantPlay || this._userStartedPlay || this.data.playing)) return
        } else if (Date.now() - this._lastResumeSeekAt < IOS_RESUME_VERIFY_MS) return
        const t = Math.floor(this._resumePoint || this._resumeTarget)
        const c = Math.floor(cur) || 0
        this._resumeApplied = true; this._resumeTarget = null; this._resumePoint = 0
        this._resumeGaveUpTarget = t
        if (this._sessionStart != null && Number(this._sessionStart) > c) {
          this._sessionStart = c; this._seekEpoch += 1; this._lastBeatAt = Date.now()
        }
        this._diagLog('resume-giveup', this._diagState(audio, { cur, target: t }))
      }
      if (!this._firstTimeUpdateLogged) {
        this._firstTimeUpdateLogged = true
        this._diagLog('timeupdate-first', this._diagState(audio, { cur }))
        this._diagDurCheck(audio)
        this._diagTickAt = Date.now(); this._diagBufAt = bufNum(audio)
      } else {
        this._diagTick(audio, cur)
      }
      if (!IS_IOS && this._maybeRecoverResumePosition(audio, 'timeupdate', cur)) return
      this._rawCurrent = cur
      if (this._dragging) return
      if (this._speedDirty && Date.now() >= (this._speedRetryAt || 0)) {
        this._speedRetryAt = Date.now() + 1000
        this._applySpeed()
      }
      const liveDur = Number(audio.duration)
      if (liveDur > 0 && isFinite(liveDur)) this._actualDuration = liveDur
      if (!this.data.durationKnown && liveDur > 0 && isFinite(liveDur)) this._applyDuration(liveDur)
      const sec = Math.floor(cur)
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
      this.setData(patch)
      if (!this._lastBeatAt) this._lastBeatAt = Date.now()
      if (Date.now() - this._lastBeatAt >= HEARTBEAT_SEC * 1000) {
        this._lastBeatAt = Date.now()
        this._reportNow()
      }
    })
    audio.onSeeked(() => {
      if (this._audio !== audio) return
      this._diagDurCheck(audio)
      this._diagLog('seeked', this._diagState(audio, {
        cur: Number(audio.currentTime) || 0,
        sinceSeekMs: this._diagSeekAt ? Date.now() - this._diagSeekAt : null,
        seekTarget: this._diagSeekTarget == null ? null : this._diagSeekTarget,
      }))
      const cur = audio.currentTime || 0
      if (this._seekLanding) {
        if (this._seekLandingReached(cur, this._seekLanding)) {
          this._completeSeekLanding(audio, cur, 'seeked')
        } else {
          this._seekLanding.lastSeekAt = Date.now()
        }
        return
      }
      if (IS_IOS && this._iosResumeWaiting && this._iosStartAt > 0 &&
          cur >= this._iosStartAt - IOS_RESUME_TOL) {
        this._completeIosResume(audio, cur, this._iosStartAt)
      }
      if (IS_IOS && this._iosStartAt > 0 && cur < this._iosStartAt - 2) return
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
      const rebuildTarget = this._rebuildSeekTarget
      if (rebuildTarget != null) {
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
      if (this._dragging) return
      if (!this._userSeeked && !this.data.finished &&
          this._resumePoint > 0 && !this._resumeApplied &&
          cur < this._resumePoint - 2 && this._rebuildSeekTarget == null &&
          this._rateLandingTarget == null) {
        this._diagLog('seeked-ignored-resume-pending', this._diagState(audio, {
          cur, target: this._resumePoint,
        }))
        if (IS_IOS) this._reapplySpeedSoon(); else this._applySpeed()
        return
      }
      const lateResumeLanding = !this._userSeeked && this._resumeGaveUpTarget != null &&
        Math.abs(cur - this._resumeGaveUpTarget) <= 2
      this._rawCurrent = cur
      this._needsRateLanding = false
      this._reapplySpeedSoon()
      const nearTarget = this._resumeTarget != null && Math.abs(cur - this._resumeTarget) <= 2
      if (!this._resumeApplied && nearTarget) {
        if (this._resumeViaStartTime) {
          try { audio.startTime = 0 } catch (e) {}
          this._resumeViaStartTime = false; this._startTimeGraceUntil = 0
        }
        this._resumeApplied = true; this._resumeTarget = null; this._resumePendingConfirm = false
        if (IS_IOS && this._sessionStart != null && Number(this._sessionStart) < cur - 2) {
          this._sessionStart = Math.floor(cur)
        }
        this._diagLog('resume-seek-confirmed', this._diagState(audio, { cur, target: this._resumePoint }))
      } else if (this._resumePendingConfirm && !IS_IOS && Math.abs(cur - this._resumePoint) <= 2) {
        this._resumeApplied = true; this._resumeTarget = null; this._resumePendingConfirm = false
        this._diagLog('resume-seek-confirmed', this._diagState(audio, {
          cur, target: this._resumePoint, recovered: true,
        }))
      }
      this._seekEpoch += 1
      if (lateResumeLanding) {
        this._sessionStart = Math.floor(cur); this._resumeGaveUpTarget = null
        this._diagLog('resume-late-landing', this._diagState(audio, { cur }))
      } else if (this._sessionStart === null || this._sessionStart === undefined) {
        this._sessionStart = Math.floor(cur)
      }
      this._lastBeatAt = Date.now()
      this._applySpeed()
      this.setData({
        currentTime: cur,
        displayTime: fmt(cur),
        progressPercent: percent(cur, this.data.duration),
        seekValue: sliderSec(cur, this.data.duration),
      })
    })
    this._audio = audio
    if (IS_IOS) {
      this._diagLog('audio-ready', this._diagState(audio, { srcPath: base }))
    } else if (this._progressSettled || this._isDemoReadOnly()) {
      this._startAudioLoad(audio, url)
    } else {
      this._audioPendingUrl = url
      this._diagLog('audio-wait-src', this._diagState(audio))
    }
    if (this._retryResumePos != null) {
      const retryPos = Number(this._retryResumePos) || 0
      const retryPlay = !!this._retryResumePlay
      this._retryResumePos = null
      this._retryResumePlay = false
      this._iosRetryAutoPlay = false
      if (IS_IOS && retryPos > 0 && this._iosStartAt > 0) {
        // 批 327：iOS 初始续播/错误重试统一进入等待落位流程（静音 + 补 seek + 确认后放音）
        if (!this._resumeApplied) this._applyResume()
        this._autoResume = retryPlay
        this._autoResumeUntil = retryPlay ? Date.now() + 1500 : 0
        if (retryPlay) {
          this._wantPlay = true
          this._playWhenBaselineReady(audio, Math.floor(retryPos))
        } else {
          this.setData({ audioLoading: false, playState: 'paused' })
        }
        return
      }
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
      this._pendingTapPlay = false
      if (!this._resumeApplied) this._applyResume()
      this._wantPlay = true
      this._pendingPlay = true
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._rebuildPending = true
      this._diagLog('pending-tap-init', this._diagState(audio))
      if (IS_IOS) this._finishRebuildSettle(audio)
      else this._scheduleRebuildKick(audio, 120)
      return
    }
    this._applyResume()
  },
  /** 内部定位（仅重听）：勾掉自动续播，别让补 seek 把人拖回去。 */
  _userSeek() {
    this._pendingStartAt = 0
    this._iosStartAt = 0
    this._iosStartVerified = false
    this._cancelIosResumeWait(this._audio)
    this._iosResumeTries = 0
    this._clearPlayStallWatch()
    this._resumeApplied = true
    this._resumeTarget = null
    this._userSeeked = true
    this._resumePoint = 0
    this._resumePendingConfirm = false
    this._resumeRecoverAttempts = 0
    this._resumeRecoverExhaustedLogged = false
    this._lastResumeRecoverAt = 0
    this._resumeViaStartTime = false; this._startTimeGraceUntil = 0; this._audioPendingUrl = ''; this._resumeGaveUpTarget = null
    this._rebuildSeekTarget = null
    this._clearRebuildKickTimer()
    this._clearRebuildRetryTimers()
    this._clearRebuildSettleTimer()
    this._rateLandingTarget = null
    this._clearRateLandingTimer()
    if (this._audio) { try { this._audio.startTime = 0 } catch (e) {} }
    this._seekEpoch += 1
  },
  onTogglePlay() {
    const audio = this._audio
    this._tapSeq = (this._tapSeq || 0) + 1
    this._diagLog('tap', this._diagState(audio))
    if (!IS_IOS && !this.data.playEnabled) {
      try {
        wx.showToast({ title: '正在准备音频与进度，稍候会自动播放', icon: 'none' })
      } catch (e) {}
    }
    if (!audio) {
      if (!IS_IOS && this.data.gateState === 'degraded') {
        try { wx.showToast({ title: '正在准备播放器，请稍候', icon: 'none' }) } catch (e) {}
      }
      this._wantPlay = true
      this._pendingTapPlay = true
      this._diagLog('tap-no-audio', this._diagState(null))
      if (!this._detailLoading) this.loadDetailAndInit({ retry: true })
      return
    }
    if (this._seekLanding) {
      this._cancelSeekLanding(audio, 'tap')
      this._wantPlay = false
      this._pendingPlay = false
      this._autoResume = false
      this._autoResumeUntil = 0
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._clearPlayStallWatch()
      try { audio.pause() } catch (e) {}
      this.setData({ playing: false, playState: 'paused', audioLoading: false, canRetry: false, anomalyMsg: '' })
      return
    }
    const androidPending = !IS_IOS && this._wantPlay && !this.data.playing
    if (this._wantPlay && !androidPending) {
      this._diagLog('tap-pause', this._diagState(audio))
      this._wantPlay = false
      this._pendingPlay = false
      this._iosWaitCanplay = false
      this._clearIosWaitCanplayTimer()
      this._cancelIosResumeWait(audio)
      this._autoResume = false
      this._autoResumeUntil = 0
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._clearPlayRetryTimer()
      this._playRetryAttempts = 0
      this._clearPlayStallWatch()
      audio.pause()
      const patch = { playing: false, audioLoading: false }
      if (this.data.playState !== 'ended') patch.playState = 'paused'
      this.setData(patch)
      return
    }
    if (androidPending) this._diagLog('tap-pending-retry', this._diagState(audio))
    this._playRetryAttempts = 0
    if (this.data.playState === 'error') {
      try { wx.showToast({ title: '播放异常，正在重试', icon: 'none' }) } catch (e) {}
      this.onRetry()
      return
    }
    if (this._shouldWaitProgressBeforePlay()) {
      this._wantPlay = true
      this._deferPlayForProgress()
      return
    }
    if (this.data.playState === 'ended') {
      this._diagLog('replay-tap', this._diagState(audio))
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
        this._pendingPlay = true
        this._scheduleRebuildKick(audio, 120)
        return
      }
      if (this._rebuildSeekTarget != null) this._applyRebuildPosition(audio)
      this._playWhenBaselineReady(audio, 0)
      return
    }
    if (!this._resumeApplied && !this._rebuildPending) {
      this._applyResume()
    }
    this._userStartedPlay = true
    this._wantPlay = true
    if (this._rebuildPending) {
      this._pendingPlay = true
      this._scheduleRebuildKick(audio, 120)
      return
    }
    if (this._rebuildSeekTarget != null && !IS_IOS) {
      this._applyRebuildPosition(audio)
      this._scheduleRebuildPositionRetry(audio)
    }
    const baselineStart = this._sessionStart != null
      ? this._sessionStart
      : (this._rebuildSeekTarget != null
        ? Math.floor(this._rebuildSeekTarget)
        : (this._iosStartAt > 0 ? Math.floor(this._iosStartAt)
          : (this._resumeTarget != null ? Math.floor(this._resumeTarget) : Math.floor(audio.currentTime || 0))))
    this._playWhenBaselineReady(audio, baselineStart)
  },
  onRetry() {
    const audio = this._audio
    this._cancelIosResumeWait(audio)
    this._cancelSeekLanding(audio, 'retry')
    this._diagLog('retry-tap', this._diagState(audio, {
      retryPos: this._retryResumePos, retryPlay: !!this._retryResumePlay,
      iosRetryAutoPlay: !!this._iosRetryAutoPlay,
    }))
    if (audio && this._seekLandingRetryTarget != null) {
      const target = Number(this._seekLandingRetryTarget)
      this._seekLandingRetryTarget = null
      this._retryResumePos = null
      this._retryResumePlay = false
      this._iosRetryAutoPlay = false
      this._audioAutoRetries = 0
      this._ticketRetrying = false
      this._clearRebuildState()
      this.setData({ anomalyMsg: '', canRetry: false, playState: 'idle', audioLoading: true, playing: false })
      this._beginSeekLanding(audio, isFinite(target) ? target : 0)
      return
    }
    if (IS_IOS && audio && this._iosRetryAutoPlay &&
        this._retryResumePos != null && Number(this._retryResumePos) > 0) {
      // 批 329：iOS starttime-mismatch 重试复用同一 context，静音续播保持拉流，不重建不重下
      const target = Math.floor(Number(this._retryResumePos))
      this._retryResumePos = null
      this._retryResumePlay = false
      this._iosRetryAutoPlay = false
      this._audioAutoRetries = 0
      this._ticketRetrying = false
      this._clearRebuildState()
      this._seekLandingRetryTarget = null
      this._sessionStart = null
      this._resumeApplied = false
      this._resumeTarget = target
      this._resumePoint = target
      this._iosStartAt = target
      this._iosStartVerified = false
      this._iosResumeWaiting = false
      this._iosResumeTries = 0
      this._wantPlay = true
      this._autoResume = true
      this._autoResumeUntil = Date.now() + 1500
      this._pendingPlay = false
      this._playBeforeCanplay = false
      this._preCanplayGuardUntil = 0
      this._diagLog('ios-retry-reuse', this._diagState(audio, { target }))
      this._beginIosResumeWait(audio, target)
      this._playWhenBaselineReady(audio, target)
      return
    }
    if (audio) {
      if (this._retryResumePos == null) {
        const pos = Math.floor(Number(this._rawCurrent || audio.currentTime || 0)) || 0
        this._retryResumePos = pos
        this._retryResumePlay = !!this._wantPlay || !!this.data.playing || !!this._iosRetryAutoPlay
        this._iosRetryAutoPlay = false
      }
      audio.pause()
    }
    this._audioAutoRetries = 0
    this._ticketRetrying = false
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
    this._diagLog('speed-tap', this._diagState(this._audio, {
      rate, currentSpeed: this.data.speed, playing: !!this.data.playing,
    }))
    if (rate === this.data.speed) {
      if (!this._audio) return
      if (IS_IOS) {
        this._rebuildAudio(rate)
        return
      }
      this._needsRateLanding = true
      this._applySpeed()
      this._landRateBySeek()
      if (this.data.playing) this._scheduleRateLanding(400, true)
      return
    }
    if (IS_IOS) {
      this.setData({ speed: rate })
      if (this._audio) {
        this._rebuildAudio(rate)
        return
      }
      this._setDesiredSpeed(rate)
      return
    }
    this._reportNow(true)
    this.setData({ speed: rate })
    this._setDesiredSpeed(rate)
    if (!this._audio) return
    if (this.data.playing) {
      this._reapplySpeedSoon()
      this._scheduleRateLanding(400, true)
    }
  },
  onSeekCancel() {
    if (this._dragging) this._cancelDrag()
  },
  onSeekChanging(e) {
    const audio = this._audio
    const raw = Number(e.detail && e.detail.value)
    if (!audio || !isFinite(raw)) return
    const limit = this._seekLimit()
    const v = Math.max(0, Math.min(raw, limit))
    if (!this._dragging) {
      this._dragging = true
      this._dragPausedPlay = !!(this._wantPlay || this.data.playing)
      this._diagLog('seek-drag-start', this._diagState(audio, {
        target: v, limit, pausedPlay: this._dragPausedPlay,
      }))
      this._cancelSeekLanding(audio, 'drag-start')
      this._cancelIosResumeWait(audio)
      this._iosStartAt = 0
      this._iosStartVerified = false
      this._iosWaitCanplay = false
      this._clearIosWaitCanplayTimer()
      this._clearPlayStallWatch()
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
      this._reportNow(true)
      this._ignorePauseUntil = Math.max(Number(this._ignorePauseUntil) || 0, Date.now() + 800)
      this._dragKeptPlaying = false
      this._dragMuted = false
      if (IS_IOS && this._dragPausedPlay) {
        // iOS：拖动期间保持静音续播，避免暂停后再 seek 触发假 seeked/被吞；松手时仍在播放态直接 seek
        this._dragKeptPlaying = true
        this._dragMuted = true
        this._wantPlay = true
        try { audio.volume = 0 } catch (e) {}
      } else {
        this._wantPlay = false
        if (this._dragPausedPlay) audio.pause()
      }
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
    const wasPlaying = !!(this._wantPlay || this.data.playing || this._dragPausedPlay)
    const limit = this._seekLimit()
    let target = Number(e.detail && e.detail.value)
    if (!isFinite(target)) target = 0
    target = Math.max(0, Math.min(target, limit))
    target = Math.floor(target)
    this._diagLog('seek-commit', this._diagState(audio, {
      target, shouldPlay: true, wasDragging, wasPlaying, limit,
    }))
    this._dragging = false
    this._dragPausedPlay = false
    this._dragKeptPlaying = false
    this._dragMuted = false
    this._clearPlayStallWatch()
    this._pendingPlay = false
    this._autoResume = false
    this._autoResumeUntil = 0
    this._rebuildPending = false
    if (!audio) {
      this.setData({ dragging: false, dragHint: '', dragHintPercent: 0 })
      return
    }
    if (!wasDragging) {
      this._clearRateLandingTimer()
      this._rateLandingTarget = null
      this._reportNow(true)
    }
    this._flushPendingEndReport()
    this._rawCurrent = target
    this._sessionStart = this._sessionStart == null
      ? target
      : Math.min(Number(this._sessionStart) || 0, target)
    this._lastBeatAt = Date.now()
    this._beginSeekLanding(audio, target, wasPlaying)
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
    this._diagLog('baseline-send', this._diagState(null, { startSec }))
    let p
    try {
      p = Promise.resolve(api.reportProgress(
        childId, bookId, startSec, startSec, { showError: false }
      )).then(() => {
        this._diagLog('baseline-ok', this._diagState(null, { startSec }))
        return true
      }).catch(() => {
        this._baselineSent = false
        this._diagLog('baseline-fail', this._diagState(null, { startSec }))
        return false
      }).then((ok) => {
        if (this._baselineInFlight === p) this._baselineInFlight = null
        return ok
      })
    } catch (e) {
      this._baselineSent = false
      this._diagLog('baseline-throw', this._diagState(null, {
        startSec, msg: (e && e.message) || String(e),
      }))
      return Promise.resolve(false)
    }
    this._baselineInFlight = p
    return p
  },
  /** 起播闸：两端同栈起播并并行发基线（iOS 等网络回调再 play 会偶发被吞），失败暂停报错。 */
  _playWhenBaselineReady(audio, startOverride) {
    if (this._unloaded || this._audio !== audio) return
    if (!this._wantPlay) return
    this._diagLog('gate', this._diagState(audio, { startOverride }))
    if (!IS_IOS && this._audioPendingUrl && !this._gateLoadPendingUrl(audio)) {
      this._deferPlayForProgress()
      return
    }
    if (this._shouldWaitProgressBeforePlay()) {
      this._deferPlayForProgress()
      return
    }
    if (this._isDemoReadOnly()) {
      this._startAudioPlay(audio)
      return
    }
    if (this._baselineSent && !this._baselineInFlight) {
      this._startAudioPlay(audio)
      return
    }
    const baselinePromise = this._sendBaseline(startOverride)
    this._startAudioPlay(audio)
    Promise.resolve(baselinePromise).then((ok) => {
      if (this._unloaded || this._audio !== audio) return
      this._diagLog('baseline-result', this._diagState(audio, { ok: !!ok }))
      if (!ok) {
        const iosResumeTarget = IS_IOS ? (Number(this._iosStartAt) || 0) : 0
        const seekLanding = this._seekLanding
        const seekLandingTarget = seekLanding
          ? Math.floor(Number(seekLanding.target) || 0)
          : -1
        this._cancelIosResumeWait(audio)
        this._cancelSeekLanding(audio, 'baseline-fail')
        this._iosStartAt = 0
        this._iosStartVerified = false
        this._wantPlay = false
        this._pendingPlay = false
        this._autoResume = false
        this._autoResumeUntil = 0
        this._playBeforeCanplay = false
        this._preCanplayGuardUntil = 0
        this._clearPlayRetryTimer()
        this._playRetryAttempts = 0
        if (this._retryResumePos == null) {
          this._retryResumePos = seekLandingTarget >= 0
            ? seekLandingTarget
            : (iosResumeTarget > 0
              ? Math.floor(iosResumeTarget)
              : (Math.floor(Number(this._rawCurrent || audio.currentTime || 0)) || 0))
          this._retryResumePlay = true
        }
        if (seekLandingTarget >= 0) this._seekLandingRetryTarget = seekLandingTarget
        this.setData({
          playing: false,
          playState: 'error',
          canRetry: true,
          audioLoading: false,
          anomalyMsg: '进度初始化失败，请重试或返回',
        })
        try { audio.pause() } catch (e) { /* 基线失败兜底暂停 */ }
        return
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
    if (this._isDemoReadOnly()) return null
    const baseStart = pinned
      ? Math.max(0, Math.floor(Number(pinned.sessionStart) || 0))
      : (startOverride != null
        ? Math.max(0, Math.floor(Number(startOverride) || 0))
        : this._sessionStart)
    if (!childId || baseStart === null || baseStart === undefined) return null
    let position = pinned
      ? Math.max(0, Math.floor(Number(pinned.position) || 0))
      : (endPosOverride != null
        ? Math.floor(endPosOverride)
        : Math.floor(audio.currentTime || 0))
    const dur = Number(this.data.duration) || 0
    if (this.data.durationKnown && dur > 0) position = Math.min(position, Math.floor(dur))
    const sessionStart = baseStart
    if (position <= sessionStart) return null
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
    this._lastBeatAt = Date.now()
    const epoch = this._seekEpoch
    this._diagLog('report-send', { seq, position, sessionStart, epoch, sync: !!sync })
    const done = (res) => {
      settle()
      this._diagLog('report-ok', {
        seq, position, sessionStart,
        coverage: res && res.coverage_percent, finished: !!(res && res.finished),
        justFinished: !!(res && res.just_finished),
      })
      if (pinned) {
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
        const curStart = Number(this._sessionStart)
        if (!isFinite(curStart) || position > curStart) this._sessionStart = position
      }
      if (!res || this._unloaded) return
      this._pruneReportRetryQueue(sessionStart, position)
      if (seq < this._reportAppliedSeq) return
      this._reportAppliedSeq = seq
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
      this._diagLog('report-fail', {
        seq, position, sessionStart,
        statusCode: err && err.statusCode,
        errorCode: err && err.errorCode,
        msg: (err && err.message) || '',
      })
      if (this._unloaded) return
      if (err && (err.demoScope || err.errorCode === 'demo_scope')) {
        this.setData({ demoScopeBlocked: true, progressLoadFailed: false })
        return
      }
      if (err && err.statusCode === 429) {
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
  onDictInput(e) {
    this.setData({ dictWord: e.detail.value })
  },
  async onDictSearch() {
    const w = (this.data.dictWord || '').trim()
    if (!w) {
      wx.showToast({ title: '先输入要查的单词', icon: 'none' })
      return
    }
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
