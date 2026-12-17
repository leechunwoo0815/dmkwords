// pages/order-pkg/refund-apply/refund-apply.js — 退款申请（WM10）
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const labels = require('../../../utils/labels')

Page({
  data: {
    childName: '',
    orders: [],
    refunds: [],
    selected: null,
    preview: null,
    reason: '',
    loadError: '',   // 第一百三十五批：加载失败必须成态（原先只靠 request.js 瞬时 toast →
                     // toast 一过页面就显示「没有可退款的订单」，把故障读成"确实没单可退"）
    errorIsDemo: false, // 批 290B（P1-10 / S600）：demo_scope 统一演示提示，不提供无效重试
    loading: true,
    noChild: false,
  },

  onLoad(options) {
    const child = session.getCurrentChild() || {}
    this.setData({ childName: decodeURIComponent(options.child_name || '') || child.name || '' })
    // P3 统一解析（第一百三十五批补齐）：原先 `Number(options.child_id)` 缺参即 NaN → 请求 422
    this._childId = session.resolveChildId(options)
    // 2026-12-08 审计 P1-13a：选单预览的单调递增序号。快速点 A→B 时，A 的响应后到
    // 会把"可退金额"写回 A，而 selected 是 B——家长按 A 的金额提交了 B 单。
    this._previewSeq = 0
  },

  onShow() { this.load() },

  onRetryLoad() { this.load() },

  async load() {
    const childId = this._childId
    if (!childId) {
      this._loadSeq = (this._loadSeq || 0) + 1
      this.setData({
        loading: false, noChild: true, loadError: '',
        orders: [], refunds: [], selected: null, preview: null,
      })
      return
    }
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1)
    this.setData({ loading: true, loadError: '', errorIsDemo: false, noChild: false })
    try {
      const [orders, refunds] = await Promise.all([
        api.myOrders(childId),
        api.myRefunds(childId),
      ])
      if (seq !== this._loadSeq) return
      this.setData({
        // T4 sweep：订单状态兜底裸输出（wxml else 分支）→ statusText 全枚举映射
        orders: (orders || []).map((o) => ({
          ...o,
          typeText: labels.orderTypeText(o.order_type),  // 唯一映射源（custom 也翻成中文）
          statusText:
            o.status === 'paid' ? '可申请'
            : o.status === 'refunded' ? '已退款'
            : o.status === 'pending_payment' ? '待支付'
            : o.status === 'pending_manual_confirm' ? '待确认'
            : o.status === 'cancelled' ? '已取消'
            : '状态更新中',
        })),
        refunds: refunds || [],
        selected: null, preview: null,
      })
    } catch (e) {
      if (seq !== this._loadSeq) return
      // 失败不许伪装成"没有可退款的订单"：清旧数据 + 落失败态（金额页，必须可见）
      this.setData({
        orders: [], refunds: [], selected: null, preview: null,
        loadError: (e && e.message) || '可退订单加载失败',
        errorIsDemo: !!(e && e.errorCode === 'demo_scope'),
      })
    }
    finally { if (seq === this._loadSeq) this.setData({ loading: false }) }
  },

  async onPick(e) {
    const order = e.currentTarget.dataset.order
    if (order.status !== 'paid') {
      wx.showToast({ title: '只有已支付订单可申请退款', icon: 'none' })
      return
    }
    // P2-48：**换单必须先清 preview**——否则新订单会挂着上一单的"可退金额"，
    // 而金额是资金动作的唯一判据（家长按旧金额理解、提交的却是新单）。
    this.setData({ selected: order, reason: '', preview: null, previewError: '' })
    // 序号 + 归属双重校验：只接受"当前这次选择"的响应，旧响应直接丢弃
    const seq = ++this._previewSeq
    try {
      const pv = await api.refundPreview(this._childId, order.id)
      if (seq !== this._previewSeq || !this._isSelected(order.id)) return
      if (pv && pv.order_id != null && String(pv.order_id) !== String(order.id)) return
      this.setData({ preview: pv })
    } catch (e) {
      if (seq !== this._previewSeq) return
      // 失败**不许**留旧值：如实标注"可退金额取不到"，别让家长按空/旧金额提交
      this.setData({ previewError: (e && e.message) || '可退金额取不到' })
    }
  },

  _isSelected(orderId) {
    const sel = this.data.selected
    return !!sel && String(sel.id) === String(orderId)
  },

  onReason(e) { this.setData({ reason: e.detail.value }) },

  // P0-2（2026-10-09 用户拍板 A「恢复家长自助申请」）：本页此前只有 wxml 的 bindtap="onSubmit"，
  // js 里从未实现该方法——选好订单、填完原因、点提交**毫无反应**（后端
  // POST /api/miniapp/refund-requests 与 api.applyRefund 早已就绪，缺的就是这一跳）。
  async onSubmit() {
    const order = this.data.selected
    if (!order) {
      wx.showToast({ title: '请先选择要退款的订单', icon: 'none' })
      return
    }
    if (!this._ensureRefundable()) return
    const reason = (this.data.reason || '').trim()
    if (!reason) {
      wx.showToast({ title: '请填写退款原因', icon: 'none' })
      return
    }
    if (this._submitting) return // 防连点：两下不会建出两笔申请
    this._submitting = true
    try {
      await api.applyRefund(this._childId, order.id, reason)
      wx.showToast({ title: '已提交，等待审核', icon: 'success' })
      this.setData({ selected: null, preview: null, reason: '' })
      this.load()
    } catch (e) {
      /* toast 已弹（无可退金额/已有进行中申请会带具体原因） */
    } finally {
      this._submitting = false
    }
  },

  // R1（X6 返工）：zero 模式禁提交（按钮置灰+前置校验双保险，防绕过）
  _ensureRefundable() {
    const pv = this.data.preview
    const sel = this.data.selected
    // 提交前最后一道：预览必须属于**当前选中**的订单（防旧响应残留）
    if (pv && sel && pv.order_id != null && String(pv.order_id) !== String(sel.id)) {
      wx.showToast({ title: '可退金额与所选订单不一致，请重新选择', icon: 'none' })
      return false
    }
    if (pv && pv.calc && pv.calc.mode === 'zero') {
      wx.showToast({ title: '当前订单无可退金额', icon: 'none' })
      return false
    }
    return true
  },

  // W5：撤销待审核退款申请（后端语义：仅 pending 可撤，撤后 cancelled+订单恢复）
  onCancelRefund(e) {
    const id = Number(e.currentTarget.dataset.id)
    wx.showModal({
      title: '撤销退款申请',
      content: '撤销后如仍需退款，需要重新申请。确定撤销？',
      confirmText: '撤销',
      confirmColor: '#d46b08',
      success: async (res) => {
        if (!res.confirm) return
        try {
          await api.cancelRefund(id, this._childId)
          wx.showToast({ title: '已撤销', icon: 'success' })
          this.load()
        } catch (e) { /* toast 已弹 */ }
      },
    })
  },

})
