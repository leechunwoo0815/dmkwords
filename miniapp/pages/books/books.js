// pages/books/books.js — 图书馆 v5：2000 本规模检索台（搜索 + 筛选 + 排序 + 真分页）
const api = require('../../utils/api')
const session = require('../../utils/session')
const guest = require('../../utils/guest')
const media = require('../../utils/media')
const img = require('../../utils/img')
const share = require('../../utils/share')

const SHARE_TITLE = 'DMK Reading 阅读空间 · 按 AR/蓝思选原版好书'
const PAGE_SIZE = 20

const GRADE_OPTIONS = [
  '全部年龄', '3-4岁', '5-6岁', '7-8岁',
  '9-10岁', '11-12岁', '13-15岁',
]
// 后端 `Book.grade` 存的是带学段后缀的原值，筛选必须发原值（显示文案可以换成"适读年龄"）。
// 2026-11-04 审核降噪只改显示，不改存量数据；两列按下标一一对应。
const GRADE_VALUES = [
  '', '3-4岁（幼儿园）', '5-6岁（幼儿园大班）', '7-8岁（小学低年级）',
  '9-10岁（小学中年级）', '11-12岁（小学高年级）', '13-15岁（初中）',
]
const TOPIC_OPTIONS = [
  '全部主题', '韵文启蒙', '自然认知', '想象力', '幽默桥梁书',
  '奇幻章节书', '科普百科', '成长故事', '侦探冒险',
]
// N6 批 B（2026-12-05）：AR 档位改为**后端下发**的 8 档（原先本地 4 档「0-1.9/2-2.9/3-3.9/4以上」，
// 与后台和导入模板的 8 档口径不一致 → 同一本书"后台筛得到、小程序筛不到"）。
// 下面的常量只在接口取不到时兜底（离线/老服务端），正常路径一律用 `arBandValues`/`lexileBandValues`。
const AR_OPTIONS_FALLBACK = ['全部难度', '0-0.9', '1-2.4', '2.5-3.5', '3.6-4.2', '4.3-4.9', '5.0-5.5', '5.6-6.3', '6.4-6.9']
const AR_VALUES_FALLBACK = ['', '0-0.9', '1-2.4', '2.5-3.5', '3.6-4.2', '4.3-4.9', '5.0-5.5', '5.6-6.3', '6.4-6.9']
const LEXILE_OPTIONS_FALLBACK = ['全部蓝思', 'BR70L-10L', 'BR40L-160L', '160L-310L', '300L-450L', '430L-530L',
  '510L-620L', '530L-810L', '600L-850L', '660L-930L', '790L-940L', '820L-1030L', '890L-1080L', '920L-1120L']
const SORT_OPTIONS = ['最新上架', '难度 低→高', '难度 高→低', '词数少→多', '词数多→少']
const SORT_KEYS = ['newest', 'ar_asc', 'ar_desc', 'words_asc', 'words_desc']

let AR_BAND_VALUES = AR_VALUES_FALLBACK.slice()
let LEXILE_BAND_VALUES = LEXILE_OPTIONS_FALLBACK.slice()

