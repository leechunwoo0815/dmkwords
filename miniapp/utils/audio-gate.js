// miniapp/utils/audio-gate.js — 播放入口前置预检（批 297 / A-P2-04）
//
// 后端音频流端点有会员/下架守卫（403），但前端播放页若直接进入会先白屏/报错再退出。
// 原先只有 book-detail 调 `/api/miniapp/books/{id}/audio-permission`，首页「继续听」、
// 书架「去听」、阅读记录行三个入口直跳 reader（绕过预检）。统一收口到这里：
//   - allowed=false → 按 reason 给与 book-detail 一致的引导弹窗（unpaid/withdrawn/expired
//     去会员服务说明页，off_shelf 只提示不引导购买）；
//   - 401/403 → 视为明确拒绝（不跳播放页）；
//   - 网络/5xx → 放行到 reader，由音频流端点兜底（与 book-detail 既有口径一致）。
const defaultApi = require('./api')

const BUY_REASONS = {
  unpaid: { title: '收听配套音频需办理会员服务', btn: '了解服务', buy: true },
  withdrawn: { title: '会员服务已退，重新办理请到店咨询', btn: '去了解', buy: true },
  expired: { title: '会员服务已到期，续期请到店咨询', btn: '去了解', buy: true },
}

function _guideFor(reason) {
  if (BUY_REASONS[reason]) return BUY_REASONS[reason]
  if (reason === 'off_shelf') {
    return { title: '该书已下架，暂不能播放', btn: '知道了', buy: false }
  }
  return { title: '暂无收听权限', btn: '知道了', buy: false }
}

async function ensureAudioAllowed(childId, bookId, options = {}) {
  const ui = options.ui || wx
  const check = options.api || defaultApi
  if (!childId) {
    ui.showToast({ title: '请先选择孩子', icon: 'none' })
    return false
  }
  let perm
  try {
    perm = await check.audioPermission(childId, bookId)
  } catch (e) {
    // 批 287 口径：鉴权失败（401/403）不得继续跳播放页；网络/5xx 才由 reader/音频流兜底
    if (e && (e.statusCode === 401 || e.statusCode === 403)) return false
    return true
  }
  if (!perm || !perm.allowed) {
    const guide = _guideFor((perm && perm.reason) || '')
    ui.showModal({
      title: '提示',
      content: guide.title,
      confirmText: guide.btn,
      showCancel: false,
      // 批 298（专家复查必修 ④）：只在用户明确确认时跳转；原先不检查 confirm，
      // 关闭/取消回调（confirm:false）也会被带去购买页。
      success: (res) => {
        if (!res || !res.confirm) return
        if (!guide.buy) return
        ui.navigateTo({ url: `/pages/member-pkg/purchase/purchase?child_id=${childId}` })
      },
    })
    return false
  }
  return true
}

module.exports = {
  ensureAudioAllowed,
  _guideFor,
}
