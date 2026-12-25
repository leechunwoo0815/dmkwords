// frontend/app.js
// 接口地址（2026-11-12 微信审核驳回整改，见 docs/34 §九）：**真机一律生产域名**。
//
// 改前的坑：`envVersion === 'develop'` 时用内网 `https://192.168.18.162:8443`。
// 提审版本还没发布，审核环境被判成 develop → 审核员手机上**所有**请求打向一个内网 IP，
// 100% 连接失败 → `utils/request.js` 的 fail() 统一弹「网络异常，请检查网络连接」，
// 微信据此判「页面无法加载/无法体验核心功能」。服务端一条请求都收不到（日志可证）。
//
// 现在的判定只看**平台**，不再看版本环境：
//   - 模拟器（platform=devtools）：本地后端 http://127.0.0.1:8002（image 组件不信任自签 https）
//   - 真机：默认生产 https://saisenyoo.cn
//   - 真机要连本地后端：**仅 devtools 生效**（2026-12-08 审计 P2-14）
//     原实现 `_devOverride || ...` 在 release 构建也生效：任何测试机留过这个 storage，
//     正式版就会把请求打向内网地址，页面全挂。现在真机忽略并清掉这个 key。
const PROD_BASE_URL = 'https://saisenyoo.cn'
const LOCAL_BASE_URL = 'http://127.0.0.1:8002'
const _isDevtools = (wx.getSystemInfoSync() || {}).platform === 'devtools'
let _devOverride = ''
if (_isDevtools) {
  _devOverride = wx.getStorageSync('dev_base_url') || ''
} else if (wx.getStorageSync('dev_base_url')) {
  wx.removeStorageSync('dev_base_url')
}
const BASE_URL = _devOverride || (_isDevtools ? LOCAL_BASE_URL : PROD_BASE_URL)
// 排查用（2026-11-12）：真机调试器/vConsole 里一眼能看到这次到底打的哪个地址
// 批 293（P3-04）：仅开发者工具打印，正式版不向 console 暴露环境地址
if (_isDevtools) console.log('[app] baseURL =', BASE_URL)

const session = require('./utils/session')
const mediaTicket = require('./utils/media-ticket')

