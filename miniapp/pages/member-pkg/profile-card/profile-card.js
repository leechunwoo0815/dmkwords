// pages/member-pkg/profile-card/profile-card.js — 阅读护照（WM8）
const api = require('../../../utils/api')
const session = require('../../../utils/session')
const { isDemoScope, isRetryable, demoText } = require('../../../utils/errors')
const share = require('../../../utils/share')
const { displayNameOf } = require('../../../utils/childName')

const DEFAULT_AVATAR = '/icons/avatars/cat_sun.png'

/** 六枚里程碑资产（与 milestone_nodes 顺序一一对应；不用 emoji，见 docs/15 §21.2） */
const MILESTONE_BADGES = [
  '/icons/badges/milestone_m1.png',
  '/icons/badges/milestone_m2.png',
  '/icons/badges/milestone_m3.png',
  '/icons/badges/milestone_m4.png',
  '/icons/badges/milestone_m5.png',
  '/icons/badges/milestone_m6.png',
]

/** 词数带单位（下一枚还差多少：397680 → 39.8万，避免一排大数字） */
function fmtWords(n) {
  if (n >= 10000) return `${(n / 10000).toFixed(n % 10000 === 0 ? 0 : 1)}万`
  return `${n}`
}

function fmtDate(s) {
  const m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})/)
  return m ? `${Number(m[2])}月${Number(m[3])}日` : ''
}

Page({
  data: {
    // 批 292（P2-03 / P1-04 / P2-07）：加载骨架、demo_scope 与可重试判定
    loading: true,
    errorIsDemo: false,
    errorRetryable: true,
    childName: '',
    passport: null,
    avatarUrl: DEFAULT_AVATAR,
    // 里程碑（JS 侧算好两态：WXML 表达式**不支持方法调用**，原来写
    // `passport.milestones_awarded.indexOf(item) !== -1` 恒为真 → 六枚全显示"已达成"，
    // 实测 computedStyle 六格全 rgba(.92) 实线；2026-09-21 用户问"10 万词怎么表现出来"时挖出）
    milestones: [],
    unlockedCount: 0,
    nextHint: '',
    // W7-02（第十轮 P2，2026-10-24）：这两个可见失败态原先只在 setData 里出现过、**没在 data 里声明**，
    // 而 catch 分支从头到尾没有写过 `loadError`（wxml 的 `<error-view wx:if="{{loadError}}">` 是死标记）
    // → 取数失败时两个 wx:if 都不成立 = 除导航栏外整页空白（会被读成"孩子没有成就"）。补声明 + 补赋值。
    noChild: false,
    loadError: '',
  },

  onLoad(options) {
    share.showShareMenu()
    // P3（第一百一十三批）：统一解析 + 无孩子进可见态（原先整页 `wx:if="{{passport}}"` 不成立 → 白屏）
    this._childId = session.resolveChildId(options)
  },

  onRetryLoad() { this.load() },

  onShow() { this.load() },

  async load() {
    if (!this._childId) {
      this.setData({ loading: false, noChild: true, loadError: '', errorIsDemo: false })
      return
    }
    this.setData({
      loading: true, noChild: false, loadError: '', errorIsDemo: false, errorRetryable: true,
    })
    try {
      const p = await api.passport(this._childId)
      // 2026-09-17：护照头像此前是写死的 emoji（🧒/📚），孩子换头像后这里不跟着变
      // （用户实测「头像没同步」）。/api/miniapp/passport 本来就回 avatar，
      // 口径与「我的」「阅读名片」两页一致，不新增接口。
      const awarded = p.milestones_awarded || []
      const dateByNode = {}
      ;(p.milestone_awards || []).forEach((a) => { dateByNode[a.node] = a.awarded_at })
      const milestones = (p.milestone_nodes || []).map((n, i) => ({
        node: n,
        label: n >= 10000 ? `${Math.round(n / 10000)}万词` : `${n}词`,
        iconUrl: MILESTONE_BADGES[i % MILESTONE_BADGES.length],
        unlocked: awarded.indexOf(n) !== -1, // 判定在 JS 里做（WXML 里调方法不生效）
        dateText: dateByNode[n] ? fmtDate(dateByNode[n]) : '',
      }))
      const next = milestones.find((m) => !m.unlocked)
      // 批 315：护照卡只展示英文名口径（空则小朋友NNN），不展示中文真实姓名
      const displayName = displayNameOf({ id: this._childId || p.child_id, english_name: p.english_name })
      this.setData({
        childName: displayName,
        passport: { ...p, display_name: displayName },
        avatarUrl: p.avatar ? `/icons/avatars/${p.avatar}.png` : DEFAULT_AVATAR,
        milestones,
        unlockedCount: milestones.filter((m) => m.unlocked).length,
        nextHint: next
          ? `下一枚 ${next.label} · 还差 ${fmtWords(Math.max(0, next.node - (p.words_total || 0)))}词`
          : '六枚里程碑全部解锁，太厉害了',
      })
    } catch (e) {
      // W7-02：失败必须落到 `<error-view wx:if="{{loadError}}">`（"名片加载失败" + 重试），
      // 不许让页面停在"两个 wx:if 都不成立"的空白态
      // 批 292（P1-04 / P2-07）：demo_scope 统一提示不重试；4xx 业务错误不给重试
      const demo = isDemoScope(e)
      this.setData({
        loadError: demo ? demoText(e, '演示模式不展示个人数据') : ((e && e.message) || '名片加载失败'),
        errorIsDemo: demo,
        errorRetryable: isRetryable(e),
      })
    } finally {
      this.setData({ loading: false })
    }
  },

  onShareAppMessage() {
    const p = this.data.passport
    // F-L5/T34：加载未完成/失败（passport null）时分享兜底，防 null-deref
    if (!p) {
      return { title: '亲子阅读空间', path: '/pages/index/index' }
    }
    // 批 292（P2-08 / 隐私政策口径）：公开分享标题不暴露孩子真实姓名（隐私政策承诺
    // 阅读圈/榜单只展示昵称/英文名、不展示真实姓名全名）。
    return {
      title: `我家宝贝已经有效阅读 ${p.words_total} 词啦！`,
      path: '/pages/index/index',
    }
  },
  // 批 304：补朋友圈分享（标题不暴露孩子姓名；当前页为阅读护照）
  onShareTimeline() {
    return share.timeline({ title: 'DMK Reading 阅读护照 · 记录每一次阅读成长' })
  },

  // WM14-A：我的成就（历史成就补晒入口）
  goMyCards() {
    if (!this._childId) return
    // 批 315：不再把真实姓名拼进 URL；晒成就页按 child_id 查英文名
    wx.navigateTo({ url: `/pages/circle/share?child_id=${this._childId}` })
  },
})
