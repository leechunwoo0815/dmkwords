// pages/member-pkg/purchase/purchase.js — 会员购买/续费（WM12-A：接通线上支付）
// 口径：
// ① 价格一律配置下发（GET /api/miniapp/payment/plans），本页零硬编码金额；
// ② **iOS 不给支付入口**（微信虚拟商品合规）——iOS 只见价格 + 到店引导；
// ③ 下单价以服务端下单时重算为准（本页展示价只是展示，二孩折扣按下单时刻判定）；
// ④ WM12-C（审查 P0-3，用户裁定）：**线上支付只允许已绑微信的家长**——服务端
//    `can_pay_online=false`（手机号登录且未绑微信）时本页不出现「立即开通」，
//    只给"请用微信一键登录"的引导（点了必 422，入口就不该存在）。
const api = require('../../../utils/api')
const { isIOS } = require('../../../utils/platform')
const requestKey = require('../../../utils/request-key')
const orderKeyStore = require('../../../utils/order-key-store')
const session = require('../../../utils/session')

// 批 293（P3-02）：审核口径明确小程序不提供线上支付，本页只展示方案与到店办理。
// 支付实现保留供日后恢复时复用，但用显式开关关死——即使误绑定入口也不会建单/拉起收银台。
const ONLINE_PAYMENT_UI_ENABLED = false

// 2026-11-04 审核口径：小程序不提供在线支付，会员服务费一律到店缴纳。
// 本页只展示"服务方案 + 费用标准 + 到店办理指引"，不出现购买/在线支付/开通/续费字样。
const HINT_STORE = '本页仅展示会员服务方案与费用标准；请携孩子到店，由馆员核定后缴纳会员服务费。'

// 方案名称与卖点（价格与可用性来自服务端；名称不沿用"会员费/开通/购买"口径）
const PLAN_LABELS = {
  observation_fee: '体验借阅服务',
  formal_fee: '年度借阅服务',
  first_activity_fee: '首场活动服务',
  deposit: '图书借阅押金',
}

const PLAN_FEATURES = {
  observation_fee: [
    '面向新到店孩子的体验借阅服务',
    '到店借阅 + 随书配套音频与阅读小挑战',
    '到期后可到店办理年度借阅服务',
  ],
  formal_fee: [
    '全馆藏书借阅额度与预约',
    '等级/积分/榜单/护照完整成长体系',
    '馆内活动优先报名',
  ],
  first_activity_fee: ['每个账号限一次', '活动在馆内线下举行，费用到店缴纳'],
  deposit: ['借阅前需缴纳，退会时按规则到店退还', '押金扣减明细可在押金页查看'],
}


