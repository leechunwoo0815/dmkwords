// pages/order-pkg/order-history/order-history.js — 我的订单（插修4-X7 补齐幽灵页）
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const labels = require('../../../utils/labels')

// 批 293（P3-02）：2026-11-04 审核口径：小程序不提供线上支付，订单页无支付按钮 UI。
// 支付实现保留供日后恢复线上支付时复用，但用显式开关关死——任何误绑定都不会发起下单/支付。
const ONLINE_PAYMENT_UI_ENABLED = false


// 状态中文映射对齐管理端 RefundCenter STATUS_LABEL 口径
const STATUS_TEXT = {
  pending_payment: '待支付',
  pending_manual_confirm: '待确认',
  paid: '已支付',
  cancelled: '已取消',
  refunded: '已退款',
}

// 退款链路状态（R-308，独立于订单主状态）——同管理端口径
const REFUND_STATUS_TEXT = {
  pending: '退款待审核', approved: '退款已通过', processing: '退款执行中',
  refunded: '已退款', failed: '退款失败',
  // P3（第一百一十三批）：`REFUND_STATUS_TRANSFERRED` 真实存在（年费随转让处置），
  // 原先漏这一档 → 家长看到裸英文 `transferred`
  transferred: '已随权益转让处置',
}

// 押金退款展示（docs/23 §四，2026-10-27）：订单状态保持「已支付」，
// 退款事实按押金台账的累计退款额展示（全额/部分退款都如实）。
function depositRefundText(o) {
  if (o.order_type !== 'deposit' && o.order_type !== 'deposit_supplement') return ''
  const amount = Number(o.deposit_refunded_amount || 0)
  if (!(amount > 0)) return ''
  return `${o.deposit_status === 'refunded' ? '押金已退' : '押金部分退'} ￥${amount.toFixed(2)}`
}

const TABS = [
  { key: 'all', label: '全部' },
  { key: 'unpaid', label: '待支付' },
  { key: 'paid', label: '已支付' },
  { key: 'refunded', label: '已退款' },
]

// 订单类型 → 样式类 + 图标资产。**类名必须写全**：原来 JS 只给 'type1'，
// 而 WXSS 里是 `.order-icon-type1` → 选择器匹配不上，底色一直没生效（2026-09-21 目视发现）。
const TYPE_STYLE = {
  observation_fee: { cls: 'order-icon-type1', icon: '/icons/ui/card.png' },
  formal_fee: { cls: 'order-icon-type2', icon: '/icons/ui/card.png' },
  first_activity_fee: { cls: 'order-icon-type3', icon: '/icons/ui/ticket.png' },
  activity_fee: { cls: 'order-icon-type3', icon: '/icons/ui/ticket.png' },
  deposit: { cls: 'order-icon-type2', icon: '/icons/ui/wallet.png' },
  deposit_supplement: { cls: 'order-icon-type2', icon: '/icons/ui/wallet.png' },
}
const DEFAULT_TYPE_STYLE = { cls: 'order-icon-type1', icon: '/icons/ui/receipt.png' }

