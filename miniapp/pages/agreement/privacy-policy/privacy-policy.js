// pages/agreement/privacy-policy/privacy-policy.js — 隐私政策（半静态合规页）
//
// 2026-12-08 审计 P2-01：页面原先写死“版本 v2 / 2026-11-06”，而服务端已是 v3；
// 版本号必须由服务端下发（`GET /api/miniapp/consent`），本地只在拿不到时回落当前版本。
const api = require('../../../utils/api')

Page({
  data: {
    // 兜底值 = 当前服务端版本；登录后以服务端下发为准（未登录也能正常阅读政策）
    policyVersion: 'v3',
  },

  onLoad() {
    if (!wx.getStorageSync('token')) return
    if (!api || !api.consentStatus) return
    api
      .consentStatus()
      .then((st) => {
        if (st && st.policy_version) this.setData({ policyVersion: st.policy_version })
      })
      .catch(() => {})
  },
})
