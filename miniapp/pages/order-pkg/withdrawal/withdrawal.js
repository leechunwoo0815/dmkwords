// pages/order-pkg/withdrawal/withdrawal.js — 退会申请（独立页，2026-09-15）
// 为什么独立成页：原先「退会」是退款页里的一个区块，用户面对两个提交按钮分不清
// 该点哪个（用户原话："我都不知道该点哪个"）。现在——
//   退款页 = 只办退款（观察期费/会员费/活动费/其他订单费用）
//   本页   = 只办退会，**不预先罗列费用**；审核通过后由后端把自动排查出的可退费用
//            明细展示给家长（数据来自审核时真实生成的退款单）
const api = require('../../../utils/api')
const session = require('../../../utils/session')

Page({
  data: {
    childName: '',
    list: [],
    loadError: '',  // P2-45：失败态（原先失败静默 → 渲染成"还没有退会申请"）
    errorIsDemo: false, // 批 290B（P1-10 / S600）：demo_scope 统一演示提示，不提供无效重试
    reason: '',
    loading: true,
    hasActive: false, // 有进行中的申请 → 隐藏表单
    noChild: false,
  },

  onLoad(options) {
    // W7-12：缺参回落到当前孩子
    this.setData({ childName: decodeURIComponent(options.child_name || '') || ((session.getCurrentChild() || {}).name || '') })
    this._childId = session.resolveChildId(options)
  },

  onShow() {
    if (!session.ensureLogin()) return
    this.load()
  },

  onRetryLoad() { this.load() },

  onPullDownRefresh() {
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    const childId = this._childId
    if (!childId) {
      this._loadSeq = (this._loadSeq || 0) + 1
      this.setData({
        loading: false, noChild: true, loadError: '',
        list: [], hasActive: false,
      })
      return
    }
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1)
    this.setData({ loading: true, loadError: '', errorIsDemo: false, noChild: false })
    try {
      const raw = (await api.myWithdrawals(childId)) || []
      if (seq !== this._loadSeq) return
      // 审核通过后的单子才有结算明细（审核前后端不罗列费用）
      const list = await Promise.all(
        raw.map(async (w) => {
          if (w.status === 'applying' || w.status === 'rejected' || w.status === 'cancelled') {
            return { ...w, settlement: null }
          }
          // P2-45：明细失败**不许**静默成"没有明细"——行内如实标注（下拉刷新可重试）
          let settlement = null
          let settlementError = false
          try {
            settlement = await api.withdrawalSettlement(w.id, childId)
          } catch (e) {
            settlementError = true
          }
          return { ...w, settlement, settlementError }
        })
      )
      if (seq !== this._loadSeq) return
      this.setData({ list, hasActive: raw.some((w) => w.can_cancel) })
    } catch (e) {
      if (seq !== this._loadSeq) return
      // P2-45：主列表失败**不许**渲染成"还没有退会申请"
      this.setData({
        loadError: (e && e.message) || '加载失败',
        errorIsDemo: !!(e && e.errorCode === 'demo_scope'),
        list: [], hasActive: false,
      })
    } finally {
      if (seq === this._loadSeq) this.setData({ loading: false })
    }
  },

  onReason(e) {
    this.setData({ reason: e.detail.value })
  },

  async onSubmit() {
    if (this._submitting) return
    const reason = (this.data.reason || '').trim()
    if (!reason) {
      wx.showToast({ title: '请填写退会原因', icon: 'none' })
      return
    }
    this._submitting = true
    wx.showModal({
      title: '确认申请退会',
      content: '退会后会员权益终止、审核期间借书/预约冻结。审核通过后系统会自动排查可退费用并在本页列出。确定提交？',
      success: async (res) => {
        if (!res.confirm) { this._submitting = false; return }
        try {
          await api.applyWithdrawal(this._childId, reason)
          wx.showToast({ title: '已提交，等待审核', icon: 'success' })
          this.setData({ reason: '' })
          this.load()
        } catch (e) {
          /* toast 已弹（前提不满足会带具体原因） */
        } finally { this._submitting = false }
      },
      fail: () => { this._submitting = false },
    })
  },

  onCancel(e) {
    const id = Number(e.currentTarget.dataset.id)
    wx.showModal({
      title: '撤销退会申请',
      content: '撤销后如仍需退会，需要重新申请。确定撤销？',
      confirmText: '撤销',
      confirmColor: '#d46b08',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.cancelWithdrawal(id, this._childId)
          this.load()
        } catch (err) {
          /* toast 已弹 */
        }
      },
    })
  },
})
