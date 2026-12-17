// pages/member-pkg/leaderboard/leaderboard.js — 五榜单（WM8）
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const { isRetryable } = require('../../../utils/errors')

const PERIODS = [
  { key: 'week', label: '周榜' },
  { key: 'month', label: '月榜' },
  { key: 'year', label: '年榜' },
  { key: 'total', label: '总榜' },
  { key: 'progress', label: '进步榜' },
]

Page({
  data: {
    childName: '',
    periods: PERIODS,
    period: 'week',
    board: null,
    loading: false,
    noChild: false,
    // 批 292（P2-07）：422「入会后可查看排行榜」等业务错误不显示重试（重试不会成功）
    errorRetryable: true,
  },

  onLoad(options) {
    // W7-12：缺参回落到当前孩子
    this.setData({ childName: decodeURIComponent(options.child_name || '') || ((session.getCurrentChild() || {}).name || '') })
    // P3（第一百一十三批）：统一解析 + 无孩子进可见态（原先永久空白：board 为 null 时
    // 三个 wx:if 全不成立，页面只剩背景色）
    this._childId = session.resolveChildId(options)
    if (!this._childId) {
      this.setData({ noChild: true, loading: false, board: null })
      return
    }
    this.load()
  },

  onPeriod(e) {
    // R11-d2/M3：切榜先清旧榜——原先失败时 board 仍是上一周期数据，挂在新标签下
    const key = e.currentTarget.dataset.key
    if (!key || key === this.data.period) return
    this.setData({ period: key, board: null, loadError: '' })
    this.load()
  },

  onRetryLoad() { this.load() },

  async load() {
    if (!this._childId) {
      this.setData({ noChild: true, loading: false, board: null })
      return
    }
    // 批 287：切榜竞态——旧周期响应后到会覆盖新周期榜单。快照 period + 请求序号，
    // 响应回来时序号/周期任一对不上就丢弃。
    const period = this.data.period
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1)
    this.setData({ loading: true, loadError: '', noChild: false, errorRetryable: true })
    try {
      const b = await api.leaderboard(period, this._childId)
      if (seq !== this._loadSeq || period !== this.data.period) return
      this.setData({ board: b })
    } catch (e) {
      if (seq !== this._loadSeq || period !== this.data.period) return
      // P3（第一百一十三批）：失败必须可见（原先 catch 空转 + board 为 null → 白屏）
      this.setData({
        board: null,
        loadError: (e && e.message) || '榜单加载失败',
        errorRetryable: isRetryable(e),
      })
    } finally {
      if (seq === this._loadSeq) this.setData({ loading: false })
    }
  },
})
