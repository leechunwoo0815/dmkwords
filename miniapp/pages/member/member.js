// pages/member/member.js — 我的（WM6：家长信息 + 孩子切换 + 入口 + 退出）
const api = require('../../utils/api')
const { loadConfigs, getConfigs } = require('../../utils/configs')
const session = require('../../utils/session')
const { MEMBER_STATUS_TEXT } = require('../../utils/labels')

Page({
  data: {
    cfg: getConfigs(),  // 业务口径（后端下发；见 utils/configs.js）
    parent: null,
    children: [],
    currentChild: null,
    statusText: '',
    // 头像库 v2（第两百批）：主题套装（海洋/宇宙/森林/甜点）+ 宫格选择弹层
    avatarSets: [],
    activeAvatarSet: '',
    avatarOptions: [],
    showAvatarPicker: false,
  },

  async onShow() {
    if (!session.ensureLogin()) return
    const { configs } = await loadConfigs()
    this.setData({ cfg: configs })
    if (typeof this.getTabBar === 'function' && this.getTabBar()) {
      this.getTabBar().setData({ selected: 4 })
      // B8（2026-10-28）：刷新交给组件 pageLifetimes.show（此处再调会与它重复请求）
    }
    this.refresh()
  },

  async refresh() {
    // 2026-09-16：先向服务端同步孩子列表（后台改了头像/会员到期 → 本地缓存必须跟上）。
    // 静默失败：拿不到就沿用旧缓存，绝不把页面打空；与 app.onShow 的并发去重见 session。
    await session.refreshChildren()
    const parent = session.getParent()
    const children = session.getChildren().map((c) => ({
      ...c,
      statusText: MEMBER_STATUS_TEXT[c.member_status] || c.member_status,
    }))
    const currentChild = session.getCurrentChild()
    // 批 287：切孩子（或孩子头像被更新）时重定位到当前头像所在套装；同一孩子/同一头像下
    // 保留用户正在浏览的套装 tab（原先只在首帧算一次，切孩子后仍停在上一个孩子的套装）。
    // 清单为生成物（源：backend .../art_avatar.py）——不手写，防三端漂移
    const sets = this.data.avatarSets.length
      ? this.data.avatarSets
      : (require('../../utils/avatars').AVATAR_SETS || [])
    const childKey = currentChild ? `${currentChild.id}:${currentChild.avatar || ''}` : ''
    const activeAvatarSet = this._avatarChildKey !== childKey
      ? this._setForAvatar(sets, currentChild && currentChild.avatar)
      : this.data.activeAvatarSet
    this._avatarChildKey = childKey
    this.setData({
      avatarSets: sets,
      activeAvatarSet,
      avatarOptions: this._avatarOptions(sets, activeAvatarSet, currentChild),
    })
    const expireLine = this._expireLine(currentChild)
    this.setData({
      parent,
      children,
      currentChild,
      statusText: currentChild ? (MEMBER_STATUS_TEXT[currentChild.member_status] || currentChild.member_status) : '',
      expireLine,
      expireWarn: expireLine.indexOf('即将到期') > -1,
    })
  },

  _expireLine(c) {
    // P1-6（第九轮审查）：`return` 裸返回 = `undefined`，而调用方紧接着 `.indexOf('即将到期')`
    // → 无孩家长进「我的」页必抛 TypeError 整页白屏。所有分支必须返回**字符串**。
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return '' } // F-L17/T34 ''
    const fmt = (d) => {
      const dt = new Date(String(d).replace(/-/g, '/'))
      const m = String(dt.getMonth() + 1).padStart(2, '0')
      const day = String(dt.getDate()).padStart(2, '0')
      return `${dt.getFullYear()}-${m}-${day}`
    }
    if (c.member_status === 'none' || c.member_status === 'withdrawn') return ''
    if (c.member_status === 'expired') return '服务已到期（请到店办理）'
    const today = new Date()
    if (c.member_status === 'observation' && !c.member_expire) {
      const d = new Date(today.getTime() + 30 * 24 * 3600 * 1000)
      // P1-6：`cfg` 只存在于页面 data（`this.data.cfg`），裸 `cfg` 在模块作用域不存在
      // → ReferenceError（观察期且无到期日的孩子必踩）。取不到口径时按 30 天兜底。
      const cfg = this.data.cfg || {}
      const days = cfg.observation_period_days || 30
      return `服务到期（体验借阅 ${days} 天）${fmt(d)}`
    }
    if (!c.member_expire) return ''
    const diff = Math.ceil((new Date(String(c.member_expire).replace(/-/g, '/')).getTime() - today.getTime()) / 86400000)
    if (c.member_status === 'formal' && diff >= 0 && diff <= 7) {
      return `服务到期 ${fmt(c.member_expire)} · 即将到期，请到店办理续期`
    }
    return `服务到期 ${fmt(c.member_expire)}`
  },

  onSwitchChild(e) {
    session.setCurrentChild(e.currentTarget.dataset.id)
    this.refresh()
  },

  goCheckin() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/member-pkg/checkin/checkin?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },

  goMessages() {
    wx.navigateTo({ url: '/pages/order-pkg/messages/messages' })
  },

  goRefund() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/order-pkg/refund-apply/refund-apply?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  // E-20260912-11：退会申请入口（跳退款页并直接展开退会表单）
  goPurchase() {
    const c = this.data.currentChild
    wx.navigateTo({
      url: `/pages/member-pkg/purchase/purchase?child_id=${c ? c.id : ''}&child_name=${encodeURIComponent(c ? c.name : '')}`,
    })
  },

  goPrivacy() {
    wx.navigateTo({ url: '/pages/agreement/privacy-policy/privacy-policy' })
  },

  goServiceAgreement() {
    wx.navigateTo({ url: '/pages/agreement/service-agreement/service-agreement' })
  },

  goWithdraw() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return }
    // 2026-09-15：退会独立成页——原先跳退款页并展开退会表单，用户面对两个提交按钮分不清
    wx.navigateTo({ url: `/pages/order-pkg/withdrawal/withdrawal?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  goTransfer() {
    wx.navigateTo({ url: '/pages/order-pkg/benefit-transfer/benefit-transfer' })
  },
  goVocabulary() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/reading-pkg/vocabulary/vocabulary?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  // 2026-12-07：原「阅读记录」改名「阅读评语」（馆员上传的观察期评语图）
  goObservation() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/member-pkg/observation-report/observation-report?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  // 2026-12-07：逐书阅读记录（什么时间读了什么书、进度、测验、词数、积分）
  goReadingRecords() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return }
    wx.navigateTo({ url: `/pages/member-pkg/reading-record/reading-record?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  goLeaderboard() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/member-pkg/leaderboard/leaderboard?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  goPassport() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/member-pkg/profile-card/profile-card?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },
  goAchievement() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/member-pkg/achievement/achievement?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },

  goReport() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/member-pkg/report/report?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },

  goOrders() {
    const c = this.data.currentChild || {}
    wx.navigateTo({ url: `/pages/order-pkg/order-history/order-history?child_id=${c.id || ''}&child_name=${encodeURIComponent(c.name || '')}` })
  },

  goDeposit() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/order-pkg/deposit/deposit?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}&member_status=${c.member_status || ''}` })
  },

  goReservation() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return } // F-L17/T34
    wx.navigateTo({ url: `/pages/order-pkg/reservation/reservation?child_id=${c.id}&child_name=${encodeURIComponent(c.name)}` })
  },

  // WM14-B：设置展示称呼（阅读圈双署名/被赞通知取它，空=回退真实姓名）
  onEditDisplayName() {
    wx.showModal({
      title: '设置称呼',
      editable: true,
      placeholderText: '如：Tommy妈妈（最多 20 字）',
      success: async (res) => {
        if (!res.confirm) return
        const value = String((res && res.content) || '').trim()
        if (value.length > 20) {
          wx.showToast({ title: '称呼最多 20 个字', icon: 'none' })
          return
        }
        try {
          const r = await api.updateParentProfile(value)
          session.patchParent({ display_name: r.display_name || '' })
          this.refresh()
          wx.showToast({ title: '已保存', icon: 'success' })
        } catch (e) { /* request.js 已 toast */ }
      },
    })
  },

  noop() {},

  // WM15-R3：点孩子头像 → 宫格选择内置头像（24 枚：12 动物 × 2 配色）
  // 当前头像属于哪个套装（找不到就回第一个；旧头像/未选同理）
  _setForAvatar(sets, avatar) {
    const hit = (sets || []).find((s) => (s.avatars || []).indexOf(avatar) > -1)
    return hit ? hit.id : (sets && sets.length ? sets[0].id : '')
  },

  // 当前套装下的宫格（含"这一枚是不是我现在用的"）
  _avatarOptions(sets, activeSet, currentChild) {
    const set = (sets || []).find((s) => s.id === activeSet)
    const ids = set ? set.avatars : []
    return ids.map((id) => ({
      id,
      url: `/icons/avatars/${id}.png`,
      active: !!currentChild && currentChild.avatar === id,
    }))
  },

  // 切套装 tab（不动已选头像）
  onPickAvatarSet(e) {
    const id = e.currentTarget.dataset.set
    if (!id || id === this.data.activeAvatarSet) return
    this.setData({
      activeAvatarSet: id,
      avatarOptions: this._avatarOptions(this.data.avatarSets, id, this.data.currentChild),
    })
  },

  openAvatarPicker() {
    const c = this.data.currentChild
    if (!c) { wx.showToast({ title: '请先添加孩子档案', icon: 'none' }); return }
    this.setData({ showAvatarPicker: true })
  },

  closeAvatarPicker() {
    this.setData({ showAvatarPicker: false })
  },

  async onPickAvatar(e) {
    const id = e.currentTarget.dataset.id
    const c = this.data.currentChild
    if (!c || !id || this._avatarSaving) return
    this._avatarSaving = true
    try {
      await api.updateChildAvatar(c.id, id)
      // 本地缓存同步（session 里 children 是数组，逐项替换）
      const children = session.getChildren().map((x) => (String(x.id) === String(c.id) ? { ...x, avatar: id } : x))
      wx.setStorageSync('children', children)
      this.setData({ showAvatarPicker: false })
      this.refresh()
      wx.showToast({ title: '头像已更新', icon: 'success' })
    } catch (err) { /* request.js 已 toast */ }
    finally { this._avatarSaving = false }
  },

  onLogout() {
    wx.showModal({
      title: '退出登录',
      content: '确定要退出当前账号吗？',
      success: (res) => {
        if (!res.confirm) return
        session.logout()
        wx.reLaunch({ url: '/pages/login/login' })
      },
    })
  },
})
