// utils/order-key-store.js — 购买页幂等键本地持久化（批 290A / P0-10 / S616）
//
// 以前 `_orderKeys` 只在页面内存里，且建单成功就删。支付失败/断网超时/退出重进后
// 重试会换新键 → 同一孩子同一订单类型建出第二笔 pending_payment。
// 现在：同一 (孩子, 订单类型) 的幂等键持久化到本地存储，直到支付明确成功或订单终态才清除。
const STORAGE_PREFIX = 'order_keys_'

function storageKey(childId) {
  return STORAGE_PREFIX + String(childId || 0)
}

function load(childId) {
  try {
    const raw = wx.getStorageSync(storageKey(childId))
    if (raw && typeof raw === 'object') return raw
    if (typeof raw === 'string' && raw) {
      const parsed = JSON.parse(raw)
      if (parsed && typeof parsed === 'object') return parsed
    }
  } catch (e) {
    // 存储损坏/不可用时退化为空表（下次重新生成键），绝不阻塞下单
  }
  return {}
}

function save(childId, map) {
  try {
    wx.setStorageSync(storageKey(childId), map || {})
  } catch (e) {
    // 存储写入失败时本页仍持有同一次调用生成的键；下次进入会退化为新键
  }
}

function getOrCreate(childId, orderType, gen) {
  const map = load(childId)
  if (!map[orderType]) {
    map[orderType] = gen()
    save(childId, map)
  }
  return map[orderType]
}

function clear(childId, orderType) {
  const map = load(childId)
  if (map[orderType]) {
    delete map[orderType]
    save(childId, map)
  }
}

module.exports = { storageKey, load, save, getOrCreate, clear }
