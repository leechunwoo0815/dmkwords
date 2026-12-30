// scripts/miniapp_selftest.js — 小程序工具层的**行为自检**（P3 第一百一十六批）
//
// 为什么要有它：小程序侧没有测试框架，历史上只能靠"检查器 + node --check（仅语法）"兜底——
// 但本批改动里有两处是**纯行为逻辑**，语法/命名型检查器证明不了：
//   ① `utils/request.js` 的 `withHeaders`：响应头必须真的能传到调用方（列表截断信号
//      `X-List-Truncated` 的唯一读取口，静默丢掉 = 截断又变回"看起来是全部"）；
//   ② `utils/img.js` 的 `onImgError`：必须**只清空 data-img-path 指的那个字段**，
//      没有该属性时不许乱 setData（兜底本身再抛错会把真因埋掉）。
// 这里用 `wx`/`getApp` 桩件把两个模块在 Node 里真跑一遍，断言返回值与 setData 调用。
//
// 运行：`node scripts/miniapp_selftest.js`（由 `tests/unit/test_audit8_p3_miniapp_20261022.py` 调用，
// 因此随 pytest/门禁一起跑；退出码 0 = 全绿）。

const path = require('path')

// 批 318c：reader Android 诊断日志在桩件里无意义且会淹没自检输出，这里只屏蔽该前缀。
const __origConsoleInfo = console.info
console.info = (...args) => {
  if (args[0] === '[reader-diag]') return
  __origConsoleInfo(...args)
}

const failures = []
function check(name, cond, detail) {
  if (cond) {
    console.log(`  ✓ ${name}`)
  } else {
    failures.push(`${name}${detail ? ` — ${detail}` : ''}`)
    console.log(`  ✗ ${name}${detail ? ` — ${detail}` : ''}`)
  }
}

// ---------- 桩件：只实现被测路径用到的那几个 API ----------
let lastRequest = null
const traceRequests = []
global.__traceRequests = traceRequests
global.__traceFailMode = ''
global.wx = {
  getStorageSync: () => 'stub-token',
  removeStorageSync: () => {},
  getNetworkType: ({ success }) => success({ networkType: 'wifi' }),
  showLoading: () => {},
  hideLoading: () => {},
  showToast: () => {},
  reLaunch: () => {},
  request: (opts) => {
    // 批 325：播放诊断轨迹批量上报（独立捕获，不污染 lastRequest）
    if (opts && String(opts.url || '').indexOf('/api/miniapp/reading/play-traces') !== -1) {
      traceRequests.push({ url: opts.url, header: opts.header || {}, data: opts.data || {} })
      if (global.__traceFailMode === 'network') {
        if (typeof opts.fail === 'function') opts.fail({ errMsg: 'request:fail' })
        return
      }
      if (global.__traceFailMode === '404') {
        opts.success({ statusCode: 404, data: {}, headers: {} })
        return
      }
      if (global.__traceFailMode === '500') {
        opts.success({ statusCode: 500, data: {}, headers: {} })
        return
      }
      opts.success({
        statusCode: 200,
        data: { accepted: (opts.data && opts.data.events ? opts.data.events.length : 0), duplicates: 0 },
        headers: {},
      })
      return
    }
    lastRequest = opts
    // 批 297（A-P2-01）：音频初始化必须先取 10 分钟短票（不再回退长期 token）
    if (opts && String(opts.url || '').indexOf('/api/miniapp/media-ticket') !== -1) {
      opts.success({
        statusCode: 200,
        data: { ticket: 'stub-media-ticket', expires_in: 600 },
        headers: {},
      })
      return
    }
    // 服务端返回：裸数组 + 截断信号响应头（与后端 `stamp_list_meta` 同形状）
    opts.success({
      statusCode: 200,
      data: [{ id: 1 }],
      headers: { 'x-list-limit': '50', 'X-List-Truncated': 'true' },
    })
  },
}
global.getApp = () => ({ globalData: { baseURL: 'https://api.test', token: 'stub-token' } })
global.getCurrentPages = () => []
const defaultWxRequest = global.wx.request

const playTrace = require(path.join(__dirname, '..', 'miniapp', 'utils', 'play-trace.js'))
const req = require(path.join(__dirname, '..', 'miniapp', 'utils', 'request.js'))
const img = require(path.join(__dirname, '..', 'miniapp', 'utils', 'img.js'))
const { dueText } = require(path.join(__dirname, '..', 'miniapp', 'utils', 'dueText.js'))

;(async () => {
  console.log('miniapp 工具层行为自检')

  // ① listMeta：头名大小写不敏感 + 缺头时按"未知"（不谎报"没有更多"）
  const meta = req.listMeta({ 'x-list-limit': '50', 'X-List-Truncated': 'true' })
  check('listMeta 读大写 X-List-Truncated', meta.truncated === true, JSON.stringify(meta))
  check('listMeta 读小写 x-list-limit', meta.limit === 50, JSON.stringify(meta))
  const empty = req.listMeta(undefined)
  check('listMeta 缺头 → truncated=false / limit=0', empty.truncated === false && empty.limit === 0)

  // ①b dueText（批 285）：到期当天/明天/刚逾期不再用 24h ceil 误判
  const now = new Date(2026, 11, 15, 10, 0, 0)
  check('dueText 当天 23:00 到期 → 今天到期',
    dueText({ due_at: '2026-12-15 23:00:00' }, now) === '今天到期',
    dueText({ due_at: '2026-12-15 23:00:00' }, now))
  check('dueText 明天 09:00 到期 → 1 天后到期',
    dueText({ due_at: '2026-12-16 09:00:00' }, now) === '1 天后到期',
    dueText({ due_at: '2026-12-16 09:00:00' }, now))
  check('dueText 刚逾期 1 小时 → 已逾期 1 天（不为 0/今天到期）',
    dueText({ due_at: '2026-12-15 09:00:00' }, now) === '已逾期 1 天',
    dueText({ due_at: '2026-12-15 09:00:00' }, now))
  check('dueText 逾期 26 小时 → 已逾期 2 天',
    dueText({ due_at: '2026-12-14 08:00:00' }, now) === '已逾期 2 天',
    dueText({ due_at: '2026-12-14 08:00:00' }, now))
  check('dueText 仅日期字符串今天 → 今天到期（不按零点误判逾期）',
    dueText({ due_at: '2026-12-15' }, now) === '今天到期',
    dueText({ due_at: '2026-12-15' }, now))

  // ② withHeaders：拿到 {data, headers}；不传时形状不变（既有 200+ 处调用零影响）
  const withH = await req.get('/api/miniapp/orders', null, { withHeaders: true })
  check('withHeaders=true → {data, headers, statusCode}',
    Array.isArray(withH.data) && withH.data.length === 1 && !!withH.headers,
    JSON.stringify(withH))
  check('withHeaders=true → headers 能读到截断信号',
    req.listMeta(withH.headers).truncated === true)
  const plain = await req.get('/api/miniapp/orders', null, {})
  check('withHeaders 缺省 → 仍是裸 data（无形状破坏）', Array.isArray(plain) && plain.length === 1,
    JSON.stringify(plain))
  check('请求真的发出去了（Authorization 带上）',
    !!lastRequest && lastRequest.header.Authorization === 'Bearer stub-token')

  // ③ img.onImgError：只清空 data-img-path 指的那个字段
  const calls = []
  const fakePage = { setData: (o) => calls.push(o) }
  img.onImgError.call(fakePage, {
    currentTarget: { dataset: { imgPath: 'books[2].cover_url' } },
  })
  check('onImgError 清空数组元素字段',
    calls.length === 1 && calls[0]['books[2].cover_url'] === '',
    JSON.stringify(calls))
  const calls2 = []
  img.onImgError.call({ setData: (o) => calls2.push(o) }, { currentTarget: { dataset: {} } })
  check('onImgError 无 data-img-path → 不 setData（兜底不许自己抛错）', calls2.length === 0)
  const calls3 = []
  img.onImgError.call({ setData: (o) => calls3.push(o) }, {})
  check('onImgError 空事件对象 → 不抛异常且不 setData', calls3.length === 0)

  // ④ reader 播放器：时长真源 / 进度条边界 / 拖动不被心跳顶回 / 结束重置
  // 2026-10-30 甲方退回「进度条、时长、进度显示不对」——原逻辑时长只认入口对象
  // （三个入口都只传 book_id ⇒ 恒为 0:00，滑块 max=1 卡最右）。这里用桩件真跑 page.onLoad。
  const apiPath = path.join(__dirname, '..', 'miniapp', 'utils', 'api.js')
  const api = require(apiPath)
  api.getConfigs = async () => ({})
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const detail = { id: 31, title: 'Book 31', has_audio: true }
  api.getBookDetail = async () => ({ ...detail })

  let lastAudio = null
  function makeAudio() {
    const handlers = {}
    const a = {
      currentTime: 0, duration: 0, playbackRate: 1, volume: 1, obeyMuteSwitch: true,
      buffered: 0, startTime: 0, srcStartTime: null, playSrc: '',
      seekCalls: [], playCalls: 0, pauseCalls: 0, destroyed: false,
      seekedRegs: 0, waitingRegs: 0, progressRegs: 0,
      onCanplay: (f) => { handlers.canplay = f },
      onWaiting: (f) => { handlers.waiting = f; a.waitingRegs += 1 },
      onPlay: (f) => { handlers.play = f },
      onPause: (f) => { handlers.pause = f },
      onStop: (f) => { handlers.stop = f },
      onEnded: (f) => { handlers.ended = f },
      onError: (f) => { handlers.error = f },
      onTimeUpdate: (f) => { handlers.timeupdate = f },
      onSeeked: (f) => { handlers.seeked = f; a.seekedRegs += 1 },
      onProgress: (f) => { handlers.progress = f; a.progressRegs += 1 },
      play: () => { a.playCalls += 1; a.playSrc = a.src },
      pause: () => { a.pauseCalls += 1 },
      // 批 297（A-P3-01）：支持真异步 seek（延迟/乱序/落点偏移），默认仍同步兼容旧用例
      seek: (t) => {
        a.seekCalls.push(t)
        if (a.dropSeek) return
        const fire = () => {
          a.currentTime = a.seekedAt != null ? a.seekedAt : t
          if (handlers.seeked) handlers.seeked()
        }
        if (a.seekAsync) setTimeout(fire, Number(a.seekDelayMs) || 20)
        else fire()
      },
      destroy: () => { a.destroyed = true },
      emit: (name) => handlers[name] && handlers[name](),
    }
    let srcVal = ''
    Object.defineProperty(a, 'src', {
      get: () => srcVal,
      set: (v) => { srcVal = v; a.srcStartTime = a.startTime },
      enumerable: true,
    })
    return a
  }
  global.wx.setInnerAudioOption = () => {}
  global.wx.createInnerAudioContext = () => {
    lastAudio = makeAudio()
    if (global.__dropNextSeek) { lastAudio.dropSeek = true; global.__dropNextSeek = false }
    return lastAudio
  }
  global.wx.vibrateShort = () => {}
  global.wx.showModal = () => {}
  global.wx.navigateTo = () => {}
  let readerCfg = null
  global.Page = (opts) => { readerCfg = opts }
  require(path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'reader', 'reader.js'))
  const tick = () => new Promise((r) => setTimeout(r, 0))
  const trackedReaders = []
  function stopTrackedTraces() {
    trackedReaders.forEach((p) => {
      if (p && p._trace && typeof p._trace.stop === 'function') {
        try { p._trace.stop() } catch (e) {}
      }
    })
  }
  function newReader() {
    const p = Object.create(readerCfg)
    p.data = JSON.parse(JSON.stringify(readerCfg.data))
    p.setData = function (patch) { Object.assign(this.data, patch) }
    trackedReaders.push(p)
    return p
  }

  // 入口只带 book_id/child_id（书架/首页）→ 时长必须从详情补全
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  const p1 = newReader()
  await p1.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const p1Audio = lastAudio // 后续用例会新建实例；结束态用例必须驱动 p1 自己的实例
  check('reader 详情补全 → 总时长 2:58 / 时长已知',
    p1.data.displayDuration === '2:58' && p1.data.duration === 178 && p1.data.durationKnown === true,
    JSON.stringify({ d: p1.data.displayDuration, dur: p1.data.duration }))
  check('reader 音频实例带 child_id（会员门禁上下文）',
    !!lastAudio && String(lastAudio.src).indexOf('child_id=7') !== -1, lastAudio && lastAudio.src)
  // 批 293（P3-01）：onSeeked/onWaiting 原各有两处注册 → 合并为单一回调
  check('P3-01 reader 音频只注册一次 onSeeked/onWaiting',
    p1Audio.seekedRegs === 1 && p1Audio.waitingRegs === 1,
    JSON.stringify({ s: p1Audio.seekedRegs, w: p1Audio.waitingRegs }))

  // iOS：audio.duration 恒 0 → 进度/时长仍要正确；进度条只读，不再有滑块状态
  lastAudio.currentTime = 35
  lastAudio.emit('timeupdate')
  check('iOS duration=0 → 已播 0:35 / 总时长 2:58 / 进度 19.7%',
    p1.data.displayTime === '0:35' && p1.data.displayDuration === '2:58' && p1.data.progressPercent === 19.7,
    JSON.stringify({ cur: p1.data.displayTime, dur: p1.data.displayDuration, p: p1.data.progressPercent }))

  // 2026-12-08（0.1.25，甲方新口径）：进度条恢复拖动，但**只能往回拖**——
  // max 绑 seekMax（已听最远点），未听区在组件层不可达；±15s 快进控件仍然禁用。
  const fs = require('fs')
  const readerWxml = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'reader', 'reader.wxml'), 'utf8')
  const readerSrc = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'reader', 'reader.js'), 'utf8')
  check('进度条可按总时长画（slider max=duration + 拖动/松手 handler；上限由 JS 钳 seekMax）',
    readerWxml.indexOf('<slider') !== -1 &&
      readerWxml.indexOf('bindchanging="onSeekChanging"') !== -1 &&
      readerWxml.indexOf('bindchange="onSeekChange"') !== -1 &&
      readerWxml.indexOf('max="{{duration || 1}}"') !== -1,
    readerWxml.length)
  check('±15s 快进控件不得回归',
    readerSrc.indexOf('onSkipForward') === -1 && readerSrc.indexOf('onSkipBack') === -1 &&
      readerWxml.indexOf('onSkip') === -1,
    readerWxml.length)

  // 拖动行为：上限=已听最远点 / 开始即暂停 / 松手 seek / 进度不变 / 拖不进未听区
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({
    coverage_percent: 56.2, coverage_seconds: 100, finished: false,
    last_position: 100, resume_position: 100,
  })
  api.reportProgress = async () => ({ coverage_percent: 56.2, finished: false })
  const p8 = newReader()
  await p8.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const dragAudio = lastAudio
  check('拖动上限吃进历史续播点（听过的书可拖回 0~2:25）',
    p8.data.seekMax === 100 && p8.data.seekEnabled === true,
    JSON.stringify({ max: p8.data.seekMax, enabled: p8.data.seekEnabled }))

  dragAudio.currentTime = 100
  dragAudio.emit('play')
  dragAudio.currentTime = 130
  dragAudio.emit('timeupdate')
  check('本次播放推进上限（100 → 130）',
    p8.data.seekMax === 130 && p8.data.seekValue === 130,
    JSON.stringify({ max: p8.data.seekMax, v: p8.data.seekValue }))
  check('批295 进度条按总时长画：duration=178 时当前 130 不是最右（不再 max=seekMax）',
    p8.data.duration === 178 && p8.data.seekValue === 130 && p8.data.seekValue < p8.data.duration,
    JSON.stringify({ dur: p8.data.duration, v: p8.data.seekValue, max: p8.data.seekMax }))

  p8.onSeekChanging({ detail: { value: 60 } })
  check('拖动开始即暂停 + 记住拖动前在播',
    dragAudio.pauseCalls === 1 && p8._dragPausedPlay === true && p8.data.dragging === true,
    JSON.stringify({ pause: dragAudio.pauseCalls, was: p8._dragPausedPlay }))
  p8.onSeekChanging({ detail: { value: 40 } })
  check('拖动中气泡/时间跟随手指',
    p8.data.dragHint === '0:40' && p8.data.displayTime === '0:40',
    JSON.stringify({ hint: p8.data.dragHint, t: p8.data.displayTime }))
  p8.onSeekChanging({ detail: { value: 999 } })
  check('批295 拖动中拖进未听区：滑块/气泡钳在上限 seekMax（未听区不可达）',
    p8.data.seekValue === 130 && p8.data.dragHint === '2:10' && p8.data.dragging === true,
    JSON.stringify({ v: p8.data.seekValue, hint: p8.data.dragHint }))
  p8.onSeekChanging({ detail: { value: 40 } })

  const historyBefore = p8.data.lastPosition
  const coverBefore = p8.data.coveragePercent
  dragAudio.seekCalls.length = 0
  dragAudio.playCalls = 0
  p8.onSeekChange({ detail: { value: 40 } })
  await tick(); await tick() // 批 298：起播闸等待基线 Promise（测试桩微任务）
  check('松手 seek 到目标，原本在播则续播',
    dragAudio.seekCalls.indexOf(40) !== -1 && dragAudio.playCalls === 1 &&
      p8.data.currentTime === 40 && p8.data.dragging === false,
    JSON.stringify({ seeks: dragAudio.seekCalls, plays: dragAudio.playCalls, cur: p8.data.currentTime }))
  check('拖动不改变收听进度（续播点/覆盖率不动）',
    p8.data.lastPosition === historyBefore && p8.data.coveragePercent === coverBefore,
    JSON.stringify({ lp: p8.data.lastPosition, cov: p8.data.coveragePercent,
      beforeLp: historyBefore, beforeCov: coverBefore }))
  check('拖进未听区被钳到上限（不许往后拖）',
    p8.onSeekChange({ detail: { value: 999 } }) === undefined &&
      dragAudio.seekCalls[dragAudio.seekCalls.length - 1] === 130 &&
      p8.data.currentTime === 130,
    JSON.stringify({ seeks: dragAudio.seekCalls.slice(-2), cur: p8.data.currentTime }))
  p8.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // P1-03（2026-12-09 专家审计）：弱网漏记两处旁路
  // ① 暂停上报失败后 onPlay 无条件重设起点 → [10,20] 永久丢失；
  // ② onEnded 绕过统一上报、失败空 catch 且同步推进游标 → 末段丢失/不解锁 Quiz。
  let reportCalls = []
  let failNextReport = 0
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    if (failNextReport > 0) { failNextReport -= 1; throw new Error('网络异常') }
    return { coverage_percent: 0, finished: false }
  }
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })

  const p10 = newReader()
  await p10.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const weakAudio = lastAudio
  weakAudio.currentTime = 10
  weakAudio.emit('play')
  weakAudio.currentTime = 20
  weakAudio.emit('timeupdate')
  failNextReport = 1
  weakAudio.emit('pause')
  await tick(); await tick()
  check('暂停上报失败 → 保留旧起点（不把 10 抹成 20）',
    p10._sessionStart === 10, JSON.stringify({ s: p10._sessionStart }))
  weakAudio.currentTime = 20
  weakAudio.emit('play')
  check('续播不重置失败起点（下一次心跳可补报）',
    p10._sessionStart === 10, JSON.stringify({ s: p10._sessionStart }))
  weakAudio.currentTime = 30
  reportCalls = []
  await p10._reportNow(true)
  check('弱网恢复后下一次上报补上失败区间 [10,30]',
    reportCalls.length === 1 && reportCalls[0].position === 30 && reportCalls[0].sessionStart === 10,
    JSON.stringify(reportCalls))

  // 完播上报失败：不推进游标 + 顶部重试补报（复用统一 _reportNow）
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    if (position === sessionStart) return { coverage_percent: 0, finished: false } // 基线
    throw new Error('网络异常')
  }
  const p11 = newReader()
  await p11.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const endAudio = lastAudio
  endAudio.currentTime = 10
  endAudio.emit('play')
  endAudio.currentTime = 178
  endAudio.emit('timeupdate')
  endAudio.currentTime = 0
  reportCalls = []
  endAudio.emit('ended')
  await tick(); await tick()
  check('完播上报失败 → 不推进游标、留可重试态',
    p11._sessionStart === 10 && p11.data.progressLoadFailed === true &&
      p11._pendingEndReport === 178,
    JSON.stringify({ s: p11._sessionStart, failed: p11.data.progressLoadFailed, pending: p11._pendingEndReport }))
  check('完播失败仍上报了 [10,178]（不是空 catch 吞掉）',
    reportCalls.length === 1 && reportCalls[0].position === 178 && reportCalls[0].sessionStart === 10,
    JSON.stringify(reportCalls))

  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    return { coverage_percent: 100, finished: true }
  }
  reportCalls = []
  p11.onRetryProgress()
  await tick(); await tick()
  check('顶部重试补报完播区间 [10,178] 并清失败态',
    reportCalls.length === 1 && reportCalls[0].position === 178 &&
      reportCalls[0].sessionStart === 10 && p11.data.progressLoadFailed === false,
    JSON.stringify({ calls: reportCalls, failed: p11.data.progressLoadFailed }))

  // 完播失败后直接点重听：先补报旧末段，但新会话起点必须是 0（不能被迟到响应写成 178）
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    if (position === sessionStart) return { coverage_percent: 0, finished: false } // 基线
    throw new Error('网络异常')
  }
  const p12 = newReader()
  await p12.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const replayAudio = lastAudio
  replayAudio.currentTime = 10
  replayAudio.emit('play')
  replayAudio.currentTime = 178
  replayAudio.emit('timeupdate')
  replayAudio.currentTime = 0
  replayAudio.emit('ended')
  await tick(); await tick()
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    return { coverage_percent: 100, finished: true }
  }
  reportCalls = []
  // 批 290A（P0-09 / S606）：走真实「点播放键重听」路径（原先直接 emit('play') 绕过了
  // onTogglePlay，漏掉"seek(0) 的 onSeeked 提前把 _sessionStart 置 0 → 补报 [0,178]"的缺陷）
  p12.onTogglePlay()
  replayAudio.emit('play')
  await tick(); await tick()
  check('完播失败后点重听：补报旧末段 [10,178]，新会话仍从 0 起算',
    reportCalls.some((c) => c.position === 178 && c.sessionStart === 10) &&
      p12._sessionStart === 0,
    JSON.stringify({ calls: reportCalls, s: p12._sessionStart }))
  // 批 303（MINI-01）：重听后 onPlay 不得用新起点 0 再发一次同笔补报；同一 pending 单飞
  check('批303 MINI-01 重听后不再补报 [0,178] 且同笔只发一次',
    reportCalls.length === 1 &&
      reportCalls[0].position === 178 && reportCalls[0].sessionStart === 10 &&
      !reportCalls.some((c) => c.position === 178 && c.sessionStart === 0),
    JSON.stringify({ calls: reportCalls, s: p12._sessionStart }))

  // 批 303（MINI-01）：完播失败后重听并立即退出：退出补报仍用原始起点，绝不出现 [0,178]
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    if (position === sessionStart) return { coverage_percent: 0, finished: false } // 基线
    throw new Error('网络异常')
  }
  const p13 = newReader()
  await p13.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const exitAudio = lastAudio
  exitAudio.currentTime = 10
  exitAudio.emit('play')
  exitAudio.currentTime = 178
  exitAudio.emit('timeupdate')
  exitAudio.currentTime = 0
  exitAudio.emit('ended')
  await tick(); await tick()
  reportCalls = []
  p13.onTogglePlay()
  p13.onUnload()
  await tick(); await tick()
  check('批303 MINI-01 完播失败后重听立即退出：只补报一笔 [10,178] 且不出现 [0,178]',
    reportCalls.length === 1 && reportCalls[0].position === 178 &&
      reportCalls[0].sessionStart === 10 &&
      !reportCalls.some((c) => c.sessionStart === 0),
    JSON.stringify(reportCalls))

  // 批 303（MINI-01）：重听期间旧末段补报失败 → 切后台/隐藏仍保留原起点（不被回拖/重听改写）
  const p14 = newReader()
  await p14.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const hideAudio = lastAudio
  hideAudio.currentTime = 10
  hideAudio.emit('play')
  hideAudio.currentTime = 178
  hideAudio.emit('timeupdate')
  hideAudio.currentTime = 0
  hideAudio.emit('ended')
  await tick(); await tick()
  reportCalls = []
  p14.onTogglePlay()
  hideAudio.emit('play')
  await tick(); await tick()
  p14.onHide()
  await tick(); await tick()
  check('批303 MINI-01 重听补报失败后 onHide 仍用原始起点（pending 起点不被改成 0）',
    p14._pendingEndReport === 178 && p14._pendingEndStart === 10 &&
      reportCalls.some((c) => c.position === 178 && c.sessionStart === 10) &&
      !reportCalls.some((c) => c.sessionStart === 0),
    JSON.stringify({ pending: p14._pendingEndReport, ps: p14._pendingEndStart, calls: reportCalls }))

  // 批 303（B303-R1）：完播失败后不点重听直接退出 → 仍发唯一一笔 [10,178]（不能修成退出不补报）
  const p15 = newReader()
  await p15.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const unloadAudio = lastAudio
  unloadAudio.currentTime = 10
  unloadAudio.emit('play')
  unloadAudio.currentTime = 178
  unloadAudio.emit('timeupdate')
  unloadAudio.currentTime = 0
  unloadAudio.emit('ended')
  await tick(); await tick()
  reportCalls = []
  p15.onUnload()
  await tick(); await tick()
  check('批303 B303-R1 完播失败直接退出：仍补报唯一一笔 [10,178]',
    reportCalls.length === 1 && reportCalls[0].position === 178 &&
      reportCalls[0].sessionStart === 10,
    JSON.stringify(reportCalls))

  // 2026-12-08 Redmi Turbo 5 Max：写入 playbackRate 的读回值会撒谎，Android 只在一次
  // seek 之后才真正应用速率（新书无续播 seek → 倍速永远无效）。断言切档确实发生微 seek，
  // 且这次内部 seek 不推进上报游标（覆盖率零影响）。
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const p9 = newReader()
  await p9.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const rateAudio = lastAudio
  rateAudio.currentTime = 30
  rateAudio.emit('play')
  rateAudio.currentTime = 32
  rateAudio.emit('timeupdate')
  const epochBefore = p9._seekEpoch
  const startBefore = p9._sessionStart
  rateAudio.seekCalls.length = 0
  p9.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  check('切倍速后发生一次微 seek（Android 速率生效点）',
    rateAudio.seekCalls.some((t) => t > 31.9 && t < 32.2),
    JSON.stringify(rateAudio.seekCalls))
  check('倍速微 seek 不推进上报游标（覆盖率零影响）',
    p9._seekEpoch === epochBefore && p9._sessionStart === startBefore,
    JSON.stringify({ e: p9._seekEpoch, s: p9._sessionStart }))
  check('不再误报「当前机型暂不支持倍速」',
    readerSrc.indexOf("title: '当前机型暂不支持倍速'") === -1)
  const seeksBeforeLanding = rateAudio.seekCalls.length
  rateAudio.currentTime = 40
  p9._scheduleRateLanding(0)
  await tick()
  check('起播/回前台后再落一次（暂停态换档）',
    rateAudio.seekCalls.length > seeksBeforeLanding,
    JSON.stringify(rateAudio.seekCalls))
  p9._clearSpeedTimers()
  p9._clearRateLandingTimer()

  // 2026-11-04 审核合规（第一百六十三批）：会员专属 + 无线上支付入口 + 教育话术降噪。
  const readMini = (rel) => fs.readFileSync(path.join(__dirname, '..', 'miniapp', rel), 'utf8')
  const loginWxml = readMini('pages/login/login.wxml')
  check('登录页声明「仅面向本店线下会员」',
    loginWxml.indexOf('仅面向本店线下会员') !== -1, loginWxml.length)
  const indexWxml = readMini('pages/index/index.wxml')
  check('首页页脚为会员专属口径，且不含「英文阅读」',
    indexWxml.indexOf('会员专属') !== -1 && indexWxml.indexOf('英文阅读') === -1,
    indexWxml.length)
  const memberWxml = readMini('pages/member/member.wxml')
  check('会员入口改为「会员服务办理」，不再出现「会员购买/续费」',
    memberWxml.indexOf('会员服务办理') !== -1 && memberWxml.indexOf('会员购买/续费') === -1,
    memberWxml.length)
  const booksJs = readMini('pages/books/books.js')
  check('适读年龄只改显示、筛选仍发后端原值',
    booksJs.indexOf("'7-8岁（小学低年级）'") !== -1 &&
      booksJs.indexOf('GRADE_VALUES[this.data.gradeIdx]') !== -1,
    booksJs.length)
  // 批 305（2026-12-22 甲方）：阅读空间移除「音频」筛选，固定 5 项一行（上架书必须都带音频）
  const booksWxml = readMini('pages/books/books.wxml')
  const booksWxss = readMini('pages/books/books.wxss')
  const pillCount = (booksWxml.match(/class="filter-pill/g) || []).length
  check('批305 阅读空间筛选行固定 5 项且无音频开关',
    pillCount === 5 &&
      booksWxml.indexOf('onToggleAudio') === -1 &&
      booksWxml.indexOf('hasAudio') === -1 &&
      booksJs.indexOf('hasAudio') === -1 &&
      booksJs.indexOf('has_audio') === -1 &&
      booksWxml.indexOf('>适读年龄<') !== -1 &&
      booksWxml.indexOf('>主题<') !== -1 &&
      booksWxml.indexOf('>AR<') !== -1 &&
      booksWxml.indexOf('>蓝思<') !== -1 &&
      booksWxml.indexOf('>排序<') !== -1 &&
      booksWxss.indexOf('flex-wrap: nowrap') !== -1,
    JSON.stringify({ pillCount, wxml: booksWxml.length, js: booksJs.length }))
  const purchaseWxml = readMini('pages/member-pkg/purchase/purchase.wxml')
  check('会员服务页无线上支付入口（保留费用标准/到店缴纳）',
    purchaseWxml.indexOf('在线支付') === -1 &&
      purchaseWxml.indexOf('去支付') === -1 &&
      purchaseWxml.indexOf('立即支付') === -1 &&
      purchaseWxml.indexOf('到店缴纳') !== -1,
    purchaseWxml.length)
  const activityWxml = readMini('pages/activity-pkg/activity-detail/activity-detail.wxml')
  check('活动费用标注「到店缴纳」',
    activityWxml.indexOf('活动费（到店缴纳）') !== -1 &&
      activityWxml.indexOf('报名（到店缴费）') !== -1,
    activityWxml.length)
  const orderWxml = readMini('pages/order-pkg/order-history/order-history.wxml')
  check('订单页不再出现「去支付」按钮', orderWxml.indexOf('去支付') === -1, orderWxml.length)
  const quizResultWxml = readMini('pages/reading-pkg/quiz-result/quiz-result.wxml')
  check('挑战结果不再用「答对 X/Y 题」',
    quizResultWxml.indexOf('答对') === -1, quizResultWxml.length)
  const obsWxml = readMini('pages/member-pkg/observation-report/observation-report.wxml')
  check('评估报告改为「阅读记录」',
    obsWxml.indexOf('评估报告') === -1 && obsWxml.indexOf('阅读记录') !== -1,
    obsWxml.length)
  const vocabJson = readMini('pages/reading-pkg/vocabulary/vocabulary.json')
  check('生词本改为「词句收藏」', vocabJson.indexOf('词句收藏') !== -1, vocabJson.length)
  const agreementWxml = readMini('pages/agreement/service-agreement/service-agreement.wxml')
  check('服务协议写明会员专属 + 不提供线上支付',
    agreementWxml.indexOf('仅面向本馆线下会员') !== -1 &&
      agreementWxml.indexOf('不提供线上支付') !== -1,
    agreementWxml.length)
  const privacyWxml = readMini('pages/agreement/privacy-policy/privacy-policy.wxml')
  check('隐私政策无占位文本，含儿童个人信息条款',
    privacyWxml.indexOf('占位文本') === -1 && privacyWxml.indexOf('儿童个人信息') !== -1,
    privacyWxml.length)

  // 结束：满格 + 结束态（主键变重听）
  // 2026-11-29（R7/B4-1）：真机上 onEnded 之前必有一次 timeupdate 把位置推到末尾；
  // 这里先模拟"播到 178s"（原来直接把 currentTime 归零就发 ended，等于假设"结束位置=登记时长"，
  // 而新实现以最后有效位置为准 —— 旧 stub 会得到 0:35 的假位置）。
  p1Audio.duration = 178
  p1Audio.currentTime = 178
  p1Audio.emit('timeupdate')
  p1Audio.currentTime = 0
  p1Audio.emit('ended')
  check('播完（真实播到末尾）→ 100%/2:58/ended 态',
    p1.data.playState === 'ended' && p1.data.progressPercent === 100 && p1.data.displayTime === '2:58',
    JSON.stringify({ s: p1.data.playState, p: p1.data.progressPercent, t: p1.data.displayTime }))

  // 2026-11-29 新增（R7/B4-1）：**后端登记时长 > 实际音频**（真实 60s、登记 178s）时，
  // 播完也不许报 100% —— 否则会误解锁 Quiz/打卡/阅读时长。
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/32/audio', audio_duration: 178 })
  const r7Reader = newReader()
  await r7Reader.onLoad({ book_id: '32', child_id: '7' })
  await tick(); await tick()
  lastAudio.duration = 60
  lastAudio.currentTime = 60
  lastAudio.emit('timeupdate')
  lastAudio.currentTime = 0
  lastAudio.emit('ended')
  check('实际音频比登记时长短 → 按实际位置（不虚报 100%）',
    r7Reader.data.playState === 'ended' && r7Reader.data.progressPercent < 100 && r7Reader.data.displayTime === '1:00',
    JSON.stringify({ s: r7Reader.data.playState, p: r7Reader.data.progressPercent, t: r7Reader.data.displayTime }))

  // 详情也没给时长（老书/探测失败）→ 显示 --:-- + 进度 0%，不许假装 0:00/最右
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: null })
  const p2 = newReader()
  await p2.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  check('时长未知 → 显示 --:-- 且进度 0%',
    p2.data.displayDuration === '--:--' && p2.data.progressPercent === 0 && p2.data.durationKnown === false,
    JSON.stringify({ d: p2.data.displayDuration, p: p2.data.progressPercent }))
  lastAudio.duration = 100
  lastAudio.emit('canplay')
  check('时长未知 → 播放器自报时长回填 1:40',
    p2.data.durationKnown === true && p2.data.displayDuration === '1:40' && p2.data.duration === 100,
    JSON.stringify({ d: p2.data.displayDuration, dur: p2.data.duration }))

  // 续播竞态（甲方 2026-10-30 报障）：进度接口先回、音频实例后建，或 iOS canplay 要等 play
  // 才触发——两种顺序都必须在"按下播放"之前落到 last_position，不能从头出声。
  let resolveDetail = null
  api.getBookDetail = () => new Promise((r) => { resolveDetail = r })
  api.getProgress = async () => ({ coverage_percent: 20, finished: false, last_position: 30 })
  const p3 = newReader()
  await p3.onLoad({ book_id: '31', child_id: '7' })
  await tick()
  check('续播竞态：进度先到、音频未建时不崩且记住进度',
    p3._audio === null && p3.data.lastPosition === 30,
    JSON.stringify({ audio: !!p3._audio, last: p3.data.lastPosition }))
  resolveDetail({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  await tick(); await tick()
  check('Android 音频实例建好即写 startTime=30 到 src 之前（不再 seek）',
    !!p3._audio && lastAudio.startTime === 30 && lastAudio.srcStartTime === 30 &&
      lastAudio.seekCalls.length === 0 && p3._resumeViaStartTime === true &&
      p3.data.displayTime === '0:30',
    JSON.stringify({ st: lastAudio.startTime, srcSt: lastAudio.srcStartTime,
      seeks: lastAudio.seekCalls, t: p3.data.displayTime }))
  p3._resumeApplied = false
  p3._resumeTarget = 30
  p3._resumeAttempts = 0
  p3._sessionStart = null
  lastAudio.seekCalls.length = 0
  p3.onTogglePlay()
  await tick(); await tick() // 批 298：首次起播等待基线 Promise 成功
  check('按播放键不再 seek：startTime 已在 src 前生效，首击同批 play',
    lastAudio.startTime === 30 && lastAudio.seekCalls.length === 0 && lastAudio.playCalls > 0,
    JSON.stringify({ st: lastAudio.startTime, seeks: lastAudio.seekCalls, plays: lastAudio.playCalls }))

  // 音频未就绪时 seek 会被播放器丢弃（2026-10-30 模拟器实证）：不能凭调用过 seek 就认账，
  // 必须在 onSeeked 确认落点；否则 canplay/onPlay 的补 seek 全被跳过 = 永远从头听。
  api.getProgress = async () => ({ coverage_percent: 20, finished: false, last_position: 30 })
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  const p4 = newReader()
  await p4.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  check('Android 续播预置 startTime=30 但不提前认账（等真实落点确认）',
    !!lastAudio && p4.data.lastPosition === 30 && p4._resumeApplied === false &&
      lastAudio.startTime === 30 && lastAudio.seekCalls.length === 0,
    JSON.stringify({ applies: p4._resumeApplied, st: lastAudio && lastAudio.startTime,
      seeks: lastAudio && lastAudio.seekCalls }))
  lastAudio.currentTime = 0
  lastAudio.emit('play')
  await tick(); await tick()
  check('Android onPlay 不 seek：保持 startTime 待确认并记会话起点=30',
    lastAudio.seekCalls.length === 0 && p4._resumePendingConfirm === true &&
      p4._resumeViaStartTime === true && p4._sessionStart === 30,
    JSON.stringify({ seeks: lastAudio.seekCalls, pending: p4._resumePendingConfirm,
      via: p4._resumeViaStartTime, s: p4._sessionStart }))
  lastAudio.currentTime = 30
  lastAudio.emit('timeupdate')
  await tick(); await tick()
  check('timeupdate 到续播点后确认 startTime 落点',
    p4._resumeApplied === true && p4._resumeViaStartTime === false &&
      p4._resumePendingConfirm === false && p4.data.currentTime === 30,
    JSON.stringify({ applies: p4._resumeApplied, via: p4._resumeViaStartTime,
      pending: p4._resumePendingConfirm, ui: p4.data.currentTime }))

  // 续播取已覆盖最远点（2026-11-03 甲方报障：覆盖 81.5%、last_position 仅 24s）
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({
    coverage_percent: 81.5, coverage_seconds: 145, total_seconds: 178,
    finished: false, last_position: 24, resume_position: 145,
  })
  const p5 = newReader()
  await p5.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  check('续播取已覆盖最远点（81.5% → 2:25）',
    !!lastAudio && lastAudio.startTime === 145 && lastAudio.seekCalls.length === 0 &&
      p5.data.displayTime === '2:25',
    JSON.stringify({ st: lastAudio && lastAudio.startTime, seeks: lastAudio && lastAudio.seekCalls,
      t: p5.data.displayTime }))

  // 旧后端没有 resume_position → 回退 max(last_position, coverage_seconds)
  api.getProgress = async () => ({
    coverage_percent: 81.5, coverage_seconds: 145, finished: false, last_position: 24,
  })
  const p6 = newReader()
  await p6.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  check('旧后端无 resume_position → 回退覆盖秒数续播',
    !!lastAudio && lastAudio.startTime === 145 && lastAudio.seekCalls.length === 0 &&
      p6.data.displayTime === '2:25',
    JSON.stringify({ st: lastAudio && lastAudio.startTime, seeks: lastAudio && lastAudio.seekCalls,
      t: p6.data.displayTime }))

  // iOS 倍速（甲方 2026-11-03 真机报障）：只在创建/点击那一下设置 playbackRate 会被系统
  // 静默忽略——锁屏回来"突然生效"，再点又失灵。修法：记住 desiredSpeed，在 canplay/play/
  // seeked/回前台后重设并读回。下面用"丢弃第一次写入"的桩件模拟 iOS。
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const p7 = newReader()
  await p7.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  let realRate = 1
  let drops = 0
  Object.defineProperty(lastAudio, 'playbackRate', {
    configurable: true,
    get: () => realRate,
    set: (v) => {
      if (drops > 0) { drops -= 1; return }  // 模拟 iOS 丢弃写入
      realRate = v
    },
  })
  drops = 2 // 暂停态写入全部被吞（含 _applySpeed 内的读回补写）
  p7.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  check('暂停时点倍速 → 记住目标值（不依赖点击瞬间写入）',
    p7.data.speed === 1.5 && p7._desiredSpeed === 1.5 && realRate === 1,
    JSON.stringify({ speed: p7.data.speed, desired: p7._desiredSpeed, rate: realRate }))
  lastAudio.emit('play')
  // 批 294：暂停态切档不做即时微 seek；起播后由 250ms 落地（此处用 0ms 走同一路径）写速率并落地
  p7._scheduleRateLanding(0)
  await tick()
  check('起播后自动重设倍速（丢弃一次写入仍由落地重设生效）',
    realRate === 1.5 && p7._desiredSpeed === 1.5,
    JSON.stringify({ rate: realRate, desired: p7._desiredSpeed }))
  realRate = 1 // 模拟 seek 后基础库把倍速打回 1.0
  lastAudio.emit('seeked')
  check('seek/续播后重设倍速', realRate === 1.5, JSON.stringify({ rate: realRate }))
  realRate = 1 // 模拟锁屏回来系统重置倍速且没有 onPlay
  p7.onShow()
  check('回前台（锁屏恢复）重设倍速', realRate === 1.5, JSON.stringify({ rate: realRate }))
  realRate = 1
  p7._speedDirty = true
  p7._speedRetryAt = 0
  lastAudio.emit('timeupdate')
  check('时间轴兜底重设倍速（无 onPlay 的中断恢复）', realRate === 1.5, JSON.stringify({ rate: realRate }))
  p7._clearSpeedTimers()
  p7._clearRateLandingTimer()

  // ---------- B7–B10（2026-10-31 第一百五十二批）：页面级竞态 ----------
  // 统一修法（docs/09 第一百五十二批）：请求序号/孩子比对——迟到的旧响应一律丢弃。
  // 构造手法：可控 Promise 的 api 桩 + 乱序 resolve（旧请求后回），断言过期响应不上屏。
  const sessionMod = require(path.join(__dirname, '..', 'miniapp', 'utils', 'session.js'))
  const mediaMod = require(path.join(__dirname, '..', 'miniapp', 'utils', 'media.js'))
  mediaMod.formatBooks = (items) => items
  mediaMod.formatBook = (b) => b || null

  function capturePage(rel) {
    let cfg = null
    const prevPage = global.Page
    global.Page = (opts) => { cfg = opts }
    require(path.join(__dirname, '..', 'miniapp', ...rel.split('/')))
    global.Page = prevPage
    if (!cfg) throw new Error('Page() 未被调用: ' + rel)
    const inst = Object.create(cfg)
    inst.data = JSON.parse(JSON.stringify(cfg.data || {}))
    inst.setData = function (patch) { Object.assign(this.data, patch) }
    return inst
  }

  function resolvableApi(fn) {
    // 每次调用产生一个可手动 resolve 的 Promise，并记录调用参数
    const calls = []
    const resolvers = []
    const stub = (...args) => new Promise((res) => { calls.push(args); resolvers.push(res) })
    stub.calls = calls
    stub.resolvers = resolvers
    stub.setImpl = fn
    return stub
  }

  // B7 打卡切月：旧月份响应不得按新月份渲染（勾错日期）
  api.getCheckins = resolvableApi()
  const checkin = capturePage('pages/member-pkg/checkin/checkin.js')
  checkin._childId = 7
  checkin._setMonth(2026, 9)
  const b7old = checkin.load()
  checkin._setMonth(2026, 10)
  const b7new = checkin.load()
  // 旧（9 月）请求后回：过期响应必须整体丢弃
  api.getCheckins.resolvers[0]({ dates: ['2026-09-05', '2026-09-06'], today_checked: false, current_streak: 9 })
  await b7old
  check('B7 切月后旧月份迟到响应不上屏',
    checkin.data.checkinDates.length === 0 && checkin.data.days.every((d) => d.blank || !d.checked),
    JSON.stringify({ dates: checkin.data.checkinDates, streak: checkin.data.currentStreak }))
  // 新（10 月）请求正常回：正常渲染
  api.getCheckins.resolvers[1]({ dates: ['2026-10-01'], today_checked: true, current_streak: 3 })
  await b7new
  check('B7 新月份响应正常渲染（勾对日期）',
    checkin.data.checkinDates.length === 1 && checkin.data.days.some((d) => !d.blank && d.checked) &&
      checkin.data.currentStreak === 3,
    JSON.stringify({ dates: checkin.data.checkinDates, streak: checkin.data.currentStreak }))

  // B8 书库：翻页途中改筛选，旧 page-2 响应不得 concat 进新列表、page/noMore 不得写乱
  api.listBooks = resolvableApi()
  const books = capturePage('pages/books/books.js')
  books.setData({ books: [{ id: 1, title: '第一页' }], page: 1, loading: false, noMore: false, loaded: true })
  const b8page2 = books.onReachBottom()
  books.onArChange({ detail: { value: 1 } }) // 翻页在途时改筛选 → reload（page 1，筛选 B）
  api.listBooks.resolvers[0]({ items: [{ id: 2, title: '旧筛选第二页' }, { id: 3 }, { id: 4 }, { id: 5 }, { id: 6 }, { id: 7 }, { id: 8 }, { id: 9 }, { id: 10 }, { id: 11 }], total: 99 })
  await tick()
  check('B8 翻页途中改筛选：旧 page-2 响应被丢弃',
    books.data.books.length === 1 && books.data.books[0].id === 1 && books.data.page === 1,
    JSON.stringify({ len: books.data.books.length, page: books.data.page, noMore: books.data.noMore }))
  api.listBooks.resolvers[1]({ items: [{ id: 11, title: '新筛选第一页' }], total: 1 })
  await tick()
  check('B8 新筛选响应正常上屏（page=1 / noMore 正确）',
    books.data.books.length === 1 && books.data.books[0].id === 11 && books.data.page === 1 &&
      books.data.noMore === true,
    JSON.stringify({ len: books.data.books.length, page: books.data.page, noMore: books.data.noMore }))

  // B9 消息切分类：旧分类响应不得覆盖新分类列表与未读数
  api.notifications = resolvableApi()
  const messages = capturePage('pages/order-pkg/messages/messages.js')
  messages.setData({ activeCat: '', list: [], total: 0, unread: 0, loading: false })
  const b9old = messages.load(true)
  messages.switchCat({ currentTarget: { dataset: { key: '资金' } } })
  api.notifications.resolvers[0]({ items: [{ id: 1, title: '旧分类消息' }], total: 5, unread: 3 })
  await b9old
  check('B9 切分类后旧分类迟到响应被丢弃',
    messages.data.list.length === 0 && messages.data.total === 0 && messages.data.unread === 0,
    JSON.stringify({ list: messages.data.list.length, total: messages.data.total, unread: messages.data.unread }))
  api.notifications.resolvers[1]({ items: [{ id: 2, title: '资金消息' }], total: 1, unread: 1 })
  await tick()
  check('B9 新分类响应正常上屏',
    messages.data.list.length === 1 && messages.data.list[0].id === 2 && messages.data.unread === 1,
    JSON.stringify({ list: messages.data.list.length, unread: messages.data.unread }))

  // B10 首页切孩：旧孩子的迟到响应不得把数字写上屏
  let currentChildNow = { id: 1, name: '大孩' }
  sessionMod.getCurrentChild = () => currentChildNow
  api.growthSummary = resolvableApi()
  const index = capturePage('pages/index/index.js')
  index.setData({ totalWords: null, points: null })
  const b10old = index.loadGrowth(1)
  currentChildNow = { id: 2, name: '二孩' } // 旧请求在途时切孩
  api.growthSummary.resolvers[0]({ words_total: 999, points_total: 77 })
  await b10old
  check('B10 切孩后旧孩子成长数字不上屏',
    index.data.totalWords === null && index.data.points === null && index.data.growthError === '',
    JSON.stringify({ w: index.data.totalWords, p: index.data.points }))
  const b10new = index.loadGrowth(2)
  api.growthSummary.resolvers[1]({ words_total: 50, points_total: 5 })
  await b10new
  check('B10 新孩子响应正常上屏',
    index.data.totalWords === 50 && index.data.points === 5,
    JSON.stringify({ w: index.data.totalWords, p: index.data.points }))

  // 批 255：首页「今日推荐」必须走 operation-slots（手动置顶 + AR 自动），
  // 而不是继续 listBooks 取最新 6 本（那是"配了运营位也不生效"的根因）。
  api.homeRecommend = async () => ({
    source: 'ar_auto',
    items: [{ book_id: 41, id: 41, title: 'AR Pick' }],
  })
  await index.loadRecommend(2)
  check('首页推荐走 operation-slots（AR 自动）',
    index.data.recommend.length === 1 &&
      index.data.recommend[0].title === 'AR Pick' &&
      index.data.recommendSource === 'ar_auto',
    JSON.stringify({ n: index.data.recommend.length, s: index.data.recommendSource }))

  // ---------- X-10（2026-12-07 上线前自检）：同意前置的客户端闭环 ----------
  // 背景：登录页原先在**拿到 token 之前**上报同意（必然 401 被吞），生产态同意前置生效后
  // 新用户第一次写操作就 403；而 request.js 没有 consent_required 的恢复路径。
  // 这里用桩件真跑两条链路：①403 → 确认 → 上报 → 重放一次；②登录成功后才上报同意。

  // ① request.js：403 consent_required → 弹确认 → POST /consent → 重放原请求（仅一次）
  const store = {}
  global.wx.getStorageSync = (k) => (k in store ? store[k] : '')
  global.wx.setStorageSync = (k, v) => { store[k] = v }
  const consentReqs = []
  let modalShown = 0
  let pendingModal = null
  let consented = false
  global.wx.showModal = (opts) => {
    modalShown += 1
    pendingModal = opts // 不自动确认：先验证并发去重，再由用例点「同意」
  }
  global.wx.request = (opts) => {
    consentReqs.push(opts.url)
    if (String(opts.url).indexOf('/api/miniapp/consent') !== -1) {
      consented = true
      opts.success({ statusCode: 200, data: { policy_version: 'v-test' }, headers: {} })
      return
    }
    if (!consented) {
      opts.success({
        statusCode: 403,
        data: { detail: '请先阅读并同意《隐私政策》后再操作', error_code: 'consent_required' },
        headers: {},
      })
      return
    }
    opts.success({ statusCode: 200, data: { ok: true }, headers: {} })
  }
  const consentP1 = req.post('/api/miniapp/orders', {})
  // 第二个并发写请求立刻挂上 catch，避免 Node 报 unhandled rejection
  const consentP2 = req.post('/api/miniapp/orders', {}).then(
    () => 'resolved',
    (e) => e.errorCode || 'rejected'
  )
  check('X-10 并发 403 只弹一个确认框（不叠加）', modalShown === 1, String(modalShown))
  check('X-10 弹窗期间第二个请求直接失败、不抢着重放',
    consentReqs.length === 2 && (await consentP2) === 'consent_required',
    JSON.stringify(consentReqs))
  pendingModal.success({ confirm: true })
  const consentRetryResult = await consentP1
  check('X-10 同意上报先于重放（且只重放一次）',
    consentReqs.length === 4 &&
      consentReqs[2].indexOf('/api/miniapp/consent') !== -1 &&
      consentReqs[3].indexOf('/api/miniapp/orders') !== -1,
    JSON.stringify(consentReqs))
  check('X-10 同意后原请求重放成功（业务结果返回给页面）',
    !!consentRetryResult && consentRetryResult.ok === true,
    JSON.stringify(consentRetryResult))
  check('X-10 同意成功 → 本地记下服务端政策版本',
    store.privacy_agreed_version === 'v-test', JSON.stringify(store))
  global.wx.request = defaultWxRequest

  // ② login.js：同意上报必须发生在 token 写入之后（原先在登录前 401 被吞）
  const loginApi = require(path.join(__dirname, '..', 'miniapp', 'utils', 'api.js'))
  const loginApp = { globalData: { token: '', userInfo: null } }
  global.getApp = () => loginApp
  global.wx.reLaunch = () => {}
  global.wx.showToast = () => {}
  let reported = null
  loginApi.recordConsent = (action, source) => {
    reported = { action, source, tokenAtCall: loginApp.globalData.token }
    return Promise.resolve({ policy_version: 'v-test' })
  }
  const loginPage = capturePage('pages/login/login.js')
  loginPage._enterApp({ token: 'tok-login', parent: { id: 1 }, children: [{ id: 7 }] })
  check('X-10 登录成功后才上报同意（调用时 token 已就位）',
    !!reported && reported.tokenAtCall === 'tok-login' && reported.action === 'grant' && reported.source === 'login',
    JSON.stringify(reported))

  // ③ 演示态名片页：后端海报 404，页面不得再渲染分享入口（把限制显示成故障）
  const profileWxml = readMini('pages/circle/profile.wxml')
  const profileJs = readMini('pages/circle/profile.js')
  check('演示态名片页不渲染「分享名片」',
    profileWxml.indexOf('wx:if="{{!demoMode}}"') !== -1 &&
      profileJs.indexOf('demoMode') !== -1 &&
      profileJs.indexOf('onSharePoster') !== -1,
    profileWxml.length)

  // ---------- 批 252（2026-12-07）：阅读记录 / 阅读小结周期 / 播放结束口径 ----------
  // ① 播放结束位置：整秒误差吸附 100%，短音频不虚报
  const playback = require(path.join(__dirname, '..', 'miniapp', 'utils', 'playback.js'))
  check('播放结束：登记 178s / 实际 177.4s → 记满 178（不再 97.x%）',
    playback.endPosition(178, 177.4, 176) === 178, String(playback.endPosition(178, 177.4, 176)))
  check('播放结束：登记 178s / 实际 60s → 如实 60（不虚报 100%）',
    playback.endPosition(178, 60, 59) === 60, String(playback.endPosition(178, 60, 59)))
  check('播放结束：iOS duration=0、末位 177 → 吸附 178',
    playback.endPosition(178, 0, 177) === 178, String(playback.endPosition(178, 0, 177)))
  check('播放结束：iOS duration=0、末位 100 → 100',
    playback.endPosition(178, 0, 100) === 100, String(playback.endPosition(178, 0, 100)))

  // ② 阅读小结四个 chip（本周/上周/本月/上月；默认本周）
  const reportWxml = readMini('pages/member-pkg/report/report.wxml')
  const reportJs = readMini('pages/member-pkg/report/report.js')
  check('阅读小结有四个周期 chip',
    ['weekly_current', 'weekly', 'monthly_current', 'monthly'].every(
      (k) => reportWxml.indexOf(`data-kind="${k}"`) !== -1
    ), reportWxml.length)
  check('阅读小结默认本周（kind=weekly_current）',
    reportJs.indexOf("kind: 'weekly_current'") !== -1, reportJs.length)

  // ③ 我的页两个入口：阅读记录（新）+ 阅读评语（原阅读记录改名）
  const memberWxml2 = readMini('pages/member/member.wxml')
  check('我的页同时有「阅读记录」「阅读评语」',
    memberWxml2.indexOf('goReadingRecords') !== -1 &&
      memberWxml2.indexOf('goObservation') !== -1 &&
      memberWxml2.indexOf('阅读评语') !== -1,
    memberWxml2.length)

  // ④ 阅读记录页：注册 + 行为（完播 → 重新阅读；测验文案）
  const appJson = require(path.join(__dirname, '..', 'miniapp', 'app.json'))
  const memberPkg = (appJson.subPackages || []).find((p) => p.root === 'pages/member-pkg')
  check('app.json 已注册阅读记录页',
    !!memberPkg && memberPkg.pages.indexOf('reading-record/reading-record') !== -1,
    JSON.stringify(memberPkg && memberPkg.pages))
  api.readingRecords = async () => [
    {
      book_id: 31, title: 'Dog Man', cover_url: null, has_audio: true, book_status: 1,
      last_read_at: '2026-12-07T10:20:00', progress_percent: 100, finished: true,
      words: 2500, points: 20,
      quiz: { attempts: 2, passed: true, best_score: 8, total_questions: 10 },
    },
  ]
  sessionMod.resolveChildId = () => 7
  const recordPage = capturePage('pages/member-pkg/reading-record/reading-record.js')
  recordPage.onLoad({ child_id: '7', child_name: '小明' })
  recordPage.onShow()
  await tick(); await tick(); await tick()
  const rec = recordPage.data.rows[0]
  check('阅读记录页渲染：完播 → 重新阅读 + 小挑战已通过',
    !!rec && rec.actionText === '重新阅读' && rec.quizText.indexOf('小挑战已通过') !== -1,
    JSON.stringify(rec && { a: rec.actionText, q: rec.quizText }))
  check('阅读记录页失败/空不伪装（loading 结束且有行）',
    recordPage.data.loading === false && recordPage.data.loadError === '',
    JSON.stringify({ l: recordPage.data.loading, e: recordPage.data.loadError }))

  // ---------- 批 268（2026-12-09）：P1-04 幂等键（下单 / Quiz 重试复用） ----------
  const requestKey = require(path.join(__dirname, '..', 'miniapp', 'utils', 'request-key.js'))
  const key1 = requestKey.next('t')
  const key2 = requestKey.next('t')
  check('幂等键：同前缀连续两次不重复',
    key1 !== key2 && key1.indexOf('t-') === 0 && key2.indexOf('t-') === 0,
    JSON.stringify([key1, key2]))
  // 批 293（P2-10）：原 290B 源码字符串断言已改为下方真实行为桩件
  // （幂等键提交体/购买键/入场券/下拉刷新/空题库/演示态/短票续期/登出撤销）。

  // ---------- 批 287（2026-12-15）：小程序全面质检回归（行为桩件） ----------
  // 直接跑真实页面/工具模块：竞态乱序、错误态重试语义、生命周期与本地会话清理。
  const mediaTicket = require(path.join(__dirname, '..', 'miniapp', 'utils', 'media-ticket.js'))
  const appCfg = { globalData: { baseURL: 'http://test', token: 'TOK-OLD', userInfo: {}, currentChild: {} } }
  global.getApp = () => appCfg
  global.wx.getStorageSync = (k) => (k in store ? store[k] : '')
  global.wx.setStorageSync = (k, v) => { store[k] = v }
  global.wx.removeStorageSync = (k) => { delete store[k] }

  // 批 290A（P0-10 / S616）：购买幂等键持久化行为
  const orderKeyStore = require(path.join(__dirname, '..', 'miniapp', 'utils', 'order-key-store.js'))
  let keySeq = 0
  const genKey = () => `ord-${++keySeq}`
  const k1 = orderKeyStore.getOrCreate(7, 'formal_fee', genKey)
  const k2 = orderKeyStore.getOrCreate(7, 'formal_fee', genKey)
  check('购买幂等键：同孩子同类型重复取复用同一键（重试建单不换键）',
    k1 === k2 && keySeq === 1, JSON.stringify({ k1, k2, n: keySeq }))
  const k3 = orderKeyStore.getOrCreate(8, 'formal_fee', genKey)
  check('购买幂等键：不同孩子独立', k3 !== k1 && keySeq === 2, JSON.stringify({ k3, n: keySeq }))
  orderKeyStore.clear(7, 'formal_fee')
  const k4 = orderKeyStore.getOrCreate(7, 'formal_fee', genKey)
  check('购买幂等键：支付成功清除后新购买才生成新键',
    k4 !== k1 && keySeq === 3, JSON.stringify({ k4, n: keySeq }))
  delete store.order_keys_7
  delete store.order_keys_8

  // ① 媒体短票代数：clear() 后在途旧响应不得回写内存/storage
  const origPost = req.post
  let resolveOldTicket = null
  req.post = () => new Promise((res) => { resolveOldTicket = res })
  store.token = 'TOK-TICKET'
  store.media_ticket = { ticket: 'STALE', expires_at: Date.now() + 600000 }
  mediaTicket.clear()
  const oldTicketPromise = mediaTicket.ensure(true)
  mediaTicket.clear()
  resolveOldTicket({ ticket: 'OLD-TICKET', expires_in: 600 })
  const oldTicketResult = await oldTicketPromise
  check('媒体短票 clear 后旧在途响应作废（不回写 storage/内存）',
    oldTicketResult === '' && mediaTicket.get() === '' && !store.media_ticket,
    JSON.stringify({ r: oldTicketResult, g: mediaTicket.get(), s: store.media_ticket }))
  req.post = origPost

  // ② 登出：本地立即清理（应用被杀/重启不会复活旧登录态），撤销请求仍带旧 token 发出
  let logoutHeader = ''
  let logoutDone = null
  store.token = 'TOK-LOGOUT'
  delete store.demo_mode
  delete store.parent
  delete store.children
  delete store.currentChildId
  const logoutApp = { globalData: { baseURL: 'http://test', token: 'TOK-LOGOUT', userInfo: {}, currentChild: {} } }
  global.getApp = () => logoutApp
  global.wx.getNetworkType = (opts) => setTimeout(() => opts.success({ networkType: 'wifi' }), 5)
  global.wx.request = (opts) => {
    logoutHeader = (opts.header && opts.header.Authorization) || ''
    logoutDone = opts
    setTimeout(() => opts.success({ statusCode: 200, data: { ok: true }, headers: {} }), 5)
  }
  sessionMod.logout()
  check('登出同步清本地会话（不等网络回调）',
    !store.token && logoutApp.globalData.token === '', JSON.stringify({ t: store.token, g: logoutApp.globalData.token }))
  await new Promise((r) => setTimeout(r, 30))
  check('登出撤销请求仍携带旧 token 发出（请求层同步捕获凭证）',
    logoutHeader === 'Bearer TOK-LOGOUT' && !!logoutDone,
    JSON.stringify({ h: logoutHeader, called: !!logoutDone }))

  // 批 290B（P1-18 / S676）：skipNetworkCheck 不等 getNetworkType 回调即发出（模拟退出瞬间杀进程）
  let skipCalled = false
  let skipHeader = ''
  logoutApp.globalData.token = 'TOK-SKIP'
  store.token = 'TOK-SKIP'
  global.wx.getNetworkType = () => {} // 回调永不触发
  global.wx.request = (opts) => {
    skipCalled = true
    skipHeader = (opts.header && opts.header.Authorization) || ''
    opts.success({ statusCode: 200, data: { ok: true }, headers: {} })
  }
  const skipPromise = req.post('/api/miniapp/logout', {}, { skipNetworkCheck: true })
  check('skipNetworkCheck：不等网络检测回调即带旧 token 发出撤销请求',
    skipCalled === true && skipHeader === 'Bearer TOK-SKIP',
    JSON.stringify({ skipCalled, skipHeader }))
  await skipPromise
  global.wx.getNetworkType = (opts) => opts.success({ networkType: 'wifi' })
  global.wx.request = defaultWxRequest

  // ③ refreshChildren：服务端明确 [] 如实清空；形状异常/超时保留旧缓存
  store.token = 'TOK-CHILD'
  store.children = [{ id: 9, name: '旧孩' }]
  store.currentChildId = 9
  api.myChildren = async () => ({ children: [] })
  const emptyRefreshed = await sessionMod.refreshChildren(true)
  check('refreshChildren 收到 [] 清空缓存与 currentChildId',
    emptyRefreshed === true && Array.isArray(store.children) && store.children.length === 0 &&
      !store.currentChildId,
    JSON.stringify({ ok: emptyRefreshed, c: store.children, id: store.currentChildId }))
  store.children = [{ id: 9, name: '旧孩' }]
  store.currentChildId = 9
  api.myChildren = async () => ({})
  const badRefreshed = await sessionMod.refreshChildren(true)
  check('refreshChildren 响应形状异常保留旧缓存',
    badRefreshed === false && store.children.length === 1 && String(store.currentChildId) === '9',
    JSON.stringify({ ok: badRefreshed, c: store.children, id: store.currentChildId }))

  // ④ 留言/消息翻页：失败不推进 _page（重试同页，不再跳过失败页）
  let msgArgs = null
  let msgReject = null
  api.notifications = (...args) => new Promise((_res, rej) => { msgArgs = args; msgReject = rej })
  messages.setData({ list: [{ id: 1 }], total: 100, loading: false, listError: '', error: false })
  messages._page = 1
  const msgFail = messages.load(false)
  await tick()
  check('消息翻页失败前请求 page=2', msgArgs && msgArgs[0] === 2, JSON.stringify(msgArgs))
  msgReject(new Error('fail'))
  await msgFail
  check('消息翻页失败不推进页码', messages._page === 1, String(messages._page))
  api.notifications = async (...args) => {
    msgArgs = args
    return { items: [{ id: 2, read: false, created_at: '2026-12-15 10:00' }], total: 100, unread: 1 }
  }
  await messages.load(false)
  check('消息重试仍拉失败页同一页码（不跳页）',
    msgArgs && msgArgs[0] === 2 && messages._page === 2, JSON.stringify({ a: msgArgs, p: messages._page }))

  // ⑤ 阅读小结切周期：旧周期响应后到不得覆盖新周期（数字与图片不得串周期）
  let reportImgArg = ''
  api.report = resolvableApi()
  api.reportImageUrl = (kind) => { reportImgArg = kind; return '/img/' + kind }
  const reportPage = capturePage('pages/member-pkg/report/report.js')
  reportPage._childId = 7
  const rpOld = reportPage.load()
  reportPage.setData({ kind: 'monthly_current' })
  const rpNew = reportPage.load()
  api.report.resolvers[0]({ period_label: '上周', books: 1 })
  await rpOld
  check('小结切周期后旧周期响应被丢弃', reportPage.data.report === null, JSON.stringify(reportPage.data.report))
  api.report.resolvers[1]({ period_label: '本月', books: 2 })
  await rpNew
  check('小结新周期响应正常且图片用当前周期',
    reportPage.data.report && reportPage.data.report.books === 2 &&
      reportPage.data.imageUrl === '/img/monthly_current' && reportImgArg === 'monthly_current',
    JSON.stringify({ r: reportPage.data.report, u: reportPage.data.imageUrl }))

  // ⑥ 阅读榜切周期：旧周期响应后到不得覆盖新周期
  api.leaderboard = resolvableApi()
  const boardPage = capturePage('pages/member-pkg/leaderboard/leaderboard.js')
  boardPage._childId = 7
  const bdOld = boardPage.load()
  boardPage.onPeriod({ currentTarget: { dataset: { key: 'month' } } })
  api.leaderboard.resolvers[0]({ title: '周榜', entries: [] })
  await bdOld
  check('榜单切周期后旧周期响应被丢弃', boardPage.data.board === null, JSON.stringify(boardPage.data.board))
  api.leaderboard.resolvers[1]({ title: '月榜', entries: [] })
  await tick(); await tick()
  check('榜单新周期响应正常上屏', boardPage.data.board && boardPage.data.board.title === '月榜',
    JSON.stringify(boardPage.data.board))

  // ⑦ 权益转让条件：改选孩子立即清旧结论 + 旧查询响应不覆盖新组合
  api.transferConditions = resolvableApi()
  const transferPage = capturePage('pages/order-pkg/benefit-transfer/benefit-transfer.js')
  transferPage.setData({ sourceId: 1, targetId: 2, conditions: [{ name: '旧', ok: true }], allOk: true })
  const trOld = transferPage.check()
  check('转让改选孩子先清旧条件与 allOk',
    transferPage.data.conditions === null && transferPage.data.allOk === false,
    JSON.stringify({ c: transferPage.data.conditions, a: transferPage.data.allOk }))
  transferPage.setData({ targetId: 3 })
  const trNew = transferPage.check()
  api.transferConditions.resolvers[0]({ conditions: [{ name: '旧', ok: true }] })
  await trOld
  check('转让旧组合条件响应被丢弃',
    transferPage.data.conditions === null && transferPage.data.allOk === false,
    JSON.stringify(transferPage.data))
  api.transferConditions.resolvers[1]({ conditions: [{ name: '新', ok: false }] })
  await trNew
  check('转让新组合条件正常上屏',
    transferPage.data.conditions && transferPage.data.conditions.length === 1 &&
      transferPage.data.conditions[0].name === '新' && transferPage.data.allOk === false,
    JSON.stringify(transferPage.data))

  // ⑧ 书架切孩子：旧数据立即清场，请求带新孩子
  sessionMod.ensureLogin = () => true
  let shelfChild = { id: 1, name: '大孩' }
  sessionMod.getCurrentChild = () => shelfChild
  api.currentBorrows = async () => []
  api.listFavorites = async () => []
  api.listReservations = async () => []
  api.passedBooks = async () => []
  const shelfPage = capturePage('pages/shelf/shelf.js')
  shelfPage._loadedChildId = '1'
  shelfPage.setData({
    childId: 1, borrows: [{ record_id: 1, title: '旧孩子在借' }],
    favorites: [{ id: 2, title: '旧孩子收藏' }], borrowCount: 1,
  })
  shelfChild = { id: 2, name: '二孩' }
  shelfPage.onShow()
  check('书架切孩子立即清空旧孩子列表',
    shelfPage.data.childId === 2 && shelfPage.data.borrows.length === 0 &&
      shelfPage.data.favorites.length === 0 && shelfPage.data.borrowCount === 0,
    JSON.stringify({ c: shelfPage.data.childId, b: shelfPage.data.borrows.length }))

  // ⑨ 入场券：首屏网络失败点「重试」必须重拉（不是返回）；终态失效才回列表
  api.myEnrollments = async () => { const e = new Error('网络异常'); e.statusCode = 0; throw e }
  const ticketPage = capturePage('pages/activity-pkg/ticket/ticket.js')
  ticketPage._childId = 7
  ticketPage._enrollmentId = 1
  ticketPage._scheduleTicketDraw = () => {}
  ticketPage._boostBrightness = () => {}
  ticketPage._restoreBrightness = () => {}
  await ticketPage.load()
  check('入场券首屏失败为可重试态（不清成终态）',
    ticketPage.data.loadError === true && ticketPage.data.terminalError === false &&
      ticketPage.data.enrollment === null,
    JSON.stringify({ e: ticketPage.data.loadError, t: ticketPage.data.terminalError }))
  api.myEnrollments = async () => [{
    id: 1, status: 'enrolled', ticket_code: 'TK2026121500000001',
    activity_title: '活动', activity_start_at: '2026-12-15 10:00',
  }]
  await ticketPage.onBackToList()
  check('入场券失败后点重试重新加载成功',
    ticketPage.data.loadError === false && !!ticketPage.data.enrollment,
    JSON.stringify({ e: ticketPage.data.loadError, has: !!ticketPage.data.enrollment }))
  api.myEnrollments = async () => []
  await ticketPage.load()
  let ticketWentBack = false
  let ticketRelauched = ''
  global.wx.navigateBack = () => { ticketWentBack = true }
  global.wx.reLaunch = (opts) => { ticketRelauched = (opts && opts.url) || '' }
  ticketPage.onBackToList()
  // 批 290B（P1-06 / S679）：终态失效改为回活动列表（原先 navigateBack 回活动详情）
  check('入场券终态失效点按钮回到活动列表',
    ticketPage.data.terminalError === true && ticketPage.data.enrollment === null &&
      ticketWentBack === false && ticketRelauched === '/pages/activity-pkg/activity-list/activity-list',
    JSON.stringify({ t: ticketPage.data.terminalError, back: ticketWentBack, url: ticketRelauched }))

  // ⑩ 活动详情：首屏 onShow 不得把 _loadedOnce 复位（否则首次返回页静默刷新被跳过）
  sessionMod.resolveChildId = () => 7
  const adResolvers = []
  api.activityDetail = (...args) => new Promise((res) => adResolvers.push(res))
  const activityPage = capturePage('pages/activity-pkg/activity-detail/activity-detail.js')
  const adLoadP = activityPage.onLoad({ id: '5' })
  activityPage.onShow()
  await tick(); await tick()
  check('活动详情首屏只加载一次', adResolvers.length === 1, String(adResolvers.length))
  adResolvers[0]({
    id: 5, title: '活动', start_at: '2099-01-01 10:00:00', fee: '0', fee_display: '免费',
    description: '', detail_blocks: [], my_enrollment: null, is_past: false, started: false,
    quota_used: 0, quota_left: 10, max_quota: 10, full: false, member_only: false,
  })
  await adLoadP; await tick(); await tick()
  activityPage.onShow()
  await tick()
  check('活动详情返回页触发静默刷新（_loadedOnce 不被 await 复位）',
    adResolvers.length === 2, String(adResolvers.length))

  // ⑪ reader 卸载后详情迟到不再创建音频实例（防卸载后音频泄漏）
  const audioBeforeUnload = lastAudio
  let resolveUnloadDetail = null
  api.getBookDetail = () => new Promise((res) => { resolveUnloadDetail = res })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const readerUnload = newReader()
  const unloadLoad = readerUnload.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  readerUnload.onUnload()
  resolveUnloadDetail({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  await unloadLoad; await tick(); await tick()
  check('reader 卸载后迟到详情不再创建音频实例',
    readerUnload._audio === null && lastAudio === audioBeforeUnload,
    JSON.stringify({ audio: !!readerUnload._audio, same: lastAudio === audioBeforeUnload }))

  // ---------- 批 292（2026-12-17）：上线前最终审查小程序阻断回归（行为桩件） ----------

  function captureFresh(rel) {
    const full = path.join(__dirname, '..', 'miniapp', ...rel.split('/'))
    try { delete require.cache[require.resolve(full)] } catch (e) { /* ignore */ }
    return capturePage(rel)
  }
  const errorsMod = require(path.join(__dirname, '..', 'miniapp', 'utils', 'errors.js'))
  const localSessionMod = require(path.join(__dirname, '..', 'miniapp', 'utils', 'local-session.js'))

  // P0-03：A 账号在途 refreshChildren 不得覆盖 B 账号孩子/currentChildId；登出后节流重置
  store.token = 'TOK-A'
  store.children = [{ id: 11, name: 'A孩' }]
  store.currentChildId = 11
  let resolveAChildren = null
  api.myChildren = () => new Promise((res) => { resolveAChildren = res })
  const aRefresh = sessionMod.refreshChildren(true)
  localSessionMod.clearLocalSession()
  store.token = 'TOK-B'
  store.parent = { id: 2 }
  store.children = [{ id: 22, name: 'B孩' }]
  store.currentChildId = 22
  resolveAChildren({ children: [{ id: 901, name: 'A-陈旧孩' }] })
  const aRefreshResult = await aRefresh
  check('P0-03 跨账号：A 账号在途孩子响应不得覆盖 B 账号缓存',
    aRefreshResult === false &&
      store.children.length === 1 && store.children[0].id === 22 &&
      String(store.currentChildId) === '22',
    JSON.stringify({ r: aRefreshResult, children: store.children, cur: store.currentChildId }))
  api.myChildren = async () => ({ children: [{ id: 22, name: 'B孩' }] })
  const bRefresh = await sessionMod.refreshChildren()
  check('P0-03 清会话后新账号可立即刷新（不被 30s 节流挡住）',
    bRefresh === true, JSON.stringify({ bRefresh }))

  // P0-02：onLoad 未等 loadConfigs() 即同步渲染 book/参数占位
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.getQuiz = async () => ({ status: 'locked', questions: [] })
  api.currentBorrows = async () => []
  api.listReservations = async () => []
  api.listFavorites = async () => []
  const readerFast = newReader()
  const readerLoadP = readerFast.onLoad({ book_id: '31', book_title: encodeURIComponent('占位书'), child_id: '7' })
  check('P0-02 reader：onLoad 未等 configs 即同步渲染 book 占位',
    !!readerFast.data.book && readerFast.data.book.id === 31 &&
      readerFast.data.book.title === '占位书',
    JSON.stringify(readerFast.data.book))
  await readerLoadP; await tick(); await tick()
  const fastAudio = lastAudio
  readerFast.onUnload()
  check('P0-02 reader：onLoad 完成后详情/音频正常初始化', !!(fastAudio && fastAudio.src), String(fastAudio && fastAudio.src))

  const detailResolvers = []
  api.getBookDetail = () => new Promise((res) => detailResolvers.push(res))
  const bdPage = captureFresh('pages/reading-pkg/book-detail/book-detail.js')
  const bdLoadP = bdPage.onLoad({ book_id: '31', child_id: '7' })
  check('P0-02 book-detail：onLoad 未等 configs/detail 即渲染 book 占位 + loading',
    !!bdPage.data.book && bdPage.data.book.id === 31 && bdPage.data.loading === true,
    JSON.stringify({ book: bdPage.data.book, loading: bdPage.data.loading }))
  await bdLoadP
  detailResolvers[0]({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  await tick(); await tick()
  check('P0-02 book-detail：详情返回后 loading 关闭', bdPage.data.loading === false, String(bdPage.data.loading))

  // 批 300（2026-12-21 客户需求）：书籍详情页点击封面全屏预览
  const bdWxml300 = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'book-detail', 'book-detail.wxml'),
    'utf8')
  check('批300 book-detail 真实封面绑定 onPreviewCover（占位图不绑定）',
    /<image[^>]*class="hero-cover"[^>]*bindtap="onPreviewCover"/.test(bdWxml300) &&
      !/<image[^>]*class="hero-cover hero-cover-empty"[^>]*bindtap=/.test(bdWxml300),
    bdWxml300.slice(0, 600))
  const previewCalls300 = []
  const origPreviewImage300 = global.wx.previewImage
  const origToast300 = global.wx.showToast
  let toast300 = ''
  global.wx.previewImage = (opts) => {
    previewCalls300.push(opts)
    if (opts.fail) opts.fail(new Error('preview failed'))
  }
  global.wx.showToast = (opts) => { toast300 = String((opts && opts.title) || '') }
  const bdCover300 = captureFresh('pages/reading-pkg/book-detail/book-detail.js')
  const coverUrl300 = 'https://api.test/uploads/cover/31.jpg?ticket=T300'
  bdCover300.setData({ book: { ...(bdCover300.data.book || {}), cover_url: coverUrl300 } })
  bdCover300.onPreviewCover()
  check('批300 book-detail 点击封面调用 wx.previewImage（current/urls 均为封面地址）',
    previewCalls300.length === 1 && previewCalls300[0].current === coverUrl300 &&
      Array.isArray(previewCalls300[0].urls) && previewCalls300[0].urls.length === 1 &&
      previewCalls300[0].urls[0] === coverUrl300,
    JSON.stringify(previewCalls300))
  check('批300 book-detail 预览失败给可见提示',
    toast300.indexOf('封面预览失败') !== -1, toast300)
  bdCover300.setData({ book: { ...(bdCover300.data.book || {}), cover_url: '' } })
  bdCover300.onPreviewCover()
  check('批300 book-detail 无封面占位不触发预览', previewCalls300.length === 1,
    String(previewCalls300.length))
  if (origPreviewImage300 === undefined) delete global.wx.previewImage
  else global.wx.previewImage = origPreviewImage300
  global.wx.showToast = origToast300

  // 批 302（2026-12-21 客户反馈）：成功页按钮高度回归 + 详情页底部留白覆盖固定操作栏
  const shareWxss302 = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'circle', 'share.wxss'), 'utf8')
  check('批302 晒成就成功页按钮作用域 min-height:0 + padding:12rpx（高度减半）',
    /\.success-btns \.btn-primary,\s*\n\s*\.success-btns \.btn-secondary \{[\s\S]*?min-height: 0;[\s\S]*?padding: 12rpx 0;/.test(shareWxss302),
    shareWxss302.slice(-600))
  const bdWxss302 = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'book-detail', 'book-detail.wxss'),
    'utf8')
  check('批302 详情页底部留白 calc(300rpx + 安全区) 覆盖固定操作栏（通过测验可滚到底）',
    /\.page-bg \{[\s\S]*?padding-bottom: calc\(300rpx \+ env\(safe-area-inset-bottom\)\);/.test(bdWxss302),
    bdWxss302.slice(0, 420))

  const quizPage = captureFresh('pages/reading-pkg/quiz/quiz.js')
  const quizLoadP = quizPage.onLoad({ book_id: '31', child_id: '7' })
  check('P0-02 quiz：onLoad 同步绑定参数并进入 loading（不先等 configs）',
    quizPage.data.bookId === 31 && quizPage.data.loading === true,
    JSON.stringify({ b: quizPage.data.bookId, l: quizPage.data.loading }))
  await quizLoadP; await tick(); await tick()
  check('P0-02 quiz：加载完成后 loading 关闭', quizPage.data.loading === false, String(quizPage.data.loading))

  // P0-01：音频 onError 自动换票重建最多 1 次（连续错误不再无限增长实例）
  const origEnsure = mediaTicket.ensure
  const origCreateAudio = global.wx.createInnerAudioContext
  let ensureCalls = 0
  mediaTicket.ensure = async () => { ensureCalls += 1; return 'T-NEW' }
  global.wx.createInnerAudioContext = () => origCreateAudio()
  delete store.media_ticket
  store.token = ''
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const pErr = newReader()
  await pErr.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const firstAudio = lastAudio
  firstAudio.emit('error')
  await new Promise((r) => setTimeout(r, 260)); await tick()
  const secondAudio = lastAudio
  check('P0-01 onError 首次自动换票重建音频一次',
    ensureCalls === 2 && secondAudio !== firstAudio && !secondAudio.destroyed,
    JSON.stringify({ ensureCalls, changed: secondAudio !== firstAudio }))
  for (let i = 0; i < 5; i++) secondAudio.emit('error')
  await new Promise((r) => setTimeout(r, 100)); await tick()
  check('P0-01 连续 5 次 onError 不再自动重建（每页最多 1 次）',
    ensureCalls === 2 && lastAudio === secondAudio && pErr.data.canRetry === true,
    JSON.stringify({ ensureCalls, same: lastAudio === secondAudio, canRetry: pErr.data.canRetry }))
  pErr.onUnload()
  mediaTicket.ensure = origEnsure
  global.wx.createInnerAudioContext = origCreateAudio

  // P1-03：同答案重复点击保留提交幂等键；改答案才清键
  const quizPick = captureFresh('pages/reading-pkg/quiz/quiz.js')
  quizPick.setData({ current: 0, answers: [0], selected: 0 })
  quizPick._submitKey = 'KEY-SAME'
  quizPick.onPick({ currentTarget: { dataset: { index: 0 } } })
  check('P1-03 同答案重复点击保留提交幂等键', quizPick._submitKey === 'KEY-SAME', String(quizPick._submitKey))
  quizPick.onPick({ currentTarget: { dataset: { index: 1 } } })
  check('P1-03 答案变更清空未确认的提交键', quizPick._submitKey === null, String(quizPick._submitKey))

  // P1-04：demo_scope 各页统一提示、隐藏重试（活动列表拆 myEnrollments，不整页报错）
  sessionMod.ensureLogin = () => true
  sessionMod.getCurrentChild = () => ({ id: 7, name: '孩' })
  const demoErr = new Error('演示模式不展示订单、资金、报告等个人数据')
  demoErr.errorCode = 'demo_scope'
  demoErr.demoScope = true
  demoErr.statusCode = 403
  api.listActivities = async () => ({
    rows: [{ id: 1, title: '活动A', fee_display: '免费' }],
    meta: { truncated: false, limit: 50 },
  })
  api.myEnrollments = async () => { throw demoErr }
  api.activitiesPast = async () => ({ items: [] })
  const alPage = captureFresh('pages/activity-pkg/activity-list/activity-list.js')
  alPage._childId = 7
  await alPage.load()
  check('P1-04 活动列表 demo 403：活动正常渲染、我的报名单独降级不整页报错',
    alPage.data.activities.length === 1 && alPage.data.myDemoBlocked === true &&
      alPage.data.loadError === false && alPage.data.myDemoHint.indexOf('演示模式') !== -1,
    JSON.stringify({ a: alPage.data.activities.length, d: alPage.data.myDemoBlocked, e: alPage.data.loadError }))

  // 批 303（MINI-02 / S600）：活动详情演示态隐藏真实报名/签到码 + 只读提示
  api.activityDetail = async () => ({
    id: 5, title: '演示活动', start_at: '2099-01-01 10:00:00', end_at: '2099-01-01 12:00:00',
    location: '馆内', fee: '0', fee_display: '免费', description: '', detail_blocks: [],
    my_enrollment: {
      id: 9, activity_id: 5, child_id: 7, status: 'enrolled',
      ticket_code: 'TK-REAL', checked_in_at: null,
    },
    is_past: false, started: false, quota_used: 0, quota_left: 10, max_quota: 10, full: false,
    member_only: false,
  })
  store.demo_mode = true
  const adDemo303 = captureFresh('pages/activity-pkg/activity-detail/activity-detail.js')
  await adDemo303.onLoad({ id: '5', child_id: '7' })
  await tick(); await tick(); await tick()
  check('批303 MINI-02 活动详情演示态隐藏真实报名/签到码并标记只读',
    adDemo303.data.demoMode === true && adDemo303.data.activity &&
      adDemo303.data.activity.my_enrollment === null &&
      adDemo303.data.canShowTicket === false && adDemo303.data.stripTitle === '',
    JSON.stringify({
      d: adDemo303.data.demoMode,
      me: adDemo303.data.activity && adDemo303.data.activity.my_enrollment,
      t: adDemo303.data.stripTitle,
    }))
  delete store.demo_mode

  // 批 303（MINI-03）：首进 onShow 不重复请求；返回页 onShow 仍刷新
  const counts303 = { progress: 0, fav: 0, borrows: 0, quiz: 0 }
  api.getBookDetail = async () => ({ ...detail })
  api.getProgress = async () => {
    counts303.progress += 1
    return { coverage_percent: 0, finished: false, last_position: 0 }
  }
  api.listFavorites = async () => { counts303.fav += 1; return [] }
  api.currentBorrows = async () => { counts303.borrows += 1; return [] }
  api.listReservations = async () => []
  api.getQuiz = async () => {
    counts303.quiz += 1
    return { status: 'locked', questions: [] }
  }
  const bdFirst303 = captureFresh('pages/reading-pkg/book-detail/book-detail.js')
  const bdFirstP303 = bdFirst303.onLoad({ book_id: '31', child_id: '7' })
  bdFirst303.onShow()
  await bdFirstP303
  await tick(); await tick()
  check('批303 MINI-03 book-detail 首进 onShow 不重复发进度/收藏/借阅/测验请求',
    counts303.progress === 1 && counts303.fav === 1 && counts303.borrows === 1 && counts303.quiz === 1,
    JSON.stringify(counts303))
  bdFirst303.onShow()
  await tick(); await tick()
  check('批303 MINI-03 book-detail 返回页 onShow 仍正常刷新',
    counts303.progress === 2 && counts303.fav === 2 && counts303.borrows === 2 && counts303.quiz === 2,
    JSON.stringify(counts303))

  api.getProgress = async () => { throw demoErr }
  api.currentBorrows = async () => { throw demoErr }
  api.getBookDetail = async () => ({ ...detail })
  api.listFavorites = async () => []
  api.getQuiz = async () => { throw demoErr }
  const bdDemo = captureFresh('pages/reading-pkg/book-detail/book-detail.js')
  await bdDemo.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  check('P1-04 book-detail demo：进度/借阅失败显示演示提示且不标可重试',
    bdDemo.data.progressIsDemo === true && bdDemo.data.progressError === '' &&
      bdDemo.data.borrowStateIsDemo === true && bdDemo.data.borrowState === 'unknown',
    JSON.stringify({
      pe: bdDemo.data.progressError, pd: bdDemo.data.progressIsDemo,
      bi: bdDemo.data.borrowStateIsDemo, bs: bdDemo.data.borrowState,
    }))
  // 批 303（MINI-04）：演示态点预约/挑战统一提示仅可浏览，不误报“重试加载”/“听完 95%”
  let demoToast303 = ''
  const origShowToast303 = global.wx.showToast
  global.wx.showToast = (opts) => { demoToast303 = String((opts && opts.title) || '') }
  demoToast303 = ''
  bdDemo.onReserve()
  check('批303 MINI-04 book-detail demo 预约提示仅可浏览（不提示重试加载）',
    demoToast303.indexOf('演示模式仅可浏览') !== -1 && demoToast303.indexOf('重试') === -1,
    demoToast303)
  demoToast303 = ''
  bdDemo.onQuiz()
  check('批303 MINI-04 book-detail demo 挑战提示仅可浏览（不误报听完 95%）',
    demoToast303.indexOf('演示模式仅可浏览') !== -1 && demoToast303.indexOf('95') === -1,
    demoToast303)
  global.wx.showToast = origShowToast303

  // 批 303（MINI-05）：阅读器首屏书名占位 + 首页连续打卡未知显示 —
  const readerWxml303 = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'reader', 'reader.wxml'), 'utf8')
  check('批303 MINI-05 阅读器首屏书名加载占位',
    readerWxml303.indexOf("book.title || '正在加载书名…'") !== -1)
  const indexWxml303 = fs.readFileSync(
    path.join(__dirname, '..', 'miniapp', 'pages', 'index', 'index.wxml'), 'utf8')
  check('批303 MINI-05 首页连续打卡未知显示 —',
    indexWxml303.indexOf("currentStreak === null ? '—' : currentStreak") !== -1)

  const quizDemo = captureFresh('pages/reading-pkg/quiz/quiz.js')
  quizDemo.setData({ bookId: 31, childId: 7, loading: false })
  await quizDemo.load()
  check('P1-04 quiz demo：errorIsDemo=true 隐藏重试、展示演示文案',
    quizDemo.data.errorIsDemo === true && quizDemo.data.loadError.indexOf('演示模式') !== -1 &&
      quizDemo.data.loading === false,
    JSON.stringify({ d: quizDemo.data.errorIsDemo, e: quizDemo.data.loadError }))

  const qrDemo = captureFresh('pages/reading-pkg/quiz-result/quiz-result.js')
  await qrDemo.onLoad({ book_id: '31', child_id: '7' })
  check('P1-04 quiz-result demo：errorIsDemo + 不可重试 + loading 关闭',
    qrDemo.data.errorIsDemo === true && qrDemo.data.errorRetryable === false &&
      qrDemo.data.loadError.indexOf('演示模式') !== -1 && qrDemo.data.loading === false,
    JSON.stringify({ d: qrDemo.data.errorIsDemo, r: qrDemo.data.errorRetryable, l: qrDemo.data.loading }))

  api.circleMyCards = async () => { throw demoErr }
  const shareDemo = captureFresh('pages/circle/share.js')
  shareDemo.setData({ childId: 7 })
  await shareDemo.load()
  check('P1-04 share demo：errorIsDemo + 不可重试 + 隐藏重试',
    shareDemo.data.errorIsDemo === true && shareDemo.data.errorRetryable === false &&
      shareDemo.data.loadError.indexOf('演示模式') !== -1,
    JSON.stringify({ d: shareDemo.data.errorIsDemo, e: shareDemo.data.loadError }))

  api.myEnrollments = async () => { throw demoErr }
  const tkDemo = captureFresh('pages/activity-pkg/ticket/ticket.js')
  tkDemo._childId = 7; tkDemo._enrollmentId = 1
  tkDemo._stopWatch = () => { tkDemo._watch = null }
  tkDemo._restoreBrightness = () => {}
  await tkDemo.load()
  check('P1-04 ticket demo：统一演示提示、终态返回、无重试',
    tkDemo.data.errorIsDemo === true && tkDemo.data.errorTitle === '演示模式' &&
      tkDemo.data.terminalError === true && tkDemo.data.enrollment === null,
    JSON.stringify({ d: tkDemo.data.errorIsDemo, t: tkDemo.data.errorTitle }))

  // P2-02：iOS 重建播放器时上报失败保留旧起点（不丢 [10,30] 区间）
  api.reportProgress = async () => { throw new Error('网络异常') }
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const pRebuild = newReader()
  await pRebuild.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const rAudio = lastAudio
  pRebuild._sessionStart = 10
  pRebuild._rawCurrent = 30
  rAudio.currentTime = 30
  pRebuild._rebuildAudio(1.5)
  await tick(); await tick()
  check('P2-02 重建播放器上报失败保留旧起点（不丢 [10,30]）',
    pRebuild._sessionStart === 10, String(pRebuild._sessionStart))
  pRebuild.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ===== 批 294（2026-12-18）：播放器倍速逻辑收口 =====
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ---- Android：暂停态切档不立即微 seek；起播缓冲 onWaiting 不得取消 250ms 落地 ----
  const pRateA = newReader()
  await pRateA.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aRateA = lastAudio
  aRateA.currentTime = 20
  aRateA.seekCalls.length = 0
  pRateA.onSpeedTap({ currentTarget: { dataset: { rate: 1.25 } } })
  check('批294 暂停态切档不立即微 seek（不移动播放头）',
    aRateA.seekCalls.length === 0,
    JSON.stringify(aRateA.seekCalls))
  pRateA.onTogglePlay()
  aRateA.emit('play')
  aRateA.emit('waiting')
  await sleep(280)
  check('批294 起播缓冲 onWaiting 不清掉落地定时器（250ms 后微 seek 落地）',
    aRateA.seekCalls.some((t) => t > 19.9 && t < 20.2),
    JSON.stringify(aRateA.seekCalls))
  pRateA._clearSpeedTimers()
  pRateA._clearRateLandingTimer()
  pRateA.onUnload()

  // ---- Android：切回 1.0x 落地确认后，回前台/起播不再做无谓微 seek ----
  const pRateB = newReader()
  await pRateB.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aRateB = lastAudio
  aRateB.currentTime = 20
  aRateB.emit('play')
  pRateB.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  pRateB.onSpeedTap({ currentTarget: { dataset: { rate: 1.0 } } })
  pRateB._clearSpeedTimers()
  pRateB._clearRateLandingTimer()
  aRateB.currentTime = 50
  aRateB.seekCalls.length = 0
  pRateB.onShow()
  await sleep(320)
  check('批294 切回 1.0x 落地确认后：回前台/起播不再无谓微 seek',
    aRateB.seekCalls.length === 0 && pRateB._rateLandingTimer === null,
    JSON.stringify({ seeks: aRateB.seekCalls, timer: !!pRateB._rateLandingTimer }))
  pRateB._clearSpeedTimers()
  pRateB._clearRateLandingTimer()
  pRateB.onUnload()

  // ---- Android：切档上报 sync=true，不被在途心跳吞掉 ----
  const pRateC = newReader()
  await pRateC.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aRateC = lastAudio
  aRateC.currentTime = 30
  aRateC.emit('play')
  aRateC.currentTime = 35
  const reportCalls294 = []
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls294.push({ position, sessionStart })
    return { coverage_percent: 0, finished: false }
  }
  pRateC._reporting = true // 模拟心跳在途
  pRateC.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  await tick()
  check('批294 切倍速立即上报不被在途心跳吞掉',
    reportCalls294.length === 1 && reportCalls294[0].position === 35 &&
      reportCalls294[0].sessionStart === 30,
    JSON.stringify(reportCalls294))
  pRateC._reporting = false
  pRateC._clearSpeedTimers()
  pRateC._clearRateLandingTimer()
  pRateC.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ---- Android：拖动中切倍速不抢播放头；松手落点为准 ----
  const pRateD = newReader()
  await pRateD.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aRateD = lastAudio
  pRateD.setData({ seekMax: 60, durationKnown: true, duration: 178 })
  aRateD.currentTime = 30
  aRateD.emit('play')
  aRateD.seekCalls.length = 0
  pRateD.onSeekChanging({ detail: { value: 10 } })
  pRateD.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  check('批294 拖动中切倍速不触发落地 seek（不与手指抢播放头）',
    aRateD.seekCalls.length === 0,
    JSON.stringify(aRateD.seekCalls))
  pRateD.onSeekChange({ detail: { value: 10 } })
  check('批294 松手 seek 到手指位置且不被落地 seek 顶回',
    aRateD.seekCalls.length === 1 && aRateD.seekCalls[0] === 10,
    JSON.stringify(aRateD.seekCalls))
  pRateD._clearSpeedTimers()
  pRateD._clearRateLandingTimer()
  pRateD.onUnload()

  // ---- iOS：重新加载 reader.js 使平台判定为 ios，覆盖真实重建路径 ----
  function loadReaderForPlatform(platform) {
    const readerPath = path.join(__dirname, '..', 'miniapp', 'pages', 'reading-pkg', 'reader', 'reader.js')
    delete require.cache[require.resolve(readerPath)]
    const prevDeviceInfo = global.wx.getDeviceInfo
    const prevPage = global.Page
    global.wx.getDeviceInfo = () => ({ platform })
    let cfg = null
    global.Page = (opts) => { cfg = opts }
    require(readerPath)
    global.Page = prevPage
    if (prevDeviceInfo === undefined) delete global.wx.getDeviceInfo
    else global.wx.getDeviceInfo = prevDeviceInfo
    return function makeIosReader() {
      const p = Object.create(cfg)
      p.data = JSON.parse(JSON.stringify(cfg.data))
      p.setData = function (patch) { Object.assign(this.data, patch) }
      trackedReaders.push(p)
      return p
    }
  }
  const newIosReader = loadReaderForPlatform('ios')

  // iOS-A：播放中切档重建 + 间隙内点暂停不得自动复播 + 旧 context 回调摘空
  const iosA = newIosReader()
  await iosA.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosOldAudio = lastAudio
  iosOldAudio.currentTime = 30
  iosOldAudio.emit('timeupdate')
  iosOldAudio.emit('play')
  iosA.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const iosNewAudio = lastAudio
  check('批294 iOS 播放中切档重建：新 context 带新速率先于 src 创建、旧 context 已销毁',
    iosNewAudio !== iosOldAudio && iosNewAudio.playbackRate === 1.5 && iosOldAudio.destroyed === true,
    JSON.stringify({ same: iosNewAudio === iosOldAudio, rate: iosNewAudio.playbackRate, destroyed: iosOldAudio.destroyed }))
  iosOldAudio.currentTime = 5
  iosOldAudio.emit('timeupdate')
  check('批294 旧 context 回调已全部摘空（补发不扰动新实例）',
    iosA._rawCurrent === 30,
    JSON.stringify({ raw: iosA._rawCurrent }))
  iosA.onTogglePlay() // 重建间隙内点暂停
  iosNewAudio.emit('canplay')
  await sleep(430)
  check('批294 iOS 重建间隙点暂停：不会自动复播',
    iosNewAudio.playCalls === 0 && iosA._wantPlay === false,
    JSON.stringify({ plays: iosNewAudio.playCalls, want: iosA._wantPlay, seeks: iosNewAudio.seekCalls }))
  check('批294 iOS 重建回位：新 context 在 src 前写 startTime=30，起播前不预 seek',
    iosNewAudio.startTime === 30 && iosNewAudio.srcStartTime === 30 &&
      iosNewAudio.seekCalls.length === 0,
    JSON.stringify({ st: iosNewAudio.startTime, srcSt: iosNewAudio.srcStartTime,
      seeks: iosNewAudio.seekCalls }))
  iosA.onTogglePlay()
  check('批294 暂停后重新点播放：正常播放新 context',
    iosNewAudio.playCalls === 1,
    JSON.stringify({ plays: iosNewAudio.playCalls }))
  iosA.onUnload()
  await tick()

  // iOS-B：进度接口未返回时点倍速，不得锁死历史续播点
  let resolveProgressB = null
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = () => new Promise((resolve) => { resolveProgressB = resolve })
  const iosB = newIosReader()
  await iosB.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosBOld = lastAudio
  iosB.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  check('批324 iOS 进度未回时切档：只记 1.5x 意图，不提前建 context',
    iosB._audio == null && iosB.data.speed === 1.5 && iosB._desiredSpeed === 1.5 &&
      lastAudio === iosBOld,
    JSON.stringify({ audio: !!iosB._audio, speed: iosB.data.speed,
      desired: iosB._desiredSpeed, lastSame: lastAudio === iosBOld }))
  resolveProgressB({ coverage_percent: 20, finished: false, last_position: 60 })
  await tick(); await tick(); await tick()
  const iosBNew = iosB._audio
  check('批324 iOS 进度回来后：startTime=60 + 1.5x 建 context，不 seek',
    !!iosBNew && iosBNew.startTime === 60 && iosBNew.srcStartTime === 60 &&
      iosBNew.playbackRate === 1.5 && iosBNew.seekCalls.length === 0 &&
      iosB._resumeApplied === true && iosB.data.currentTime === 60,
    JSON.stringify({ st: iosBNew && iosBNew.startTime,
      srcSt: iosBNew && iosBNew.srcStartTime, rate: iosBNew && iosBNew.playbackRate,
      seeks: iosBNew && iosBNew.seekCalls, applied: iosB._resumeApplied,
      ui: iosB.data.currentTime }))
  iosB.onUnload()
  await tick()

  // iOS-C：重建上报失败时，真实 canplay→seek→onSeeked 回位不得覆盖旧起点
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    if (position === sessionStart) return { coverage_percent: 0, finished: false } // 基线
    throw new Error('offline')
  }
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const iosC = newIosReader()
  await iosC.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosCOld = lastAudio
  iosCOld.currentTime = 30
  iosCOld.emit('timeupdate')
  iosCOld.emit('play')
  iosC._sessionStart = 10
  iosC.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const iosCNew = lastAudio
  iosCNew.emit('canplay')
  await tick(); await tick()
  check('批294 iOS 重建上报失败：新 context 以 startTime=30 起播、起播前不 seek，旧起点保留',
    iosC._sessionStart === 10 && iosCNew.startTime === 30 &&
      iosCNew.srcStartTime === 30 && iosCNew.seekCalls.length === 0 &&
      iosCNew.playCalls === 1,
    JSON.stringify({ s: iosC._sessionStart, st: iosCNew.startTime,
      seeks: iosCNew.seekCalls, plays: iosCNew.playCalls }))
  iosCNew.currentTime = 30
  iosCNew.emit('play')
  iosCNew.emit('seeked')
  check('批294 iOS 重建落定后仍保留旧起点（onPlay 校验不回退起点）',
    iosC._sessionStart === 10 && iosCNew.seekCalls.length === 0,
    JSON.stringify({ s: iosC._sessionStart, seeks: iosCNew.seekCalls }))
  iosC.onUnload()
  await tick()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // iOS-D：完播态切倍速保持 ended，且点 ↻ 从头 seek(0) 按新倍速播放
  const iosD = newIosReader()
  await iosD.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosDOld = lastAudio
  iosDOld.currentTime = 178
  iosDOld.emit('timeupdate')
  iosDOld.currentTime = 0
  iosDOld.emit('ended')
  await tick(); await tick()
  const endedBefore = iosD.data.playState
  iosD.onSpeedTap({ currentTarget: { dataset: { rate: 2.0 } } })
  const iosDNew = lastAudio
  iosDNew.emit('canplay')
  await tick(); await tick()
  check('批294 iOS 完播态切倍速：保持 ended 语义、新 context 带 2.0x 且不被 seek 到尾部',
    endedBefore === 'ended' && iosD.data.playState === 'ended' &&
      iosDNew !== iosDOld && iosDNew.playbackRate === 2.0 && iosDNew.seekCalls.length === 0,
    JSON.stringify({ before: endedBefore, after: iosD.data.playState, seeks: iosDNew.seekCalls, rate: iosDNew.playbackRate }))
  const playsBeforeReplay = iosDNew.playCalls
  iosD.onTogglePlay()
  await tick(); await tick() // 批 298：起播闸等待基线
  check('批294 iOS 完播态切档后点 ↻：从头 seek(0) 并按新倍速播放',
    iosDNew.seekCalls.indexOf(0) !== -1 && iosDNew.playCalls === playsBeforeReplay + 1,
    JSON.stringify({ seeks: iosDNew.seekCalls, plays: iosDNew.playCalls, before: playsBeforeReplay }))
  iosD.onUnload()
  await tick()

  // iOS-E：已点播放但 onPlay 未回调时切档 → 重建落位后自动续播
  const iosE = newIosReader()
  await iosE.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosEOld = lastAudio
  iosE.onTogglePlay()
  iosE.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const iosENew = lastAudio
  iosENew.emit('canplay')
  await tick(); await tick() // 批 298：起播闸等待基线
  check('批294 已点播放但 onPlay 未到时切档重建：落位后自动续播（不丢播放意图）',
    iosENew !== iosEOld && iosENew.playCalls === 1,
    JSON.stringify({ same: iosENew === iosEOld, plays: iosENew.playCalls }))
  iosE.onUnload()
  await tick()

  // iOS-F：暂停态重建后立刻点播放（尚未 canplay）→ 落位后自动播放
  const iosF = newIosReader()
  await iosF.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosFOld = lastAudio
  iosF.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const iosFNew = lastAudio
  iosF.onTogglePlay()
  iosFNew.emit('canplay')
  await tick(); await tick() // 批 298：起播闸等待基线
  check('批294 暂停态重建后立刻点播放：canplay 落位后自动播放',
    iosFNew !== iosFOld && iosFNew.playCalls === 1,
    JSON.stringify({ same: iosFNew === iosFOld, plays: iosFNew.playCalls }))
  iosF.onUnload()
  await tick()

  // iOS-G（批 295 真机热修）：重建加载期系统 pause 噪声不取消自动续播；
  // seek 被丢弃时先停在原位置、不被 onSeeked(0) / timeupdate(0) 拉回 0 秒
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    if (position === sessionStart) return { coverage_percent: 0, finished: false } // 基线
    throw new Error('offline')
  }
  const iosG = newIosReader()
  await iosG.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosGOld = lastAudio
  iosGOld.currentTime = 20
  iosGOld.emit('timeupdate')
  iosGOld.emit('play')
  iosG._sessionStart = 10 // 模拟上一次上报成功后的旧起点
  iosG.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const iosGNew = lastAudio
  iosGNew.dropSeek = true // iOS 新 context 过早 seek 被丢弃
  iosGNew.emit('pause') // 重建期系统 pause 噪声（旧实现会把 _wantPlay 清掉导致不播）
  iosGNew.emit('canplay')
  await tick(); await tick() // 批 298：起播闸等待基线
  check('批295 iOS 重建期 pause 噪声不取消自动续播（canplay 落位后仍会播）',
    iosGNew.playCalls === 1,
    JSON.stringify({ plays: iosGNew.playCalls, want: iosG._wantPlay, target: iosG._rebuildSeekTarget }))
  check('批295 iOS seek 被丢弃时界面停在原位置（不被拉回 0:00/最左）',
    iosG.data.currentTime === 20 && iosG.data.displayTime === '0:20' && iosG.data.seekValue === 20,
    JSON.stringify({ t: iosG.data.currentTime, d: iosG.data.displayTime, v: iosG.data.seekValue }))
  iosGNew.currentTime = 0
  iosGNew.emit('seeked')
  iosGNew.emit('timeupdate')
  check('批295 iOS 过早 onSeeked(0)/timeupdate(0) 不改写界面与上报起点（旧起点保留）',
    iosG.data.currentTime === 20 && iosG.data.displayTime === '0:20' &&
      iosG._sessionStart === 10,
    JSON.stringify({ t: iosG.data.currentTime, s: iosG._sessionStart }))
  // 回位真正落定后（position 到达目标附近）才恢复正常显示
  iosGNew.dropSeek = false
  iosGNew.currentTime = 21
  iosGNew.emit('seeked')
  check('批295 iOS 回位落定后正常刷新位置并清重建目标',
    iosG._rebuildSeekTarget === null && iosG.data.displayTime === '0:21',
    JSON.stringify({ target: iosG._rebuildSeekTarget, d: iosG.data.displayTime }))
  iosG.onUnload()
  await tick()

  // 批 318k iOS 真机问题：晚到进度仍补续播 / 假 seeked 不跳左 / 首击同步起播 / attempts 耗尽保底
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  // 批 324 iOS 新时序：进度未回先转圈等；进度回后 startTime=续播点 → src → play（不 seek/不冻结/失败报错可重试）
  let resolveLateIos = null
  api.getProgress = () => new Promise((resolve) => { resolveLateIos = resolve })
  const iosLate = newIosReader()
  await iosLate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const lateNoAudio = iosLate._audio
  iosLate.onTogglePlay()
  await tick()
  check('批324 iOS 进度未回：先转圈等待，不提前建 context/不出声',
    lateNoAudio == null && iosLate._audio == null && iosLate._wantPlay === true &&
      iosLate.data.audioLoading === true,
    JSON.stringify({ audio: !!iosLate._audio, want: iosLate._wantPlay,
      loading: iosLate.data.audioLoading }))
  resolveLateIos({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  await tick(); await tick(); await tick()
  const lateAudio = iosLate._audio
  lateAudio.emit('canplay')
  await tick()
  check('批324 iOS 进度回来：startTime=62 先于 src 建 context 并兑现首击起播（不 seek）',
    !!lateAudio && lateAudio.startTime === 62 && lateAudio.srcStartTime === 62 &&
      lateAudio.seekCalls.length === 0 && lateAudio.playCalls === 1 &&
      iosLate.data.currentTime === 62 && iosLate._iosStartAt === 62,
    JSON.stringify({ st: lateAudio && lateAudio.startTime,
      srcSt: lateAudio && lateAudio.srcStartTime,
      seeks: lateAudio && lateAudio.seekCalls, plays: lateAudio && lateAudio.playCalls,
      ui: iosLate.data.currentTime, startAt: iosLate._iosStartAt }))
  lateAudio.currentTime = 62.2
  lateAudio.emit('play')
  lateAudio.emit('timeupdate')
  await tick()
  check('批324 iOS 首拍 cur≈62：确认落位、起点 62、UI 跟随且无报错',
    iosLate._sessionStart === 62 && iosLate._iosStartAt === 0 &&
      iosLate._iosStartVerified === true && iosLate.data.playState !== 'error' &&
      iosLate.data.currentTime === 62.2,
    JSON.stringify({ s: iosLate._sessionStart, startAt: iosLate._iosStartAt,
      verified: iosLate._iosStartVerified, ui: iosLate.data.currentTime,
      st: iosLate.data.playState }))
  iosLate.onUnload()

  // 批 327：startTime 未落位（首拍远低于续播点）→ 不立刻报错；静音等待 + 定时补 seek + 落位确认
  api.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const iosMismatch = newIosReader()
  iosMismatch._iosResumeSeekDelays = [10, 20]
  iosMismatch._iosResumeTimeoutMs = 400
  await iosMismatch.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const mismatchAudio = iosMismatch._audio
  check('批327 iOS 进页续播：初始 context 静音（volume=0）+ startTime=62（src 前/后均写）',
    mismatchAudio.volume === 0 && mismatchAudio.startTime === 62 &&
      mismatchAudio.srcStartTime === 62 && iosMismatch._iosResumeMuted === true,
    JSON.stringify({ vol: mismatchAudio.volume, st: mismatchAudio.startTime,
      srcSt: mismatchAudio.srcStartTime, muted: iosMismatch._iosResumeMuted }))
  mismatchAudio.emit('canplay')
  await tick()
  iosMismatch.onTogglePlay()
  await tick()
  mismatchAudio.currentTime = 0.5
  mismatchAudio.emit('play')
  mismatchAudio.emit('timeupdate')
  await tick()
  check('批327 startTime 未落位：不立刻报错，保持 loading/静音/等待落位',
    iosMismatch.data.playState === 'loading' && iosMismatch.data.playing === false &&
      iosMismatch.data.audioLoading === true && iosMismatch.data.anomalyMsg === '' &&
      iosMismatch._iosResumeWaiting === true && iosMismatch._iosStartAt === 62 &&
      iosMismatch._iosStartVerified === false && mismatchAudio.volume === 0,
    JSON.stringify({ st: iosMismatch.data.playState, playing: iosMismatch.data.playing,
      loading: iosMismatch.data.audioLoading, waiting: iosMismatch._iosResumeWaiting,
      startAt: iosMismatch._iosStartAt, err: iosMismatch.data.anomalyMsg,
      vol: mismatchAudio.volume }))
  await sleep(40)
  check('批327 iOS 等待落位：定时补 seek(62) 并确认落位（volume=1/playing/sessionStart=62）',
    mismatchAudio.seekCalls.indexOf(62) !== -1 && mismatchAudio.volume === 1 &&
      iosMismatch._iosResumeWaiting === false && iosMismatch._iosStartAt === 0 &&
      iosMismatch._iosStartVerified === true && iosMismatch.data.playing === true &&
      iosMismatch.data.playState === 'playing' && iosMismatch._sessionStart === 62 &&
      iosMismatch._resumeApplied === true &&
      Math.abs(iosMismatch.data.currentTime - 62) < 0.01,
    JSON.stringify({ seeks: mismatchAudio.seekCalls, vol: mismatchAudio.volume,
      waiting: iosMismatch._iosResumeWaiting, st: iosMismatch.data.playState,
      s: iosMismatch._sessionStart, ui: iosMismatch.data.currentTime }))
  check('批329 iOS 落位后清 audio.startTime=0 且诊断 st=0',
    mismatchAudio.startTime === 0 && iosMismatch._diagState(mismatchAudio).st === 0,
    JSON.stringify({ st: mismatchAudio.startTime, diagSt: iosMismatch._diagState(mismatchAudio).st }))
  mismatchAudio.currentTime = 62.4
  mismatchAudio.emit('timeupdate')
  await tick()
  check('批327 落位后进度条如实跟随真实 cur（62→62.4）',
    Math.abs(iosMismatch.data.currentTime - 62.4) < 0.01 &&
      iosMismatch.data.playState === 'playing',
    JSON.stringify({ ui: iosMismatch.data.currentTime, st: iosMismatch.data.playState }))
  iosMismatch.onUnload()

  // 批 327：落位超时 → 明确报错+可重试，保留续播目标（不置 0、不静默从头）
  const iosTimeout327 = newIosReader()
  iosTimeout327._iosResumeSeekDelays = []
  iosTimeout327._iosResumeTimeoutMs = 10
  await iosTimeout327.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const timeoutAudio327 = iosTimeout327._audio
  timeoutAudio327.emit('canplay')
  await tick()
  iosTimeout327.onTogglePlay()
  await tick()
  timeoutAudio327.currentTime = 0.5
  timeoutAudio327.emit('play')
  timeoutAudio327.emit('timeupdate')
  await sleep(30)
  check('批327 iOS 落位超时：明确报错可重试、恢复音量、保留 _retryResumePos=62',
    iosTimeout327.data.playState === 'error' && iosTimeout327.data.canRetry === true &&
      iosTimeout327.data.playing === false &&
      iosTimeout327.data.anomalyMsg.indexOf('续播位置未生效') !== -1 &&
      timeoutAudio327.pauseCalls >= 1 && timeoutAudio327.volume === 1 &&
      iosTimeout327._retryResumePos === 62 && iosTimeout327._retryResumePlay === true &&
      iosTimeout327._iosStartAt === 0 && iosTimeout327._iosResumeWaiting === false,
    JSON.stringify({ st: iosTimeout327.data.playState, canRetry: iosTimeout327.data.canRetry,
      msg: iosTimeout327.data.anomalyMsg, pauses: timeoutAudio327.pauseCalls,
      vol: timeoutAudio327.volume, retryPos: iosTimeout327._retryResumePos,
      waiting: iosTimeout327._iosResumeWaiting }))
  check('批329 iOS 落位超时清 audio.startTime=0 且诊断 st=0',
    timeoutAudio327.startTime === 0 && iosTimeout327._diagState(timeoutAudio327).st === 0,
    JSON.stringify({ st: timeoutAudio327.startTime, diagSt: iosTimeout327._diagState(timeoutAudio327).st }))
  timeoutAudio327.currentTime = 1
  timeoutAudio327.emit('timeupdate')
  await tick()
  check('批327 报错后后续 tick 不改写界面、不静默恢复从头播放',
    iosTimeout327.data.playState === 'error' && iosTimeout327.data.currentTime === 62 &&
      iosTimeout327._wantPlay === false,
    JSON.stringify({ st: iosTimeout327.data.playState, ui: iosTimeout327.data.currentTime,
      want: iosTimeout327._wantPlay }))
  iosTimeout327._iosResumeSeekDelays = []
  iosTimeout327._iosResumeTimeoutMs = 300
  iosTimeout327.onRetry()
  await tick(); await tick(); await tick()
  const retryAudio327 = iosTimeout327._audio
  await tick(); await tick()
  check('批329 iOS 重试：复用同一 context、清 startTime 静音续播并进入等待（不重建/不从头）',
    !!retryAudio327 && retryAudio327 === timeoutAudio327 &&
      timeoutAudio327.destroyed === false &&
      retryAudio327.startTime === 0 && retryAudio327.srcStartTime === 62 &&
      retryAudio327.volume === 0 && retryAudio327.playCalls === 2 &&
      iosTimeout327._iosStartAt === 62 && iosTimeout327._iosResumeWaiting === true &&
      iosTimeout327._diagState(retryAudio327).st === 0,
    JSON.stringify({ same: retryAudio327 === timeoutAudio327,
      destroyed: timeoutAudio327 && timeoutAudio327.destroyed,
      st: retryAudio327 && retryAudio327.startTime,
      srcSt: retryAudio327 && retryAudio327.srcStartTime,
      vol: retryAudio327 && retryAudio327.volume, plays: retryAudio327 && retryAudio327.playCalls,
      startAt: iosTimeout327._iosStartAt, waiting: iosTimeout327._iosResumeWaiting }))
  retryAudio327.currentTime = 62.2
  retryAudio327.emit('play')
  retryAudio327.emit('timeupdate')
  await tick()
  check('批329 iOS 重试落位：volume=1/playing/sessionStart=62/UI 跟随/startTime 仍 0',
    retryAudio327.volume === 1 && retryAudio327.startTime === 0 &&
      iosTimeout327.data.playState === 'playing' &&
      iosTimeout327.data.playing === true && iosTimeout327._sessionStart === 62 &&
      Math.abs(iosTimeout327.data.currentTime - 62.2) < 0.01,
    JSON.stringify({ vol: retryAudio327.volume, st: iosTimeout327.data.playState,
      startTime: retryAudio327.startTime,
      s: iosTimeout327._sessionStart, ui: iosTimeout327.data.currentTime }))
  iosTimeout327.onUnload()

  // 批 329：iOS _userSeek 兜底清 startTime=0；device 诊断带 buildTag/mpVersion
  const iosSeekClear = newIosReader()
  await iosSeekClear.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const seekClearAudio = iosSeekClear._audio
  seekClearAudio.startTime = 62
  iosSeekClear._userSeek()
  check('批329 iOS _userSeek 清 audio.startTime=0 且诊断 st=0',
    seekClearAudio.startTime === 0 && iosSeekClear._diagState(seekClearAudio).st === 0,
    JSON.stringify({ st: seekClearAudio.startTime, diagSt: iosSeekClear._diagState(seekClearAudio).st }))
  iosSeekClear.onUnload()

  const iosDev = newIosReader()
  const devEvents = []
  iosDev._diagLog = (tag, detail) => { devEvents.push({ tag, detail }) }
  const prevAccountInfo329 = global.wx.getAccountInfoSync
  global.wx.getAccountInfoSync = () => ({
    miniProgram: { envVersion: 'trial', version: '0.1.52' },
  })
  iosDev._diagEnv()
  if (prevAccountInfo329 === undefined) delete global.wx.getAccountInfoSync
  else global.wx.getAccountInfoSync = prevAccountInfo329
  const devEvt329 = devEvents.filter((e) => e.tag === 'device')[0]
  check('批329 device 诊断携带 buildTag=0.1.52 与 mpVersion',
    !!devEvt329 && devEvt329.detail && devEvt329.detail.buildTag === '0.1.52' &&
      devEvt329.detail.mpVersion === '0.1.52' &&
      devEvt329.detail.envVersion === 'trial',
    JSON.stringify(devEvt329 && devEvt329.detail))

  // 批 327：等待落位期间暂停 → 清定时器/恢复音量/不继续 seek；不残留
  const iosPause327 = newIosReader()
  iosPause327._iosResumeSeekDelays = [20, 40]
  iosPause327._iosResumeTimeoutMs = 400
  await iosPause327.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const pauseAudio327 = iosPause327._audio
  pauseAudio327.emit('canplay')
  await tick()
  iosPause327.onTogglePlay()
  await tick()
  pauseAudio327.currentTime = 0.5
  pauseAudio327.emit('play')
  pauseAudio327.emit('timeupdate')
  await tick()
  iosPause327.onTogglePlay()
  await sleep(70)
  check('批327 iOS 等待落位中暂停：清定时器、恢复音量、不 seek、转 paused',
    pauseAudio327.seekCalls.length === 0 && pauseAudio327.volume === 1 &&
      iosPause327._iosResumeWaiting === false &&
      iosPause327.data.playState === 'paused' &&
      iosPause327.data.playing === false && iosPause327.data.audioLoading === false,
    JSON.stringify({ seeks: pauseAudio327.seekCalls, vol: pauseAudio327.volume,
      waiting: iosPause327._iosResumeWaiting, st: iosPause327.data.playState,
      loading: iosPause327.data.audioLoading }))
  iosPause327.onUnload()

  // 批 324：常规进页（进度已回）startTime before src + 起播后 UI 如实跟随、旧守卫不冻结
  const iosFlow = newIosReader()
  await iosFlow.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const flowAudio = iosFlow._audio
  flowAudio.currentTime = 0.2
  flowAudio.emit('timeupdate')
  await tick()
  check('批324 iOS startTime=62 建 context：起播前早到 tick 不拉低 UI/不误报错',
    flowAudio.startTime === 62 && flowAudio.srcStartTime === 62 &&
      iosFlow.data.currentTime === 62 && iosFlow.data.playState !== 'error' &&
      flowAudio.seekCalls.length === 0,
    JSON.stringify({ st: flowAudio.startTime, srcSt: flowAudio.srcStartTime,
      ui: iosFlow.data.currentTime, state: iosFlow.data.playState,
      seeks: flowAudio.seekCalls }))
  iosFlow.onTogglePlay()
  await tick()
  flowAudio.currentTime = 62.3
  flowAudio.emit('play')
  flowAudio.emit('timeupdate')
  await tick()
  check('批324 iOS 首拍 62.3 确认落位：清空待验 startAt、起点 62、UI 62.3',
    iosFlow._iosStartAt === 0 && iosFlow._iosStartVerified === true &&
      iosFlow._sessionStart === 62 && flowAudio.seekCalls.length === 0 &&
      Math.abs(iosFlow.data.currentTime - 62.3) < 0.01 &&
      iosFlow.data.playState !== 'error',
    JSON.stringify({ startAt: iosFlow._iosStartAt, verified: iosFlow._iosStartVerified,
      s: iosFlow._sessionStart, ui: iosFlow.data.currentTime,
      state: iosFlow.data.playState, seeks: flowAudio.seekCalls }))
  flowAudio.currentTime = 65
  flowAudio.emit('timeupdate')
  await tick()
  check('批324 iOS 起播后进度条如实跟随真实 cur（62→65），无 2.5s 冻结/无 seek',
    iosFlow.data.currentTime === 65 && iosFlow._rawCurrent === 65 &&
      iosFlow._sessionStart === 62 && flowAudio.seekCalls.length === 0,
    JSON.stringify({ ui: iosFlow.data.currentTime, raw: iosFlow._rawCurrent,
      s: iosFlow._sessionStart, seeks: flowAudio.seekCalls }))
  iosFlow.onUnload()

  // 批 324：无进度新书不误设 startTime（仍从 0 开始）
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const iosNewBook = newIosReader()
  await iosNewBook.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const newBookAudio = iosNewBook._audio
  check('批324 iOS 新书无进度：startTime=0（不误设起点、不误报错）',
    !!newBookAudio && newBookAudio.startTime === 0 && newBookAudio.srcStartTime === 0 &&
      iosNewBook._iosStartAt === 0 && iosNewBook.data.playState !== 'error',
    JSON.stringify({ st: newBookAudio && newBookAudio.startTime,
      srcSt: newBookAudio && newBookAudio.srcStartTime,
      startAt: iosNewBook._iosStartAt, state: iosNewBook.data.playState }))
  iosNewBook.onTogglePlay()
  await tick()
  newBookAudio.emit('canplay')
  await tick()
  newBookAudio.currentTime = 0.5
  newBookAudio.emit('play')
  newBookAudio.emit('timeupdate')
  await tick()
  check('批324 iOS 新书点播：从 0 正常起播（首拍 0.5，无误报/无错误态）',
    newBookAudio.playCalls === 1 && iosNewBook.data.playState !== 'error' &&
      Math.abs(iosNewBook.data.currentTime - 0.5) < 0.01 && iosNewBook._sessionStart === 0,
    JSON.stringify({ plays: newBookAudio.playCalls, state: iosNewBook.data.playState,
      ui: iosNewBook.data.currentTime, s: iosNewBook._sessionStart }))
  iosNewBook.onUnload()

  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })

  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const iosPendingTap = newIosReader()
  const iosPendingLoad = iosPendingTap.onLoad({ book_id: '31', child_id: '7' })
  iosPendingTap.onTogglePlay()
  await iosPendingLoad; await tick(); await tick(); await tick()
  const iosPendingAudio = iosPendingTap._audio
  iosPendingAudio.emit('canplay')
  await tick()
  check('批318k iOS 音频未创建时首点：详情回来自动起播（无需第二击）',
    !!iosPendingAudio && iosPendingAudio.playCalls === 1 && iosPendingTap._wantPlay === true,
    JSON.stringify({ has: !!iosPendingAudio, plays: iosPendingAudio && iosPendingAudio.playCalls,
      want: iosPendingTap._wantPlay }))
  iosPendingTap.onUnload()

  // ===== 批 295（第三方审查后补强）：进度条/拖动/iOS 重建/并发上报/补报事务 =====
  // ① 总时长未知时滑块不得因 value>max 被原生钳成最右
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: null })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const pDur = newReader()
  await pDur.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aDur = lastAudio
  aDur.currentTime = 8
  aDur.emit('timeupdate')
  check('批295 总时长未知：滑块 value=0/禁用态（不因 value>max 贴最右）',
    pDur.data.durationKnown === false && pDur.data.seekValue === 0 &&
      pDur.data.seekEnabled === false && pDur.data.displayTime === '0:08',
    JSON.stringify({ k: pDur.data.durationKnown, v: pDur.data.seekValue, e: pDur.data.seekEnabled }))
  pDur.onUnload()

  // ② 拖动中来电/切后台无 bindchange：取消拖动恢复 UI，不永久冻结
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const pDrag = newReader()
  await pDrag.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aDrag = lastAudio
  aDrag.currentTime = 20
  aDrag.emit('timeupdate')
  aDrag.emit('play')
  pDrag.onSeekChanging({ detail: { value: 10 } })
  pDrag.onHide() // 拖动中来电/切后台：无 bindchange
  check('批295 拖动被系统打断：取消拖动并恢复 UI（不永久冻结）',
    pDrag._dragging === false && pDrag.data.dragging === false &&
      pDrag.data.dragHint === '' && pDrag._wantPlay === false,
    JSON.stringify({ d: pDrag._dragging, ui: pDrag.data.dragging, want: pDrag._wantPlay }))
  aDrag.currentTime = 25
  aDrag.emit('timeupdate')
  check('批295 取消拖动后 timeupdate 恢复更新进度', pDrag.data.displayTime === '0:25',
    pDrag.data.displayTime)
  pDrag.onUnload()

  // ③ 点击轨道只触发 bindchange：仍按原播放意图续播，主键一次点击是暂停
  const pTap = newReader()
  await pTap.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aTap = lastAudio
  aTap.currentTime = 20
  aTap.emit('timeupdate')
  aTap.emit('play')
  aTap.seekCalls.length = 0
  aTap.pauseCalls = 0
  pTap.onSeekChange({ detail: { value: 10 } }) // 不先走 onSeekChanging
  check('批295 点击轨道（无 changing）不误清播放意图，起点立即落到目标',
    aTap.seekCalls.indexOf(10) !== -1 && pTap._wantPlay === true && pTap._sessionStart === 10,
    JSON.stringify({ seeks: aTap.seekCalls, want: pTap._wantPlay, s: pTap._sessionStart }))
  pTap.onTogglePlay()
  check('批295 点击轨道后主键仍是暂停语义（一次点击即暂停）',
    aTap.pauseCalls === 1 && pTap._wantPlay === false,
    JSON.stringify({ pause: aTap.pauseCalls, want: pTap._wantPlay }))
  // 迟到的旧内部 onSeeked（落在定位目标之前）不得覆盖新位置/起点
  pTap._sessionStart = 10
  pTap.setData({ currentTime: 10, displayTime: '0:10' })
  pTap._markUserSeek(10)
  aTap.currentTime = 5
  aTap.emit('seeked')
  check('批295 用户定位后迟到的旧 onSeeked 不覆盖新位置/起点',
    pTap.data.currentTime === 10 && pTap._sessionStart === 10,
    JSON.stringify({ t: pTap.data.currentTime, s: pTap._sessionStart }))
  // 批 296（A-P1-01）：本次定位的迟到回调（音频已向前到 13s）只同步 UI/清落地，起点仍为 10
  aTap.currentTime = 13
  pTap._needsRateLanding = true
  aTap.emit('seeked')
  check('批296 用户定位迟到 onSeeked(cur≥target) 同步 UI 且不重置起点',
    pTap.data.currentTime === 13 && pTap._sessionStart === 10 && pTap._needsRateLanding === false,
    JSON.stringify({ t: pTap.data.currentTime, s: pTap._sessionStart, need: pTap._needsRateLanding }))
  pTap.onUnload()

  // 批 296（A-P1-01）：窗口过期后的迟到定位回调也不得重置 _sessionStart（[10,18] 不丢）
  const lateCalls = []
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    lateCalls.push({ position, sessionStart })
    return { coverage_percent: 0, finished: false }
  }
  const pLate = newReader()
  await pLate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aLate = lastAudio
  aLate.currentTime = 10; pLate._rawCurrent = 10; pLate._sessionStart = 10
  pLate._needsRateLanding = true
  pLate._markUserSeek(10)
  pLate._clearUserSeekTarget()
  aLate.currentTime = 16
  aLate.emit('seeked')
  const startAfterLateSeek = pLate._sessionStart
  aLate.currentTime = 18
  await pLate._reportNow(true)
  check('批296 迟到定位 onSeeked 过期后仍保留起点（上报 [10,18]）',
    startAfterLateSeek === 10 &&
      lateCalls.some((c) => c.position === 18 && c.sessionStart === 10) &&
      pLate._sessionStart === 18,
    JSON.stringify({ s: startAfterLateSeek, calls: lateCalls }))
  pLate.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 批 296（A-P0-01）：起播发送基线 [start,start]（不增覆盖）
  reportCalls = []
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls.push({ position, sessionStart })
    return { coverage_percent: 0, finished: false }
  }
  const pBase = newReader()
  await pBase.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  lastAudio.emit('play')
  await tick()
  check('批296 起播发送基线 [start,start]（position===sessionStart）',
    reportCalls.length >= 1 && reportCalls[0].position === reportCalls[0].sessionStart,
    JSON.stringify(reportCalls))
  pBase.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 批 296（A-P2-05）：仅心跳返回 demo_scope 403 时置 demoScopeBlocked 并停止后续上报
  let demoReportCalls = 0
  const liveDemoErr = new Error('演示模式不展示个人数据')
  liveDemoErr.errorCode = 'demo_scope'
  liveDemoErr.demoScope = true
  api.reportProgress = async () => { demoReportCalls += 1; throw liveDemoErr }
  const pDemo = newReader()
  await pDemo.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aDemo = lastAudio
  pDemo._sessionStart = 0
  aDemo.currentTime = 10
  await pDemo._reportNow(true)
  aDemo.currentTime = 20
  const demoSecond = await pDemo._reportNow(true)
  check('批296 心跳 403 demo_scope 置位并停止后续上报',
    pDemo.data.demoScopeBlocked === true && demoSecond === null && demoReportCalls === 1,
    JSON.stringify({ blocked: pDemo.data.demoScopeBlocked, calls: demoReportCalls }))
  pDemo.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ④ 补报事务：失败保留 pending，成功才清
  let failPend = true
  api.reportProgress = async () => {
    if (failPend) throw new Error('offline')
    return { coverage_percent: 100, finished: true }
  }
  const pPend = newReader()
  await pPend.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aPend = lastAudio
  aPend.currentTime = 10
  aPend.emit('play')
  aPend.currentTime = 20
  aPend.emit('timeupdate')
  pPend._pendingEndReport = 20
  const res1 = await pPend._flushPendingEndReport()
  check('批295 完播补报失败：保留 pending（不提前清空丢失末段）',
    res1 === null && pPend._pendingEndReport === 20,
    JSON.stringify({ res: res1, pending: pPend._pendingEndReport }))
  failPend = false
  const res2 = await pPend._flushPendingEndReport()
  check('批295 完播补报成功：清空 pending',
    !!res2 && pPend._pendingEndReport === null,
    JSON.stringify({ res: !!res2, pending: pPend._pendingEndReport }))
  pPend._sessionStart = 20
  pPend.onUnload()

  // ⑤ 并发上报响应乱序：旧响应不回退起点/覆盖率/finished
  const deferredReports = []
  api.reportProgress = () => new Promise((resolve, reject) => {
    deferredReports.push({ resolve, reject })
  })
  const pSeq = newReader()
  await pSeq.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aSeq = lastAudio
  aSeq.currentTime = 0
  pSeq._baselineSent = true // 批296：起播基线不再多发一笔（本段只测并发 _reportNow）
  aSeq.emit('play')
  aSeq.currentTime = 10
  pSeq._sessionStart = 0
  const repA = pSeq._reportNow(true)
  aSeq.currentTime = 12
  const repB = pSeq._reportNow(true)
  deferredReports[1].resolve({ coverage_percent: 20, finished: true })
  await repB; await tick()
  deferredReports[0].resolve({ coverage_percent: 10, finished: false })
  await repA; await tick()
  check('批295 并发上报乱序：旧响应不回退起点/覆盖率/finished',
    pSeq._sessionStart === 12 && pSeq.data.finished === true && pSeq.data.coveragePercent === 20,
    JSON.stringify({ s: pSeq._sessionStart, f: pSeq.data.finished, c: pSeq.data.coveragePercent }))
  pSeq.onUnload()
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ⑥ 自动续播等待窗口过期后，真实系统 pause 必须正常生效
  const pAuto = newReader()
  await pAuto.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aAuto = lastAudio
  aAuto.emit('play')
  pAuto._autoResume = true
  pAuto._autoResumeUntil = Date.now() - 1
  pAuto._wantPlay = true
  aAuto.emit('pause')
  check('批295 自动续播等待窗口过期后真实 pause 正常生效',
    pAuto.data.playState === 'paused' && pAuto._wantPlay === false,
    JSON.stringify({ st: pAuto.data.playState, want: pAuto._wantPlay }))
  pAuto.onUnload()

  // ⑦ iOS 1 秒处重建：0 不被误判为已落位
  const iosH = newIosReader()
  await iosH.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const aHOld = lastAudio
  aHOld.currentTime = 1
  aHOld.emit('timeupdate')
  aHOld.emit('play')
  iosH.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const aHNew = lastAudio
  aHNew.dropSeek = true
  aHNew.emit('canplay')
  aHNew.currentTime = 0
  aHNew.emit('seeked')
  check('批295 iOS 1 秒处重建：0 不被误判为已落位（界面留在 0:01、目标保留重试）',
    iosH.data.currentTime === 1 && iosH.data.displayTime === '0:01' &&
      iosH._rebuildSeekTarget === 1,
    JSON.stringify({ t: iosH.data.currentTime, target: iosH._rebuildSeekTarget }))
  iosH.onUnload()
  await tick()

  check('批295 播放结束：iOS duration=0、末位 33.9/36 → 向上取整吸附 36',
    playback.endPosition(36, 0, 33.9) === 36, String(playback.endPosition(36, 0, 33.9)))
  check('批296 播放结束：无实际时长且无末位 → 0（不虚报总时长）',
    playback.endPosition(36, 0, 0) === 0, String(playback.endPosition(36, 0, 0)))
  check('批296 死字段 _pendingSeek 已清理',
    readMini('pages/reading-pkg/reader/reader.js').indexOf('_pendingSeek') === -1)

  // P2-04：押金已缴足时不再发补缴单（按钮 disabled + JS 拦截）
  let suppCalls = 0
  api.createSupplementOrder = async () => { suppCalls += 1; return { order_no: 'x', amount: '0' } }
  const depPage = captureFresh('pages/order-pkg/deposit/deposit.js')
  depPage._childId = 7
  depPage.setData({ dep: { status: 'paid', need_supplement: false }, supplementDisabled: false })
  await depPage.onSupplement()
  check('P2-04 押金已缴足按钮动作被拦截（不发补缴单）', suppCalls === 0, String(suppCalls))
  check('P2-04 押金 WXML disabled 含 !dep.need_supplement',
    readMini('pages/order-pkg/deposit/deposit.wxml').indexOf('!dep.need_supplement') !== -1)

  // P2-05：入场券轮询到退款终态 → 停轮询/清凭证/提示失效
  api.myEnrollments = async () => [{ id: 1, status: 'refunded', activity_id: 5 }]
  const tk = captureFresh('pages/activity-pkg/ticket/ticket.js')
  tk._childId = 7; tk._enrollmentId = 1
  tk._restoreBrightness = () => {}
  tk.setData({ enrollment: { id: 1, status: 'enrolled' }, checkedIn: false, checkinSuccess: false })
  tk._watch = setInterval(() => {}, 10000)
  await tk._tick()
  check('P2-05 轮询到退款终态：停止轮询、清凭证并提示失效',
    tk._watch === null && tk.data.enrollment === null && tk.data.terminalError === true &&
      tk.data.loadError === true && tk.data.errorTitle === '入场券已失效',
    JSON.stringify({ w: !!tk._watch, e: tk.data.enrollment, t: tk.data.errorTitle }))

  // P2-06：媒体票取票失败进入退避期，不立即重复发请求
  mediaTicket.clear()
  let ticketReqs = 0
  const prevPost = req.post
  store.token = 'TOK-MT'
  req.post = () => { ticketReqs += 1; return Promise.reject(new Error('网络异常')) }
  const failTicket = await mediaTicket.ensure(true)
  const reqsAfterFail = ticketReqs
  const blockedTicket = await mediaTicket.ensure(true)
  check('P2-06 媒体票取票失败退避：不立即重复发请求',
    failTicket === '' && blockedTicket === '' && reqsAfterFail === 1 && ticketReqs === 1,
    JSON.stringify({ failTicket, reqsAfterFail, ticketReqs }))
  mediaTicket.clear()
  req.post = prevPost

  // 批 298（专家复查必修 ②）：连续取票失败 3 次后 60s 冷却——必须有恢复定时器，
  // 冷却内自动触发被挡但用户显式重试 bypassBackoff 立即取票（修复前重试按钮无效）
  mediaTicket.clear()
  const origNowCooldown = Date.now
  const origSetTimeoutCooldown = global.setTimeout
  const origClearTimeoutCooldown = global.clearTimeout
  const cooldownTimers = []
  let fakeNowCooldown = 2000000000000
  Date.now = () => fakeNowCooldown
  global.setTimeout = (fn, ms) => {
    if (!ms || ms < 100) return origSetTimeoutCooldown(fn, ms)
    const h = { __fake: true, fn, ms, cleared: false, unref() {} }
    cooldownTimers.push(h)
    return h
  }
  global.clearTimeout = (h) => {
    if (h && h.__fake) h.cleared = true
    else origClearTimeoutCooldown(h)
  }
  let cooldownReqs = 0
  let failCooldown = true
  store.token = 'TOK-COOLDOWN'
  req.post = () => {
    cooldownReqs += 1
    return failCooldown
      ? Promise.reject(new Error('网络异常'))
      : Promise.resolve({ ticket: 'T-COOLDOWN', expires_in: 600 })
  }
  const firstFailCooldown = await mediaTicket.ensure(true)
  await tick()
  for (let i = 0; i < 3; i++) {
    const h = cooldownTimers.shift()
    if (h) {
      fakeNowCooldown += h.ms
      h.fn()
      await tick(); await tick(); await tick(); await tick()
    }
  }
  const cooldownTimer = cooldownTimers[0]
  const reqsExhausted = cooldownReqs
  const blockedCooldown = await mediaTicket.ensure(true)
  check('批298 取票连续失败3次进入冷却：普通 ensure 被挡且冷却恢复定时器已排',
    firstFailCooldown === '' && reqsExhausted === 4 && blockedCooldown === '' &&
      cooldownReqs === 4 && !!cooldownTimer && cooldownTimer.ms === 60000,
    JSON.stringify({ reqsExhausted, nowReqs: cooldownReqs, timers: cooldownTimers.map((h) => h.ms),
      blockedCooldown }))
  failCooldown = false
  const bypassTicket = await mediaTicket.ensure(true, { bypassBackoff: true })
  check('批298 冷却期用户显式重试 bypassBackoff 立即取票成功',
    bypassTicket === 'T-COOLDOWN' && cooldownReqs === 5 && cooldownTimer.cleared === true,
    JSON.stringify({ bypassTicket, cooldownReqs, cleared: cooldownTimer.cleared }))
  mediaTicket.clear()
  global.setTimeout = origSetTimeoutCooldown
  global.clearTimeout = origClearTimeoutCooldown
  Date.now = origNowCooldown
  req.post = prevPost

  // 批 298：reader onRetry/点播放走显式重试，必须带 bypassBackoff（否则冷却期按钮无效）
  const origEnsureRetryProbe = mediaTicket.ensure
  const retryEnsureArgs = []
  mediaTicket.ensure = (force, options) => {
    retryEnsureArgs.push({ force, options })
    return Promise.resolve('T-RETRY')
  }
  api.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 36 })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const pRetryGate = newReader()
  await pRetryGate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  pRetryGate.onRetry()
  await tick(); await tick(); await tick()
  const retryCall = retryEnsureArgs[retryEnsureArgs.length - 1]
  check('批298 reader onRetry 走 ensure(true,{bypassBackoff:true})',
    retryEnsureArgs.length >= 2 && retryCall.force === true &&
      retryCall.options && retryCall.options.bypassBackoff === true,
    JSON.stringify(retryEnsureArgs))
  pRetryGate.onUnload()
  mediaTicket.ensure = origEnsureRetryProbe

  // P2-07：榜单 422 业务错误不显示重试；网络错误仍可重试
  api.leaderboard = async () => {
    const e = new Error('入会后可查看排行榜'); e.statusCode = 422; throw e
  }
  const lb = captureFresh('pages/member-pkg/leaderboard/leaderboard.js')
  lb._childId = 7
  await lb.load()
  check('P2-07 榜单 422 业务错误标记不可重试',
    lb.data.loadError.indexOf('入会后') !== -1 && lb.data.errorRetryable === false,
    JSON.stringify({ e: lb.data.loadError, r: lb.data.errorRetryable }))
  api.leaderboard = async () => {
    const e = new Error('网络异常'); e.statusCode = 0; throw e
  }
  await lb.load()
  check('P2-07 网络错误仍可重试', lb.data.errorRetryable === true, String(lb.data.errorRetryable))

  // P2-08：分享标题不暴露真实姓名；隐私政策剪贴板文案与会员码/入场券一致
  const pcShare = captureFresh('pages/member-pkg/profile-card/profile-card.js')
  pcShare.setData({ passport: { child_name: '张三', words_total: 1234 } })
  const shareRes = pcShare.onShareAppMessage()
  check('P2-08 分享标题不暴露孩子真实姓名',
    shareRes.title.indexOf('张三') === -1 && shareRes.title.indexOf('1234') !== -1,
    shareRes.title)
  const privacySrc = readMini('pages/agreement/privacy-policy/privacy-policy.wxml')
  check('P2-08 隐私政策剪贴板文案与会员码/入场券一致',
    privacySrc.indexOf('会员码') !== -1 && privacySrc.indexOf('入馆码') === -1,
    privacySrc.slice(0, 80))

  // 批 304（2026-12-22）：主要公开页右上角转发/分享钩子（原全仓仅阅读护照 1 页有 onShareAppMessage）
  const shareMod = require(path.join(__dirname, '..', 'miniapp', 'utils', 'share.js'))
  let shareMenuOpts = null
  const origShowShareMenu = global.wx.showShareMenu
  global.wx.showShareMenu = (opts) => { shareMenuOpts = opts }
  shareMod.showShareMenu()
  check('批304 showShareMenu 同时开启 shareAppMessage/shareTimeline',
    !!shareMenuOpts && Array.isArray(shareMenuOpts.menus) &&
      shareMenuOpts.menus.indexOf('shareAppMessage') !== -1 &&
      shareMenuOpts.menus.indexOf('shareTimeline') !== -1,
    JSON.stringify(shareMenuOpts))
  shareMod.showShareMenu() // 再调不抛错（API 缺失/失败分支静默）
  if (origShowShareMenu === undefined) delete global.wx.showShareMenu
  else global.wx.showShareMenu = origShowShareMenu

  const sharePages = [
    ['pages/index/index.js', 'DMK Reading 亲子阅读空间 · 陪孩子读原版好书', '/pages/index/index'],
    ['pages/books/books.js', 'DMK Reading 阅读空间 · 按 AR/蓝思选原版好书', '/pages/books/books'],
    ['pages/circle/circle.js', 'DMK Reading 阅读圈 · 看看小伙伴的阅读成就', '/pages/circle/circle'],
    ['pages/activity-pkg/activity-list/activity-list.js', 'DMK Reading 线下活动 · 一起参加阅读活动',
      '/pages/activity-pkg/activity-list/activity-list'],
  ]
  sharePages.forEach(([rel, title, path]) => {
    const pg = captureFresh(rel)
    const m = typeof pg.onShareAppMessage === 'function' ? pg.onShareAppMessage() : null
    const t = typeof pg.onShareTimeline === 'function' ? pg.onShareTimeline() : null
    const src = readMini(rel)
    const dump = JSON.stringify([m, t])
    check('批304 ' + rel + ' 转发/分享已开启且不泄露个人信息',
      !!m && m.title === title && m.path === path && !!t && t.title === title &&
        src.indexOf('share.showShareMenu()') !== -1 &&
        dump.indexOf('child_id') === -1 && dump.indexOf('张三') === -1,
      JSON.stringify({ m, t }))
  })

  // 书详情：动态标题/路径 + 缺数据回退
  const bdShare = captureFresh('pages/reading-pkg/book-detail/book-detail.js')
  bdShare.setData({ book: { id: 31, title: 'Rocket Girl' } })
  const bdM = bdShare.onShareAppMessage()
  const bdT = bdShare.onShareTimeline()
  check('批304 书详情转发带 book_id 与书名、无 child_id',
    bdM.title.indexOf('Rocket Girl') !== -1 &&
      bdM.path === '/pages/reading-pkg/book-detail/book-detail?book_id=31' &&
      bdT.query === 'book_id=31' && bdT.title.indexOf('Rocket Girl') !== -1,
    JSON.stringify({ bdM, bdT }))
  bdShare.setData({ book: null })
  const bdFallback = bdShare.onShareAppMessage()
  check('批304 书详情空态转发回退首页卡片',
    bdFallback.path === '/pages/index/index', JSON.stringify(bdFallback))

  // 活动详情：动态标题/路径
  const adShare = captureFresh('pages/activity-pkg/activity-detail/activity-detail.js')
  adShare._activityId = 9
  adShare.setData({ activity: { id: 9, title: '周末读书会' } })
  const adM = adShare.onShareAppMessage()
  const adT = adShare.onShareTimeline()
  check('批304 活动详情转发带 id 与活动名、无 child_id',
    adM.title.indexOf('周末读书会') !== -1 &&
      adM.path === '/pages/activity-pkg/activity-detail/activity-detail?id=9' &&
      adT.query === 'id=9',
    JSON.stringify({ adM, adT }))

  // 阅读护照：既有转发保留原口径 + 新增朋友圈标题不带姓名
  const pcShareTimeline = typeof pcShare.onShareTimeline === 'function' ? pcShare.onShareTimeline() : null
  check('批304 阅读护照保留原转发口径 + 朋友圈标题不带姓名',
    shareRes.path === '/pages/index/index' &&
      !!pcShareTimeline && pcShareTimeline.title.indexOf('张三') === -1 &&
      readMini('pages/member-pkg/profile-card/profile-card.wxml').indexOf('open-type="share"') !== -1,
    JSON.stringify({ shareRes, pcShareTimeline }))

  // P2-03：首屏 loading 门控假空态（打卡/徽章/名片/成绩单）
  let resolveCheckin = null
  api.getCheckins = () => new Promise((res) => { resolveCheckin = res })
  const ckLoad = captureFresh('pages/member-pkg/checkin/checkin.js')
  ckLoad._childId = 7
  ckLoad.setData({ year: 2026, month: 12, days: [{ day: 1 }] })
  const ckP = ckLoad.load()
  check('P2-03 打卡首屏 loading 门控空态', ckLoad.data.loading === true, String(ckLoad.data.loading))
  resolveCheckin({ dates: [], today_checked: false, current_streak: 0 })
  await ckP
  check('P2-03 打卡加载完成 loading 关闭', ckLoad.data.loading === false, String(ckLoad.data.loading))

  let resolveAch = null
  api.growthSummary = () => new Promise((res) => { resolveAch = res })
  api.pointsList = async () => []
  const achLoad = captureFresh('pages/member-pkg/achievement/achievement.js')
  achLoad._childId = 7
  const achP = achLoad.load()
  check('P2-03 徽章首屏 loading 门控空态', achLoad.data.loading === true, String(achLoad.data.loading))
  resolveAch({
    level: 'A', books_total: 0, words_total: 0, points_total: 0, words_remainder: 0,
    progress_in_level: 0, level_books_threshold: 10, milestone_nodes: [], milestones_awarded: [],
  })
  await achP
  check('P2-03 徽章加载完成 loading 关闭', achLoad.data.loading === false, String(achLoad.data.loading))

  let resolvePassport = null
  api.passport = () => new Promise((res) => { resolvePassport = res })
  const pcLoad = captureFresh('pages/member-pkg/profile-card/profile-card.js')
  pcLoad._childId = 7
  const pcP = pcLoad.load()
  check('P2-03 名片首屏 loading 门控空白', pcLoad.data.loading === true, String(pcLoad.data.loading))
  resolvePassport({
    child_name: '一把', english_name: 'A', level: 'A', words_total: 1, books_total: 1,
    points_total: 1, total_checkin_days: 1, milestones_awarded: [], milestone_awards: [],
    milestone_nodes: [], recent_books: [],
  })
  await pcP
  check('P2-03 名片加载完成 loading 关闭', pcLoad.data.loading === false, String(pcLoad.data.loading))

  let resolveQr = null
  api.getQuiz = () => new Promise((res) => { resolveQr = res })
  const qrLoad = captureFresh('pages/reading-pkg/quiz-result/quiz-result.js')
  const qrP = qrLoad.onLoad({ book_id: '31', child_id: '7' })
  check('P2-03 成绩单加载中显示骨架（loading 门控空白）',
    qrLoad.data.loading === true, String(qrLoad.data.loading))
  resolveQr({ status: 'locked', questions: [], best_score: 0, attempts_left: 0 })
  await qrP
  check('P2-03 成绩单加载完成 loading 关闭', qrLoad.data.loading === false, String(qrLoad.data.loading))

  // ---------- 批 293（2026-12-17）：后置工程项 P2-10 / P2-11 / P3-01~06（行为桩件） ----------
  if (typeof global.wx.stopPullDownRefresh !== 'function') global.wx.stopPullDownRefresh = () => {}
  if (typeof global.wx.redirectTo !== 'function') global.wx.redirectTo = () => {}
  if (typeof global.wx.navigateBack !== 'function') global.wx.navigateBack = () => {}
  if (typeof global.wx.getStorageInfoSync !== 'function') {
    global.wx.getStorageInfoSync = () => ({ keys: Object.keys(store) })
  }

  // P2-10 / S600：错误分类工具（demo_scope 与不可重试业务错误）
  check('S600 errors 分类：demo_scope 不可重试，422 不可重试，网络/5xx/429 可重试',
    errorsMod.isDemoScope({ errorCode: 'demo_scope' }) === true &&
      errorsMod.isDemoScope({ statusCode: 422 }) === false &&
      errorsMod.isRetryable({ statusCode: 422 }) === false &&
      errorsMod.isRetryable({ statusCode: 403 }) === false &&
      errorsMod.isRetryable({ statusCode: 500 }) === true &&
      errorsMod.isRetryable({ statusCode: 429 }) === true &&
      errorsMod.isRetryable({ statusCode: 0 }) === true,
    JSON.stringify({ demo: errorsMod.isDemoScope({ errorCode: 'demo_scope' }) }))

  // P2-10 / S679：入场券已签到 → 不出图、清二维码（行为）
  api.myEnrollments = async () => [{
    id: 1, status: 'checked_in', checked_in_at: '2026-12-15T10:05:00',
    ticket_code: 'TK2026121500000001', activity_title: '活动', activity_start_at: '2026-12-15 10:00:00',
  }]
  const tkChecked = captureFresh('pages/activity-pkg/ticket/ticket.js')
  tkChecked._childId = 7; tkChecked._enrollmentId = 1
  let drawCalls = 0
  tkChecked._scheduleTicketDraw = () => { drawCalls += 1 }
  tkChecked._boostBrightness = () => {}
  tkChecked._restoreBrightness = () => {}
  tkChecked._clearDrawTimers = () => {}
  await tkChecked.load()
  check('S679 入场券已签到：checkedIn=true、清二维码且不再调出图/调亮',
    tkChecked.data.checkedIn === true && tkChecked.data.qrImage === '' &&
      tkChecked.data.bcImage === '' && drawCalls === 0 &&
      tkChecked.data.enrollment && tkChecked.data.enrollment.status === 'checked_in',
    JSON.stringify({ c: tkChecked.data.checkedIn, d: drawCalls }))
  tkChecked._applyTerminalState({ status: 'refund_pending' })
  check('S679 入场券退款中：明确「退款审核中，入场券暂不可用」文案',
    tkChecked.data.terminalError === true &&
      tkChecked.data.errorDesc.indexOf('退款审核中，入场券暂不可用') !== -1,
    JSON.stringify({ e: tkChecked.data.errorDesc }))

  // P2-10 / P1-19：押金页首屏 loading 门控（加载中不显示假 0/空流水）
  let resolveDeposit = null
  api.myDeposit = () => new Promise((res) => { resolveDeposit = res })
  const depLoad = captureFresh('pages/order-pkg/deposit/deposit.js')
  depLoad._childId = 7
  const depPending = depLoad.load()
  check('P1-19 押金页加载中 loading=true 且不渲染假空态',
    depLoad.data.loading === true && depLoad.data.ledger.length === 0 && depLoad.data.dep === null,
    JSON.stringify({ l: depLoad.data.loading }))
  resolveDeposit({
    status: 'paid', need_supplement: false, available_amount: '1200.00',
    ledger: [{ id: 1, readable: '押金缴纳', amount: '1200.00', created_at: '2026-12-17T10:00:00' }],
  })
  await depPending
  check('P1-19 押金页加载完成 loading=false 并渲染流水',
    depLoad.data.loading === false && depLoad.data.ledger.length === 1,
    JSON.stringify({ l: depLoad.data.loading, n: depLoad.data.ledger.length }))

  // P2-10 / S682：订单页下拉刷新结束必停动画（行为）
  let stopCalls = 0
  global.wx.stopPullDownRefresh = () => { stopCalls += 1 }
  const ohPull = captureFresh('pages/order-pkg/order-history/order-history.js')
  ohPull._childId = null
  await ohPull.onPullDownRefresh()
  const orderJson = JSON.parse(readMini('pages/order-pkg/order-history/order-history.json'))
  check('S682 订单页下拉刷新结束必停动画 + enablePullDownRefresh 已开启',
    stopCalls === 1 && orderJson.enablePullDownRefresh === true,
    JSON.stringify({ stopCalls, enabled: orderJson.enablePullDownRefresh }))

  // P2-10 / S684：空题库独立空态 + 按钮走返回（行为）
  api.getQuiz = async () => ({ status: 'available', questions: [], attempts_left: 3, best_score: 0 })
  const qEmpty = captureFresh('pages/reading-pkg/quiz/quiz.js')
  qEmpty.setData({ bookId: 31, childId: 7 })
  let backCalls = 0
  global.wx.navigateBack = () => { backCalls += 1 }
  await qEmpty.load()
  qEmpty.onErrorAction()
  check('S684 空题库：emptyBank 门控、loading 关闭、错误按钮执行返回',
    qEmpty.data.emptyBank === true && qEmpty.data.loading === false &&
      qEmpty.data.loadError.indexOf('暂未准备好') !== -1 && backCalls === 1,
    JSON.stringify({ e: qEmpty.data.emptyBank, l: qEmpty.data.loading, b: backCalls }))

  // P2-10 / S600：订单页 demo_scope 行为（不显示假 0/可重试）
  api.myOrders = async () => { throw demoErr }
  const ohDemo = captureFresh('pages/order-pkg/order-history/order-history.js')
  ohDemo._childId = 7
  await ohDemo.load()
  check('S600 订单页 demo_scope：errorIsDemo=true、统一文案、列表不渲染假 0',
    ohDemo.data.errorIsDemo === true && ohDemo.data.loadError.indexOf('演示模式') !== -1 &&
      ohDemo.data.orders.length === 0,
    JSON.stringify({ d: ohDemo.data.errorIsDemo, o: ohDemo.data.orders.length }))

  // P2-10 / S602：媒体短票成功取票后调度续票定时器；clear 取消定时器（行为）
  mediaTicket.clear()
  store.token = 'TOK-RENEW'
  const origSetTimeout = global.setTimeout
  const origClearTimeout = global.clearTimeout
  const origPostRenew = req.post
  const timers = []
  let clearedTimers = 0
  global.setTimeout = (fn, ms) => {
    const t = { fn, ms, cleared: false }
    timers.push(t)
    return { unref() {}, __id: t }
  }
  global.clearTimeout = (handle) => {
    clearedTimers += 1
    if (handle && handle.__id) handle.__id.cleared = true
  }
  req.post = async () => ({ ticket: 'T-RENEW', expires_in: 600 })
  const renewTicket = await mediaTicket.ensure(true)
  check('S602 媒体短票成功取票后调度续票（10 分钟票提前 60s 续）',
    renewTicket === 'T-RENEW' && timers.some((t) => t.ms === 540000),
    JSON.stringify({ ticket: renewTicket, timers: timers.map((t) => t.ms) }))
  mediaTicket.clear()
  check('S602 媒体票 clear 取消续票定时器并清票', clearedTimers >= 1 && mediaTicket.get() === '',
    JSON.stringify({ clearedTimers, get: mediaTicket.get() }))
  global.setTimeout = origSetTimeout
  global.clearTimeout = origClearTimeout
  req.post = origPostRenew
  mediaTicket.clear()

  // P2-11：书城加载更多失败可见重试（不静默/不假到底）
  let bookCalls = 0
  api.listBooks = () => {
    bookCalls += 1
    if (bookCalls === 1) return Promise.reject(new Error('网络异常'))
    return Promise.resolve({ items: [{ id: 2, title: '第二页' }], total: 2 })
  }
  const booksP = captureFresh('pages/books/books.js')
  booksP.setData({
    books: [{ id: 1, title: '第一页' }], page: 1, loading: false, noMore: false,
    loaded: true, keyword: '', loadMoreError: false,
  })
  await booksP.onReachBottom()
  check('P2-11 书城翻页失败：保留列表并标 loadMoreError',
    booksP.data.loadMoreError === true && booksP.data.books.length === 1 && booksP.data.page === 1,
    JSON.stringify({ e: booksP.data.loadMoreError, n: booksP.data.books.length }))
  await booksP.onRetryLoadMore()
  check('P2-11 书城加载更多重试成功：追加并清错',
    booksP.data.loadMoreError === false && booksP.data.books.length === 2 && booksP.data.page === 2,
    JSON.stringify({ e: booksP.data.loadMoreError, n: booksP.data.books.length, p: booksP.data.page }))

  // P2-11：书架取消收藏/续借/取消预约在途锁（连点只发一次）
  api.currentBorrows = async () => []
  api.listFavorites = async () => []
  api.listReservations = async () => []
  api.passedBooks = async () => []
  api.quizStatusBatch = async () => ({ items: [] })
  api.getConfigs = async () => ({})
  const shelfLock = captureFresh('pages/shelf/shelf.js')
  shelfLock.setData({
    childId: 7, childName: '孩', cfg: { renew_limit: 1, reservation_hours: 72 },
  })
  let favCalls = 0
  api.removeFavorite = () => {
    favCalls += 1
    return new Promise((res) => setTimeout(() => res({}), 15))
  }
  const favA = shelfLock.onCancelFav({ currentTarget: { dataset: { id: 5 } } })
  const favB = shelfLock.onCancelFav({ currentTarget: { dataset: { id: 5 } } })
  await Promise.all([favA, favB])
  check('P2-11 书架取消收藏在途锁：连点只发一次', favCalls === 1, String(favCalls))
  let renewCalls = 0
  api.renewBorrow = () => {
    renewCalls += 1
    return new Promise((res) => setTimeout(() => res({ due_at: '2099-01-01' }), 15))
  }
  const prevModal = global.wx.showModal
  global.wx.showModal = (opts) => { if (opts && opts.success) opts.success({ confirm: true }) }
  shelfLock.onRenew({ currentTarget: { dataset: { item: { record_id: 1, canRenew: true, renewDays: 7 } } } })
  shelfLock.onRenew({ currentTarget: { dataset: { item: { record_id: 1, canRenew: true, renewDays: 7 } } } })
  await new Promise((r) => setTimeout(r, 30)); await tick()
  check('P2-11 书架续借在途锁：连点只发一次', renewCalls === 1, String(renewCalls))
  let resCancelCalls = 0
  api.cancelReservation = () => {
    resCancelCalls += 1
    return new Promise((res) => setTimeout(() => res({}), 15))
  }
  shelfLock.onCancelReservation({ currentTarget: { dataset: { id: 9 } } })
  shelfLock.onCancelReservation({ currentTarget: { dataset: { id: 9 } } })
  await new Promise((r) => setTimeout(r, 30)); await tick()
  check('P2-11 书架取消预约在途锁：连点只发一次', resCancelCalls === 1, String(resCancelCalls))
  global.wx.showModal = prevModal

  // P2-11：测验提交幂等键跨页持久化（同答案复用 / 改答案清 / 成功清）
  const quizKeyStore = require(path.join(__dirname, '..', 'miniapp', 'utils', 'quiz-key-store.js'))
  const qKeyQuestion = { id: 101, options: ['A', 'B', 'C'] }
  api.submitQuiz = async () => { throw new Error('网络异常') }
  const qk1 = captureFresh('pages/reading-pkg/quiz/quiz.js')
  qk1.setData({
    bookId: 31, childId: 7, bookTitle: '书', childName: '孩',
    questions: [qKeyQuestion], answers: [0], current: 0, selected: 0,
  })
  await qk1.onConfirmSubmit()
  const keyFromA = qk1._submitKey
  const qk2 = captureFresh('pages/reading-pkg/quiz/quiz.js')
  qk2.setData({
    bookId: 31, childId: 7, bookTitle: '书', childName: '孩',
    questions: [qKeyQuestion], answers: [0], current: 0, selected: 0,
  })
  await qk2.onConfirmSubmit()
  check('P2-11 测验同答案跨页重试复用同一提交幂等键',
    !!keyFromA && qk2._submitKey === keyFromA &&
      !!quizKeyStore.load(7, 31) && quizKeyStore.load(7, 31).key === keyFromA,
    JSON.stringify({ a: keyFromA, b: qk2._submitKey }))
  qk2.onPick({ currentTarget: { dataset: { index: 0 } } })
  check('P2-11 同答案重复点击不清持久化键', qk2._submitKey === keyFromA && !!quizKeyStore.load(7, 31))
  qk2.onPick({ currentTarget: { dataset: { index: 1 } } })
  check('P2-11 改答案清空内存与持久化提交键', qk2._submitKey === null && quizKeyStore.load(7, 31) === null)
  api.submitQuiz = async () => ({
    passed: true, score: 1, total: 1, attempts_left: 2, best_score: 1,
    words_added: 0, points_detail: [],
  })
  await qk2.onConfirmSubmit()
  check('P2-11 测验提交成功后清持久化键', qk2._submitKey === null && quizKeyStore.load(7, 31) === null)

  // P2-11：订单页请求序号（迟到旧响应不覆盖新列表）
  const ohResolvers = []
  api.myOrders = () => new Promise((res) => ohResolvers.push(res))
  const ohSeq = captureFresh('pages/order-pkg/order-history/order-history.js')
  ohSeq._childId = 7
  const ohOld = ohSeq.load()
  const ohNew = ohSeq.load()
  ohResolvers[1]({
    rows: [{ id: 2, order_no: 'NEW', order_type: 'formal_fee', status: 'paid' }],
    meta: { truncated: false, limit: 50 },
  })
  await tick()
  ohResolvers[0]({
    rows: [{ id: 1, order_no: 'OLD', order_type: 'formal_fee', status: 'paid' }],
    meta: { truncated: false, limit: 50 },
  })
  await Promise.all([ohOld, ohNew])
  check('P2-11 订单页迟到旧响应不覆盖新列表',
    ohSeq.data.orders.length === 1 && ohSeq.data.orders[0].order_no === 'NEW',
    JSON.stringify(ohSeq.data.orders.map((o) => o.order_no)))

  // P2-11：活动列表「我的报名」按 activity_is_past 控制签到码入口
  api.listActivities = async () => ({ rows: [], meta: { truncated: false, limit: 50 } })
  api.activitiesPast = async () => ({ items: [] })
  api.myEnrollments = async () => [
    {
      id: 1, activity_id: 10, status: 'enrolled', activity_is_past: true,
      activity_title: '旧活动', activity_start_at: '2026-01-01 10:00:00',
    },
    {
      id: 2, activity_id: 11, status: 'enrolled', activity_is_past: false,
      activity_title: '新活动', activity_start_at: '2099-01-01 10:00:00',
    },
  ]
  const alPast = captureFresh('pages/activity-pkg/activity-list/activity-list.js')
  alPast._childId = 7
  await alPast.load()
  const oldMine = alPast.data.myEnrollments.filter((m) => m.id === 1)[0]
  const newMine = alPast.data.myEnrollments.filter((m) => m.id === 2)[0]
  check('P2-11 我的报名已过活动不出示签到码（未过仍可出示）',
    !!oldMine && !!newMine && oldMine.canShowTicket === false && newMine.canShowTicket === true,
    JSON.stringify({ old: oldMine && oldMine.canShowTicket, recent: newMine && newMine.canShowTicket }))

  // P3-02：支付开关关闭时入口不建单/不支付/不拉收银台（负例）
  let payApiCalls = 0
  api.createOnlineOrder = async () => { payApiCalls += 1; return { id: 1, status: 'pending_payment' } }
  api.payOrder = async () => { payApiCalls += 1; return {} }
  let requestPaymentCalls = 0
  const prevRequestPayment = global.wx.requestPayment
  global.wx.requestPayment = () => { requestPaymentCalls += 1 }
  const buyGate = captureFresh('pages/member-pkg/purchase/purchase.js')
  buyGate.setData({ childId: 7, plans: [{ order_type: 'formal_fee', available: true }] })
  buyGate.onStoreGuide = () => {}
  await buyGate.onBuy({ currentTarget: { dataset: { type: 'formal_fee' } } })
  await buyGate._payOrder(1, 'formal_fee')
  const ohGate = captureFresh('pages/order-pkg/order-history/order-history.js')
  await ohGate.onPay({ currentTarget: { dataset: { id: 1 } } })
  global.wx.requestPayment = prevRequestPayment
  check('P3-02 支付开关关闭：purchase/order-history 不建单/不支付/不拉起收银台',
    payApiCalls === 0 && requestPaymentCalls === 0,
    JSON.stringify({ payApiCalls, requestPaymentCalls }))

  // P3-03：清会话清理账号相关缓存 + 隐私同意（无关键保留）
  store.token = 'TOK-CLEAR'
  store.parent = { id: 1 }
  store.order_keys_7 = { formal_fee: 'k' }
  store['quiz_result_7:31'] = '{}'
  store['quiz_submit_key_7:31'] = { key: 'k', sig: 's' }
  store.quiz_wrong_7 = 'x'
  store.mw_quiz_progress_7 = 'x'
  store.privacy_agreed = true
  store.privacy_agreed_version = 'v3'
  store.keep_pref = 'yes'
  global.wx.getStorageInfoSync = () => ({ keys: Object.keys(store) })
  localSessionMod.clearLocalSession()
  check('P3-03 清会话：账号缓存/隐私同意全清，无关键保留',
    !('token' in store) && !('parent' in store) &&
      !('order_keys_7' in store) && !('quiz_result_7:31' in store) &&
      !('quiz_submit_key_7:31' in store) && !('quiz_wrong_7' in store) &&
      !('mw_quiz_progress_7' in store) && !('privacy_agreed' in store) &&
      !('privacy_agreed_version' in store) && store.keep_pref === 'yes',
    JSON.stringify(Object.keys(store)))

  // P3-04：正式版不打 baseURL console.log（仅 devtools 打印）
  const appLogs = []
  const origConsoleLog = console.log
  console.log = (...args) => { appLogs.push(args.join(' ')) }
  let appPlatform = 'ios'
  global.wx.getSystemInfoSync = () => ({ platform: appPlatform })
  global.wx.getUpdateManager = undefined
  global.wx.onError = () => {}
  global.wx.onUnhandledRejection = () => {}
  global.wx.onNetworkStatusChange = () => {}
  global.wx.onNeedPrivacyAuthorization = undefined
  const prevApp = global.App
  let capturedApp = null
  global.App = (opts) => { capturedApp = opts }
  const appFull = path.join(__dirname, '..', 'miniapp', 'app.js')
  delete require.cache[require.resolve(appFull)]
  require(appFull)
  console.log = origConsoleLog
  const prodAppLogs = appLogs.slice()
  check('P3-04 正式版加载 app.js 不打印 baseURL',
    !!capturedApp && prodAppLogs.every((x) => x.indexOf('baseURL') === -1),
    JSON.stringify(prodAppLogs))
  appLogs.length = 0
  appPlatform = 'devtools'
  delete require.cache[require.resolve(appFull)]
  console.log = (...args) => { appLogs.push(args.join(' ')) }
  require(appFull)
  console.log = origConsoleLog
  const devAppLogs = appLogs.slice()
  check('P3-04 devtools 保留 baseURL 排查日志',
    devAppLogs.some((x) => x.indexOf('baseURL') !== -1),
    JSON.stringify(devAppLogs))
  global.App = prevApp

  // ---------- 批 297（2026-12-20）：播放审查余项与治理收口回归 ----------
  // ① A-P2-01：冷启动先取短票，音频 URL 不再回退 30 天长 token
  const api297 = api
  global.getApp = () => ({ globalData: { baseURL: 'https://api.test', token: 'TOK-297' } })
  global.wx.getStorageSync = (k) => (k in store ? store[k] : '')
  global.wx.setStorageSync = (k, v) => { store[k] = v }
  global.wx.removeStorageSync = (k) => { delete store[k] }
  store.token = 'TOK-297'
  delete store.media_ticket
  mediaTicket.clear()
  global.wx.request = defaultWxRequest
  global.wx.getNetworkType = ({ success }) => success({ networkType: 'wifi' })
  api297.getBookDetail = async () => ({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const pTicket = newReader()
  await pTicket.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const ticketAudio = pTicket._audio
  check('批297 A-P2-01 冷启动先取短票，音频 URL 不含长期 token',
    !!ticketAudio && String(ticketAudio.src).indexOf('ticket=') !== -1 &&
      String(ticketAudio.src).indexOf('token=') === -1,
    JSON.stringify(ticketAudio && ticketAudio.src))
  mediaTicket.clear()
  const noTokenQuery = mediaTicket.authQuery({ allowToken: false })
  const legacyQuery = mediaTicket.authQuery()
  check('批297 A-P2-01 音频短票模式不回退 token（默认调用仍兼容）',
    noTokenQuery === '' && legacyQuery.indexOf('token=') === 0,
    JSON.stringify({ noTokenQuery, legacyQuery }))
  pTicket.onUnload()
  await mediaTicket.ensure(true)

  // ② A-P2-01/298b：健康播放 ≥10s 且**短票已更换**才可再次自动续票重建；同票周期错误不再无限重置
  const origEnsure297 = mediaTicket.ensure
  const origTicketGet297 = mediaTicket.get
  let ticketVer297 = 0
  mediaTicket.get = () => (ticketVer297 ? 'T-NEW' : 'T-OLD')
  let ensure297 = 0
  mediaTicket.ensure = async () => { ensure297 += 1; return 'T-297' }
  const pRenew = newReader()
  await pRenew.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aRenew1 = pRenew._audio
  pRenew._audioAutoRetries = 1
  pRenew._audioHealthyFrom = Date.now() - 11000
  ticketVer297 = 1 // 短票周期已换（如长音频跨过 10 分钟续票）
  aRenew1.emit('error')
  await new Promise((r) => setTimeout(r, 260)); await tick()
  check('批297/298b A-P2-01 换票后健康播放再遇票据错误可再次自动续票重建',
    ensure297 === 2 && !!pRenew._audio && pRenew._audio !== aRenew1,
    JSON.stringify({ ensure297, changed: pRenew._audio !== aRenew1 }))
  const aRenew2 = pRenew._audio
  aRenew2.emit('error')
  await new Promise((r) => setTimeout(r, 100)); await tick()
  check('批297 A-P2-01 重建后立即再错不再自动重建（永久错误防循环）',
    ensure297 === 2 && pRenew._audio === aRenew2,
    JSON.stringify({ ensure297, same: pRenew._audio === aRenew2 }))
  pRenew.onUnload()

  // 批 298b：同一短票下每 11s 报错不得重置额度无限重建；换票后才允许再重置
  let ensureGate297 = 0
  mediaTicket.ensure = async () => { ensureGate297 += 1; return 'T-GATE' }
  ticketVer297 = 0
  const pHealthGate = newReader()
  await pHealthGate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const hAudio = pHealthGate._audio
  pHealthGate._audioAutoRetries = 1
  pHealthGate._audioHealthyFrom = Date.now() - 11000
  hAudio.emit('error')
  await new Promise((r) => setTimeout(r, 260)); await tick()
  check('批298b 同一短票健康11s后报错不重置额度（不自动重建）',
    ensureGate297 === 1 && pHealthGate._audio === hAudio,
    JSON.stringify({ ensureGate297, same: pHealthGate._audio === hAudio }))
  ticketVer297 = 1
  pHealthGate._audioHealthyFrom = Date.now() - 11000
  hAudio.emit('error')
  await new Promise((r) => setTimeout(r, 260)); await tick()
  check('批298b 短票更换后健康报错恢复一次自动续票重建',
    ensureGate297 === 2 && !!pHealthGate._audio && pHealthGate._audio !== hAudio,
    JSON.stringify({ ensureGate297, changed: pHealthGate._audio !== hAudio }))
  pHealthGate.onUnload()
  mediaTicket.get = origTicketGet297
  mediaTicket.ensure = origEnsure297

  // ③ A-P3-01：wx.request 多状态桩（429/206/超时/403 demo/401）
  const savedWxRequest297 = global.wx.request
  const savedGetNet297 = global.wx.getNetworkType
  const savedShowToast297 = global.wx.showToast
  const savedReLaunch297 = global.wx.reLaunch
  global.wx.getNetworkType = ({ success }) => success({ networkType: 'wifi' })
  global.wx.showToast = () => {}
  let relaunch297 = 0
  global.wx.reLaunch = () => { relaunch297 += 1 }
  global.wx.request = (opts) => opts.success({
    statusCode: 429,
    data: { detail: '请求过于频繁' },
    headers: { 'Retry-After': '7' },
  })
  const err429 = await req.post('/api/miniapp/reading/progress', {}, { showError: false }).then(
    () => null, (e) => e)
  check('批297 A-P2-03 请求层 429 错误带 statusCode=429 与 retryAfter=7',
    !!err429 && err429.statusCode === 429 && err429.retryAfter === 7,
    JSON.stringify(err429 && { s: err429.statusCode, r: err429.retryAfter }))

  global.wx.request = (opts) => opts.success({ statusCode: 206, data: { ok: true }, headers: {} })
  const res206 = await req.get('/api/miniapp/books/31/audio', null, { withHeaders: true, showError: false })
  check('批297 A-P3-01 请求层 206 视为成功并透传 statusCode',
    res206.statusCode === 206 && res206.data.ok === true, JSON.stringify(res206))

  global.wx.request = (opts) => opts.fail({ errMsg: 'request:fail timeout' })
  const errTimeout = await req.get('/api/miniapp/books/31/audio', null, { showError: false }).then(
    () => null, (e) => e)
  check('批297 A-P3-01 请求层超时 fail：statusCode=0 + isNetwork',
    !!errTimeout && errTimeout.statusCode === 0 && errTimeout.isNetwork === true,
    JSON.stringify(errTimeout && { s: errTimeout.statusCode, n: errTimeout.isNetwork }))

  global.wx.request = (opts) => opts.success({
    statusCode: 403, data: { detail: '演示模式', error_code: 'demo_scope' }, headers: {},
  })
  const err403 = await req.get('/api/miniapp/books/31/progress', null, { showError: false }).then(
    () => null, (e) => e)
  check('批297 A-P3-01 请求层 403 带 errorCode/demoScope/statusCode',
    !!err403 && err403.errorCode === 'demo_scope' && err403.demoScope === true &&
      err403.statusCode === 403,
    JSON.stringify(err403 && { c: err403.errorCode, d: err403.demoScope, s: err403.statusCode }))

  store.token = 'T-401'
  store.parent = { id: 1 }
  store.children = [{ id: 7 }]
  global.wx.getStorageInfoSync = () => ({ keys: Object.keys(store) })
  global.wx.request = (opts) => opts.success({ statusCode: 401, data: { detail: '请先登录' }, headers: {} })
  const err401 = await req.get('/api/miniapp/children', null, { showError: false }).then(
    () => null, (e) => e)
  check('批297 A-P3-01 请求层 401 清会话并 reLaunch',
    !!err401 && relaunch297 === 1 && !('token' in store) && !('parent' in store),
    JSON.stringify({ r: relaunch297, keys: Object.keys(store) }))
  check('批298 P2-4 请求层 401 错误对象保留 statusCode=401',
    !!err401 && err401.statusCode === 401, JSON.stringify({ s: err401 && err401.statusCode }))
  global.wx.request = defaultWxRequest
  global.wx.getNetworkType = ({ success }) => success({ networkType: 'wifi' })

  // ④ A-P2-03：reader 429 不推进起点、按 Retry-After 自动补报
  store.token = 'TOK-297'
  await mediaTicket.ensure(true)
  const p429 = newReader()
  await p429.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a429 = p429._audio
  a429.currentTime = 20
  p429._sessionStart = 10
  p429._reportRetryDelay = () => 10
  const reportCalls297 = []
  let failOnce429 = true
  api297.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls297.push({ position, sessionStart })
    if (failOnce429) {
      failOnce429 = false
      const e = new Error('请求过于频繁，请 7 秒后再试')
      e.statusCode = 429
      e.retryAfter = 0
      throw e
    }
    return { coverage_percent: 20, finished: false }
  }
  const firstTry429 = await p429._reportNow(true)
  check('批297 A-P2-03 429 首次失败不推进起点、不丢区间',
    firstTry429 === null && p429._sessionStart === 10 && reportCalls297.length === 1,
    JSON.stringify({ s: p429._sessionStart, calls: reportCalls297 }))
  await new Promise((r) => setTimeout(r, 40)); await tick()
  check('批297 A-P2-03 429 按 Retry-After 自动补报并成功推进起点',
    reportCalls297.length === 2 && reportCalls297[1].position === 20 &&
      reportCalls297[1].sessionStart === 10 && p429._sessionStart === 20 &&
      p429._reportRetryTimer === null,
    JSON.stringify({ calls: reportCalls297, s: p429._sessionStart }))
  p429.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ④a 批 298b（第二轮专家复查 P1）：普通心跳 429 必须按**原失败笔** [10,20] 重放，
  // 不得因重试窗内回拖（起点变小→ position<=sessionStart 早退）或起点被推进而丢区间
  const pBeat = newReader()
  await pBeat.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aBeat = pBeat._audio
  aBeat.currentTime = 20
  pBeat._sessionStart = 10
  pBeat._reportRetryDelay = () => 20
  const beatCalls = []
  let beatFail = true
  api297.reportProgress = async (childId, bookId, position, sessionStart) => {
    beatCalls.push({ position, sessionStart })
    if (beatFail) {
      beatFail = false
      const e = new Error('请求过于频繁'); e.statusCode = 429; e.retryAfter = 0
      throw e
    }
    return { coverage_percent: 25, finished: false }
  }
  await pBeat._reportNow(true)
  check('批298b 普通心跳429后记录失败笔 {10,20}',
    beatCalls.length === 1 && !!pBeat._reportRetryTimer &&
      !!pBeat._reportRetryBeat && pBeat._reportRetryBeat.sessionStart === 10 &&
      pBeat._reportRetryBeat.position === 20,
    JSON.stringify({ calls: beatCalls, beat: pBeat._reportRetryBeat }))
  // 重试窗内回拖到 5s（onSeekChange 会把起点置 min(旧,5)=5）
  pBeat._sessionStart = 5
  aBeat.currentTime = 5
  await new Promise((r) => setTimeout(r, 45)); await tick(); await tick()
  check('批298b 回拖后仍按失败笔 [10,20] 补报且不回退/推进当前起点',
    beatCalls.length === 2 && beatCalls[1].position === 20 &&
      beatCalls[1].sessionStart === 10 && pBeat._sessionStart === 5 &&
      pBeat._reportRetryTimer === null && pBeat._reportRetryBeat === null,
    JSON.stringify({ calls: beatCalls, start: pBeat._sessionStart }))
  pBeat.onUnload()

  // ④a-2 起点已被另一笔成功推进到 30：仍按失败笔 [10,20] 重放，不改当前起点 30
  const pBeatAdv = newReader()
  await pBeatAdv.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aBeatAdv = pBeatAdv._audio
  aBeatAdv.currentTime = 20
  pBeatAdv._sessionStart = 10
  pBeatAdv._reportRetryDelay = () => 20
  const advCalls = []
  let advFail = true
  api297.reportProgress = async (childId, bookId, position, sessionStart) => {
    advCalls.push({ position, sessionStart })
    if (advFail) {
      advFail = false
      const e = new Error('请求过于频繁'); e.statusCode = 429; e.retryAfter = 0
      throw e
    }
    return { coverage_percent: 45, finished: false }
  }
  await pBeatAdv._reportNow(true)
  pBeatAdv._sessionStart = 30
  aBeatAdv.currentTime = 30
  await new Promise((r) => setTimeout(r, 45)); await tick(); await tick()
  check('批298b 起点被推进后仍能补失败笔 [10,20] 且不覆盖当前起点 30',
    advCalls.length === 2 && advCalls[1].position === 20 &&
      advCalls[1].sessionStart === 10 && pBeatAdv._sessionStart === 30,
    JSON.stringify({ calls: advCalls, start: pBeatAdv._sessionStart }))
  pBeatAdv.onUnload()

  // ④a-3 负例：并发成功笔 [10,25] 已覆盖失败笔 [10,20] → 清定时器且不重复补报
  const pBeatCov = newReader()
  await pBeatCov.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aBeatCov = pBeatCov._audio
  aBeatCov.currentTime = 20
  pBeatCov._sessionStart = 10
  pBeatCov._reportRetryDelay = () => 20
  const covCalls = []
  let covFail = true
  api297.reportProgress = async (childId, bookId, position, sessionStart) => {
    covCalls.push({ position, sessionStart })
    if (covFail) {
      covFail = false
      const e = new Error('请求过于频繁'); e.statusCode = 429; e.retryAfter = 0
      throw e
    }
    return { coverage_percent: 30, finished: false }
  }
  await pBeatCov._reportNow(true)
  aBeatCov.currentTime = 25
  await pBeatCov._reportNow(true)
  await new Promise((r) => setTimeout(r, 45)); await tick(); await tick()
  check('批298b 成功笔已覆盖失败区间时清定时器且不重复补报',
    covCalls.length === 2 && covCalls[1].position === 25 &&
      covCalls[1].sessionStart === 10 && pBeatCov._reportRetryTimer === null &&
      pBeatCov._sessionStart === 25,
    JSON.stringify({ calls: covCalls, start: pBeatCov._sessionStart }))
  pBeatCov.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ④b 批 298（专家复查必修 ①）：完播 429 + 并发心跳成功，不得清掉完播重试定时器
  const pEnd429 = newReader()
  await pEnd429.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aEnd429 = pEnd429._audio
  aEnd429.currentTime = 35
  pEnd429._sessionStart = 30
  pEnd429._rawCurrent = 35
  pEnd429._reportRetryDelay = () => 10
  const end429Calls = []
  let resolveEndHb = null
  api297.reportProgress = (childId, bookId, position, sessionStart) => {
    end429Calls.push({ position, sessionStart })
    if (end429Calls.length === 1) {
      return new Promise((res) => { resolveEndHb = res })
    }
    if (end429Calls.length === 2) {
      const e = new Error('请求过于频繁')
      e.statusCode = 429
      e.retryAfter = 0
      return Promise.reject(e)
    }
    return Promise.resolve({ coverage_percent: 100, finished: true })
  }
  const endHb = pEnd429._reportNow(false) // 在途心跳 [30,35]
  aEnd429.currentTime = 36
  pEnd429._rawCurrent = 36
  aEnd429.emit('ended') // 完播上报 [30,36] → 429
  await tick(); await tick()
  check('批298 完播429后保留 pending/定时器/可见失败态',
    pEnd429._pendingEndReport === 36 && !!pEnd429._reportRetryTimer &&
      pEnd429.data.progressLoadFailed === true,
    JSON.stringify({ pending: pEnd429._pendingEndReport, timer: !!pEnd429._reportRetryTimer,
      failed: pEnd429.data.progressLoadFailed }))
  resolveEndHb({ coverage_percent: 90, finished: false }) // 并发成功只覆盖到 35
  await endHb; await tick()
  check('批298 并发成功（未覆盖末段）不得清掉完播429重试定时器',
    pEnd429._pendingEndReport === 36 && !!pEnd429._reportRetryTimer &&
      pEnd429._sessionStart === 35,
    JSON.stringify({ pending: pEnd429._pendingEndReport, timer: !!pEnd429._reportRetryTimer,
      start: pEnd429._sessionStart }))
  await new Promise((r) => setTimeout(r, 40)); await tick(); await tick()
  check('批298 重试窗口后末段自动补报并清 pending/失败态（按失败笔起于 30）',
    end429Calls.length === 3 && end429Calls[2].position === 36 &&
      end429Calls[2].sessionStart === 30 && pEnd429._sessionStart === 35 &&
      pEnd429._pendingEndReport === null &&
      pEnd429.data.progressLoadFailed === false && pEnd429._reportRetryTimer === null,
    JSON.stringify({ calls: end429Calls, start: pEnd429._sessionStart,
      pending: pEnd429._pendingEndReport,
      failed: pEnd429.data.progressLoadFailed }))
  pEnd429.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ⑤ A-P3-01：真异步 seek——迟到回调落位只同步 UI/清落地、不重置起点
  const pAsync = newReader()
  await pAsync.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const asyncAudio = pAsync._audio
  asyncAudio.seekAsync = true
  asyncAudio.seekDelayMs = 30
  asyncAudio.seekedAt = 13
  pAsync._sessionStart = 10
  pAsync._markUserSeek(10)
  pAsync._needsRateLanding = true
  asyncAudio.seek(10)
  check('批297 A-P3-01 异步 seek 未回调前保持 pending 与起点',
    pAsync._userSeekTarget === 10 && pAsync._sessionStart === 10,
    JSON.stringify({ target: pAsync._userSeekTarget, s: pAsync._sessionStart }))
  await new Promise((r) => setTimeout(r, 70)); await tick()
  check('批297 A-P3-01 迟到的异步 onSeeked 只同步 UI/清落地、不重置起点',
    pAsync._sessionStart === 10 && pAsync._needsRateLanding === false &&
      pAsync.data.currentTime === 13 && pAsync._userSeekTarget === null,
    JSON.stringify({
      s: pAsync._sessionStart, need: pAsync._needsRateLanding,
      t: pAsync.data.currentTime, target: pAsync._userSeekTarget,
    }))
  pAsync.onUnload()

  // ⑦ A-P3-01 基础库版本维度：老基础库缺 setInnerAudioOption 时不得抛异常
  const prevSetAudioOption297 = global.wx.setInnerAudioOption
  global.wx.setInnerAudioOption = undefined
  let oldLibOk297 = false
  try {
    const pOldLib = newReader()
    await pOldLib.onLoad({ book_id: '31', child_id: '7' })
    await tick(); await tick(); await tick()
    oldLibOk297 = !!pOldLib._audio
    pOldLib.onUnload()
  } catch (e) {
    oldLibOk297 = false
  }
  global.wx.setInnerAudioOption = prevSetAudioOption297
  check('批297 A-P3-01 老基础库缺 setInnerAudioOption 不抛异常且可建音频', oldLibOk297, String(oldLibOk297))

  // ===== 批 298（2026-12-21）：播放可靠性对抗修复（3 P1 + 4 P2） =====
  // P1-1：多笔 429 失败笔队列——回拖后的 [10,20] 不得覆盖先前失败笔 [0,30]
  const pQueue = newReader()
  await pQueue.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  pQueue._baselineSent = true
  const qAudio = pQueue._audio
  pQueue._sessionStart = 0
  qAudio.currentTime = 30
  pQueue._reportRetryDelay = () => 15
  const qCalls = []
  let qFailLeft = 2
  api297.reportProgress = async (childId, bookId, position, sessionStart) => {
    qCalls.push({ position, sessionStart })
    if (qFailLeft > 0) {
      qFailLeft -= 1
      const e = new Error('请求过于频繁'); e.statusCode = 429; e.retryAfter = 0
      throw e
    }
    return { coverage_percent: 55, finished: false }
  }
  await pQueue._reportNow(true) // 第一笔 [0,30] 429
  pQueue._sessionStart = 10
  qAudio.currentTime = 20
  await pQueue._reportNow(true) // 第二笔 [10,20] 429
  check('批298 P1-1 两笔429失败笔都保留在队列（后者不覆盖前者）',
    pQueue._reportRetryQueue.length === 2 &&
      pQueue._reportRetryQueue[0].sessionStart === 0 && pQueue._reportRetryQueue[0].position === 30 &&
      pQueue._reportRetryQueue[1].sessionStart === 10 && pQueue._reportRetryQueue[1].position === 20,
    JSON.stringify({ queue: pQueue._reportRetryQueue, calls: qCalls }))
  await new Promise((r) => setTimeout(r, 60)); await tick(); await tick(); await tick()
  check('批298 P1-1 定时器按原失败笔顺序重放两笔并清空队列',
    qCalls.length === 4 && qCalls[2].sessionStart === 0 && qCalls[2].position === 30 &&
      qCalls[3].sessionStart === 10 && qCalls[3].position === 20 &&
      pQueue._reportRetryQueue.length === 0 && pQueue._reportRetryTimer === null,
    JSON.stringify({ calls: qCalls, queue: pQueue._reportRetryQueue }))
  pQueue.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // P1-2：基线未返回前不得抢发正式上报；起播必须等待基线成功；基线失败给可见错误态
  const pBaseOrder = newReader()
  await pBaseOrder.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const baseAudio = pBaseOrder._audio
  const baseCalls = []
  let resolveBase = null
  api297.reportProgress = (childId, bookId, position, sessionStart) => {
    baseCalls.push({ position, sessionStart })
    if (baseCalls.length === 1) {
      return new Promise((resolve) => { resolveBase = resolve })
    }
    return Promise.resolve({ coverage_percent: 100, finished: true })
  }
  baseAudio.currentTime = 36
  pBaseOrder._sessionStart = 0
  const basePromise = pBaseOrder._sendBaseline(0)
  const baseReportPromise = pBaseOrder._reportNow(true)
  await tick(); await tick()
  check('批298 P1-2 基线响应未返回时正式上报不得抢跑（仍只有基线一笔）',
    baseCalls.length === 1 && baseCalls[0].position === 0 && baseCalls[0].sessionStart === 0 &&
      !!pBaseOrder._baselineInFlight && resolveBase != null,
    JSON.stringify({ calls: baseCalls, inFlight: !!pBaseOrder._baselineInFlight }))
  resolveBase({ coverage_percent: 0, finished: false })
  await basePromise
  const baseReportRes = await baseReportPromise
  await tick()
  check('批298 P1-2 基线成功后才按序发送正式上报并成功',
    baseCalls.length === 2 && baseCalls[1].position === 36 && baseCalls[1].sessionStart === 0 &&
      !!baseReportRes && pBaseOrder._baselineSent === true && pBaseOrder._baselineInFlight === null,
    JSON.stringify({ calls: baseCalls, res: !!baseReportRes }))
  pBaseOrder.onUnload()

  const pPlayGate = newReader()
  await pPlayGate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const playGateAudio = pPlayGate._audio
  let resolvePlayBase = null
  api297.reportProgress = (childId, bookId, position, sessionStart) => {
    if (position === sessionStart) {
      return new Promise((resolve) => { resolvePlayBase = resolve })
    }
    return Promise.resolve({ coverage_percent: 0, finished: false })
  }
  pPlayGate.onTogglePlay()
  await tick()
  check('批318b Android 点击同栈同步起播（基线网络未返回也已调用 play，不丢用户手势）',
    playGateAudio.playCalls === 1 && !!resolvePlayBase,
    JSON.stringify({ plays: playGateAudio.playCalls, pending: !!resolvePlayBase }))
  resolvePlayBase({ coverage_percent: 0, finished: false })
  await tick(); await tick()
  check('批318b Android 基线成功后不重复调用 play',
    playGateAudio.playCalls === 1 && pPlayGate._baselineSent === true,
    JSON.stringify({ plays: playGateAudio.playCalls, sent: pPlayGate._baselineSent }))
  pPlayGate.onUnload()

  // 批 318k：iOS 首击同栈起播（0.1.40 真机：等基线回调再 play 偶发不播，需点第二次）；基线并行，失败仍暂停报错
  const pPlayGateIos = newIosReader()
  await pPlayGateIos.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const playGateIosAudio = pPlayGateIos._audio
  let resolveIosBase = null
  api297.reportProgress = (childId, bookId, position, sessionStart) => {
    if (position === sessionStart) {
      return new Promise((resolve) => { resolveIosBase = resolve })
    }
    return Promise.resolve({ coverage_percent: 0, finished: false })
  }
  playGateIosAudio.emit('canplay')
  await tick()
  pPlayGateIos.onTogglePlay()
  await tick()
  check('批318k iOS 首击同栈同步 audio.play（基线网络未返回也已起播，不丢手势）',
    playGateIosAudio.playCalls === 1 && !!resolveIosBase,
    JSON.stringify({ plays: playGateIosAudio.playCalls, pending: !!resolveIosBase }))
  resolveIosBase({ coverage_percent: 0, finished: false })
  await tick(); await tick()
  check('批318k iOS 基线成功后不重复 audio.play',
    playGateIosAudio.playCalls === 1 && pPlayGateIos._baselineSent === true,
    JSON.stringify({ plays: playGateIosAudio.playCalls, sent: pPlayGateIos._baselineSent }))
  pPlayGateIos.onUnload()

  const pBaseFailIos = newIosReader()
  await pBaseFailIos.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const baseFailIosAudio = pBaseFailIos._audio
  baseFailIosAudio.emit('canplay')
  await tick()
  api297.reportProgress = async () => { throw new Error('network down') }
  pBaseFailIos.onTogglePlay()
  await tick(); await tick(); await tick()
  check('批318k iOS 基线失败：已同栈起播后暂停并给可见错误态/重试',
    baseFailIosAudio.playCalls === 1 && baseFailIosAudio.pauseCalls === 1 &&
      pBaseFailIos.data.playState === 'error' && pBaseFailIos.data.canRetry === true &&
      pBaseFailIos._wantPlay === false &&
      pBaseFailIos.data.anomalyMsg.indexOf('重试') !== -1,
    JSON.stringify({ plays: baseFailIosAudio.playCalls, pauses: baseFailIosAudio.pauseCalls,
      st: pBaseFailIos.data.playState, retry: pBaseFailIos.data.canRetry,
      want: pBaseFailIos._wantPlay, msg: pBaseFailIos.data.anomalyMsg }))
  pBaseFailIos.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  const pBaseFail = newReader()
  await pBaseFail.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const baseFailAudio = pBaseFail._audio
  api297.reportProgress = async () => { throw new Error('network down') }
  pBaseFail.onTogglePlay()
  await tick(); await tick(); await tick()
  check('批318b Android 基线失败：暂停并给可见错误态/重试（不悬空播放意图）',
    baseFailAudio.playCalls === 1 && baseFailAudio.pauseCalls === 1 &&
      pBaseFail.data.playState === 'error' &&
      pBaseFail.data.canRetry === true && pBaseFail._baselineSent === false &&
      pBaseFail._wantPlay === false &&
      pBaseFail.data.anomalyMsg.indexOf('重试') !== -1,
    JSON.stringify({ plays: baseFailAudio.playCalls, pauses: baseFailAudio.pauseCalls,
      st: pBaseFail.data.playState, retry: pBaseFail.data.canRetry,
      sent: pBaseFail._baselineSent, want: pBaseFail._wantPlay,
      msg: pBaseFail.data.anomalyMsg }))
  pBaseFail.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 批 318（Android 真机：进入播放页需点 3 次才播）：canplay 前 play() 被系统静默丢弃且无 onPlay，
  // _wantPlay 仍为 true；canplay 后必须自动补播一次，避免下一次点击落入「暂停」分支清掉意图。
  const pAndroidPre = newReader()
  await pAndroidPre.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const androidPreAudio = pAndroidPre._audio
  androidPreAudio.currentTime = 20
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  pAndroidPre.onTogglePlay()
  await tick(); await tick()
  const preCanplayPlays = androidPreAudio.playCalls
  androidPreAudio.emit('canplay')
  await new Promise((r) => setTimeout(r, 150))
  check('批318 Android canplay 前 play 被丢弃：canplay 后自动补播（不再需点 3 次）',
    preCanplayPlays === 1 && androidPreAudio.playCalls === 2 &&
      pAndroidPre._wantPlay === true && pAndroidPre._playBeforeCanplay === false,
    JSON.stringify({ before: preCanplayPlays, after: androidPreAudio.playCalls,
      want: pAndroidPre._wantPlay, flag: pAndroidPre._playBeforeCanplay }))
  // 批 318c（Android-only）：尚未真正 onPlay 前再点播放键 = 重试起播（不是暂停），
  // 系统 pause/stop 噪声不撤销播放意图；真正 onPlay 后点击才恢复暂停语义。
  const pAndroidPending = newReader()
  await pAndroidPending.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const androidPendingAudio = pAndroidPending._audio
  pAndroidPending.onTogglePlay()
  await tick(); await tick()
  const firstPlayCalls = androidPendingAudio.playCalls
  pAndroidPending.onTogglePlay() // 未 onPlay 前再点：应重试而非暂停
  await tick(); await tick()
  const retryPlayCalls = androidPendingAudio.playCalls
  androidPendingAudio.emit('pause') // 系统噪声
  androidPendingAudio.emit('stop')
  check('批318c Android 未真正起播前再点：不暂停而重试，pause/stop 噪声不清播放意图',
    firstPlayCalls === 1 && retryPlayCalls === 2 && androidPendingAudio.pauseCalls === 0 &&
      pAndroidPending._wantPlay === true && pAndroidPending.data.playing === false,
    JSON.stringify({ first: firstPlayCalls, retry: retryPlayCalls,
      pauses: androidPendingAudio.pauseCalls, want: pAndroidPending._wantPlay }))
  androidPendingAudio.emit('play') // 真正 onPlay 后点击才回到暂停语义
  const playedAfterOnPlay = pAndroidPending.data.playing === true
  pAndroidPending.onTogglePlay()
  check('批318c Android 真正 onPlay 后再点恢复暂停语义（一次点击即暂停）',
    playedAfterOnPlay && androidPendingAudio.pauseCalls === 1 &&
      pAndroidPending._wantPlay === false && pAndroidPending.data.playing === false,
    JSON.stringify({ wasPlaying: playedAfterOnPlay, pauses: androidPendingAudio.pauseCalls,
      want: pAndroidPending._wantPlay, playing: pAndroidPending.data.playing }))
  pAndroidPending.onUnload()

  // 批 318c：音频尚未创建就点播放（H1 pendingTapPlay 路径）也必须保持意图并由异步初始化起播
  const pPendingTap = newReader()
  const pendingLoad = pPendingTap.onLoad({ book_id: '31', child_id: '7' })
  pPendingTap.onTogglePlay() // 详情/票据未回，_audio 尚为 null
  await pendingLoad; await tick(); await tick(); await tick()
  const pendingTapAudio = pPendingTap._audio
  await new Promise((r) => setTimeout(r, 150))
  check('批318c Android 音频未创建时首点：pendingTapPlay 路径异步补播且保持播放意图',
    !!pendingTapAudio && pendingTapAudio.playCalls >= 1 && pPendingTap._wantPlay === true,
    JSON.stringify({ hasAudio: !!pendingTapAudio,
      plays: pendingTapAudio && pendingTapAudio.playCalls, want: pPendingTap._wantPlay }))
  pAndroidPre.onUnload()
  pPendingTap.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 批 318d（Android-only）：首击抢在进度接口返回前时先等待续播点，不得直接从 0 起播
  let resolveResumeProgress = null
  api297.getProgress = () => new Promise((resolve) => { resolveResumeProgress = resolve })
  const pResumeGate = newReader()
  await pResumeGate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const resumeGateAudio = pResumeGate._audio
  pResumeGate.onTogglePlay()
  await tick(); await tick()
  const playsBeforeProgress = resumeGateAudio.playCalls
  check('批318d Android 进度未回时点播放：先不发 play（等待续播点）并显示加载态',
    playsBeforeProgress === 0 && pResumeGate._wantPlay === true &&
      pResumeGate._progressDeferredPlay === true && pResumeGate.data.audioLoading === true &&
      typeof resolveResumeProgress === 'function',
    JSON.stringify({ plays: playsBeforeProgress, want: pResumeGate._wantPlay,
      loading: pResumeGate.data.audioLoading,
      deferred: pResumeGate._progressDeferredPlay, waiting: !!resolveResumeProgress }))
  resolveResumeProgress({
    coverage_percent: 30, finished: false, last_position: 30, resume_position: 30,
  })
  await tick(); await tick(); await tick()
  check('批318d 进度返回后写 startTime=30 到 src 前并起播（不再先 seek）',
    resumeGateAudio.startTime === 30 && resumeGateAudio.srcStartTime === 30 &&
      resumeGateAudio.seekCalls.length === 0 && resumeGateAudio.playCalls === 1 &&
      pResumeGate._resumePoint === 30 && pResumeGate._resumeViaStartTime === true,
    JSON.stringify({ st: resumeGateAudio.startTime, srcSt: resumeGateAudio.srcStartTime,
      seeks: resumeGateAudio.seekCalls, plays: resumeGateAudio.playCalls,
      point: pResumeGate._resumePoint, via: pResumeGate._resumeViaStartTime }))
  pResumeGate.onUnload()
  api297.getProgress = async () => ({
    coverage_percent: 30, finished: false, last_position: 30, resume_position: 30,
  })

  // 批 318i：Android onPlay 不再 seek；startTime 由 timeupdate 确认落点
  const pResumeRecover = newReader()
  await pResumeRecover.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const recoverAudio = pResumeRecover._audio
  recoverAudio.seekCalls.length = 0
  pResumeRecover.onTogglePlay()
  await tick(); await tick()
  recoverAudio.currentTime = 0
  recoverAudio.emit('play')
  await tick(); await tick()
  check('批318i Android onPlay 不 seek：保持 startTime 待确认且会话起点=30',
    recoverAudio.startTime === 30 && recoverAudio.seekCalls.length === 0 &&
      pResumeRecover._resumePoint === 30 && pResumeRecover._resumeViaStartTime === true &&
      pResumeRecover._resumePendingConfirm === true && pResumeRecover._sessionStart === 30 &&
      pResumeRecover.data.currentTime === 30,
    JSON.stringify({ st: recoverAudio.startTime, seeks: recoverAudio.seekCalls,
      point: pResumeRecover._resumePoint, via: pResumeRecover._resumeViaStartTime,
      pending: pResumeRecover._resumePendingConfirm, s: pResumeRecover._sessionStart }))
  recoverAudio.currentTime = 30
  recoverAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318i Android timeupdate 到续播点后确认 startTime 落点',
    pResumeRecover._resumeApplied === true && pResumeRecover._resumeViaStartTime === false &&
      pResumeRecover._resumePendingConfirm === false && pResumeRecover._sessionStart === 30,
    JSON.stringify({ applied: pResumeRecover._resumeApplied,
      via: pResumeRecover._resumeViaStartTime, pending: pResumeRecover._resumePendingConfirm,
      s: pResumeRecover._sessionStart }))
  pResumeRecover.onUnload()

  // 批 318d：重试定时器遇到系统已处于播放/缓冲态（paused=false）不再重复 play
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const pPausedFalse = newReader()
  await pPausedFalse.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const pausedFalseAudio = pPausedFalse._audio
  pausedFalseAudio.paused = false
  pPausedFalse._wantPlay = true
  pPausedFalse._schedulePlayRetry(pausedFalseAudio, 10)
  await new Promise((r) => setTimeout(r, 40))
  check('批318d Android 重试定时器遇 paused=false 不重复 play（避免重置续播落点）',
    pausedFalseAudio.playCalls === 0 && pPausedFalse._playRetryTimer === null,
    JSON.stringify({ plays: pausedFalseAudio.playCalls, timer: !!pPausedFalse._playRetryTimer }))
  pPausedFalse.onUnload()
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })

  // 批 318e：进度失败时放行起播并呈现失败态（不能无限等待）
  let rejectResumeFail = null
  api297.getProgress = () => new Promise((res, rej) => { rejectResumeFail = rej })
  const pResumeFail = newReader()
  await pResumeFail.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const resumeFailAudio = pResumeFail._audio
  pResumeFail.onTogglePlay()
  await tick(); await tick()
  const playsBeforeFail = resumeFailAudio.playCalls
  rejectResumeFail(Object.assign(new Error('network'), { statusCode: 0 }))
  await tick(); await tick(); await tick()
  check('批318e Android 进度失败：先等待、失败后放行起播并给可见失败态',
    playsBeforeFail === 0 && resumeFailAudio.playCalls === 1 &&
      pResumeFail.data.progressLoadFailed === true,
    JSON.stringify({ before: playsBeforeFail, after: resumeFailAudio.playCalls,
      failed: pResumeFail.data.progressLoadFailed }))
  pResumeFail.onUnload()
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })

  // 批 318e：reportVersion 早退不把进度当作已落定，自动重拉一次后再应用续播点
  const staleResolvers = []
  api297.getProgress = () => new Promise((resolve) => { staleResolvers.push(resolve) })
  const pStaleGate = newReader()
  await pStaleGate.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const staleGateAudio = pStaleGate._audio
  pStaleGate.onTogglePlay()
  await tick(); await tick()
  pStaleGate._reportAppliedSeq += 1 // 模拟慢查询期间有上报成功
  staleResolvers[0]({
    coverage_percent: 30, finished: false, last_position: 30, resume_position: 30,
  })
  await new Promise((r) => setTimeout(r, 15)); await tick(); await tick()
  check('批318e Android 进度响应因上报版本前进被丢弃时不当作落定：自动重拉且未提前起播',
    staleResolvers.length === 2 && staleGateAudio.playCalls === 0 &&
      pStaleGate._progressSettled === false && pStaleGate._wantPlay === true,
    JSON.stringify({ reqs: staleResolvers.length, plays: staleGateAudio.playCalls,
      settled: pStaleGate._progressSettled, want: pStaleGate._wantPlay }))
  staleResolvers[1]({
    coverage_percent: 30, finished: false, last_position: 30, resume_position: 30,
  })
  await tick(); await tick(); await tick()
  check('批318e 重拉成功后写入 startTime 并起播',
    staleGateAudio.startTime === 30 && staleGateAudio.seekCalls.length === 0 &&
      staleGateAudio.playCalls === 1 && pStaleGate.data.lastPosition === 30,
    JSON.stringify({ st: staleGateAudio.startTime, seeks: staleGateAudio.seekCalls,
      plays: staleGateAudio.playCalls, lp: pStaleGate.data.lastPosition }))
  pStaleGate.onUnload()
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })

  // 批 318i：startTime 生效前 timeupdate 可能先报 0.x；宽限期内不 seek、保持会话起点
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const pLandGuard = newReader()
  await pLandGuard.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const landGuardAudio = pLandGuard._audio
  pLandGuard.onTogglePlay()
  await tick(); await tick()
  landGuardAudio.currentTime = 0.2
  landGuardAudio.emit('play')
  await tick(); await tick()
  const landSessionStart = pLandGuard._sessionStart
  landGuardAudio.seekCalls.length = 0
  landGuardAudio.currentTime = 0.2
  landGuardAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318i Android startTime 宽限期内 timeupdate 仍 0.2：不 seek、保持会话起点=62',
    landGuardAudio.seekCalls.length === 0 && pLandGuard._resumePendingConfirm === true &&
      pLandGuard._resumeViaStartTime === true && pLandGuard._sessionStart === 62 &&
      landSessionStart === 62,
    JSON.stringify({ seeks: landGuardAudio.seekCalls, pending: pLandGuard._resumePendingConfirm,
      via: pLandGuard._resumeViaStartTime, s: pLandGuard._sessionStart }))
  landGuardAudio.currentTime = 62
  landGuardAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318i Android timeupdate 到达 62：确认 startTime 落点并 applied',
    pLandGuard._resumeApplied === true && pLandGuard._resumeViaStartTime === false &&
      pLandGuard._resumePendingConfirm === false && pLandGuard._sessionStart === 62 &&
      pLandGuard.data.currentTime === 62,
    JSON.stringify({ applied: pLandGuard._resumeApplied, via: pLandGuard._resumeViaStartTime,
      pending: pLandGuard._resumePendingConfirm, s: pLandGuard._sessionStart,
      ui: pLandGuard.data.currentTime }))
  pLandGuard.onUnload()

  // 批 318i：startTime 宽限期后仍未落到续播点 → 仅 1 次兜底 seek；成功确认
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const pDropSeek = newReader()
  await pDropSeek.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const dropSeekAudio = pDropSeek._audio
  dropSeekAudio.dropSeek = false
  dropSeekAudio.seekCalls.length = 0
  pDropSeek.onTogglePlay()
  await tick(); await tick()
  dropSeekAudio.currentTime = 0.2
  dropSeekAudio.emit('play')
  await tick(); await tick()
  check('批318i onPlay 等 startTime：不立即 seek、会话起点=62',
    dropSeekAudio.seekCalls.length === 0 && pDropSeek._resumePendingConfirm === true &&
      pDropSeek._resumeViaStartTime === true && pDropSeek._sessionStart === 62,
    JSON.stringify({ seeks: dropSeekAudio.seekCalls, pending: pDropSeek._resumePendingConfirm,
      via: pDropSeek._resumeViaStartTime, s: pDropSeek._sessionStart }))
  pDropSeek._startTimeGraceUntil = Date.now() - 1
  dropSeekAudio.currentTime = 0.5
  dropSeekAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318i startTime 未生效：宽限期后仅发 1 次兜底 seek(62) 并确认落点',
    dropSeekAudio.seekCalls.length === 1 && dropSeekAudio.seekCalls[0] === 62 &&
      dropSeekAudio.currentTime === 62 && pDropSeek._resumeApplied === true &&
      pDropSeek._resumePendingConfirm === false && pDropSeek._resumeViaStartTime === false &&
      pDropSeek._sessionStart === 62 && pDropSeek.data.currentTime === 62,
    JSON.stringify({ seeks: dropSeekAudio.seekCalls, cur: dropSeekAudio.currentTime,
      applied: pDropSeek._resumeApplied, pending: pDropSeek._resumePendingConfirm,
      via: pDropSeek._resumeViaStartTime, ui: pDropSeek.data.currentTime,
      s: pDropSeek._sessionStart }))
  pDropSeek.onUnload()

  // 批 318j 专家复审：P1-A 早到 timeupdate 不得降级 startTime；P1-B 无 src 禁止 play
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 30, resume_position: 30,
  })
  const pEarlyGrace = newReader()
  await pEarlyGrace.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const earlyGraceAudio = pEarlyGrace._audio
  earlyGraceAudio.currentTime = 0.2
  earlyGraceAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318j P1-A onPlay 前早到 timeupdate(0.2)：宽限期内不兜底 seek、保持 startTime 路径',
    earlyGraceAudio.startTime === 30 && earlyGraceAudio.seekCalls.length === 0 &&
      pEarlyGrace._resumeViaStartTime === true && pEarlyGrace._resumeRecoverAttempts === 0 &&
      pEarlyGrace._resumeApplied === false && pEarlyGrace.data.currentTime === 30 &&
      (pEarlyGrace._startTimeGraceUntil || 0) > Date.now(),
    JSON.stringify({ st: earlyGraceAudio.startTime, seeks: earlyGraceAudio.seekCalls,
      via: pEarlyGrace._resumeViaStartTime, tries: pEarlyGrace._resumeRecoverAttempts,
      applied: pEarlyGrace._resumeApplied, ui: pEarlyGrace.data.currentTime,
      grace: pEarlyGrace._startTimeGraceUntil }))
  pEarlyGrace.onUnload()

  let resolvePB = null
  api297.getProgress = () => new Promise((resolve) => { resolvePB = resolve })
  api297.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  const pbBaselineCalls = []
  api297.reportProgress = async (childId, bookId, position, sessionStart) => {
    pbBaselineCalls.push({ position, sessionStart })
    return { coverage_percent: 0, finished: false }
  }
  const pPB = newReader()
  const pPBLoad = pPB.onLoad({ book_id: '31', child_id: '7' })
  pPB.onTogglePlay()
  await pPBLoad; await tick(); await tick(); await tick()
  const pbAudio = pPB._audio
  await new Promise((resolve) => setTimeout(resolve, 150)); await tick()
  check('批318j P1-B 进度挂起+pendingTap kick 到期：无 src 不 play/不发基线且保留 pendingUrl',
    !!pbAudio && pbAudio.src === '' && pbAudio.playCalls === 0 && pbBaselineCalls.length === 0 &&
      pPB._audioPendingUrl !== '' && pPB._progressDeferredPlay === true,
    JSON.stringify({ hasAudio: !!pbAudio, src: pbAudio && pbAudio.src,
      plays: pbAudio && pbAudio.playCalls, baselines: pbBaselineCalls.length,
      pendingUrl: pPB._audioPendingUrl, deferred: pPB._progressDeferredPlay }))
  pPB._progressDeferredPlay = false
  pPB.setData({ demoScopeBlocked: true })
  pPB._playWhenBaselineReady(pbAudio, 0)
  const pbGateBlocked = pbAudio.playCalls === 0 && pbBaselineCalls.length === 0 &&
    pPB._progressDeferredPlay === true
  pPB._progressDeferredPlay = false
  pPB._startAudioPlay(pbAudio)
  check('批318j P1-B 无 src 硬闸：demo 旁路与直调 play 都被拦住且重新挂起 deferred Play',
    pbGateBlocked && pbAudio.playCalls === 0 && pbBaselineCalls.length === 0 &&
      pPB._progressDeferredPlay === true,
    JSON.stringify({ gateBlocked: pbGateBlocked, plays: pbAudio.playCalls,
      baselines: pbBaselineCalls.length, deferred: pPB._progressDeferredPlay }))
  resolvePB({
    coverage_percent: 30, finished: false, last_position: 30, resume_position: 30,
  })
  await tick(); await tick(); await tick()
  check('批318j P1-B 进度到后才写 startTime=30 到 src 前、起播 1 次且基线起点=30',
    pbAudio.src !== '' && pbAudio.srcStartTime === 30 && pbAudio.startTime === 30 &&
      pbAudio.playSrc.indexOf('/audio') !== -1 && pbAudio.playCalls === 1 &&
      pbAudio.seekCalls.length === 0 && pPB._audioPendingUrl === '' &&
      pPB._progressDeferredPlay === false &&
      pbBaselineCalls.some((x) => x.position === 30 && x.sessionStart === 30),
    JSON.stringify({ src: pbAudio.src.slice(0, 40), srcSt: pbAudio.srcStartTime,
      st: pbAudio.startTime, playSrc: pbAudio.playSrc.slice(0, 40),
      plays: pbAudio.playCalls, seeks: pbAudio.seekCalls,
      pendingUrl: pPB._audioPendingUrl, baselines: pbBaselineCalls }))
  pPB.onUnload()

  // 批 318j 专家复审：P2-1 1500ms 兜底等待 + 耗尽后迟到落点的跨段修正
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const pWait = newReader()
  await pWait.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const waitAudio = pWait._audio
  pWait._resumePoint = 62; pWait._resumeTarget = 62; pWait._resumeApplied = false
  pWait._resumePendingConfirm = true; pWait._resumeRecoverAttempts = 2
  pWait._resumeViaStartTime = false; pWait._lastResumeRecoverAt = Date.now() - 1000
  pWait._sessionStart = 62; waitAudio.currentTime = 0.5
  waitAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318j P2-1 兜底 seek 后 1s 未回包：1500ms 等待窗口内不提前耗尽',
    waitAudio.seekCalls.length === 0 && pWait._resumePoint === 62 &&
      pWait._resumeApplied === false && pWait._resumePendingConfirm === true &&
      pWait._sessionStart === 62 && pWait._resumeGaveUpTarget == null,
    JSON.stringify({ seeks: waitAudio.seekCalls, point: pWait._resumePoint,
      applied: pWait._resumeApplied, pending: pWait._resumePendingConfirm,
      s: pWait._sessionStart, gaveUp: pWait._resumeGaveUpTarget }))
  pWait._lastResumeRecoverAt = Date.now() - 1600
  waitAudio.currentTime = 0.5
  waitAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318j P2-1 超过 1500ms 耗尽：记录 gaveUpTarget=62 且起点回落实际位置 0',
    waitAudio.seekCalls.length === 0 && pWait._resumePoint === 0 &&
      pWait._resumeApplied === true && pWait._resumePendingConfirm === false &&
      pWait._resumeGaveUpTarget === 62 && pWait._sessionStart === 0,
    JSON.stringify({ seeks: waitAudio.seekCalls, point: pWait._resumePoint,
      applied: pWait._resumeApplied, pending: pWait._resumePendingConfirm,
      gaveUp: pWait._resumeGaveUpTarget, s: pWait._sessionStart }))
  const waitEpoch = pWait._seekEpoch
  pWait._lastBeatAt = 0
  waitAudio.currentTime = 62
  waitAudio.emit('seeked')
  await tick(); await tick()
  check('批318j P2-1 耗尽后迟到的 seeked 落点 62：重设起点 62、epoch++、beat 刷新且清 gaveUp',
    pWait._sessionStart === 62 && pWait._seekEpoch === waitEpoch + 1 &&
      pWait._resumeGaveUpTarget === null && pWait._lastBeatAt > 0 &&
      pWait.data.currentTime === 62,
    JSON.stringify({ s: pWait._sessionStart, epoch: pWait._seekEpoch, before: waitEpoch,
      gaveUp: pWait._resumeGaveUpTarget, beat: pWait._lastBeatAt, ui: pWait.data.currentTime }))
  pWait.onUnload()

  // 批 318j 专家复审：P2-2 用户主动定位清 startTime，避免已播完重听/回拖后被拉回旧续播点
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const pResetEnded = newReader()
  await pResetEnded.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const resetEndedAudio = pResetEnded._audio
  resetEndedAudio.startTime = 62
  resetEndedAudio.seekCalls.length = 0
  resetEndedAudio.playCalls = 0
  pResetEnded._baselineSent = true
  pResetEnded.setData({ playState: 'ended' })
  pResetEnded._sessionStart = 60
  pResetEnded.onTogglePlay()
  await tick(); await tick()
  check('批318j P2-2 已播完点 ↻ 重听：startTime 重置 0、seek(0) 并起播',
    resetEndedAudio.startTime === 0 && resetEndedAudio.seekCalls.indexOf(0) !== -1 &&
      resetEndedAudio.currentTime === 0 && resetEndedAudio.playCalls === 1,
    JSON.stringify({ st: resetEndedAudio.startTime, seeks: resetEndedAudio.seekCalls,
      cur: resetEndedAudio.currentTime, plays: resetEndedAudio.playCalls }))
  pResetEnded.onUnload()

  const pResetDrag = newReader()
  await pResetDrag.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const resetDragAudio = pResetDrag._audio
  resetDragAudio.startTime = 62
  resetDragAudio.seekCalls.length = 0
  resetDragAudio.playCalls = 0
  pResetDrag.onSeekChange({ detail: { value: 10 } })
  pResetDrag._baselineSent = true
  pResetDrag.onTogglePlay()
  await tick(); await tick()
  check('批318j P2-2 起播前回拖到 10 再播：startTime 重置 0、seek(10) 后从 10 起播',
    resetDragAudio.startTime === 0 && resetDragAudio.seekCalls.indexOf(10) !== -1 &&
      resetDragAudio.currentTime === 10 && resetDragAudio.playCalls === 1 &&
      resetDragAudio.playSrc.indexOf('/audio') !== -1,
    JSON.stringify({ st: resetDragAudio.startTime, seeks: resetDragAudio.seekCalls,
      cur: resetDragAudio.currentTime, plays: resetDragAudio.playCalls }))
  pResetDrag.onUnload()

  // 批 318k：Android 续播确认后暂停再播，系统瞬时旧位置不得触发 recover 把进度条拉回旧续播点
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 30, resume_position: 30,
  })
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const pJumpBack = newReader()
  await pJumpBack.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const jumpAudio = pJumpBack._audio
  pJumpBack.onTogglePlay()
  await tick(); await tick()
  jumpAudio.currentTime = 30
  jumpAudio.emit('play')
  await tick()
  jumpAudio.currentTime = 30
  jumpAudio.emit('timeupdate')
  await tick(); await tick()
  pJumpBack.onTogglePlay()
  await tick()
  pJumpBack.onTogglePlay()
  await tick()
  jumpAudio.seekCalls.length = 0
  jumpAudio.currentTime = 5
  jumpAudio.emit('play')
  await tick(); await tick()
  check('批318k Android 续播确认后暂停再播遇瞬时旧位置：不再 recover seek 回旧续播点',
    jumpAudio.seekCalls.length === 0 && pJumpBack._resumeApplied === true &&
      pJumpBack._resumePendingConfirm === false && pJumpBack._resumeTarget === null &&
      pJumpBack.data.currentTime === 30 && jumpAudio.startTime === 0,
    JSON.stringify({ seeks: jumpAudio.seekCalls, applied: pJumpBack._resumeApplied,
      pending: pJumpBack._resumePendingConfirm, target: pJumpBack._resumeTarget,
      ui: pJumpBack.data.currentTime, st: jumpAudio.startTime }))
  pJumpBack.onUnload()
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 批 318h（真实日志）：起播前 seek 未落点回报 seeked(cur=0) 不得把 UI/会话起点改回 0
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const pBogusSeeked = newReader()
  await pBogusSeeked.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const bogusAudio = pBogusSeeked._audio
  bogusAudio.dropSeek = true
  bogusAudio.currentTime = 0
  bogusAudio.seekCalls.length = 0
  pBogusSeeked._resumeApplied = false
  pBogusSeeked._resumeTarget = 62
  pBogusSeeked._resumePoint = 62
  pBogusSeeked._resumeAttempts = 0
  pBogusSeeked._resumeRecoverAttempts = 0
  pBogusSeeked._resumePendingConfirm = false
  pBogusSeeked._sessionStart = null
  pBogusSeeked._seekEpoch = 0
  pBogusSeeked.setData({ currentTime: 62, displayTime: '1:02' })
  pBogusSeeked._applyResume()
  bogusAudio.currentTime = 0
  bogusAudio.emit('seeked')
  await tick()
  check('批318h Android 起播前 seeked(cur=0) 被忽略：不覆盖续播 UI/会话起点/seekEpoch',
    pBogusSeeked._sessionStart === null && pBogusSeeked._resumeApplied === false &&
      pBogusSeeked.data.currentTime === 62 && pBogusSeeked._seekEpoch === 0,
    JSON.stringify({ s: pBogusSeeked._sessionStart, applied: pBogusSeeked._resumeApplied,
      ui: pBogusSeeked.data.currentTime, epoch: pBogusSeeked._seekEpoch }))
  const baselineH = []
  api297.reportProgress = async (c, b, pos, start) => { baselineH.push({ pos, start }); return {} }
  pBogusSeeked.onTogglePlay()
  await tick(); await tick()
  check('批318h 被忽略 seeked 后起播基线起点仍按续播点 62（不是 0）',
    baselineH.some((x) => x.pos === 62 && x.start === 62),
    JSON.stringify(baselineH.slice(0, 4)))
  pBogusSeeked.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 批 318e：干扰态（用户定位/拖动/倍速落地/重建回位）下 timeupdate 守卫不得补 seek
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const pGuardExclude = newReader()
  await pGuardExclude.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const guardExcludeAudio = pGuardExclude._audio
  guardExcludeAudio.seekCalls.length = 0
  pGuardExclude._resumePoint = 62
  pGuardExclude._resumeApplied = false
  pGuardExclude._resumePendingConfirm = false
  pGuardExclude._resumeRecoverAttempts = 0
  const excludeCases = [
    ['userSeeked', () => { pGuardExclude._userSeeked = true }, () => { pGuardExclude._userSeeked = false }],
    ['dragging', () => { pGuardExclude._dragging = true }, () => { pGuardExclude._dragging = false }],
    ['rateLanding', () => { pGuardExclude._needsRateLanding = true }, () => { pGuardExclude._needsRateLanding = false }],
    ['rebuildTarget', () => { pGuardExclude._rebuildSeekTarget = 20 }, () => { pGuardExclude._rebuildSeekTarget = null }],
    ['userSeekTarget', () => { pGuardExclude._userSeekTarget = 20 }, () => { pGuardExclude._userSeekTarget = null }],
  ]
  const excludeHit = []
  for (const [name, setup, teardown] of excludeCases) {
    setup()
    guardExcludeAudio.currentTime = 0.2
    guardExcludeAudio.emit('timeupdate')
    if (guardExcludeAudio.seekCalls.indexOf(62) !== -1) excludeHit.push(name)
    guardExcludeAudio.seekCalls.length = 0
    teardown()
  }
  check('批318e 五类干扰态下 timeupdate 守卫一律不补 seek',
    excludeHit.length === 0,
    JSON.stringify({ hit: excludeHit }))
  pGuardExclude.onUnload()

  // 批 318e：续播补 seek 次数耗尽 → 放弃并按实际位置重设会话起点（不虚报/不死循环）
  api297.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 62, resume_position: 62,
  })
  const pExhaust = newReader()
  await pExhaust.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const exhaustAudio = pExhaust._audio
  pExhaust._resumePoint = 62
  pExhaust._resumeApplied = false
  pExhaust._resumeRecoverAttempts = 2
  pExhaust._resumePendingConfirm = true
  pExhaust._resumeViaStartTime = false
  pExhaust._lastResumeRecoverAt = 0
  pExhaust._sessionStart = 62
  exhaustAudio.currentTime = 0
  exhaustAudio.seekCalls.length = 0
  exhaustAudio.emit('timeupdate')
  await tick(); await tick()
  check('批318e Android 续播恢复次数耗尽后放弃并回到实际位置重设会话起点',
    exhaustAudio.seekCalls.length === 0 && pExhaust._resumePoint === 0 &&
      pExhaust._resumeApplied === true && pExhaust._resumePendingConfirm === false &&
      pExhaust._sessionStart === 0,
    JSON.stringify({ seeks: exhaustAudio.seekCalls.length, point: pExhaust._resumePoint,
      applied: pExhaust._resumeApplied, pending: pExhaust._resumePendingConfirm,
      s: pExhaust._sessionStart }))
  pExhaust.onUnload()

  // 批 318e：paused 属性不可用（undefined）时不得因此跳过首击重试（否则 3 次点击问题回归）
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  const pPausedUndef = newReader()
  await pPausedUndef.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const pausedUndefAudio = pPausedUndef._audio
  pausedUndefAudio.paused = undefined
  pPausedUndef._wantPlay = true
  pPausedUndef.data.playing = false
  pPausedUndef._resumePoint = 62
  pPausedUndef._resumeApplied = false
  pPausedUndef._resumePendingConfirm = true
  pPausedUndef._schedulePlayRetry(pausedUndefAudio, 10)
  await new Promise((r) => setTimeout(r, 40)); await tick()
  check('批318e Android paused 不可用时重试 play 不被误跳过（首击可播不回归）',
    pausedUndefAudio.playCalls === 1,
    JSON.stringify({ plays: pausedUndefAudio.playCalls, paused: pausedUndefAudio.paused }))
  pPausedUndef.onUnload()
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })

  // 批 318f：体验版 Android 显示「复制播放日志」入口并可一键复制 reader-diag；iOS 不显示不触碰
  const prevAccountInfo = global.wx.getAccountInfoSync
  const prevSetClipboard = global.wx.setClipboardData
  global.wx.getAccountInfoSync = () => ({ miniProgram: { envVersion: 'trial' } })
  const copiedDiag = []
  global.wx.setClipboardData = (o) => { copiedDiag.push(o.data); if (o.success) o.success() }
  const pDiag = newReader()
  await pDiag.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  pDiag.onTogglePlay()
  await tick()
  pDiag.onCopyDiagLogs()
  check('批318f Android 体验版显示复制日志入口、打开日志面板且剪贴板含关键事件',
    pDiag.data.showDiag === true && copiedDiag.length === 1 &&
      pDiag.data.showDiagPanel === true &&
      pDiag.data.diagText.indexOf('page-load') !== -1 && pDiag.data.diagText.indexOf('tap') !== -1 &&
      pDiag.data.diagText.indexOf('progress-start') !== -1 &&
      copiedDiag[0].indexOf('page-load') !== -1 && copiedDiag[0].indexOf('tap') !== -1 &&
      copiedDiag[0].indexOf('progress-start') !== -1,
    JSON.stringify({ show: pDiag.data.showDiag, panel: pDiag.data.showDiagPanel,
      n: copiedDiag.length, len: copiedDiag[0] && copiedDiag[0].length }))
  pDiag.onCloseDiagPanel()
  check('批318f 关闭日志面板', pDiag.data.showDiagPanel === false,
    String(pDiag.data.showDiagPanel))
  pDiag.onUnload()
  const pDiagIos = newIosReader()
  await pDiagIos.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  pDiagIos.onCopyDiagLogs()
  check('批318f iOS 体验版不显示复制日志入口、不打开面板且不触碰剪贴板',
    pDiagIos.data.showDiag === false && pDiagIos.data.showDiagPanel === false &&
      copiedDiag.length === 1,
    JSON.stringify({ show: pDiagIos.data.showDiag, panel: pDiagIos.data.showDiagPanel,
      copies: copiedDiag.length }))
  pDiagIos.onUnload()
  if (prevAccountInfo === undefined) delete global.wx.getAccountInfoSync
  else global.wx.getAccountInfoSync = prevAccountInfo
  if (prevSetClipboard === undefined) delete global.wx.setClipboardData
  else global.wx.setClipboardData = prevSetClipboard

  // 批 318i：诊断增强（buffered/rate/device/Range/受控实验）Android-only；iOS 零执行
  const pDiag2 = newReader()
  await pDiag2.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const diag2Audio = pDiag2._audio
  diag2Audio.buffered = 12.345; diag2Audio.playbackRate = 1.5
  const stD = pDiag2._diagState(diag2Audio)
  check('批318i 诊断快照包含 buffered/rate 且 Android 注册 onProgress 一次',
    stD.buffered === 12.35 && stD.rate === 1.5 && diag2Audio.progressRegs === 1,
    JSON.stringify({ buffered: stD.buffered, rate: stD.rate, prog: diag2Audio.progressRegs }))
  pDiag2._resumeApplied = false; pDiag2._resumePoint = 62; pDiag2._resumeTarget = 62
  pDiag2._resumePendingConfirm = false
  pDiag2._markSeek(62)
  diag2Audio.currentTime = 0
  diag2Audio.emit('seeked')
  const prevReq318i = global.wx.request
  const rangeCalls = []
  global.wx.request = (opts) => {
    rangeCalls.push({ url: opts.url, range: opts.header && opts.header.Range })
    opts.success({
      statusCode: 206, data: { byteLength: 1024 },
      header: {
        'Content-Range': 'bytes 0-1023/654321', 'Accept-Ranges': 'bytes',
        'Content-Type': 'audio/mpeg',
      },
    })
  }
  pDiag2._diagRangeProbed = false
  const rangeCallsBeforeCopy = rangeCalls.length
  pDiag2.onCopyDiagLogs()
  await new Promise((r) => setTimeout(r, 1000))
  const rangeCallsAfterCopy = rangeCalls.length
  const expAudioBefore = lastAudio
  const expCtxT = pDiag2._expCreate('T', 'https://api.test/api/miniapp/books/31/audio?x=1')
  expCtxT.a.buffered = 5
  expCtxT.a.emit('canplay')
  const expSameMain = expCtxT.a === pDiag2._audio
  pDiag2._expStop(expCtxT)
  pDiag2.onCopyDiagLogs()
  check('批318i seeked 日志带 sinceSeekMs/seekTarget 且假 seeked 仍被忽略',
    pDiag2.data.diagText.indexOf('"sinceSeekMs"') !== -1 &&
      pDiag2.data.diagText.indexOf('"seekTarget":62') !== -1 &&
      pDiag2._sessionStart === null,
    JSON.stringify({ s: pDiag2._sessionStart }))
  check('批318i onLoad 记录 device/net-type 环境日志',
    pDiag2.data.diagText.indexOf(' device ') !== -1 &&
      pDiag2.data.diagText.indexOf(' net-type ') !== -1,
    pDiag2.data.diagText.slice(0, 200))
  check('批318i 点击复制才触发 Range 探测（不占用起播窗口）、记录 206/头且不打印 URL/ticket',
    rangeCallsBeforeCopy === 0 && rangeCallsAfterCopy === 2 &&
      rangeCalls[0].range === 'bytes=0-1023' &&
      rangeCalls[1].range === 'bytes=430000-431023' &&
      pDiag2.data.diagText.indexOf('range-probe') !== -1 &&
      pDiag2.data.diagText.indexOf('accept-ranges') !== -1 &&
      pDiag2.data.diagText.indexOf('api.test') === -1 &&
      pDiag2.data.diagText.indexOf('ticket=x') === -1,
    JSON.stringify({ before: rangeCallsBeforeCopy, after: rangeCallsAfterCopy, r0: rangeCalls[0] }))
  check('批318i 受控实验用独立静音 context 且日志带 buffered',
    !expSameMain && expCtxT.a.volume === 0 && expAudioBefore === pDiag2._audio &&
      pDiag2.data.diagText.indexOf('exp-canplay') !== -1 &&
      pDiag2.data.diagText.indexOf('"buffered":5') !== -1,
    JSON.stringify({ same: expSameMain, vol: expCtxT.a.volume }))
  global.wx.request = prevReq318i
  pDiag2.data.playing = true
  const expPlayingBefore = lastAudio
  await pDiag2.onRunResumeExperiment()
  pDiag2.data.playing = false
  pDiag2._resumePoint = 0; pDiag2.data.lastPosition = 0
  await pDiag2.onRunResumeExperiment()
  check('批318i 续播实验：播放中/无续播点不创建 context', lastAudio === expPlayingBefore)
  await pDiagIos.onRunResumeExperiment()
  check('批318i iOS 不执行续播实验', lastAudio === expPlayingBefore && !pDiagIos._expRunning)
  const pIosProg = newIosReader()
  await pIosProg.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const iosProgAudio = lastAudio
  check('批318i iOS 不注册 onProgress（零触达）',
    iosProgAudio.progressRegs === 0, String(iosProgAudio.progressRegs))
  pIosProg.onUnload()
  pDiag2.onUnload()

  // P1-3：并发 sync 请求计数——第一笔 settle 不得提前放行普通心跳
  const pInf = newReader()
  await pInf.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  pInf._baselineSent = true
  const infAudio = pInf._audio
  pInf._sessionStart = 0
  infAudio.currentTime = 10
  const infCalls = []
  const infDeferred = []
  api297.reportProgress = (childId, bookId, position, sessionStart) => {
    infCalls.push({ position, sessionStart })
    return new Promise((resolve, reject) => infDeferred.push({ resolve, reject }))
  }
  const infA = pInf._reportNow(true)
  infAudio.currentTime = 20
  const infB = pInf._reportNow(true)
  await tick()
  infDeferred[0].resolve({ coverage_percent: 10, finished: false })
  await infA; await tick()
  infAudio.currentTime = 30
  const infC = await pInf._reportNow(false)
  check('批298 P1-3 并发在途时第一笔结算后普通心跳仍被拒（计数仍为1）',
    infC === null && infCalls.length === 2 && pInf._reportInFlight === 1 && pInf._reporting === true,
    JSON.stringify({ calls: infCalls, inFlight: pInf._reportInFlight, reporting: pInf._reporting }))
  infDeferred[1].resolve({ coverage_percent: 20, finished: false })
  await infB; await tick()
  check('批298 P1-3 全部在途结算后计数归零、可再发普通心跳',
    pInf._reportInFlight === 0 && pInf._reporting === false,
    JSON.stringify({ inFlight: pInf._reportInFlight, reporting: pInf._reporting }))
  pInf.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // P2-5：onError 已捕获播放意图，onRetry 不得用清零后的状态覆盖
  const pRetry = newReader()
  await pRetry.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const retryAudio = pRetry._audio
  retryAudio.currentTime = 20
  pRetry._rawCurrent = 20
  pRetry._sessionStart = 10
  pRetry._wantPlay = true
  pRetry.setData({ playing: true, playState: 'playing' })
  pRetry._audioAutoRetries = 9
  pRetry._ticketRetrying = true
  retryAudio.emit('error')
  const capturedRetryPlay = pRetry._retryResumePlay
  const capturedRetryPos = pRetry._retryResumePos
  let retryDetailOpts = null
  pRetry.loadDetailAndInit = async (opts) => { retryDetailOpts = opts }
  pRetry.onRetry()
  await tick()
  check('批298 P2-5 播放中出错→点重试保留原位置与自动续播意图',
    capturedRetryPlay === true && capturedRetryPos === 20 &&
      pRetry._retryResumePlay === true && pRetry._retryResumePos === 20 &&
      !!retryDetailOpts && retryDetailOpts.retry === true,
    JSON.stringify({ capturedPlay: capturedRetryPlay, capturedPos: capturedRetryPos,
      afterPlay: pRetry._retryResumePlay, afterPos: pRetry._retryResumePos }))
  pRetry.onUnload()

  const pRetryPaused = newReader()
  await pRetryPaused.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const retryPausedAudio = pRetryPaused._audio
  retryPausedAudio.currentTime = 15
  pRetryPaused._rawCurrent = 15
  pRetryPaused._wantPlay = false
  pRetryPaused.setData({ playing: false, playState: 'paused' })
  pRetryPaused._audioAutoRetries = 9
  pRetryPaused._ticketRetrying = true
  retryPausedAudio.emit('error')
  pRetryPaused.loadDetailAndInit = async () => {}
  pRetryPaused.onRetry()
  await tick()
  check('批298 P2-5 暂停中出错→点重试只定位不自动播',
    pRetryPaused._retryResumePos === 15 && pRetryPaused._retryResumePlay === false,
    JSON.stringify({ pos: pRetryPaused._retryResumePos, play: pRetryPaused._retryResumePlay }))
  pRetryPaused.onUnload()

  // P2-6：取票期间连续切倍速按最新目标重建
  await mediaTicket.ensure(true)
  const pSpeed = newIosReader()
  await pSpeed.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const speedOld = pSpeed._audio
  const origSpeedGet = mediaTicket.get
  const origSpeedEnsure = mediaTicket.ensure
  let speedTicket = ''
  let speedEnsureCalls = 0
  let resolveSpeedTicket = null
  mediaTicket.get = () => speedTicket
  mediaTicket.ensure = () => {
    speedEnsureCalls += 1
    return new Promise((resolve) => {
      resolveSpeedTicket = () => { speedTicket = 'T-SPEED'; resolve('T-SPEED') }
    })
  }
  speedOld.currentTime = 30
  pSpeed._sessionStart = 0
  pSpeed.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  pSpeed.onSpeedTap({ currentTarget: { dataset: { rate: 2 } } })
  check('批298 P2-6 取票期间连续切1.5→2.0：只发一次取票并保存最新意图',
    speedEnsureCalls === 1 && pSpeed.data.speed === 2 && pSpeed._pendingTicketRebuildRate === 2 &&
      pSpeed._audio === speedOld,
    JSON.stringify({ ensureCalls: speedEnsureCalls, speed: pSpeed.data.speed,
      pendingRate: pSpeed._pendingTicketRebuildRate }))
  resolveSpeedTicket()
  await tick(); await tick(); await tick()
  check('批298 P2-6 取票返回后按最新2.0x重建（不是第一次1.5x）',
    speedEnsureCalls === 1 && speedOld.destroyed === true && !!pSpeed._audio &&
      pSpeed._audio !== speedOld && pSpeed._audio.playbackRate === 2 &&
      pSpeed._desiredSpeed === 2 && pSpeed.data.speed === 2,
    JSON.stringify({ ensureCalls: speedEnsureCalls, changed: pSpeed._audio !== speedOld,
      rate: pSpeed._audio && pSpeed._audio.playbackRate,
      desired: pSpeed._desiredSpeed, speed: pSpeed.data.speed }))
  pSpeed.onUnload()
  mediaTicket.get = origSpeedGet
  mediaTicket.ensure = origSpeedEnsure

  // P2-7：慢 getProgress 返回不得覆盖较新上报进度
  let resolveStaleProgress = null
  api297.getProgress = () => new Promise((resolve) => { resolveStaleProgress = resolve })
  api297.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  api297.reportProgress = async () => ({ coverage_percent: 40, finished: false })
  const pStale = newReader()
  await pStale.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const staleAudio = pStale._audio
  pStale._baselineSent = true
  pStale._sessionStart = 0
  staleAudio.currentTime = 20
  await pStale._reportNow(true)
  check('批298 P2-7 上报成功先更新覆盖率为40',
    pStale.data.coveragePercent === 40,
    JSON.stringify({ cov: pStale.data.coveragePercent }))
  check('批298 P2-7 慢进度查询仍在途（可构造旧响应）', !!resolveStaleProgress,
    String(!!resolveStaleProgress))
  resolveStaleProgress({
    coverage_percent: 10, coverage_seconds: 10, finished: false,
    last_position: 10, resume_position: 10,
  })
  await tick(); await tick()
  check('批298 P2-7 旧查询返回不覆盖较新上报（覆盖率保持40、续播点不回退10）',
    pStale.data.coveragePercent === 40 && pStale.data.lastPosition !== 10,
    JSON.stringify({ cov: pStale.data.coveragePercent, lp: pStale.data.lastPosition }))
  pStale.onUnload()
  api297.getProgress = async () => ({
    coverage_percent: 0, finished: false, last_position: 0,
  })
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // ⑥ A-P2-04：audio-gate 行为 + 首页/书架/阅读记录三入口接入
  const audioGate = require(path.join(__dirname, '..', 'miniapp', 'utils', 'audio-gate.js'))
  const makeGateUi = (confirm = true) => {
    const ui = { toasts: [], modals: [], navs: [] }
    ui.showToast = (o) => ui.toasts.push(o)
    ui.showModal = (o) => {
      ui.modals.push(o)
      if (o.success) o.success({ confirm })
    }
    ui.navigateTo = (o) => ui.navs.push(o.url)
    return ui
  }
  let gateUi = makeGateUi()
  let gateOk = await audioGate.ensureAudioAllowed(7, 31, {
    api: { audioPermission: async () => ({ allowed: false, reason: 'unpaid' }) }, ui: gateUi,
  })
  check('批297 A-P2-04 audio-gate：unpaid 不进入并引导会员服务页',
    gateOk === false && gateUi.modals.length === 1 &&
      gateUi.navs.some((u) => u.indexOf('/pages/member-pkg/purchase/purchase?child_id=7') !== -1),
    JSON.stringify(gateUi))
  gateUi = makeGateUi()
  gateOk = await audioGate.ensureAudioAllowed(7, 31, {
    api: { audioPermission: async () => ({ allowed: false, reason: 'off_shelf' }) }, ui: gateUi,
  })
  check('批297 A-P2-04 audio-gate：off_shelf 提示且不引导购买',
    gateOk === false && gateUi.modals[0].content.indexOf('下架') !== -1 && gateUi.navs.length === 0,
    JSON.stringify(gateUi))
  gateUi = makeGateUi(false)
  gateOk = await audioGate.ensureAudioAllowed(7, 31, {
    api: { audioPermission: async () => ({ allowed: false, reason: 'unpaid' }) }, ui: gateUi,
  })
  check('批298 audio-gate：confirm:false（关闭/取消回调）不得跳购买页',
    gateOk === false && gateUi.modals.length === 1 && gateUi.navs.length === 0,
    JSON.stringify(gateUi))
  for (const [reason, titlePart] of [['withdrawn', '已退'], ['expired', '到期']]) {
    gateUi = makeGateUi(true)
    gateOk = await audioGate.ensureAudioAllowed(7, 31, {
      api: { audioPermission: async () => ({ allowed: false, reason }) }, ui: gateUi,
    })
    check(`批298 audio-gate：${reason} 确认后按钮「去了解」跳会员服务页`,
      gateOk === false && gateUi.modals.length === 1 &&
        gateUi.modals[0].confirmText === '去了解' &&
        gateUi.modals[0].content.indexOf(titlePart) !== -1 &&
        gateUi.navs.length === 1 &&
        gateUi.navs[0].indexOf('/pages/member-pkg/purchase/purchase?child_id=7') !== -1,
      JSON.stringify(gateUi))
  }
  gateUi = makeGateUi()
  gateOk = await audioGate.ensureAudioAllowed(7, 31, {
    api: { audioPermission: async () => { const e = new Error('无权限'); e.statusCode = 403; throw e } },
    ui: gateUi,
  })
  check('批297 A-P2-04 audio-gate：403 明确拒绝不进入',
    gateOk === false && gateUi.modals.length === 0 && gateUi.navs.length === 0,
    JSON.stringify(gateUi))
  gateUi = makeGateUi()
  gateOk = await audioGate.ensureAudioAllowed(7, 31, {
    api: { audioPermission: async () => { const e = new Error('登录已过期'); e.statusCode = 401; throw e } },
    ui: gateUi,
  })
  check('批298 P2-4 audio-gate：401 明确拒绝不进入',
    gateOk === false && gateUi.modals.length === 0 && gateUi.navs.length === 0,
    JSON.stringify(gateUi))
  gateUi = makeGateUi()
  gateOk = await audioGate.ensureAudioAllowed(7, 31, {
    api: { audioPermission: async () => { throw new Error('网络异常') } }, ui: gateUi,
  })
  check('批297 A-P2-04 audio-gate：网络失败放行由音频流兜底',
    gateOk === true && gateUi.navs.length === 0, JSON.stringify(gateUi))
  gateUi = makeGateUi()
  let permCalled297 = 0
  gateOk = await audioGate.ensureAudioAllowed(null, 31, {
    api: { audioPermission: async () => { permCalled297 += 1; return { allowed: true } } }, ui: gateUi,
  })
  check('批297 A-P2-04 audio-gate：无孩子提示且不发预检',
    gateOk === false && permCalled297 === 0 && gateUi.toasts.length === 1,
    JSON.stringify(gateUi))

  const prevNavigateTo297 = global.wx.navigateTo
  const prevShowModal297 = global.wx.showModal
  const prevGetCurrentChild297 = sessionMod.getCurrentChild
  const nav297 = []
  const modal297 = []
  global.wx.navigateTo = (o) => nav297.push(o.url)
  global.wx.showModal = (o) => {
    modal297.push(o)
    if (o.success) o.success({ confirm: false })
  }
  sessionMod.getCurrentChild = () => ({ id: 7, name: '孩' })
  api297.audioPermission = async () => ({ allowed: false, reason: 'unpaid' })
  const idxGate = captureFresh('pages/index/index.js')
  idxGate.setData({ continueBook: { book_id: 31 }, currentChild: { id: 7 } })
  await idxGate.goContinue()
  check('批297 A-P2-04 首页「继续听」无权限不进入 reader',
    modal297.length === 1 && nav297.length === 0,
    JSON.stringify({ navs: nav297, m: modal297.length }))
  const shelfGate = captureFresh('pages/shelf/shelf.js')
  await shelfGate.goListen({ currentTarget: { dataset: { book: { book_id: 31 } } } })
  check('批297 A-P2-04 书架「去听」无权限不进入 reader',
    modal297.length === 2 && nav297.length === 0,
    JSON.stringify({ navs: nav297, m: modal297.length }))
  const recGate = captureFresh('pages/member-pkg/reading-record/reading-record.js')
  recGate._childId = 7
  recGate.setData({ rows: [{ book_id: 31, has_audio: true, book_status: 1 }] })
  await recGate.onTapRecord({ currentTarget: { dataset: { idx: 0 } } })
  check('批297 A-P2-04 阅读记录入口无权限不进入 reader',
    modal297.length === 3 && nav297.length === 0,
    JSON.stringify({ navs: nav297, m: modal297.length }))
  api297.audioPermission = async () => ({ allowed: true })
  modal297.length = 0
  await idxGate.goContinue()
  const shelfGate2 = captureFresh('pages/shelf/shelf.js')
  await shelfGate2.goListen({ currentTarget: { dataset: { book: { book_id: 31 } } } })
  const recGate2 = captureFresh('pages/member-pkg/reading-record/reading-record.js')
  recGate2._childId = 7
  recGate2.setData({ rows: [{ book_id: 31, has_audio: true, book_status: 1 }] })
  await recGate2.onTapRecord({ currentTarget: { dataset: { idx: 0 } } })
  check('批297 A-P2-04 三入口有权限时均进入 reader',
    modal297.length === 0 && nav297.filter((u) => u.indexOf('/reader/reader') !== -1).length === 3,
    JSON.stringify(nav297))
  global.wx.navigateTo = prevNavigateTo297
  global.wx.showModal = prevShowModal297
  sessionMod.getCurrentChild = prevGetCurrentChild297

  // ===== 批 299（2026-12-21）：批 298 复查边界收口（3 P1 + 1 P2） =====
  // P1-1 演示只读态：允许播放、不发基线/心跳，不落入"进度初始化失败"错误态
  let demo299ReportCalls = 0
  api297.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  api297.reportProgress = async () => {
    demo299ReportCalls += 1
    return { coverage_percent: 0, finished: false }
  }
  store.demo_mode = true
  // A1：demoScopeBlocked 尚未返回（getProgress 挂起）时也必须按本地 demo_mode 豁免基线
  api297.getProgress = () => new Promise(() => {})
  const pDemo299a = newReader()
  await pDemo299a.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const demoAudio299a = lastAudio
  pDemo299a.onTogglePlay()
  demoAudio299a.emit('play')
  await tick(); await tick()
  check('批299 P1-1 演示态（demo_mode，进度未返回）可正常起播且不发基线/上报',
    demoAudio299a.playCalls === 1 && demo299ReportCalls === 0 &&
      pDemo299a.data.playState === 'playing' && pDemo299a.data.canRetry === false,
    JSON.stringify({ plays: demoAudio299a.playCalls, calls: demo299ReportCalls,
      st: pDemo299a.data.playState, retry: pDemo299a.data.canRetry }))
  pDemo299a.onUnload()
  // A2：getProgress 403 demo_scope 置位后同样可播放（S600/S712/S717）
  const demoScopeErr299 = new Error('演示模式不展示订单、资金、报告等个人数据')
  demoScopeErr299.errorCode = 'demo_scope'
  demoScopeErr299.demoScope = true
  api297.getProgress = async () => { throw demoScopeErr299 }
  const pDemo299b = newReader()
  await pDemo299b.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const demoAudio299b = lastAudio
  pDemo299b.onTogglePlay()
  demoAudio299b.emit('play')
  await tick(); await tick()
  check('批299 P1-1 演示态（demoScopeBlocked）点播放不报「进度初始化失败」、正常起播',
    pDemo299b.data.demoScopeBlocked === true && demoAudio299b.playCalls === 1 &&
      demo299ReportCalls === 0 && pDemo299b.data.playState === 'playing' &&
      String(pDemo299b.data.anomalyMsg || '').indexOf('进度初始化失败') === -1,
    JSON.stringify({ blocked: pDemo299b.data.demoScopeBlocked, plays: demoAudio299b.playCalls,
      calls: demo299ReportCalls, st: pDemo299b.data.playState, msg: pDemo299b.data.anomalyMsg }))
  pDemo299b.onUnload()
  delete store.demo_mode
  api297.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // P1-2：onRetry 重建音频不得清空 429 待补报队列
  const pKeep299 = newReader()
  await pKeep299.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  pKeep299._baselineSent = true
  const keepAudio299 = pKeep299._audio
  keepAudio299.currentTime = 30
  pKeep299._sessionStart = 0
  pKeep299._reportRetryDelay = () => 15
  api297.reportProgress = async () => {
    const e = new Error('请求过于频繁'); e.statusCode = 429; e.retryAfter = 0; throw e
  }
  await pKeep299._reportNow(true)
  const keepQueueBefore = pKeep299._reportRetryQueue.length
  pKeep299.loadDetailAndInit = async () => {}
  pKeep299.onRetry()
  await tick()
  check('批299 P1-2 onRetry 后 429 待补报队列与定时器仍保留',
    keepQueueBefore === 1 && pKeep299._reportRetryQueue.length === 1 &&
      pKeep299._reportRetryQueue[0].position === 30 &&
      pKeep299._reportRetryBeat && pKeep299._reportRetryBeat.position === 30 &&
      !!pKeep299._reportRetryTimer,
    JSON.stringify({ before: keepQueueBefore, after: pKeep299._reportRetryQueue,
      timer: !!pKeep299._reportRetryTimer }))
  pKeep299.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 组合：基线失败入队 → 用户点音频重试 → 待补报队列与定时器仍在
  const pBaseKeep299 = newReader()
  await pBaseKeep299.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const baseKeepAudio299 = pBaseKeep299._audio
  baseKeepAudio299.currentTime = 30
  pBaseKeep299._sessionStart = 0
  pBaseKeep299._baselineRequested = true
  pBaseKeep299._baselineSent = false
  let baseKeepReportCalls299 = 0
  api297.reportProgress = async () => {
    baseKeepReportCalls299 += 1
    throw new Error('network down')
  }
  const baseKeepRes = await pBaseKeep299._reportNow(true)
  const baseKeepQueued = pBaseKeep299._reportRetryQueue.length
  pBaseKeep299.loadDetailAndInit = async () => {}
  pBaseKeep299.onRetry()
  await tick()
  check('批299 组合：基线失败入队→点音频重试→失败笔队列与定时器仍在',
    baseKeepRes === null && baseKeepReportCalls299 === 1 &&
      baseKeepQueued === 1 && pBaseKeep299._reportRetryQueue.length === 1 &&
      pBaseKeep299._reportRetryQueue[0].position === 30 &&
      pBaseKeep299._reportRetryBeat && pBaseKeep299._reportRetryBeat.position === 30 &&
      !!pBaseKeep299._reportRetryTimer,
    JSON.stringify({ res: baseKeepRes, calls: baseKeepReportCalls299,
      before: baseKeepQueued, after: pBaseKeep299._reportRetryQueue,
      timer: !!pBaseKeep299._reportRetryTimer }))
  pBaseKeep299.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // P1-3：重放遇普通超时/5xx/无音频都保留当前笔与剩余笔，并按退避重排定时器
  const pFlush299 = newReader()
  await pFlush299.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  pFlush299._baselineSent = true
  pFlush299._sessionStart = 0
  const flushCalls299 = []
  api297.reportProgress = async (c, b, position, sessionStart) => {
    flushCalls299.push({ position, sessionStart })
    const e = new Error('request:fail timeout'); e.statusCode = 0
    throw e
  }
  const beatA299 = { sessionStart: 0, position: 30, epoch: pFlush299._seekEpoch }
  const beatB299 = { sessionStart: 10, position: 20, epoch: pFlush299._seekEpoch }
  pFlush299._reportRetryQueue = [beatA299, beatB299]
  await pFlush299._flushReportRetryQueue()
  await tick()
  check('批299 P1-3 429→timeout 保留当前失败笔+剩余笔（不丢笔）并重排退避定时器',
    flushCalls299.length === 1 && pFlush299._reportRetryQueue.length === 2 &&
      pFlush299._reportRetryQueue[0].position === 30 &&
      pFlush299._reportRetryQueue[1].position === 20 &&
      pFlush299._reportRetryBeat && pFlush299._reportRetryBeat.position === 30 &&
      !!pFlush299._reportRetryTimer,
    JSON.stringify({ calls: flushCalls299, queue: pFlush299._reportRetryQueue,
      timer: !!pFlush299._reportRetryTimer }))
  // 后续恢复：同一笔只成功补报一次，两笔顺序送达，队列/定时器清空
  const flushOkCalls299 = []
  api297.reportProgress = async (c, b, position, sessionStart) => {
    flushOkCalls299.push({ position, sessionStart })
    return { coverage_percent: position, finished: false }
  }
  await pFlush299._flushReportRetryQueue()
  await tick()
  check('批299 P1-3 超时后恢复：两笔各只补报一次、按原顺序、队列清空且不重复',
    flushOkCalls299.length === 2 &&
      flushOkCalls299[0].position === 30 && flushOkCalls299[0].sessionStart === 0 &&
      flushOkCalls299[1].position === 20 && flushOkCalls299[1].sessionStart === 10 &&
      pFlush299._reportRetryQueue.length === 0 && pFlush299._reportRetryTimer === null &&
      pFlush299._reportRetryFlushAttempts === 0,
    JSON.stringify({ calls: flushOkCalls299, queue: pFlush299._reportRetryQueue,
      timer: !!pFlush299._reportRetryTimer, attempts: pFlush299._reportRetryFlushAttempts }))
  pFlush299.onUnload()
  api297.reportProgress = async () => ({ coverage_percent: 0, finished: false })

  // 重建间隙无音频：重放失败也不得丢笔
  const pNoAudio299 = newReader()
  await pNoAudio299.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  pNoAudio299._baselineSent = true
  const noAudioSaved299 = pNoAudio299._audio
  pNoAudio299._audio = null
  pNoAudio299._reportRetryQueue = [{ sessionStart: 0, position: 30, epoch: pNoAudio299._seekEpoch }]
  await pNoAudio299._flushReportRetryQueue()
  await tick()
  check('批299 P1-3 音频重建间隙（_audio=null）重放不丢笔并保留定时器',
    pNoAudio299._reportRetryQueue.length === 1 &&
      pNoAudio299._reportRetryQueue[0].position === 30 &&
      !!pNoAudio299._reportRetryTimer,
    JSON.stringify({ queue: pNoAudio299._reportRetryQueue, timer: !!pNoAudio299._reportRetryTimer }))
  pNoAudio299._audio = noAudioSaved299
  pNoAudio299.onUnload()

  // P2-4：取票失败回滚倍速 UI 到实际值并提示，不留 pending
  await mediaTicket.ensure(true)
  const pTicketFail299 = newIosReader()
  await pTicketFail299.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const tfOldAudio299 = pTicketFail299._audio
  tfOldAudio299.currentTime = 30
  const origTfGet299 = mediaTicket.get
  const origTfEnsure299 = mediaTicket.ensure
  const origToast299 = global.wx.showToast
  const toasts299 = []
  global.wx.showToast = (o) => toasts299.push(o)
  mediaTicket.get = () => ''
  mediaTicket.ensure = () => Promise.resolve('')
  pTicketFail299.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  await tick(); await tick(); await tick()
  check('批299 P2-4 取票返回空票：倍速 UI 回滚到实际 1.0x 并提示、音频不变、无 pending',
    pTicketFail299.data.speed === 1 && pTicketFail299._desiredSpeed === 1 &&
      pTicketFail299._audio === tfOldAudio299 && tfOldAudio299.playbackRate === 1 &&
      pTicketFail299._pendingTicketRebuildRate === null &&
      pTicketFail299._ticketEnsurePending === false &&
      toasts299.some((o) => String(o.title || '').indexOf('倍速切换失败') !== -1),
    JSON.stringify({ speed: pTicketFail299.data.speed, desired: pTicketFail299._desiredSpeed,
      sameAudio: pTicketFail299._audio === tfOldAudio299,
      rate: tfOldAudio299 && tfOldAudio299.playbackRate,
      pending: pTicketFail299._pendingTicketRebuildRate, toasts: toasts299 }))
  // 连续切 1.5→2.0 后取票失败仍回滚到实际 1.0x（不按第一次/最后一次重建）
  let resolveTf299 = null
  mediaTicket.ensure = () => new Promise((resolve) => { resolveTf299 = resolve })
  pTicketFail299.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  pTicketFail299.onSpeedTap({ currentTarget: { dataset: { rate: 2 } } })
  check('批299 P2-4 取票期间连切 1.5→2.0 等待取票（未重建）',
    pTicketFail299.data.speed === 2 && pTicketFail299._pendingTicketRebuildRate === 2 &&
      pTicketFail299._audio === tfOldAudio299,
    JSON.stringify({ speed: pTicketFail299.data.speed,
      pending: pTicketFail299._pendingTicketRebuildRate }))
  resolveTf299('')
  await tick(); await tick(); await tick()
  check('批299 P2-4 连切后取票失败：回滚到实际 1.0x 且清理 latest pending',
    pTicketFail299.data.speed === 1 && pTicketFail299._desiredSpeed === 1 &&
      pTicketFail299._audio === tfOldAudio299 && tfOldAudio299.playbackRate === 1 &&
      pTicketFail299._pendingTicketRebuildRate === null &&
      pTicketFail299._ticketEnsurePending === false,
    JSON.stringify({ speed: pTicketFail299.data.speed, desired: pTicketFail299._desiredSpeed,
      pending: pTicketFail299._pendingTicketRebuildRate,
      rate: tfOldAudio299 && tfOldAudio299.playbackRate }))
  // catch 分支（ensure reject）同样回滚
  mediaTicket.ensure = () => Promise.reject(new Error('network'))
  pTicketFail299.onSpeedTap({ currentTarget: { dataset: { rate: 1.25 } } })
  await tick(); await tick(); await tick()
  check('批299 P2-4 取票 reject：同样回滚 UI 并清 pending（不静默留新档）',
    pTicketFail299.data.speed === 1 && pTicketFail299._desiredSpeed === 1 &&
      pTicketFail299._audio === tfOldAudio299 &&
      pTicketFail299._pendingTicketRebuildRate === null &&
      pTicketFail299._ticketEnsurePending === false,
    JSON.stringify({ speed: pTicketFail299.data.speed, pending: pTicketFail299._pendingTicketRebuildRate }))
  pTicketFail299.onUnload()
  mediaTicket.get = origTfGet299
  mediaTicket.ensure = origTfEnsure299
  global.wx.showToast = origToast299

  global.wx.request = savedWxRequest297
  global.wx.getNetworkType = savedGetNet297
  global.wx.showToast = savedShowToast297
  global.wx.reLaunch = savedReLaunch297

  // ---------- 批 325/326：播放全流程后端诊断轨迹（全端 diagLog 批量上报 + 生命周期收紧） ----------
  // 批 326：先停掉前面用例遗留的 trace 定时器，断言按本次 session_id 过滤，防跨用例污染。
  stopTrackedTraces()
  global.__traceRequests.length = 0
  const savedSys325 = global.wx.getSystemInfoSync
  global.wx.getSystemInfoSync = () => ({ platform: 'android', system: 'Android 14' })
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  mediaTicket.clear()
  await mediaTicket.ensure(true)
  const pTrace325 = newReader()
  await pTrace325.onLoad({ book_id: '31', child_id: '7' })
  const sidTrace325 = pTrace325._trace && pTrace325._trace.getSessionId()
  await tick(); await tick(); await tick()
  const aTrace325 = lastAudio
  if (aTrace325) aTrace325.emit('canplay')
  await tick()
  pTrace325.onTogglePlay()
  await tick()
  if (aTrace325) {
    aTrace325.emit('play')
    aTrace325.currentTime = 2
    aTrace325.emit('timeupdate')
  }
  await tick()
  pTrace325.onUnload()
  await tick()
  const traceReqs325 = global.__traceRequests.filter((r) =>
    r.data && r.data.session_id === sidTrace325)
  const traceEvents325 = traceReqs325.reduce(
    (acc, r) => acc.concat((r.data && r.data.events) || []), [])
  const traceTags325 = traceEvents325.map((e) => e.tag)
  check('批325 普通路径：diagLog 批量上报后端（token/会话/seq/时间戳/明细）',
    !!sidTrace325 && traceReqs325.length >= 1 &&
      traceReqs325.every((r) =>
        r.url === 'https://api.test/api/miniapp/reading/play-traces' &&
        r.header.Authorization === 'Bearer TOK-297') &&
      traceReqs325.some((r) =>
        r.data.platform === 'android' && r.data.book_id === 31 && r.data.child_id === 7) &&
      traceEvents325.every((e) =>
        typeof e.ts === 'number' && typeof e.seq === 'number' && e.seq >= 1 &&
        typeof e.tag === 'string' && e.detail && typeof e.detail === 'object') &&
      traceTags325.indexOf('page-load') !== -1 &&
      traceTags325.indexOf('device') !== -1 &&
      traceTags325.indexOf('audio-init') !== -1 &&
      traceTags325.indexOf('progress-ok') !== -1 &&
      traceTags325.indexOf('tap') !== -1 &&
      traceTags325.indexOf('report-send') !== -1 &&
      traceTags325.indexOf('page-unload') !== -1 &&
      traceEvents325.every((e, i) => i === 0 || e.seq > traceEvents325[i - 1].seq),
    JSON.stringify({ reqs: traceReqs325.length, n: traceEvents325.length,
      tags: Array.from(new Set(traceTags325)),
      session: sidTrace325 }))
  const traceDump325 = JSON.stringify(traceEvents325.map((e) => e.detail || {}))
  const srcEvents325 = traceEvents325.filter((e) => e.detail && typeof e.detail.srcPath === 'string')
  check('批326 轨迹隐私：无 token/ticket/手机号，srcPath 不带 query',
    srcEvents325.length >= 1 &&
      !/token=|ticket=/i.test(traceDump325) &&
      !/1[3-9]\d{9}/.test(traceDump325) &&
      srcEvents325.every((e) => e.detail.srcPath.indexOf('?') === -1),
    JSON.stringify({ srcPaths: srcEvents325.map((e) => e.detail.srcPath) }))
  global.wx.getSystemInfoSync = savedSys325

  global.__traceRequests.length = 0
  const savedDevice325 = global.wx.getDeviceInfo
  global.wx.getDeviceInfo = () => ({ platform: 'ios', system: 'iOS 17.5' })
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 600,
  })
  api.getProgress = async () => ({
    coverage_percent: 60, finished: false, last_position: 62, resume_position: 62,
  })
  api.reportProgress = async () => ({ coverage_percent: 60, finished: false })
  mediaTicket.clear()
  await mediaTicket.ensure(true)
  const pTraceIos325 = newIosReader()
  await pTraceIos325.onLoad({ book_id: '31', child_id: '7' })
  const sidTraceIos325 = pTraceIos325._trace && pTraceIos325._trace.getSessionId()
  await tick(); await tick(); await tick()
  const aTraceIos325 = pTraceIos325._audio
  if (aTraceIos325) aTraceIos325.emit('canplay')
  await tick()
  pTraceIos325.onTogglePlay()
  await tick()
  if (aTraceIos325) {
    aTraceIos325.currentTime = 62.2
    aTraceIos325.emit('play')
    aTraceIos325.emit('timeupdate')
  }
  await tick()
  pTraceIos325.onUnload()
  await tick()
  const iosReqs325 = global.__traceRequests.filter((r) =>
    r.data && r.data.session_id === sidTraceIos325)
  const iosEvents325 = iosReqs325.reduce(
    (acc, r) => acc.concat((r.data && r.data.events) || []), [])
  const iosTag = (tag) => iosEvents325.filter((e) => e.tag === tag)
  const devEvt325 = iosTag('device')[0]
  const stEvt325 = iosTag('resume-starttime')[0]
  const readyEvt325 = iosTag('audio-ready')[0]
  const landedEvt325 = iosTag('starttime-landed')[0]
  check('批325 iOS 路径：diagLog 不再被 IS_IOS 关闭，设备/进度/startTime/落位全链路落批',
    !!sidTraceIos325 && iosReqs325.length >= 1 &&
      iosReqs325.some((r) => r.data.platform === 'ios') &&
      !!devEvt325 && devEvt325.detail.platform === 'ios' &&
      iosTag('progress-ok').length >= 1 &&
      iosTag('audio-init').length >= 1 &&
      !!stEvt325 && stEvt325.detail.beforeSrc === true && stEvt325.detail.target === 62 &&
      !!readyEvt325 && readyEvt325.detail.st === 62 &&
      iosTag('play-call').length >= 1 &&
      iosTag('timeupdate-first').length >= 1 &&
      !!landedEvt325 && landedEvt325.detail.cur === 62.2 && landedEvt325.detail.target === 62,
    JSON.stringify({ reqs: iosReqs325.length,
      tags: Array.from(new Set(iosEvents325.map((e) => e.tag))),
      dev: devEvt325 && devEvt325.detail, st: stEvt325 && stEvt325.detail,
      landed: landedEvt325 && landedEvt325.detail }))

  global.__traceRequests.length = 0
  global.__traceFailMode = '500'
  const pTraceFail325 = newReader()
  await pTraceFail325.onLoad({ book_id: '31', child_id: '7' })
  const trFail325 = pTraceFail325._trace
  const sidTraceFail325 = trFail325 && trFail325.getSessionId()
  await tick(); await tick(); await tick()
  const aTraceFail325 = lastAudio
  if (aTraceFail325) aTraceFail325.emit('canplay')
  await tick()
  pTraceFail325.onTogglePlay()
  await tick()
  pTraceFail325.onUnload()
  await tick()
  global.__traceFailMode = ''
  const failReqs325 = global.__traceRequests.filter((r) =>
    r.data && r.data.session_id === sidTraceFail325)
  check('批325 上报失败不影响播放（500 静默处理，不抛错/不阻断卸载、卸载后停表清队列）',
    !!sidTraceFail325 && failReqs325.length >= 1 && !!aTraceFail325 &&
      aTraceFail325.destroyed === true && pTraceFail325._audio === null &&
      trFail325._debugState().queue === 0 && trFail325._debugState().stopped === true,
    JSON.stringify({ reqs: failReqs325.length,
      destroyed: aTraceFail325 && aTraceFail325.destroyed,
      state: trFail325 && trFail325._debugState() }))

  // ---------- 批 326：轨迹生命周期 / 有界重试 / 404 丢批 / token 切换 / canplay 超时 / play 异常语义 ----------
  const savedGetApp326 = global.getApp
  let toastCount326 = 0
  const savedShowToast326 = global.wx.showToast
  global.wx.showToast = () => { toastCount326 += 1 }

  let calls404 = 0
  const tr404 = playTrace.createTrace({
    bookId: 31, childId: 7, flushMs: 5, retryMs: 5,
    request: (opts) => { calls404 += 1; opts.success({ statusCode: 404, data: {}, headers: {} }) },
  })
  tr404.log('test-404', { a: 1 })
  await new Promise((r) => setTimeout(r, 30))
  check('批326 4xx(404) 静默丢批不重试、队列清空、无 toast',
    calls404 === 1 && tr404._debugState().queue === 0 && toastCount326 === 0,
    JSON.stringify({ calls: calls404, state: tr404._debugState(), toast: toastCount326 }))
  tr404.stop()

  let callsRetry = 0
  const trRetry = playTrace.createTrace({
    bookId: 31, childId: 7, flushMs: 5, retryMs: 5,
    request: (opts) => { callsRetry += 1; opts.success({ statusCode: 500, data: {}, headers: {} }) },
  })
  trRetry.log('test-500', { a: 1 })
  await new Promise((r) => setTimeout(r, 90))
  check('批326 5xx 有界重试（初始+最多 3 次）后丢批清队列',
    callsRetry === 4 && trRetry._debugState().queue === 0 &&
      trRetry._debugState().retryCount === 0,
    JSON.stringify({ calls: callsRetry, state: trRetry._debugState() }))
  trRetry.stop()

  let callsStop = 0
  const trStop = playTrace.createTrace({
    bookId: 31, childId: 7, flushMs: 5, retryMs: 20,
    request: (opts) => { callsStop += 1; opts.fail({ errMsg: 'request:fail' }) },
  })
  trStop.log('test-stop', { a: 1 })
  await new Promise((r) => setTimeout(r, 15))
  const callsBeforeStop = callsStop
  trStop.stop()
  await new Promise((r) => setTimeout(r, 40))
  check('批326 stop() 后不再重试、清队列',
    callsBeforeStop >= 1 && callsStop === callsBeforeStop &&
      trStop._debugState().queue === 0 && trStop._debugState().stopped === true,
    JSON.stringify({ before: callsBeforeStop, after: callsStop, state: trStop._debugState() }))

  const inflightReqs = []
  const trInflight = playTrace.createTrace({
    bookId: 31, childId: 7, flushMs: 5,
    request: (opts) => { inflightReqs.push(opts) },
  })
  trInflight.log('test-inflight', { a: 1 })
  trInflight.flushNow()
  trInflight.flushNow()
  if (inflightReqs[0]) inflightReqs[0].success({ statusCode: 200, data: {}, headers: {} })
  check('批326 在途时 flushNow 不重复发送同一批',
    inflightReqs.length === 1 && trInflight._debugState().queue === 0,
    JSON.stringify({ calls: inflightReqs.length, state: trInflight._debugState() }))
  trInflight.stop()

  const genReqs = []
  const trGen = playTrace.createTrace({
    bookId: 31, childId: 7, flushMs: 5,
    request: (opts) => { genReqs.push(opts) },
  })
  trGen.log('old', { a: 1 })
  trGen.flushNow()
  const oldSid = trGen.getSessionId()
  trGen.reset()
  if (genReqs[0]) genReqs[0].success({ statusCode: 200, data: {}, headers: {} })
  trGen.log('new', { a: 2 })
  check('批326 reset 后旧在途回调不破坏新会话队列/inFlight',
    trGen.getSessionId() !== oldSid && trGen._debugState().queue === 1 &&
      trGen._debugState().inFlight === 0,
    JSON.stringify({ old: oldSid, state: trGen._debugState() }))
  trGen.stop()

  global.getApp = () => ({ globalData: { baseURL: 'https://api.test', token: 'TOK-A326' } })
  let callsToken = 0
  const trToken = playTrace.createTrace({
    bookId: 31, childId: 7, flushMs: 5, retryMs: 5,
    request: () => { callsToken += 1 },
  })
  global.getApp = () => ({ globalData: { baseURL: 'https://api.test', token: 'TOK-B326' } })
  trToken.log('test-token', { a: 1 })
  await new Promise((r) => setTimeout(r, 30))
  check('批326 token 切换后旧会话队列丢弃、不向新账号发送',
    callsToken === 0 && trToken._debugState().queue === 0 &&
      trToken._debugState().stopped === true,
    JSON.stringify({ calls: callsToken, state: trToken._debugState() }))
  trToken.stop()
  global.getApp = savedGetApp326

  global.__traceRequests.length = 0
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 600,
  })
  api.getProgress = async () => ({
    coverage_percent: 60, finished: false, last_position: 62, resume_position: 62,
  })
  api.reportProgress = async () => ({ coverage_percent: 60, finished: false })
  mediaTicket.clear()
  await mediaTicket.ensure(true)
  const pTimeout326 = newIosReader()
  await pTimeout326.onLoad({ book_id: '31', child_id: '7' })
  const sidTimeout326 = pTimeout326._trace && pTimeout326._trace.getSessionId()
  await tick(); await tick(); await tick()
  pTimeout326._iosCanplayTimeoutMs = 10
  const aTimeout326 = pTimeout326._audio
  pTimeout326.onTogglePlay()
  await new Promise((r) => setTimeout(r, 40))
  const timeoutState = {
    playState: pTimeout326.data.playState,
    canRetry: pTimeout326.data.canRetry,
    audioLoading: pTimeout326.data.audioLoading,
    iosWaitCanplay: pTimeout326._iosWaitCanplay,
    anomalyMsg: pTimeout326.data.anomalyMsg,
  }
  pTimeout326.onUnload()
  await tick()
  const timeoutEvents = global.__traceRequests
    .filter((r) => r.data && r.data.session_id === sidTimeout326)
    .reduce((acc, r) => acc.concat((r.data && r.data.events) || []), [])
  check('批326 iOS 初始等待 canplay 超时 → 明确报错可重试（不永久 loading）',
    !!sidTimeout326 && !!aTimeout326 && timeoutState.playState === 'error' &&
      timeoutState.canRetry === true && timeoutState.audioLoading === false &&
      timeoutState.iosWaitCanplay === false &&
      timeoutState.anomalyMsg.indexOf('超时') !== -1 &&
      timeoutEvents.some((e) => e.tag === 'play-wait-canplay-timeout'),
    JSON.stringify({ state: timeoutState,
      tags: Array.from(new Set(timeoutEvents.map((e) => e.tag))) }))

  global.__traceRequests.length = 0
  mediaTicket.clear()
  await mediaTicket.ensure(true)
  const pThrow326 = newIosReader()
  await pThrow326.onLoad({ book_id: '31', child_id: '7' })
  const sidThrow326 = pThrow326._trace && pThrow326._trace.getSessionId()
  await tick(); await tick(); await tick()
  const aThrow326 = pThrow326._audio
  if (aThrow326) {
    aThrow326.emit('canplay')
    await tick()
    aThrow326.play = () => { throw new Error('play-boom-326') }
  }
  let playThrown326 = ''
  try {
    pThrow326.onTogglePlay()
  } catch (e) {
    playThrown326 = String((e && e.message) || e)
  }
  pThrow326.onUnload()
  await tick()
  const throwEvents = global.__traceRequests
    .filter((r) => r.data && r.data.session_id === sidThrow326)
    .reduce((acc, r) => acc.concat((r.data && r.data.events) || []), [])
  check('批326 iOS audio.play 抛错记录 play-throw 后重新抛出（不静默吞异常）',
    !!sidThrow326 && playThrown326 === 'play-boom-326' &&
      throwEvents.some((e) => e.tag === 'play-throw'),
    JSON.stringify({ thrown: playThrown326,
      tags: Array.from(new Set(throwEvents.map((e) => e.tag))) }))

  global.wx.showToast = savedShowToast326
  if (savedDevice325 === undefined) delete global.wx.getDeviceInfo
  else global.wx.getDeviceInfo = savedDevice325

  // 批 311：访客只读体验（免登录 token / 路由守卫 / 音频与报名跳会员服务页）
  const store311 = {}
  const saved311 = {
    getStorageSync: global.wx.getStorageSync,
    setStorageSync: global.wx.setStorageSync,
    removeStorageSync: global.wx.removeStorageSync,
    navigateTo: global.wx.navigateTo,
    redirectTo: global.wx.redirectTo,
    reLaunch: global.wx.reLaunch,
    getCurrentPages: global.getCurrentPages,
    getApp: global.getApp,
  }
  global.wx.getStorageSync = (k) => store311[k]
  global.wx.setStorageSync = (k, v) => { store311[k] = v }
  global.wx.removeStorageSync = (k) => { delete store311[k] }
  let navs311 = []
  let relaunch311 = []
  global.wx.navigateTo = (o) => navs311.push(o.url)
  global.wx.redirectTo = (o) => navs311.push(o.url)
  global.wx.reLaunch = (o) => relaunch311.push(o.url)
  const fakeApp311 = { globalData: { baseURL: 'https://api.test', token: '' } }
  global.getApp = () => fakeApp311
  const guestMod311 = require(path.join(__dirname, '..', 'miniapp', 'utils', 'guest.js'))

  guestMod311.start('guest-token-311')
  check('批311 访客态独立存储且只允许白名单路由',
    guestMod311.isGuest() && !store311.token &&
      guestMod311.isAllowedRoute('pages/books/books') &&
      guestMod311.isAllowedRoute('pages/member-pkg/purchase/purchase') &&
      !guestMod311.isAllowedRoute('pages/index/index') &&
      !guestMod311.isAllowedRoute('pages/reading-pkg/reader/reader'),
    JSON.stringify({ guest: guestMod311.isGuest(), store: store311 }))

  lastRequest = null
  await req.get('/api/miniapp/books')
  check('批311 访客请求自动携带 guest_token',
    !!lastRequest && lastRequest.header.Authorization === 'Bearer guest-token-311',
    JSON.stringify(lastRequest && lastRequest.header))

  // 前面用例把共享 sessionMod.ensureLogin 替换成了恒 true 桩件；这里重载真实模块验路由守卫
  const sessionPath311 = path.join(__dirname, '..', 'miniapp', 'utils', 'session.js')
  delete require.cache[require.resolve(sessionPath311)]
  const freshSession311 = require(sessionPath311)
  global.getCurrentPages = () => [{ route: 'pages/index/index' }]
  relaunch311 = []
  const guardBlocked311 = freshSession311.ensureLogin()
  check('批311 访客越界页面被守卫送回阅读空间',
    guardBlocked311 === false && relaunch311.length === 1 &&
      relaunch311[0] === '/pages/books/books',
    JSON.stringify({ guardBlocked311, relaunch311 }))
  global.getCurrentPages = () => [{ route: 'pages/books/books' }]
  relaunch311 = []
  const guardAllowed311 = freshSession311.ensureLogin()
  check('批311 访客白名单页面放行',
    guardAllowed311 === true && relaunch311.length === 0,
    JSON.stringify({ guardAllowed311, relaunch311 }))
  delete require.cache[require.resolve(sessionPath311)]

  const audioBefore311 = lastAudio
  navs311 = []
  const readerGuest311 = newReader()
  await readerGuest311.onLoad({ book_id: '31' })
  check('批311 访客深链进 reader 被重定向会员服务页且不建音频',
    navs311.length === 1 &&
      navs311[0].indexOf('/pages/member-pkg/purchase/purchase?from=guest_audio') !== -1 &&
      lastAudio === audioBefore311,
    JSON.stringify({ navs311, sameAudio: lastAudio === audioBefore311 }))

  navs311 = []
  const bdGuest311 = captureFresh('pages/reading-pkg/book-detail/book-detail.js')
  bdGuest311.setData({ guest: true, book: { id: 31, book_id: 31, title: '访客绘本' } })
  await bdGuest311.onPlay()
  check('批311 书详情点音频跳会员服务页并带书名上下文',
    navs311.length === 1 &&
      navs311[0].indexOf('/pages/member-pkg/purchase/purchase?from=guest_audio') !== -1 &&
      navs311[0].indexOf('book_id=31') !== -1 &&
      navs311[0].indexOf(encodeURIComponent('访客绘本')) !== -1,
    JSON.stringify(navs311))

  navs311 = []
  const adGuest311 = captureFresh('pages/activity-pkg/activity-detail/activity-detail.js')
  adGuest311._activityId = 5
  adGuest311.setData({
    guest: true,
    activity: { id: 5, title: '亲子活动' },
  })
  await adGuest311.onEnroll()
  check('批311 活动详情点报名跳会员服务页并带活动上下文',
    navs311.length === 1 &&
      navs311[0].indexOf('/pages/member-pkg/purchase/purchase?from=guest_activity_detail') !== -1 &&
      navs311[0].indexOf('activity_id=5') !== -1 &&
      navs311[0].indexOf(encodeURIComponent('亲子活动')) !== -1,
    JSON.stringify(navs311))

  // 登录页访客入口：免登录取 guest token → 写入访客态 → 进阅读空间
  delete store311.guest_mode
  delete store311.guest_token
  relaunch311 = []
  const apiMod311 = require(apiPath)
  const origStartGuest311 = apiMod311.startGuestSession
  apiMod311.startGuestSession = async () => ({ token: 'guest-new-token' })
  const loginGuest311 = captureFresh('pages/login/login.js')
  await loginGuest311.onGuestEnter()
  await tick()
  apiMod311.startGuestSession = origStartGuest311
  check('批311 登录页访客入口免登录进入阅读空间',
    store311.guest_mode === true && store311.guest_token === 'guest-new-token' &&
      relaunch311.length === 1 && relaunch311[0] === '/pages/books/books',
    JSON.stringify({ store: store311, relaunch311 }))

  // 批 315：英文名展示口径（晒成就/护照/徽章）+ 阅读榜周期标签留白
  const childNameMod315 = require(path.join(__dirname, '..', 'miniapp', 'utils', 'childName.js'))
  check('批315 英文名优先、空则小朋友NNN',
    childNameMod315.displayNameOf({ id: 7, english_name: 'Tommy' }) === 'Tommy' &&
      childNameMod315.displayNameOf({ id: 7, english_name: '  ' }) === '小朋友007' &&
      childNameMod315.displayNameOf({ id: 8, english_name: '' }) === '小朋友008',
    JSON.stringify([childNameMod315.displayNameOf({ id: 7, english_name: 'Tommy' }),
      childNameMod315.displayNameOf({ id: 7, english_name: '  ' })]))
  store311.children = [
    { id: 7, name: '真实名', english_name: 'Tommy' },
    { id: 8, name: '无英文', english_name: '' },
  ]
  store311.currentChildId = 7
  const shareName315 = captureFresh('pages/circle/share.js')
  shareName315.onLoad({ child_id: '7', child_name: encodeURIComponent('真实名') })
  const shareName315b = captureFresh('pages/circle/share.js')
  shareName315b.onLoad({ child_id: '8', child_name: encodeURIComponent('无英文') })
  check('批315 晒成就页显示英文名/小朋友NNN、不显示真实姓名',
    shareName315.data.childName === 'Tommy' && shareName315b.data.childName === '小朋友008',
    JSON.stringify({ a: shareName315.data.childName, b: shareName315b.data.childName }))
  const origPassport315 = api.passport
  api.passport = async () => ({
    child_id: 7, child_name: '真实名', english_name: '', words_total: 1, books_total: 0,
    points_total: 0, total_checkin_days: 0, milestones_awarded: [], milestone_awards: [],
    milestone_nodes: [], recent_books: [],
  })
  const pcName315 = captureFresh('pages/member-pkg/profile-card/profile-card.js')
  pcName315._childId = 7
  await pcName315.load()
  api.passport = origPassport315
  check('批315 阅读护照只显示英文名口径、不显示真实姓名',
    pcName315.data.passport &&
      pcName315.data.passport.display_name === '小朋友007' &&
      String(pcName315.data.passport.display_name).indexOf('真实') === -1,
    JSON.stringify({ d: pcName315.data.passport && pcName315.data.passport.display_name }))
  const lbWxss315 = readMini('pages/member-pkg/leaderboard/leaderboard.wxss')
  check('批315 阅读榜周期标签与分隔线有上下留白',
    /\.period-tabs\s*\{[^}]*padding:\s*16rpx 24rpx 24rpx/.test(lbWxss315))

  // 批 316：小程序可见品牌文案统一 DMK Reading（技术标识 projectname/appid 不变）
  const brandFiles316 = [
    'app.json', 'app.js', 'sitemap.json', 'utils/share.js',
    'pages/index/index.json', 'pages/index/index.wxml', 'pages/index/index.js',
    'pages/login/login.wxml', 'pages/books/books.js',
    'pages/reading-pkg/book-detail/book-detail.js', 'pages/circle/circle.js',
    'pages/activity-pkg/activity-list/activity-list.js',
    'pages/activity-pkg/activity-detail/activity-detail.js',
    'pages/member-pkg/profile-card/profile-card.wxml',
    'pages/member-pkg/profile-card/profile-card.js',
    'pages/member-pkg/purchase/purchase.js',
  ]
  const brandBad316 = brandFiles316.filter((rel) => {
    const src = readMini(rel)
    return src.indexOf('DmkWords') !== -1 || src.indexOf('DMK Reading') === -1
  })
  check('批316 小程序可见品牌文案统一为 DMK Reading、无 DmkWords 残留',
    brandBad316.length === 0, JSON.stringify(brandBad316))
  const appJson316 = JSON.parse(readMini('app.json'))
  const indexJson316 = JSON.parse(readMini('pages/index/index.json'))
  check('批316 全局与首页导航标题为 DMK Reading',
    appJson316.window.navigationBarTitleText === 'DMK Reading' &&
      indexJson316.navigationBarTitleText === 'DMK Reading',
    JSON.stringify([appJson316.window.navigationBarTitleText, indexJson316.navigationBarTitleText]))
  const projConfig316 = JSON.parse(readMini('project.config.json'))
  check('批316 技术标识 projectname/appid 保持不变',
    projConfig316.projectname === 'dmkwords' &&
      projConfig316.appid === 'wxdec0d92e74db7f16',
    JSON.stringify({ projectname: projConfig316.projectname, appid: projConfig316.appid }))

  // 批 316 复查：会员服务页门店名来自后端配置中心，旧品牌配置值在显示层归一为 DMK Reading
  const brandMod316 = require(path.join(__dirname, '..', 'miniapp', 'utils', 'brand.js'))
  const purchaseBrand316 = captureFresh('pages/member-pkg/purchase/purchase.js')
  const guideBase316 = {
    plans: [], second_child_discount_percent: 0, deposit_amount: 0, first_activity_fee: 0,
  }
  purchaseBrand316._applyGuide(Object.assign({}, guideBase316, {
    store_name: 'DmkWords 少儿英语分级阅读馆', name: 'DmkWords',
  }))
  const storeLegacy316 = purchaseBrand316.data.storeName
  purchaseBrand316._applyGuide(Object.assign({}, guideBase316, {
    store_name: '上海杜蒙托育园', name: 'DmkWords',
  }))
  const storeReal316 = purchaseBrand316.data.storeName
  purchaseBrand316._applyGuide(Object.assign({}, guideBase316, { store_name: '', name: 'DmkWords' }))
  const storeFallback316 = purchaseBrand316.data.storeName
  check('批316 会员服务页门店名不显示旧品牌 DmkWords、真实门店名不变',
    brandMod316.brandDisplay(' DmkWords 店 ') === 'DMK Reading 店' &&
      brandMod316.brandDisplay('') === '' &&
      storeLegacy316 === 'DMK Reading 少儿英语分级阅读馆' &&
      storeReal316 === '上海杜蒙托育园' &&
      storeFallback316 === 'DMK Reading' &&
      [storeLegacy316, storeReal316, storeFallback316].every((v) => v.indexOf('DmkWords') === -1),
    JSON.stringify({ storeLegacy316, storeReal316, storeFallback316 }))

  // 批 317：访客退出 + 99 元亲子活动微信手机号登记 + 访客书城 10 本上限
  guestMod311.start('guest-token-317')
  relaunch311 = []
  guestMod311.exitToLogin()
  check('批317 访客可一键退出访客回登录页并清态',
    !store311.guest_mode && !store311.guest_token &&
      relaunch311.length === 1 && relaunch311[0] === '/pages/login/login',
    JSON.stringify({ store: store311, relaunch: relaunch311 }))

  guestMod311.start('guest-token-317')
  const booksWxml317 = readMini('pages/books/books.wxml')
  check('批317 访客阅读空间隐藏搜索/筛选并给出去登录入口',
    booksWxml317.indexOf('class="nav-bar" wx:if="{{!guest}}"') !== -1 &&
      booksWxml317.indexOf('class="filter-bar" wx:if="{{!guest}}"') !== -1 &&
      booksWxml317.indexOf('guest-banner-btn-ghost') !== -1 &&
      booksWxml317.indexOf('去登录') !== -1 &&
      booksWxml317.indexOf('访客可浏览前 10 本图书') !== -1,
    String(booksWxml317.length))
  const books317 = captureFresh('pages/books/books.js')
  let listParams317 = null
  const origListBooks317 = apiMod311.listBooks
  apiMod311.listBooks = async (params) => {
    listParams317 = params
    return {
      total: 999,
      items: Array.from({ length: 12 }, (_, i) => ({
        id: i + 1, title: `书${i + 1}`, author: 'A', word_count: 100,
        ar_label: '', lexile: '', cover_url: '', has_audio: false,
      })),
    }
  }
  await books317.reload()
  const reloadParams317 = listParams317
  const reloadedCount317 = books317.data.books.length
  const reloadedTotal317 = books317.data.total
  let moreCalls317 = 0
  apiMod311.listBooks = async (params) => { moreCalls317 += 1; return { total: 0, items: [] } }
  await books317.onReachBottom()
  apiMod311.listBooks = origListBooks317
  check('批317 访客书城仅请求前 10 本且无翻页',
    JSON.stringify(reloadParams317) === JSON.stringify({ page: 1, page_size: 10 }) &&
      reloadedCount317 === 10 && reloadedTotal317 === 10 && moreCalls317 === 0,
    JSON.stringify({ reloadParams317, reloadedCount317, reloadedTotal317, moreCalls317 }))

  navs311 = []
  const ad317 = captureFresh('pages/activity-pkg/activity-detail/activity-detail.js')
  ad317._activityId = 5
  ad317._isGuest = true
  ad317.setData({
    guest: true,
    activity: { id: 5, title: '99 元亲子体验课', enroll_rule: 'non_member_once',
      started: false, full: false, is_past: false },
  })
  ad317.onGuestEnroll()
  const guestUrl317 = navs311[navs311.length - 1] || ''
  navs311 = []
  ad317._activityId = 6
  ad317.setData({
    guest: true,
    activity: { id: 6, title: '普通读书会', enroll_rule: null,
      started: false, full: false, is_past: false },
  })
  ad317.onGuestEnroll()
  const normalUrl317 = navs311[navs311.length - 1] || ''
  check('批317 仅 99 元亲子活动访客走手机号登记，其他走会员服务',
    guestUrl317.indexOf('/pages/activity-pkg/visitor-signup/visitor-signup') !== -1 &&
      guestUrl317.indexOf('activity_id=5') !== -1 &&
      normalUrl317.indexOf('/pages/member-pkg/purchase/purchase?from=guest_activity_detail') !== -1 &&
      normalUrl317.indexOf('activity_id=6') !== -1,
    JSON.stringify({ guestUrl317, normalUrl317 }))

  const signupWxml317 = readMini('pages/activity-pkg/visitor-signup/visitor-signup.wxml')
  const privacyWxml317 = readMini('pages/agreement/privacy-policy/privacy-policy.wxml')
  const privacyJs317 = readMini('pages/agreement/privacy-policy/privacy-policy.js')
  check('批317 访客登记页仅微信授权不手输、明示仅用于签到与隐私同意',
    signupWxml317.indexOf('open-type="getPhoneNumber"') !== -1 &&
      signupWxml317.indexOf('<input') === -1 &&
      signupWxml317.indexOf('手机号仅用于现场签到') !== -1 &&
      signupWxml317.indexOf('仅用于本次活动现场签到核验') !== -1 &&
      signupWxml317.indexOf('不用于营销或其他用途') !== -1 &&
      signupWxml317.indexOf('《隐私政策》') !== -1 &&
      signupWxml317.indexOf('30 天内清理') !== -1 &&
      privacyWxml317.indexOf('访客活动报名') !== -1 &&
      privacyWxml317.indexOf('活动结束后 30 天内') !== -1 &&
      privacyWxml317.indexOf('2026-12-25') !== -1 &&
      privacyJs317.indexOf("policyVersion: 'v4'") !== -1,
    String(signupWxml317.length))

  let enrollCall317 = null
  const origVisitorEnroll317 = apiMod311.visitorEnroll
  apiMod311.visitorEnroll = async (activityId, phoneCode) => {
    enrollCall317 = { activityId, phoneCode }
    return { id: 1, activity_id: activityId, status: 'registered',
      phone_masked: '138****8001', already: false }
  }
  const signup317 = captureFresh('pages/activity-pkg/visitor-signup/visitor-signup.js')
  signup317._activityId = 5
  signup317._activityTitle = '99 元亲子体验课'
  signup317.setData({ eligible: true, agreed: false })
  await signup317.onGetPhoneNumber({ detail: { code: 'pc-1' } })
  const blockedByAgree317 = enrollCall317 === null
  signup317.setData({ agreed: true })
  navs311 = []
  await signup317.onGetPhoneNumber({ detail: { code: 'pc-2' } })
  const signupRedirect317 = navs311[navs311.length - 1] || ''
  apiMod311.visitorEnroll = origVisitorEnroll317
  check('批317 未同意不授权；同意后微信 code 登记并跳会员服务页带已登记提示',
    blockedByAgree317 &&
      enrollCall317 && enrollCall317.activityId === 5 && enrollCall317.phoneCode === 'pc-2' &&
      signupRedirect317.indexOf('/pages/member-pkg/purchase/purchase?from=guest_activity_signup') !== -1 &&
      signupRedirect317.indexOf('activity_id=5') !== -1 &&
      signupRedirect317.indexOf('phone_masked=138') !== -1,
    JSON.stringify({ blockedByAgree317, enrollCall317, signupRedirect317 }))
  const purchase317 = captureFresh('pages/member-pkg/purchase/purchase.js')
  const tip317 = purchase317._buildContextTip(
    'guest_activity_signup', '', '99 元亲子体验课', true, '138****8001')
  check('批317 会员服务页显示活动报名已登记与手机号签到提示',
    tip317.indexOf('活动报名已登记') !== -1 &&
      tip317.indexOf('138****8001') !== -1 &&
      tip317.indexOf('报手机号即可签到') !== -1,
    String(tip317))

  const bdExitWxml317 = readMini('pages/reading-pkg/book-detail/book-detail.wxml')
  const bdExitJs317 = readMini('pages/reading-pkg/book-detail/book-detail.js')
  const signupExitJs317 = readMini('pages/activity-pkg/visitor-signup/visitor-signup.js')
  check('批317 自检：图书详情与访客登记页均提供去登录退出入口',
    bdExitWxml317.indexOf('bindtap="goLogin"') !== -1 &&
      bdExitJs317.indexOf('goLogin()') !== -1 &&
      signupWxml317.indexOf('bindtap="goLogin"') !== -1 &&
      signupWxml317.indexOf('alt-link-exit') !== -1 &&
      signupExitJs317.indexOf('goLogin()') !== -1,
    JSON.stringify({ bd: bdExitWxml317.length, signup: signupWxml317.length }))

  // 批 320（2026-12-29）：Android 假播放看门狗恢复 + iOS 快倍速重建（src 前 startTime、不重复写 rate）
  guestMod311.clear()
  store311.token = 'TOK-320'
  mediaTicket.clear()
  await mediaTicket.ensure(true)
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  api.getProgress = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  api.reportProgress = async () => ({ coverage_percent: 0, finished: false })
  const pStall320 = newReader()
  await pStall320.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const stallAudio320 = pStall320._audio
  pStall320.onTogglePlay()
  await tick(); await tick()
  stallAudio320.currentTime = 0
  stallAudio320.emit('play')
  check('批320 Android onPlay 后启动无进度看门狗',
    !!pStall320._playStallTimer && pStall320.data.playing === true,
    JSON.stringify({ timer: !!pStall320._playStallTimer, playing: pStall320.data.playing }))
  stallAudio320.currentTime = 0.4
  stallAudio320.emit('timeupdate')
  check('批320 Android 正常进度推进清除看门狗',
    pStall320._playStallTimer === null,
    JSON.stringify({ timer: !!pStall320._playStallTimer }))
  pStall320.setData({ playing: true, playState: 'playing' })
  pStall320._wantPlay = true
  pStall320._playStallRecovered = false
  pStall320._playStallRebuilt = false
  stallAudio320.currentTime = 0
  const stallPlaysBefore320 = stallAudio320.playCalls
  pStall320._onPlayStallWatch(stallAudio320, 0)
  check('批320 Android 假播放无进度：先暂停并转加载态',
    stallAudio320.pauseCalls >= 1 && pStall320.data.playing === false &&
      pStall320.data.audioLoading === true && pStall320._playStallRecovered === true,
    JSON.stringify({ pauses: stallAudio320.pauseCalls, playing: pStall320.data.playing,
      loading: pStall320.data.audioLoading, recovered: pStall320._playStallRecovered }))
  await new Promise((r) => setTimeout(r, 150))
  check('批320 Android 假播放恢复：重新发起 play',
    stallAudio320.playCalls === stallPlaysBefore320 + 1,
    JSON.stringify({ before: stallPlaysBefore320, after: stallAudio320.playCalls }))
  stallAudio320.currentTime = 0
  pStall320.setData({ playing: true, playState: 'playing' })
  pStall320._wantPlay = true
  const beforeRebuildAudio320 = pStall320._audio
  pStall320._onPlayStallWatch(beforeRebuildAudio320, 0)
  check('批320 Android 二次假播放：重建音频实例并保留播放意图',
    !!pStall320._audio && pStall320._audio !== beforeRebuildAudio320 &&
      pStall320._playStallRebuilt === true,
    JSON.stringify({ changed: pStall320._audio !== beforeRebuildAudio320,
      rebuilt: pStall320._playStallRebuilt }))
  const rebuiltAudio320 = pStall320._audio
  rebuiltAudio320.currentTime = 0
  pStall320.setData({ playing: true, playState: 'playing' })
  pStall320._wantPlay = true
  pStall320._onPlayStallWatch(rebuiltAudio320, 0)
  check('批320 Android 看门狗兜底失败：进入可重试错误态（不再假播放悬空）',
    pStall320.data.playState === 'error' && pStall320.data.canRetry === true &&
      pStall320.data.playing === false &&
      pStall320.data.anomalyMsg.indexOf('重试') !== -1,
    JSON.stringify({ st: pStall320.data.playState, retry: pStall320.data.canRetry,
      playing: pStall320.data.playing, msg: pStall320.data.anomalyMsg }))
  pStall320.onUnload()
  await tick()

  const iosFix320 = newIosReader()
  await iosFix320.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const iosFixOld = lastAudio
  iosFixOld.currentTime = 30
  iosFixOld.emit('timeupdate')
  iosFixOld.emit('play')
  iosFix320.onSpeedTap({ currentTarget: { dataset: { rate: 2 } } })
  const iosFixNew = lastAudio
  check('批320 iOS 快倍速重建：2.0x 与 startTime=30 均先于 src 写入、起播前不 seek',
    iosFixNew !== iosFixOld && iosFixNew.playbackRate === 2 &&
      iosFixNew.startTime === 30 && iosFixNew.srcStartTime === 30 &&
      iosFixNew.seekCalls.length === 0,
    JSON.stringify({ same: iosFixNew === iosFixOld, rate: iosFixNew.playbackRate,
      st: iosFixNew.startTime, srcSt: iosFixNew.srcStartTime,
      seeks: iosFixNew.seekCalls }))
  iosFixNew.playbackRate = 1
  iosFix320._applySpeed()
  check('批320 iOS 不在 src 后重复写 playbackRate（防 10001 系统错误）',
    iosFixNew.playbackRate === 1,
    JSON.stringify({ rate: iosFixNew.playbackRate }))
  iosFixNew.emit('canplay')
  await tick(); await tick()
  iosFixNew.currentTime = 30
  iosFixNew.emit('play')
  await tick()
  check('批320 iOS 重建 canplay 起播且 onPlay 校验落位后不补 seek',
    iosFixNew.playCalls === 1 && iosFixNew.seekCalls.length === 0 &&
      iosFix320._rebuildSeekTarget === null,
    JSON.stringify({ plays: iosFixNew.playCalls, seeks: iosFixNew.seekCalls,
      target: iosFix320._rebuildSeekTarget }))
  iosFix320.onUnload()

  const iosFallback320 = newIosReader()
  await iosFallback320.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const fbOld320 = lastAudio
  fbOld320.currentTime = 30
  fbOld320.emit('timeupdate')
  fbOld320.emit('play')
  iosFallback320.onSpeedTap({ currentTarget: { dataset: { rate: 1.5 } } })
  const fbNew320 = lastAudio
  fbNew320.emit('canplay')
  await tick(); await tick()
  fbNew320.currentTime = 0
  fbNew320.emit('play')
  await tick()
  check('批320 iOS 重建 startTime 未生效时：onPlay 后补 seek 30（起播前仍不 seek）',
    fbNew320.playCalls === 1 && fbNew320.seekCalls.indexOf(30) !== -1,
    JSON.stringify({ plays: fbNew320.playCalls, seeks: fbNew320.seekCalls }))
  iosFallback320.onUnload()
  delete store311.token

  // 批 319：鸿蒙 getPhoneNumber 隐私授权改由微信官方弹窗接管
  // ① app.js 不得再注册自定义 onNeedPrivacyAuthorization（旧实现 resolve 缺 buttonId 导致校验失败）
  const saved319 = {
    getSystemInfoSync: global.wx.getSystemInfoSync,
    getUpdateManager: global.wx.getUpdateManager,
    onError: global.wx.onError,
    onUnhandledRejection: global.wx.onUnhandledRejection,
    onNetworkStatusChange: global.wx.onNetworkStatusChange,
    onNeedPrivacyAuthorization: global.wx.onNeedPrivacyAuthorization,
  }
  global.wx.getSystemInfoSync = () => ({ platform: 'ios' })
  global.wx.getUpdateManager = undefined
  global.wx.onError = () => {}
  global.wx.onUnhandledRejection = () => {}
  global.wx.onNetworkStatusChange = () => {}
  let privacyHookRegs319 = 0
  global.wx.onNeedPrivacyAuthorization = () => { privacyHookRegs319 += 1 }
  let capturedApp319 = null
  const prevApp319 = global.App
  global.App = (opts) => { capturedApp319 = opts }
  const appFull319 = path.join(__dirname, '..', 'miniapp', 'app.js')
  delete require.cache[require.resolve(appFull319)]
  require(appFull319)
  if (capturedApp319 && typeof capturedApp319.onLaunch === 'function') capturedApp319.onLaunch()
  global.App = prevApp319
  check('批319 app.js 不注册自定义隐私监听（交微信官方隐私弹窗，避免缺 buttonId）',
    !!capturedApp319 && privacyHookRegs319 === 0,
    JSON.stringify({ hasApp: !!capturedApp319, regs: privacyHookRegs319 }))
  global.wx.getSystemInfoSync = saved319.getSystemInfoSync
  global.wx.getUpdateManager = saved319.getUpdateManager
  global.wx.onError = saved319.onError
  global.wx.onUnhandledRejection = saved319.onUnhandledRejection
  global.wx.onNetworkStatusChange = saved319.onNetworkStatusChange
  global.wx.onNeedPrivacyAuthorization = saved319.onNeedPrivacyAuthorization

  // ② 官方隐私弹窗拒绝：errno 103/104 也归入隐私拒绝固定出路（不只靠 errMsg 关键字）
  const login319 = captureFresh('pages/login/login.js')
  login319.setData({ mode: 'bind', bindTicket: 'bt-319', agreed: true })
  await login319.onGetPhoneNumber({
    detail: { errno: 104, errMsg: 'getPhoneNumber:fail privacy permission is not authorized' },
  })
  check('批319 官方隐私弹窗拒绝（errno 104）→ 页内固定出路',
    login319.data.privacyBlocked === true &&
      login319.data.loginError === '未同意隐私授权，手机号验证无法继续',
    JSON.stringify({ blocked: login319.data.privacyBlocked, err: login319.data.loginError }))
  const login319b = captureFresh('pages/login/login.js')
  login319b.setData({ mode: 'bind', bindTicket: 'bt-319', agreed: true })
  await login319b.onGetPhoneNumber({
    detail: { errno: 103, errMsg: 'getPhoneNumber:fail' },
  })
  check('批319 官方隐私弹窗拒绝（errno 103 且 errMsg 无关键字）→ 仍进隐私出路',
    login319b.data.privacyBlocked === true &&
      login319b.data.loginError.indexOf('未同意隐私授权') === 0,
    JSON.stringify({ blocked: login319b.data.privacyBlocked, err: login319b.data.loginError }))
  const signup319 = captureFresh('pages/activity-pkg/visitor-signup/visitor-signup.js')
  signup319.setData({ eligible: true, agreed: true })
  await signup319.onGetPhoneNumber({
    detail: { errno: 103, errMsg: 'getPhoneNumber:fail' },
  })
  check('批319 访客登记页 errno 103 且 errMsg 无关键字 → 仍提示未授权手机号',
    signup319.data.authError.indexOf('未授权手机号') === 0 &&
      signup319.data.submitting === false,
    JSON.stringify({ err: signup319.data.authError, submitting: signup319.data.submitting }))

  // 批 321（2026-12-29）：播放页就绪态改造（Android-only gate + 灰显三态 + 超时放行）
  store311.token = 'TOK-321'
  const toast321 = []
  const origToast321 = global.wx.showToast
  global.wx.showToast = (o) => { toast321.push(String((o && o.title) || '')) }
  const clearToasts321 = () => { toast321.length = 0 }
  const defer321 = () => {
    let resolve = null
    const promise = new Promise((r) => { resolve = r })
    return { promise, resolve }
  }
  let reportCalls321 = []
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reportCalls321.push({ position, sessionStart })
    return { coverage_percent: 0, finished: false }
  }
  const bookDetail321 = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  const progress0_321 = async () => ({ coverage_percent: 0, finished: false, last_position: 0 })
  mediaTicket.clear()
  await mediaTicket.ensure(true)

  // T-1 / T-3 / T-11：依赖未回 loading、灰态点击排队、卸载清理
  const d1_321 = defer321()
  const g1_321 = defer321()
  api.getBookDetail = () => d1_321.promise
  api.getProgress = () => g1_321.promise
  reportCalls321 = []
  clearToasts321()
  const p1_321 = newReader()
  await p1_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  const dl1 = p1_321._gateDeadline - Date.now()
  check('批321 T-1 进页依赖未回：loading/灰显/文案存在/定时器 <=5s',
    p1_321.data.gateState === 'loading' && p1_321.data.playEnabled === false &&
      p1_321.data.gateHint.indexOf('正在准备') === 0 && !!p1_321._gateTimer &&
      dl1 > 0 && dl1 <= 5000 && p1_321._gateSignals.detail === false &&
      p1_321._gateSignals.progress === false,
    JSON.stringify({ st: p1_321.data.gateState, en: p1_321.data.playEnabled,
      hint: p1_321.data.gateHint, timer: !!p1_321._gateTimer, dl: dl1,
      sig: p1_321._gateSignals }))
  clearToasts321()
  p1_321.onTogglePlay()
  check('批321 T-3 灰态点击：toast + 保留排队意图（无播放/无基线/无音频）',
    toast321.some((t) => t.indexOf('正在准备') !== -1) &&
      p1_321._pendingTapPlay === true && p1_321._wantPlay === true &&
      p1_321._audio === null && reportCalls321.length === 0,
    JSON.stringify({ toast: toast321, pending: p1_321._pendingTapPlay,
      want: p1_321._wantPlay, audio: !!p1_321._audio, reports: reportCalls321.length }))
  p1_321.onUnload()
  const stateBefore11 = p1_321.data.gateState
  p1_321._onGateTimeout()
  check('批321 T-11 onUnload 清定时器且超时回调被守卫挡住（不改 gateState）',
    p1_321._gateTimer === null && p1_321._unloaded === true &&
      p1_321.data.gateState === stateBefore11,
    JSON.stringify({ timer: p1_321._gateTimer, st: p1_321.data.gateState }))

  // T-2 / T-4c：四信号依次齐 + onHide/onShow 不重置
  const d2_321 = defer321()
  const g2_321 = defer321()
  api.getBookDetail = () => d2_321.promise
  api.getProgress = () => g2_321.promise
  reportCalls321 = []
  const p2_321 = newReader()
  await p2_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick()
  d2_321.resolve({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  await tick(); await tick(); await tick()
  const a2_321 = p2_321._audio
  check('批321 T-2 前三信号（详情/票/音频实例）未齐时仍 loading（不提前 ready）',
    p2_321.data.gateState === 'loading' && p2_321.data.playEnabled === false &&
      p2_321._gateSignals.detail === true && p2_321._gateSignals.ticket === true &&
      p2_321._gateSignals.progress === false && !!a2_321 &&
      p2_321._audioPendingUrl !== '' && !!p2_321._gateTimer,
    JSON.stringify({ st: p2_321.data.gateState, sig: p2_321._gateSignals,
      pending: p2_321._audioPendingUrl }))
  const dl2 = p2_321._gateDeadline
  const timer2 = p2_321._gateTimer
  p2_321.onHide(); p2_321.onShow()
  check('批321 T-4c onHide/onShow 不重置 gate、不重启 5s 计时',
    p2_321.data.gateState === 'loading' && p2_321._gateDeadline === dl2 &&
      p2_321._gateTimer === timer2,
    JSON.stringify({ st: p2_321.data.gateState, sameTimer: p2_321._gateTimer === timer2 }))
  g2_321.resolve({ coverage_percent: 0, finished: false, last_position: 0 })
  await tick(); await tick(); await tick()
  check('批321 T-2 第四信号（进度→src）后 ready、可点、清定时器',
    p2_321.data.gateState === 'ready' && p2_321.data.playEnabled === true &&
      p2_321._gateTimer === null && p2_321._gateSignals.progress === true &&
      p2_321._gateSignals.audio === true && p2_321._gateReason === 'ok' &&
      a2_321.src.indexOf('/api/miniapp/books/31/audio') !== -1,
    JSON.stringify({ st: p2_321.data.gateState, en: p2_321.data.playEnabled,
      timer: p2_321._gateTimer, sig: p2_321._gateSignals,
      reason: p2_321._gateReason, src: a2_321 && a2_321.src }))
  p2_321.onUnload()

  // T-6 / T-15：无意图超时只放行不播；晚到进度单向回 ready（startTime before src）
  const g3_321 = defer321()
  api.getBookDetail = bookDetail321
  api.getProgress = () => g3_321.promise
  reportCalls321 = []
  const p3_321 = newReader()
  await p3_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a3_321 = p3_321._audio
  p3_321._onGateTimeout()
  check('批321 T-6 无排队意图超时：degraded 可点、不主动播、不强制 progressSettled',
    p3_321.data.gateState === 'degraded' && p3_321.data.playEnabled === true &&
      p3_321.data.gateHint.indexOf('准备较慢') === 0 &&
      p3_321._gateDegradedPlayable === true && p3_321._gateTimer === null &&
      a3_321.playCalls === 0 && p3_321._wantPlay === false &&
      p3_321._progressSettled === false && reportCalls321.length === 0,
    JSON.stringify({ st: p3_321.data.gateState, hint: p3_321.data.gateHint,
      playable: p3_321._gateDegradedPlayable, plays: a3_321.playCalls,
      want: p3_321._wantPlay, settled: p3_321._progressSettled,
      reports: reportCalls321.length }))
  const dl3 = p3_321._gateDeadline
  p3_321.onHide(); p3_321.onShow()
  check('批321 T-4c 超时 degraded 后 onHide/onShow 不回 loading/不重排计时',
    p3_321.data.gateState === 'degraded' && p3_321._gateTimer === null &&
      p3_321._gateDeadline === dl3,
    JSON.stringify({ st: p3_321.data.gateState, timer: p3_321._gateTimer }))
  g3_321.resolve({ coverage_percent: 10, finished: false, last_position: 62, resume_position: 62 })
  await tick(); await tick(); await tick()
  check('批321 T-15 degraded 未点击+进度晚到：单向回 ready、startTime=62 before src、不预 seek',
    p3_321.data.gateState === 'ready' && p3_321.data.playEnabled === true &&
      p3_321.data.gateHint === '' && p3_321._gateTimer === null &&
      p3_321._resumeViaStartTime === true && a3_321.startTime === 62 &&
      a3_321.srcStartTime === 62 && a3_321.seekCalls.length === 0 &&
      p3_321.data.lastPosition === 62,
    JSON.stringify({ st: p3_321.data.gateState, hint: p3_321.data.gateHint,
      via: p3_321._resumeViaStartTime, stt: a3_321.startTime,
      srcSt: a3_321.srcStartTime, seeks: a3_321.seekCalls,
      lp: p3_321.data.lastPosition }))
  p3_321.onUnload()

  // T-3b / T-6b / T-5：灰态首击排队 → 超时 flush 兑现首击 → 晚到进度选项 A
  const g4_321 = defer321()
  api.getBookDetail = bookDetail321
  api.getProgress = () => g4_321.promise
  reportCalls321 = []
  clearToasts321()
  const p4_321 = newReader()
  await p4_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a4_321 = p4_321._audio
  p4_321.onTogglePlay()
  check('批321 T-3b 灰态点击（音频已建）：toast + deferred 排队，无 play/无 src/无基线',
    toast321.some((t) => t.indexOf('正在准备') !== -1) &&
      p4_321.data.playEnabled === false && p4_321._progressDeferredPlay === true &&
      p4_321._wantPlay === true && a4_321.playCalls === 0 && a4_321.src === '' &&
      reportCalls321.length === 0,
    JSON.stringify({ toast: toast321, deferred: p4_321._progressDeferredPlay,
      plays: a4_321.playCalls, src: a4_321.src, reports: reportCalls321.length }))
  p4_321._onGateTimeout()
  check('批321 T-6b 有排队意图超时：flush 自动起播（1 次 play）+加载 src+基线[0,0]',
    p4_321.data.gateState === 'degraded' && p4_321._gateDegradedPlayable === true &&
      a4_321.playCalls === 1 && p4_321._audioPendingUrl === '' &&
      a4_321.src.indexOf('/api/miniapp/books/31/audio') !== -1 &&
      p4_321._userStartedPlay === true && p4_321._progressSettled === false &&
      reportCalls321.length === 1 && reportCalls321[0].position === 0 &&
      reportCalls321[0].sessionStart === 0,
    JSON.stringify({ st: p4_321.data.gateState, plays: a4_321.playCalls,
      pending: p4_321._audioPendingUrl, started: p4_321._userStartedPlay,
      settled: p4_321._progressSettled, reports: reportCalls321 }))
  a4_321.emit('play')
  await tick()
  const callsAfterPlay4 = reportCalls321.length
  const sessionStart4 = p4_321._sessionStart
  clearToasts321()
  g4_321.resolve({ coverage_percent: 10, finished: false, last_position: 62, resume_position: 62 })
  await tick(); await tick(); await tick()
  check('批321 T-5 超时起播后晚到进度：写 lastPosition/seekMax、不拽头、不改起点、不重发基线、有提示',
    p4_321.data.lastPosition === 62 && p4_321.data.seekMax === 62 &&
      a4_321.seekCalls.length === 0 && p4_321._sessionStart === sessionStart4 &&
      reportCalls321.length === callsAfterPlay4 &&
      toast321.some((t) => t.indexOf('收听进度已同步') !== -1),
    JSON.stringify({ lp: p4_321.data.lastPosition, max: p4_321.data.seekMax,
      seeks: a4_321.seekCalls, sessionStart: p4_321._sessionStart,
      beforeStart: sessionStart4, calls: reportCalls321.length,
      beforeCalls: callsAfterPlay4, toast: toast321 }))
  p4_321.onUnload()

  // T-4a：只挂进度 → 超时后再点走旁路从 0 起播
  const g4c_321 = defer321()
  api.getBookDetail = bookDetail321
  api.getProgress = () => g4c_321.promise
  reportCalls321 = []
  const p4c_321 = newReader()
  await p4c_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a4c_321 = p4c_321._audio
  p4c_321._onGateTimeout()
  p4c_321.onTogglePlay()
  check('批321 T-4a 只挂进度超时后再点：旁路从 0 起播（play=1、基线[0,0]、无 startTime/seek）',
    p4c_321.data.gateState === 'degraded' && p4c_321.data.playEnabled === true &&
      a4c_321.playCalls === 1 && p4c_321._audioPendingUrl === '' &&
      a4c_321.srcStartTime === 0 && a4c_321.seekCalls.length === 0 &&
      p4c_321._gatePlayedBeforeProgress === true &&
      reportCalls321.length === 1 && reportCalls321[0].position === 0 &&
      reportCalls321[0].sessionStart === 0,
    JSON.stringify({ st: p4c_321.data.gateState, plays: a4c_321.playCalls,
      pending: p4c_321._audioPendingUrl, srcSt: a4c_321.srcStartTime,
      seeks: a4c_321.seekCalls, reports: reportCalls321 }))
  p4c_321.onUnload()

  // T-4b：挂详情无音频 → 超时点有 toast 保留 pendingTap → 依赖回来后自动起播
  const d5_321 = defer321()
  api.getBookDetail = () => d5_321.promise
  api.getProgress = progress0_321
  reportCalls321 = []
  clearToasts321()
  const p5_321 = newReader()
  await p5_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  p5_321._onGateTimeout()
  check('批321 T-4b 详情未回超时：degraded 可点且无音频不假装可播',
    p5_321.data.gateState === 'degraded' && p5_321.data.playEnabled === true &&
      p5_321._audio === null && p5_321._wantPlay === false,
    JSON.stringify({ st: p5_321.data.gateState, en: p5_321.data.playEnabled,
      audio: !!p5_321._audio, want: p5_321._wantPlay }))
  clearToasts321()
  p5_321.onTogglePlay()
  check('批321 T-4b 无音频 degraded 点击：toast + 保留 pendingTap 意图',
    toast321.some((t) => t.indexOf('正在准备播放器') !== -1) &&
      p5_321._pendingTapPlay === true && p5_321._wantPlay === true &&
      p5_321._audio === null,
    JSON.stringify({ toast: toast321, pending: p5_321._pendingTapPlay,
      want: p5_321._wantPlay, audio: !!p5_321._audio }))
  d5_321.resolve({ ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178 })
  await tick(); await tick(); await tick()
  await new Promise((r) => setTimeout(r, 180)); await tick(); await tick()
  const a5_321 = p5_321._audio
  check('批321 T-4b 依赖回来：pendingTap + 降级旁路自动加载 src 并起播',
    !!a5_321 && a5_321.playCalls >= 1 && p5_321._audioPendingUrl === '' &&
      a5_321.src.indexOf('/api/miniapp/books/31/audio') !== -1,
    JSON.stringify({ hasAudio: !!a5_321, plays: a5_321 && a5_321.playCalls,
      pending: p5_321._audioPendingUrl, src: a5_321 && a5_321.src }))
  p5_321.onUnload()

  // T-8：detail 信号漏口（无 bookId 入口 / 详情抛错但入口有 audio_url）
  api.getBookDetail = bookDetail321
  api.getProgress = progress0_321
  const p8a_321 = newReader()
  const book8a = encodeURIComponent(JSON.stringify({
    title: '遗留入口书', audio_url: '/api/miniapp/books/31/audio', audio_duration: 60,
  }))
  await p8a_321.onLoad({ book: book8a, child_id: '7' })
  await tick(); await tick(); await tick()
  check('批321 T-8 无 bookId 遗留入口（自带 audio_url）：不白等 5s，直接 ready',
    p8a_321.data.gateState === 'ready' && p8a_321.data.playEnabled === true &&
      p8a_321._gateTimer === null && p8a_321._gateReason === 'ok' &&
      p8a_321._gateSignals.detail === true && p8a_321._gateSignals.progress === true,
    JSON.stringify({ st: p8a_321.data.gateState, reason: p8a_321._gateReason,
      sig: p8a_321._gateSignals, timer: p8a_321._gateTimer }))
  p8a_321.onUnload()
  api.getBookDetail = async () => { throw new Error('详情失败') }
  const p8b_321 = newReader()
  const book8b = encodeURIComponent(JSON.stringify({
    id: 31, title: '兜底书', audio_url: '/api/miniapp/books/31/audio', audio_duration: 60,
  }))
  await p8b_321.onLoad({ book: book8b, book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  check('批321 T-8 详情抛错但入口有 audio_url：detail 仍算就绪，不白等 5s',
    p8b_321.data.gateState === 'ready' && p8b_321._gateTimer === null &&
      p8b_321._gateSignals.detail === true && p8b_321.data.playEnabled === true,
    JSON.stringify({ st: p8b_321.data.gateState, sig: p8b_321._gateSignals,
      timer: p8b_321._gateTimer }))
  p8b_321.onUnload()

  // T-8b：取票失败提前降级 error；T-8c：error 降级 + 音频存在点主键走 onRetry
  const origEnsure321 = mediaTicket.ensure
  const origGet321 = mediaTicket.get
  mediaTicket.clear()
  mediaTicket.ensure = () => Promise.reject(new Error('ticket fail'))
  mediaTicket.get = () => ''
  api.getBookDetail = bookDetail321
  api.getProgress = progress0_321
  const p8c_321 = newReader()
  await p8c_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  check('批321 T-8b 取票失败提前降级：degraded(error)、可点、canRetry 出口、gateHint 让位',
    p8c_321.data.gateState === 'degraded' && p8c_321._gateReason === 'error' &&
      p8c_321.data.playEnabled === true && p8c_321.data.canRetry === true &&
      p8c_321.data.playState === 'error' && p8c_321.data.gateHint === '' &&
      p8c_321._gateDegradedPlayable === false && p8c_321._gateTimer === null,
    JSON.stringify({ st: p8c_321.data.gateState, reason: p8c_321._gateReason,
      en: p8c_321.data.playEnabled, retry: p8c_321.data.canRetry,
      ps: p8c_321.data.playState, hint: p8c_321.data.gateHint,
      playable: p8c_321._gateDegradedPlayable }))
  p8c_321.onUnload()
  mediaTicket.ensure = origEnsure321
  mediaTicket.get = origGet321
  mediaTicket.clear()
  await mediaTicket.ensure(true)
  api.getBookDetail = bookDetail321
  api.getProgress = progress0_321
  reportCalls321 = []
  const p8d_321 = newReader()
  await p8d_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  p8d_321.setData({ gateState: 'degraded', playState: 'error', canRetry: true, anomalyMsg: '播放失败' })
  p8d_321._gateReleased = true
  p8d_321._gateDegradedPlayable = false
  clearToasts321()
  p8d_321.onTogglePlay()
  check('批321 T-8c 错误降级+音频存在点主键：toast + 走 onRetry，不静默 defer',
    toast321.some((t) => t.indexOf('播放异常') !== -1) &&
      p8d_321._progressDeferredPlay === false && p8d_321.data.playState === 'idle' &&
      p8d_321.data.audioLoading === true && p8d_321._retryResumePos != null,
    JSON.stringify({ toast: toast321, deferred: p8d_321._progressDeferredPlay,
      ps: p8d_321.data.playState, loading: p8d_321.data.audioLoading,
      retryPos: p8d_321._retryResumePos }))
  await tick(); await tick(); await tick()
  p8d_321.onUnload()

  // 复审 P1：ready 后播放中真实 onError（gate 已释放、_gateError no-op）→ 点主键仍走 onRetry
  const p8e_321 = newReader()
  await p8e_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a8e = p8e_321._audio
  a8e.emit('error')
  await tick()
  const playsBefore8e = a8e.playCalls
  const readyErrorState = p8e_321.data.gateState === 'ready' &&
    p8e_321.data.playState === 'error' && p8e_321.data.canRetry === true
  clearToasts321()
  p8e_321.onTogglePlay()
  check('批321 复审P1 ready 后 onError 点主键：toast + onRetry（不直接 play/不静默 defer）',
    readyErrorState && toast321.some((t) => t.indexOf('播放异常') !== -1) &&
      p8e_321.data.playState === 'idle' && p8e_321._progressDeferredPlay === false &&
      p8e_321._retryResumePos != null && a8e.playCalls === playsBefore8e,
    JSON.stringify({ readyError: readyErrorState, toast: toast321,
      ps: p8e_321.data.playState, deferred: p8e_321._progressDeferredPlay,
      retryPos: p8e_321._retryResumePos, plays: a8e.playCalls, before: playsBefore8e }))
  await tick(); await tick(); await tick()
  p8e_321.onUnload()

  // T-7：定时器唯一（重试/重建/切倍速/重复信号不重排）
  const g7_321 = defer321()
  api.getBookDetail = bookDetail321
  api.getProgress = () => g7_321.promise
  const p7_321 = newReader()
  await p7_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const timer7 = p7_321._gateTimer
  const deadline7 = p7_321._gateDeadline
  await p7_321.loadDetailAndInit({ retry: true })
  p7_321._initAudio()
  p7_321.onSpeedTap({ currentTarget: { dataset: { rate: 2 } } })
  p7_321._gateSignal('detail', true)
  check('批321 T-7 重试/重建/切倍速/重复信号不重排定时器、不改 gateState',
    p7_321._gateTimer === timer7 && p7_321._gateDeadline === deadline7 &&
      p7_321.data.gateState === 'loading' && !!timer7,
    JSON.stringify({ sameTimer: p7_321._gateTimer === timer7,
      sameDl: p7_321._gateDeadline === deadline7,
      st: p7_321.data.gateState, timer: !!timer7 }))
  p7_321.onUnload()

  // T-9 / T-16：重建保留降级标志 + 两处旁路入口同构
  const g9a_321 = defer321()
  api.getBookDetail = bookDetail321
  api.getProgress = () => g9a_321.promise
  const p9a_321 = newReader()
  await p9a_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  p9a_321._onGateTimeout()
  const old9a = p9a_321._audio
  p9a_321._initAudio()
  const new9a = p9a_321._audio
  check('批321 T-9 重建后降级标志保留、gateState 不回 loading、pendingUrl 重新登记',
    new9a !== old9a && p9a_321._gateDegradedPlayable === true &&
      p9a_321.data.gateState === 'degraded' && p9a_321._audioPendingUrl !== '' &&
      p9a_321._gateTimer === null,
    JSON.stringify({ changed: new9a !== old9a, playable: p9a_321._gateDegradedPlayable,
      st: p9a_321.data.gateState, pending: p9a_321._audioPendingUrl }))
  p9a_321._startAudioPlay(new9a)
  check('批321 T-16a 旁路入口 _startAudioPlay：清 pendingUrl、加载 src、起播且同栈置 userStartedPlay',
    new9a.playCalls === 1 && p9a_321._audioPendingUrl === '' &&
      new9a.src.indexOf('/api/miniapp/books/31/audio') !== -1 &&
      p9a_321._userStartedPlay === true,
    JSON.stringify({ plays: new9a.playCalls, pending: p9a_321._audioPendingUrl,
      src: new9a.src, started: p9a_321._userStartedPlay }))
  p9a_321.onUnload()
  const g9b_321 = defer321()
  api.getProgress = () => g9b_321.promise
  const p9b_321 = newReader()
  await p9b_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  p9b_321._onGateTimeout()
  const a9b_321 = p9b_321._audio
  p9b_321._wantPlay = true
  p9b_321._playWhenBaselineReady(a9b_321, 0)
  check('批321 T-16b 旁路入口 _playWhenBaselineReady：同样清 pendingUrl 并起播',
    a9b_321.playCalls === 1 && p9b_321._audioPendingUrl === '' &&
      a9b_321.src.indexOf('/api/miniapp/books/31/audio') !== -1 &&
      p9b_321._userStartedPlay === true,
    JSON.stringify({ plays: a9b_321.playCalls, pending: p9b_321._audioPendingUrl,
      src: a9b_321.src, started: p9b_321._userStartedPlay }))
  p9b_321.onUnload()

  // T-10 / T-14：播放中不回灰 + ready 下假播放看门狗仍挂
  api.getBookDetail = bookDetail321
  api.getProgress = progress0_321
  reportCalls321 = []
  const p10_321 = newReader()
  await p10_321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a10_321 = p10_321._audio
  p10_321.onTogglePlay()
  await tick(); await tick()
  a10_321.currentTime = 1
  a10_321.emit('play')
  check('批321 T-14 ready 态起播后仍挂 3s 假播放看门狗',
    p10_321.data.gateState === 'ready' && !!p10_321._playStallTimer,
    JSON.stringify({ st: p10_321.data.gateState, stall: !!p10_321._playStallTimer }))
  a10_321.currentTime = 2
  a10_321.emit('timeupdate')
  p10_321.onTogglePlay()
  await tick()
  p10_321.onTogglePlay()
  await tick(); await tick()
  const states10 = [p10_321.data.gateState, p10_321.data.playEnabled]
  p10_321._initAudio()
  await tick()
  states10.push(p10_321.data.gateState, p10_321.data.playEnabled)
  check('批321 T-10 ready 起播→暂停→继续→重建：gateState 全程 ready/可点不回 loading',
    states10.join(',') === 'ready,true,ready,true' && p10_321._gateTimer === null,
    JSON.stringify({ states: states10, timer: p10_321._gateTimer }))
  p10_321.onUnload()

  // T-12：iOS 不启用 gate（行为等价）
  api.getBookDetail = bookDetail321
  api.getProgress = async () => ({
    coverage_percent: 10, finished: false, last_position: 30, resume_position: 30,
  })
  reportCalls321 = []
  const pIos321 = newIosReader()
  await pIos321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aIos321 = pIos321._audio
  check('批321 T-12 iOS 不启用 gate：初始 ready/可点、无定时器/旁路、src 仍按原路径设置',
    pIos321.data.gateState === 'ready' && pIos321.data.playEnabled === true &&
      pIos321._gateTimer === null && pIos321._gateDegradedPlayable === false &&
      pIos321._gateSignals.detail === true && pIos321._gateSignals.audio === true &&
      pIos321._audioPendingUrl === '' && !!aIos321 &&
      aIos321.src.indexOf('/api/miniapp/books/31/audio') !== -1,
    JSON.stringify({ st: pIos321.data.gateState, en: pIos321.data.playEnabled,
      timer: pIos321._gateTimer, playable: pIos321._gateDegradedPlayable,
      sig: pIos321._gateSignals, src: aIos321 && aIos321.src }))
  const playsIos321 = aIos321 ? aIos321.playCalls : -1
  aIos321.emit('canplay')
  await tick()
  pIos321.onTogglePlay()
  await tick(); await tick()
  check('批321 T-12 iOS 点击播放仍走原路径（同栈 play，无新增等待）',
    !!aIos321 && aIos321.playCalls === playsIos321 + 1,
    JSON.stringify({ before: playsIos321, after: aIos321 && aIos321.playCalls }))
  pIos321.onUnload()

  // T-4d：演示只读——progress 直接视为就绪，不空等 5s
  store311.demo_mode = true
  const gDemo321 = defer321()
  api.getBookDetail = bookDetail321
  api.getProgress = () => gDemo321.promise
  const pDemo321 = newReader()
  await pDemo321.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aDemo321 = pDemo321._audio
  check('批321 T-4d 演示只读：progress 直接就绪不空等 5s，reason=demo',
    pDemo321.data.gateState === 'ready' && pDemo321.data.playEnabled === true &&
      pDemo321._gateReason === 'demo' && pDemo321._gateSignals.progress === true &&
      pDemo321._gateTimer === null && !!aDemo321 &&
      aDemo321.src.indexOf('/api/miniapp/books/31/audio') !== -1,
    JSON.stringify({ st: pDemo321.data.gateState, reason: pDemo321._gateReason,
      sig: pDemo321._gateSignals, timer: pDemo321._gateTimer,
      src: aDemo321 && aDemo321.src }))
  pDemo321.onUnload()
  delete store311.demo_mode

  // 批 322（2026-12-29）：iOS 长音频续播「进度条冻结」P0（修复前 RED-NOW 必红）
  // 根因：_applyResume 的 deferSeek 分支不写 _lastResumeSeekAt，而 onTimeUpdate 守卫把
  // 「无时间戳」当永久等待（!this._lastResumeSeekAt → return）→ 音频从 0 播时 UI 全冻结。
  // 修法边界：起播前无播放意图仍忽略早到 tick（318k iosFake）；已发 seek 保留 2.5s 验证窗口；
  // 无 seek 在途且已请求播放时按既有 giveup 语义立即收口，UI 跟随真实 currentTime。
  const saved322 = {
    bookDetail: api.getBookDetail,
    progress: api.getProgress,
    report: api.reportProgress,
    toast: global.wx.showToast,
  }
  const LONG_TOTAL_322 = 600
  const RESUME_AT_322 = 400
  const reports322 = []
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: LONG_TOTAL_322,
  })
  api.getProgress = async () => ({
    coverage_percent: 60, finished: false,
    last_position: RESUME_AT_322, resume_position: RESUME_AT_322,
  })
  api.reportProgress = async (childId, bookId, position, sessionStart) => {
    reports322.push({ position, sessionStart })
    return { coverage_percent: 0, finished: false }
  }
  global.wx.showToast = () => {}
  delete store311.demo_mode
  mediaTicket.clear()
  await mediaTicket.ensure(true)

  const p322 = newIosReader()
  await p322.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a322 = p322._audio
  check('[P0-前置] iOS 长音频进页：startTime=400 先于 src，不 seek、不建 deferSeek/守卫目标',
    !!a322 && a322.startTime === RESUME_AT_322 && a322.srcStartTime === RESUME_AT_322 &&
      a322.seekCalls.length === 0 && p322._iosStartAt === RESUME_AT_322 &&
      p322._resumeTarget === null && p322._resumeApplied === true &&
      p322.data.seekValue === RESUME_AT_322 && p322.data.duration === LONG_TOTAL_322,
    JSON.stringify({
      st: a322 && a322.startTime, srcSt: a322 && a322.srcStartTime,
      seeks: a322 && a322.seekCalls, iosStartAt: p322._iosStartAt,
      resumeTarget: p322._resumeTarget, applied: p322._resumeApplied,
      seekValue: p322.data.seekValue, duration: p322.data.duration,
    }))

  p322.onTogglePlay()
  await tick()
  a322.currentTime = RESUME_AT_322 + 0.3
  a322.emit('play')
  a322.emit('timeupdate')
  await tick()
  a322.currentTime = RESUME_AT_322 + 2
  a322.emit('timeupdate')
  await tick()
  check('批324 iOS 长音频：首拍 cur≈400 确认落位（sessionStart=400/UI 如实跟随/无 seek 无冻结）',
    p322._sessionStart === 400 && p322._iosStartAt === 0 && p322._iosStartVerified === true &&
      p322.data.currentTime === 402 && p322.data.playState !== 'error' &&
      a322.seekCalls.length === 0,
    JSON.stringify({
      s: p322._sessionStart, startAt: p322._iosStartAt,
      verified: p322._iosStartVerified, ui: p322.data.currentTime,
      state: p322.data.playState, seeks: a322.seekCalls,
    }))

  check('[LOCK] 续播过程不得把 [0,400] 未听区报成覆盖（不虚报进度）',
    reports322.every((r) => r.position <= (Number(r.sessionStart) || 0) + 5),
    JSON.stringify({ reports: reports322, sessionStart: p322._sessionStart }))
  p322.onUnload()

  // 短音频对照：36s 书续播 30，同样 startTime-before-src，首拍跟真实位置
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 36,
  })
  api.getProgress = async () => ({
    coverage_percent: 80, finished: false, last_position: 30, resume_position: 30,
  })
  reports322.length = 0
  const pShort322 = newIosReader()
  await pShort322.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const aShort322 = pShort322._audio
  pShort322.onTogglePlay()
  await tick()
  aShort322.currentTime = 30.2
  aShort322.emit('play')
  aShort322.emit('timeupdate')
  await tick()
  check('[LOCK] 短音频对照：src 前 startTime=30 建立、落位后清 0、首拍 30.2 UI 跟随且无 seek',
    aShort322.startTime === 0 && aShort322.srcStartTime === 30 &&
      aShort322.seekCalls.length === 0 && pShort322._sessionStart === 30 &&
      Math.abs(pShort322.data.currentTime - 30.2) < 0.01,
    JSON.stringify({
      st: aShort322.startTime, srcSt: aShort322.srcStartTime,
      seeks: aShort322.seekCalls, s: pShort322._sessionStart,
      ui: pShort322.data.currentTime,
    }))
  pShort322.onUnload()

  api.getBookDetail = saved322.bookDetail
  api.getProgress = saved322.progress
  api.reportProgress = saved322.report
  global.wx.showToast = saved322.toast


  // ===== 批 328（S821）：已听区间自由回拖 + 静音落位确认 + 松手必播 + 完播拖末尾 =====
  const saved328 = {
    bookDetail: api.getBookDetail,
    progress: api.getProgress,
    report: api.reportProgress,
  }
  api.getBookDetail = async () => ({
    ...detail, audio_url: '/api/miniapp/books/31/audio', audio_duration: 178,
  })
  api.getProgress = async () => ({
    coverage_percent: 56.2, coverage_seconds: 100, finished: false,
    last_position: 100, resume_position: 100,
  })
  api.reportProgress = async () => ({ coverage_percent: 56.2, finished: false })

  // ① 拖前暂停也必须松手必播；落位期静音 loading，真实 currentTime 确认后才恢复音量/播放
  const p328 = newReader()
  await p328.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328 = p328._audio
  a328.currentTime = 100
  a328.emit('timeupdate')
  p328._seekLandingSeekDelays = [30, 60]
  p328._seekLandingTimeoutMs = 400
  a328.dropSeek = true
  a328.seekCalls.length = 0
  a328.playCalls = 0
  const lp328 = p328.data.lastPosition
  const cov328 = p328.data.coveragePercent
  const max328 = p328.data.seekMax
  const traceStart328 = traceRequests.length
  p328.onSeekChanging({ detail: { value: 40 } })
  p328.onSeekChange({ detail: { value: 40 } })
  check('批328 松手进入落位等待：静音 volume=0/加载中/拖前暂停不放音/已发 seek',
    !!p328._seekLanding && p328._seekLanding.target === 40 &&
      a328.volume === 0 && p328.data.audioLoading === true &&
      p328.data.playState === 'loading' && p328.data.playing === false &&
      a328.seekCalls.indexOf(40) !== -1,
    JSON.stringify({ landing: p328._seekLanding && p328._seekLanding.target,
      vol: a328.volume, loading: p328.data.audioLoading, st: p328.data.playState,
      playing: p328.data.playing, seeks: a328.seekCalls }))
  a328.currentTime = 40
  a328.emit('timeupdate')
  await tick(); await tick()
  check('批328 真实 currentTime 落位后：恢复音量自动播放（拖前暂停也播）',
    p328._seekLanding === null && a328.volume === 1 && p328.data.audioLoading === false &&
      p328.data.playing === true && p328.data.playState === 'playing' &&
      p328.data.currentTime === 40 && a328.playCalls >= 1 && p328._wantPlay === true,
    JSON.stringify({ landing: !!p328._seekLanding, vol: a328.volume,
      loading: p328.data.audioLoading, playing: p328.data.playing,
      st: p328.data.playState, cur: p328.data.currentTime, plays: a328.playCalls }))
  check('批328 [LOCK] 回拖不改进度账（lastPosition/coveragePercent/seekMax 不变）',
    p328.data.lastPosition === lp328 && p328.data.coveragePercent === cov328 &&
      p328.data.seekMax === max328,
    JSON.stringify({ lp: p328.data.lastPosition, cov: p328.data.coveragePercent,
      max: p328.data.seekMax, before: { lp: lp328, cov: cov328, max: max328 } }))
  if (p328._trace) p328._trace.flushNow()
  const tags328 = []
  traceRequests.slice(traceStart328).forEach((r) => {
    ;((r.data && r.data.events) || []).forEach((e) => tags328.push(e.tag))
  })
  check('批328 诊断事件落批：seek-commit/seek-loading/seek-landed',
    tags328.indexOf('seek-commit') !== -1 && tags328.indexOf('seek-loading') !== -1 &&
      tags328.indexOf('seek-landed') !== -1,
    JSON.stringify(tags328.filter((t) => String(t).indexOf('seek') === 0)))
  p328.onUnload()

  // ①b 异步 seek（真实回调路径）：静音起播 onPlay 先到不误判，onSeeked 真实落位后才放音
  const p328a = newReader()
  await p328a.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328a = p328a._audio
  a328a.currentTime = 100
  a328a.emit('timeupdate')
  a328a.seekAsync = true
  a328a.seekDelayMs = 20
  a328a.seekCalls.length = 0
  a328a.playCalls = 0
  p328a._seekLandingTimeoutMs = 400
  p328a.onSeekChange({ detail: { value: 40 } })
  a328a.emit('play') // 模拟静音起播 onPlay 先到（此时 cur 仍 100）
  check('批328 异步落位中 onPlay 先到：不提前判成功、保持静音 loading',
    !!p328a._seekLanding && a328a.volume === 0 &&
      p328a.data.playState === 'loading' && p328a.data.playing === false &&
      p328a.data.audioLoading === true,
    JSON.stringify({ landing: !!p328a._seekLanding, vol: a328a.volume,
      st: p328a.data.playState, playing: p328a.data.playing,
      loading: p328a.data.audioLoading }))
  await sleep(35)
  await tick(); await tick()
  check('批328 异步 onSeeked 真实落位到 40：恢复音量并播放',
    p328a._seekLanding === null && a328a.volume === 1 &&
      p328a.data.playing === true && p328a.data.playState === 'playing' &&
      p328a.data.currentTime === 40 && a328a.playCalls >= 1 &&
      a328a.seekCalls.indexOf(40) !== -1,
    JSON.stringify({ landing: !!p328a._seekLanding, vol: a328a.volume,
      playing: p328a.data.playing, st: p328a.data.playState,
      cur: p328a.data.currentTime, plays: a328a.playCalls, seeks: a328a.seekCalls }))
  p328a.onUnload()

  // ② seek 被吞/未落位 → 超时报错保留目标 → 重试从同一目标重新落位并播放
  const p328t = newReader()
  await p328t.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328t = p328t._audio
  a328t.currentTime = 100
  a328t.emit('timeupdate')
  a328t.dropSeek = true
  p328t._seekLandingSeekDelays = []
  p328t._seekLandingTimeoutMs = 15
  a328t.playCalls = 0
  a328t.pauseCalls = 0
  a328t.seekCalls.length = 0
  p328t.onSeekChange({ detail: { value: 40 } })
  await sleep(40)
  check('批328 落位超时：明确报错+可重试+保留目标+恢复音量',
    p328t._seekLanding === null && p328t.data.playState === 'error' &&
      p328t.data.canRetry === true && p328t.data.audioLoading === false &&
      p328t.data.anomalyMsg.indexOf('定位失败') !== -1 && a328t.volume === 1 &&
      p328t._retryResumePos === 40 && p328t._seekLandingRetryTarget === 40 &&
      p328t.data.currentTime === 40 && a328t.pauseCalls >= 1,
    JSON.stringify({ st: p328t.data.playState, retry: p328t.data.canRetry,
      msg: p328t.data.anomalyMsg, vol: a328t.volume, retryPos: p328t._retryResumePos,
      target: p328t._seekLandingRetryTarget, cur: p328t.data.currentTime }))
  a328t.dropSeek = false
  a328t.seekCalls.length = 0
  p328t.onRetry()
  await tick(); await tick()
  check('批328 超时后点重试：从同一目标重走落位并自动播放（不静默从头）',
    p328t._seekLanding === null && p328t.data.playState === 'playing' &&
      p328t.data.playing === true && p328t.data.currentTime === 40 &&
      a328t.volume === 1 && a328t.seekCalls.indexOf(40) !== -1 &&
      p328t._seekLandingRetryTarget === null,
    JSON.stringify({ st: p328t.data.playState, playing: p328t.data.playing,
      cur: p328t.data.currentTime, vol: a328t.volume, seeks: a328t.seekCalls,
      retry: p328t._seekLandingRetryTarget }))
  p328t.onUnload()

  // ③ 已完播书：_seekLimit 放开到整本时长；拖到末尾进 ended 且不调用 play
  api.getProgress = async () => ({
    coverage_percent: 96, coverage_seconds: 171, finished: true,
    last_position: 171, resume_position: 171,
  })
  const p328e = newReader()
  await p328e.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328e = p328e._audio
  const lpE = p328e.data.lastPosition
  const covE = p328e.data.coveragePercent
  check('批328 已完播书可拖上限放开到整本时长且 seekMax 到位',
    p328e._seekLimit() === 178 && p328e.data.seekEnabled === true &&
      p328e.data.seekMax === 178,
    JSON.stringify({ limit: p328e._seekLimit(), enabled: p328e.data.seekEnabled,
      max: p328e.data.seekMax }))
  a328e.playCalls = 0
  a328e.pauseCalls = 0
  p328e.onSeekChanging({ detail: { value: 999 } })
  p328e.onSeekChange({ detail: { value: 999 } })
  await tick(); await tick()
  check('批328 已完播书拖到末尾：进完播态、不调用 play、不卡死、进度账不变',
    p328e._seekLanding === null && p328e.data.playState === 'ended' &&
      p328e.data.playing === false && p328e.data.audioLoading === false &&
      p328e.data.currentTime === 178 && a328e.playCalls === 0 &&
      a328e.volume === 1 && p328e.data.lastPosition === lpE &&
      p328e.data.coveragePercent === covE,
    JSON.stringify({ landing: !!p328e._seekLanding, st: p328e.data.playState,
      playing: p328e.data.playing, cur: p328e.data.currentTime,
      plays: a328e.playCalls, vol: a328e.volume, lp: p328e.data.lastPosition,
      cov: p328e.data.coveragePercent }))
  a328e.seekCalls.length = 0
  p328e.onSeekChange({ detail: { value: 30 } })
  await tick(); await tick()
  check('批328 完播态回拖 30s：重新落位并播放（不困在 ended）',
    p328e._seekLanding === null && p328e.data.playState === 'playing' &&
      p328e.data.playing === true && p328e.data.currentTime === 30 &&
      a328e.volume === 1 && a328e.seekCalls.indexOf(30) !== -1 &&
      a328e.playCalls >= 1,
    JSON.stringify({ st: p328e.data.playState, playing: p328e.data.playing,
      cur: p328e.data.currentTime, vol: a328e.volume, seeks: a328e.seekCalls,
      plays: a328e.playCalls }))
  p328e.onUnload()

  // ④ 落位期切后台 onHide：清定时器/恢复音量/停 loading，不残留 error
  api.getProgress = async () => ({
    coverage_percent: 56.2, coverage_seconds: 100, finished: false,
    last_position: 100, resume_position: 100,
  })
  const p328h = newReader()
  await p328h.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328h = p328h._audio
  a328h.currentTime = 100
  a328h.emit('timeupdate')
  a328h.dropSeek = true
  p328h._seekLandingSeekDelays = [20]
  p328h._seekLandingTimeoutMs = 50
  p328h.onSeekChange({ detail: { value: 40 } })
  const midH = !!p328h._seekLanding && a328h.volume === 0
  p328h.onHide()
  await sleep(70)
  check('批328 落位期切后台：清定时器/恢复音量/停 loading 且不残留超时报错',
    midH && p328h._seekLanding === null && a328h.volume === 1 &&
      p328h.data.audioLoading === false && p328h.data.playState === 'paused' &&
      p328h.data.playing === false,
    JSON.stringify({ mid: midH, landing: !!p328h._seekLanding, vol: a328h.volume,
      loading: p328h.data.audioLoading, st: p328h.data.playState }))
  p328h.onUnload()

  // ⑤ 落位期系统 pause 事件（来电/锁屏）：取消落位、恢复音量、不误报超时
  const p328p = newReader()
  await p328p.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328p = p328p._audio
  a328p.currentTime = 100
  a328p.emit('timeupdate')
  a328p.dropSeek = true
  p328p._seekLandingSeekDelays = []
  p328p._seekLandingTimeoutMs = 50
  p328p.onSeekChange({ detail: { value: 40 } })
  p328p._ignorePauseUntil = 0
  a328p.emit('pause')
  await sleep(70)
  check('批328 落位期系统暂停：取消落位/恢复音量/进入 paused 不误报超时',
    p328p._seekLanding === null && a328p.volume === 1 &&
      p328p.data.audioLoading === false && p328p.data.playState === 'paused' &&
      p328p.data.canRetry === false && p328p.data.playing === false,
    JSON.stringify({ landing: !!p328p._seekLanding, vol: a328p.volume,
      loading: p328p.data.audioLoading, st: p328p.data.playState,
      retry: p328p.data.canRetry }))
  p328p.onUnload()

  // ⑥ iOS 路径：拖动取消初始续播等待并走独立落位等待器，确认后恢复音量播放
  const p328i = newIosReader()
  await p328i.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328i = p328i._audio
  a328i.emit('canplay')
  a328i.seekCalls.length = 0
  a328i.playCalls = 0
  p328i._seekLandingSeekDelays = [10, 20]
  p328i.onSeekChanging({ detail: { value: 40 } })
  p328i.onSeekChange({ detail: { value: 40 } })
  check('批328 iOS 暂停态拖动：先静音起播、不先发 paused seek（避免假 seeked）',
    !!p328i._seekLanding && p328i._seekLanding.deferSeek === true &&
      p328i._seekLanding.seekStarted === false && a328i.volume === 0 &&
      a328i.seekCalls.length === 0,
    JSON.stringify({ landing: !!p328i._seekLanding,
      defer: p328i._seekLanding && p328i._seekLanding.deferSeek,
      started: p328i._seekLanding && p328i._seekLanding.seekStarted,
      vol: a328i.volume, seeks: a328i.seekCalls }))
  a328i.emit('play')
  await sleep(30); await tick(); await tick()
  check('批328 iOS：onPlay 后才 seek 落位→恢复音量播放',
    p328i._seekLanding === null && p328i._iosStartAt === 0 &&
      p328i._iosResumeWaiting === false && a328i.volume === 1 &&
      p328i.data.playState === 'playing' && p328i.data.playing === true &&
      p328i.data.currentTime === 40 && a328i.playCalls >= 1 &&
      a328i.seekCalls.indexOf(40) !== -1,
    JSON.stringify({ landing: !!p328i._seekLanding, iosStart: p328i._iosStartAt,
      wait: p328i._iosResumeWaiting, vol: a328i.volume, st: p328i.data.playState,
      playing: p328i.data.playing, cur: p328i.data.currentTime,
      plays: a328i.playCalls, seeks: a328i.seekCalls }))
  p328i.onUnload()

  // ⑥b iOS 从播放态拖动：拖动期保持静音续播（不暂停），松手直接 seek 避免假 seeked
  const p328ip = newIosReader()
  await p328ip.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328ip = p328ip._audio
  a328ip.emit('canplay')
  a328ip.currentTime = 100
  a328ip.emit('timeupdate')
  a328ip.emit('play')
  a328ip.seekCalls.length = 0
  a328ip.pauseCalls = 0
  a328ip.playCalls = 0
  p328ip.onSeekChanging({ detail: { value: 60 } })
  p328ip.onSeekChange({ detail: { value: 60 } })
  await tick(); await tick()
  check('批328 iOS 播放态拖动：不暂停、静音续播、松手直接落位恢复音量',
    p328ip._seekLanding === null && a328ip.pauseCalls === 0 &&
      a328ip.volume === 1 && p328ip.data.playState === 'playing' &&
      p328ip.data.playing === true && p328ip.data.currentTime === 60 &&
      a328ip.seekCalls.indexOf(60) !== -1 && a328ip.playCalls >= 1,
    JSON.stringify({ landing: !!p328ip._seekLanding, pause: a328ip.pauseCalls,
      vol: a328ip.volume, st: p328ip.data.playState, playing: p328ip.data.playing,
      cur: p328ip.data.currentTime, seeks: a328ip.seekCalls, plays: a328ip.playCalls }))
  p328ip.onUnload()

  // ⑥c iOS 播放态拖动中切后台：取消拖动并暂停、恢复音量，不留后台乱播/假播放态
  const p328ih = newIosReader()
  await p328ih.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328ih = p328ih._audio
  a328ih.emit('canplay')
  a328ih.currentTime = 100
  a328ih.emit('timeupdate')
  a328ih.emit('play')
  a328ih.pauseCalls = 0
  p328ih.onSeekChanging({ detail: { value: 70 } })
  const midDragH = p328ih._dragging === true && a328ih.volume === 0 && a328ih.pauseCalls === 0
  p328ih.onHide()
  check('批328 iOS 播放态拖动中切后台：取消拖动并暂停/恢复音量/退出播放态，不留后台乱播',
    midDragH && p328ih._dragging === false && p328ih._seekLanding === null &&
      a328ih.volume === 1 && a328ih.pauseCalls >= 1 && p328ih._wantPlay === false &&
      p328ih.data.playState === 'paused' && p328ih.data.playing === false,
    JSON.stringify({ mid: midDragH, dragging: p328ih._dragging, vol: a328ih.volume,
      pause: a328ih.pauseCalls, want: p328ih._wantPlay,
      st: p328ih.data.playState, playing: p328ih.data.playing }))
  p328ih.onUnload()

  // ⑦ 鸿蒙平台判定走非 iOS 路径同样可回拖并正确落位
  const newOhosReader = loadReaderForPlatform('ohos')
  const p328o = newOhosReader()
  await p328o.onLoad({ book_id: '31', child_id: '7' })
  await tick(); await tick(); await tick()
  const a328o = p328o._audio
  a328o.currentTime = 100
  a328o.emit('timeupdate')
  a328o.seekCalls.length = 0
  a328o.playCalls = 0
  p328o.onSeekChanging({ detail: { value: 30 } })
  p328o.onSeekChange({ detail: { value: 30 } })
  await tick(); await tick()
  check('批328 鸿蒙（非 iOS 路径）：可回拖并落位播放',
    p328o._seekLanding === null && a328o.volume === 1 &&
      p328o.data.playing === true && p328o.data.currentTime === 30 &&
      p328o.data.playState === 'playing' && a328o.seekCalls.indexOf(30) !== -1 &&
      a328o.playCalls >= 1,
    JSON.stringify({ landing: !!p328o._seekLanding, vol: a328o.volume,
      playing: p328o.data.playing, cur: p328o.data.currentTime,
      st: p328o.data.playState, seeks: a328o.seekCalls, plays: a328o.playCalls }))
  p328o.onUnload()

  api.getBookDetail = saved328.bookDetail
  api.getProgress = saved328.progress
  api.reportProgress = saved328.report

  global.wx.showToast = origToast321
  guestMod311.clear()

  global.wx.getStorageSync = saved311.getStorageSync
  global.wx.setStorageSync = saved311.setStorageSync
  global.wx.removeStorageSync = saved311.removeStorageSync
  global.wx.navigateTo = saved311.navigateTo
  global.wx.redirectTo = saved311.redirectTo
  global.wx.reLaunch = saved311.reLaunch
  global.getCurrentPages = saved311.getCurrentPages
  global.getApp = saved311.getApp

  if (failures.length) {
    console.log(`\nFAIL: ${failures.length} 项行为断言未通过`)
    failures.forEach((f) => console.log(`  - ${f}`))
    process.exit(1)
  }
  console.log('\nPASS: 小程序工具层行为自检全绿（withHeaders / listMeta / onImgError / reader 播放器 / 续播竞态 / B7–B10 竞态）✓')
})()
