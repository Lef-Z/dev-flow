// 展示层格式化工具：时间解析 / 相对时间 / 路径缩写 / JSON 格式化。

// 后端 SQLite 存的是不带时区的 UTC 时间，解析时补上 Z 避免被当成本地时间
export function parseServerDate(value: string): Date {
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)
  return new Date(hasZone ? value : `${value}Z`)
}

export function formatRelativeTime(value: string, now = Date.now()): string {
  const diffMs = now - parseServerDate(value).getTime()
  if (!Number.isFinite(diffMs)) {
    return ''
  }
  const seconds = Math.round(diffMs / 1000)
  if (seconds < 45) {
    return '刚刚'
  }
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) {
    return `${minutes} 分钟前`
  }
  const hours = Math.round(minutes / 60)
  if (hours < 24) {
    return `${hours} 小时前`
  }
  const days = Math.round(hours / 24)
  if (days < 30) {
    return `${days} 天前`
  }
  const months = Math.round(days / 30)
  if (months < 12) {
    return `${months} 个月前`
  }
  return `${Math.round(months / 12)} 年前`
}

export function formatFullTime(value: string): string {
  const date = parseServerDate(value)
  if (Number.isNaN(date.getTime())) {
    return value
  }
  return date.toLocaleString('zh-CN', { hour12: false })
}

export function shortenWorkspace(workspace: string): string {
  return workspace.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || workspace
}

export function formatJson(value: unknown): string {
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}
