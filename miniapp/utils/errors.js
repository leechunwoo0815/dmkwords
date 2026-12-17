// miniapp/utils/errors.js — 接口错误分类（批 292，上线前最终审查 P1-04 / P2-07）
//
// 两个判定只在页面错误分支用：
//   · `isDemoScope(e)`：服务端 403 `demo_scope`（演示态个人数据边界）→ 统一展示演示文案、
//     不提供"重试"（重试 403 永远不会成功，S600 判据）；
//   · `isRetryable(e)`：只有网络层失败（statusCode=0）与 5xx/408/429 值得展示重试；
//     4xx 业务/权限错误（如榜单 422「入会后可查看排行榜」）重试不可能成功，只展示说明与返回。
function isDemoScope(e) {
  return !!(e && (e.demoScope === true || e.errorCode === 'demo_scope'))
}

function isRetryable(e) {
  const code = Number((e && e.statusCode) || 0)
  if (!code) return true
  if (code >= 500) return true
  if (code === 408 || code === 429) return true
  return false
}

function demoText(e, fallback) {
  return (e && e.message) || fallback || '演示模式不展示订单、资金、报告等个人数据'
}

module.exports = { isDemoScope, isRetryable, demoText }
