// pages/reading-pkg/book-detail/book-detail.js — 详情 v5：决策页（真实借阅状态 + 简介 + 状态化按钮）
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const guest = require('../../../utils/guest')
const { loadConfigs, getConfigs, configsFailed } = require('../../../utils/configs')
const media = require('../../../utils/media')
const img = require('../../../utils/img')
const { dueText: formatDue } = require('../../../utils/dueText')
const { isDemoScope, demoText } = require('../../../utils/errors')
const audioGate = require('../../../utils/audio-gate')
const share = require('../../../utils/share')

// 插修8/U1（FEAT-081）：通过测验的鼓励语，每次进详情随机一条
const QUIZ_CHEERS = ['你太棒了！继续挑战下一本吧！', '阅读小达人就是你！', '向下一本书进发吧！']

function durText(sec) {
  if (!sec || sec <= 0) return ''
  const m = Math.floor(sec / 60)
  const s = Math.round(sec % 60)
  return m > 0 ? `${m} 分 ${s ? s + ' 秒' : ''}` : `${s} 秒`
}

Page({
  // P3（第一百一十六批）：封面/配图加载失败兜底——清空该字段 → 走同页既有占位分支
  // （实现与用法见 utils/img.js；`data-img-path` 标的就是这里 setData 的路径）
  onImgError(e) { img.onImgError.call(this, e) },

  // 批 300（客户 2026-12-21 需求）：点击封面走微信原生全屏预览（双指缩放/长按保存）；
  // 占位态（无封面 / 加载失败已清空 cover_url）不响应；失败给可见提示不静默。
  onPreviewCover() {
    const url = this.data.book && this.data.book.cover_url
    if (!url) return
    wx.previewImage({
      current: url,
      urls: [url],
      fail: () => {
        try {
          wx.showToast({ title: '封面预览失败，请稍后重试', icon: 'none' })
        } catch (e) { /* 提示失败不影响继续操作 */ }
      },
    })
  },
  // 批 303（MINI-04）：演示只读态判定——demo_scope 响应标记或登录时写入的 demo_mode。
  _isDemoMode() {
    if (this.data.borrowStateIsDemo || this.data.progressIsDemo) return true
    try { return wx.getStorageSync('demo_mode') === true } catch (e) { return false }
  },
  data: {
    guest: false,
    // 批 292（P0-02）：首屏详情未返回前先渲染骨架/入口占位，不白屏
    loading: true,
    progressIsDemo: false,     // 批 292（P1-04）：demo_scope 进度提示，不给死重试
    borrowStateIsDemo: false,  // 批 292（P1-04）：demo_scope 借阅状态提示
    borrowStateError: '',  // P2-54：借阅状态查询失败原因（unknown 态展示）
    book: null,
    childId: null,
    childName: '',
    progress: null,
    progressError: '',  // 2026-10-30 大审查 P2-5：进度加载失败必须可见（原静默吞掉）
    reserving: false,
    inFav: false,
    durationText: '',
    // 真实借阅状态：borrowing=在借中 / reserved=已预约 / none=可预约
    borrowState: 'none',
    borrowStateText: '',
    dueText: '',
    // 插修8/U1：测验三态徽章（locked/available/failed/passed，空=未加载不显示）
    quizStatus: '',
    quizBest: 0,
    quizAttemptsUsed: 0,
    quizAttemptsLeft: 0,
    quizMaxAttempts: 3,
    quizStars: 0,
    quizHasScore: false,
    quizUnlocked: false,
    cheerText: '',
    detailError: '',
    cfg: getConfigs(),  // 业务口径（后端下发；预约保留时长/完播阈值）
  },

  // 批 304：右上角转发给朋友 / 分享到朋友圈（只带公开 book_id，不带孩子/个人参数）
  onShareAppMessage() {
    const book = this.data.book
    if (book && book.id) {
      return share.appMessage({
        title: book.title ? `《${book.title}》 · DMK Reading` : 'DMK Reading 原版好书',
        path: `/pages/reading-pkg/book-detail/book-detail?book_id=${book.id}`,
      })
    }
    return share.appMessage()
  },
  onShareTimeline() {
    const book = this.data.book
    if (book && book.id) {
      return share.timeline({
        title: book.title ? `《${book.title}》 · DMK Reading` : 'DMK Reading 原版好书',
        query: `book_id=${book.id}`,
      })
    }
    return share.timeline({})
  },

  async onLoad(options) {
    share.showShareMenu()
    // 批 303（MINI-03）：首次 onShow 紧跟在 onLoad 后同步触发；onLoad 已启动首轮加载，
    // 不能让首进 onShow 再重复发 progress/favorite/borrow/quiz 四笔请求。
    this._skipFirstShow = true
    // 批 292（P0-02）：先同步解析入口参数并 setData（页面框架立即渲染），
    // loadConfigs() 不再阻塞首屏；详情与 configs 并行。
    // F-L19：入口改传 book_id（整对象进 URL 长描述白屏风险）——旧 ?book= 对象
    // 参数保留兼容（渐进：无本地数据时骨架态，loadDetail 拉到即渲染）
    let book = {}
    if (options.book_id) {
      book = { id: Number(options.book_id) }
    } else {
      try { book = JSON.parse(decodeURIComponent(options.book || '{}')) } catch (e) { /* ignore */ }
      if (!book.id && book.book_id) book.id = Number(book.book_id)
    }
    if (!book.title && options.book_title) book.title = decodeURIComponent(options.book_title)
    book = media.formatBook(book)
    const isGuest = guest.isGuest()
    const childId = isGuest ? null : session.resolveChildId(options)
    // 批 287：缺 child_name 时从当前孩子兜底（首页推荐原未带名字 → 借阅状态卡文案缺名字/进度卡隐藏）
    let childName = options.child_name ? decodeURIComponent(options.child_name) : ''
    if (!isGuest && !childName && childId) {
      const me = session.getCurrentChild()
      if (me && String(me.id) === String(childId)) childName = me.name || ''
    }
    this.setData({
      book,
      guest: isGuest,
      childId,
      childName,
      durationText: durText(book.audio_duration),
      loading: true,
    })
    this.loadDetail()
    if (childId) {
      this.loadProgress()
      this.checkFavorite()
      this.loadBorrowState()
      this.loadQuizStatus()
    }
    this._inited = true
    // 第八轮 E 批剩余：口径先落地（预约保留时长/完播阈值文案用），失败用兜底值
    const { configs } = await loadConfigs()
    this.setData({ cfg: configs })
  },

  onShow() {
    // 批 303（MINI-03）：首进 onShow 直接跳过（onLoad 已发起首轮请求）
    if (this._skipFirstShow) {
      this._skipFirstShow = false
      return
    }
    // B1（插修5）：从 reader/quiz 返回即刷新三态（onLoad 只在首次进入触发——
    // "退出重进 2 次才显示已读完"根因即 onLoad-only 拉取）
    if (this._inited && !this.data.guest) {
      const childId = this.data.childId
      if (childId) {
        this.loadProgress()
        this.checkFavorite()
        this.loadBorrowState()
        this.loadQuizStatus()
      }
    }
  },

  async loadDetail() {
    this.setData({ detailError: '' })
    try {
      const fresh = await api.getBookDetail(this.data.book.id)
      const merged = media.formatBook({ ...this.data.book, ...fresh })
      this.setData({ book: merged, durationText: durText(merged.audio_duration) })
    } catch (e) {
      // W7-15（2026-10-28）：原先静默兜底——只传 book_id 进入时书名/词数全空，看起来像"书坏了"。
      // 保留已传入的数据，但给出可见失败态 + 重试。
      this.setData({ detailError: (e && e.message) || '书籍详情加载失败' })
    } finally {
      this.setData({ loading: false })
    }
  },

  async loadProgress() {
    const { book, childId } = this.data
    if (!childId) return
    // 批 303（MINI-03）：请求序号——返回页刷新/弱网重试时旧响应不得覆盖新状态
    const seq = (this._progressSeq = (this._progressSeq || 0) + 1)
    try {
      const p = await api.getProgress(book.id, childId)
      if (seq !== this._progressSeq) return
      // B3（插修5）：coverage 是防刷口径（完播阈值即判 finished，见配置
      // audio_finish_threshold_percent），显示层以
      // finished 为权威态——读完的书进度条满格 100%（后端防刷口径不动）
      p.displayPercent = p.finished ? 100 : p.coverage_percent
      this.setData({ progress: p, progressError: '', progressIsDemo: false })
    } catch (e) {
      if (seq !== this._progressSeq) return
      // 批 292（P1-04 / S600）：演示态个人进度 403 demo_scope → 统一演示提示，不给死重试
      if (isDemoScope(e)) {
        this.setData({ progress: null, progressError: '', progressIsDemo: true })
        return
      }
      // 2026-10-30 大审查 P2-5：原静默 → 已读完的书会被 onQuiz 的进度闸拦住、
      // 收藏态回落成"未收藏"。失败要给可见出口（点一下重试）。
      this.setData({
        progressError: (e && e.message) || '阅读进度加载失败，点此重试',
        progressIsDemo: false,
      })
    }
  },

  async checkFavorite() {
    const { book, childId } = this.data
    if (!childId) return
    const seq = (this._favoriteSeq = (this._favoriteSeq || 0) + 1)
    try {
      const list = await api.listFavorites(childId)
      if (seq !== this._favoriteSeq) return
      // B2（插修5）：精确比对 book_id——原 (b.id || b.book_id) 短路赌博，b.id 是收藏行自增 id，比对纯碰撞
      this.setData({ inFav: (list || []).some((b) => b.book_id === book.id) })
    } catch (e) { /* 静默（U10 同族假状态登记，修复归 F-M 家族追踪——不扩 scope） */ }
  },

  // 插修8/U1（FEAT-081）：测验三态徽章数据——getQuiz 现成字段，零后端改动。
  // onShow 一并拉取：测完返回详情，徽章即时从"再挑战"切"🏆 通过"（闭环激励）
  async loadQuizStatus() {
    const { book, childId } = this.data
    if (!childId) return
    const seq = (this._quizSeq = (this._quizSeq || 0) + 1)
    try {
      const q = await api.getQuiz(book.id, childId)
      if (seq !== this._quizSeq) return
      // 插修10：best_score 是答对题数口径，金卡分/星级按 best_percent 百分制
      // （后端插修10 新字段；旧响应容错换算）
      const totalQ = (q.questions && q.questions.length) || 5
      const bestPercent =
        q.best_percent != null ? q.best_percent : Math.round(((q.best_score || 0) * 100) / totalQ)
      this.setData({
        quizStatus: q.status,
        quizBest: bestPercent,
        // 2026-09-15：词账已入账而测验记录缺失时曾渲染「PASSED + 最佳成绩 0 分 + 1 星」
        // 自相矛盾（用户实测）。无成绩就不编数字——星级与分数只在真有成绩时呈现。
        quizHasScore: bestPercent > 0,
        quizUnlocked: !!q.unlocked,
        quizAttemptsUsed: q.attempts_used || 0,
        quizAttemptsLeft: q.attempts_left || 0,
        quizMaxAttempts: q.max_attempts || 3,
        quizStars: q.status === 'passed' && bestPercent > 0 ? this._starsOf(bestPercent) : 0,
        cheerText: q.status === 'passed' ? QUIZ_CHEERS[Math.floor(Math.random() * QUIZ_CHEERS.length)] : '',
      })
    } catch (e) { /* 静默：拉不到则徽章区隐藏（quizStatus 空） */ }
  },

  // 星级=最佳成绩档位：≥90 五星 / ≥80 四星 / ≥70 三星 / ≥60 两星 / 其余一星
  _starsOf(score) {
    return score >= 90 ? 5 : score >= 80 ? 4 : score >= 70 ? 3 : score >= 60 ? 2 : 1
  },

  // 金卡点击→成绩单。R9（插修9）：带书参——quiz-result 按 per-book 缓存读，跨书不串
  onQuizCard() {
    if (guest.isGuest()) { this.goMembership('guest_quiz'); return }
    const { book, childId, childName } = this.data
    wx.navigateTo({
      url: `/pages/reading-pkg/quiz-result/quiz-result?child_id=${childId}&book_id=${book.id}` +
        `&book_title=${encodeURIComponent(book.title || '')}` +
        `&child_name=${encodeURIComponent(childName)}`,
    })
  },

  // 真实借阅状态：在借 > 已预约 > 可预约
  async loadBorrowState() {
    const { book, childId } = this.data
    if (!childId || !book || !book.id) return
    // 批 287：请求序号——预约成功/重复 onShow 触发的新查询必须让旧查询作废，
    // 否则预约前发出的旧查询后到会把状态改回 none（看起来像没预约成功）。
    const seq = (this._borrowSeq = (this._borrowSeq || 0) + 1)
    try {
      const borrows = await api.currentBorrows(childId)
      if (seq !== this._borrowSeq) return
      // B2 同族：current_borrows 恒返 book_id（原 || 碰巧正确），精确化消除赌博
      const mine = (borrows || []).find((b) => b.book_id === book.id)
      if (mine) {
        this.setData({
          borrowState: 'borrowing',
          borrowStateIsDemo: false,
          borrowStateText: '这本书正在',
          dueText: formatDue(mine),
          borrowStateError: '',
        })
        return
      }
      const rs = await api.listReservations(childId)
      if (seq !== this._borrowSeq) return
      const resv = (rs || []).find((r) => r.book_id === book.id && r.status === 'active')
      if (resv) {
        this.setData({
          borrowState: 'reserved',
          borrowStateIsDemo: false,
          borrowStateText: '已预约成功',
          dueText: `${this.data.cfg.reservation_hours} 小时内到店取书`,
          borrowStateError: '',
        })
        return
      }
      this.setData({ borrowState: 'none', borrowStateIsDemo: false, borrowStateError: '' })
    } catch (e) {
      if (seq !== this._borrowSeq) return
      // 批 292（P1-04 / S600）：演示态 403 demo_scope → 统一演示提示，不给"点这里重试"
      if (isDemoScope(e)) {
        this.setData({
          borrowState: 'unknown',
          borrowStateIsDemo: true,
          borrowStateText: '演示模式',
          borrowStateError: demoText(e),
        })
        return
      }
      // P2-54（第八轮）：**不许把查询失败当成"可预约"**——在借中的书会显示可预约，
      // 家长点下去才失败（"能点不能用"）。失败如实进 unknown 态 + 提供重试。
      this.setData({
        borrowState: 'unknown',
        borrowStateIsDemo: false,
        borrowStateText: '借阅状态未知',
        borrowStateError: (e && e.message) || '加载失败',
      })
    }
  },

  onRetryBorrowState() {
    if (this.data.borrowStateIsDemo) return
    this.loadBorrowState()
  },

  async onReserve() {
    if (guest.isGuest()) { this.goMembership('guest_reserve'); return }
    const { book, childId, reserving, borrowState } = this.data
    if (reserving) return
    if (!childId) {
      // 批 287：原先 `!childId` 静默 return，家长点「预约借书」毫无反应
      wx.showToast({ title: '请先选择孩子', icon: 'none' }); return
    }
    if (!book || !book.id) return
    // 批 303（MINI-04）：演示态统一提示，不落入"状态未知，请先点重试加载"（演示卡片无重试入口）
    if (this._isDemoMode()) {
      wx.showToast({ title: '演示模式仅可浏览，预约借书需到店建档入会', icon: 'none' }); return
    }
    // R11-d/M1：状态查询失败（unknown）时不许预约——否则服务端会锁一册副本 72h，
    // 而孩子可能已在借同一本书（到店核销才被顶回）。先让家长重试把状态问出来。
    if (borrowState === 'unknown') {
      wx.showToast({ title: '借阅状态未知，请先点重试加载', icon: 'none' }); return
    }
    if (borrowState === 'borrowing') {
      wx.showToast({ title: '这本书已经在手上了哦', icon: 'none' }); return
    }
    if (borrowState === 'reserved') {
      wx.showToast({
        title: `已预约过啦，${this.data.cfg.reservation_hours} 小时内到店取书`,
        icon: 'none',
      }); return
    }
    this.setData({ reserving: true })
    try {
      await api.createReservation(childId, book.id)
      // 作废预约前发出的旧状态查询（否则旧响应后到会把状态打回 none）
      this._borrowSeq = (this._borrowSeq || 0) + 1
      wx.showToast({
        // 口径取不到时如实说明（P2-45 同族：不许把"没取到"当"就是这么多"）
        title: `预约成功，${this.data.cfg.reservation_hours} 小时内到店取书${
          configsFailed() ? '（时长暂未取到，以馆内公示为准）' : ''}`,
        icon: 'none',
        duration: 2500,
      })
      this.setData({
        borrowState: 'reserved',
        borrowStateText: '已预约成功',
        dueText: `${this.data.cfg.reservation_hours} 小时内到店取书`,
        borrowStateError: '',
      })
    } catch (e) { /* request.js 已 toast */ }
    finally { this.setData({ reserving: false }) }
  },

  async onFav() {
    if (guest.isGuest()) { this.goMembership('guest_favorite'); return }
    const { book, childId, inFav } = this.data
    if (!childId) { wx.showToast({ title: '请先选择孩子', icon: 'none' }); return }
    if (this._favoriting) return // 批 287：防连点发出重复收藏/取消请求
    this._favoriting = true
    try {
      if (inFav) {
        await api.removeFavorite(book.id, childId)
        wx.showToast({ title: '已取消收藏', icon: 'none' })
        this.setData({ inFav: false })
      } else {
        await api.addFavorite(childId, book.id)
        wx.showToast({ title: '已加入收藏（想读）', icon: 'none' })
        this.setData({ inFav: true })
      }
    } catch (e) {
      // 收藏态加载失败时可能"看起来未收藏、其实已收藏"：409 就当已收藏处理
      const msg = (e && e.message) || ''
      if (!inFav && msg.indexOf('已收藏') !== -1) this.setData({ inFav: true })
    }
    finally { this._favoriting = false }
  },

  onQuiz() {
    if (guest.isGuest()) { this.goMembership('guest_quiz'); return }
    const { book, childId, childName, progress, quizStatus } = this.data
    if (!childId) { wx.showToast({ title: '请先选择孩子', icon: 'none' }); return }
    // 批 303（MINI-04）：演示态进度/测验数据均被 demo_scope 挡住，不能误报"需先听完音频 95%"
    if (this._isDemoMode()) {
      wx.showToast({ title: '演示模式仅可浏览，个人阅读数据暂不展示', icon: 'none' }); return
    }
    // 进度没加载出来时不能拿"progress 为空"当"没读完"（会误拦已读完的孩子）
    if (this.data.progressError) {
      wx.showToast({ title: '阅读进度加载失败，请先点进度卡片重试', icon: 'none' })
      return
    }
    // 2026-09-15（用户实测两种错法）：这个入口在已通过时叫「看成绩单」，
    // 但它原来①只认**本地播放进度**，词账已入账/已通过却没有本地进度的书会被
    // 「需先听完音频（95%）」拦住 ②有进度时跳的是**测验页**（显示"你已经通过啦"），
    // 都不是成绩单。已通过就直接去成绩单页（同一本书，入口与结果一致）。
    if (quizStatus === 'passed') {
      this.onQuizCard(); return
    }
    if (!progress || !progress.finished) {
      wx.showToast({
        title: `需先听完音频（${this.data.cfg.audio_finish_threshold_percent}%）才解锁小挑战`,
        icon: 'none',
      }); return
    }
    wx.navigateTo({
      // R1 同族 sweep：此入口原也漏 child_id（quiz 页解析 NaN → 422）
      // R4（插修6 严审返工）：query 重复拼接残渣清理——统一用解构变量
      url: `/pages/reading-pkg/quiz/quiz?book_id=${book.id}&book_title=${encodeURIComponent(book.title)}` +
        `&child_id=${childId}&child_name=${encodeURIComponent(childName)}`,
    })
  },

  async onPlay() {
    // 批 311：访客不能播放音频，点击后自动跳会员服务页（引导到店）
    if (guest.isGuest()) { this.goMembership('guest_audio'); return }
    const { book, childId, childName } = this.data
    if (!childId) { wx.showToast({ title: '请先选择孩子', icon: 'none' }); return }
    if (!book || !book.has_audio) { wx.showToast({ title: '该书暂无音频', icon: 'none' }); return }
    // 批 287：预检期间在途锁——原实现连点两次会放两次 navigates（双播放页）
    if (this._playing) return
    this._playing = true
    // 批 297（A-P2-04）：预检口径统一收敛到 utils/audio-gate（与首页/书架/阅读记录同源）
    try {
      const allowed = await audioGate.ensureAudioAllowed(childId, book.id)
      if (!allowed) return
    } finally {
      this._playing = false
    }
    // F-L19 同款：detail→reader 改传 id（整对象进 URL 白屏风险收口）
    // 2026-10-30：顺带带上时长——reader 进页即显示总时长，不等详情接口回来再补
    wx.navigateTo({
      url: `/pages/reading-pkg/reader/reader?book_id=${book.book_id ?? book.id}`
        + `&child_id=${childId}&child_name=${encodeURIComponent(childName)}`
        + `&audio_duration=${book.audio_duration || 0}`,
    })
  },

  goMembership(from) {
    const book = this.data.book || {}
    const bookId = book.book_id ?? book.id ?? this.data.bookId ?? ''
    const title = book.title ? `&book_title=${encodeURIComponent(book.title)}` : ''
    const source = from || (guest.isGuest() ? 'guest_book' : 'member')
    wx.navigateTo({
      url: `/pages/member-pkg/purchase/purchase?from=${source}${bookId ? `&book_id=${bookId}` : ''}${title}`,
    })
  },

  // 批 317 自检：访客图书详情页也提供一键退出访客回登录页
  goLogin() {
    guest.exitToLogin()
  },

  goShelf() { wx.switchTab({ url: '/pages/shelf/shelf' }) },
})
