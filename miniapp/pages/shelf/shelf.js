// pages/shelf/shelf.js — 书架 v5：真实资产页（在借中 / 收藏 / 预约中，全部后端数据）
const api = require('../../utils/api')
const session = require('../../utils/session')
const media = require('../../utils/media')
const img = require('../../utils/img')
const audioGate = require('../../utils/audio-gate')
const { loadConfigs, getConfigs } = require('../../utils/configs')
const { dueText: formatDue } = require('../../utils/dueText')

// 预约状态文案（第八轮 E 批剩余：预约保留时长由后端下发，前端不再写死 72h）
function resStatusText(cfg) {
  return {
    active: `锁定中 · ${cfg.reservation_hours}h 内到店取书`,
    expired: '已超时释放',
    cancelled: '已取消',
    checked_out: '已核销转借阅',
    exception: '副本异常，请联系馆员',
  }
}

Page({
  // P3（第一百一十六批）：封面/配图加载失败兜底——清空该字段 → 走同页既有占位分支
  // （实现与用法见 utils/img.js；`data-img-path` 标的就是这里 setData 的路径）
  onImgError(e) { img.onImgError.call(this, e) },
  data: {
    tab: 'borrows',
    borrows: [],
    favorites: [],
    reservations: [],
    borrowCount: 0,
    favCount: 0,
    resCount: 0,
    passedBooks: [],
    passedCount: 0,
    childId: null,
    childName: '',
    noChild: false,
    loading: true,
    // P2-45（第八轮）：**失败态**与空态必须分开——原先四个请求各自 `.catch(() => [])`，
    // 请求失败时页面渲染成"还没有在借的书"（家长以为孩子没数据、客服被误导）
    loadError: '',
    errorIsDemo: false, // 批 290B（P1-10 / S600）：demo_scope 统一演示提示，不提供无效重试
    badgeError: false,  // 测验状态（奖杯角标）单独降级：列表照常显示，但如实说明角标可能不准
    cfg: getConfigs(),  // 业务口径（后端下发；未取到时是兜底值，见 utils/configs.js）
  },

  onShow() {
    if (!session.ensureLogin()) return
    if (typeof this.getTabBar === 'function' && this.getTabBar()) {
      this.getTabBar().setData({ selected: 2 })
      // B8（2026-10-28）：刷新交给组件 pageLifetimes.show（此处再调会与它重复请求）
    }
    const child = session.getCurrentChild()
    const childId = child ? child.id : null
    const childKey = childId == null ? '' : String(childId)
    // 批 287：切孩子先清场 + 递增请求序号让旧孩子的在途响应作废——否则新孩子加载期间
    // 旧孩子的在借/收藏/预约/已通过会继续挂在屏幕上，旧响应后到还会覆盖新数据。
    if (this._loadedChildId !== childKey) {
      this._loadedChildId = childKey
      this._reqSeq = (this._reqSeq || 0) + 1
      this.setData({
        borrows: [], favorites: [], reservations: [], passedBooks: [],
        borrowCount: 0, favCount: 0, resCount: 0, passedCount: 0,
        loadError: '', badgeError: false, noChild: !childId,
      })
    }
    this.setData({ childId, childName: child ? child.name : '', noChild: !childId })
    if (childId) {
      this.load()
    } else {
      // P3（第一百一十三批）：无孩子时必须落 loading=false（原先 loading 初值 true +
      // 不调 load → 列表区永久「加载中…」）
      this.setData({ loading: false, noChild: true })
    }
  },

  onTab(e) {
    this.setData({ tab: e.currentTarget.dataset.tab })
  },

  onRetryLoad() { this.load() },

  onPullDownRefresh() {
    if (!this.data.childId) {
      wx.stopPullDownRefresh()
      return
    }
    this.load().finally(() => wx.stopPullDownRefresh())
  },

  async load() {
    const childId = this.data.childId
    if (!childId) {
      this._reqSeq = (this._reqSeq || 0) + 1
      this.setData({ loading: false, noChild: true })
      return
    }
    const seq = (this._reqSeq = (this._reqSeq || 0) + 1)
    this.setData({ loading: true, loadError: '', errorIsDemo: false, noChild: false })
    try {
      const { configs } = await loadConfigs()
      if (seq !== this._reqSeq) return
      // P2-45：**不许吞错**（原先是 `.catch(() => [])` ×4 → 失败伪装成空书架）
      const [borrows, favorites, reservations, passedBooks] = await Promise.all([
        api.currentBorrows(childId),
        api.listFavorites(childId),
        api.listReservations(childId),
        // 已通过清单（2026-09-15）：独立接口按词账枚举，不受「当前是否在架」限制
        api.passedBooks(childId),
      ])
      if (seq !== this._reqSeq) return // 旧孩子/旧请求响应：丢弃
      // T43（U2）：在借+收藏书批量拉测验状态——passed 挂金色 🏆 角标
      let passedIds = []
      let badgeError = false
      const shelfBooks = [...(borrows || []), ...(favorites || [])]
      const bidList = [...new Set(shelfBooks.map((b) => b.book_id).filter(Boolean))]
      if (bidList.length) {
        // 角标是"装饰"，失败不该让整页失败——但**必须如实说明**（否则"没角标"看起来像"没通过"）
        try {
          const batch = await api.quizStatusBatch(childId, bidList)
          passedIds = (batch.items || []).filter((x) => x.status === 'passed').map((x) => x.book_id)
        } catch (e) {
          badgeError = true
        }
      }
      if (seq !== this._reqSeq) return
      this.setData({
        borrows: (borrows || []).map((b) => ({
          ...media.formatBook(b),
          record_id: b.record_id,
          dueText: this.dueText(b),
          overdue: !!b.overdue,
          // 自助续借（G6）：能不能点由**服务端**算（can_renew），前端不猜
          canRenew: !!b.can_renew,
          renewDays: b.renew_days || 7,
          renewUsed: b.renew_used || 0,
          passed: passedIds.includes(b.book_id),
        })),
        borrowCount: (borrows || []).length,
        favorites: media.formatBooks(favorites || []).map((b) => ({
          ...b,
          passed: passedIds.includes(b.book_id),
        })),
        favCount: (favorites || []).length,
        cfg: configs,
        reservations: (reservations || []).map((r) => ({
          ...media.formatBook(r),
          statusText: resStatusText(configs)[r.status] || r.status,
          active: r.status === 'active',
        })),
        resCount: (reservations || []).length,
        passedBooks: media.formatBooks(passedBooks || []),
        passedCount: (passedBooks || []).length,
        badgeError,
      })
    } catch (e) {
      if (seq !== this._reqSeq) return
      // P2-45：失败进**失败态**（error-view + 重试），并清空列表防"上一个孩子的数据挂在屏幕上"
      this.setData({
        loadError: (e && e.message) || '加载失败',
        errorIsDemo: !!(e && e.errorCode === 'demo_scope'),
        borrows: [], favorites: [], reservations: [], passedBooks: [],
        borrowCount: 0, favCount: 0, resCount: 0, passedCount: 0, badgeError: false,
      })
    } finally {
      if (seq === this._reqSeq) this.setData({ loading: false })
    }
  },

  dueText(borrow) {
    return formatDue(borrow)
  },

  // 自助续借（PRD §5.1，2026-10-13 G6）：二次确认（写明延期天数）→ 提交 → 刷新
  onRenew(e) {
    const item = e.currentTarget.dataset.item
    const that = this
    if (!item || !item.canRenew) return
    // 批 293（P2-11）：在途锁（含确认弹窗等待期间）——连点不重复发起续借请求
    if (this._renewing) return
    this._renewing = true
    wx.showModal({
      title: '续借这本书',
      content: `将从原到期日延长 ${item.renewDays} 天，每本书限续借 ${this.data.cfg.renew_limit} 次。确认续借吗？`,
      confirmColor: '#FF6B35',
      success(res) {
        if (!res.confirm) {
          that._renewing = false
          return
        }
        api.renewBorrow(item.record_id, that.data.childId)
          .then(function (data) {
            that._renewing = false
            const due = data && data.due_at ? String(data.due_at).slice(0, 10) : ''
            wx.showToast({ title: due ? `续借成功，${due} 到期` : '续借成功', icon: 'none' })
            that.load()
          })
          .catch(function () {
            // 失败 toast 已由 request.js 统一弹（逾期/机会已用完/冻结/会员状态）；
            // 这里兜底刷新，防"按钮还在、其实已不能续"的状态漂移
            that._renewing = false
            that.load()
          })
      },
      fail() {
        that._renewing = false
      },
    })
  },

  async onCancelFav(e) {
    const bookId = e.currentTarget.dataset.id
    if (this._favBusy) return
    this._favBusy = true
    try {
      await api.removeFavorite(bookId, this.data.childId)
      wx.showToast({ title: '已取消收藏', icon: 'none' })
      this.load()
    } catch (err) { /* toast 已弹 */ } finally {
      this._favBusy = false
    }
  },

  async onCancelReservation(e) {
    if (this._resBusy) return
    this._resBusy = true
    const id = e.currentTarget.dataset.id
    const that = this
    wx.showModal({
      title: '取消预约',
      content: '确定取消这条预约吗？副本将释放给其他读者。',
      confirmColor: '#FF6B35',
      success(res) {
        if (!res.confirm) {
          that._resBusy = false
          return
        }
        api.cancelReservation(id, that.data.childId)
          .then(function () {
            that._resBusy = false
            wx.showToast({ title: '已取消', icon: 'none' })
            that.load()
          })
          .catch(function () {
            // F-L11/T34：失败 toast 已由 request.js 统一弹，这里兜底刷新防状态漂移
            that._resBusy = false
            that.load()
          })
      },
      fail() {
        that._resBusy = false
      },
    })
  },

  async goListen(e) {
    const b = e.currentTarget.dataset.book
    const c = session.getCurrentChild()
    if (!b || !c) return
    // P1-6（第八轮大审查）：**只传 book_id**（原先整对象进 URL）。`/api/miniapp/borrows`
    // 下发的字段是 record_id/book_id/title/cover_url/has_audio/…——**没有 id、没有 audio_url**，
    // 而 reader 原判据是"没有 title 才补详情"：对象里有 title → 永不补详情 → `_initAudio()`
    // 在 `if (!book.audio_url) return` 处退出 ⇒ **续听主入口整条链路哑火**（没声音、进度不上报）。
    // 与 goDetail / book-detail（F-L19）同款收口：只传 id，由 reader 拉详情补 audio_url。
    const bookId = b.book_id || b.id
    if (!bookId) return
    // 批 297（A-P2-04）：书架播放入口统一走音频权限预检（含重入锁）
    if (this._audioGateBusy) return
    this._audioGateBusy = true
    try {
      if (!(await audioGate.ensureAudioAllowed(c.id, bookId))) return
      wx.navigateTo({
        url: `/pages/reading-pkg/reader/reader?book_id=${bookId}&child_id=${c.id}`,
      })
    } finally {
      this._audioGateBusy = false
    }
  },

  goDetail(e) {
    const book = e.currentTarget.dataset.book
    if (!book) return
    // 预约/收藏 item 的 id 是记录 id 而非书 id（借阅无顶层 id）——跳详情必须用 book_id
    // F-L19：整对象进 URL 改传 id（book_id 优先——预约/收藏 item 顶层 id 是记录 id）
    const bookId = book.book_id || book.id
    wx.navigateTo({
      url: `/pages/reading-pkg/book-detail/book-detail?book_id=${bookId}`
        + `&child_id=${this.data.childId}&child_name=${encodeURIComponent(this.data.childName)}`,
    })
  },

  goBooks() { wx.switchTab({ url: '/pages/books/books' }) },
})