Page({
  data: {
    childName: '',
    orders: [],
    tabs: TABS,
    activeTab: 'all',
    filtered: [],
    showPay: false,   // 非 iOS + 家长已绑微信（WM12-C：登录口径见下）→ 待支付行出现「去支付」
    payHint: '',      // WM12-C（审查 P0-3）：不能支付时说明原因，不留"点了没反应"的死按钮
    paying: false,    // WM12-C（审查 P2-10）：请求期间禁止重复点击
    noChild: false,
    loadError: '',    // P2-45：失败态（原先失败静默 → 渲染成"暂无订单"）
    errorIsDemo: false, // 批 290B（P1-10）：403 demo_scope 用统一演示提示，不提供无效重试
    truncated: false, // P3（第一百一十六批）：已到后端硬上限（响应头 X-List-Truncated）
    orderLimit: 0,    // 上限数字**由后端下发**（`X-List-Limit`），前端不自持「50」
  },

  onLoad(options) {
    this._childId = session.resolveChildId(options)
    // 2026-11-04 审核口径：订单均为线下办理，页面不再出现线上支付入口。
    this.setData({
      childName: decodeURIComponent(options.child_name || ''),
      showPay: false,
      payHint: '本店订单均为线下办理：支付、退款请到店联系馆员。',
    })
    // 2026-12-08 审计 P2-03：原实现先 `showPay:false`，再 `_refreshPayGate()` 按服务端
    // 开关把入口改回 true——与 2026-11-04「订单均为线下办理」的审核口径自相矛盾。
    // 订单页**永久**不展示线上支付入口；线上支付只可能在购买页出现（独立开关）。
  },

  onShow() { this.load() },

  // 批 290B（P1-07 / S682）：订单页支持下拉刷新
  onPullDownRefresh() {
    this.load().finally(() => {
      if (typeof wx.stopPullDownRefresh === 'function') wx.stopPullDownRefresh()
    })
  },

  onRetryLoad() { this.load() },

  async load() {
    const childId = this._childId
    // 批 293（P2-11）：请求序号——onShow 刷新/下拉刷新并发时，迟到的旧响应不得覆盖新结果
    const seq = (this._reqSeq = (this._reqSeq || 0) + 1)
    if (!childId) {
      // 批 287：无孩子时原先直接拿空 child_id 请求 → 422 被渲染成「加载失败」；
      // 订单按孩子查询，先给出明确的「还没有选择孩子」空态。
      this.setData({
        noChild: true, loadError: '', orders: [], filtered: [],
        truncated: false, orderLimit: 0,
      })
      return
    }
    wx.showLoading({ title: '加载中' })
    this.setData({ loadError: '', errorIsDemo: false, noChild: false })
    try {
      // P3（第一百一十六批）：`meta: true` 拿响应头——后端 50 条硬上限原先被静默截断，
      // 家长看到 50 条会当成"全部订单"（平台另有更早的订单，客服被问"我的订单呢"）
      const { rows, meta } = await api.myOrders(childId, { meta: true })
      if (seq !== this._reqSeq) return // 过期响应：丢弃
      const orders = (rows || []).map((o) => ({
        ...o,
        typeText: labels.orderTypeText(o.order_type),  // 唯一映射源（custom 也翻成中文）
        statusText: STATUS_TEXT[o.status] || o.status,
        iconCls: (TYPE_STYLE[o.order_type] || DEFAULT_TYPE_STYLE).cls,
        iconUrl: (TYPE_STYLE[o.order_type] || DEFAULT_TYPE_STYLE).icon,
        refundText: o.refund_status ? (REFUND_STATUS_TEXT[o.refund_status] || o.refund_status) : '',
        depositText: depositRefundText(o),
        timeText: (o.paid_at || o.created_at || '').replace('T', ' ').slice(0, 16),
        // WM12-A：待支付（线上/待人工确认）都可继续发起线上支付
        payable: o.status === 'pending_payment' || o.status === 'pending_manual_confirm',
      }))
      this.setData({
        orders,
        filtered: this._filter(orders, this.data.activeTab),
        truncated: !!meta.truncated,
        orderLimit: meta.limit || 0,
      })
    } catch (e) {
      if (seq !== this._reqSeq) return
      // P2-45：失败**不许**渲染成"暂无订单"（家长会以为订单丢了）
      // 批 290B（P1-10 / S600）：演示态 403 demo_scope 用统一演示提示，不提供无效重试
      this.setData({
        loadError: (e && e.message) || '加载失败',
        errorIsDemo: !!(e && e.errorCode === 'demo_scope'),
        orders: [], filtered: [],
      })
    }
    finally { if (seq === this._reqSeq) wx.hideLoading() }
  },

  _filter(rows, tab) {
    if (tab === 'all') return rows
    if (tab === 'unpaid') return rows.filter((o) => o.status === 'pending_payment' || o.status === 'pending_manual_confirm')
    if (tab === 'paid') return rows.filter((o) => o.status === 'paid')
    return rows.filter((o) => o.status === 'refunded')
  },

  onTab(e) {
    const key = e.currentTarget.dataset.tab
    this.setData({ activeTab: key, filtered: this._filter(this.data.orders, key) })
  },

  // WM12-A：待支付订单继续支付（幂等键=订单号，服务端已支付会直接告知）
  async onPay(e) {
    // 批 293（P3-02）：线上支付入口显式关闭——即使误绑定也不会调 payOrder / 拉起收银台
    if (!ONLINE_PAYMENT_UI_ENABLED) {
      wx.showToast({ title: '本店订单均为线下办理：支付请到店联系馆员。', icon: 'none' })
      return
    }
    if (this.data.paying) return // WM12-C（审查 P2-10）：双击不重复发起
    const orderId = e.currentTarget.dataset.id
    this.setData({ paying: true })
    wx.showLoading({ title: '发起支付' })
    let res = null
    try {
      res = await api.payOrder(orderId)
    } catch (err) {
      wx.hideLoading()
      this.setData({ paying: false })
      return // toast 已弹
    }
    wx.hideLoading()
    this.setData({ paying: false })
    if (res.already_paid || res.instant_paid) {
      wx.showToast({ title: res.already_paid ? '订单已支付' : '支付成功', icon: 'success' })
      this.load()
      return
    }
    const p = res.pay_params || {}
    wx.requestPayment({
      timeStamp: p.timeStamp,
      nonceStr: p.nonceStr,
      package: p.package,
      signType: p.signType,
      paySign: p.paySign,
      success: () => {
        // P2-13（第九轮审查）：与购买页 P2-46 **同口径**——`wx.requestPayment` 的 success 只代表
        // "支付动作完成"，后端入账走异步通知（可能晚几秒）。原先直接 toast「支付成功」+ 刷新列表，
        // 家长看到订单仍是「待支付」会以为没付上再点一次（服务端幂等键兜得住重复扣款，但
        // "说成功却还是待支付"本身就是在骗人）。
        this._confirmPaid(orderId)
      },
      fail: (err) => {
        if (err && err.errMsg && err.errMsg.indexOf('cancel') >= 0) return
        wx.showToast({ title: '支付未完成，可再次点按重试', icon: 'none' })
      },
    })
  },

  /** P2-13：支付后**查单确认**（轮询本页订单列表直到该单 paid）——超时如实说"确认中"。 */
  async _confirmPaid(orderId) {
    wx.showLoading({ title: '确认支付结果', mask: true })
    const deadline = Date.now() + 15000
    let paid = false
    while (Date.now() < deadline) {
      try {
        const rows = await api.myOrders(this._childId)
        const mine = (rows || []).filter((o) => o.id === orderId)[0]
        if (mine && mine.status === 'paid') {
          paid = true
          break
        }
      } catch (e) {
        // 单次查询失败不致命：继续轮询到超时
      }
      await new Promise((resolve) => setTimeout(resolve, 1500))
    }
    wx.hideLoading()
    if (paid) {
      wx.showToast({ title: '支付成功', icon: 'success' })
      this.load()
      return
    }
    // 超时：**不许**说"支付成功"（回执可能还在路上），如实告知去哪儿看结果
    wx.showModal({
      title: '支付结果确认中',
      content: '微信回执可能稍有延迟。请稍后回到本页刷新查看；若已扣款但订单仍显示待支付，请联系馆员处理。',
      showCancel: false,
      confirmText: '我知道了',
      success: () => this.load(),
    })
  },

  onBack() { wx.navigateBack({ delta: 1 }) },
})
