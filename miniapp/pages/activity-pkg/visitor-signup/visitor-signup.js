// pages/activity-pkg/visitor-signup/visitor-signup.js — 访客 99 元亲子活动手机号授权登记（批 317）
// 口径：只有 enroll_rule=non_member_once 活动可访客登记；手机号走微信 getPhoneNumber 授权（不手输）；
// 明示「仅用于本次活动现场签到核验，不用于营销或其他用途，不向第三方提供」；登记成功后跳会员服务页。
const api = require('../../../utils/api')
const guest = require('../../../utils/guest')

Page({
  data: {
    loading: true,
    loadError: '',
    activity: null,
    eligible: false,
    eligibilityTip: '',
    agreed: false,
    submitting: false,
    authError: '',
  },

  onLoad(options = {}) {
    this._activityId = Number(options.activity_id) || 0
    this._activityTitle = decodeURIComponent(options.activity_title || '')
    if (!guest.isGuest()) {
      wx.reLaunch({ url: '/pages/login/login' })
      return
    }
    this.loadActivity()
  },

  async loadActivity() {
    if (!this._activityId) {
      this.setData({ loading: false, loadError: '活动信息缺失' })
      return
    }
    this.setData({ loading: true, loadError: '', authError: '' })
    try {
      const a = await api.activityDetail(this._activityId, null)
      if (!a) throw new Error('活动不存在')
      const eligible =
        a.enroll_rule === 'non_member_once' &&
        a.status === 'published' &&
        !a.started &&
        !a.is_past &&
        !a.full
      let eligibilityTip = ''
      if (a.enroll_rule !== 'non_member_once') {
        eligibilityTip = '仅 99 元亲子体验活动支持访客手机号登记，请到店办理会员服务。'
      } else if (a.status !== 'published' || a.is_past) {
        eligibilityTip = '活动已结束或已取消，请到店咨询其他活动。'
      } else if (a.started) {
        eligibilityTip = '活动已开始，无法登记；可到店咨询。'
      } else if (a.full) {
        eligibilityTip = '名额已满（可到店咨询）。'
      }
      this.setData({
        loading: false,
        activity: {
          ...a,
          start_at: String(a.start_at || '').replace('T', ' ').slice(0, 16),
          end_at: a.end_at ? String(a.end_at).replace('T', ' ').slice(0, 16) : '',
        },
        eligible,
        eligibilityTip,
      })
    } catch (e) {
      this.setData({ loading: false, loadError: (e && e.message) || '活动信息加载失败' })
    }
  },

  toggleAgreed() {
    this.setData({ agreed: !this.data.agreed, authError: '' })
  },

  goPrivacy() {
    wx.navigateTo({ url: '/pages/agreement/privacy-policy/privacy-policy' })
  },

  goPurchase() {
    const title = this._activityTitle || (this.data.activity && this.data.activity.title) || ''
    const titleQ = title ? `&activity_title=${encodeURIComponent(title)}` : ''
    wx.redirectTo({
      url: `/pages/member-pkg/purchase/purchase?from=guest_activity_detail&activity_id=${this._activityId}${titleQ}`,
    })
  },

  // 批 317 自检：访客登记页可直接退出访客回登录页
  goLogin() {
    guest.exitToLogin()
  },

  async onGetPhoneNumber(e) {
    if (this.data.submitting || !this.data.eligible) return
    if (!this.data.agreed) {
      wx.showToast({ title: '请先阅读并勾选同意《隐私政策》', icon: 'none' })
      return
    }
    const detail = (e && e.detail) || {}
    if (!detail.code) {
      const errMsg = detail.errMsg || ''
      const errno = Number(detail.errno) || 0
      const blocked =
        errno === 103 ||
        errno === 104 ||
        errMsg.indexOf('deny') >= 0 ||
        errMsg.indexOf('cancel') >= 0 ||
        errMsg.indexOf('privacy') >= 0
      this.setData({
        authError: blocked
          ? '未授权手机号，无法登记。可重新点击授权，或到店办理。'
          : '手机号授权未完成，请重试或到店办理。',
      })
      return
    }
    this.setData({ submitting: true, authError: '' })
    try {
      const res = await api.visitorEnroll(this._activityId, detail.code)
      if (res && res.status === 'checked_in') {
        wx.showModal({
          title: '已签到',
          content: '该微信手机号已登记并签到，无需重复登记。',
          showCancel: false,
        })
        return
      }
      const title =
        this._activityTitle || (this.data.activity && this.data.activity.title) || ''
      const mask = res && res.phone_masked
        ? `&phone_masked=${encodeURIComponent(res.phone_masked)}`
        : ''
      wx.showToast({
        title: res && res.already ? '此前已登记，到店签到即可' : '报名登记成功',
        icon: 'success',
      })
      wx.redirectTo({
        url: `/pages/member-pkg/purchase/purchase?from=guest_activity_signup&activity_id=${this._activityId}&activity_title=${encodeURIComponent(title)}${mask}`,
      })
    } catch (err) {
      this.setData({ authError: (err && err.message) || '报名登记失败，请重试或到店办理' })
    } finally {
      this.setData({ submitting: false })
    }
  },
})
