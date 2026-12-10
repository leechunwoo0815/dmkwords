// miniapp/utils/request-key.js — 客户端幂等键（P1-04，批 268）
//
// 用途：同一动作的**重试**必须复用同一个键，成功后清除；服务端据此返回首次结果，
// 不再建第二笔订单 / 不再消耗一次测验机会。
// 不依赖 crypto：时间 + 进程内自增 + 随机串已足够区分同一用户的并发动作。
let seq = 0

function next(prefix) {
  seq = (seq + 1) % 1000000
  const head = prefix || 'rk'
  return `${head}-${Date.now().toString(36)}-${seq}-${Math.random().toString(36).slice(2, 10)}`
}

module.exports = { next }
