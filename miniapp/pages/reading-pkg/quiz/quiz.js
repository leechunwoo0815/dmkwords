// pages/reading-pkg/quiz/quiz.js — 线上测验（WM7：3 次终身机会；未提交退出不占次）
const api = require('../../../utils/api')
const { loadConfigs, getConfigs } = require('../../../utils/configs')
const requestKey = require('../../../utils/request-key')
const quizKeyStore = require('../../../utils/quiz-key-store')
const session = require('../../../utils/session')
const { isDemoScope, demoText } = require('../../../utils/errors')

const LETTERS = ['A', 'B', 'C', 'D', 'E', 'F']

Page({
  data: {
    cfg: getConfigs(),  // 业务口径（后端下发；见 utils/configs.js）
    letters: LETTERS,   // R11-d2/M10：选项字母（后端允许 6 项，原先 wxml 硬编码 A–D）
    // 批 292（P0-02）：加载中骨架门控，避免初始空题面/等待 configs 期间白屏
    loading: true,
    errorIsDemo: false, // 批 292（P1-04）：demo_scope 统一演示提示，不提供无效重试
    bookId: null,
    bookTitle: '',
    childId: null,
    childName: '',
    status: '',           // available / passed / failed / locked
    attemptsLeft: 0,
    bestScore: 0,
    questions: [],
    current: 0,
    answers: [],
    selected: null,
    showConfirm: false,
    submitting: false,
    // W7-04（第十轮 P2，2026-10-24）：取数失败原先静默 catch → status/题目都为空，
    // 页面落到答题区渲染成「第 1 题」+ 空题干 + 空选项 + 「下一题」（点了只提示"先选一个答案"）
    // = 死界面、无重试。现在失败落可见态（error-view + 重试）。
    loadError: '',
    // 批 290B（P1-08 / S684）：空题库与网络失败分开——空题库不给“重试”（永远失败）
    emptyBank: false,
  },

  async onLoad(options) {
    // 批 292（P0-02）：先同步绑定参数并进入 loading（页面立即有骨架），
    // 不再等 loadConfigs() 才渲染；load() 与 configs 并行。
    this.setData({
      bookId: Number(options.book_id),
      bookTitle: decodeURIComponent(options.book_title || ''),
      childId: session.resolveChildId(options),
      childName: decodeURIComponent(options.child_name || ''),
      loading: true,
    })
    this.load()
    const { configs } = await loadConfigs()
    this.setData({ cfg: configs })
  },

  onRetryLoad() { this.load() },

  async load() {
    const { bookId, childId } = this.data
    if (!bookId || !childId) {
      this.setData({
        loadError: '请先选择孩子后从书籍详情重新进入',
        errorIsDemo: false,
        loading: false,
        emptyBank: false,
        status: '', questions: [], answers: [], current: 0, selected: null,
      })
      return
    }
    this.setData({ loading: true, loadError: '', errorIsDemo: false, emptyBank: false })
    try {
      const q = await api.getQuiz(bookId, childId)
      const questions = q.questions || []
      if (q.status === 'available' && !questions.length) {
        // 批 287：可测但题库为空时旧实现渲染「第 1 题」空题面 + 点下一题只提示先选答案（死界面）
        // 批 290B（P1-08）：空题库是业务空态，不是加载失败——标记 emptyBank，不提供重试
        this.setData({
          loadError: '该书的阅读小挑战暂未准备好，请联系馆员',
          errorIsDemo: false,
          emptyBank: true,
          status: '', questions: [], answers: [], current: 0, selected: null,
        })
        return
      }
      this.setData({
        status: q.status, attemptsLeft: q.attempts_left, bestScore: q.best_score,
        questions, answers: [], current: 0, selected: null,
        loadError: '', errorIsDemo: false, emptyBank: false,
      })
    } catch (e) {
      // W7-04：失败必须落到 error-view（"测验加载失败" + 重试），
      // 并清空 status/questions —— 否则页面会渲染成"第 1 题"的假题面。
      // 批 292（P1-04）：demo_scope 显示统一演示提示、不提供无效重试。
      const demo = isDemoScope(e)
      this.setData({
        loadError: demo ? demoText(e, '演示模式不展示个人数据') : ((e && e.message) || '小挑战加载失败'),
        errorIsDemo: demo,
        emptyBank: false,
        status: '', questions: [], answers: [], current: 0, selected: null,
      })
    } finally {
      this.setData({ loading: false })
    }
  },

  goBack() { wx.navigateBack({ delta: 1 }) },

  onErrorAction() {
    if (this.data.emptyBank) { this.goBack(); return }
    this.onRetryLoad()
  },

  onPick(e) {
    const idx = Number(e.currentTarget.dataset.index)
    const cur = this.data.current
    const answers = this.data.answers
    const prev = answers[cur]
    const changed = prev === undefined || prev === null || prev !== idx
    this.setData({ selected: idx })
    answers[cur] = idx
    // 批 292（P1-03 / S617）：只有答案**真正变更**才清空未确认的提交 key；
    // 重复点同一选项保留原 key，响应丢失后重试仍复用同 key 保持幂等。
    // 批 293（P2-11）：key 已持久化到 quiz-key-store，改答案时同步清掉持久化副本。
    if (changed) {
      this._submitKey = null
      quizKeyStore.clear(this.data.childId, this.data.bookId)
    }
    this.setData({ answers })
  },

  onNext() {
    if (this.data.selected === null) {
      wx.showToast({ title: '先选一个答案', icon: 'none' }); return
    }
    if (this.data.current < this.data.questions.length - 1) {
      const next = this.data.current + 1
      const saved = this.data.answers[next]
      this.setData({ current: next, selected: saved === undefined ? null : saved })
    } else {
      this.setData({ showConfirm: true })
    }
  },

  onPrev() {
    if (this.data.current > 0) {
      const prev = this.data.current - 1
      const saved = this.data.answers[prev]
      this.setData({ current: prev, selected: saved === undefined ? null : saved })
    }
  },

  onCancelSubmit() { this.setData({ showConfirm: false }) },

  async onConfirmSubmit() {
    // R11-d2/M5：在途守卫——原 `submitting` 是死字段，双击确认会再落一次测验记录、再耗一次机会
    if (this.data.submitting) return
    const { bookId, childId, questions, answers } = this.data
    if (answers.filter((a) => a !== null && a !== undefined).length < questions.length) {
      wx.showToast({ title: '还有题没答完', icon: 'none' })
      this.setData({ showConfirm: false })
      return
    }
    this.setData({ submitting: true, showConfirm: false })
    // P1-04（批 268）：同一份作答的重试复用同一个键——响应丢失后重试不会多耗一次机会。
    // 成功后清空；失败保留，下一次点确认继续复用。
    // 批 293（P2-11）：持久化到 quiz-key-store——页面重建后同答案仍复用同 key；
    // 答案签名变化/提交成功/清会话时清除。
    // 答案转文本：单选取选项内容，判断取 对/错
    const payload = questions.map((q, i) => q.options[answers[i]])
    const sig = questions
      .map((q, i) => `${q && q.id != null ? q.id : i}:${answers[i]}`)
      .join('|')
    if (!this._submitKey) {
      this._submitKey = quizKeyStore.getOrCreate(
        childId,
        bookId,
        sig,
        () => requestKey.next('quiz')
      )
    }
    try {
      const result = await api.submitQuiz(bookId, childId, payload, this._submitKey)
      this._submitKey = null
      quizKeyStore.clear(childId, bookId)
      // 批 287：通过结果重放（幂等重试）按口径不重复声明一次性到账 → words_added=0 /
      // points_detail=[]。直接缓存会让成绩单显示「+0 有效词数 / 积分 —」；补查服务端账本回填
      // 该书真实入账值（不改首次响应语义）。
      if (result && result.passed && !result.just_passed && !result.words_added) {
        try {
          const q = await api.getQuiz(bookId, childId)
          result.words_added = q.words_added || 0
          result.points_added = q.points_added || (result.points_added || 0)
          if (!Array.isArray(result.points_detail) || !result.points_detail.length) {
            result.points_detail = result.points_added ? [{ points: result.points_added }] : []
          }
        } catch (e) { /* 补查失败不影响主流程：成绩单仍显示通过 */ }
      }
      // R9（插修9）：缓存改 per-book——原单键 quiz_result_${childId} 只存最后一次
      // 提交，点 A 书金卡会显示 B 书成绩（跨书污染实锤）；旧单键自然废弃不迁移
      wx.setStorageSync(`quiz_result_${childId}:${bookId}`, JSON.stringify({
        ...result, book_id: bookId, book_title: this.data.bookTitle,
        total: questions.length, attempts_left: result.attempts_left,
        // P3（第一百一十三批）：写入时间戳——该前缀原先**永不清理**（每孩每书一条，永久驻留）
        _ts: Date.now(),
      }))
      wx.redirectTo({
        url: `/pages/reading-pkg/quiz-result/quiz-result?child_id=${childId}&book_id=${bookId}` +
          `&book_title=${encodeURIComponent(this.data.bookTitle)}` +
          `&child_name=${encodeURIComponent(this.data.childName)}`,
      })
    } catch (e) { /* toast 已弹 */ } finally {
      this.setData({ submitting: false })
    }
  },
})
