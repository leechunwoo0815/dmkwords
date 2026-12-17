// miniapp/utils/quiz-key-store.js — 测验提交幂等键本地持久化（批 293 / P2-11）
//
// 原先 `_submitKey` 只在页面内存里：提交响应丢失后退出/重建页面再提交会换新键，
// 服务端视为新一次提交（可能多耗一次终身机会）。
// 现在按 (childId, bookId) 持久化 `{ key, sig }`：
//   - 同一答案签名重试 → 复用原 key（幂等重放）；
//   - 答案真正变更 → 调用方 clear，再提交按新 sig 生成新 key；
//   - 提交成功 → clear；
//   - 清会话时 local-session 按 `quiz_submit_key_` 前缀清掉。
const STORAGE_PREFIX = 'quiz_submit_key_'

function storageKey(childId, bookId) {
  return `${STORAGE_PREFIX}${String(childId || 0)}:${String(bookId || 0)}`
}

function load(childId, bookId) {
  try {
    const raw = wx.getStorageSync(storageKey(childId, bookId))
    if (raw && typeof raw === 'object') return raw
    if (typeof raw === 'string' && raw) {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object') return parsed
    }
  } catch (e) {
    // 存储损坏/不可用时退化为新键，绝不阻断提交
  }
  return null
}

function save(childId, bookId, entry) {
  try {
    wx.setStorageSync(storageKey(childId, bookId), entry || {})
  } catch (e) {
    // 写失败时本页仍持有本次生成的 key；下次进入会退化为新键
  }
}

function getOrCreate(childId, bookId, sig, gen) {
  const cur = load(childId, bookId)
  if (cur && cur.key && cur.sig === sig) return cur.key
  const key = gen()
  save(childId, bookId, { key, sig: String(sig || '') })
  return key
}

function clear(childId, bookId) {
  try {
    wx.removeStorageSync(storageKey(childId, bookId))
  } catch (e) {
    // 忽略：清键失败只影响持久化重试，不影响本次
  }
}

module.exports = { storageKey, load, save, getOrCreate, clear }
