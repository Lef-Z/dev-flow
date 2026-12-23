// HTTP 封装：统一处理 JSON 请求、错误归一化（把 FastAPI 的 detail 转成可读文案）。
// 所有接口都走 /chat 前缀，开发期由 Vite 代理到 FastAPI（见 vite.config.ts）。

import type { ApiError } from '../types/chat'

const JSON_HEADERS = { 'Content-Type': 'application/json' }

// 把非 2xx 响应转成带 status / detail 的 Error 对象，方便上层统一展示
function toApiError(status: number, payload: unknown): ApiError {
  let detail = `请求失败（HTTP ${status}）`
  if (typeof payload === 'object' && payload !== null && 'detail' in payload) {
    const raw = (payload as { detail: unknown }).detail
    if (typeof raw === 'string') {
      detail = raw
    } else if (Array.isArray(raw)) {
      // FastAPI 422：把字段错误拼成可读的一句话
      detail = raw
        .map((item) => {
          if (typeof item === 'object' && item !== null && 'loc' in item && 'msg' in item) {
            const { loc, msg } = item as { loc: unknown[]; msg: unknown }
            const field = Array.isArray(loc) ? loc.filter((x) => x !== 'body').join('.') : ''
            return field ? `${field}: ${String(msg)}` : String(msg)
          }
          return JSON.stringify(item)
        })
        .join('；')
    }
  }
  const error = new Error(detail) as ApiError
  error.status = status
  error.detail = detail
  return error
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, init)
  } catch {
    // fetch 本身抛错通常是网络不通 / 后端未启动，而不是 HTTP 错误码
    const error = new Error('无法连接到服务器，请确认后端已启动') as ApiError
    error.status = 0
    error.detail = error.message
    throw error
  }

  if (!response.ok) {
    let payload: unknown = null
    try {
      payload = await response.json()
    } catch {
      payload = null
    }
    throw toApiError(response.status, payload)
  }

  // 204 No Content 没有 body，直接返回 undefined
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: unknown): Promise<T> {
  // POST 统一走 JSON
  return request<T>(path, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  })
}

export const http = {
  get: <T,>(path: string) => request<T>(path),
  post: postJson,
  delete: <T,>(path: string) => request<T>(path, { method: 'DELETE' }),
}
