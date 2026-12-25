// pages/member-pkg/purchase/purchase.js — 到店会员服务与方案说明（批 311 重排）
// 口径：
// ① 服务方案、费用、时长、押金与首场活动费一律读公开引导接口
//    `GET /api/miniapp/membership/guide`（后端配置中心同源，本页零硬编码金额）；
// ② 公开页：访客无需孩子档案也能查看门店信息与两档方案，引导到店参加亲子活动；
// ③ 审核口径：小程序不提供线上支付，页面只展示方案与到店办理指引。
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const guest = require('../../../utils/guest')
const { brandDisplay } = require('../../../utils/brand')

// 批 293（P3-02）：审核口径明确小程序不提供线上支付，本页只展示方案与到店办理。
// 支付实现保留供日后恢复时复用，但用显式开关关死——即使误绑定入口也不会建单/拉起收银台。
const ONLINE_PAYMENT_UI_ENABLED = false

const PLAN_FEATURES = {
  observation_fee: [
    '馆内借阅与阅读空间体验',
    '随书配套音频与阅读小挑战',
    '到期后可到店转为年度正式会员',
  ],
  formal_fee: [
    '馆藏借阅与预约',
    '完整阅读成长记录与徽章',
    '线下亲子活动优先报名',
  ],
}

function decodeOption(value) {
  try {
    return decodeURIComponent(value || '')
  } catch (e) {
    return value || ''
  }
}

Page({
  data: {
    guest: false,
    isGuest: false,
    loading: true,
    loadError: '',
    contextTip: '',
    storeName: '',
    address: '',
    hours: '',
    phone: '',
    hasAddress: false,
    plans: [],
    depositText: '以馆内公示为准',
    firstActivityText: '以馆内公示为准',
    secondChildText: '',
  },

  onLoad(options = {}) {
    const from = options.from || ''
    const isGuest = guest.isGuest()
    const tip = this._buildContextTip(
      from,
      decodeOption(options.book_title),
      decodeOption(options.activity_title),
      isGuest,
      decodeOption(options.phone_masked)
    )
    this.setData({ guest: isGuest, isGuest, contextTip: tip })
    this.loadGuide()
  },

  _buildContextTip(from, bookTitle, activityTitle, isGuest, phoneMasked) {
    const isGuestContext = isGuest || String(from).indexOf('guest') === 0
    if (!isGuestContext) return ''
    if (from === 'guest_activity_signup') {
      const phone = phoneMasked ? `（授权手机号 ${phoneMasked}）` : ''
      return activityTitle
        ? `活动报名已登记${phone}：到店后向馆员报手机号即可签到，会员服务到店办理。`
        : `活动报名已登记${phone}：到店后向馆员报手机号即可签到。`
    }
    if (from === 'guest_audio' || bookTitle) {
      return bookTitle
        ? `想听《${bookTitle}》的音频？到店办理会员服务后即可借阅收听。`
        : '想听音频？到店办理会员服务后即可借阅收听。'
    }
    if (String(from).indexOf('activity') !== -1 || activityTitle) {
      return activityTitle
        ? `想报名「${activityTitle}」？到店办理会员服务后即可参加线下亲子活动。`
        : '想报名线下亲子活动？到店办理会员服务后由馆员协助安排。'
    }
    return '欢迎先带孩子来馆里看看，馆员会协助选择观察期会员或年度正式会员。'
  },

  async loadGuide() {
    if (this._loading) return
    this._loading = true
    this.setData({ loading: true, loadError: '' })
    try {
      const guide = await api.getMembershipGuide()
      if (!guide) throw new Error('会员服务信息加载失败')
      this._applyGuide(guide)
    } catch (e) {
      this.setData({
        loading: false,
        loadError: (e && e.message) || '会员服务信息加载失败',
      })
    } finally {
      this._loading = false
    }
  },

  _applyGuide(guide) {
    const amountText = (value) => (Number(value) > 0 ? `￥${Number(value)}` : '以馆内公示为准')
    const plans = (guide.plans || []).map((p) => ({
      order_type: p.order_type,
      label: p.label,
      badge: p.badge || '',
      badgeCls: p.order_type === 'formal_fee' ? 'plan-badge-gold' : 'plan-badge-soft',
      amount: Number(p.amount) || 0,
      hasAmount: Number(p.amount) > 0,
      periodText: Number(p.period_days) > 0 ? `${p.period_days} 天` : '',
      features: PLAN_FEATURES[p.order_type] || [],
    }))
    const percent = Number(guide.second_child_discount_percent) || 0
    const address = guide.address || ''
    const phone = guide.phone || ''
    this.setData({
      loading: false,
      loadError: '',
      storeName:
        brandDisplay(guide.store_name) || brandDisplay(guide.name) || 'DMK Reading 线下馆',
      address: address || '地址请先电话联系门店确认',
      hours: guide.hours || '营业时间请电话咨询门店',
      phone,
      hasAddress: !!address,
      plans,
      depositText: amountText(guide.deposit_amount),
      firstActivityText: amountText(guide.first_activity_fee),
      secondChildText:
        percent > 0 && percent < 100
          ? `同账号第二个孩子按 ${percent}% 收取服务费（到店核定）`
          : '',
    })
  },

  onRetryLoad() {
    this.loadGuide()
  },

  onCopyAddress() {
    if (!this.data.hasAddress) {
      wx.showToast({ title: '门店地址待确认，请先联系门店', icon: 'none' })
      return
    }
    wx.setClipboardData({
      data: this.data.address,
      success: () => wx.showToast({ title: '门店地址已复制', icon: 'none' }),
    })
  },

  onCallStore() {
    if (!this.data.phone) {
      wx.showToast({ title: '门店电话待确认，请到店咨询', icon: 'none' })
      return
    }
    wx.makePhoneCall({
      phoneNumber: this.data.phone,
      fail: () => wx.showToast({ title: `请手动拨打 ${this.data.phone}`, icon: 'none' }),
    })
  },

  goActivities() {
    wx.navigateTo({ url: '/pages/activity-pkg/activity-list/activity-list' })
  },

  goLogin() {
    guest.exitToLogin()
  },

  // 兼容既有验收脚本与旧入口：不创建订单、不发起支付
  onBuy() {
    if (!ONLINE_PAYMENT_UI_ENABLED) {
      this.onStoreGuide()
      return
    }
  },

  async _payOrder() {
    if (!ONLINE_PAYMENT_UI_ENABLED) return
  },

  onStoreGuide() {
    wx.showModal({
      title: '到店办理',
      content: '请携带孩子到店，由馆员核定方案与服务费后办理；也可按门店公示的联系方式联系馆员。',
      showCancel: false,
      confirmText: '我知道了',
    })
  },

  // 保留会话引用：页面仍使用 session 展示登录态判断（顶层 require 不得删除）
  _isLoggedIn() {
    return session.isLoggedIn()
  },
})
