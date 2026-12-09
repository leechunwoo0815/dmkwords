// miniapp/utils/media.js — 媒体资源 URL 补全（后端返回相对路径，小程序 image/audio 需要绝对 URL）
const mediaTicket = require('./media-ticket')

function getBaseURL() {
  const app = getApp()
  return app && app.globalData.baseURL ? app.globalData.baseURL : ''
}

/** 媒体鉴权 query：10 分钟短票优先，取不到回退长期 token（旧后端兼容）。 */
function appendToken(url) {
  if (!url) return url
  const q = mediaTicket.authQuery()
  if (!q) return url
  const sep = url.includes('?') ? '&' : '?'
  return `${url}${sep}${q}`
}

function fullUrl(url, withToken = false) {
  if (!url) return ''
  if (/^https?:\/\//.test(url)) return withToken ? appendToken(url) : url
  const base = getBaseURL()
  if (!base) return url
  const sep = url.startsWith('/') ? '' : '/'
  const full = `${base}${sep}${url}`
  return withToken ? appendToken(full) : full
}

function formatBook(book) {
  if (!book) return book
  return {
    ...book,
    cover_url: fullUrl(book.cover_url, true),
    audio_url: fullUrl(book.audio_url),
  }
}

function formatBooks(books) {
  if (!Array.isArray(books)) return []
  return books.map(formatBook)
}

module.exports = {
  fullUrl,
  formatBook,
  formatBooks,
}