Page({
  data: {
    childId: 0,
    childName: '',
    isIOS: false,
    showPay: false,      // 非 iOS + 服务端开着线上支付 + 家长已绑微信 → 才出现「立即开通」
    canPayOnline: false, // WM12-C：服务端判据（家长是否已绑微信）
    payBlocked: '',      // '' | off（未开通道）| login（未绑微信）| ios
    paying: false,       // WM12-C（审查 P2-10）：请求期间禁止重复点击
    headHint: HINT_STORE,
    paymentEnabled: true,
    plans: [],
    loading: true,
    // P2-15（第九轮审查）：取数失败必须自成一态——原先 catch 只关 loading，页面于是只剩
    // 首屏默认文案 `HINT_STORE`（"iOS 端不提供在线开通"）+ 空方案列表：**把网络故障讲成了
    // 平台政策**（家长以为线上开通被下掉了），且没有重试入口。
    loadError: '',
    noChild: false,
  },

  onLoad(options) {
    // options 优先；缺失时回落到本地 currentChildId（登录/切孩子时已写入）
    const childId = session.resolveChildId(options)
    this.setData({
      childId,
      childName: decodeURIComponent(options.child_name || ''),
      isIOS: isIOS(),
      noChild: !childId,
    })
  },

  onShow() {
    if (!this.data.childId) {
      this.setData({ loading: false, noChild: true, plans: [], loadError: '' })
      return
    }
    this.setData({ noChild: false })
    this.loadPlans()
  },

  async loadPlans() {
    if (!this.data.childId) {
      this.setData({ loading: false, noChild: true })
      return
    }
    this.setData({ noChild: false })
    wx.showLoading({ title: '加载中' })
    try {
      const res = await api.getPaymentPlans(this.data.childId)
      const plans = (res.items || []).map((p) => ({
        order_type: p.order_type,
        label: PLAN_LABELS[p.order_type] || p.label,
        // 年度借阅服务用金色徽章（沿用改版前的视觉区分；类名由 JS 给出，wxss 里必须有定义——R16b）
        badgeCls: p.order_type === 'formal_fee' ? 'plan-badge-gold' : '',
        // 2026-11-04 审核口径：保留费用标准（线下会员费照收），但明确"到店缴纳"，不出现"购买/在线支付"
        priceText: p.amount
          ? `${p.order_type === 'deposit' ? '押金' : '服务费'} ￥${p.amount}（到店缴纳）`
          : `${p.order_type === 'deposit' ? '押金' : '服务费'}以到店公示为准`,
        available: !!p.available,
        reason: p.reason || '',
        features: PLAN_FEATURES[p.order_type] || [],
      }))
      this.setData({
        plans,
        // 页面不再提供任何线上支付入口；保留字段供旧代码路径引用，但恒为 false。
        showPay: false,
        payBlocked: 'off',
        headHint: HINT_STORE,
        loading: false,
        loadError: '',
      })
    } catch (e) {
      // P2-15：失败自成一态（error-view + 重试），**不准**把失败渲染成"iOS 不提供"这类语义结论
      this.setData({
        loading: false,
        loadError: (e && e.message) || '会员方案加载失败',
        plans: [],
      })
    }
    finally { wx.hideLoading() }
  },

  onRetryLoad() { this.loadPlans() },

  // 下单 → 拉起支付（两步：先建单让服务端算价，再发起支付拿 pay_params）
  async onBuy(e) {
    // 批 293（P3-02）：开关关闭时绝不发起下单/支付（本页当前 WXML 也无购买按钮绑定）
    if (!ONLINE_PAYMENT_UI_ENABLED) {
      this.onStoreGuide()
      return
    }
    // 2026-10-12 审查 P1：建单阶段也要挡重复点击（`_creating` 与 `_payOrder` 的 `paying` 分开，
    // 否则置位 paying 会让 _payOrder 直接 return 跳过支付）
    // P2-46：支付结果确认期间**锁住购买入口**（确认中再建单 = 再扣一次款）
    if (this.data.paying || this._creating || this._confirming) return
    const orderType = e.currentTarget.dataset.type
    const plan = (this.data.plans || []).filter((p) => p.order_type === orderType)[0]
    if (!plan || !plan.available) {
      wx.showToast({ title: (plan && plan.reason) || '暂不可购买', icon: 'none' })
      return
    }
    // 建单请求在途时快速连点会建出两笔待支付订单（服务端建单无查重）；`mask:true` 挡住点击穿透。
    // 批 290A（P0-10 / S616）：幂等键本地持久化，支付失败/断网/退出重进后重试仍复用同键；
    // 只有支付明确成功（含已支付）或订单终态才清除（见 order-key-store.js）。
    const clientRequestId = orderKeyStore.getOrCreate(
      this.data.childId,
      orderType,
      () => requestKey.next('order'),
    )
    this._creating = true
    wx.showLoading({ title: '创建订单', mask: true })
    let order = null
    try {
      order = await api.createOnlineOrder(this.data.childId, orderType, clientRequestId)
    } catch (e) {
      wx.hideLoading()
      this._creating = false
      return // toast 已弹
    }
    wx.hideLoading()
    this._creating = false
    if (order && (order.status === 'cancelled' || order.status === 'refunded')) {
      // 旧键对应已终态订单：丢弃并提示重新发起（避免反复支付一张废单）
      orderKeyStore.clear(this.data.childId, orderType)
      wx.showToast({ title: '原订单已失效，请重新发起', icon: 'none' })
      this.loadPlans()
      return
    }
    await this._payOrder(order.id, orderType)
  },

  // 发起支付：mock 通道服务端即时到账（无 pay_params）；真通道拉起 wx.requestPayment
  async _payOrder(orderId, orderType) {
    if (!ONLINE_PAYMENT_UI_ENABLED) return
    if (this.data.paying) return // WM12-C（审查 P2-10）：双击不产生两个预支付单
    this.setData({ paying: true })
    wx.showLoading({ title: '发起支付' })
    let res = null
    try {
      res = await api.payOrder(orderId)
    } catch (e) {
      wx.hideLoading()
      this.setData({ paying: false })
      return // toast 已弹；保留幂等键供重试复用同一订单
    }
    wx.hideLoading()
    this.setData({ paying: false })
    if (res.already_paid || res.instant_paid) {
      if (orderType) orderKeyStore.clear(this.data.childId, orderType)
      wx.showToast({ title: res.already_paid ? '订单已支付' : '支付成功', icon: 'success' })
      this.loadPlans()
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
        // P2-46（第八轮）：**wx.requestPayment 的 success 只代表"支付动作完成"，
        // 不代表后端已入账**——真通道是异步通知，回调可能晚几秒。
        // 原先这里直接 toast「支付成功」+ 刷新方案列表：回调未到时方案仍显示可买，
        // 家长再点一次 → 建第二笔并**再扣一次款**（formal_fee 提前续费还会 +365 天）。
        // 现在改为**查单确认**：轮询订单状态直到 paid（或超时如实告知"确认中"），
        // 期间锁住购买入口，确认后再刷会员态。
        this._confirmPaid(orderId, orderType)
      },
      fail: (err) => {
        // 用户主动取消不是错误：只在真失败时提示
        if (err && err.errMsg && err.errMsg.indexOf('cancel') >= 0) return
        wx.showToast({ title: '支付未完成，可在「我的订单」继续', icon: 'none' })
      },
    })
  },

  /** P2-46：支付后**查单确认**（轮询订单状态）→ 刷新会员态与方案列表；超时如实说"确认中"。 */
  async _confirmPaid(orderId, orderType) {
    this._confirming = true
    wx.showLoading({ title: '确认支付结果', mask: true })
    const deadline = Date.now() + 15000
    let paid = false
    while (Date.now() < deadline) {
      try {
        const rows = await api.myOrders(this.data.childId)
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
    this._confirming = false
    if (paid) {
      if (orderType) orderKeyStore.clear(this.data.childId, orderType)
      wx.showToast({ title: '支付成功', icon: 'success' })
      // 刷会员态（会员到期日/状态变了）+ 方案列表（已购方案应由服务端判为不可再买）
      await session.refreshChildren(true)
      this.loadPlans()
      return
    }
    // 超时：**不许**说"支付成功"（可能还在回调路上），如实告知去哪儿看结果
    wx.showModal({
      title: '支付结果确认中',
      content: '银行/微信回执可能稍有延迟。请稍后到「我的订单」查看结果；若已扣款但订单未更新，请联系馆员处理。',
      showCancel: false,
      confirmText: '我知道了',
      success: () => this.loadPlans(),
    })
  },

  onStoreGuide() {
    wx.showModal({
      title: '到店办理',
      content: '请携带孩子到店，由馆员核定方案与价格后办理；也可按门店公示的联系方式联系馆员。',
      showCancel: false,
      confirmText: '我知道了',
    })
  },

  goOrders() {
    wx.navigateTo({
      url: `/pages/order-pkg/order-history/order-history?child_id=${this.data.childId}` +
        `&child_name=${encodeURIComponent(this.data.childName)}`,
    })
  },
})
