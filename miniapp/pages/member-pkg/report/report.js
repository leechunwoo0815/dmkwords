// pages/member-pkg/report/report.js — 阅读小结（周报/月报，WM8/C1）
// 2026-12-07（甲方）：家长更关心**本周/本月**，增加"至今"周期；四个 chip 并排。
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const { isRetryable } = require('../../../utils/errors')

const KIND_LABEL = {
  weekly_current: '本周',
  weekly: '上周',
  monthly_current: '本月',
  monthly: '上月',
}

Page({
  // R11-d2/M6：图片级失败原先清空 URL 后落入"生成中"（假空且永不重试）。
  // 现在落 imgError → wxml 显示失败态 + 重试。
  onImgError() { this.setData({ imageUrl: '', imgError: true }) },
  data: {
    childName: '',
    // 默认落在「本周」（甲方口径：家长最想看本周）
    kind: 'weekly_current',
    kindLabel: '本周',
    report: null,
    imageUrl: '',
    imgError: false,  // R11-d2/M6：报告图加载失败（与 loadError 区分：数据在、图没出来）
    loadError: '',  // P2-45：失败态（原先失败静默 → 永久"生成中"）
    noChild: false,
    // 批 292（P2-07）：未入会等 4xx 业务错误不给重试（重试不会成功）
    errorRetryable: true,
  },

  onLoad(options) {
    // W7-12：缺参回落到当前孩子
    this.setData({ childName: decodeURIComponent(options.child_name || '') || ((session.getCurrentChild() || {}).name || '') })
    // P3（第一百一十三批）：统一解析（原 `Number(undefined)` → NaN → 早退 → 永久「生成中」）
    this._childId = session.resolveChildId(options)
  },

  onShow() { this.load() },

  onRetryLoad() { this.load() },

  switchKind(e) {
    const kind = e.currentTarget.dataset.kind
    if (kind === this.data.kind) return
    this.setData({ kind, kindLabel: KIND_LABEL[kind] || '' })
    this.load()
  },

  /** 点报告图 → 原生预览（双指放大看清小字 / 长按保存）；docs/15 §十九 放大出口红线 */
  onPreviewReport() {
    if (!this.data.imageUrl) return
    wx.previewImage({ urls: [this.data.imageUrl], current: this.data.imageUrl })
  },

  async load() {
    const childId = this._childId
    if (!childId) {
      this.setData({ noChild: true, loadError: '', report: null, imageUrl: '', imgError: false })
      return
    }
    // 批 287：切周期竞态——快照 kind + 请求序号；旧周期响应不得把数字和另一周期的图拼在一起。
    const kind = this.data.kind
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1)
    // P2-45：切换周/月报失败时**清空旧数据**（否则月报 tab 挂着周报的数字与图）
    this.setData({
      loadError: '', report: null, imageUrl: '', imgError: false, noChild: false, errorRetryable: true,
    })
    try {
      const r = await api.report(kind, childId)
      if (seq !== this._loadSeq || kind !== this.data.kind) return
      const imgUrl = api.reportImageUrl(kind, childId)
      this.setData({ report: r, imageUrl: imgUrl })
    } catch (e) {
      if (seq !== this._loadSeq || kind !== this.data.kind) return
      // 原先 catch 空转 → 页面永久显示"生成中，请稍后……"（家长以为系统在算）
      this.setData({
        loadError: (e && e.message) || '加载失败',
        errorRetryable: isRetryable(e),
      })
    }
  },
})
