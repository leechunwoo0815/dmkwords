// pages/reading-pkg/reader/reader.js — 音频播放器（WM6 防刷心跳链路）
// 协议（PRD R-151）：每 10 秒心跳上报；暂停/seek/退出/切倍速/结束时立即上报。
// 客户端如实上报连续段区间 [session_start, position]；seek 段由服务端区间并集排除。
//
// 2026-10-30 播放器重做（甲方验收退回「进度条、时长、进度显示不对」）：
//   · 时长唯一真源 = 后端 `books.audio_duration_seconds`（详情接口的 audio_duration）。
//     iOS 的 InnerAudioContext.duration 对部分 MP3 恒为 0，不能当总时长用；
//   · 三个入口（书详情/首页/书架）都只传 book_id ⇒ **进页必拉详情**，不再靠入口对象；
//   · 时长未知时显示 `--:--`，进度条只读；
//   · 状态机 idle/loading/playing/paused/ended/error，结束可重听、失败可重试；
//   · 进度条只读（2026-11-03 甲方裁定：禁用拖动与 ±15s，只保留播放/暂停/倍速），
//     避免手动 seek 制造"覆盖 81.5% 但播放头 24s"的错位；
//   · 续播点 = 已覆盖最远点（后端 resume_position；旧后端回退 max(last_position, coverage)）。
const api = require('../../../utils/api')
const media = require('../../../utils/media')
const mediaTicket = require('../../../utils/media-ticket')
const { loadConfigs, getConfigs } = require('../../../utils/configs')
const session = require('../../../utils/session')
const { endPosition } = require('../../../utils/playback')

const HEARTBEAT_SEC = 10
// 批 292（P0-01）：音频错误自动换票重建上限——每页会话只自动重建 1 次（与 S602 一致）。
// 永久性 404/403/会员失效下不再无限 ensure(true)→_initAudio() 循环，停在错误态可手动重试。
const MAX_AUDIO_AUTO_RETRIES = 1
// 2026-11-29（甲方真机）：与管理端试听的倍速口径统一为 0.5~2，逐档 0.5/0.75/1/1.25/1.5/2。
// 原先最小档是 0.75，而管理端试听走浏览器原生菜单（含 0.5），两边对不上。
const SPEEDS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0]

