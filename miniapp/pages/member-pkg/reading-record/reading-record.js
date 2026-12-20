// pages/member-pkg/reading-record/reading-record.js — 逐书阅读记录（2026-12-07）
//
// 与「阅读评语」（馆员上传的到店观察期评语图）区分：这里回答
// "什么时间读了什么书、读到多少、小挑战过没过、拿到多少词/积分"。
// 点一条：未读完 → 续播；已完读 → 从头重读（reader 内部对已完读不续播）。
const api = require('../../../utils/api')
const img = require('../../../utils/img')
const media = require('../../../utils/media')
const session = require('../../../utils/session')
const audioGate = require('../../../utils/audio-gate')

const PAGE_SIZE = 20

/** 后端给 ISO（2026-12-07T11:00:00）——显示到分钟。 */
function fmtTime(s) {
  const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/)
  if (!m) return String(s || '')
  return `${Number(m[1])}年${Number(m[2])}月${Number(m[3])}日 ${m[4]}:${m[5]}`
}

function quizText(q) {
  if (!q) return '未挑战'
  const score = `${q.best_score}/${q.total_questions}`
  // 合规口径（docs/22 §二.4）：面向家长不使用考试类术语，统一「小挑战」
  return q.passed ? `小挑战已通过 ${score}` : `小挑战未通过（最好 ${score}）`
}

Page({
  // 封面加载失败 → 清空该字段走"无封面"占位（与其它页同一兜底实现）
  onImgError(e) { img.onImgError.call(this, e) },

  data: {
    childName: '',
    rows: [],
    page: 1,
    noMore: false,
    loading: true,
    loadingMore: false,
    loadError: '',
    errorIsDemo: false, // 批 290B（P1-10 / S600）：demo_scope 统一演示提示，不提供无效重试
    // 2026-12-07 自检：加载更多失败不能把已加载的整页记录清掉（只在底部给重试）
    loadMoreError: '',
    noChild: false,
  },

  onLoad(options) {
    const me = session.getCurrentChild ? session.getCurrentChild() : null
    this.setData({
      childName: decodeURIComponent(options.child_name || '') || ((me && me.name) || ''),
    })
    this._childId = session.resolveChildId(options)
  },

  onShow() {
    if (!this._childId) {
      this.setData({ loading: false, noChild: true })
      return
    }
    // 从阅读器返回时刷新（进度/完播/挑战结果可能已变）
    this.load(true)
  },

  onReachBottom() {
    if (this.data.loading || this.data.loadingMore || this.data.noMore) return
    this.load(false)
  },

  onRetryLoad() {
    this.load(true)
  },

  async load(reset) {
    const childId = this._childId
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1)
    if (reset) {
      this.setData({ loading: true, loadError: '', errorIsDemo: false, loadMoreError: '', rows: [], page: 1, noMore: false })
    } else {
      this.setData({ loadingMore: true, loadMoreError: '' })
    }
    const page = reset ? 1 : this.data.page + 1
    try {
      const rows = await api.readingRecords(childId, page, PAGE_SIZE)
      if (seq !== this._loadSeq) return // 期间重载（如从阅读器返回）——旧页/旧刷新丢弃
      const list = (rows || []).map((r) => ({
        ...r,
        coverUrl: r.cover_url ? media.fullUrl(r.cover_url, true) : '',
        timeText: fmtTime(r.last_read_at),
        quizText: quizText(r.quiz),
        actionText: r.finished ? '重新阅读' : r.progress_percent > 0 ? '继续阅读' : '去阅读',
      }))
      this.setData({
        rows: reset ? list : this.data.rows.concat(list),
        page,
        noMore: list.length < PAGE_SIZE,
        loading: false,
        loadingMore: false,
        loadMoreError: '',
      })
    } catch (e) {
      if (seq !== this._loadSeq) return
      const msg = (e && e.message) || '加载失败'
      if (!reset && this.data.rows.length) {
        // 已有记录 + 加载更多失败：保留列表，只在底部提示可重试
        this.setData({ loadingMore: false, loadMoreError: msg })
        return
      }
      // 首次加载失败：失败态显式呈现（不伪装成"没有记录"）
      this.setData({
        loading: false,
        loadingMore: false,
        loadError: msg,
        errorIsDemo: !!(e && e.errorCode === 'demo_scope'),
      })
    }
  },

  onRetryLoadMore() {
    this.load(false)
  },

  async onTapRecord(e) {
    const idx = Number(e.currentTarget.dataset.idx)
    const r = this.data.rows[idx]
    if (!r) return
    if (!r.has_audio) {
      wx.showToast({ title: '这本书暂无音频', icon: 'none' })
      return
    }
    if (r.book_status !== 1) {
      wx.showToast({ title: '这本书已下架，暂时不能阅读', icon: 'none' })
      return
    }
    // 批 297（A-P2-04）：阅读记录入口补音频权限预检（此前直跳 reader 绕过）
    if (this._audioGateBusy) return
    this._audioGateBusy = true
    try {
      if (!(await audioGate.ensureAudioAllowed(this._childId, r.book_id))) return
      // W3 红线：reader 只收 book_id（禁传整对象）
      wx.navigateTo({
        url: `/pages/reading-pkg/reader/reader?book_id=${r.book_id}&child_id=${this._childId}`,
      })
    } finally {
      this._audioGateBusy = false
    }
  },
})
