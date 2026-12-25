// pages/activity-pkg/activity-detail/activity-detail.js — 活动详情与报名（WM9）
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const guest = require('../../../utils/guest')
const { loadConfigs, getConfigs, configsFailed } = require('../../../utils/configs')
const media = require('../../../utils/media')
const img = require('../../../utils/img')
const share = require('../../../utils/share')

const LIST_PATH = '/pages/activity-pkg/activity-list/activity-list'
const DETAIL_PATH = '/pages/activity-pkg/activity-detail/activity-detail'
const STATUS_TEXT = {
  enrolled: '已报名', checked_in: '已签到', pending_payment: '待收款确认',
  refund_pending: '退款待审', refunded: '已退款', cancelled: '已取消',
}

Page({
  // P3（第一百一十六批）：封面/配图加载失败兜底——清空该字段 → 走同页既有占位分支
  // （实现与用法见 utils/img.js；`data-img-path` 标的就是这里 setData 的路径）
  onImgError(e) { img.onImgError.call(this, e) },
  data: {
    cfg: getConfigs(),  // 业务口径（后端下发；见 utils/configs.js）
    guest: false,
    activity: null,
    childName: '',
    loading: true,
    loadError: false,
    noChild: false,
    enrolling: false,
    demoMode: false, // 批 303（MINI-02 / S600）：演示模式仅可浏览，隐藏报名/签到码入口
    // 报名状态条（2026-09-20：详情页不再出现二维码，只给状态 + 去「我的入场券」的入口）
    stripTitle: '',
    stripSub: '',
    canShowTicket: false,
    // 图文详情块（2026-09-20 客户需求「像公众号一样」）：paragraph / image 两种
    detailBlocks: [],
  },

  // 批 304：右上角转发给朋友 / 分享到朋友圈（只带公开活动 id，不带孩子/个人参数）
  onShareAppMessage() {
    const a = this.data.activity
    const id = (a && a.id) || this._activityId
    if (id) {
      return share.appMessage({
        title: a && a.title ? `活动：${a.title} · DMK Reading` : 'DMK Reading 线下活动',
        path: `${DETAIL_PATH}?id=${id}`,
      })
    }
    return share.appMessage({ title: 'DMK Reading 线下活动', path: LIST_PATH })
  },
  onShareTimeline() {
    const a = this.data.activity
    const id = (a && a.id) || this._activityId
    if (id) {
      return share.timeline({
        title: a && a.title ? `活动：${a.title} · DMK Reading` : 'DMK Reading 线下活动',
        query: `id=${id}`,
      })
    }
    return share.timeline({ title: 'DMK Reading 线下活动' })
  },

  async onLoad(options) {
    share.showShareMenu()
    this._activityId = Number(options.id)
    const isGuest = guest.isGuest()
    this._isGuest = isGuest
    // 批 311：访客只读活动详情，不需要孩子档案
    // P3（第一百一十三批）：原 `Number(options.child_id)` 在上游传 `child_id=null` 时
    // 得到 NaN → 请求 422（每次进页都弹一次）；统一解析后回落当前孩子，仍无则 null（不报错）
    this._childId = isGuest ? null : session.resolveChildId(options)
    // 批 287：生命周期标志必须在 await 之前落定（原先 await 之后才复位，会把 onShow 已置的
    // true 改回 false，导致第一次返回本页的静默刷新被跳过）
    this._loadedOnce = false
    let demoMode = false
    try { demoMode = !isGuest && wx.getStorageSync('demo_mode') === true } catch (e) { /* storage 读失败按非演示 */ }
    this.setData({ guest: isGuest, childName: decodeURIComponent(options.child_name || ''), demoMode })
    const { configs } = await loadConfigs()
    this.setData({ cfg: configs })
    if (!this._childId && !isGuest) {
      this.setData({ loading: false, noChild: true, activity: null, loadError: false })
      return
    }
    this.load()
  },

  onShow() {
    // 体验必修①：报名/退款/支付确认后回到本页必须看到最新名额与报名态；
    // 首次 onShow（onLoad 后立即触发的那次）不重复拉取。
    // **静默刷新**（2026-09-20 用户报「看图预览返回跳回页面顶部」）：不置 loading，
    // 避免整页卸载重挂丢滚动位置。
    if (this._loadedOnce && this._activityId && (this._childId || this._isGuest) && !this.data.noChild) {
      this.load({ silent: true })
    }
    this._loadedOnce = true
  },

  // 2026-09-20：亮度管理随入场券一起迁到「我的入场券」页（本页不再出示码，也就没有调亮的理由）

  // silent=true：**不显示骨架屏**，直接在原页面上换数据。
  // 为什么必须这样（用户 2026-09-20 实测报障）：看图预览返回会触发 onShow → 重载；
  // 若此时把 loading 置 true，`<loading-skeleton>` 与正文是互斥的 wx:if，
  // 整页会被卸载再重挂 → **滚动位置被清空，页面跳回活动最上面**。
  // 规则：骨架屏只在"首次进入 / 出错重试"出现，回页刷新一律静默。
  async load({ silent = false } = {}) {
    const childId = this._childId
    const isGuest = !!this._isGuest || guest.isGuest()
    if (!childId && !isGuest) {
      this._loadSeq = (this._loadSeq || 0) + 1
      this.setData({ loading: false, noChild: true, loadError: false, activity: null })
      return
    }
    const seq = (this._loadSeq = (this._loadSeq || 0) + 1)
    if (!silent) this.setData({ loading: true })
    this.setData({ loadError: false, noChild: false })
    try {
      const a = await api.activityDetail(this._activityId, childId)
      if (seq !== this._loadSeq) return // 旧请求响应：丢弃
      // 批 287：报名入口还要看活动是否已开始（is_past 口径是"开始已过 24 小时"，
      // 当天已开始的活动仍显示可报名，点下去必被后端拒）。
      const started = typeof a.started === 'boolean'
        ? a.started
        : (() => {
            const t = new Date(String(a.start_at || '').replace(/-/g, '/')).getTime()
            return !!t && t <= Date.now()
          })()
      // S4 双保险：终态记录（refunded/cancelled）不占报名入口位——后端 map 已仅回
      // 活跃态，此处防御对齐（终态置 null → "立即报名"入口恢复）
      const ACTIVE = ['pending_payment', 'enrolled', 'checked_in', 'refund_pending']
      if (a.my_enrollment && ACTIVE.indexOf(a.my_enrollment.status) === -1) {
        a.my_enrollment = null
      }
      // 批 303（MINI-02 / S600）：演示态双保险——即使旧后端仍回填真实报名，详情页也不展示/不使用
      if (this.data.demoMode || isGuest) a.my_enrollment = null
      // RB（插修 17）：hero 封面拼 token（书封面正解同款——断链第三处收口）
      a.cover_url = a.cover_url ? media.fullUrl(a.cover_url, true) : ''
      // 时间去掉秒级精度（2026-09-16 01:38:32 → 2026-09-16 01:38）
      if (a.start_at) a.start_at = String(a.start_at).replace('T', ' ').slice(0, 16)
      if (a.end_at) a.end_at = String(a.end_at).replace('T', ' ').slice(0, 16)
      a.started = started
      a.enroll_block_reason = a.enroll_block_reason || ''
      this.setData({
        activity: a,
        ...this._stripOf(a.my_enrollment, a.is_past),
        detailBlocks: this._blocksOf(a),
      })
    } catch (e) {
      if (seq !== this._loadSeq) return
      // F-M11 族：加载失败必须有错误态+重试，不许整页空白
      this.setData({ loadError: true })
    }
    finally { if (seq === this._loadSeq) this.setData({ loading: false }) }
  },

  onRetryLoad() { this.load() },

  // 报名状态条：详情页只讲"了解与报名"，出示签到码在独立页（客户 2026-09-20 口径）
  _stripOf(mine, isPast) {
    if (!mine) return { stripTitle: '', stripSub: '', canShowTicket: false }
    // 文案只说"什么时候做什么"，不指路到用户看不到的入口（用户 2026-09-20 反馈：
    // 原先写"签到码在「我的入场券」里"——那是页面名，前端没有这个入口，而按钮就在右边，
    // 属于"脱裤子放屁还找不到裤子"）
    const MAP = {
      enrolled: ['已报名', '活动当天点右侧「出示签到码」给馆员扫'],
      pending_payment: ['待收款确认', '名额已保留；馆员确认收款后即可出示签到码'],
      checked_in: ['已签到', '欢迎参加，祝阅读愉快'],
      refund_pending: ['退款审核中', '审核通过后名额释放'],
    }
    const hit = MAP[mine.status] || ['报名状态未同步', '请稍后重试或联系馆员']
    // 只有"已报名未签到"才需要出示码；已签到/待收款/退款中都不给入口
    // 往期活动不给出示入口（活动已过，场馆不再扫码）
    return {
      stripTitle: hit[0],
      stripSub: hit[1],
      canShowTicket: !isPast && mine.status === 'enrolled',
    }
  },

  // 图文块（后端已把图片块转成带 token 的 URL；这里只做防御性过滤 + 收集预览图列表）
  _blocksOf(a) {
    const raw = (a && a.detail_blocks) || []
    const out = []
    raw.forEach((b) => {
      if (!b || !b.type) return
      if (b.type === 'paragraph' && b.text) out.push({ type: 'paragraph', text: b.text })
      else if (b.type === 'image' && b.image_url) {
        // ⚠️ 必须走 media.fullUrl：后端给的是**相对路径**，小程序 <image> 需要绝对 URL + token
        // （封面同一处理；漏这一步就是"图全都不显示"——图文上线首日实测踩到）
        out.push({
          type: 'image',
          image_url: media.fullUrl(b.image_url, true),
          caption: b.caption || '',
        })
      }
    })
    this._previewUrls = out.filter((b) => b.type === 'image').map((b) => b.image_url)
    return out
  },

  // 点图全屏预览（可左右滑动看完整组图——家长最常做的动作）
  onPreviewImage(e) {
    const url = e.currentTarget.dataset.src
    if (!url) return
    wx.previewImage({ current: url, urls: this._previewUrls || [url] })
  },

  goTicket() {
    if (this.data.guest || this.data.demoMode) return
    const mine = this.data.activity && this.data.activity.my_enrollment
    if (!mine) return
    wx.navigateTo({
      url: `/pages/activity-pkg/ticket/ticket?enrollment_id=${mine.id}&child_id=${this._childId}`,
    })
  },

  goMembership() {
    const a = this.data.activity || {}
    const title = a.title ? `&activity_title=${encodeURIComponent(a.title)}` : ''
    wx.navigateTo({
      url: `/pages/member-pkg/purchase/purchase?from=${guest.isGuest() ? 'guest_activity_detail' : 'member'}&activity_id=${this._activityId}${title}`,
    })
  },

  goLogin() {
    guest.exitToLogin()
  },

  // 批 317：仅有 99 元亲子活动（enroll_rule=non_member_once）访客可微信手机号登记；其他活动仍去会员服务页
  onGuestEnroll() {
    const a = this.data.activity || {}
    if (a.enroll_rule !== 'non_member_once') {
      this.goMembership()
      return
    }
    if (a.is_past) {
      wx.showToast({ title: '往期活动仅供回顾', icon: 'none' })
      return
    }
    if (a.started) {
      wx.showToast({ title: '活动已开始，无法报名', icon: 'none' })
      return
    }
    if (a.full) {
      wx.showToast({ title: '名额已满（可到店咨询）', icon: 'none' })
      return
    }
    const title = a.title ? `&activity_title=${encodeURIComponent(a.title)}` : ''
    wx.navigateTo({
      url: `/pages/activity-pkg/visitor-signup/visitor-signup?activity_id=${this._activityId}${title}`,
    })
  },

  async onEnroll() {
    const { activity, enrolling } = this.data
    if (enrolling || !activity) return
    // 批 311/317：访客点报名 → 99 元亲子活动走微信手机号登记，其他活动跳会员服务页
    if (guest.isGuest() || this.data.guest) { this.onGuestEnroll(); return }
    // 批 303（MINI-02 / S600）：演示态只读——底部按钮已禁用，这里再兜一层
    if (this.data.demoMode) {
      wx.showToast({ title: '演示模式仅可浏览，报名需到店建档入会', icon: 'none' })
      return
    }
    const mine = activity.my_enrollment
    if (mine && ['enrolled', 'pending_payment', 'checked_in', 'refund_pending'].indexOf(mine.status) !== -1) {
      wx.showToast({ title: '已报名过此活动', icon: 'none' })
      return
    }
    if (activity.started) {
      wx.showToast({ title: '活动已开始，无法报名', icon: 'none' })
      return
    }
    if (activity.full) {
      wx.showToast({ title: '名额已满（可到店咨询）', icon: 'none' })
      return
    }
    if (activity.enroll_block_reason) {
      wx.showToast({ title: activity.enroll_block_reason, icon: 'none' })
      return
    }
    this.setData({ enrolling: true })
    try {
      const r = await api.enrollActivity(this._activityId, this._childId)
      if (r.order_id) {
        wx.showModal({
          title: '报名成功（待收款）',
          content: `名额已保留，请到店缴纳活动费 ${this.data.activity.fee_display} 完成报名（馆员确认收款后入场券生效）。`,
          showCancel: false,
        })
      } else {
        wx.showModal({
          title: '报名成功',
          content: '报名成功！活动当天在活动页「我的报名」里点「出示签到码」，出示给馆员扫码即可。',
          showCancel: false,
        })
      }
      this.load({ silent: true })
    } catch (e) { /* toast 已弹（已满/仅会员/重复报名等） */ }
    finally { this.setData({ enrolling: false }) }
  },

  async onCancel() {
    if (guest.isGuest() || this.data.guest) { this.goMembership(); return }
    const activity = this.data.activity
    const mine = activity && activity.my_enrollment
    if (!mine || this._acting) return
    if (this.data.demoMode) return
    // 批 290A（P0-07 / S681）：已开始活动后端必拒，入口直接拦截
    if (activity.started) {
      wx.showToast({ title: '活动已开始，无法取消报名', icon: 'none' })
      return
    }
    this._acting = true
    try {
      const res = await wx.showModal({
        title: '取消报名', content: '确定取消本次报名？（名额立即释放）',
      })
      if (!res || !res.confirm) return
      await api.cancelEnrollment(mine.id, this._childId)
      wx.showToast({ title: '已取消', icon: 'success' })
      this.load({ silent: true })
    } catch (e) { /* toast 已弹 */ }
    finally { this._acting = false }
  },

  async onRefund() {
    if (guest.isGuest() || this.data.guest) { this.goMembership(); return }
    const activity = this.data.activity
    const mine = activity && activity.my_enrollment
    if (!mine || this._acting) return
    if (this.data.demoMode) return
    // 批 290A（P0-07 / S681）：已开始活动后端必拒，入口直接拦截
    if (activity.started) {
      wx.showToast({ title: '活动已开始，无法申请退款', icon: 'none' })
      return
    }
    // F-M16 已闭环（第八轮 E 批剩余）：退款时限由 `/api/miniapp/configs` 下发
    // （后端键 activity_refund_cutoff_hours，与活动域退款判定同一份值）——不再写死 2 小时。
    const cutoffHours = this.data.cfg.activity_refund_cutoff_hours
    this._acting = true
    try {
      const res = await wx.showModal({
        title: '申请退款',
        content: `未签到且距开始超过 ${cutoffHours} 小时可申请全额退款（管理员审核后到账）。`
          + (configsFailed() ? '\n（时限暂未取到，以馆内公示为准）' : ''),
        confirmText: '申请退款',
      })
      if (!res || !res.confirm) return
      await api.refundApplyEnrollment(mine.id, this._childId)
      wx.showToast({ title: '已提交，等待审核', icon: 'none' })
      this.load({ silent: true })
    } catch (e) { /* toast 已弹（已签到/临期/已开始等） */ }
    finally { this._acting = false }
  },

})