Page({
  // P3（第一百一十六批）：封面/配图加载失败兜底——清空该字段 → 走同页既有占位分支
  // （实现与用法见 utils/img.js；`data-img-path` 标的就是这里 setData 的路径）
  onImgError(e) { img.onImgError.call(this, e) },
  data: {
    guest: false,
    keyword: '',
    gradeOptions: GRADE_OPTIONS,
    topicOptions: TOPIC_OPTIONS,
    arOptions: AR_OPTIONS_FALLBACK,
    lexileOptions: LEXILE_OPTIONS_FALLBACK,
    sortOptions: SORT_OPTIONS,
    gradeIdx: 0,
    topicIdx: 0,
    arIdx: 0,
    lexileIdx: 0,
    sortIdx: 0,
    gradeLabel: '',
    topicLabel: '',
    arLabel: '',
    lexileLabel: '',
    sortLabel: '',
    activeChips: [],
    books: [],
    total: 0,
    page: 1,
    loading: false,
    loaded: false,
    noMore: false,
    loadError: false,
    // 批 293（P2-11）：翻页失败原先 catch 静默 → 看起来像"到底了"。失败只标这一条，
    // 不动已加载列表；页面内联提示可点重试。
    loadMoreError: false,
  },

  onLoad() {
    share.showShareMenu()
    // 批 317：访客态隐藏搜索/筛选，不请求筛选档位
    if (guest.isGuest()) return
    // 档位清单：AR 8 档 / 蓝思 13 档（与后台同源）。失败保留兜底常量，不阻断逛书城。
    api.getBookFilterOptions()
      .then((opt) => {
        const arBands = (opt && opt.ar_bands) || []
        const lexileBands = (opt && opt.lexile_bands) || []
        if (arBands.length) {
          AR_BAND_VALUES = [''].concat(arBands.map((b) => b.value))
          this.setData({ arOptions: ['全部难度'].concat(arBands.map((b) => b.value)) })
        }
        if (lexileBands.length) {
          LEXILE_BAND_VALUES = [''].concat(lexileBands.map((b) => b.value))
          this.setData({ lexileOptions: ['全部蓝思'].concat(lexileBands.map((b) => b.value)) })
        }
      })
      .catch(() => {})
  },

  // 批 304：右上角转发给朋友 / 分享到朋友圈（公开页，不带孩子/个人参数）
  onShareAppMessage() { return share.appMessage({ title: SHARE_TITLE, path: '/pages/books/books' }) },
  onShareTimeline() { return share.timeline({ title: SHARE_TITLE }) },

  onShow() {
    if (!session.ensureLogin()) return
    const isGuest = guest.isGuest()
    if (this.data.guest !== isGuest) this.setData({ guest: isGuest })
    if (typeof this.getTabBar === 'function' && this.getTabBar()) {
      this.getTabBar().setData({ selected: 1 })
      // B8（2026-10-28）：刷新交给组件 pageLifetimes.show（此处再调会与它重复请求）
    }
    if (!this.data.loaded) this.reload()
  },

  onSearchInput(e) { this.setData({ keyword: e.detail.value }) },
  onSearchConfirm() { this.reload() },
  onClearSearch() { this.setData({ keyword: '' }); this.reload() },

  syncChips(filters) {
    const chips = []
    if (filters.grade) chips.push({ key: 'grade', label: filters.grade.split('（')[0] })
    if (filters.topic) chips.push({ key: 'topic', label: filters.topic })
    if (filters.ar_band) chips.push({ key: 'ar', label: `AR ${filters.ar_band}` })
    if (filters.lexile_band) chips.push({ key: 'lexile', label: `蓝思 ${filters.lexile_band}` })
    if (filters.sort !== 'newest') {
      chips.push({ key: 'sort', label: SORT_OPTIONS[SORT_KEYS.indexOf(filters.sort)] })
    }
    this.setData({ activeChips: chips })
  },

  currentFilters() {
    return {
      grade: this.data.gradeIdx > 0 ? GRADE_VALUES[this.data.gradeIdx] : '',
      topic: this.data.topicIdx > 0 ? TOPIC_OPTIONS[this.data.topicIdx] : '',
      ar_band: AR_BAND_VALUES[this.data.arIdx] || '',
      lexile_band: LEXILE_BAND_VALUES[this.data.lexileIdx] || '',
      sort: SORT_KEYS[this.data.sortIdx],
    }
  },

  onGradeChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ gradeIdx: idx, gradeLabel: idx > 0 ? GRADE_OPTIONS[idx].split('（')[0] : '' })
    this.reload()
  },
  onTopicChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ topicIdx: idx, topicLabel: idx > 0 ? TOPIC_OPTIONS[idx] : '' })
    this.reload()
  },
  onArChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ arIdx: idx, arLabel: idx > 0 ? `AR ${AR_BAND_VALUES[idx]}` : '' })
    this.reload()
  },
  onLexileChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ lexileIdx: idx, lexileLabel: idx > 0 ? `蓝思 ${LEXILE_BAND_VALUES[idx]}` : '' })
    this.reload()
  },
  onSortChange(e) {
    const idx = Number(e.detail.value)
    this.setData({ sortIdx: idx, sortLabel: idx > 0 ? SORT_OPTIONS[idx] : '' })
    this.reload()
  },

  onRemoveChip(e) {
    const key = e.currentTarget.dataset.key
    if (key === 'grade') this.setData({ gradeIdx: 0, gradeLabel: '' })
    else if (key === 'topic') this.setData({ topicIdx: 0, topicLabel: '' })
    else if (key === 'ar') this.setData({ arIdx: 0, arLabel: '' })
    else if (key === 'lexile') this.setData({ lexileIdx: 0, lexileLabel: '' })
    else if (key === 'sort') this.setData({ sortIdx: 0, sortLabel: '' })
    this.reload()
  },

  onClearAll() {
    this.setData({
      gradeIdx: 0, topicIdx: 0, arIdx: 0, lexileIdx: 0, sortIdx: 0,
      gradeLabel: '', topicLabel: '', arLabel: '', lexileLabel: '', sortLabel: '',
    })
    this.reload()
  },

  // B8（2026-10-31 第一百五十二批）：请求序号——翻页/改筛选共用一把序号，
  // 迟到的旧响应一律丢弃（原先翻页途中改筛选，旧 page-2 响应 concat 进新列表）。
  _nextReq() {
    this._reqSeq = (this._reqSeq || 0) + 1
    return this._reqSeq
  },

  async reload() {
    const seq = this._nextReq()
    if (guest.isGuest()) {
      // 批 317：访客只展示前 10 本（后端强制），无搜索/筛选/分页
      this.setData({
        page: 1, loading: true, noMore: true, loadError: false, loadMoreError: false,
        activeChips: [], keyword: '',
      })
      try {
        const res = await api.listBooks({ page: 1, page_size: 10 })
        if (seq !== this._reqSeq) return
        const items = media.formatBooks(res.items || []).slice(0, 10)
        this.setData({ books: items, total: items.length, loaded: true, noMore: true })
      } catch (e) {
        if (seq !== this._reqSeq) return
        this.setData({ loadError: true, books: [], total: 0, loaded: true, noMore: true })
      } finally {
        if (seq === this._reqSeq) this.setData({ loading: false })
      }
      return
    }
    const filters = this.currentFilters()
    this.syncChips(filters)
    this.setData({ page: 1, loading: true, noMore: false, loadError: false, loadMoreError: false })
    try {
      const res = await api.listBooks({ keyword: this.data.keyword, page: 1, page_size: PAGE_SIZE, ...filters })
      if (seq !== this._reqSeq) return // 过期响应：筛选已变，丢弃
      this.setData({
        books: media.formatBooks(res.items || []),
        total: res.total || 0,
        loaded: true,
        noMore: (res.items || []).length < PAGE_SIZE,
      })
    } catch (e) {
      if (seq !== this._reqSeq) return
      // F-M12/T26：fetch 失败进错误态（点击重试），不再静默置空渲染为合法空态（禁假 0）
      this.setData({ loadError: true, books: [], total: 0, loaded: true, noMore: true })
    } finally {
      if (seq === this._reqSeq) this.setData({ loading: false })
    }
  },

  onRetryLoad() {
    this.reload()
  },

  async onReachBottom() {
    if (guest.isGuest()) return // 批 317：访客无翻页
    if (this.data.loading || this.data.noMore || !this.data.loaded) return
    const next = this.data.page + 1
    const seq = this._nextReq()
    this.setData({ loading: true, loadMoreError: false })
    try {
      const res = await api.listBooks({ keyword: this.data.keyword, page: next, page_size: PAGE_SIZE, ...this.currentFilters() })
      if (seq !== this._reqSeq) return // 过期响应：翻页途中筛选已变，丢弃
      const items = media.formatBooks(res.items || [])
      this.setData({
        books: this.data.books.concat(items),
        page: next,
        noMore: items.length < PAGE_SIZE,
        loadMoreError: false,
      })
    } catch (e) {
      // 批 293（P2-11）：翻页失败保留当前页并给出可见重试（原先静默吞掉）
      if (seq === this._reqSeq) this.setData({ loadMoreError: true })
    } finally {
      if (seq === this._reqSeq) this.setData({ loading: false })
    }
  },

  onRetryLoadMore() {
    if (this.data.loading) return
    this.onReachBottom()
  },

  goMembership() {
    wx.navigateTo({
      url: `/pages/member-pkg/purchase/purchase?from=${guest.isGuest() ? 'guest_space' : 'member'}`,
    })
  },

  goLogin() {
    guest.exitToLogin()
  },

  goDetail(e) {
    const book = e.currentTarget.dataset.book
    const child = guest.isGuest() ? null : session.getCurrentChild()
    const childParam = child ? `&child_id=${child.id}&child_name=${encodeURIComponent(child.name)}` : ''
    // F-L19：整对象进 URL 改传 id（长描述 encodeURIComponent 超长→白屏风险）
    wx.navigateTo({
      url: `/pages/reading-pkg/book-detail/book-detail?book_id=${book.book_id ?? book.id}${childParam}`,
    })
  },
})
