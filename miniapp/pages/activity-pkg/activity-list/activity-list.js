// pages/activity-pkg/activity-list/activity-list.js — 活动列表（WM9）
const api = require('../../../utils/api')
const media = require('../../../utils/media')
const session = require('../../../utils/session')
const guest = require('../../../utils/guest')
const img = require('../../../utils/img')
const { isDemoScope, demoText } = require('../../../utils/errors')
const share = require('../../../utils/share')

const SHARE_TITLE = 'DMK Reading 线下活动 · 一起参加阅读活动'
const TYPE_TEXT = {
  lecture: '宣讲会', book_club: '读书会', experience_sharing: '经验交流会',
  award_ceremony: '颁奖盛典', theme_reading: '主题阅读活动', parent_child: '亲子活动',
}

Page({
  // P3（第一百一十六批）：封面/配图加载失败兜底——清空该字段 → 走同页既有占位分支
  // （实现与用法见 utils/img.js；`data-img-path` 标的就是这里 setData 的路径）
  onImgError(e) { img.onImgError.call(this, e) },
  onLoad() { share.showShareMenu() },
  // 批 304：右上角转发给朋友 / 分享到朋友圈（公开页，不带孩子/个人参数）
  onShareAppMessage() { return share.appMessage({ title: SHARE_TITLE, path: '/pages/activity-pkg/activity-list/activity-list' }) },
  onShareTimeline() { return share.timeline({ title: SHARE_TITLE }) },
  data: {
    guest: false,
    childName: '',
    tab: 'upcoming',
    activities: [],
    myEnrollments: [],
    // 往期活动回顾（2026-09-20 C 批）：按"开始已过 1 天"取数，覆盖过期但未结束的黑洞活动
    pastActivities: [],
    loading: true,
    loadError: false,
    // W7-10（2026-10-28）：无孩子档案时的可见态（原先骨架永久转）
    noChild: false,
    // P3（第一百一十六批）：近期活动有 50 条硬上限（`ActivityService.UPCOMING_LIMIT`），
    // 截断信号在后端响应头里；原先被前端丢掉 → 家长看到 50 场以为"就这些活动"
    truncated: false,
    activityLimit: 0,  // 上限数字由后端下发（前端不自持「50」）
    // 批 292（P1-04 / S600）：demo 态「我的报名」单独降级，不拖垮可报名/往期列表
    myDemoBlocked: false,
    myDemoHint: '',
  },

  onShow() {
    if (!session.ensureLogin()) return
    const isGuest = guest.isGuest()
    const child = isGuest ? null : session.getCurrentChild()
    const childId = child ? child.id : null
    const childKey = isGuest ? '__guest__' : (childId == null ? '' : String(childId))
    // 批 287：切孩子先清场 + 请求序号作废旧孩子在途响应
    if (this._seenChildKey !== childKey) {
      this._seenChildKey = childKey
      this._reqSeq = (this._reqSeq || 0) + 1
      this.setData({
        activities: [], myEnrollments: [], pastActivities: [],
        truncated: false, activityLimit: 0, loadError: false,
        myDemoBlocked: false, myDemoHint: '',
      })
    }
    this._childId = childId
    this.setData({
      guest: isGuest,
      childName: child ? child.name : '',
      noChild: !isGuest && !childId,
      ...(isGuest && this.data.tab === 'mine' ? { tab: 'upcoming' } : {}),
    })
    if (isGuest || childId) this.load({ silent: true })
    else this.setData({ loading: false, noChild: true })
  },

  onTab(e) { this.setData({ tab: e.currentTarget.dataset.tab }) },

  // silent=true：回页刷新不显示骨架屏——整页卸载重挂会丢滚动位置（同详情页 2026-09-20 报障）
  async load({ silent = false } = {}) {
    const childId = this._childId
    const isGuest = guest.isGuest()
    if (!childId && !isGuest) {
      this._reqSeq = (this._reqSeq || 0) + 1
      this.setData({ loading: false, noChild: true })
      return
    }
    const seq = (this._reqSeq = (this._reqSeq || 0) + 1)
    if (!silent) this.setData({ loading: true })
    this.setData({ loadError: false, noChild: false, myDemoBlocked: false, myDemoHint: '' })
    try {
      // 批 292（P1-04 / S600）：`myEnrollments` 单独接错——demo 态 403 demo_scope 只降级
      // 「我的报名」并显示演示提示，不阻塞活动列表/往期回顾（原先整页 loadError、活动 0 条）。
      const [actsRes, mineRes, past] = await Promise.all([
        api.listActivities(isGuest ? null : childId, { meta: true }),
        isGuest
          ? Promise.resolve({ ok: true, value: [] })
          : api.myEnrollments(childId).then(
            (value) => ({ ok: true, value }),
            (error) => ({ ok: false, error })
          ),
        api.activitiesPast(30),
      ])
      if (seq !== this._reqSeq) return // 旧孩子/旧请求响应：丢弃
      let myDemoBlocked = false
      let myDemoHint = ''
      if (!mineRes.ok) {
        if (isDemoScope(mineRes.error)) {
          myDemoBlocked = true
          myDemoHint = demoText(mineRes.error)
        } else {
          throw mineRes.error
        }
      }
      const mine = mineRes.ok ? mineRes.value : []
      const acts = actsRes.rows
      const actsMeta = actsRes.meta
      // R2（插修 16）：卡片封面拼 token（书封面正解同款）；时间去掉秒级精度
      const fmt = (t) => (t ? String(t).replace('T', ' ').slice(0, 16) : '')
      const activities = (acts || []).map((a) => ({
        ...a,
        cover_url: a.cover_url ? media.fullUrl(a.cover_url, true) : '',
        start_at: fmt(a.start_at),
      }))
      // 2026-09-20：列表不再默认露出券码；状态文案与「出示签到码」入口在这里算好（wxml 只渲染）
      const STATUS_TEXT = {
        enrolled: '已报名', checked_in: '已签到', pending_payment: '待收款确认',
        refund_pending: '退款待审', refunded: '已退款', cancelled: '已取消',
      }
      const myEnrollments = (mine || []).map((m) => ({
        ...m,
        activity_start_at: fmt(m.activity_start_at),
        statusText: STATUS_TEXT[m.status] || '状态未同步',
        // 批 293（P2-11）：已过活动与活动详情同口径（is_past）不再展示「出示签到码」
        canShowTicket: m.status === 'enrolled' && !m.activity_is_past,
        checkedInAtText: m.status === 'checked_in' && m.checked_in_at
          ? `已于 ${String(m.checked_in_at).replace('T', ' ').slice(11, 16)} 签到` : '',
      }))
      const pastActivities = (past && past.items ? past.items : []).map((a) => ({
        ...a,
        cover_url: a.cover_url ? media.fullUrl(a.cover_url, true) : '',
        start_at: fmt(a.start_at),
        // 参与人数：优先"实际到过"（已签到），没有签到记录就退回"报名数"
        peopleText: a.checked_in_total > 0
          ? `${a.checked_in_total} 位小朋友参加过`
          : (a.enrolled_total > 0 ? `${a.enrolled_total} 位小朋友报名` : '暂无报名记录'),
      }))
      this.setData({
        activities,
        myEnrollments,
        pastActivities,
        truncated: !!actsMeta.truncated,
        activityLimit: actsMeta.limit || 0,
        myDemoBlocked,
        myDemoHint,
      })
    } catch (e) {
      if (seq !== this._reqSeq) return
      // F-M12/T26：fetch 失败进错误态（点击重试），不再静默空列表
      this.setData({ loadError: true, myDemoBlocked: false, myDemoHint: '' })
    }
    finally {
      if (seq === this._reqSeq) this.setData({ loading: false })
    }
  },

  onRetryLoad() { this.load() },

  // 出示签到码 → 独立「我的入场券」页（客户 2026-09-20：码不出现在详情页/列表里）
  goTicket(e) {
    const id = e.currentTarget.dataset.id
    wx.navigateTo({
      url: `/pages/activity-pkg/ticket/ticket?enrollment_id=${id}&child_id=${this._childId}`,
    })
  },

  // 「我的报名」里进活动详情：报名态下详情页只显示状态条，不再出码（双入口都留着，
  // 家长想改主意取消报名时不必切回「可报名」各自找一遍）
  goMineDetail(e) {
    this.goDetail(e)
  },

  goDetail(e) {
    const id = e.currentTarget.dataset.id
    const guestMode = guest.isGuest()
    const childQuery = guestMode ? '' : `&child_id=${this._childId}&child_name=${encodeURIComponent(this.data.childName)}`
    wx.navigateTo({
      url: `/pages/activity-pkg/activity-detail/activity-detail?id=${id}${childQuery}`,
    })
  },

  goMembership() {
    wx.navigateTo({
      url: `/pages/member-pkg/purchase/purchase?from=${guest.isGuest() ? 'guest_activity_list' : 'member'}`,
    })
  },

  goLogin() {
    guest.exitToLogin()
  },
})
