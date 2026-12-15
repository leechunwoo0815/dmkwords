// utils/dueText.js — 到期/逾期文案唯一实现（批 285）
// 原三处各自用 24h ceil：到期当天（还剩几小时）显示"1 天后到期"，刚逾期 1 小时显示
// "今天到期"。现按业务口径：先判真逾期（≥1 天，ceil），未逾期按自然日差（0=今天到期）。
function parseLocal(value) {
  if (value instanceof Date) return new Date(value.getTime())
  const raw = String(value || '').trim()
  if (!raw) return null
  const dateOnly = /^\d{4}-\d{2}-\d{2}$/.test(raw)
  const d = new Date(raw.replace(/-/g, '/'))
  if (isNaN(d.getTime())) return null
  if (dateOnly) d.setHours(23, 59, 59, 999)
  return d
}

function dueText(borrow, now) {
  const due = parseLocal(borrow && (borrow.due_at || borrow.due_date))
  if (!due) return ''
  const cur = now ? new Date(now) : new Date()
  if (cur.getTime() > due.getTime()) {
    const days = Math.max(1, Math.ceil((cur.getTime() - due.getTime()) / 86400000))
    return `已逾期 ${days} 天`
  }
  const dueDay = new Date(due.getFullYear(), due.getMonth(), due.getDate())
  const curDay = new Date(cur.getFullYear(), cur.getMonth(), cur.getDate())
  const days = Math.round((dueDay.getTime() - curDay.getTime()) / 86400000)
  if (days <= 0) return '今天到期'
  return `${days} 天后到期`
}

module.exports = { dueText, parseLocal }