// 2026-12-02（甲方 iPhone 真机：六档全无效，开发者工具正常）：
// iOS 的 InnerAudioContext 只在**装载 source 之前**读取 playbackRate，之后再写（含播放中改）
// 一律被忽略——这正是"模拟器有倍速、真机没有"的根因。所以在 iOS 上切档必须**重建播放器**：
// 销毁 → 用新速率（先于 src）重建 → seek 回原位置 → 需要时续播。
function detectIOS() {
  try {
    const info = wx.getDeviceInfo ? wx.getDeviceInfo() : wx.getSystemInfoSync()
    return String((info && info.platform) || '').toLowerCase() === 'ios'
  } catch (e) {
    return false
  }
}
const IS_IOS = detectIOS()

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
  },

  async onLoad(options) {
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
    this.setData({
      book,
      bookId: book.id || null,
      childId: session.resolveChildId(options),
      childName: options.child_name ? decodeURIComponent(options.child_name) : '',
    })
    this._applyDuration(book.audio_duration)
    this._sessionStart = null
    this._pendingEndReport = null
    this._lastBeatAt = 0
    this._finishPrompted = false // B1：同一次会话只弹一次完播引导（onLoad 重置）
    this._audio = null
    this._audioAutoRetries = 0
    this._ticketRetrying = false
    this._resumeApplied = false
    this._resumeAttempts = 0
    this._resumeTarget = null
    this._reporting = false
    this._seekEpoch = 0
    this._rawCurrent = 0
    this._pendingSeek = null   // 2026-12-02：iOS 重建播放器后要 seek 回的位置
    this._pendingPlay = false  // 重建后是否自动续播：按 _wantPlay 意图恢复
    this._wantPlay = false     // 用户播放意图（批 294：重建间隙不被系统回调覆盖）
    this._rebuildPending = false // iOS 重建尚未落位（期间不提前起播）
    this._rebuildSeekTarget = null // 重建回位 seek：不重置会话起点（失败仍可补报）
    this._rebuildSettleTimer = null
    this._desiredSpeed = 1.0   // iOS 倍速真实生效点：见 _applySpeed
    this._speedDirty = false
    this._speedRetryAt = 0
    this._speedTimers = []
    this._needsRateLanding = false // Android 当前速率是否还待一次 seek 落地
    // 2026-12-08（Redmi Turbo 5 Max / 微信 8.0.80）：Android 的速率只在一次 seek 之后
    // 才真正应用到解码器，切档必须借微 seek 落地；`_rateLandingTarget` 记录这类内部 seek
    // 的目标位置（onSeeked 按位置±0.5s 识别，避免把丢弃的落地 seek 误当成用户定位）。
    this._rateLandingTarget = null
    this._rateLandingTimer = null
    this._dragging = false        // 拖动进度条中：屏蔽晚到回调改写滑块
    this._dragPausedPlay = false  // 拖动前是否在播（松手后恢复）
    this._setAudioOption()
    // 三个入口都只带 book_id ⇒ 详情必拉（音频地址/时长/书名都从详情补全）
    this.loadDetailAndInit()
    this.loadProgress()
    const { configs } = await loadConfigs()
    if (this._unloaded) return // 批 287：await 期间已退出页面，不再写状态
    this.setData({ cfg: configs })
  },

  onUnload() {
    this._unloaded = true // 批 287：异步详情/进度续体回来后不得再建音频或写已卸载页
    this._reportNow(true)
    this._clearSpeedTimers()
    this._clearRateLandingTimer()
    this._clearRebuildSettleTimer()
    this._wantPlay = false
    if (this._audio) {
      const audio = this._audio
      this._audio = null
      this._detachAudio(audio)
      try { audio.destroy() } catch (e) { /* 老基础库无 destroy：忽略 */ }
    }
  },

  onHide() {
    this._reportNow(true)
  },

  // 锁屏/切后台回来后系统可能把 playbackRate 打回 1.0，且不一定再触发 onPlay——
  // 回前台统一补一次（甲方真机：锁屏再打开倍速"突然生效"，之后再点又失效）。
  onShow() {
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
  // 历史（每一版的判据都要一起看，别把旧结论当废话）：
  //   · 2026-11-03 iPhone：点倍速没反应、锁屏回来突然生效 → 记住目标值，在
  //     canplay/play/seeked/回前台反复重设；
  //   · 2026-12-02 iPhone 六档全无效 → iOS 只在**装载 source 之前**读速率，切档改为
  //     "销毁 → 用新速率重建 → seek 回原位"（见 _rebuildAudio）；
  //   · 2026-12-08 Redmi Turbo 5 Max / 微信 8.0.80 四条观察：
  //     ① 新书第一次听无效 ② 听过的书有效 ③ 有的书怎么都无效 ④ 暂停后换档无效。
  //     能同时解释四条的机制：写入 playbackRate 的**读回值会立刻变成目标值（读回撒谎），
  //     但 Android 解码器只在下一次 seek 后应用新速率**——进页发生续播 seek 的书有效，
  //     从没 seek 过的书永远原速。旧实现拿读回值当判据，既看不出没生效，还会误报
  //     「当前机型暂不支持倍速」并停止补写（把最后一层补救也关掉）。
  //   本版修法：切档/起播/回前台后主动做一次极小 seek（±10ms）让速率落地；读回只写日志。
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

  _clearRebuildSettleTimer() {
    if (this._rebuildSettleTimer) {
      clearTimeout(this._rebuildSettleTimer)
      this._rebuildSettleTimer = null
    }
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

  async loadDetailAndInit() {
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
    this._initAudio()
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
    if (!this._dragging) patch.seekValue = Math.min(Math.floor(c), max)
    this.setData(patch)
  },

  async loadProgress() {
    const { bookId, childId } = this.data
    if (!childId || !bookId) return
    try {
      const p = await api.getProgress(bookId, childId)
      if (this._unloaded) return
      // 续播点：后端 resume_position = max(last_position, 已覆盖最远点)；
      // 旧后端没有该字段时回退 max(last_position, coverage_seconds)——历史拖动只推进
      // 覆盖、不推进 last_position，按 last_position 会出现"显示 81.5%、点进去 0:24"。
      const resume = Number(
        p.resume_position != null
          ? p.resume_position
          : Math.max(p.last_position || 0, p.coverage_seconds || 0)
      ) || 0
      this.setData({
        // 2026-12-02：展示层双保险——服务端已把覆盖率钳到 100，前端再钳一次
        coveragePercent: Math.min(100, Number(p.coverage_percent) || 0),
        finished: !!p.finished,
        lastPosition: resume,
        progressLoadFailed: false,
        demoScopeBlocked: false,
      })
      // 拖动上限先吃进历史续播点（听过的书一进来就能拖回 0~最远点）
      this._syncSeekRange(this.data.currentTime)
      this._applyResume()
    } catch (e) {
      if (this._unloaded) return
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
    }
  },

  onRetryProgress() {
    if (this.data.demoScopeBlocked) return
    // P1-03：完播上报失败 → 先用缓存的结束位置补报，成功后再刷新进度
    if (this._pendingEndReport != null) {
      const pendingEnd = this._pendingEndReport
      this._reportNow(true, pendingEnd).then((res) => {
        if (!res) return
        this._pendingEndReport = null
        this.setData({ progressLoadFailed: false })
        this.loadProgress()
      })
      return
    }
    if (!this.data.progressLoadFailed) return
    this.loadProgress()
  },

  _applyResume() {
    // 有历史进度则从 last_position 续播（onCanplay / 实例建成 / 按下播放 三处触发，防基础库时序差异）
    // R6（插修7）：已读完的书不续播——last_position≈99% 时点播放只剩几秒
    // "一闪而过伪音"，还需二次点击才从头；"再次阅读"应从头开始，续播仅服务未读完的书
    if (this._dragging) return // 用户正在拖（或刚拖完还没落位）：别把播放头抢回历史续播点
    const { lastPosition, finished, duration, durationKnown } = this.data
    if (lastPosition <= 0 || finished || !this._audio || this._resumeApplied) return
    // 续播点贴尾（≤3 秒）视同读完：seek 过去会立刻 ended，体验像"点了没反应"
    if (durationKnown && lastPosition >= duration - 3) return
    // 音频未就绪时 seek 会被播放器丢弃（2026-10-30 模拟器实证：currentTime 仍从 0 走）——
    // 所以这里**不置 _resumeApplied**，由 onSeeked 确认落点后才算完成；
    // 未确认就等 canplay/onPlay 再补，最多 4 次，避免用户反复拖动时刷屏。
    if ((this._resumeAttempts || 0) >= 4) return
    this._resumeAttempts = (this._resumeAttempts || 0) + 1
    this._resumeTarget = lastPosition
    this._audio.seek(lastPosition)
    this._rawCurrent = lastPosition
    this.setData({
      currentTime: lastPosition,
      displayTime: fmt(lastPosition),
      progressPercent: percent(lastPosition, duration),
      seekValue: Math.floor(lastPosition),
    })
  },

  /**
   * 2026-12-02（iOS 真机）：重建播放器后的"落位 + 续播"。
   * canplay 时先 seek 回切换前的位置；seek 落定由 onSeeked 续播，另给 400ms 兜底
   * （部分基础库 seek 后不回调 onSeeked，否则家长看到"点了倍速就静音了"）。
   */
  _applyPendingStart(audio) {
    if (this._audio !== audio) return
    if (this._pendingSeek !== null) {
      const target = this._pendingSeek
      this._pendingSeek = null
      this._rebuildSeekTarget = target
      audio.seek(target)
      this._rawCurrent = target
      this.setData({
        currentTime: target,
        displayTime: fmt(target),
        progressPercent: percent(target, this.data.duration),
        seekValue: Math.floor(target),
      })
      this._clearRebuildSettleTimer()
      this._rebuildSettleTimer = setTimeout(() => {
        this._rebuildSettleTimer = null
        if (this._audio === audio) this._finishRebuildSettle(audio)
      }, 400)
      return
    }
    if (this._rebuildSeekTarget != null) return // 回位 seek 在途：重复 canplay 不提前起播
    this._finishRebuildSettle(audio)
  },

  _finishRebuildSettle(audio) {
    if (this._audio !== audio) return
    this._clearRebuildSettleTimer()
    this._rebuildPending = false
    const shouldPlay = !!this._pendingPlay && !!this._wantPlay
    this._pendingPlay = false
    if (shouldPlay) audio.play()
  },

  /**
   * iOS 切倍速的唯一可靠路径：销毁旧 context，用新速率（先于 src）重建，再 seek 回原位。
   * 播放中切换会有约 0.3~0.5s 的重连间隙，换来的是速率**真的生效**（旧实现写 playbackRate
   * 被 iOS 静默忽略，读回值却"看起来正确"，连自检都骗过）。
   */
  _rebuildAudio(rate) {
    const audio = this._audio
    const wasEnded = this.data.playState === 'ended'
    const rawPos = Number(this._rawCurrent || (audio && audio.currentTime) || 0)
    const pos = isFinite(rawPos) && rawPos > 0 ? Math.floor(rawPos) : 0
    const prevResumeApplied = !!this._resumeApplied
    const shouldPlay = !!(this._wantPlay || this.data.playState === 'playing' || this.data.playing)
    this._reportNow(true) // 切换前把已听区间落账；失败保留旧起点，由下一次心跳补报
    this._desiredSpeed = rate
    this._speedDirty = rate !== 1.0
    this._needsRateLanding = false
    if (audio) {
      // 旧 context 的回调会在销毁后补发：全量摘空后再销毁，避免扰动新实例
      this._detachAudio(audio)
      try { audio.destroy() } catch (e) { /* 老基础库无 destroy：忽略 */ }
    }
    this._audio = null
    // 位置未知（进度尚未返回）且此前未完成续播：不锁死续播，留给 loadProgress/onCanplay
    this._resumeApplied = wasEnded ? true : (prevResumeApplied || pos > 0)
    this._wantPlay = shouldPlay
    this._rebuildPending = true
    this._rebuildSeekTarget = null
    this._pendingSeek = (!wasEnded && pos > 0) ? pos : null
    this._pendingPlay = shouldPlay
    this._rateLandingTarget = null
    this._clearRateLandingTimer()
    this._clearSpeedTimers()
    this._clearRebuildSettleTimer()
    this._initAudio()
    // 已播完（ended）切倍速：新 context 不停在尾部、不覆盖 ended 语义；等用户点 ↻ 从头重听
    if (wasEnded && this._audio && this.data.playState === 'loading') {
      this.setData({ audioLoading: false, playState: 'ended' })
    }
  },

  _initAudio() {
    const { book, childId } = this.data
    if (this._unloaded) return // 已退出页面：不再创建音频实例
    // 2026-12-09 批 262：音频 URL 用 10 分钟媒体短票（取不到回退长期 token）
    // E-20260909-02：防重复实例——二次 init 前先销毁旧 context（防双实例双上报）
    if (this._audio) {
      const old = this._audio
      this._audio = null
      this._detachAudio(old)
      try { old.destroy() } catch (e) { /* 老基础库无 destroy：忽略 */ }
    }
    this._rateLandingTarget = null
    this._clearRateLandingTimer()
    this._clearRebuildSettleTimer()
    this._rebuildSeekTarget = null
    if (!book || !book.audio_url) {
      this.setData({
        playState: 'error',
        canRetry: true,
        anomalyMsg: '这本书暂时没有可播放的音频，请联系馆员',
      })
      return
    }
    if (!childId) {
      // 批 287：原实现拼出 child_id=null 请求音频 → 后端 403 只显示通用错误码
      this.setData({
        playState: 'error',
        canRetry: false,
        anomalyMsg: '请先选择孩子后再播放',
      })
      return
    }
    this.setData({ audioLoading: true, playState: 'loading', anomalyMsg: '', canRetry: false })
    const base = book.audio_url.split('?')[0]
    // E-20260909-02（媒体消费点断链族 §六十二同族新案）：C-13 收口后音频流
    // child_id 必填（会员门禁上下文）——漏拼即全量 403「缺少 child_id」，
    // 插修 15 后端加必填参数时未枚举到此消费端，音频自该批起全量哑火
    // v=2：2026-11-03 把 6 个 5–6 秒占位音频换成 90 秒静音——同一路径会被
    // InnerAudioContext/客户端缓存旧文件，加版本参数强制换 URL。
    const ticketQuery = mediaTicket.authQuery()
    const url = `${base}?child_id=${childId}${ticketQuery ? `&${ticketQuery}` : ''}&v=2`
    const audio = wx.createInnerAudioContext()
    // **顺序是判据**（2026-12-02 iOS 真机）：playbackRate 必须在 src 之前——
    // iOS 在装载 source 时读取速率，src 之后再写会被静默忽略（开发者工具不复现）。
    audio.playbackRate = this._desiredSpeed || this.data.speed || 1.0
    audio.volume = 1.0
    audio.obeyMuteSwitch = false
    audio.src = url

    // 2026-11-29：seek 与缓冲恢复同样会把 playbackRate 打回 1.0（原实现只在 canplay/play/回前台补），
    // 这是"点了倍速、播一会儿又变回原速"的另一半根因。
    // 批 293（P3-01）：`onSeeked`/`onWaiting` 原各有两处注册 → 合并为单一回调（见下方）。
    audio.onCanplay(() => {
      if (this._audio !== audio) return
      const ad = Number(audio.duration)
      if (!this.data.durationKnown && ad > 0 && isFinite(ad)) this._applyDuration(ad)
      this.setData({ audioLoading: false })
      if (this.data.playState === 'loading') this.setData({ playState: 'idle' })
      this._applySpeed()
      this._applyPendingStart(audio)
      this._applyResume()
    })
    audio.onWaiting(() => {
      if (this._audio !== audio) return
      // 批 293（P3-01）：合并原两处 onWaiting——缓冲恢复重设倍速 + 用户想听时显示加载中
      this._reapplySpeedSoon()
      // 只有"用户想听"时才算加载中；暂停时的缓冲不打断 UI
      if (this.data.playState === 'playing' || this.data.playState === 'loading') {
        this.setData({ audioLoading: true })
      }
    })
    audio.onPlay(() => {
      if (this._audio !== audio) return
      this._wantPlay = true
      // P1-03（2026-12-09 专家审计）：只有"从头重播"或"尚无起点"才重设 sessionStart。
      // 原实现无条件按 currentTime 重设——暂停上报失败后一续播，[10,20] 这段就被永久抹掉。
      // 普通暂停续播必须保留旧起点，让下一次心跳把失败区间 + 新播放区间一起补上。
      if (this._pendingEndReport != null) {
        const pendingEnd = this._pendingEndReport
        this._pendingEndReport = null
        this._reportNow(true, pendingEnd, false)
      }
      if (this._sessionStart === null || this.data.playState === 'ended') {
        this._sessionStart = Math.floor(audio.currentTime || 0)
      }
      this.setData({ playing: true, playState: 'playing', audioLoading: false, canRetry: false })
      // iOS：倍速必须等真正起播后再设（创建/暂停时写入常被忽略），且要连拍几次
      this._reapplySpeedSoon()
      // Android：暂停态换档后系统会按默认速率起播 → 起播 250ms 后再借一次 seek 落地
      this._scheduleRateLanding(250)
      // 起播后再补一次续播：iOS 的 canplay 常在 play 之后才到，之前那次 seek 会被丢弃
      if (!this._resumeApplied) this._applyResume()
    })
    audio.onPause(() => {
      if (this._audio !== audio) return
      this._wantPlay = false
      this._reportNow()
      this.setData({ playing: false, playState: 'paused' })
    })
    audio.onStop(() => {
      if (this._audio !== audio) return
      this._wantPlay = false
      this._reportNow()
      this.setData({ playing: false, playState: 'paused' })
    })
    audio.onEnded(() => {
      if (this._audio !== audio) return
      this._wantPlay = false
      // 播放结束 currentTime 已归零，_reportNow 会因 position<=sessionStart 跳过，
      // 最后一段永远丢失（4 秒音频只记到 3 秒，95% 完播判定失败）——用总时长兜底
      //
      // **2026-11-29 修正（专家复审 R7 / 任务书 B4-1）**：原先一律用 total 兜底，
      // 于是"后端登记时长 100s、实际音频 59.9s"时上报 100s → 覆盖率 100% → 误解锁 Quiz/打卡。
      // 现在以 `onTimeUpdate` 记录的**最后有效播放位置**为准，并以上限（总时长）截断：
      //   · 音频播完（真实时长=登记时长）→ 末位约等于 total → 行为不变；
      //   · 音频比登记时长短 → 末位如实反映，不会被虚报成 100%；
      //   · 从未收到过位置（极端兜底）→ 仍回退 total，保住"末段不丢"的原修法。
      // 2026-12-07（甲方报障：听完还差一秒、已覆盖 97.3%–97.6%）：
      // 根因是只用最后一次 timeupdate 的**整秒**位置，通常比总时长少约 1 秒。
      // 现在以真实音频结束为准；与登记时长差 ≤2 秒（整秒取整/元数据误差）直接记满；
      // 真实音频明显短于登记时长（如 60s vs 178s）仍如实上报 60s，不虚报 100%。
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
        seekValue: endSec,
        seekMax: Math.max(this.data.seekMax || 0, endSec),
      })
      if (this._sessionStart !== null && endPos > this._sessionStart) {
        // E-20260830-11：上报成功后再刷新 UI，避免 loadProgress 竞态拿到旧值
        // P1-03（2026-12-09 专家审计）：完播走统一上报口（带结束位置）；失败不推进游标、
        // 保留 _pendingEndReport 供顶部「进度未同步 · 点此重试」补报，不再空 catch 吞掉。
        this._reportNow(true, endPos).then(async (res) => {
          if (!res) {
            this._pendingEndReport = endPos
            this.setData({ progressLoadFailed: true })
            wx.showToast({ title: '进度上报失败，点顶部重试', icon: 'none' })
            return
          }
          await this.loadProgress()
            // B1（插修5）：完播即时引导测验——以 loadProgress 后的 finished 为准
            //（心跳跨阈值时 finished 已置 1，onEnded 只是常见触发点之一；
            // report 响应的 just_finished 只在跃迁那次返回，不消费它以覆盖全路径）
            if (!this.data.finished || this._finishPrompted) return
            // R2（插修6）测验状态门控（用户裁定 2026-09-04）："测验没通过、次数
            // 小于 3 次，读完就应该弹提示引导"。后端语义实测（growth/service.py
            // get_quiz）：locked=未读完 / passed=已通过（WordsLedger 入账）/
            // failed=次数已用尽 / available=可测——仅 available 弹；
            // passed 不弹（孩子已过关）、failed 不弹（无意义）
            try {
              const q = await api.getQuiz(this.data.bookId, this.data.childId)
              if (q.status !== 'available') return
              this._finishPrompted = true // 会话内防重复轰炸（跨会话 onLoad 重置，可再弹）
              // U3（插修8）：文案与详情页徽章语气统一（儿童激励口径）
              // WM14-A（Q5 裁决）：完读弹窗主职是测验转化（词数入账核心漏斗）——
              // 保持两键「去测验/先不」，不塞晒成就（wx.showModal 仅两键，塞进去
              // 会与去测验互斥且吃掉"稍后再说"语义）。晒卡入口 = quiz-result 结果页
              // 按钮 + 阅读护照「我的成就」+ 阅读圈页顶
              wx.showModal({
                title: '已读完！',
                content: `太棒了，读完啦！要不要挑战一下阅读小挑战？还剩 ${q.attempts_left} 次机会`,
                confirmText: '去挑战',
                cancelText: '先不',
                success: (r) => {
                  if (r.confirm) {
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
      this._wantPlay = false
      // R3（插修 16）：403（无收听权限）与真加载失败区分提示——预检端点
      // 是主防线（book-detail onPlay），此处兜底直链进入场景。
      // 2026-10-29：把微信错误码显示出来，方便定位"能请求 200 但播放器不响"。
      const code = err && err.errCode !== undefined ? err.errCode : ''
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
      // 批 290B（P1-11 / S602）：音频 401/票据过期时原实现点重试仍用旧票——
      // 这里强制换新短票，成功后自动重建一次音频。
      // 批 292（P0-01）：自动换票重建有硬上限（每页最多 1 次）+ 延迟，永久错误下不再
      // 无限 ensure(true)→_initAudio() 循环；用户仍可点「重试」手动重新走一遍链路。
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
      if (!this.data.durationKnown) {
        const ad = Number(audio.duration)
        if (ad > 0 && isFinite(ad)) this._applyDuration(ad)
      }
      const sec = Math.floor(cur)
      const patch = {
        currentTime: cur,
        displayTime: fmt(cur),
        progressPercent: percent(cur, this.data.duration),
        seekValue: sec,
      }
      // 已听最远点 = 拖动上限，只增不减（历史续播点由 loadProgress 先写进来）
      if (sec > (this.data.seekMax || 0)) {
        patch.seekMax = sec
        patch.seekEnabled = !!this.data.durationKnown && sec >= 1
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
      // 批 293（P3-01）：合并原两处 onSeeked（重复注册会重复执行/维护两套语义）：
      // ① iOS 重建后 seek 落定续播；② 游标/续播确认/拖动/倍速落地。
      // 批 294：区分“倍速落地 seek / 重建回位 seek / 普通定位 seek”，前两者不得重置会话起点。
      const cur = audio.currentTime || 0
      this._rawCurrent = cur
      // 2026-12-08：倍速落地用的微 seek（±10ms）不是用户定位——不推进上报游标、
      // 不算续播确认（否则会把"续播没落定"误判成已完成）。
      const landing = this._rateLandingTarget
      this._rateLandingTarget = null
      if (landing != null && Math.abs(cur - landing) <= 0.5) {
        this._needsRateLanding = false
        this._applySpeed()
        if (!this._dragging) {
          this.setData({
            currentTime: cur,
            displayTime: fmt(cur),
            progressPercent: percent(cur, this.data.duration),
            seekValue: Math.floor(cur),
          })
        }
        return
      }
      // iOS 重建回位 seek：只恢复 UI/续播，不重置 _sessionStart / _seekEpoch——
      // 上报成功由 _reportNow 的 epoch 守卫推进起点；上报失败保留旧起点，下次心跳补报。
      const rebuildTarget = this._rebuildSeekTarget
      if (rebuildTarget != null && Math.abs(cur - rebuildTarget) <= 0.5) {
        this._rebuildSeekTarget = null
        this._finishRebuildSettle(audio)
        this._applySpeed()
        if (!this._dragging) {
          this.setData({
            currentTime: cur,
            displayTime: fmt(cur),
            progressPercent: percent(cur, this.data.duration),
            seekValue: Math.floor(cur),
          })
        }
        return
      }
      // 任何普通 seek 落定后系统已应用当前播放速率，视为落地完成
      this._needsRateLanding = false
      // 2026-11-29：seek 后重设倍速并连拍（原第一处 onSeeked 的行为）
      this._reapplySpeedSoon()
      // 拖动中：晚到的 seek 回调不许改写滑块位置（松手后由 onSeekChange 统一落位）
      if (this._dragging) return
      // 续播只有**真的落在 last_position 附近**才算完成——音频未就绪时 seek 会被丢弃，
      // 不能凭"调用过 seek"就认账（否则 canplay/onPlay 的补 seek 全被跳过，用户永远从头听）
      if (!this._resumeApplied && this._resumeTarget != null && Math.abs(cur - this._resumeTarget) <= 2) {
        this._resumeApplied = true
        this._resumeTarget = null
      }
      this._seekEpoch += 1
      this._sessionStart = Math.floor(cur)
      this._lastBeatAt = Date.now()
      // 部分基础库 seek 后把 playbackRate 重置为 1.0（续播/重听都会 seek）
      this._applySpeed()
      this.setData({
        currentTime: cur,
        displayTime: fmt(cur),
        progressPercent: percent(cur, this.data.duration),
        seekValue: Math.floor(cur),
      })
    })
    this._audio = audio
    // 进度可能比音频实例先到（进度接口与详情接口竞态）：实例一建好就补一次续播。
    // 只有 canplay 才续播是不够的——iOS 上 canplay 往往要等用户按下播放才触发，
    // 那一下已经从头出声了（甲方报障「进去点播放还是从头」的根因）。
    this._applyResume()
  },

  /** 内部定位（仅重听）：勾掉自动续播，别让补 seek 把人拖回去。 */
  _userSeek() {
    this._resumeApplied = true
    this._resumeTarget = null
    this._rebuildSeekTarget = null
    this._rateLandingTarget = null
    this._seekEpoch += 1
  },

  onTogglePlay() {
    const audio = this._audio
    // 详情失败/音频缺失时：点播放键 = 重试整条链路
    if (!audio) {
      this.loadDetailAndInit()
      return
    }
    // 批 294：以显式播放意图为准（重建间隙 data.playing 可能滞后于用户操作）
    if (this._wantPlay) {
      this._wantPlay = false
      this._pendingPlay = false // 重建尚未落位时点暂停：取消自动续播
      audio.pause()
      return
    }
    // 播完再点 = 从头重听（微信 ended 后 play 本身会回 0，这里显式对齐 UI）
    // 批 290A（P0-09 / S606）：必须在 seek(0) 之前先用**旧起点**补报 `_pendingEndReport`——
    // seek(0) 触发的 onSeeked 会把 `_sessionStart` 重置成 0，若留到 onPlay 再报，
    // 旧末段会被上报成 [0,178]，把未听区算成已覆盖。
    if (this.data.playState === 'ended') {
      if (this._pendingEndReport != null) {
        const pendingEnd = this._pendingEndReport
        this._pendingEndReport = null
        this._reportNow(true, pendingEnd, false)
      }
      this._userSeek()
      audio.seek(0)
      this._sessionStart = 0
      this.setData({ currentTime: 0, displayTime: '0:00', progressPercent: 0 })
      this._wantPlay = true
      if (this._rebuildPending) {
        this._pendingPlay = true // 等重建落位后统一续播
        return
      }
      audio.play()
      return
    }
    if (!this._resumeApplied && !this._rebuildPending) {
      // 起播前最后一道续播闸：用户手速快于 canplay/进度回调时，先 seek 再 play
      this._applyResume()
    }
    this._wantPlay = true
    if (this._rebuildPending) {
      this._pendingPlay = true // 重建落位（onSeeked/400ms）后自动续播
      return
    }
    audio.play()
  },

  onRetry() {
    // 批 292（P0-01）：用户主动重试重置自动重试预算（仍受每轮最多 1 次自动重建约束）
    this._audioAutoRetries = 0
    this._ticketRetrying = false
    this.setData({ anomalyMsg: '', canRetry: false, playState: 'idle', audioLoading: true })
    this.loadDetailAndInit()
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

  // ---------- 回拖进度条（2026-12-08，0.1.25） ----------
  // 甲方口径：进度条放大、孩子可自己拖；**只能往回拖**（上限 = 已听最远点）；
  // 拖动不改变收听进度。实现：原生 slider 的 max 绑 seekMax，未听区在组件层不可达；
  // 拖动开始暂停 + 先上报一次，松手 seek 到目标，原本在播则继续播。
  onSeekChanging(e) {
    const audio = this._audio
    const v = Number(e.detail && e.detail.value)
    if (!audio || !isFinite(v)) return
    if (!this._dragging) {
      this._dragging = true
      this._dragPausedPlay = !!this._wantPlay
      // 拖动期间不做倍速落地/重建回位 seek（会移动播放头，和手指抢位置）
      this._clearRateLandingTimer()
      this._clearRebuildSettleTimer()
      this._rateLandingTarget = null
      this._rebuildSeekTarget = null
      this._pendingSeek = null
      this._pendingPlay = false
      this._rebuildPending = false
      // 先把"上一次心跳 → 拖动瞬间"的真实收听落账；拖动过程本身不上报
      // （倒退上报会被服务端忽略，见 ReadingService.report_progress 的 end<=start 早退）
      this._reportNow(true)
      this._wantPlay = false
      if (this.data.playing) audio.pause()
      this.setData({ dragging: true })
    }
    const max = Math.max(1, Number(this.data.seekMax) || 1)
    this.setData({
      dragHint: fmt(v),
      dragHintPercent: Math.min(100, Math.round((v * 1000) / max) / 10),
      displayTime: fmt(v),
    })
  },

  onSeekChange(e) {
    const audio = this._audio
    const max = Number(this.data.seekMax) || 0
    let target = Number(e.detail && e.detail.value)
    if (!isFinite(target)) target = 0
    if (target < 0) target = 0
    if (max > 0 && target > max) target = max // 双保险：组件外传入也不许越过已听最远点
    target = Math.floor(target)
    this._rawCurrent = target // 批 287：播放头随用户定位同步，供后续 iOS 重建/结束位置使用
    const shouldPlay = this._dragPausedPlay
    this._dragging = false
    this._dragPausedPlay = false
    this._pendingPlay = false
    this._rebuildPending = false
    if (!audio) {
      this.setData({ dragging: false, dragHint: '' })
      return
    }
    // 用户主动定位：关掉"续播点补 seek"，别让 onCanplay/onPlay 把人拖回历史续播点
    this._userSeek()
    // P1-03：若完播上报失败，用户此时又拖了进度，先用旧起点把失败区间补报掉再重置起点
    if (this._pendingEndReport != null) {
      const pendingEnd = this._pendingEndReport
      this._pendingEndReport = null
      this._reportNow(true, pendingEnd, false)
    }
    // 松手后到 seek 落定之间不允许上报：起点由 onSeeked 重置到目标位置，
    // 否则会用"拖动前的 session_start"和新位置拼出一个假的连续区间。
    this._sessionStart = null
    audio.seek(target)
    this._wantPlay = shouldPlay
    if (shouldPlay) audio.play()
    this.setData({
      dragging: false,
      dragHint: '',
      dragHintPercent: 0,
      seekValue: target,
      currentTime: target,
      displayTime: fmt(target),
      progressPercent: percent(target, this.data.duration),
      // 播完后拖回中间位置：下一次点播放键应从拖到的位置继续（不是从头）
      playState: this.data.playState === 'ended' ? 'paused' : this.data.playState,
    })
  },

  async _reportNow(sync = false, endPosOverride = null, advanceStart = true) {
    const audio = this._audio
    if (!audio) return null
    const { childId } = this.data
    if (!childId || this._sessionStart === null) return null
    // P1-03（2026-12-09 专家审计）：完播时 currentTime 已归零，必须允许传入结束位置；
    // 普通心跳/暂停不传，仍读播放器当前位置。
    const position = endPosOverride != null
      ? Math.floor(endPosOverride)
      : Math.floor(audio.currentTime || 0)
    const sessionStart = this._sessionStart
    if (position <= sessionStart) return null
    // 拖动会连续触发上报：同刻只允许一拍在途（sync = 退出/暂停/切倍速，必须如实上报，不受限）
    if (this._reporting && !sync) return null
    this._reporting = true
    // R11-d/M2：会话起点只有**上报成功**后才推进（原先 await 前就推进——
    // 网络失败/5xx 时这一段永久不计，离线收听整段作废）。失败时保留旧起点，
    // 下一次心跳会把"失败区间 + 新播放区间"一起上报。
    this._lastBeatAt = Date.now()
    // 在途期间用户 seek 过：服务端已收下旧区间，但起点必须留在 seek 后的位置，
    // 否则旧位置会覆盖 onSeeked 刚设好的起点 → 跳过的区间被算成已覆盖（防刷口径）。
    const epoch = this._seekEpoch
    const done = (res) => {
      this._reporting = false
      if (epoch === this._seekEpoch && advanceStart) this._sessionStart = position
      if (!res) return
      this.setData({
        coveragePercent: Math.min(100, Number(res.coverage_percent) || 0),
        finished: !!res.finished,
      })
      if (res.just_finished) {
        this.setData({
          showCompletion: true,
          completion: {
            streak: (res.checkin && res.checkin.streak) || 1,
            checkedIn: !!(res.checkin && res.checkin.checked_in),
            minutes: res.reading_minutes || Math.floor((this.data.duration || 0) / 60),
          },
        })
        wx.vibrateShort({ type: 'medium' })
      }
    }
    const fail = (err) => {
      this._reporting = false
      const msg = (err && err.message) || ''
      if (msg.indexOf('异常') !== -1) {
        this.setData({ anomalyMsg: msg })
        setTimeout(() => this.setData({ anomalyMsg: '' }), 4000)
      }
    }
    try {
      const res = await api.reportProgress(childId, this.data.bookId, position, sessionStart)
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