App({
  globalData: {
    baseURL: BASE_URL,
    token: '',
    userInfo: null,
    currentChild: null,
    // 隐私弹窗最近一次是否被拒绝（登录页据此显示说明区与出口，见 login.js）
    privacyRefused: false,
  },

  onShow() {
    // R11-d2/M11：与 session.js 注释承诺一致——每次前台刷新孩子列表（会员状态/头像）。
    // 原先 App 没有 onShow，首页直接读冷启动快照，后台改了会员态长期不更新。
    if (this.globalData.token) {
      session.refreshChildren()
      // 2026-12-09 批 262：预取 10 分钟媒体短票（失败回退 ?token=，不阻断页面）
      mediaTicket.ensure()
    }
    // FEAT-006 / B4-3：政策版本升级留痕（懒初始化在 onLaunch 里挂上；token 由 session 恢复）
    if (this.globalData.token && typeof this._syncConsentVersion === 'function') {
      this._syncConsentVersion()
    }
  },

  onLaunch() {
    wx.onError((err) => {
      console.error('[Global Error]', err)
    })
    wx.onUnhandledRejection((res) => {
      console.error('[Unhandled Rejection]', res.reason)
    })

    const savedToken = wx.getStorageSync('token')
    const savedUser = wx.getStorageSync('parent') // F-L18/T34：login.js 写入的是 parent（原读 userInfo 死 key，冷启动永 null）
    if (savedToken) {
      this.globalData.token = savedToken
      this.globalData.userInfo = savedUser || null
    }

    // 版本更新检测
    if (wx.getUpdateManager) {
      const updateManager = wx.getUpdateManager()
      updateManager.onUpdateReady(function () {
        wx.showModal({
          title: '更新提示',
          content: '新版本已准备好，是否重启应用？',
          success(res) { if (res.confirm) updateManager.applyUpdate() }
        })
      })
    }

    // 清理过期 quiz 缓存（>7天）
    try {
      const now = Date.now()
      const keys = wx.getStorageInfoSync().keys || []
      keys.forEach(key => {
        // P3（第一百一十三批）：`quiz_result_*` 原先不在清理面内（每孩每书一条、永不回收）
        if (key.startsWith('quiz_result_')) {
          try {
            const data = wx.getStorageSync(key)
            const parsed = typeof data === 'string' ? JSON.parse(data) : data
            if (parsed && parsed._ts && (now - parsed._ts > 7 * 24 * 60 * 60 * 1000)) {
              wx.removeStorageSync(key)
            }
          } catch (e) { /* silent */ }
        }
        if (key.startsWith('quiz_wrong_')) {
          const data = wx.getStorageSync(key)
          if (data && data._ts && (now - data._ts > 7 * 24 * 60 * 60 * 1000)) {
            wx.removeStorageSync(key)
          }
        }
        if (key.startsWith('mw_quiz_progress_')) {
          try {
            const data = wx.getStorageSync(key)
            const parsed = typeof data === 'string' ? JSON.parse(data) : data
            if (parsed && parsed.ts && (now - parsed.ts > 7 * 24 * 60 * 60 * 1000)) {
              wx.removeStorageSync(key)
            }
          } catch (e) { /* silent */ }
        }
      })
    } catch (e) { /* 静默 */ }

    // 网络状态检测
    wx.onNetworkStatusChange(function (res) {
      if (!res.isConnected) {
        wx.showToast({ title: '网络已断开，请检查网络连接', icon: 'none', duration: 3000 })
      }
    })

    // 政策版本升级（FEAT-006 / B4-3；2026-12-08 审计 P2-02 整改）：
    // 原实现检测到版本落后就**直接替用户记一条 grant('upgrade')**——没有告知、没有确认，
    // 合规上站不住。现改为"弹窗告知 + 用户主动同意"：
    //   · 同意 → 上报 grant(source=upgrade) + 刷新本地版本号；
    //   · 稍后再说 / 弹窗失败 → 不授权（写操作会被 403 `consent_required` 拦住，
    //     `utils/request.js` 已有"弹出政策并同意后重放一次"的出口，不会把用户锁死）。
    const syncConsentVersion = () => {
      if (!this.globalData.token) return
      const api = require('./utils/api')
      if (!api || !api.consentStatus) return
      api
        .consentStatus()
        .then((st) => {
          if (!st || !st.policy_version) return
          if (wx.getStorageSync('privacy_agreed_version') === st.policy_version) return
          if (!st.needs_consent) {
            // 服务端已同意（例如另一台设备确认过）→ 只同步本地版本号，不打扰用户
            wx.setStorageSync('privacy_agreed_version', st.policy_version)
            return
          }
          wx.showModal({
            title: '隐私政策已更新',
            content:
              '《隐私政策》已更新（' +
              st.policy_version +
              '）。我们补充说明了订单、支付与退款记录的处理范围，未扩大与阅读服务无关的采集。' +
              '同意后继续使用；选择"稍后再说"仍可浏览，但暂不能下单或借阅。',
            confirmText: '同意并继续',
            cancelText: '稍后再说',
            success: (res) => {
              if (!res.confirm) return
              api
                .recordConsent('grant', 'upgrade')
                .then((r) => {
                  if (r && r.policy_version) {
                    wx.setStorageSync('privacy_agreed_version', r.policy_version)
                  }
                })
                .catch(() => {})
            },
            // 弹窗失败：不视为同意（写操作时 403 兜底会再引导）
            fail: () => {},
          })
        })
        .catch(() => {})
    }
    this._syncConsentVersion = syncConsentVersion

    // 微信官方隐私授权回调
    if (wx.onNeedPrivacyAuthorization) {
      wx.onNeedPrivacyAuthorization((resolve) => {
        const privacyPopup = () => {
          wx.showModal({
            title: '隐私保护指引',
            content: '使用 DMK Reading 前请阅读并同意《隐私政策》。我们收集：您的手机号（登录与到店核验）、孩子的姓名/昵称与英文名、内置头像、年龄与年级、阅读记录，以及订单与支付/退款记录（收款核对与对账）。不收集位置、通讯录、相册、摄像头或麦克风。全文见「我的 → 隐私政策」。',
            confirmText: '同意',
            cancelText: '拒绝',
            // 2026-12-08 审计 P2-15：原来只有 success——弹窗本身失败时 `resolve` 永不执行，
            // 隐私授权流程会卡死（首启必经路径）。fail 一律按"拒绝"处理并保证 settle。
            fail: () => {
              getApp().globalData.privacyRefused = true
              resolve({ event: 'disagree' })
            },
            success: (res) => {
              if (res.confirm) {
                // 2026-11-29（FEAT-006 / B4-3）：**服务端留痕**（`consent_records`）。
                // 本地 storage 只作离线兜底；版本号由服务端下发后写回，不再写死 'v2'。
                wx.setStorageSync('privacy_agreed', true)
                wx.setStorageSync('privacy_agreed_at', Date.now())
                const api = require('./utils/api')
                if (api && api.recordConsent) {
                  api
                    .recordConsent('grant', 'upgrade')
                    .then((r) => {
                      if (r && r.policy_version) {
                        wx.setStorageSync('privacy_agreed_version', r.policy_version)
                      }
                    })
                    .catch(() => {})
                }
                getApp().globalData.privacyRefused = false
                resolve({ event: 'agree' })
              } else {
                // 2026-11-12（审核驳回「点击取消/返回无效」）：拒绝后**记录下来**，
                // 登录页据此显示固定的说明区 + 三个出口（重试/体验一下/退出），
                // 而不是让按钮反复弹同一个弹窗、页面上无处可去。
                getApp().globalData.privacyRefused = true
                resolve({ event: 'disagree' })
              }
            }
          })
        }
        privacyPopup()
      })
    }

  },
})
