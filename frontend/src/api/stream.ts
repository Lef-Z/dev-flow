// SSE（Server-Sent Events）客户端解析器。
//
// 浏览器原生的 EventSource 只支持 GET，而 /chat/stream 是 POST（需要传请求体），
// 所以这里用 fetch + ReadableStream 手动解析 SSE 帧。
//
// 协议格式：每个事件是一段以空行（\n\n）结尾的文本，形如
//   data: {"type":"content_delta","index":3,"delta":"你好"}\n\n
// 后端保证 data 是单行 JSON，所以只需按行前缀取 data: 后的内容即可。

import type { ApiError } from '../types/chat'

// 解析单帧 SSE 文本，取出 data 字段内容；没有 data 的帧（如 keep-alive 注释）返回 null
function parseSseData(frame: string): string | null {
  const dataLines: string[] = []
  for (const line of frame.split('\n')) {
    // 以冒号开头的是注释行（keep-alive ping），按规范忽略
    if (line.startsWith(':')) {
      continue
    }
    if (line.startsWith('data:')) {
      // 规范要求去掉 data: 后的一个可选空格
      dataLines.push(line.slice(5).replace(/^ /, ''))
    }
  }
  // 多行 data 按规范用换行拼接；本项目的后端只会产生单行 data
  return dataLines.length > 0 ? dataLines.join('\n') : null
}

export interface StreamRequestOptions {
  // 收到一条完整事件时回调；解析失败的 JSON 会被跳过，不会中断流
  onEvent: (event: unknown) => void
  // 用于取消请求：用户点击「停止生成」或切换会话时调用
  signal?: AbortSignal
}

// 发起 POST 请求并逐帧消费 SSE 响应。
// 与普通 JSON 接口的错误处理保持一致：非 2xx 响应读取 detail 后抛出带 status 的 Error。
export async function postSse(path: string, body: unknown, options: StreamRequestOptions): Promise<void> {
  let response: Response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: options.signal,
    })
  } catch (error) {
    // AbortError 是用户主动取消，不属于错误，原样抛出由调用方区分处理
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    const apiError = new Error('无法连接到服务器，请确认后端已启动') as ApiError
    apiError.status = 0
    apiError.detail = apiError.message
    throw apiError
  }

  if (!response.ok) {
    let detail = `请求失败（HTTP ${response.status}）`
    try {
      const payload = await response.json()
      if (typeof payload?.detail === 'string') {
        detail = payload.detail
      }
    } catch {
      // 响应体不是 JSON 时保留默认文案
    }
    const apiError = new Error(detail) as ApiError
    apiError.status = response.status
    apiError.detail = detail
    throw apiError
  }
  if (!response.body) {
    throw new Error('浏览器不支持流式响应')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  // 未处理的文本缓冲：一个网络 chunk 可能包含半帧，需要留到下一次拼接
  let buffer = ''

  // 读取流的过程中，onEvent 回调抛出的异常需要向上传递，同时确保 reader 被释放
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) {
        break
      }
      // stream: true 保证多字节字符（如中文）被网络 chunk 切开时不会产生乱码
      buffer += decoder.decode(value, { stream: true })

      // 按 SSE 帧分隔符切分；最后一段可能是不完整的帧，留在 buffer 中等待后续数据
      const frames = buffer.split('\n\n')
      buffer = frames.pop() ?? ''
      for (const frame of frames) {
        const data = parseSseData(frame)
        if (data === null) {
          continue
        }
        try {
          options.onEvent(JSON.parse(data))
        } catch (parseError) {
          // JSON 解析失败通常是流被截断；交给外层统一处理，避免静默丢数据
          if (parseError instanceof SyntaxError) {
            throw new Error('流式响应解析失败')
          }
          throw parseError
        }
      }
    }
    // 流正常结束后，缓冲区里可能还残留最后一帧（没有结尾空行的情况）
    if (buffer.trim().length > 0) {
      const data = parseSseData(buffer)
      if (data !== null) {
        options.onEvent(JSON.parse(data))
      }
    }
  } finally {
    // 主动释放 reader，让底层连接及时关闭
    reader.releaseLock()
  }
}
