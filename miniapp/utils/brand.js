// miniapp/utils/brand.js — 小程序显示层品牌归一（批 316）
// 为什么需要：会员服务页门店名读后端配置中心（store_name/brand_name），
// 历史种子或未改的配置值可能仍含旧品牌；显示前统一归一为 DMK Reading，
// 真实门店名（如「上海杜蒙托育园」）原样保留。本文件不是展示文案，只做兼容替换。
const BRAND_NAME = 'DMK Reading'

function brandDisplay(value) {
  const text = String(value || '').trim()
  if (!text) return ''
  return text.replace(/DmkWords/gi, BRAND_NAME)
}

module.exports = { BRAND_NAME, brandDisplay }
