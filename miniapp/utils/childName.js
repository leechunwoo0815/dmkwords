// utils/childName.js — 孩子展示名唯一口径（批 315）
//
// 为什么要单独收口：榜单/阅读圈/名片/晒成就/护照/徽章都要用「英文名，空则小朋友NNN，
// 不展示中文真实姓名」（PRD §7.3 / §7.5、R-317/318）。此前各页自行从 options.child_name
// 或 currentChild.name 取到真实姓名，导致晒成就页、护照卡副标题、阅读徽章页漏出中文名。

function padId(id) {
  return String(Number(id) || 0).padStart(3, '0')
}

function displayNameOf(child) {
  if (!child) return ''
  const en = String(child.english_name || '').trim()
  if (en) return en
  const id = Number(child.id) || 0
  return id ? `小朋友${padId(id)}` : ''
}

function displayNameById(id) {
  const cid = Number(id) || 0
  if (!cid) return ''
  // 单元测试的 Node 桩环境可能没有 wx（页面模块被 vm 加载、utils 走真实 require）——安全降级到
  // 小朋友NNN 兜底，不因缺 wx 抛错影响失败态测试/离线渲染。
  let list = []
  try {
    if (typeof wx !== 'undefined' && wx && typeof wx.getStorageSync === 'function') {
      const children = wx.getStorageSync('children')
      if (Array.isArray(children)) list = children
    }
  } catch (e) { /* 读取失败按无缓存处理，走兜底名 */ }
  const hit = list.find((c) => String(c && c.id) === String(cid))
  return displayNameOf(hit || { id: cid })
}

module.exports = { displayNameOf, displayNameById }
